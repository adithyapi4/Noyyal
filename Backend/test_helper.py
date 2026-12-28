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


@unittest.skipUnless(shutil.which("bash"), "bash needed")
class DeleteIsRepeatable(unittest.TestCase):
    def run_del(self, passwd_text):
        tmp = tempfile.mkdtemp()
        fake = os.path.join(tmp, "mosquitto_passwd")
        with open(fake, "w") as f:      # a stand-in that fails like the real one when the login is missing
            f.write('#!/bin/bash\n[ "$1" = "-D" ] || exit 2\ngrep -q "^$3:" "$2" || exit 1\ngrep -v "^$3:" "$2" > "$2.n"; mv "$2.n" "$2"\n')
        os.chmod(fake, 0o755)
        pw = os.path.join(tmp, "passwd")
        with open(pw, "w") as f:
            f.write(passwd_text)
        text = open(HELPER).read()
        m = re.search(r"^  del\)\n(.*?)^    how=restart", text, re.S | re.M)
        script = 'PASSWD_FILE="%s"; id=dev-1\nset -e\n%s\necho done\n' % (pw, m.group(1))
        r = subprocess.run(["bash", "-c", script], env={"PATH": tmp + ":/usr/bin:/bin"}, capture_output=True, text=True)
        left = open(pw).read()
        shutil.rmtree(tmp)
        return r.returncode, r.stdout.strip(), left

    def test_present_login_is_removed(self):
        rc, out, left = self.run_del("dev-1:hash\ndev-2:hash\n")
        self.assertEqual((rc, out), (0, "done"))
        self.assertEqual(left, "dev-2:hash\n")

    def test_absent_login_is_not_an_error(self):
        rc, out, left = self.run_del("dev-2:hash\n")
        self.assertEqual((rc, out), (0, "done"))
        self.assertEqual(left, "dev-2:hash\n")


if __name__ == "__main__":
    unittest.main()
