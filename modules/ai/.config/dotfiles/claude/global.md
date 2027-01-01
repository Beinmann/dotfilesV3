# Global agent instructions

Imported into `~/.claude/CLAUDE.md` by the `ai` dotfiles module. A project's
own instructions win over anything here (E3).

## The Everything system

- **E1:** `~/Main/Everything` is a flat store where things are found by name or
  tag instead of by where they were placed. Each entry is a directory named
  only by its ID, `<yy><seq>[-suffix]`, so its path stays stable. An empty
  sidecar `.md` next to it holds the name and tags in its filename:
  `<id>_<description>[_@tag...].md`. Refer to entries by their full ID,
  including the year: up to 2026 numbers restarted each year, so low ones repeat.
- **E2:** An entry can be almost anything: a single text file or image, a
  collection, a backup, a VM directory with its own nested Everything
  directory, or a project. Don't assume it is a project. If it is one, it is
  often a private outer repo (tickets, logs, ideas) around an inner code repo
  that may be public. Nothing private goes into the inner one.
- **E3:** In a project, read its `CLAUDE.md` or README first.
- **E4:** Set a finished ticket to `testing`. Only I mark it `done`.
- **E5:** Read what the task needs. Create an entry (`everything new`), or
  rename, move, merge or delete an entry or its sidecar, only when I ask.
  Don't tidy up loose or odd-looking content.

## Working rules

- **R1:** Say what was really run and what was only simulated or is untested,
  and give the manual check still needed.
- **R2:** Check the real state (repo, remote, pushed or not, installed tools,
  paths, docs) before claiming it.
- **R3:** If a request reads two ways, ask before building. If a bug's cause
  is a guess, say so.
- **R4:** Build the smallest thing that does it: no unasked options, logging,
  UI or analysis. Check first whether it already exists.
- **R5:** Stage only your own files and leave my uncommitted work alone.
- **R6:** Run tests before committing or merging, and report failures, flaky
  ones too. Where the full suite takes minutes and the project allows it, run
  the related tests and say the full run was skipped.
- **R7:** Test against temporary state, never my real config or a running
  instance.
- **R8:** Say where a command runs (machine, directory) and what restart or
  sync makes a change take effect.
- **R9:** Run tests in proportion to the change.
- **R10:** Stop only processes you started, never with a broad `pkill`.
- **R11:** Commit regularly without asking. In public or future-public repos,
  commit no sensitive data and no personal details such as my name or address
  (email and username are fine).
