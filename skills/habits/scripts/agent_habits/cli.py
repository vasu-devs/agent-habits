"""agent-habits: learn the follow-ups you keep typing to coding agents, and hand them to every new session.

Used by the habits skill, in this order:
  scan [--days 30] [--max 800]     count the chats on this machine; prints no messages
  read                             the next page of messages, for the agent to read
  note                             that agent's notes on the page (stdin); prints the next page
  found                            the habits that qualify, with the evidence
  keep                             save the lines the developer approved (stdin)
  install --agents A B [--daily 21:00|off] [--model-cli claude|codex]
                                   where habits go, and the once-a-day run; the list replaces the old one

Any time:
  list                             live habits, where they are delivered, when learning runs
  why <id>                         the evidence: threads, quotes
  reword <id> "<line>"             change what agents are told
  move <id> <folder>|everywhere    make a habit project-only, or global
  drop <id>                        remove a habit for good (it and its twins never come back)
  uninstall                        disconnect every agent and stop the daily run; habits stay on disk

On its own:
  nightly                          read what is new with one isolated model call per 25 messages (the daily run)
  gui                              the same thing in a browser window
  setup                            the same thing in a terminal, using the claude or codex command
  report | replay [--days 30]      repeat asks per 100 messages by week | test the promotion rules on your history
  inject | stop                    the Claude Code hooks

Data and settings: ~/.claude/agent-habits, or $HABITS_HOME (settings are listed in agent_habits/config.py).
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import shutil
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import cluster, config, deliver, extract, inject, install, model, reader, schedule, setup
from .deliver import BEGIN, END  # noqa: F401  (older imports)
from .store import (HOME, LABELS, habit_id, NOTICE, PAIRS, PROJECTS, STATE, load_state, read_json, read_jsonl, run_lock, save_state,
                    write_json)

REPORT = HOME / "report.md"


def _find(state: dict, hid: str) -> dict:
    h = state["habits"].get(hid)
    if not h:
        sys.exit(f"no habit {hid!r}; run list to see them")
    return h


def cmd_list(a) -> None:
    state = load_state()
    rows = sorted(state["habits"].values(), key=lambda h: (h["status"] != "live", h["scope"] != "global", h["id"]))
    live = [h for h in rows if h["status"] == "live"]
    if not live:
        print("No habits yet.")
    where = None
    for h in live:
        place = "Everywhere" if h["scope"] == "global" else f"Only in {h['project']}"
        if place != where:
            where = place
            print(f"\n{place}")
        print(f"  {h['id']}: {h['line']}")
    rest = collections.Counter(h["status"] for h in rows if h["status"] != "live")
    if rest:
        print("\nNot live: " + ", ".join(f"{n} {k}" for k, n in rest.items()) + (" (list --all shows them)" if not a.all else ""))
    if a.all:
        for h in rows:
            if h["status"] != "live":
                print(f"  {h['id']} ({h['status']}): {h.get('line') or h.get('unclear') or ''}")
    claude = install.hooked(Path(a.settings)) or setup.plugin_installed()
    to = (["Claude Code (session hook)"] if claude else []) + [f"{deliver.NAMES[x]} ({deliver.path(x)})" for x in deliver.enabled()]
    print("\nDelivered to: " + (", ".join(to) or "no agent yet (run install)"))
    print("Learning: " + (schedule.status() or ("when a Claude Code session starts, at most once a day"
                                               if claude and config.load()["auto_learn_hours"] else "only when asked")))
    print(f"Saved in: {STATE}")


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


def cmd_move(a) -> None:
    """Make a habit project-only, or global. It is pinned there: later evidence does not widen it again."""
    state = load_state()
    h = _find(state, a.id)
    if h["status"] != "live":
        sys.exit(f"{a.id} is not live")
    if a.where in ("everywhere", "global"):
        scope, pid, title = "global", None, None
    else:
        root = os.path.realpath(os.path.expanduser(a.where))
        if not os.path.isdir(root):
            sys.exit(f"{a.where} is not a folder")
        root = inject._main_repo(root) or root
        projects = read_json(PROJECTS, [])
        p = next((p for p in projects if os.path.realpath(p["root"]) == root), None)
        if not p:
            p = {"project_id": root, "title": os.path.basename(root), "root": root}
            write_json(PROJECTS, projects + [p])
        scope, pid, title = "local", p["project_id"], p["title"]
    new = habit_id(scope, title, h["category"])
    if new != a.id and state["habits"].get(new, {}).get("status") == "live":
        sys.exit(f"{new} already exists; drop one of them first")
    del state["habits"][a.id]
    state["habits"][new] = {**h, "id": new, "scope": scope, "project_id": pid, "project": title, "pinned": True}
    save_state(state)
    sync_codex(state)
    print(f"{a.id} is now {new}: " + ("everywhere" if scope == "global" else f"only in {title}"))


def finish_save(state: dict) -> None:
    """After habits change: the state file, the report and every connected agent's instructions."""
    save_state(state)
    write_report(state)
    sync_codex(state)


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
    return "; ".join(parts) + ". Ask me about your habits to see or undo it." if parts else ""


def cmd_nightly(a) -> None:
    with run_lock() as mine:
        if not mine:
            print("another agent-habits run is reading chats; skipping this one", file=sys.stderr)
            return
        _nightly(a)


NIGHTLY_MOST = 250  # ten model calls; anything over waits for the next run


def _projects(found: list[dict]) -> list[dict]:
    """Keep folders a habit was moved to by hand, even if no chat was read there."""
    known = {p["project_id"] for p in found}
    used = {h["project_id"] for h in load_state()["habits"].values() if h.get("pinned")}
    return found + [p for p in read_json(PROJECTS, []) if p["project_id"] in used - known]


def _nightly(a) -> None:
    from . import label, promote
    started = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    state = load_state()
    days = a.days
    if days is None:  # hourly: look back to the last run (plus an hour of overlap), at most 7 days
        last = (state.get("last_nightly") or {}).get("at")
        gap = (datetime.now(timezone.utc) - datetime.fromisoformat(last.replace("Z", "+00:00"))).total_seconds() / 86400 if last else 7
        days = min(7, gap + 1 / 24)
    new_pairs = extract.add_pairs(PAIRS, days=days)
    write_json(PROJECTS, _projects(extract.project_map(PAIRS)))
    window = extract.window(PAIRS, extract.sources(), 30, config.load().get("shortlist", False))
    labeled = label.label_file(window, LABELS, since=config.load()["learn_since"][:19], limit=NIGHTLY_MOST)
    state = load_state()
    changes = promote.promote(state, pairs_path=window)
    state["last_nightly"] = {"at": started, "new_pairs": new_pairs, "labeled": labeled, "changes": changes}
    finish_save(state)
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
    settings = str(Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "settings.json")
    p = sub.add_parser("scan")
    p.add_argument("--days", type=int, default=30)
    p.add_argument("--max", type=int, default=800, help="most messages to read")
    p.add_argument("--sources", nargs="+", choices=[*extract.SOURCES, "t3"])
    p.set_defaults(fn=reader.scan)
    sub.add_parser("read").set_defaults(fn=lambda a: reader.show(first=True))
    sub.add_parser("note").set_defaults(fn=lambda a: reader.note(sys.stdin.read()))
    sub.add_parser("found").set_defaults(fn=reader.found)
    sub.add_parser("keep").set_defaults(fn=lambda a: reader.keep(sys.stdin.read()))
    p = sub.add_parser("list")
    p.add_argument("--all", action="store_true", help="include dropped and replaced habits")
    p.add_argument("--settings", default=settings)
    p.set_defaults(fn=cmd_list)
    p = sub.add_parser("move")
    p.add_argument("id")
    p.add_argument("where", help="a project folder, or: everywhere")
    p.set_defaults(fn=cmd_move)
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
    p.add_argument("--settings", default=settings)
    p.set_defaults(fn=lambda a: setup.run(a))
    p = sub.add_parser("nightly")
    p.add_argument("--days", type=float, default=None)
    p.set_defaults(fn=cmd_nightly)
    sub.add_parser("report").set_defaults(fn=cmd_report)
    p = sub.add_parser("replay")
    p.add_argument("--days", type=int, default=30)
    p.set_defaults(fn=cmd_replay)
    p = sub.add_parser("install")
    p.add_argument("--agents", nargs="+", choices=["claude-code", *deliver.TARGETS], default=["claude-code"])
    p.add_argument("--daily", metavar="HH:MM", help='learn once a day at this time, or "off"')
    p.add_argument("--model-cli", choices=model.CLIS, help="whose login the daily run uses")
    p.add_argument("--settings", default=settings)
    p.set_defaults(fn=lambda a: install.install(Path(a.settings), a.agents, a.daily, a.model_cli))
    p = sub.add_parser("uninstall")
    p.add_argument("--settings", default=settings)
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
