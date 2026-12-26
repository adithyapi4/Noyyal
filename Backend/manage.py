#!/usr/bin/env python3
"""Admin commands for the garden backend (needed once, to create the first admin).

Run as the service user, for example:
  sudo -u garden /opt/garden-backend/venv/bin/python /opt/garden-backend/manage.py create-user alice --admin

After that, the admin can add users and systems and choose who sees what from the app.
"""
import argparse
import getpass
import os
import pathlib
import sqlite3
import sys
import time

import db
import logic


def ask_password(username=None):
    pw = getpass.getpass("Password: ")
    try:
        logic.check_password_policy(pw, username)
    except ValueError as exc:
        sys.exit(f"{exc}.")
    if pw != getpass.getpass("Repeat password: "):
        sys.exit("Passwords do not match.")
    return pw


def clean_username(name):
    name, valid = logic.parse_username(name)
    if not valid:
        sys.exit("Username must be 3-32 characters: a-z 0-9 . _ -")
    return name


def get_user(con, name):
    row = con.execute("SELECT id, is_admin FROM users WHERE username=?", (name,)).fetchone()
    if not row:
        sys.exit(f"No such user: {name}")
    return row


def log_cli(action, dev=None, result=None, **detail):
    """Record what was done from this command line in the permanent activity log."""
    try:
        # noyyal-admin runs as the service user through sudo: log the person who typed the command
        who = "cli:" + (os.environ.get("SUDO_USER") or getpass.getuser())
    except Exception:
        who = "cli"
    with db.connect() as con:
        return db.audit_add(con, time.time(), who, action, device_id=dev, result=result, detail=detail)


def cmd_create_user(a):
    name = clean_username(a.username)
    pw = ask_password(name)
    db.init()
    with db.connect() as con:
        if con.execute("SELECT 1 FROM users WHERE username=?", (name,)).fetchone():
            sys.exit("That user already exists.")
        try:
            con.execute("INSERT INTO users(username, pw_hash, is_admin, created_at) VALUES (?,?,?,?)",
                        (name, logic.hash_password(pw), 1 if a.admin else 0, int(time.time())))
        except sqlite3.IntegrityError:       # created by someone else between the check and now
            sys.exit("That user already exists.")
    log_cli("user_created", user=name, admin=bool(a.admin))
    print(f"Created {'admin ' if a.admin else ''}user {name}")


def cmd_set_password(a):
    name = clean_username(a.username)
    pw = ask_password(name)
    db.init()
    with db.connect() as con:
        uid = get_user(con, name)["id"]
        con.execute("UPDATE users SET pw_hash=?, token_ver=token_ver+1 WHERE id=?", (logic.hash_password(pw), uid))
        con.execute("DELETE FROM refresh_tokens WHERE user_id=?", (uid,))   # sign out everywhere
        db.remove_all_push_tokens(con, uid)                                  # and stop their notifications
    log_cli("user_password_reset", user=name)
    print(f"Password changed for {name}; all of their sessions have ended.")


def cmd_promote(a):
    name = clean_username(a.username)
    db.init()
    with db.connect() as con:
        uid = get_user(con, name)["id"]
        con.execute("UPDATE users SET is_admin=1 WHERE id=?", (uid,))
    log_cli("user_promoted", user=name)
    print("Done: now an admin.")


def cmd_demote(a):
    name = clean_username(a.username)
    db.init()
    with db.connect() as con:
        user = get_user(con, name)
        if user["is_admin"] and db.count_admins(con) <= 1:
            sys.exit("Refusing: that is the only admin.")
        con.execute("UPDATE users SET is_admin=0 WHERE id=?", (user["id"],))
    log_cli("user_demoted", user=name)
    print("Done: now a regular user.")


def cmd_delete_user(a):
    name = clean_username(a.username)
    db.init()
    with db.connect() as con:
        user = get_user(con, name)
        if user["is_admin"] and db.count_admins(con) <= 1:
            sys.exit("Refusing: that is the only admin.")
        con.execute("DELETE FROM users WHERE id=?", (user["id"],))
    log_cli("user_deleted", user=name)
    print("Deleted.")


def cmd_list(a):
    db.init()
    with db.connect() as con:
        print("Users:")
        for u in con.execute("SELECT id, username, is_admin FROM users ORDER BY id"):
            if u["is_admin"]:
                seen = "ALL (admin)"
            else:
                seen = ", ".join(db.user_device_ids(con, u["id"])) or "-"
            print(f"  {u['username']:<20} systems: {seen}")
        print("Systems:")
        for d in con.execute("SELECT id, name, max_run_sec FROM devices ORDER BY created_at"):
            print(f"  {d['id']}  {d['name']}  (max water time {d['max_run_sec']} s)")


def cmd_grant(a):
    name = clean_username(a.username)
    db.init()
    with db.connect() as con:
        uid = get_user(con, name)["id"]
        if not con.execute("SELECT 1 FROM devices WHERE id=?", (a.device_id,)).fetchone():
            sys.exit(f"No such system: {a.device_id}")
        con.execute("INSERT OR IGNORE INTO device_access(user_id, device_id) VALUES (?,?)",
                    (uid, a.device_id))
    log_cli("user_access_changed", a.device_id, user=name, change="granted")
    print("Done.")


def cmd_revoke(a):
    name = clean_username(a.username)
    db.init()
    with db.connect() as con:
        uid = get_user(con, name)["id"]
        con.execute("DELETE FROM device_access WHERE user_id=? AND device_id=?", (uid, a.device_id))
    log_cli("user_access_changed", a.device_id, user=name, change="revoked")
    print("Done.")


def cmd_blocked(a):
    db.init()
    with db.connect() as con:
        rows = db.list_blocked(con)
    if not rows:
        print("No blocked addresses.")
        return
    for r in rows:
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(r["blocked_at"]))
        until = "until unblocked" if not r["until"] else \
            "until " + time.strftime("%Y-%m-%d %H:%M", time.localtime(r["until"]))
        print(f"  {r['ip']:<40} blocked {when}, {until}")


def cmd_unblock(a):
    db.init()
    with db.connect() as con:
        if a.ip == "all":
            print(f"Unblocked {db.unblock_all(con)} address(es).")
        elif db.unblock_ip(con, logic.ip_key(a.ip)):   # any address inside a blocked IPv6 /64 works
            print("Unblocked.")
        else:
            sys.exit("That address is not blocked. See: manage.py blocked")
    log_cli("ip_unblocked", ip=a.ip)


def cmd_audit(a):
    """Print the activity log, newest first."""
    db.init()
    with db.connect() as con:
        rows = db.audit_list(con, limit=a.n, device_id=a.device)
    now = time.time()
    for r in rows:
        line = logic.audit_line(r, now)
        when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(r["ts"]))
        print(f"{when}  {logic.clean_text(line['text'])}")
    if not rows:
        print("Nothing recorded yet.")


def cmd_audit_purge(a):
    """Delete activity log entries older than N days (the service also does this on start)."""
    db.init()
    with db.connect() as con:
        n = db.audit_purge(con, time.time() - a.days * 86400)
    print(f"Removed {n} entr{'y' if n == 1 else 'ies'}.")


def load_env(path="/etc/garden/backend.env"):
    """Read the same settings file the service uses (needs to be run as the garden user)."""
    try:
        text = pathlib.Path(path).read_text()
    except OSError:
        return
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def cmd_status(a):
    """What the broker last heard from one controller (also useful while the backend is stopped)."""
    import flash
    db.init()
    with db.connect() as con:
        row = con.execute("SELECT id, name FROM devices WHERE id=?", (a.device_id,)).fetchone()
    if not row:
        sys.exit(f"No such system: {a.device_id}  (see: manage.py list)")
    mqtt = (os.environ.get("GARDEN_MQTT_HOST", "127.0.0.1"), os.environ.get("GARDEN_MQTT_PORT", "1883"),
            os.environ.get("GARDEN_MQTT_USER", "backend"), os.environ.get("GARDEN_MQTT_PASS", ""))
    if not mqtt[3]:
        sys.exit("GARDEN_MQTT_PASS is not set in /etc/garden/backend.env")
    try:
        state, online = flash.read_status(row["id"], *mqtt)
    except flash.FlashError as e:
        sys.exit(str(e))
    print(f"System   : {row['name']} ({row['id']})")
    print(f"Broker says: {online or 'nothing stored'}")
    if not state:
        return
    ts = state.get("ts")
    age = f"{int(time.time() - ts)} s ago" if isinstance(ts, (int, float)) and ts > 1700000000 else "unknown (no clock)"
    print(f"Last report: {age}   (a live controller reports every 30 s)")
    for key, label in (("fw", "Firmware"), ("valve", "Valve"), ("last", "Last reason"), ("uptime", "Uptime (s)"),
                       ("cfgVer", "Settings version"), ("rst", "Last restart"), ("relayOps", "Relay changes since boot"),
                       ("rssi", "Wi-Fi signal"),
                       ("heap", "Free memory")):
        if key in state:
            print(f"{label:<25}: {logic.clean_text(state[key])}")


def cmd_flash(a):
    """Push a new firmware to one controller over the LAN."""
    import flash
    db.init()
    with db.connect() as con:
        row = con.execute("SELECT id, name FROM devices WHERE id=?", (a.device_id,)).fetchone()
    if not row:
        sys.exit(f"No such system: {a.device_id}  (see: manage.py list)")

    mqtt = (os.environ.get("GARDEN_MQTT_HOST", "127.0.0.1"), os.environ.get("GARDEN_MQTT_PORT", "1883"),
            os.environ.get("GARDEN_MQTT_USER", "backend"), os.environ.get("GARDEN_MQTT_PASS", ""))
    try:
        size = flash.check_firmware(a.firmware)
        pubkey = a.pubkey or os.environ.get("GARDEN_SIGN_PUBKEY")
        if pubkey:
            flash.verify_signature(a.firmware, pubkey)
            print(f"Signature OK ({pubkey})")

        if not mqtt[3]:
            raise flash.FlashError("GARDEN_MQTT_PASS is not set in /etc/garden/backend.env (needed to open the "
                                   "controller's update window).")
        espota = pathlib.Path(a.espota or os.environ.get("GARDEN_ESPOTA", flash.DEFAULT_ESPOTA))
        if not espota.is_file():
            raise flash.FlashError(f"espota.py not found at {espota}. Copy it from your Arduino ESP8266 "
                                   "core (folder 'tools') to that path, or pass --espota.")

        current_fw = None
        if a.ip:
            ip = flash.check_target_ip(a.ip)
        else:
            state, online = flash.read_status(row["id"], *mqtt)
            if online != "online":
                raise flash.FlashError("The controller is not online (or has never connected). "
                                       "Power it on, or pass --ip if you know its address.")
            if not state or not state.get("ip"):
                raise flash.FlashError("The controller has not reported its IP address. It needs "
                                       "firmware 0.2.0 or newer flashed over USB once; or pass --ip.")
            ip = flash.check_target_ip(state["ip"])
            current_fw = state.get("fw")

        print(f"System   : {row['name']} ({row['id']})")
        print(f"Address  : {ip}")
        print(f"Firmware : {a.firmware} ({size} bytes)")
        if current_fw:
            print(f"Running  : {logic.clean_text(current_fw)}")
        if a.dry_run:
            print("Dry run. It would ask the controller to open a 5 minute update window with a one-time "
                  "password, then run:\n  " + flash.describe(espota, ip, a.firmware))
            return
        if not a.yes and input("Flash this controller now? The valve must be closed (the controller refuses an update while it is open). [y/N] ").strip().lower() != "y":
            sys.exit("Cancelled.")
        print("Asking the controller to open its update window...")
        ota_password = flash.new_ota_password()
        flash.open_ota_window(row["id"], *mqtt, ota_password)
        cmd = flash.build_command(sys.executable, espota, ip, a.firmware)
        print("Uploading, this takes about a minute...")
        audit_id = log_cli("firmware_flash", row["id"], result="failed",
                           file=os.path.basename(a.firmware), size=size, ip=ip, was=current_fw)
        if flash.run_espota(cmd, ota_password) != 0:
            raise flash.FlashError("The upload failed. If the output above says \"Authentication Failed\", the "
                                   "controller refused the one-time password: it is running firmware older than "
                                   "1.0.24 (flash that once over USB), or a window was already used since its "
                                   "last start (wait a minute and run the command again). If the upload ran to the "
                                   "end and then failed, the usual cause is firmware signed with a different key "
                                   "than the sign_key.h inside the controller. Otherwise check that the controller "
                                   "is on the same network and try again.")

        with db.connect() as con:
            con.execute("UPDATE audit SET result='ok' WHERE id=?", (audit_id,))
        print("Upload finished. Waiting for the controller to restart...")
        if not mqtt[3]:
            return
        for _ in range(9):
            time.sleep(5)
            try:
                state, online = flash.read_status(row["id"], *mqtt, wait_sec=4)
            except flash.FlashError:
                continue
            if online == "online" and state and state.get("uptime", 10 ** 9) < 120:
                print(f"Done. The controller is back and reports firmware {logic.clean_text(state.get('fw', '?'))}.")
                return
        print("The upload finished, but the controller has not reported back yet. "
              "Check the app: the system's info line shows the firmware version.")
    except flash.FlashError as e:
        sys.exit(str(e))
    except PermissionError as e:
        # noyyal-admin runs as the "garden" user, which cannot enter your home folder (it is private).
        sys.exit(f"The tool (it runs as the 'garden' user) cannot read {e.filename or 'that file'}: your home folder is private.\n"
                 "Copy the file to /srv/garden-fw (make it once: sudo install -d -o youruser -g garden -m 750 /srv/garden-fw),\n"
                 "give the full path, and delete it afterwards:\n"
                 "  cp ~/garden_valve.ino.bin.signed /srv/garden-fw/\n"
                 "  noyyal-admin flash <system id> /srv/garden-fw/garden_valve.ino.bin.signed --dry-run")
    except OSError as e:
        sys.exit(f"Could not read the file: {e}")


def main():
    # The same settings file as the service, for EVERY command: otherwise a GARDEN_DB set there would be
    # ignored here, and create-user would write to the default database instead.
    load_env()
    db.DB_PATH = os.environ.get("GARDEN_DB", db.DB_PATH)
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("create-user")
    s.add_argument("username")
    s.add_argument("--admin", action="store_true", help="make this an admin account")
    s.set_defaults(fn=cmd_create_user)

    for name, fn in (("set-password", cmd_set_password), ("promote", cmd_promote),
                     ("demote", cmd_demote), ("delete-user", cmd_delete_user)):
        s = sub.add_parser(name)
        s.add_argument("username")
        s.set_defaults(fn=fn)

    sub.add_parser("list").set_defaults(fn=cmd_list)
    s = sub.add_parser("status", help="what the broker last heard from one controller")
    s.add_argument("device_id")
    s.set_defaults(fn=cmd_status)
    f = sub.add_parser("flash", help="push a SIGNED firmware (.bin.signed) to a controller over the LAN")
    f.add_argument("device_id")
    f.add_argument("firmware", help="the signed file, <sketch>.ino.bin.signed (docs/05)")
    f.add_argument("--ip", help="the controller's LAN address (default: look it up)")
    f.add_argument("--espota", help="path to espota.py")
    f.add_argument("--pubkey", help="your signing PUBLIC key (PEM): check the file's signature before flashing "
                                    "(or set GARDEN_SIGN_PUBKEY)")
    f.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    f.add_argument("--dry-run", action="store_true", help="run every check, but do not upload")
    f.set_defaults(fn=cmd_flash)
    s = sub.add_parser("audit", help="show the activity log (who did what, newest first)")
    s.add_argument("-n", type=int, default=50, help="how many entries (default 50)")
    s.add_argument("--device", help="only this system")
    s.set_defaults(fn=cmd_audit)
    s = sub.add_parser("audit-purge", help="delete activity log entries older than N days")
    s.add_argument("--days", type=int, required=True)
    s.set_defaults(fn=cmd_audit_purge)
    sub.add_parser("blocked", help="list blocked IP addresses").set_defaults(fn=cmd_blocked)
    s = sub.add_parser("unblock", help="unblock an IP address, or 'all'")
    s.add_argument("ip")
    s.set_defaults(fn=cmd_unblock)

    for name, fn in (("grant", cmd_grant), ("revoke", cmd_revoke)):
        s = sub.add_parser(name, help=f"{name} a user's access to a system")
        s.add_argument("username")
        s.add_argument("device_id")
        s.set_defaults(fn=fn)

    args = p.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
