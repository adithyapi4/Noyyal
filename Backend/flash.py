"""Helpers for pushing new firmware to a controller over the LAN (used by manage.py flash).

Standard library only, so the checks can be tested without the web framework.
"""
import ipaddress
import json
import os
import pathlib

# The largest sketch an "OTA: ~1019KB" flash layout can take (the new image is written
# next to the running one).
MAX_FIRMWARE_BYTES = 1044464
MIN_FIRMWARE_BYTES = 50_000
OTA_PORT = 8266                     # ESP8266 default (espota.py itself defaults to the ESP32's 3232)
DEFAULT_ESPOTA = "/opt/garden-backend/tools/espota.py"


class FlashError(Exception):
    """A problem to show to the admin as plain text."""


def check_firmware(path):
    """Refuse anything that is clearly not an ESP8266 sketch image. Returns its size."""
    p = pathlib.Path(path)
    if not p.is_file():
        raise FlashError(f"File not found: {path}")
    name = p.name.lower()
    if "with_bootloader" in name:
        raise FlashError("That is the 'with_bootloader' image, which is only for USB flashing. "
                         "Use the plain '<sketch>.ino.bin' file from the same folder.")
    if name.endswith((".gz", ".signed")) or not name.endswith(".bin"):
        raise FlashError("Expected a plain .bin file (Arduino IDE: Sketch > Export Compiled Binary).")
    size = p.stat().st_size
    if size < MIN_FIRMWARE_BYTES:
        raise FlashError(f"{size} bytes is too small to be this firmware.")
    if size > MAX_FIRMWARE_BYTES:
        raise FlashError(f"{size} bytes is too big for network updates "
                         f"(limit {MAX_FIRMWARE_BYTES}). Check the board's Flash Size setting: "
                         "it must be '4MB (FS:1MB OTA:~1019KB)'.")
    with p.open("rb") as f:
        if f.read(1) != b"\xe9":
            raise FlashError("This does not look like an ESP8266 firmware image "
                             "(it should start with byte 0xE9).")
    return size


def check_target_ip(text):
    """Only ever push to a private LAN IPv4 address."""
    try:
        ip = ipaddress.ip_address((text or "").strip())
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
            except ValueError:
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


def build_command(python, espota, ip, password, firmware):
    return [str(python), str(espota), "-i", ip, "-p", str(OTA_PORT), "-a", password,
            "-f", str(firmware), "-t", "15", "-r"]


def masked(cmd):
    """The command for display, without the password."""
    out, hide = [], False
    for part in cmd:
        out.append("********" if hide else part)
        hide = part == "-a"
    return " ".join(out)
