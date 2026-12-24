import os
import pty
import re
import select
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

DOTFILES = Path(__file__).parents[2] / "modules/base/.config/dotfiles"
NAME = "2000-01-01-000000"


def slug(path):
    return re.sub(r"[^A-Za-z0-9]", "-", os.path.realpath(path))


def snapshot(root):
    """Every path below root, without following symlinks."""
    return {os.path.relpath(os.path.join(d, n), root)
            for d, dirs, files in os.walk(root) for n in dirs + files}


class Home(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.temp = self.home / "Main/Everything/temp"
        self.projects = self.home / ".claude/projects"
        self.temp.mkdir(parents=True)
        self.projects.mkdir(parents=True)
        self.env = {"HOME": str(self.home), "PATH": os.environ["PATH"],
                    "PYTHONDONTWRITEBYTECODE": "1"}

    def write(self, path, text=""):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path


class DiscardTest(Home):
    def session(self, name=NAME):
        d = self.temp / name
        self.write(d / "sub/file", "x")
        self.write(self.temp / f"{name}_phrase.md")
        self.write(self.projects / slug(d) / "s.jsonl", "{}")
        return d

    def discard(self, path):
        return subprocess.run(
            ["python3", str(DOTFILES / "qc_discard.py"), str(path)],
            env=self.env, capture_output=True, text=True)

    def assert_refused(self, path):
        before = snapshot(self.home)
        done = self.discard(path)
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertEqual(snapshot(self.home), before)

    def test_deletes_exactly_this_session(self):
        outside = self.write(self.home / "precious/keep", "x")
        self.session(NAME + "-2")  # neighbours with a longer and a later name
        self.session("2000-01-01-000001")
        before = snapshot(self.home)
        d = self.session()
        (d / "link_dir").symlink_to(outside.parent)
        (d / "link_file").symlink_to(outside)
        done = self.discard(d)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(snapshot(self.home), before)
        self.assertEqual(outside.read_text(), "x")

    def test_refuses_other_dirs(self):
        d = self.session()
        self.write(self.temp / "other/file")
        self.write(self.home / NAME / "file")
        (self.temp / "2000-01-01-000009").symlink_to(d)
        for path in [self.temp, self.home, self.temp / "other", d / "sub",
                     self.home / NAME, self.temp / "2000-01-01-000009",
                     self.temp / "missing", f"{d}/..", ""]:
            with self.subTest(path=path):
                self.assert_refused(path)

    def test_refuses_when_sidecar_has_notes(self):
        d = self.session()
        self.write(self.temp / f"{NAME}_mine.md", "note")
        self.assert_refused(d)


class PromptTest(Home):
    def setUp(self):
        super().setUp()
        fake = self.write(self.home / "bin/claude", """#!/bin/sh
if [ "$1" = -p ]; then echo "Fake phrase"; exit; fi
p="$HOME/.claude/projects/$(pwd -P | sed 's/[^A-Za-z0-9]/-/g')"
mkdir -p "$p"
echo '{"type":"user","message":{"content":"hi"}}' > "$p/s.jsonl"
""")
        fake.chmod(0o755)
        dotfiles = self.home / ".config/dotfiles"
        dotfiles.mkdir(parents=True)
        for name in ("qc_summary.py", "qc_discard.py"):
            (dotfiles / name).symlink_to(DOTFILES / name)
        self.env["PATH"] = f"{fake.parent}:{os.environ['PATH']}"

    def qc(self, answer):
        """Run qc on a terminal, type answer at the prompt; return final cwd."""
        script = f'. "{DOTFILES}/functions.d/base.sh"; qc; pwd > "$HOME/cwd"'
        pid, fd = pty.fork()
        if pid == 0:
            os.execvpe("bash", ["bash", "-c", script], self.env)
        out, sent, end = b"", False, time.time() + 30
        while time.time() < end:
            if not select.select([fd], [], [], 0.1)[0]:
                continue
            try:
                chunk = os.read(fd, 1024)
            except OSError:
                break
            if not chunk:
                break
            out += chunk
            if not sent and b"[Y/n]" in out:
                os.write(fd, answer)
                sent = True
        os.close(fd)
        os.waitpid(pid, 0)
        self.assertTrue(sent, out)
        return Path((self.home / "cwd").read_text().strip())

    def wait_for_sidecar(self):
        for _ in range(100):
            if list(self.temp.glob("*_fake_phrase.md")):
                return
            time.sleep(0.1)
        self.fail("no sidecar")

    def test_no_deletes(self):
        self.assertEqual(self.qc(b"n\n"), self.temp)
        self.assertEqual(list(self.temp.iterdir()), [])
        self.assertEqual(list(self.projects.iterdir()), [])

    def test_everything_else_keeps(self):
        for answer in [b"\n", b"y\n", b"nope\n", b"\x04"]:
            with self.subTest(answer=answer):
                cwd = self.qc(answer)
                self.assertTrue(cwd.is_dir())
                self.assertEqual(cwd.parent, self.temp)
                self.assertTrue((self.projects / slug(cwd)).is_dir())
                self.wait_for_sidecar()
                for p in self.temp.glob("*.md"):
                    p.unlink()


if __name__ == "__main__":
    unittest.main()
