"""Paths and the persistent habit state. Promoted habits stay until dropped: a habit that works makes the
developer's asks stop, so silence must never un-promote it."""
from __future__ import annotations

import fcntl
import json
import os
import re
import tempfile
from contextlib import contextmanager
from pathlib import Path

HOME = Path(os.environ.get("HABITS_HOME", Path.home() / ".claude/agent-habits"))
DATA = HOME / "data"
STATE = HOME / "state.json"
CONFIG = HOME / "config.json"
PROJECTS = HOME / "projects.json"
NOTICE = HOME / "notice.json"
PAIRS = DATA / "pairs.jsonl"
LABELS = DATA / "labels.jsonl"


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-") or "project"


def habit_id(scope: str, project: str | None, category: str) -> str:
    cat = category.removeprefix("new:")
    return f"g.{cat}" if scope == "global" else f"{slug(project)}.{cat}"


def read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def write_json(path: Path, value) -> None:
    """Atomic write, private file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".")
    with os.fdopen(fd, "w") as fh:
        json.dump(value, fh, indent=1, ensure_ascii=False)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def load_state() -> dict:
    state = read_json(STATE, {})
    state.setdefault("version", 1)
    state.setdefault("habits", {})
    return state


def save_state(state: dict) -> None:
    write_json(STATE, state)


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open() as fh:
        return [json.loads(l) for l in fh if l.strip()]


def append_jsonl(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    os.chmod(path, 0o600)


@contextmanager
def run_lock():
    """Yields True for the one process that may read and label chats now (nightly, a catch-up run or setup);
    False if another holds it. The lock is released when the process exits, even if it crashes."""
    HOME.mkdir(parents=True, exist_ok=True)
    HOME.chmod(0o700)  # excerpts of private chats live here
    fh = open(HOME / "run.lock", "w")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        fh.close()
        yield False
        return
    try:
        yield True
    finally:
        fh.close()
