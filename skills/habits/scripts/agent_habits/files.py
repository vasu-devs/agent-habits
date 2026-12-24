"""Read many session logs quickly. A busy month is gigabytes, nearly all of it tool output no one typed."""
from __future__ import annotations

import multiprocessing
import os
from pathlib import Path
from typing import Callable, Iterator

BIG = 300 << 20  # below this, starting worker processes costs more than it saves
WORKERS = 4      # leaves the machine usable, and each worker holds one session at a time
_job: tuple = ()


def _start(*job) -> None:
    global _job
    _job = (*job, {})  # the last item caches each folder's project for this worker


def _one(path: Path) -> list[dict]:
    read, since, skip, cache = _job
    return list(read(path, since, cache, skip))


def recent(paths, since: float) -> list[Path]:
    out = []
    for path in sorted(paths):
        try:
            if path.stat().st_mtime >= since:
                out.append(path)
        except OSError:
            continue
    return out


def pairs(read: Callable, paths: list[Path], since: str, skip: set) -> Iterator[dict]:
    """read(path, since, cache, skip) for every file, in order; in parallel when there is a lot of it."""
    sizes = {p: p.stat().st_size for p in paths if p.exists()}
    if sum(sizes.values()) < BIG or (os.cpu_count() or 1) < 2:
        cache: dict = {}
        for path in paths:
            yield from read(path, since, cache, skip)
        return
    # "spawn": the browser app calls this from a thread, where forking is unsafe
    with multiprocessing.get_context("spawn").Pool(min(WORKERS, os.cpu_count()), _start, (read, since, skip)) as pool:
        for found in pool.imap(_one, paths):
            yield from found
