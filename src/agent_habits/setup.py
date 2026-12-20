"""`agent-habits setup`: the first run. Reads the last month of chats, shows every habit it finds, lets the
developer keep, dump or reword each one, then switches the hooks on. After that, learning carries on by itself
(the session hook starts a catch-up run when the last one is stale).

The daily cap on new habits is lifted here: the developer is the gate, so they see everything at once.
`--json` skips the questions and prints what was found, for the Claude Code plugin's setup skill, which asks
in the chat instead.
"""
from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path

from . import config, extract, install, label, promote
from .scrub import looks_injected
from .store import CONFIG, LABELS, PAIRS, PROJECTS, load_state, read_json, read_jsonl, run_lock, save_state, write_json

SETUP_CAP = 20  # at most this many habits to review on the first run
CALL_SECONDS = 32  # one round of 3 parallel labelling calls (25 messages each): 85 calls took 15 min on 20 Dec 2026


def _ask(prompt: str, default: str = "") -> str:
    try:
        answer = input(prompt).strip()
    except EOFError:
        answer = ""
    return answer or default


def _git_name() -> str:
    try:
        out = subprocess.run(["git", "config", "--global", "user.name"], capture_output=True, text=True,
                             timeout=3).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""
    return out.split()[0] if out else ""


def plugin_installed() -> bool:
    """True when the Claude Code plugin is installed: it brings its own hooks, so settings.json stays untouched."""
    cfg_dir = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    plugins = read_json(cfg_dir / "plugins/installed_plugins.json", {})
    plugins = plugins.get("plugins", {}) if isinstance(plugins, dict) else {}
    return any(k.split("@")[0] == "agent-habits" for k in plugins)


def _undo(state: dict, hid: str) -> None:
    """Dump a habit for good, and give back any project habit it had replaced."""
    h = state["habits"][hid]
    h["status"], h["dropped_on"] = "dropped", date.today().isoformat()
    for o in state["habits"].values():
        if o.get("superseded_by") == hid and o["status"] == "superseded":
            o["status"] = "live"
            o.pop("superseded_by", None)


def _evidence(h: dict) -> str:
    ev = h["evidence"]
    said = "said once, firmly" if ev.get("rule") and ev.get("threads", 0) < 2 else f"asked in {ev.get('threads', 0)} threads"
    return said + ": " + " · ".join(f'"{q[:90]}"' for q in ev.get("quotes", [])[:2])


def run(a) -> None:
    say = (lambda *x: print(*x, file=sys.stderr, flush=True)) if a.json else (lambda *x: print(*x, flush=True))
    if not shutil.which("claude"):
        sys.exit("agent-habits needs the `claude` CLI, logged in (https://claude.com/claude-code).")
    cfg = config.load()
    if cfg["source"] == "claude-code" and not Path(cfg["claude_projects"]).is_dir():
        sys.exit(f"No Claude Code chats found in {cfg['claude_projects']}. Use Claude Code for a while, then run this again.")

    saved = read_json(CONFIG, {})
    name = a.name or saved.get("name")
    if not name:
        guess = _git_name() or "the developer"
        name = guess if a.yes or a.json else _ask(f"What should agents call you? [{guess}] ", guess)
    write_json(CONFIG, {"source": config.DEFAULTS["source"], **saved, "name": name})

    with run_lock() as mine:
        if not mine:
            sys.exit("Another agent-habits run is reading chats right now. Try again in a few minutes.")
        started = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        say(f"Reading your last {a.days} days of chats...")
        new_pairs = extract.add_pairs(PAIRS, days=a.days)
        write_json(PROJECTS, extract.project_map(PAIRS))
        pairs = read_jsonl(PAIRS)
        done = {l["pair_id"] for l in read_jsonl(LABELS)}
        todo = sum(p["pair_id"] not in done for p in pairs)
        calls = math.ceil(todo / label.BATCH)
        minutes = max(1, round(math.ceil(calls / 3) * CALL_SECONDS / 60))
        say(f"Found {len(pairs)} of your messages in {len({p['thread'] for p in pairs})} threads.")
        if todo:
            say(f"Next, Claude reads them through your own `claude` login: short excerpts (your message and the end of\n"
                f"the agent's reply before it), {calls} calls, about {minutes} min. Anything that looked like a key or\n"
                f"password was already left out, and nothing else leaves this machine.")
            if not (a.yes or a.json) and _ask("Go ahead? [Y/n] ", "y").lower().startswith("n"):
                say("Stopped. Nothing was sent.")
                return
            label.label_file(PAIRS, LABELS)
        state = load_state()
        changes = promote.promote(state, cap=SETUP_CAP)
        added = changes.get("added", [])
        state["last_nightly"] = {"at": started, "new_pairs": new_pairs, "labeled": todo, "changes": changes,
                                 "setup": True}
        save_state(state)

    if a.json:
        pass  # printed last, below, so it is the final line even when progress and result share one log
    elif added:
        say(f"\n{len(added)} habits found. Enter keeps one, d dumps it for good, e rewords it, a keeps all the rest.")
        keep_all = False
        for i, hid in enumerate(added, 1):
            h = state["habits"][hid]
            say(f"\n{i}/{len(added)}  [{hid}] {h['line']}\n   {_evidence(h)}")
            if keep_all or a.yes:
                continue
            choice = _ask("   keep / dump / edit / all [k] ", "k").lower()[:1]
            if choice == "a":
                keep_all = True
            elif choice == "d":
                _undo(state, hid)
                say("   dumped")
            elif choice == "e":
                line = _ask("   new line: ")
                if line and not looks_injected(line):
                    h["line"] = line
                    say("   reworded")
                else:
                    say("   kept as it was")
        save_state(state)
    else:
        say("\nNo habits yet: no follow-up came up in 3 or more threads, and no firm rule was found. It keeps watching.")

    from .cli import sync_codex, write_report
    if not (a.json or a.yes or saved.get("codex")) and Path(cfg["codex_agents"]).parent.is_dir():
        if _ask("\nYou also use Codex. Write the same habits into ~/.codex/AGENTS.md? [y/N] ", "n").lower().startswith("y"):
            write_json(CONFIG, {**read_json(CONFIG, {}), "codex": True})
    write_report(state)
    sync_codex(state)
    if a.no_hooks or plugin_installed():
        say("\nHooks: the Claude Code plugin brings its own, so settings.json was left alone.")
    else:
        install.install(Path(a.settings), quiet=True)
    if a.json:
        print(json.dumps({"habits": [{"id": hid, "line": state["habits"][hid]["line"],
                                      "evidence": _evidence(state["habits"][hid])} for hid in added]},
                         ensure_ascii=False), flush=True)
        return
    live = sum(h["status"] == "live" for h in state["habits"].values())
    say(f"\nDone. {live} habits are live: every new Claude Code session starts with them, and the finish check is on.\n"
        f"Learning carries on by itself: when you open a session and the last run is over "
        f"{config.load().get('auto_learn_hours', 3)} hours old,\nit reads your new chats in the background. "
        f"A new habit is mentioned once, in the next session.\n\n"
        f"  agent-habits list        what agents get\n"
        f"  agent-habits why <id>    the evidence\n"
        f"  agent-habits drop <id>   remove one for good")
