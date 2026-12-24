"""Decide which habits are live.

- ENTER: asked for in >= 3 threads in the last 30 days (2 if they corrected an agent: "again", "I told you"),
  on at least 2 different days, so a one-afternoon burst is not a habit. Global needs >= 6 threads too
  (see cluster.group for the project rule). At most 2 new habits a day. Chosen on a
  month-long replay: up to 8 days faster than 4 threads over 7 days, with the same share of habits that recurred.
- ENTER BY RULE: one message is enough when the labeller rated it a standing rule ("always", "never",
  "from now on", or an angry correction), said firmly (2+ of 3) and sound (a careful engineer would agree
  agents should do it). The wording step then rejects it as ONE-OFF if the quotes show an order for one task,
  or as SAME if a live habit already covers it; both stay recorded so they are not retried and take no
  slot. Up to 8 rule candidates are reviewed a night; accepted ones go first within the daily cap.
- STAY: a live habit never has to re-qualify; when agents do it, the asks stop, and that silence is success.
- WIDEN: a new global habit replaces its local versions, so no habit is injected twice.
- LEAVE: only `agent-habits drop` (the developer, or an agent when they say "stop doing this for good"). A dropped habit,
  or a local/global twin of it, is never added again.
- MERGE: when a category is renamed into another (cluster.ALIASES), its old habit steps aside for the
  merged one; outward actions (push, PR, deploy) are never habits.
Written rules in CLAUDE.md are not special: if the developer still has to ask for it, it is a habit (Codex
never reads CLAUDE.md anyway).
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from . import cluster
from .scrub import looks_injected
from .store import LABELS, PAIRS, habit_id

WINDOW_DAYS = 30
MIN_THREADS, MIN_THREADS_WITH_CORRECTION, MIN_SPREAD_DAYS = 3, 2, 2
MIN_GLOBAL_THREADS = 6
MAX_ADDS_PER_DAY = 2
RULE_BATCH = 8  # rule candidates reviewed per night; rejections are free


def _qualifies(c: dict) -> bool:
    th = c["threads"]
    support = th >= MIN_THREADS or (th >= MIN_THREADS_WITH_CORRECTION and c["corrections"] >= 1)
    spread = (date.fromisoformat(c["last"]) - date.fromisoformat(c["first"])).days >= MIN_SPREAD_DAYS
    return support and spread and (c["scope"] != "global" or th >= MIN_GLOBAL_THREADS)


def promote(state: dict, today: str | None = None, word=cluster.word, now: str | None = None,
            cap: int = MAX_ADDS_PER_DAY, *, pairs_path=PAIRS, days=WINDOW_DAYS) -> dict:
    """Update state in place. Returns {"added": [...], "superseded": [...]} (only non-empty keys).

    `cap` is the most new habits a day. `setup` lifts it: there the developer reviews every habit at once."""
    today = today or date.today().isoformat()
    now = now or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    since = (datetime.fromisoformat(now[:19]) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S")
    habits = state["habits"]
    for h in habits.values():
        merged = cluster.canonical(h["category"])
        if h["status"] == "live" and merged != h["category"]:
            h["status"] = "dropped" if merged == "none" else "superseded"
            h["superseded_by"] = merged
    cands = cluster.group(pairs_path, LABELS, since=since)
    gone = {h["category"] for h in habits.values() if h["status"] == "dropped"}
    covered = {h["category"] for h in habits.values() if h["scope"] == "global" and h["status"] == "live"}

    fresh = []
    rule_ids = set()
    live_cats = {h["category"] for h in habits.values() if h["status"] == "live"}
    for c in cluster.rules(pairs_path, LABELS, since=since):
        hid = habit_id(c["scope"], c["project"], c["category"])
        # a rule in a category that already has a live habit (any scope) is a duplicate, decided here, not by
        # the model, whose verdict on "global rule vs local habit" varied between runs
        if (hid in habits or c["category"] in gone or c["category"] in covered or c["category"] in live_cats
                or hid in rule_ids):
            continue
        rule_ids.add(hid)
        evidence = {k: c[k] for k in ("threads", "corrections", "quotes", "first", "last", "triggers", "defaults")}
        fresh.append((c, hid, {**evidence, "rule": c["rule"], "firmness": c["firmness"]}))
    pinned = {h["category"] for h in habits.values() if h.get("pinned") and h["status"] == "live"}
    for c in cands:
        if c["scope"] == "below-threshold" or (c["category"] in pinned  # placed by hand: never widened or doubled
                                               and habit_id(c["scope"], c["project"], c["category"]) not in habits):
            continue
        hid = habit_id(c["scope"], c["project"], c["category"])
        evidence = {k: c[k] for k in ("threads", "corrections", "quotes", "first", "last", "triggers", "defaults")}
        if hid in habits:
            if not habits[hid]["evidence"].get("rule"):
                habits[hid]["evidence"] = evidence
        elif hid in rule_ids:
            continue
        elif c["category"] not in gone and c["category"] not in covered and _qualifies(c):
            fresh.append((c, hid, evidence))
    fresh.sort(key=lambda x: -x[0]["score"])  # rules score 100+, so they go first

    # One wording call reviews up to RULE_BATCH rule candidates plus the repeat candidates that fit tonight.
    # A rejected rule is recorded (never retried) and takes no slot; an accepted one beyond the cap waits.
    room = cap - sum(h["created"] == today and h["status"] == "live" for h in habits.values())
    if room <= 0:
        return {}
    batch = [x for x in fresh if x[2].get("rule")][:max(RULE_BATCH, cap)] + [x for x in fresh if not x[2].get("rule")][:room]
    if not batch:
        return {}
    items = [{"id": hid, "category": c["category"], **{k: ev[k] for k in ("triggers", "defaults", "quotes")},
              **({"rule": ev["rule"]} if ev.get("rule") else {})} for c, hid, ev in batch]
    live = {h["id"]: h["line"] for h in habits.values() if h["status"] == "live" and h.get("line")}
    lines = word(items, live)

    added, superseded, rejected = [], [], []
    for c, hid, evidence in batch:  # score order: rules first
        line = (lines.get(hid) or "").strip()
        bad = not line or line.startswith(("ONE-OFF", "SAME", "UNCLEAR")) or looks_injected(line)
        if not bad and room <= 0:
            continue  # accepted, but tonight is full: it comes back tomorrow
        status = ("live" if not bad else "one-off" if line.startswith("ONE-OFF")
                  else "duplicate" if line.startswith("SAME") else "unclear")
        habits[hid] = {"id": hid, "scope": c["scope"], "project_id": c["project_id"], "project": c["project"],
                       "category": c["category"], "line": None if bad else line, "status": status,
                       "created": today, "since": now, "evidence": evidence}
        if bad:
            habits[hid]["unclear"] = line
            rejected.append(f"{hid} ({status})")
            continue
        room -= 1
        added.append(hid)
        if c["scope"] == "global":
            for o in habits.values():
                if o["scope"] == "local" and o["category"] == c["category"] and o["status"] == "live":
                    o["status"] = "superseded"
                    o["superseded_by"] = hid
                    superseded.append(o["id"])
    from_rule = {hid: habits[hid]["evidence"]["quotes"][0] for hid in added
                 if habits[hid]["evidence"].get("rule") and habits[hid]["evidence"]["quotes"]}
    return {k: v for k, v in (("added", added), ("superseded", superseded), ("from_one_message", from_rule),
                              ("rejected", rejected)) if v}


def asked_since_live(h: dict, pairs: dict, labels: list[dict]) -> int:
    """Threads that started after the habit went live and still had to ask for it (for the report)."""
    start: dict[str, str] = {}
    for p in pairs.values():
        start[p["thread"]] = min(start.get(p["thread"], p["at"]), p["at"])
    threads = set()
    for l in labels:
        p = pairs.get(l["pair_id"])
        if (p and not p.get("first") and l["is_followup_ask"] and cluster.canonical(l["category"]) == h["category"]
                and (h["scope"] == "global" or p.get("project_id") == h["project_id"])
                and start[p["thread"]] >= h["since"]):
            threads.add(p["thread"])
    return len(threads)
