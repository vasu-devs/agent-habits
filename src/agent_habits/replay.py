"""Replay the nightly promote() day by day over real history, in a scratch HABITS_HOME.

This is the benchmark for every rule change: how many habits enter, leave, get reworded, and whether
a habit and its local twin are injected together. Real data is only read; the model is never called
(a fake word() returns fixed lines), so replays are free and repeatable.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent  # the folder that holds the agent_habits package

RUNNER = r'''
import json, os, sys
from datetime import date, timedelta
from pathlib import Path
sys.path.insert(0, sys.argv[1])
start, end = date.fromisoformat(sys.argv[2]), date.fromisoformat(sys.argv[3])
src_pairs = [json.loads(l) for l in open(sys.argv[4])]
src_labels = {json.loads(l)["pair_id"]: json.loads(l) for l in open(sys.argv[5])}
home = Path(os.environ["HABITS_HOME"]); (home / "data").mkdir(parents=True, exist_ok=True)
import agent_habits.promote as promote
from agent_habits.store import load_state, save_state
fake = lambda items, live=None: {i["id"]: f"line v{len(i.get('old_line', '') or '') % 7} {i['id']}" for i in items}
stats = {"nights": 0, "adds": 0, "twins": 0, "timeline": []}
day = start
while day <= end:
    cut = day.isoformat()
    P = [p for p in src_pairs if p["at"][:10] < cut]
    (home / "data/pairs.jsonl").write_text("".join(json.dumps(p) + "\n" for p in P))
    (home / "data/labels.jsonl").write_text("".join(json.dumps(src_labels[p["pair_id"]]) + "\n" for p in P if p["pair_id"] in src_labels))
    st = load_state()
    before = {h for h, v in st["habits"].items() if v["status"] == "live"}
    ch = promote.promote(st, today=cut, word=fake, now=cut + "T23:59:59")
    save_state(st)
    after = {h for h, v in st["habits"].items() if v["status"] == "live"}
    stats["adds"] += len(ch.get("added", []))
    cats = {}
    for h in after:
        cats.setdefault(st["habits"][h]["category"], []).append(st["habits"][h]["scope"])
    stats["twins"] = max(stats["twins"], sum(1 for v in cats.values() if "global" in v and "local" in v))
    if after != before:
        stats["timeline"].append({"day": cut, "added": sorted(after - before), "removed": sorted(before - after)})
    stats["nights"] += 1
    day += timedelta(days=1)
stats["final_live"] = sorted(after)
print(json.dumps(stats))
'''


def replay(start: str, end: str, pairs: Path, labels: Path) -> dict:
    tmp = Path(tempfile.mkdtemp(prefix="agent-habits-replay."))
    try:
        env = {**os.environ, "HABITS_HOME": str(tmp / "habits")}
        r = subprocess.run([sys.executable, "-c", RUNNER, str(PROJECT), start, end, str(pairs), str(labels)],
                           env=env, capture_output=True, text=True, timeout=1800)
        if r.returncode:
            raise RuntimeError(r.stderr[-2000:])
        return json.loads(r.stdout.strip().splitlines()[-1])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
