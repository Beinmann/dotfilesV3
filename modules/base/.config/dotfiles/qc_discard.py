#!/usr/bin/env python3
"""Delete one `qc` session.

Usage: qc_discard.py <session dir>

Deletes exactly: the session dir, its empty "<dir>_<phrase>.md" sidecars and
the folder claude keeps for that dir (transcripts, memory). Deletes nothing and
exits 1 if the dir is not a qc session dir, a sidecar holds notes, or something
is mounted inside.
"""

import os
import re
import shutil
import sys
from pathlib import Path

NAME = re.compile(r"\d{4}-\d{2}-\d{2}-\d{6}(-\d+)?")


def targets(session_dir: Path) -> tuple[Path, list[Path], Path]:
    """What to delete: session dir, sidecars, claude's folder. Exits if unsure."""
    temp = Path.home() / "Main/Everything/temp"
    if session_dir.is_symlink() or not session_dir.is_dir():
        sys.exit(f"not a directory: {session_dir}")
    real = session_dir.resolve()
    if real.parent != temp.resolve() or not NAME.fullmatch(real.name):
        sys.exit(f"not a qc session dir: {session_dir}")
    for root, dirs, files in os.walk(real):
        for path in [root, *(os.path.join(root, n) for n in dirs + files)]:
            if os.path.ismount(path):
                sys.exit(f"something is mounted at {path}")
    sidecars = sorted(real.parent.glob(f"{real.name}_*.md"))
    for note in sidecars:
        if note.is_symlink() or not note.is_file() or note.stat().st_size:
            sys.exit(f"{note.name} holds notes of yours")
    config = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    project = config / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(real))
    return real, sidecars, project


def main() -> None:
    session_dir, sidecars, project = targets(Path(sys.argv[1]))
    if project.is_dir() and not project.is_symlink():
        shutil.rmtree(project)
    for note in sidecars:
        note.unlink()
    shutil.rmtree(session_dir)  # removes symlinks inside, not what they point to
    print(f"Deleted {session_dir.name}")


if __name__ == "__main__":
    main()
