"""Read new pairs from every source (each agent's own logs, or a T3 Code database) and store them."""
from __future__ import annotations

import importlib
import json
from pathlib import Path

from . import config
from .store import read_jsonl


SOURCES = {"claude-code": ("claude_projects", "extract_claude"), "codex": ("codex_sessions", "extract_codex")}


def sources() -> list[str]:
    """The agents whose logs are read: the configured list, or every one whose log folder exists."""
    cfg = config.load()
    if cfg["source"] == "t3":
        return ["t3"]
    return cfg["sources"] or [n for n, (key, _) in SOURCES.items() if Path(cfg[key]).is_dir()]


def _modules():
    for name in sources():
        yield importlib.import_module(f".{SOURCES[name][1] if name in SOURCES else 'extract_t3'}", __package__)


def add_pairs(out: Path, days: float = 7) -> int:
    """Append pairs not yet in `out` (merge by pair_id). Never rewrites existing pairs."""
    out.parent.mkdir(parents=True, exist_ok=True)
    seen = {p["pair_id"] for p in read_jsonl(out)}
    n = 0
    with out.open("a") as fh:
        for pair in (x for src in _modules() for x in src.iter_pairs(days, skip=seen)):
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
