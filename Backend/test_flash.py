"""Run with:  python3 -m unittest -v   (standard library only)"""
import json
import os
import tempfile
import unittest

import flash


def write(tmp, name, size, first=b"\xe9", sig=256):
    """A fake image of `size` bytes of firmware followed by a fake signature block of `sig` bytes
    (then a 4-byte little-endian length of the signature, as the ESP8266 core's signing.py writes it:
    <image> <signature> <uint32 signature length>)."""
    import struct
    path = os.path.join(tmp, name)
    with open(path, "wb") as f:
        f.write(first + b"\x00" * (size - 1))
        if sig:
            f.write(b"\x5a" * sig + struct.pack("<L", sig))
    return path


class SignatureCheck(unittest.TestCase):
    """verify_signature against a real RSA signature made the way signing.py does (SHA-256, PKCS#1 v1.5)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        try:
            from cryptography.hazmat.primitives import hashes, serialization
            from cryptography.hazmat.primitives.asymmetric import padding, rsa
        except ImportError:
            self.skipTest("cryptography not installed")
        import struct
        self.rsa, self.ser, self.hashes, self.padding, self.struct = rsa, serialization, hashes, padding, struct
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.image = b"\xe9" + os.urandom(200_000)

    def tearDown(self):
        self.tmp.cleanup()

    def _pub(self, key, name):
        path = os.path.join(self.tmp.name, name)
        with open(path, "wb") as f:
            f.write(key.public_key().public_bytes(self.ser.Encoding.PEM,
                                                  self.ser.PublicFormat.SubjectPublicKeyInfo))
        return path

    def _signed(self, key, image=None):
        image = image or self.image
        sig = key.sign(image, self.padding.PKCS1v15(), self.hashes.SHA256())
        path = os.path.join(self.tmp.name, "fw.bin.signed")
        with open(path, "wb") as f:
            f.write(image + sig + self.struct.pack("<L", len(sig)))
        return path

    def test_good_signature_passes(self):
        flash.verify_signature(self._signed(self.key), self._pub(self.key, "pub.pem"))

    def test_wrong_key_is_refused(self):
        other = self.rsa.generate_private_key(public_exponent=65537, key_size=2048)
        with self.assertRaises(flash.FlashError) as cm:
            flash.verify_signature(self._signed(other), self._pub(self.key, "pub.pem"))
        self.assertIn("does NOT match", str(cm.exception))

    def test_changed_file_is_refused(self):
        path = self._signed(self.key)
        data = bytearray(open(path, "rb").read())
        data[1000] ^= 1
        open(path, "wb").write(bytes(data))
        with self.assertRaises(flash.FlashError):
            flash.verify_signature(path, self._pub(self.key, "pub.pem"))

    def test_bad_key_file(self):
        bad = os.path.join(self.tmp.name, "bad.pem")
        open(bad, "w").write("not a key")
        with self.assertRaises(flash.FlashError):
            flash.verify_signature(self._signed(self.key), bad)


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
        self.assertEqual(flash.signature_length(struct.pack("<L", 256)), 260)   # signature + length field
        for bad in (0, 3, 63, 1025, 2 ** 31):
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
    def test_password_is_not_on_the_command_line(self):
        cmd = flash.build_command("python3", "/opt/espota.py", "192.168.1.50", "/tmp/fw.bin")
        self.assertEqual(cmd[1], "-I")      # nothing is imported from the current folder
        self.assertEqual(cmd[4:], ["/opt/espota.py", "192.168.1.50", "8266", "/tmp/fw.bin"])   # ESP8266 port
        shown = flash.describe("/opt/espota.py", "192.168.1.50", "/tmp/fw.bin")
        self.assertIn("-a ********", shown)
        self.assertIn("-p 8266", shown)

    def test_the_runner_hands_espota_the_password_and_exit_code(self):
        """Run the real runner against a stand-in espota that reports the arguments it received."""
        import subprocess
        import sys
        tmp = tempfile.mkdtemp()
        fake = os.path.join(tmp, "espota.py")
        with open(fake, "w") as f:
            f.write("import sys, json\n"
                    "open(sys.argv[0] + '.args', 'w').write(json.dumps(sys.argv[1:]))\n"
                    "sys.exit(3 if 'fail' in sys.argv[sys.argv.index('-f') + 1] else 0)\n")
        cmd = flash.build_command(sys.executable, fake, "192.168.1.50", os.path.join(tmp, "fw.bin"))
        self.assertNotIn("s3cret-pass", " ".join(cmd))
        self.assertEqual(flash.run_espota(cmd, "s3cret-pass"), 0)
        args = json.loads(open(fake + ".args").read())
        self.assertEqual(args[:6], ["-i", "192.168.1.50", "-p", "8266", "-a", "s3cret-pass"])
        self.assertEqual(args[6], "-f")
        self.assertEqual(args[8:], ["-r"])      # no "-t": the espota.py of ESP8266 core 3.1.2 refuses it
        cmd = flash.build_command(sys.executable, fake, "192.168.1.50", os.path.join(tmp, "fail.bin"))
        self.assertEqual(flash.run_espota(cmd, "x"), 3)                  # espota's exit code comes through


if __name__ == "__main__":
    unittest.main()
