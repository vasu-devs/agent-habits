"""agent-habits: learn the follow-ups you keep typing to coding agents, and hand them to every new session.

  agent-habits                               choose browser or terminal setup
  agent-habits gui                           open the local app, including My habits
  agent-habits setup                         first run: read the last month, review each habit found
                                             (keep, dump or reword), then switch the hooks on
  agent-habits install [--codex] [--timer]   add the Claude Code hooks (backs up settings.json first);
                                             --codex also writes habits into ~/.codex/AGENTS.md;
                                             --timer writes an hourly systemd user timer
  agent-habits uninstall                     remove the hooks, the Codex block and the timer files
  agent-habits nightly [--days N]            read new chats, label, promote (the session hook runs it
                                             in the background when the last run is stale)
  agent-habits list                          every habit and its status (live ones are what agents get)
  agent-habits why <id>                      the evidence: threads, quotes
  agent-habits drop <id>                     remove a habit for good (it and its twins never come back)
  agent-habits reword <id> "<line>"          change what agents are told for one habit
  agent-habits report                        repeat asks per 100 messages, by week -> report.md
  agent-habits replay [--days 30]            rerun the promote rules night by night on your history (no model calls)
  agent-habits inject | stop                 the SessionStart and Stop hooks (Claude Code calls these)

Settings: <data dir>/config.json (see agent_habits/config.py). Data dir: ~/.claude/agent-habits, or $HABITS_HOME.
"""
from __future__ import annotations

import argparse
import collections
import json
import shutil
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import cluster, config, deliver, inject, install, model, setup
from .deliver import BEGIN, END  # noqa: F401  (older imports)
from .store import (HOME, LABELS, NOTICE, PAIRS, PROJECTS, STATE, load_state, read_json, read_jsonl, run_lock, save_state,
                    write_json)

REPORT = HOME / "report.md"


def _find(state: dict, hid: str) -> dict:
    h = state["habits"].get(hid)
    if not h:
        sys.exit(f"no habit {hid!r}; see `agent-habits list`")
    return h


def cmd_list(_a) -> None:
    state = load_state()
    rows = sorted(state["habits"].values(), key=lambda h: (h["status"] != "live", h["scope"] != "global", h["id"]))
    if not rows:
        print("No saved habits yet. Run `agent-habits setup` to find and review them.")
    print(f"Habit file: {STATE}", file=sys.stderr)
    for h in rows:
        where = "global" if h["scope"] == "global" else h["project"]
        print(f"{h['id']:<26} {h['status']:<10} {where:<14} {h.get('line') or h.get('unclear', '')}")


def cmd_why(a) -> None:
    h = _find(load_state(), a.id)
    ev = h["evidence"]
    print(f"{h['id']} ({h['status']}, since {h['created']}): {h.get('line')}")
    print(f"evidence: {ev['threads']} threads, {ev['corrections']} corrections, last {ev['last']}")
    for q in ev["quotes"]:
        print(f'  "{q}"')


def _set(a, field, value, status=None) -> None:
    state = load_state()
    h = _find(state, a.id)
    h[field] = value
    if status:
        h["status"] = status
    save_state(state)
    sync_codex(state)
    print(f"{a.id}: {field} = {value}" + (f", status {status}" if status else ""))


def cmd_reword(a) -> None:
    from .scrub import looks_injected
    if looks_injected(a.line):
        sys.exit("that line reads like an instruction to override agents; not saved")
    _set(a, "line", a.line.strip())


def _notify(text: str) -> None:
    old = read_json(NOTICE, None)
    if old and not old.get("shown"):  # not seen yet: keep it, add the new news
        text = old["text"] + " Also: " + text
    write_json(NOTICE, {"text": text, "created": date.today().isoformat(), "shown": None})
    if shutil.which("notify-send"):
        subprocess.run(["notify-send", "-a", "agent-habits", "Agent habits", text], timeout=10, check=False)


def _summary(changes: dict) -> str:
    once = changes.get("from_one_message", {})
    names = [f'{h} (from one message: "{once[h][:80]}")' if h in once else h for h in changes.get("added", [])]
    parts = [f"learned {', '.join(names)}"] if names else []
    if changes.get("superseded"):
        parts.append(f"it replaces the project-only {', '.join(changes['superseded'])}")
    return "; ".join(parts) + ". `agent-habits list` to see, `agent-habits drop <id>` to undo." if parts else ""


def cmd_nightly(a) -> None:
    with run_lock() as mine:
        if not mine:
            print("another agent-habits run is reading chats; skipping this one", file=sys.stderr)
            return
        _nightly(a)


def _nightly(a) -> None:
    from . import extract, label, promote
    started = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    state = load_state()
    days = a.days
    if days is None:  # hourly: look back to the last run (plus an hour of overlap), at most 7 days
        last = (state.get("last_nightly") or {}).get("at")
        gap = (datetime.now(timezone.utc) - datetime.fromisoformat(last.replace("Z", "+00:00"))).total_seconds() / 86400 if last else 7
        days = min(7, gap + 1 / 24)
    new_pairs = extract.add_pairs(PAIRS, days=days)
    write_json(PROJECTS, extract.project_map(PAIRS))
    window = extract.window(PAIRS, extract.sources(), 30, config.load().get("shortlist", False))
    labeled = label.label_file(window, LABELS)
    state = load_state()
    changes = promote.promote(state, pairs_path=window)
    state["last_nightly"] = {"at": started, "new_pairs": new_pairs, "labeled": labeled, "changes": changes}
    save_state(state)
    write_report(state)
    sync_codex(state)
    text = _summary(changes)
    if text:
        _notify(text)
    print(json.dumps(state["last_nightly"]))


def sync_codex(state: dict) -> None:
    """File delivery to every agent chosen in setup (Codex, Gemini CLI, OpenCode). Name kept for old callers."""
    deliver.sync(state)


def write_report(state: dict) -> None:
    from .promote import asked_since_live
    pairs = {p["pair_id"]: p for p in read_jsonl(PAIRS)}
    labels = read_jsonl(LABELS)
    week_of = lambda at: (lambda d: (d - timedelta(days=d.weekday())).isoformat())(date.fromisoformat(at[:10]))
    volume = collections.Counter(week_of(p["at"]) for p in pairs.values() if not p.get("first"))
    weeks = collections.defaultdict(collections.Counter)
    for l in labels:
        p = pairs.get(l["pair_id"])
        if p and l["is_followup_ask"]:
            weeks[cluster.canonical(l["category"])][week_of(p["at"])] += 1
    all_weeks = sorted({w for c in weeks.values() for w in c})[-6:]
    top = sorted(weeks, key=lambda c: -sum(weeks[c].values()))[:15]
    this_week = week_of(date.today().isoformat())
    head = [w[5:] + ("*" if w == this_week else "") for w in all_weeks]
    out = [f"# Habits report ({date.today().isoformat()})", "",
           f"Repeat asks per 100 of {config.possessive()} messages, by week (week starting; * = week still running).",
           "Falling numbers mean agents now do it unasked.", "",
           "| ask | " + " | ".join(head) + " |", "|---|" + "---|" * len(all_weeks),
           "| (their messages) | " + " | ".join(str(volume.get(w, 0)) for w in all_weeks) + " |"]
    rate = lambda c, w: f"{100 * weeks[c].get(w, 0) / volume[w]:.1f}" if volume.get(w) else "-"
    out += [f"| {c} | " + " | ".join(rate(c, w) for w in all_weeks) + " |" for c in top]
    out += ["", "## Live habits", "", "New threads that still had to ask for it since it went live. "
            "A habit that keeps showing up here needs its line rewritten (`agent-habits why <id>`)."]
    for h in state["habits"].values():
        if h["status"] == "live":
            out.append(f"- `{h['id']}` since {h['created']}: asked again in {asked_since_live(h, pairs, labels)} new threads")
    HOME.mkdir(parents=True, exist_ok=True)
    REPORT.write_text("\n".join(out) + "\n")


def cmd_report(_a) -> None:
    write_report(load_state())
    print(REPORT)


def cmd_replay(a) -> None:
    from .replay import replay
    end = date.today()
    r = replay((end - timedelta(days=a.days)).isoformat(), end.isoformat(), PAIRS, LABELS)
    print(f"nights {r['nights']}  adds {r['adds']}  twins {r['twins']}  change nights {len(r['timeline'])}")
    for t in r["timeline"]:
        print(f"  {t['day']}  +{', '.join(t['added']) or '-'}  -{', '.join(t['removed']) or '-'}")
    print("live at the end:", ", ".join(r["final_live"]))


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="agent-habits", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list").set_defaults(fn=cmd_list)
    for name, fn in (("why", cmd_why),
                     ("drop", lambda a: _set(a, "dropped_on", date.today().isoformat(), "dropped"))):
        p = sub.add_parser(name)
        p.add_argument("id")
        p.set_defaults(fn=fn)
    p = sub.add_parser("reword")
    p.add_argument("id")
    p.add_argument("line")
    p.set_defaults(fn=cmd_reword)
    p = sub.add_parser("gui", help="open the local setup and review window")
    p.add_argument("--no-open", action="store_true", help="print the private address without opening a browser")
    def launch(args):
        from . import gui
        gui.run(args.no_open)
    p.set_defaults(fn=launch)
    p = sub.add_parser("setup")
    p.add_argument("--model-cli", choices=model.CLIS, help="login for this scan and future learning")
    p.add_argument("--sources", nargs="+", choices=list(setup.AGENT_NAMES), help="chat sources to include")
    p.add_argument("--days", type=int, default=30)
    p.add_argument("--name")
    p.add_argument("--yes", action="store_true", help="keep every habit found, ask nothing, write no other agent's file")
    p.add_argument("--json", action="store_true", help="ask nothing, print the habits found as JSON (plugin)")
    p.add_argument("--no-hooks", action="store_true", help="leave settings.json alone (the plugin has hooks)")
    p.add_argument("--settings", default=str(Path.home() / ".claude/settings.json"))
    p.set_defaults(fn=lambda a: setup.run(a))
    p = sub.add_parser("nightly")
    p.add_argument("--days", type=float, default=None)
    p.set_defaults(fn=cmd_nightly)
    sub.add_parser("report").set_defaults(fn=cmd_report)
    p = sub.add_parser("replay")
    p.add_argument("--days", type=int, default=30)
    p.set_defaults(fn=cmd_replay)
    p = sub.add_parser("install")
    p.add_argument("--codex", action="store_true")
    p.add_argument("--timer", action="store_true")
    p.add_argument("--settings", default=str(Path.home() / ".claude/settings.json"))
    p.set_defaults(fn=lambda a: install.install(Path(a.settings), a.codex, a.timer))
    p = sub.add_parser("uninstall")
    p.add_argument("--settings", default=str(Path.home() / ".claude/settings.json"))
    p.set_defaults(fn=lambda a: install.uninstall(Path(a.settings)))
    sub.add_parser("inject").set_defaults(fn=lambda a: inject.hook())
    sub.add_parser("stop").set_defaults(fn=lambda a: inject.stop_hook())
    # Only the plain interactive entry points offer a choice. Never reinterpret
    # piped answers or silently drop explicit setup arguments in the browser.
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv in ([], ["setup"]) and sys.stdin.isatty():
        answer = setup._ask("Open the graphical interface (GUI) in your browser? [y/N] ")
        argv = ["gui"] if answer.lower() in ("y", "yes") else ["setup"]
    a = ap.parse_args(argv or ["--help"])
    try:
        a.fn(a)
    except model.ModelError as exc:
        sys.exit(f"{a.cmd} stopped. {exc}")


if __name__ == "__main__":
    main()
