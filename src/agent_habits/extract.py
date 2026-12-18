"""Pick the chat source from config and store new pairs. Sources: extract_claude (default), extract_t3."""
from __future__ import annotations

import json
from pathlib import Path

from . import config
from .store import read_jsonl


def _source():
    if config.load()["source"] == "t3":
        from . import extract_t3 as src
    else:
        from . import extract_claude as src
    return src


def add_pairs(out: Path, days: float = 7) -> int:
    """Append pairs not yet in `out` (merge by pair_id). Never rewrites existing pairs."""
    out.parent.mkdir(parents=True, exist_ok=True)
    seen = {p["pair_id"] for p in read_jsonl(out)}
    n = 0
    with out.open("a") as fh:
        for pair in _source().iter_pairs(days, skip=seen):
            if pair["pair_id"] in seen:
                continue
            seen.add(pair["pair_id"])
            fh.write(json.dumps(pair, ensure_ascii=False) + "\n")
            n += 1
    out.chmod(0o600)
    return n


def project_map(pairs_path: Path) -> list[dict]:
    src = _source()
    if src.__name__.endswith("extract_t3"):
        return src.project_map()
    return src.project_map(read_jsonl(pairs_path))
