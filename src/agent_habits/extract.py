"""Read new pairs from every source (each agent's own logs, or a T3 Code database) and store them."""
from __future__ import annotations

import importlib
import json
import os
import re
from datetime import datetime, timezone, timedelta
from pathlib import Path

from . import config, history
from .store import read_jsonl


SOURCES = {"claude-code": "claude_projects", "codex": "codex_sessions", "opencode": "opencode_db",
           "gemini": "gemini_tmp", "openclaw": "openclaw_agents"}


def detected():
    cfg = config.load()
    return [k for k, v in SOURCES.items() if Path(cfg[v]).exists()]


def sources() -> list[str]:
    """The agents whose logs are read: the configured list, or every one whose log folder exists."""
    cfg = config.load()
    if cfg["source"] == "t3":
        return ["t3"]
    return cfg["sources"] or detected()


def read_source(name, days, skip):
    if name in history.READERS:
        root = Path(config.load()[SOURCES[name]])
        if root.exists():
            yield from history.iter_pairs(name, root, days, skip)
    else:
        module = {"claude-code": "extract_claude", "codex": "extract_codex", "t3": "extract_t3"}[name]
        yield from importlib.import_module("." + module, __package__).iter_pairs(days, skip=skip)


def add_pairs(out: Path, days: float = 7, names=None) -> int:
    """Append pairs not yet in `out` (merge by pair_id). Never rewrites existing pairs."""
    out.parent.mkdir(parents=True, exist_ok=True)
    seen = {p["pair_id"] for p in read_jsonl(out)}
    n = 0
    with out.open("a") as fh:
        out.chmod(0o600)
        for pair in (x for src in (names or sources()) for x in read_source(src, days, seen)):
            if pair["pair_id"] in seen:
                continue
            seen.add(pair["pair_id"])
            fh.write(json.dumps(pair, ensure_ascii=False) + "\n")
            n += 1
    out.chmod(0o600)
    return n


def project_map(pairs_path: Path) -> list[dict]:
    if sources() == ["t3"]:
        from . import extract_t3
        return extract_t3.project_map()
    from .extract_claude import project_map as from_pairs  # same for every file-log source
    return from_pairs(read_jsonl(pairs_path))


def origin(p):
    if p.get("source") == "t3" or p.get("prev_run"):
        return "t3"
    provider = p.get("provider")
    return "claude-code" if provider == "claude" else provider


def window(path, names, days=None, shortlist=False):
    """Filter even the saved backlog. Never send a deselected source on resume."""
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S") if days else ""
    rows = [p for p in read_jsonl(path) if (not origin(p) or origin(p) in names)
            and p["at"] >= since and (not shortlist or signal(p))]
    return snapshot(path.parent, rows)


def snapshot(directory, rows):
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "selection.jsonl"
    with open(path, "w", opener=lambda p, f: os.open(p, f, 0o600)) as out:
        for p in rows:
            out.write(json.dumps(p, ensure_ascii=False) + "\n")
    return path


def signal(p):
    """Optional local shortlist. Full history remains available for less obvious habits."""
    return bool(re.search(r"\b(always|never|from now on|every time|remember to|by default|i told you)\b",
                          p["ask"], re.I) or (not p.get("first") and re.search(
        r"\b(keep going|continue|cont|carry on|go ahead|why did you stop|show me|show us|visual proof|screenshots?"
        r"|test it|did you (test|run|verify)|actually (run|test|work)|verify|real run|end to end|commit|write it"
        r"|document|docli|docally|simpler|shorter|concise|in plain|draft|what should i say|reply to|review"
        r"|overengineer\w*|status|whats left|what.s left|what.s pending|fix (them|these|all)|stop asking|ask me)\b",
        p["ask"], re.I)))
