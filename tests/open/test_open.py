"""Tests for the detached `open` function in modules/base functions.d/base.sh.

Run from the repo root:  python3 -m unittest discover tests/open
"""

import os
import shutil
import subprocess
import tempfile
import time
import unittest

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
FUNCS = os.path.join(REPO, "modules/base/.config/dotfiles/functions.d/base.sh")


class OpenTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.bin = os.path.join(self.tmp, "bin")
        os.makedirs(self.bin)
        self.record = os.path.join(self.tmp, "record")

    def stub(self):
        path = os.path.join(self.bin, "xdg-open")
        with open(path, "w") as f:
            f.write('#!/bin/sh\necho "out $1"\necho "err $1" >&2\n'
                    f'echo "$1" >> "{self.record}"\nsleep 1\n')
        os.chmod(path, 0o755)

    def run_open(self, args, path):
        env = {"PATH": path, "HOME": self.tmp}
        start = time.time()
        r = subprocess.run(
            [shutil.which("bash"), "-c", f'. "{FUNCS}"; open {args}'],
            env=env, capture_output=True, text=True, timeout=10)
        return r, time.time() - start

    def test_detached_and_silent(self):
        self.stub()
        r, elapsed = self.run_open('"a b" c', f"{self.bin}:/usr/bin:/bin")
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))
        self.assertLess(elapsed, 0.9)
        time.sleep(1.5)
        with open(self.record) as f:
            self.assertEqual(sorted(f.read().splitlines()), ["a b", "c"])

    def test_default_is_current_dir(self):
        self.stub()
        self.run_open("", f"{self.bin}:/usr/bin:/bin")
        time.sleep(1.5)
        with open(self.record) as f:
            self.assertEqual(f.read().splitlines(), ["."])

    def test_missing_xdg_open(self):
        empty = os.path.join(self.tmp, "empty")
        os.makedirs(empty)
        r, _ = self.run_open(". ; echo rc=$?", empty)
        self.assertIn("xdg-open not found", r.stderr)
        self.assertIn("rc=1", r.stdout)


if __name__ == "__main__":
    unittest.main()
