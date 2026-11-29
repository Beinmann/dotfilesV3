"""Tests for the `vet` script (modules/base/.local/bin/vet).

No network: a fake `curl` on PATH records the auth config it was given and
prints a canned Decisions API response. Request bodies are checked via
`--dry-run`.

Run from the repo root:  python3 -m unittest discover tests/vet
"""

import json
import os
import subprocess
import tempfile
import unittest

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
SCRIPT = os.path.join(REPO, "modules", "base", ".local", "bin", "vet")

FAKE_CURL = """#!/bin/sh
cfg=""
while [ $# -gt 0 ]; do
  case "$1" in -K) cfg="$2"; shift 2 ;; *) shift ;; esac
done
[ -n "$cfg" ] && cat "$cfg" >> "$FAKE_CURL_LOG"
cat >/dev/null
printf '%s\\n200 0.12' "$FAKE_CURL_RESPONSE"
"""


def response(label, confidence=1.0):
    probs = {k: 0 for k in ("ok", "suspicious", "block", "unsure")}
    probs[label] = confidence
    return json.dumps({
        "answers": {"verdict": {"type": "choice", "choice": label,
                                "confidence": confidence, "probabilities": probs}},
        "usage": {"cost": 0.00002},
    })


class VetTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.secrets = os.path.join(self.dir, "secrets")
        self.log = os.path.join(self.dir, "curl.log")
        fake = os.path.join(self.dir, "curl")
        with open(fake, "w") as f:
            f.write(FAKE_CURL)
        os.chmod(fake, 0o755)
        self.sample = os.path.join(self.dir, "sample.sh")
        with open(self.sample, "w") as f:
            f.write("echo hello\n")

    def run_vet(self, *args, stdin="", label="ok", env_extra=None, key="sk-or-test"):
        env = {
            "PATH": f"{self.dir}:/usr/bin:/bin",
            "VET_SECRETS_DIR": self.secrets,
            "FAKE_CURL_LOG": self.log,
            "FAKE_CURL_RESPONSE": response(label),
        }
        if key:
            env["OPENROUTER_API_KEY"] = key
        env.update(env_extra or {})
        # new session: no controlling terminal, so a missing key cannot prompt
        return subprocess.run(["bash", SCRIPT, *args], input=stdin, env=env,
                              capture_output=True, text=True, start_new_session=True)

    def body(self, *args, stdin="", env_extra=None):
        r = self.run_vet("--dry-run", *args, stdin=stdin, key=None, env_extra=env_extra)
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = r.stdout.splitlines()
        return json.loads("\n".join(lines[1:]))  # first line is a header

    # --- request body -------------------------------------------------------
    def test_body_has_code_and_default_model(self):
        b = self.body(self.sample)
        self.assertEqual(b["model"], "typesafe/jev-1.13")
        self.assertEqual(b["state"], {"code": "echo hello"})
        self.assertEqual(list(b["questions"]["verdict"]["criteria"]),
                         ["ok", "suspicious", "block", "unsure"])

    def test_model_flag_beats_env(self):
        b = self.body("--model", "vendor/other", self.sample,
                      env_extra={"VET_MODEL": "vendor/env"})
        self.assertEqual(b["model"], "vendor/other")
        self.assertEqual(self.body(self.sample, env_extra={"VET_MODEL": "vendor/env"})["model"],
                         "vendor/env")

    def test_context_flag_and_file(self):
        self.assertEqual(self.body("-c", "prints a greeting", self.sample)["state"]["context"],
                         "prints a greeting")
        ctx = os.path.join(self.dir, "ctx.txt")
        with open(ctx, "w") as f:
            f.write("from a file\n")
        self.assertEqual(self.body("-C", ctx, self.sample)["state"]["context"], "from a file")

    def test_stdin_multiline(self):
        self.assertEqual(self.body(stdin="a=1\nb=2\n")["state"]["code"], "a=1\nb=2")

    # --- errors -------------------------------------------------------------
    def test_unknown_option_exits_4(self):
        self.assertEqual(self.run_vet("--bogus").returncode, 4)

    def test_empty_input_exits_4(self):
        self.assertEqual(self.run_vet(stdin="").returncode, 4)

    def test_unreadable_file_exits_4(self):
        self.assertEqual(self.run_vet(os.path.join(self.dir, "missing")).returncode, 4)

    # --- labels and exit codes ----------------------------------------------
    def test_label_exit_codes(self):
        for label, code in (("ok", 0), ("suspicious", 1), ("block", 2), ("unsure", 3)):
            with self.subTest(label=label):
                r = self.run_vet(self.sample, label=label)
                self.assertEqual(r.returncode, code, r.stderr)

    def test_ok_is_one_quiet_line_with_confidence(self):
        out = self.run_vet(self.sample, label="ok").stdout
        self.assertEqual(len(out.strip().splitlines()), 1)
        self.assertIn("ok", out)
        self.assertIn("confidence 1", out)
        self.assertNotIn("(", out)

    def test_non_ok_shows_probabilities(self):
        out = self.run_vet(self.sample, label="block").stdout
        self.assertIn("BLOCK", out)
        self.assertIn("block 1", out)

    def test_api_error_exits_4(self):
        r = self.run_vet(self.sample, env_extra={"FAKE_CURL_RESPONSE": '{"error":{"message":"bad key"}}'})
        self.assertEqual(r.returncode, 4)
        self.assertIn("bad key", r.stderr)

    # --- key lookup ---------------------------------------------------------
    def write_keyfile(self, key):
        os.makedirs(self.secrets, exist_ok=True)
        with open(os.path.join(self.secrets, "openrouter_api_key"), "w") as f:
            f.write(key + "\n")

    def sent_key(self):
        with open(self.log) as f:
            return f.read()

    def test_env_key_beats_keyfile(self):
        self.write_keyfile("sk-or-from-file")
        self.run_vet(self.sample, key="sk-or-from-env")
        self.assertIn("sk-or-from-env", self.sent_key())
        self.assertNotIn("sk-or-from-file", self.sent_key())

    def test_keyfile_used_without_env(self):
        self.write_keyfile("sk-or-from-file")
        r = self.run_vet(self.sample, key=None)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("sk-or-from-file", self.sent_key())

    def test_no_key_and_no_terminal_exits_4(self):
        self.assertEqual(self.run_vet(self.sample, key=None).returncode, 4)


if __name__ == "__main__":
    unittest.main()
