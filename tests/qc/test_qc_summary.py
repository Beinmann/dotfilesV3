import importlib.util
import json
import tempfile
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


if __name__ == "__main__":
    unittest.main()
