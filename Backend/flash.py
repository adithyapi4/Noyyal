"""Helpers for pushing new firmware to a controller over the LAN (used by manage.py flash).

Standard library only, so the checks can be tested without the web framework.
"""
import ipaddress
import json
import os
import pathlib
import secrets
import struct
import subprocess
import time

# The largest sketch an "OTA: ~1019KB" flash layout can take (the new image is written
# next to the running one).
MAX_FIRMWARE_BYTES = 1044464
MIN_FIRMWARE_BYTES = 50_000
OTA_PORT = 8266                     # ESP8266 default (espota.py itself defaults to the ESP32's 3232)
DEFAULT_ESPOTA = "/opt/garden-backend/tools/espota.py"

OTA_CMD_TTL_SEC = 60     # the same as logic.CMD_TTL_SEC (a test checks it): clocks may differ by about a minute


class FlashError(Exception):
    """A problem to show to the admin as plain text."""


def signature_length(data_tail):
    """Length of the signature block at the end of a signed image (the signature plus its 4-byte
    length field), or None when the file does not end like one. Layout written by the ESP8266
    core's signing.py:  <image> <RSA signature> <uint32 little-endian: signature length>."""
    if len(data_tail) < 4:
        return None
    (siglen,) = struct.unpack("<L", data_tail[-4:])
    return siglen + 4 if 64 <= siglen <= 1024 else None        # RSA 512 to 8192 bit keys


def check_firmware(path):
    """Refuse anything that is clearly not a SIGNED ESP8266 sketch image. Returns its size.
    (Controllers install only firmware signed with the key in their sign_key.h; the check of
    the signature itself is done by the controller.)"""
    p = pathlib.Path(path)
    if not p.is_file():
        raise FlashError(f"File not found: {path}")
    name = p.name.lower()
    if "with_bootloader" in name:
        raise FlashError("That is the 'with_bootloader' image, which is only for USB flashing. "
                         "Use the plain '<sketch>.ino.bin' file from the same folder.")
    if name.endswith(".gz") or not name.endswith((".bin.signed", ".signed")):
        raise FlashError("Expected a signed firmware file (<sketch>.ino.bin.signed, made with signing.py: see docs/05). "
                         "Controllers refuse unsigned firmware.")
    size = p.stat().st_size
    with p.open("rb") as f:
        first = f.read(1)
        f.seek(max(0, size - 4))
        tail = f.read(4)
    sig = signature_length(tail)
    if sig is None:
        raise FlashError("This file does not end with a signature. Sign the .bin first (docs/05, 'Sign and flash').")
    image = size - sig
    if image < MIN_FIRMWARE_BYTES:
        raise FlashError(f"{image} bytes is too small to be this firmware.")
    if image > MAX_FIRMWARE_BYTES:
        raise FlashError(f"{image} bytes is too big for network updates "
                         f"(limit {MAX_FIRMWARE_BYTES}). Check the board's Flash Size setting: "
                         "it must be '4MB (FS:1MB OTA:~1019KB)'.")
    if first != b"\xe9":
        raise FlashError("This does not look like an ESP8266 firmware image "
                         "(it should start with byte 0xE9).")
    return size


def verify_signature(path, pubkey_path):
    """Optional: check the RSA-SHA256 signature of a signed image against YOUR public key
    (the same PEM that sign_key.h was made from), so a file signed with the wrong key is caught
    here instead of failing on the controller. Nothing is changed on failure of this check
    other than refusing to continue; the controller still verifies the signature itself."""
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding, rsa
    except ImportError:
        raise FlashError("The 'cryptography' package is needed to check the signature (it comes with "
                         "PyJWT[crypto] in the backend's virtual environment: run this tool with that python).")
    try:
        key = serialization.load_pem_public_key(pathlib.Path(pubkey_path).read_bytes())
    except (OSError, ValueError) as e:
        raise FlashError(f"Cannot read the public key {pubkey_path}: {e}")
    if not isinstance(key, rsa.RSAPublicKey):
        raise FlashError(f"{pubkey_path} is not an RSA public key.")
    data = pathlib.Path(path).read_bytes()
    sig_bytes = key.key_size // 8
    if len(data) < sig_bytes + 4 + MIN_FIRMWARE_BYTES:
        raise FlashError("This file is too short to be signed with that key (a different key size?).")
    image, sig = data[:-(sig_bytes + 4)], data[-(sig_bytes + 4):-4]
    try:
        key.verify(sig, image, padding.PKCS1v15(), hashes.SHA256())
    except InvalidSignature:
        raise FlashError("The signature in this file does NOT match your public key. It was signed "
                         "with another key, or the file was changed after signing. Not flashing.")


def check_target_ip(text):
    """Only ever push to a private LAN IPv4 address."""
    if not isinstance(text, str):          # the controller reports this itself: a number or a list is not an address
        raise FlashError(f"Not a valid IP address: {text!r}")
    try:
        ip = ipaddress.ip_address(text.strip())
    except ValueError:
        raise FlashError(f"Not a valid IP address: {text!r}")
    # Python counts loopback and link-local addresses as "private" too, so rule those out.
    special = ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_multicast or ip.is_reserved
    if ip.version != 4 or not ip.is_private or special:
        raise FlashError(f"{ip} is not a private LAN address. Controllers must be on your home network.")
    return str(ip)


def parse_status(text):
    """Parse `mosquitto_sub -v` output into (state dict or None, online text or None)."""
    state, online = None, None
    for line in text.splitlines():
        topic, _, payload = line.partition(" ")
        if topic.endswith("/state"):
            try:
                value = json.loads(payload)
            except (ValueError, RecursionError):
                continue
            if isinstance(value, dict):
                state = value
        elif topic.endswith("/online"):
            online = payload.strip()
    return state, online


def read_status(dev, host, port, user, password, wait_sec=6):
    """Ask the broker for a controller's retained state + online messages.
    Uses the paho library (not the mosquitto_sub program) so the broker password is never
    on a command line where other users of the server could see it in `ps`."""
    import threading
    import paho.mqtt.client as mqtt

    got, done, problem = [], threading.Event(), []
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"noyyal-cli-{os.getpid()}")
    client.username_pw_set(user, password)

    def on_connect(cl, userdata, flags, reason_code, properties=None):
        if reason_code.is_failure:
            problem.append(str(reason_code))
            done.set()
        else:
            cl.subscribe([(f"garden/{dev}/state", 0), (f"garden/{dev}/online", 0)])

    def on_message(cl, userdata, msg):
        got.append(f"{msg.topic} {msg.payload.decode('utf-8', 'replace')}")
        if len(got) >= 2:
            done.set()

    client.on_connect, client.on_message = on_connect, on_message
    try:
        client.connect(host, int(port), keepalive=15)
    except OSError as e:
        raise FlashError(f"Cannot reach the broker at {host}:{port} ({e}).")
    client.loop_start()
    try:
        done.wait(wait_sec)
    finally:
        client.loop_stop()
        client.disconnect()
    if problem:
        raise FlashError(f"The broker refused the backend login ({problem[0]}).")
    return parse_status("\n".join(got))


# espota.py only accepts the update password as a command-line option (-a), and a command line can be read
# by every local user with `ps`. So espota is started through this small runner: the password arrives on
# standard input, and the runner then calls espota.py in the same process with the options it expects.
_RUNNER = (
    "import sys, runpy\n"
    "pw = sys.stdin.readline().rstrip('\\n')\n"
    "espota, ip, port, fw = sys.argv[1:5]\n"
    "sys.argv = [espota, '-i', ip, '-p', port, '-a', pw, '-f', fw, '-r']\n"
    "runpy.run_path(espota, run_name='__main__')\n"
)


def build_command(python, espota, ip, firmware):
    """The command to start (no password in it: see run_espota)."""
    return [str(python), "-I", "-c", _RUNNER, str(espota), ip, str(OTA_PORT), str(firmware)]


OTA_RUN_TIMEOUT_SEC = 900      # a real update takes under a minute; never wait for ever


def run_espota(cmd, password):
    """Run the update; the password goes in through standard input. Returns espota's exit code
    (124 if it had to be stopped after OTA_RUN_TIMEOUT_SEC)."""
    try:
        return subprocess.run(cmd, input=password + "\n", text=True, timeout=OTA_RUN_TIMEOUT_SEC).returncode
    except subprocess.TimeoutExpired:
        print(f"The update did not finish within {OTA_RUN_TIMEOUT_SEC // 60} minutes and was stopped.")
        return 124


def describe(espota, ip, firmware):
    """What is being run, for display (the password is never shown)."""
    return f"python3 {espota} -i {ip} -p {OTA_PORT} -a ******** -f {firmware} -r"


# ------------------------------------------------------------ one-time update window
OTA_WINDOW_SEC = 300
OTA_REFUSALS = {
    "no_time": "The controller's clock is not set yet. Wait a minute and try again.",
    "expired": "The command reached the controller too late. Try again.",
    "valve_on": "The valve is open. Stop the watering first, then flash.",
    "no_key": "The controller could not read its sign_key.h, so it refuses every network update. Flash it over USB (docs/06) with the right sign_key.h.",
    "restarting": "The controller had already used an update window since it started, so it is restarting to clear it. Wait about a minute, then run the flash again.",
    "bad": "The controller refused to open an update window.",
}


def new_ota_password():
    """A fresh one-time password for one update. It is never stored."""
    return secrets.token_hex(16)


def open_ota_window(dev, host, port, user, password, ota_password, window_sec=OTA_WINDOW_SEC, wait_sec=15):
    """Ask the controller (over the encrypted MQTT link, through the broker) to accept a network
    update for the next few minutes using this one-time password. Raises FlashError if it
    does not agree."""
    import threading
    import paho.mqtt.client as mqtt

    cid = secrets.token_hex(4)
    answer, done, problem = {}, threading.Event(), []
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"noyyal-cli-ota-{os.getpid()}")
    client.username_pw_set(user, password)

    def on_connect(cl, userdata, flags, reason_code, properties=None):
        if reason_code.is_failure:
            problem.append(str(reason_code))
            done.set()
        else:
            cl.subscribe(f"garden/{dev}/ack", 1)

    def on_subscribe(cl, userdata, mid, reason_codes, properties=None):
        payload = {"cmd": "ota", "id": cid, "exp": int(time.time()) + OTA_CMD_TTL_SEC,
                   "pw": ota_password, "win": int(window_sec)}
        cl.publish(f"garden/{dev}/cmd", json.dumps(payload, separators=(",", ":")), qos=1, retain=False)

    def on_message(cl, userdata, msg):
        try:
            value = json.loads(msg.payload)
        except (ValueError, RecursionError):
            return
        if isinstance(value, dict) and value.get("id") == cid:
            answer.update(value)
            done.set()

    client.on_connect, client.on_subscribe, client.on_message = on_connect, on_subscribe, on_message
    try:
        client.connect(host, int(port), keepalive=15)
    except OSError as e:
        raise FlashError(f"Cannot reach the broker at {host}:{port} ({e}).")
    client.loop_start()
    try:
        done.wait(wait_sec)
    finally:
        client.loop_stop()
        client.disconnect()
    if problem:
        raise FlashError(f"The broker refused the backend login ({problem[0]}).")
    if not answer:
        raise FlashError("The controller did not answer. It may be offline, or it runs firmware older than 1.0.2 "
                         "(flash that over USB once, docs/06).")
    if answer.get("ok") is not True:
        raise FlashError(OTA_REFUSALS.get(answer.get("reason"), "The controller refused to open an update window."))
