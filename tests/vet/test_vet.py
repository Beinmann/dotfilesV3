"""Tests for the `vet` script (modules/base/.local/bin/vet).

No network: a fake `curl` on PATH records the auth config it was given and
prints a canned Decisions API response. Request bodies are checked via
`--dry-run`.

Run from the repo root:  python3 -m unittest discover tests/vet
"""

import fcntl
import json
import os
import pty
import shutil
import subprocess
import termios
import tempfile
import time
import unittest

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
BIN = os.path.join(REPO, "modules", "base", ".local", "bin")
SCRIPT = os.path.join(BIN, "vet")
GIT_SCRIPT = os.path.join(BIN, "vet-git")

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
        self.xdg = os.path.join(self.dir, "xdg")
        self.log = os.path.join(self.dir, "curl.log")
        fake = os.path.join(self.dir, "curl")
        with open(fake, "w") as f:
            f.write(FAKE_CURL)
        os.chmod(fake, 0o755)
        self.sample = os.path.join(self.dir, "sample.sh")
        with open(self.sample, "w") as f:
            f.write("echo hello\n")

    def run_vet(self, *args, stdin="", label="ok", env_extra=None, key="sk-or-test", cwd=None,
                script=None):
        env = {
            "PATH": f"{self.dir}:/usr/bin:/bin",
            "HOME": self.dir,
            "GIT_CEILING_DIRECTORIES": os.path.dirname(self.dir),
            "VET_SECRETS_DIR": self.secrets,
            "XDG_CONFIG_HOME": self.xdg,
            "FAKE_CURL_LOG": self.log,
            "FAKE_CURL_RESPONSE": response(label),
        }
        if key:
            env["OPENROUTER_API_KEY"] = key
        env.update(env_extra or {})
        # new session: no controlling terminal, so a missing key cannot prompt
        return subprocess.run(["bash", script or SCRIPT, *args], input=stdin, env=env,
                              capture_output=True, text=True, start_new_session=True, cwd=cwd)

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

    # --- git mode -----------------------------------------------------------
    def git(self, repo, *args, date=None):
        env = {"PATH": "/usr/bin:/bin", "HOME": self.dir,
               "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}
        if date:
            env["GIT_COMMITTER_DATE"] = env["GIT_AUTHOR_DATE"] = date
        subprocess.run(["git", *args], cwd=repo, env=env, check=True, capture_output=True)

    def make_repo(self, commits=12):
        """`commits` small commits of app.sh, then one commit that also adds a
        lock file and a binary."""
        repo = os.path.join(self.dir, "repo")
        os.makedirs(repo)
        self.git(repo, "init", "-q", "-b", "main")
        for n in range(commits):
            with open(os.path.join(repo, "app.sh"), "w") as f:
                f.write(f"echo version {n}\n")
            self.git(repo, "add", "-A")
            self.git(repo, "commit", "-q", "-m", f"c{n}")
        with open(os.path.join(repo, "app.sh"), "w") as f:
            f.write("echo final\n")
        with open(os.path.join(repo, "package-lock.json"), "w") as f:
            f.write("{}\n")
        with open(os.path.join(repo, "data.bin"), "wb") as f:
            f.write(b"\x00\x01\x02\x00")
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-q", "-m", "final")
        self.approve(repo)
        return repo

    def approve(self, repo):
        os.makedirs(os.path.join(self.xdg, "vet"), exist_ok=True)
        with open(os.path.join(self.xdg, "vet", "approved-repos"), "a") as f:
            f.write(os.path.realpath(repo) + "\n")

    def headers(self, r):
        return [l for l in r.stdout.splitlines() if l.startswith("--- ")]

    def test_git_default_is_head_and_skips_binary_and_lock(self):
        repo = self.make_repo()
        r = self.run_vet("--git", "--dry-run", cwd=repo, key=None)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self.headers(r)), 1)
        self.assertIn("HEAD:app.sh", r.stdout)
        self.assertIn("+echo final", r.stdout)
        self.assertIn("skipped 2 binary/lock/generated file(s)", r.stderr)

    def make_multi(self):
        repo = self.make_repo(commits=1)
        for n in ("a", "b"):
            with open(os.path.join(repo, f"{n}.sh"), "w") as f:
                f.write(f"echo {n}\n")
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-q", "-m", "two files")
        return repo

    def test_git_multiple_files_one_request_by_default(self):
        repo = self.make_multi()
        r = self.run_vet("--git", "--dry-run", cwd=repo, key=None)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self.headers(r)), 1)
        self.assertIn("HEAD (2 files)", r.stdout)
        self.assertIn("+echo a", r.stdout)
        self.assertIn("+echo b", r.stdout)

    def test_git_per_file_flag_splits_requests(self):
        repo = self.make_multi()
        r = self.run_vet("--git", "--per-file", "--dry-run", cwd=repo, key=None)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self.headers(r)), 2)
        self.assertIn("HEAD:a.sh", r.stdout)
        self.assertIn("HEAD:b.sh", r.stdout)

    def test_git_combined_output_and_hint(self):
        repo = self.make_multi()
        r = self.run_vet("--git", cwd=repo, label="ok")
        self.assertEqual(r.stdout.count("\n"), 1, r.stdout)
        self.assertIn("HEAD (2 files): ", r.stdout)
        r = self.run_vet("--git", cwd=repo, label="suspicious")
        self.assertEqual(r.returncode, 1)
        self.assertIn("--per-file", r.stderr)

    def test_vet_git_direct_and_via_symlink(self):
        repo = self.make_multi()
        r = self.run_vet("--dry-run", cwd=repo, key=None, script=GIT_SCRIPT)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("HEAD (2 files)", r.stdout)
        # symlinked as from ~/.local/bin: the library is found via the real path
        bindir = os.path.join(self.dir, "linkbin")
        os.makedirs(bindir)
        for name in ("vet", "vet-git"):
            os.symlink(os.path.join(BIN, name), os.path.join(bindir, name))
        for name, args in (("vet-git", ()), ("vet", ("--git",))):
            with self.subTest(name=name):
                r = self.run_vet(*args, "--dry-run", cwd=repo, key=None,
                                 script=os.path.join(bindir, name))
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn("HEAD (2 files)", r.stdout)

    def test_git_only_flags_rejected_by_plain_vet(self):
        for flag in ("--per-file", "--combined"):
            self.assertEqual(self.run_vet(flag, self.sample).returncode, 4)

    def test_time_hidden_unless_flag(self):
        r = self.run_vet(self.sample)
        self.assertNotIn("0.12s", r.stdout)
        r = self.run_vet("--time", self.sample)
        self.assertIn("0.12s", r.stdout)

    def test_verbose_shows_all_choices_model_and_cost(self):
        r = self.run_vet(self.sample)
        self.assertNotIn("choices:", r.stdout)
        for flag in ("-v", "--verbose"):
            r = self.run_vet(flag, self.sample)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("choices: ok 1", r.stdout)
            self.assertIn("suspicious 0", r.stdout)
            self.assertIn("cost $2e-05", r.stdout.replace("0.00002", "2e-05"))
            self.assertIn("model ", r.stdout)

    def test_verbose_in_git_mode(self):
        repo = self.make_repo()
        r = self.run_vet("--git", "-v", cwd=repo)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("choices:", r.stdout)

    def test_git_subject_flag_shows_commit_subject(self):
        repo = self.make_repo(commits=2)
        r = self.run_vet("--git", "HEAD~1..HEAD", cwd=repo)
        self.assertEqual(r.returncode, 0, r.stderr)
        subj = subprocess.run(["git", "-C", repo, "log", "-1", "--format=%s"], capture_output=True, text=True).stdout.strip()
        self.assertNotIn(subj, r.stdout)
        for flag in ("-s", "--subject"):
            r = self.run_vet("--git", flag, "HEAD~1..HEAD", cwd=repo)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn(subj, r.stdout)

    def test_per_file_without_git_is_an_error(self):
        self.assertEqual(self.run_vet("--per-file", self.sample).returncode, 4)

    def test_git_from_subdirectory(self):
        repo = self.make_repo()
        sub = os.path.join(repo, "src", "deep")
        os.makedirs(sub)
        with open(os.path.join(sub, "mod.sh"), "w") as f:
            f.write("echo nested\n")
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-q", "-m", "nested")
        r = self.run_vet("--git", "--dry-run", cwd=sub, key=None)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("HEAD:src/deep/mod.sh", r.stdout)
        self.assertIn("+echo nested", r.stdout)

    def test_large_input_is_not_limited_by_argv(self):
        big = os.path.join(tempfile.mkdtemp(), "big.txt")
        with open(big, "w") as f:
            f.write("a" * 400000 + "\n")
        r = self.run_vet("--dry-run", big, key=None)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("Argument list too long", r.stderr)
        self.assertIn("big.txt", r.stdout)

    def test_git_skips_minified_and_long_line_files(self):
        repo = self.make_repo()
        with open(os.path.join(repo, "x.min.js"), "w") as f:
            f.write("var a=1;\n")
        with open(os.path.join(repo, "bundle.js"), "w") as f:
            f.write("var a=" + "1," * 3000 + "0;\n")
        with open(os.path.join(repo, "real.sh"), "w") as f:
            f.write("echo real\n")
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-q", "-m", "gen")
        r = self.run_vet("--git", "--dry-run", cwd=repo, key=None)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self.headers(r)), 1)
        self.assertIn("HEAD:real.sh", r.stdout)
        self.assertIn("skipped 2 binary/lock/generated file(s)", r.stderr)

    def test_git_revision_spellings(self):
        repo = self.make_repo()
        for rev, expect in (("HEAD", "echo final"), ("HEAD~", "echo version 11"),
                            ("HEAD~~", "echo version 10"), ("HEAD~10", "echo version 2"),
                            ("main", "echo final")):
            with self.subTest(rev=rev):
                r = self.run_vet("--git", rev, "--dry-run", cwd=repo, key=None)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn(f"{rev}:app.sh", r.stdout)
                self.assertIn(f"+{expect}", r.stdout)

    def test_git_range_is_one_request_per_commit_oldest_first(self):
        repo = self.make_repo()
        r = self.run_vet("--git", "HEAD~3..HEAD", "--dry-run", cwd=repo, key=None)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self.headers(r)), 3)
        self.assertLess(r.stdout.index("+echo version 10"), r.stdout.index("+echo version 11"))
        self.assertLess(r.stdout.index("+echo version 11"), r.stdout.index("+echo final"))

    def test_git_several_revs(self):
        repo = self.make_repo()
        r = self.run_vet("--git", "HEAD~2", "HEAD", "--dry-run", cwd=repo, key=None)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self.headers(r)), 2)
        self.assertIn("HEAD~2:app.sh", r.stdout)
        self.assertIn("HEAD:app.sh", r.stdout)

    def test_git_multi_commit_labels_and_overall_line(self):
        repo = self.make_repo()
        r = self.run_vet("--git", "HEAD~2..HEAD", cwd=repo, label="ok")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.count("\n"), 3, r.stdout)
        self.assertIn("overall (2 commits): ", r.stdout)
        r = self.run_vet("--git", "HEAD~2..HEAD", cwd=repo, label="block")
        self.assertEqual(r.returncode, 2)
        self.assertIn("overall (2 commits): BLOCK", r.stdout)

    def test_git_single_rev_has_no_overall_line(self):
        repo = self.make_repo()
        r = self.run_vet("--git", cwd=repo)
        self.assertNotIn("overall", r.stdout)

    def test_git_combined_several_revs_is_one_request(self):
        repo = self.make_repo()
        r = self.run_vet("--git", "HEAD~2..HEAD", "--combined", "--dry-run", cwd=repo, key=None)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self.headers(r)), 1)
        self.assertIn("-echo version 10", r.stdout)
        self.assertIn("+echo final", r.stdout)
        r = self.run_vet("--git", "HEAD~2", "HEAD", "--combined", "--dry-run", cwd=repo, key=None)
        self.assertEqual(len(self.headers(r)), 1)
        self.assertIn("2 commits", r.stdout)
        self.assertIn("+echo version 10", r.stdout)
        self.assertIn("+echo final", r.stdout)

    def make_big(self):
        repo = self.make_repo(commits=1)
        for n in ("a", "b"):
            with open(os.path.join(repo, f"{n}.sh"), "w") as f:
                f.write("".join(f"echo {n} line {i}\n" for i in range(1500)))
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-q", "-m", "big")
        return repo

    def test_git_big_commit_only_warns(self):
        repo = self.make_big()
        r = self.run_vet("--git", "--dry-run", cwd=repo, key=None)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self.headers(r)), 1)  # no automatic per-file split
        self.assertNotIn("checking per file", r.stderr)
        self.assertIn("long-input mode", r.stderr)

    def test_git_big_commit_per_file_on_request(self):
        repo = self.make_big()
        r = self.run_vet("--git", "--per-file", "--dry-run", cwd=repo, key=None)
        self.assertEqual(len(self.headers(r)), 2)

    def test_combined_errors(self):
        repo = self.make_repo()
        self.assertEqual(self.run_vet("--combined", self.sample).returncode, 4)
        self.assertEqual(self.run_vet("--git", "--combined", "--per-file", cwd=repo).returncode, 4)
        self.assertEqual(self.run_vet("--git", "HEAD..HEAD", cwd=repo).returncode, 4)

    def test_git_merge_commit_diffs_against_first_parent(self):
        repo = self.make_repo(commits=2)
        self.git(repo, "checkout", "-q", "-b", "feature")
        with open(os.path.join(repo, "feature.sh"), "w") as f:
            f.write("echo from feature\n")
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-q", "-m", "feature work")
        self.git(repo, "checkout", "-q", "main")
        self.git(repo, "merge", "-q", "--no-ff", "-m", "merge feature", "feature")
        r = self.run_vet("--git", "--dry-run", cwd=repo, key=None)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self.headers(r)), 1)
        self.assertIn("HEAD:feature.sh", r.stdout)
        self.assertIn("+echo from feature", r.stdout)

    def test_git_before_other_options(self):
        repo = self.make_repo()
        r = self.run_vet("--git", "-c", "release prep", "--dry-run", cwd=repo, key=None)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("release prep", r.stdout)
        self.assertIn("HEAD:app.sh", r.stdout)

    def test_git_label_and_exit_code(self):
        repo = self.make_repo()
        r = self.run_vet("--git", "HEAD~", cwd=repo, label="block")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("HEAD~:app.sh: BLOCK", r.stdout)

    def test_git_errors_exit_4(self):
        repo = self.make_repo(commits=1)
        self.assertEqual(self.run_vet("--git", "no-such-rev", cwd=repo).returncode, 4)
        self.assertEqual(self.run_vet("--git", "HEAD~50", cwd=repo).returncode, 4)
        self.assertEqual(self.run_vet("--git", self.sample, cwd=repo).returncode, 4)
        self.assertEqual(self.run_vet("--git", cwd=self.dir).returncode, 4)  # not a repo
        self.assertEqual(self.run_vet("--git", "HEAD", "--", self.sample, cwd=repo).returncode, 4)

    # --- date selection -----------------------------------------------------
    def make_dated(self, ages):
        """one commit per entry of `ages` (seconds ago), made oldest first;
        commit n adds file f<n>.sh. Returns the repo."""
        repo = os.path.join(self.dir, "repo")
        os.makedirs(repo)
        self.git(repo, "init", "-q", "-b", "main")
        now = int(time.time())
        for n, age in enumerate(sorted(ages, reverse=True)):
            with open(os.path.join(repo, f"f{n}.sh"), "w") as f:
                f.write(f"echo n{n}\n")
            self.git(repo, "add", "-A")
            self.git(repo, "commit", "-q", "-m", f"c{n}", date=f"{now - age} +0000")
        self.approve(repo)
        return repo

    MIN, HOUR, DAY = 60, 3600, 86400

    def sel(self, repo, *args, **kw):
        kw.setdefault("key", None)
        return self.run_vet("--dry-run", *args, cwd=repo, script=GIT_SCRIPT, **kw)

    def test_since_shorthand_units(self):
        repo = self.make_dated([30 * self.MIN, 3 * self.HOUR, 2 * self.DAY, 10 * self.DAY])
        for when, expect in (("90m", ["f3"]), ("5h", ["f2", "f3"]), ("3d", ["f1", "f2", "f3"]),
                             ("2w", ["f0", "f1", "f2", "f3"]), ("1w", ["f1", "f2", "f3"])):
            with self.subTest(when=when):
                r = self.sel(repo, "--since", when)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(len(self.headers(r)), len(expect), r.stdout)
                for f in expect:
                    self.assertIn(f"{f}.sh", r.stdout)
                self.assertIn(f"{len(expect)} commit(s) match", r.stderr)

    def test_since_until_window_oldest_first(self):
        repo = self.make_dated([30 * self.MIN, 3 * self.HOUR, 2 * self.DAY, 10 * self.DAY])
        r = self.sel(repo, "--since", "3d", "--until", "1h")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self.headers(r)), 2, r.stdout)  # f1 (2d) and f2 (3h)
        self.assertLess(r.stdout.index("f1.sh"), r.stdout.index("f2.sh"))
        self.assertNotIn("f3.sh", r.stdout)
        self.assertNotIn("f0.sh", r.stdout)

    def test_since_git_spellings(self):
        repo = self.make_dated([30 * self.MIN, 2 * self.DAY, 10 * self.DAY])
        for when in ("yesterday", "5 days ago", "2020-01-01"):
            with self.subTest(when=when):
                r = self.sel(repo, "--since", when)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn("f2.sh", r.stdout)
        self.assertEqual(len(self.headers(self.sel(repo, "--since", "yesterday"))), 1)
        self.assertEqual(len(self.headers(self.sel(repo, "--since", "5 days ago"))), 2)
        self.assertEqual(len(self.headers(self.sel(repo, "--since", "2020-01-01"))), 3)

    def test_window_filters_given_revs_and_ranges(self):
        repo = self.make_dated([30 * self.MIN, 3 * self.HOUR, 2 * self.DAY, 10 * self.DAY])
        # commits f0..f3 are 10d, 2d, 3h, 30m old
        r = self.sel(repo, "--since", "1d", "HEAD~1")  # history of HEAD~1 within a day: f2 only
        self.assertEqual(len(self.headers(r)), 1, r.stdout)
        self.assertIn("f2.sh", r.stdout)
        r = self.sel(repo, "--since", "1d", "HEAD~3..HEAD")  # range f1..f3 within a day: f2, f3
        self.assertEqual(len(self.headers(r)), 2, r.stdout)
        self.assertNotIn("f1.sh", r.stdout)

    def test_window_skips_merges_and_combined_works(self):
        repo = self.make_dated([3 * self.HOUR, 2 * self.HOUR])
        self.git(repo, "checkout", "-q", "-b", "feature")
        with open(os.path.join(repo, "feat.sh"), "w") as f:
            f.write("echo feat\n")
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-q", "-m", "feat", date=f"{int(time.time()) - 3600} +0000")
        self.git(repo, "checkout", "-q", "main")
        self.git(repo, "merge", "-q", "--no-ff", "-m", "merge", "feature", date=f"{int(time.time()) - 1800} +0000")
        r = self.sel(repo, "--since", "1d")
        self.assertIn("3 commit(s) match", r.stderr)  # merge not counted
        r = self.sel(repo, "--since", "1d", "--combined")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self.headers(r)), 1)
        self.assertIn("3 commits", r.stdout)

    def test_all_flag_uses_every_branch(self):
        repo = self.make_dated([3 * self.HOUR, 2 * self.HOUR])
        self.git(repo, "checkout", "-q", "-b", "side")
        with open(os.path.join(repo, "side.sh"), "w") as f:
            f.write("echo side\n")
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-q", "-m", "side", date=f"{int(time.time()) - 600} +0000")
        self.git(repo, "checkout", "-q", "main")
        r = self.sel(repo, "--since", "1d")
        self.assertNotIn("side.sh", r.stdout)
        r = self.sel(repo, "--since", "1d", "--all")
        self.assertIn("side.sh", r.stdout)
        self.assertIn("3 commit(s) match", r.stderr)
        self.assertEqual(self.sel(repo, "--all", "HEAD").returncode, 4)

    def test_empty_window_exits_4(self):
        repo = self.make_dated([10 * self.DAY])
        r = self.sel(repo, "--since", "1h")
        self.assertEqual(r.returncode, 4)
        self.assertIn("no commits match", r.stderr)
        r = self.sel(repo, "--until", "20d")
        self.assertEqual(r.returncode, 4)

    def test_bad_shorthand_exits_4(self):
        repo = self.make_dated([self.HOUR])
        for opt in ("--since", "--until"):
            for bad in ("5x", "2H", "3y"):
                with self.subTest(opt=opt, bad=bad):
                    r = self.sel(repo, opt, bad)
                    self.assertEqual(r.returncode, 4)
                    self.assertIn("bad time shorthand", r.stderr)
        self.assertEqual(self.sel(repo, "--since").returncode, 4)

    def test_cap_refuses_without_terminal_and_yes_skips(self):
        repo = self.make_dated([n * self.MIN for n in range(1, 13)])
        r = self.run_vet("--since", "1d", cwd=repo, script=GIT_SCRIPT)
        self.assertEqual(r.returncode, 4)
        self.assertIn("12 commit(s) match", r.stderr)
        self.assertIn("--yes", r.stderr)
        self.assertFalse(os.path.exists(self.log))  # nothing sent
        r = self.run_vet("--since", "1d", "--yes", cwd=repo, script=GIT_SCRIPT)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("overall (12 commits)", r.stdout)
        # exactly at the cap needs no confirmation
        r = self.run_vet("--since", "10m", cwd=repo, script=GIT_SCRIPT)  # at most 10 commits
        self.assertEqual(r.returncode, 0, r.stderr)
        # not asked when only a dry run
        self.assertEqual(self.sel(repo, "--since", "1d").returncode, 0)

    def run_with_tty(self, answer, *args, cwd):
        master, slave = pty.openpty()
        env = {"PATH": f"{self.dir}:/usr/bin:/bin", "HOME": self.dir,
               "GIT_CEILING_DIRECTORIES": os.path.dirname(self.dir),
               "VET_SECRETS_DIR": self.secrets, "XDG_CONFIG_HOME": self.xdg,
               "FAKE_CURL_LOG": self.log,
               "FAKE_CURL_RESPONSE": response("ok"), "OPENROUTER_API_KEY": "sk-or-test"}
        def ctty():
            os.setsid()
            fcntl.ioctl(slave, termios.TIOCSCTTY, 0)
        p = subprocess.Popen(["bash", GIT_SCRIPT, *args], cwd=cwd, env=env, stdin=slave,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                             preexec_fn=ctty)
        os.close(slave)
        os.write(master, (answer + "\n").encode())
        out, err = p.communicate(timeout=30)
        os.close(master)
        return p.returncode, out, err

    def test_cap_prompt_on_terminal(self):
        repo = self.make_dated([n * self.MIN for n in range(1, 13)])
        code, out, err = self.run_with_tty("y", "--since", "1d", cwd=repo)
        self.assertEqual(code, 0, err)
        self.assertIn("12 commits would be sent", err)
        self.assertIn("overall (12 commits)", out)
        code, out, err = self.run_with_tty("n", "--since", "1d", cwd=repo)
        self.assertEqual(code, 4)
        self.assertNotIn("overall", out)

    # --- secret scan --------------------------------------------------------
    # Fake secrets are built from fragments so this file holds no key-like literal.
    @staticmethod
    def fakes():
        a = "A1b2C3d4E5f6G7h8I9j0"
        return {
            "private key block": "-----" + "BEGIN RSA PRIV" + "ATE KEY-----",
            "API key (sk-...)": "k = " + "s" + "k-" + "or-v1-" + a + a,
            "AWS access key id": "id = " + "AK" + "IA" + "ABCDEFGHIJKLMNOP",
            "GitHub token": "t = " + "gh" + "p_" + a + a[:16],
            "Slack token": "t = " + "xo" + "xb-" + "1234567890-" + "abcdefghij",
            "Google API key": "k = " + "AI" + "za" + "SyA1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p",
            "JWT": "t = " + "ey" + "JhbGciOiJIUzI1NiJ9." + "ey" + "Jzb21lIjoiZGF0YSJ9." + "abc123DEF456",
            "secret-like assignment": "pass" + "word = " + '"hunter22hunter"',
        }

    def test_secret_scan_blocks_each_kind_and_hides_value(self):
        for kind, text in self.fakes().items():
            with self.subTest(kind=kind):
                if os.path.exists(self.log):
                    os.remove(self.log)
                f = os.path.join(self.dir, "leaky.txt")
                with open(f, "w") as fh:
                    fh.write("# header\nok line\n" + text + "\n")
                r = self.run_vet(f)
                self.assertEqual(r.returncode, 4, r.stderr)
                self.assertIn("leaky.txt:3", r.stderr)
                self.assertIn(kind, r.stderr)
                self.assertNotIn(text.split("= ")[-1].strip('"'), r.stderr)
                self.assertFalse(os.path.exists(self.log))  # nothing sent
                self.assertEqual(self.run_vet("--dry-run", f, key=None).returncode, 4)
                ok = self.run_vet("--allow-secrets", f)
                self.assertEqual(ok.returncode, 0, ok.stderr)

    def test_secret_scan_env_style_and_stdin(self):
        r = self.run_vet(stdin="DB_PASS" + "WORD=s3cr3tvalue99\n")
        self.assertEqual(r.returncode, 4)
        self.assertIn("input:1", r.stderr)
        self.assertNotIn("s3cr3tvalue99", r.stderr)

    def test_secret_scan_ignores_placeholders_and_plain_code(self):
        k = "pass" + "word"
        text = "\n".join([
            f"{k} = ''", f"{k} = xxxxxxxxxxxx", f"{k}: <your-{k}>", f"{k}=${{PW_FROM_ENV}}",
            f"{k} = os.environ['X_SECRET']", f"{k} = getpass()", f"{k} = args.{k}",
            "token = " + "sk-" + "xxxxxxxxxxxxxxxxxxxxxxxx", "tokenizer = something_long_enough",
            "max_token_count = 100000000", "risk-assessment-of-the-whole-system-here",
        ]) + "\n"
        r = self.run_vet(stdin=text)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_secret_scan_git_only_added_lines(self):
        repo = self.make_repo(commits=1)
        leak = "pass" + "word = " + '"hunter22hunter"'
        with open(os.path.join(repo, "cfg.py"), "w") as f:
            f.write("a = 1\n" + leak + "\nb = 2\n")
        self.git(repo, "add", "-A"); self.git(repo, "commit", "-q", "-m", "add cfg")
        r = self.run_vet("--git", "--dry-run", cwd=repo, key=None)
        self.assertEqual(r.returncode, 4)
        self.assertIn("HEAD:cfg.py:2", r.stderr)
        self.assertNotIn("hunter22hunter", r.stderr)
        self.assertNotIn("--- HEAD", r.stdout)
        self.assertEqual(self.run_vet("--git", "--allow-secrets", "--dry-run", cwd=repo,
                                      key=None).returncode, 0)
        # the next commit removes the line: removed lines do not count
        with open(os.path.join(repo, "cfg.py"), "w") as f:
            f.write("a = 1\nb = 2\n")
        self.git(repo, "add", "-A"); self.git(repo, "commit", "-q", "-m", "drop leak")
        r = self.run_vet("--git", "--dry-run", cwd=repo, key=None)
        self.assertEqual(r.returncode, 0, r.stderr)

    # --- path denylist ------------------------------------------------------
    DENIED = [".env", ".env.local", "server.pem", "my.key", "id_rsa", "id_rsa.pub",
              "id_ed25519", "vault.kdbx", "cert.p12", "cert.pfx", "aws-credentials.txt",
              "secrets/app.txt", "deep/Secrets/x.txt"]

    def test_plain_vet_refuses_denied_paths(self):
        for name in self.DENIED:
            with self.subTest(name=name):
                f = os.path.join(self.dir, "w", name)
                os.makedirs(os.path.dirname(f), exist_ok=True)
                with open(f, "w") as fh:
                    fh.write("echo hello\n")
                if os.path.exists(self.log):
                    os.remove(self.log)
                r = self.run_vet(f)
                self.assertEqual(r.returncode, 4, r.stderr)
                self.assertIn("--allow-secrets", r.stderr)
                self.assertFalse(os.path.exists(self.log))
                self.assertEqual(self.run_vet("--allow-secrets", f).returncode, 0)

    def test_git_skips_denied_paths_and_vetignore(self):
        repo = self.make_repo(commits=1)
        for name in (".env", "keys/server.pem", "secrets/a.txt", "notes.sql", "private/x.sh",
                     "config/prod.yml", "config/dev.yml"):
            f = os.path.join(repo, name)
            os.makedirs(os.path.dirname(f), exist_ok=True)
            with open(f, "w") as fh:
                fh.write("echo " + name.replace("/", "_").replace(".", "_") + "\n")
        with open(os.path.join(repo, ".vetignore"), "w") as f:
            f.write("# comment\n\n*.sql\nprivate/\n/config/prod.yml\n")
        self.git(repo, "add", "-A"); self.git(repo, "commit", "-q", "-m", "more")
        r = self.run_vet("--git", "--per-file", "--dry-run", cwd=repo, key=None)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(sorted(h.split()[1] for h in self.headers(r)),
                         ["HEAD:.vetignore", "HEAD:config/dev.yml"])
        self.assertIn("skipped 6 binary/lock/generated file(s)", r.stderr)

    def test_vetignore_applies_to_plain_vet(self):
        repo = os.path.join(self.dir, "r2")
        os.makedirs(repo)
        self.git(repo, "init", "-q", "-b", "main")
        with open(os.path.join(repo, ".vetignore"), "w") as f:
            f.write("*.sql\n")
        f = os.path.join(repo, "q.sql")
        with open(f, "w") as fh:
            fh.write("select 1;\n")
        r = self.run_vet(f)
        self.assertEqual(r.returncode, 4)
        self.assertIn(".vetignore", r.stderr)
        self.assertEqual(self.run_vet(self.sample).returncode, 0)

    # --- first-use repo approval --------------------------------------------
    def unapprove(self):
        shutil.rmtree(os.path.join(self.xdg, "vet"), ignore_errors=True)

    def test_git_unapproved_repo_refused_without_terminal(self):
        repo = self.make_repo(commits=1)
        self.unapprove()
        for extra in ([], ["--yes"]):
            r = self.run_vet("--git", *extra, cwd=repo)
            self.assertEqual(r.returncode, 4)
            self.assertIn("--approve-repo", r.stderr)
            self.assertIn("approved-repos", r.stderr)
            self.assertFalse(os.path.exists(self.log))  # nothing sent
        # a dry run needs no approval and records nothing
        self.assertEqual(self.run_vet("--git", "--dry-run", cwd=repo, key=None).returncode, 0)
        self.assertFalse(os.path.exists(os.path.join(self.xdg, "vet", "approved-repos")))

    def test_git_approve_repo_flag_records_and_sticks(self):
        repo = self.make_repo(commits=1)
        self.unapprove()
        r = self.run_vet("--git", "--approve-repo", cwd=repo)
        self.assertEqual(r.returncode, 0, r.stderr)
        listing = os.path.join(self.xdg, "vet", "approved-repos")
        with open(listing) as f:
            self.assertEqual(f.read().splitlines(), [os.path.realpath(repo)])
        self.assertEqual(os.stat(os.path.dirname(listing)).st_mode & 0o777, 0o700)
        self.assertEqual(self.run_vet("--git", cwd=repo).returncode, 0)  # no flag needed now
        # a subdirectory counts as the same repo
        sub = os.path.join(repo, "sub")
        os.makedirs(sub)
        self.assertEqual(self.run_vet("--git", cwd=sub).returncode, 0)

    def test_git_approval_prompt_on_terminal(self):
        repo = self.make_repo(commits=1)
        self.unapprove()
        code, out, err = self.run_with_tty("n", cwd=repo)
        self.assertEqual(code, 4)
        self.assertIn("send this repo's code", err)
        self.assertFalse(os.path.exists(self.log))
        self.assertFalse(os.path.exists(os.path.join(self.xdg, "vet", "approved-repos")))
        code, out, err = self.run_with_tty("y", cwd=repo)
        self.assertEqual(code, 0, err)
        self.assertIn("ok", out)
        self.assertTrue(self.run_vet("--git", cwd=repo).returncode == 0)

    def test_plain_vet_needs_no_repo_approval(self):
        self.unapprove()
        self.assertEqual(self.run_vet(self.sample).returncode, 0)

    # --- request summary ----------------------------------------------------
    def test_summary_line_on_stderr_before_sending(self):
        r = self.run_vet(self.sample)
        self.assertIn("vet: sending 1 file(s), 0.0 KB to openrouter.ai (typesafe/jev-1.13)", r.stderr)
        self.assertNotIn("sending", r.stdout)
        self.assertNotIn("sk-or-test", r.stderr)
        self.assertNotIn("sending", self.run_vet("--dry-run", self.sample, key=None).stderr)
        repo = self.make_multi()
        r = self.run_vet("--git", cwd=repo)
        self.assertIn("vet: sending 2 file(s),", r.stderr)
        r = self.run_vet("--git", "--combined", cwd=repo)
        self.assertIn("vet: sending 2 file(s),", r.stderr)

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
