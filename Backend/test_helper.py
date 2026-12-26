"""Tests the shell function that decides how garden-broker-user sets a password (stand-in mosquitto_passwd)."""
import os
import re
import shutil
import stat
import subprocess
import tempfile
import unittest

HELPER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "deploy", "garden-broker-user")


def function_text(name):
    text = open(HELPER).read()
    m = re.search(r"^%s\(\) \{.*?^\}" % name, text, re.S | re.M)
    return m.group(0)


@unittest.skipUnless(shutil.which("bash"), "bash needed")
class StdinDetection(unittest.TestCase):
    def run_with(self, fake_body):
        tmp = tempfile.mkdtemp()
        path = os.path.join(tmp, "mosquitto_passwd")
        with open(path, "w") as f:
            f.write("#!/bin/bash\n" + fake_body)
        os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
        script = function_text("supports_stdin") + "\nsupports_stdin && echo yes || echo no\n"
        out = subprocess.run(["bash", "-c", script], env={"PATH": tmp + ":/usr/bin:/bin"},
                             capture_output=True, text=True).stdout.strip()
        shutil.rmtree(tmp)
        return out

    def test_new_version_with_dash_i(self):
        body = 'if [ "$1" = "-i" ]; then read -r pw; echo "$3:\\$7\\$101\\$x" >> "$2"; exit 0; fi; exit 1\n'
        self.assertEqual(self.run_with(body), "yes")

    def test_old_version_without_dash_i(self):
        self.assertEqual(self.run_with('echo "Error: unknown option -i" >&2; exit 1\n'), "no")

    def test_a_version_that_accepts_the_option_but_stores_nothing(self):
        self.assertEqual(self.run_with("exit 0\n"), "no")


if __name__ == "__main__":
    unittest.main()
