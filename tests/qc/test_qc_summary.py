import importlib.util
import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

SCRIPT = Path(__file__).parents[2] / "modules/base/.config/dotfiles/qc_summary.py"
spec = importlib.util.spec_from_file_location("qc_summary", SCRIPT)
qc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(qc)


def item(role, content, **extra):
    return json.dumps({"type": role, "message": {"content": content}, **extra})


class QcSummaryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.session = self.root / "2000-01-01-000000"

    def names(self):
        return sorted(p.name for p in self.root.glob("*.md"))

    def text(self, *lines):
        path = self.root / "t.jsonl"
        path.write_text("\n".join(lines))
        return qc.session_text(path)

    def test_no_question_gives_no_text(self):
        self.assertEqual(self.text(
            item("user", "<command-name>/exit</command-name>"),
            item("user", "meta", isMeta=True), "not json"), "")

    def test_prompts_and_replies(self):
        self.assertEqual(self.text(
            item("user", "why?"),
            item("assistant", [{"type": "text", "text": "because"}])),
            "user: why?\nassistant: because")

    def test_sidecar_is_replaced_while_empty(self):
        qc.write_sidecar(self.session, "First one.")
        qc.write_sidecar(self.session, "Why rebase/blocks pull?")
        self.assertEqual(self.names(),
                         ["2000-01-01-000000_why_rebase_blocks_pull.md"])

    def test_sidecar_with_notes_is_kept(self):
        note = self.root / "2000-01-01-000000_mine.md"
        note.write_text("note")
        qc.write_sidecar(self.session, "other")
        self.assertEqual(self.names(), [note.name])

    def test_empty_phrase_writes_nothing(self):
        qc.write_sidecar(self.session, " ?! ")
        self.assertEqual(self.names(), [])

    def test_qc_writes_sidecar_after_claude_exits(self):
        home = self.root
        fake = home / "bin/claude"
        fake.parent.mkdir()
        # as a session: save a transcript; with -p: answer with a phrase
        fake.write_text("""#!/bin/sh
if [ "$1" = -p ]; then echo "Fake phrase"; exit; fi
p="$HOME/.claude/projects/$(pwd -P | sed 's/[^A-Za-z0-9]/-/g')"
mkdir -p "$p"
echo '{"type":"user","message":{"content":"hi"}}' > "$p/s.jsonl"
""")
        fake.chmod(0o755)
        dotfiles = home / ".config/dotfiles"
        dotfiles.mkdir(parents=True)
        (dotfiles / "qc_summary.py").symlink_to(SCRIPT)
        env = {"HOME": str(home), "PATH": f"{fake.parent}:{os.environ['PATH']}",
               "PYTHONDONTWRITEBYTECODE": "1"}
        functions = SCRIPT.parent / "functions.d/base.sh"
        subprocess.run(["bash", "-c", f'. "{functions}"; qc'], env=env,
                       check=True, capture_output=True)
        temp = home / "Main/Everything/temp"
        for _ in range(100):
            if list(temp.glob("*_fake_phrase.md")):
                return
            time.sleep(0.1)
        self.fail("no sidecar")


if __name__ == "__main__":
    unittest.main()
