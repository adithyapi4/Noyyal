"""Run with:  python3 -m unittest -v   (standard library only)"""
import os
import tempfile
import unittest

import flash


def write(tmp, name, size, first=b"\xe9", sig=260):
    """A fake image of `size` bytes of firmware followed by a fake signature block of `sig` bytes
    (the last 4 bytes hold sig, like the ESP8266 core's signing.py writes it)."""
    import struct
    path = os.path.join(tmp, name)
    with open(path, "wb") as f:
        f.write(first + b"\x00" * (size - 1))
        if sig:
            f.write(b"\x5a" * (sig - 4) + struct.pack("<L", sig))
    return path


class Firmware(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_good_signed_image(self):
        path = write(self.tmp.name, "garden_valve.ino.bin.signed", 400_000)
        self.assertEqual(flash.check_firmware(path), 400_260)

    def test_rejects_unsigned_files(self):
        with self.assertRaises(flash.FlashError) as cm:
            flash.check_firmware(write(self.tmp.name, "garden_valve.ino.bin", 400_000, sig=0))
        self.assertIn("signed", str(cm.exception))
        with self.assertRaises(flash.FlashError) as cm:        # right name, but no signature inside
            flash.check_firmware(write(self.tmp.name, "garden_valve.ino.bin.signed", 400_000, sig=0))
        self.assertIn("signature", str(cm.exception))

    def test_rejects_the_usb_only_image(self):
        with self.assertRaises(flash.FlashError) as cm:
            flash.check_firmware(write(self.tmp.name, "garden_valve.ino.with_bootloader.bin.signed", 400_000))
        self.assertIn("with_bootloader", str(cm.exception))

    def test_rejects_wrong_type_size_header_and_missing(self):
        for name, size, first in (("x.elf", 400_000, b"\xe9"), ("x.bin.gz", 400_000, b"\xe9"),
                                  ("tiny.bin.signed", 1000, b"\xe9"),
                                  ("big.bin.signed", flash.MAX_FIRMWARE_BYTES + 1, b"\xe9"),
                                  ("text.bin.signed", 400_000, b"#")):
            with self.assertRaises(flash.FlashError, msg=name):
                flash.check_firmware(write(self.tmp.name, name, size, first))
        with self.assertRaises(flash.FlashError):
            flash.check_firmware(os.path.join(self.tmp.name, "nope.bin.signed"))

    def test_size_limits_apply_to_the_image_without_its_signature(self):
        flash.check_firmware(write(self.tmp.name, "a.bin.signed", flash.MAX_FIRMWARE_BYTES))
        flash.check_firmware(write(self.tmp.name, "b.bin.signed", flash.MIN_FIRMWARE_BYTES))

    def test_signature_length_reader(self):
        import struct
        self.assertEqual(flash.signature_length(struct.pack("<L", 260)), 260)
        for bad in (0, 3, 67, 1029, 2 ** 31):
            self.assertIsNone(flash.signature_length(struct.pack("<L", bad)), msg=bad)
        self.assertIsNone(flash.signature_length(b"ab"))

    def test_one_time_password_is_random_and_long_enough(self):
        a, b = flash.new_ota_password(), flash.new_ota_password()
        self.assertNotEqual(a, b)
        self.assertGreaterEqual(len(a), 16)
        self.assertLessEqual(len(a), 40)       # the firmware accepts 16 to 40 characters


class Target(unittest.TestCase):
    def test_lan_addresses_only(self):
        for ok in ("192.168.1.50", "10.0.0.7", "172.16.4.4", " 192.168.100.200 "):
            flash.check_target_ip(ok)
        for bad in ("8.8.8.8", "100.101.102.103", "127.0.0.1", "127.1.2.3", "169.254.10.10", "0.0.0.0",
                    "224.0.0.1", "::1", "fe80::1", "garden.local", "", None):
            with self.assertRaises(flash.FlashError, msg=repr(bad)):
                flash.check_target_ip(bad)


class Status(unittest.TestCase):
    def test_parse(self):
        text = ('garden/g0123abcd/online online\n'
                'garden/g0123abcd/state {"valve":"off","ip":"192.168.1.50","fw":"0.2.0","uptime":42}\n')
        state, online = flash.parse_status(text)
        self.assertEqual(online, "online")
        self.assertEqual(state["ip"], "192.168.1.50")

    def test_parse_tolerates_junk_and_empty(self):
        self.assertEqual(flash.parse_status(""), (None, None))
        self.assertEqual(flash.parse_status("garden/g1/state not json\nfoo\n"), (None, None))
        self.assertEqual(flash.parse_status("garden/g1/state [1,2]"), (None, None))


class Command(unittest.TestCase):
    def test_command_and_masking(self):
        cmd = flash.build_command("python3", "/opt/espota.py", "192.168.1.50", "s3cret-pass", "/tmp/fw.bin")
        self.assertEqual(cmd[cmd.index("-p") + 1], "8266")           # ESP8266 port, not espota's ESP32 default
        self.assertIn("s3cret-pass", cmd)
        shown = flash.masked(cmd)
        self.assertNotIn("s3cret-pass", shown)
        self.assertIn("-a ********", shown)


if __name__ == "__main__":
    unittest.main()
