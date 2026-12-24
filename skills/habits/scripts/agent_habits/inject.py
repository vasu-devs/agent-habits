"""Claude Code hooks: SessionStart injects the live habits for the session's project; Stop sends an agent
back once, before it hands back a turn that changed files, with that project's finish checklist.

Reads only small files (state.json, projects.json, notice.json, config.json); never opens a chat database.
Must be fast and must never fail a session: any error prints nothing and exits 0.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path

from . import config
from .scrub import looks_injected
from .store import DATA, HOME, NOTICE, PROJECTS, load_state, read_json, write_json

OFF = HOME / "off-paths.txt"  # one folder, or "branch:<name>", per line: no habits there (A/B control runs)
STOPS = DATA / "stops.jsonl"  # one row each time the finish check sends an agent back
EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}

MAX_GLOBAL, MAX_LOCAL = 12, 10  # past the cap the weakest habits are left out

# Habits that finish a piece of work, in the order an agent should run them before replying. The goal:
# the developer gets the finished, checked, shown result in one reply instead of prompting each step.
FINISH = ["code_review", "verify_live", "fix_listed_gaps", "visual_proof", "commit", "write_docs",
          "status_update"]


def header() -> str:
    n = config.name()
    return (f"## Learned habits (from {config.possessive(n)} repeated asks in past threads)\n"
            f"{config.possessive(n)[0].upper() + config.possessive(n)[1:]} current message and written rules come first.")


def stop_rule() -> str:
    return (f"Stop early only for what only {config.name()} can give: approval for an outward action (push, PR, "
            "deploy, send, delete), a secret, or a real choice of direction.")


def live_rule() -> str:
    n = config.name()
    return (f"In this thread, if {n} asks for the same follow-up twice, keep doing it unasked. If they ask you to "
            "stop a habit above, stop for this thread; if they say for good, drop it for good with the habits skill (or `agent-habits drop <id>`).")


def _main_repo(cwd: str) -> str | None:
    """For a git worktree, the main checkout's folder (so worktrees count as their project)."""
    try:
        out = subprocess.run(["git", "-C", cwd, "rev-parse", "--path-format=absolute", "--git-common-dir"],
                             capture_output=True, text=True, timeout=2).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    return os.path.dirname(out) if out.endswith("/.git") else None


def project_for(cwd: str) -> dict | None:
    projects = read_json(PROJECTS, [])
    best = None
    for path in filter(None, [os.path.realpath(cwd), _main_repo(cwd)]):
        for p in projects:
            root = os.path.realpath(p["root"])
            if (path == root or path.startswith(root + os.sep)) and (best is None or len(root) > len(best[0])):
                best = (root, p)
    return best[1] if best else None


def habits_off(cwd: str) -> bool:
    try:
        lines = [x.strip() for x in OFF.read_text().splitlines() if x.strip()]
    except OSError:
        return False
    branches = {x[len("branch:"):] for x in lines if x.startswith("branch:")}
    roots = [os.path.realpath(os.path.expanduser(x)) for x in lines if not x.startswith("branch:")]
    path = os.path.realpath(cwd)
    if any(path == r or path.startswith(r + os.sep) for r in roots):
        return True
    if branches:
        try:
            out = subprocess.run(["git", "-C", cwd, "branch", "--show-current"],
                                 capture_output=True, text=True, timeout=2).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return False
        return out in branches
    return False


def habits_for(cwd: str, state: dict | None = None) -> tuple[list[dict], dict | None]:
    """The live habits a session in `cwd` gets: global ones plus its project's local ones."""
    if habits_off(cwd):
        return [], None
    state = state or load_state()
    proj = project_for(cwd)
    live = [h for h in state["habits"].values()
            if h["status"] == "live" and h.get("line") and not looks_injected(h["line"])]
    rank = lambda h: -(h["evidence"].get("threads", 0) + h["evidence"].get("corrections", 0))
    glob = sorted([h for h in live if h["scope"] == "global"], key=rank)[:MAX_GLOBAL]
    local = sorted([h for h in live if h["scope"] == "local" and proj and h["project_id"] == proj["project_id"]],
                   key=rank)[:MAX_LOCAL]
    return glob + local, proj


def context_for(cwd: str, state: dict | None = None) -> str:
    chosen, proj = habits_for(cwd, state)
    if not chosen:
        return ""
    out = [header()] + _render(chosen)
    if proj:
        out.append(f"(Project: {proj['title']}.)")
    out += [stop_rule(), live_rule()]
    return "\n".join(out)


def _render(habits: list[dict]) -> list[str]:
    always = [h for h in habits if h["category"] not in FINISH]
    finish = sorted([h for h in habits if h["category"] in FINISH], key=lambda h: FINISH.index(h["category"]))
    out = []
    if always:
        out += ["Work this way, unasked:"] + [f"- [{h['id']}] {h['line']}" for h in always]
    if finish:
        out += ["Before you hand finished work back, do these yourself, in this order and in the same turn, "
                "then reply once with the finished result:"]
        out += [f"{i}. [{h['id']}] {h['line']}" for i, h in enumerate(finish, 1)]
    return out


def all_projects_block(state: dict | None = None) -> str:
    """Every live habit in one static block, for agents without a session hook (Codex reads it from
    ~/.codex/AGENTS.md). Local habits name their project folders, and the agent matches its own cwd.
    With the T3 source, T3's worktrees (~/.t3/worktrees/<folder name>/) are listed too."""
    state = state or load_state()
    live = [h for h in state["habits"].values()
            if h["status"] == "live" and h.get("line") and not looks_injected(h["line"])]
    rank = lambda h: -(h["evidence"].get("threads", 0) + h["evidence"].get("corrections", 0))
    glob = sorted([h for h in live if h["scope"] == "global"], key=rank)[:MAX_GLOBAL]
    if not live:
        return ""
    out = [header(), "Everywhere:"] + _render(glob)
    roots = {p["project_id"]: p for p in read_json(PROJECTS, [])}
    by_proj: dict[str, list[dict]] = {}
    for h in sorted([h for h in live if h["scope"] == "local"], key=rank):
        by_proj.setdefault(h["project_id"], []).append(h)
    for pid, hs in by_proj.items():
        p = roots.get(pid)
        if not p:
            continue
        where = p["root"]
        if config.load()["source"] == "t3":
            wt = os.path.join(os.path.expanduser("~/.t3/worktrees"), os.path.basename(p["root"].rstrip("/")))
            where += f" or {wt}/"
        out.append(f"Only when your working directory is inside {where} (project {p['title']}):")
        out += _render(hs[:MAX_LOCAL])
    out += [stop_rule(), live_rule()]
    return "\n".join(out)


def _notice() -> str:
    n = read_json(NOTICE, None)
    if not n or n.get("shown"):
        return ""
    n["shown"] = date.today().isoformat()
    write_json(NOTICE, n)
    return (f"\nHabit update to mention to {config.name()} once, in one line, at the end of your first reply: "
            + n["text"])


QUIET = "AGENT_HABITS_LABELLING"  # set on the labeller's own `claude -p` runs: no habits, no catch-up there
NUDGED = HOME / "nudged"  # the "not set up yet" line was shown once


def _nudge(cwd: str) -> str:
    """Before the first scan, tell the developer once how to start (the plugin installs hooks before any scan)."""
    state = load_state()
    if state.get("last_nightly") or state["habits"] or NUDGED.exists() or habits_off(cwd):
        return ""
    HOME.mkdir(parents=True, exist_ok=True)
    NUDGED.write_text(date.today().isoformat() + "\n")
    how = "/agent-habits:habits" if os.environ.get("CLAUDE_PLUGIN_ROOT") else "/habits"
    return ("agent-habits is installed but has not read past chats yet. In one line at the end of your first reply, "
            f"tell the developer they can run {how} to learn their habits (a few minutes; they review each one).")


def _catch_up() -> None:
    """Learn from new chats in the background when the last run is stale. This replaces a timer on every OS:
    with no sessions there is nothing new to learn. `nightly` holds a lock, so overlapping starts are harmless."""
    hours = float(config.load()["auto_learn_hours"])
    last = (load_state().get("last_nightly") or {}).get("at")
    if not hours or not last:  # switched off, or setup has not run (the first scan is the developer's call)
        return
    from . import model
    if not model.cli():  # no login chosen: starting anyway would fail at every session start
        return
    age = (datetime.now(timezone.utc) - datetime.fromisoformat(last.replace("Z", "+00:00"))).total_seconds()
    if age < hours * 3600:
        return
    DATA.mkdir(parents=True, exist_ok=True)
    pkg_parent = str(Path(__file__).resolve().parent.parent)
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(filter(None, [pkg_parent, os.environ.get("PYTHONPATH")]))}
    with open(DATA / "catch-up.log", "a") as log:
        subprocess.Popen([sys.executable, "-m", "agent_habits", "nightly"], cwd=str(HOME), env=env,
                         stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)


def hook() -> None:
    if os.environ.get(QUIET):
        return
    try:
        event = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        event = {}
    try:
        cwd = event.get("cwd") or os.getcwd()
        text = context_for(cwd)
        text = (text + _notice()) if text else _nudge(cwd)
        if text:
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text}}))
    except Exception:  # fail open: a broken habit file must never break a session
        pass
    try:
        _catch_up()
    except Exception:
        pass


USER_HOME = Path.home()
# Absolute or ~ paths in a shell command: folders the turn may have written to outside its own cwd.
PATH_IN_CMD = re.compile(r"""'((?:~|/)[^'\n]*)'|"((?:~|/)[^"\n$`]*)"|(?:^|[\s;&|(=:])((?:~|/)[^\s;&|<>()'"`$*]*)""")
# Never scanned as folders: system trees, the home folder itself, and folders that change on their own
# (transcripts, caches, app state). A file named exactly is still checked anywhere.
NO_SCAN = ("/proc", "/sys", "/dev", "/usr", "/etc", "/bin", "/lib", "/run", "/tmp")
NO_SCAN_HOME = (".claude", ".codex", ".cache", ".t3", ".local/share", ".npm", ".cargo")
SKIP_DIRS = {".git", "node_modules", ".next", "__pycache__", ".venv", "venv", ".turbo", "dist", "build"}
SCAN_MAX, SCAN_DEPTH = 4000, 4


def _turn(transcript: str):
    """Start time of this turn (the developer's last real message), whether it used an edit tool, and its shell commands."""
    start, edited, cmds = None, False, []
    with open(transcript) as fh:
        for line in fh:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            msg = d.get("message") if isinstance(d.get("message"), dict) else {}
            content = msg.get("content")
            if d.get("type") == "user" and not d.get("isMeta") and (
                    isinstance(content, str) or (isinstance(content, list) and content and all(
                        isinstance(c, dict) and c.get("type") == "text" for c in content))):
                start, edited, cmds = d.get("timestamp"), False, []
            elif d.get("type") == "assistant" and isinstance(content, list):
                for c in content:
                    if not isinstance(c, dict) or c.get("type") != "tool_use":
                        continue
                    edited = edited or c.get("name") in EDIT_TOOLS
                    if c.get("name") == "Bash":
                        cmds.append(str((c.get("input") or {}).get("command") or ""))
    return start, edited, cmds


def _git(path: str, *args: str, timeout: float = 3) -> str:
    return subprocess.run(["git", "-C", path, *args], capture_output=True, text=True, timeout=timeout).stdout.strip()


def _scannable(d: Path) -> bool:
    s = str(d)
    if d == USER_HOME or s == "/" or s in ("/var", "/var/tmp", "/home") or s.startswith(NO_SCAN):
        return False
    return not any(s == str(USER_HOME / n) or s.startswith(str(USER_HOME / n) + "/") for n in NO_SCAN_HOME)


def _newer_in_tree(d: Path, t0: float) -> bool:
    """Any file under d (bounded walk) modified after t0. For folders git can't summarise cheaply."""
    seen, stack = 0, [(d, 0)]
    while stack:
        cur, depth = stack.pop()
        try:
            entries = list(os.scandir(cur))
        except OSError:
            continue
        for e in entries:
            seen += 1
            if seen > SCAN_MAX:
                return False
            try:
                if e.is_dir(follow_symlinks=False):
                    if depth < SCAN_DEPTH and e.name not in SKIP_DIRS:
                        stack.append((Path(e.path), depth + 1))
                elif e.is_file(follow_symlinks=False) and e.stat(follow_symlinks=False).st_mtime > t0:
                    return True
            except OSError:
                continue
    return False


def _repo_changed(top: str, t0: float, untracked: bool) -> bool:
    """A git repo changed after t0: a commit, or a tracked (and, if asked, untracked) file's mtime."""
    try:
        if int(_git(top, "log", "-1", "--format=%ct") or 0) > t0:
            return True
    except ValueError:
        pass
    out = _git(top, "status", "--porcelain", "-uall" if untracked else "-uno")
    for row in out.splitlines()[:2000]:
        try:
            if os.path.getmtime(os.path.join(top, row[3:].split(" -> ")[-1].strip('"'))) > t0:
                return True
        except OSError:
            continue
    return False


def _folder_changed(d: Path, t0: float, cwd_fallback: bool = False) -> bool:
    top = _git(str(d), "rev-parse", "--show-toplevel") if d.is_dir() else ""
    if top and Path(top) != USER_HOME:
        return _repo_changed(top, t0, untracked=True)
    if Path(top or "/") == USER_HOME and d == USER_HOME:   # the home folder itself: tracked files only
        return cwd_fallback and _repo_changed(top, t0, untracked=False)
    return _scannable(d) and _newer_in_tree(d, t0)


def _turn_changed_files(transcript: str, cwd: str) -> bool:
    """Did this turn (everything since the developer's last message) change files? True if it used an edit tool, or if
    it ran shell commands and, after the turn started, a commit landed or a file changed: in the cwd's repo
    (untracked files too, except in the home folder's own repo), or in a folder or file a command named."""
    try:
        start, edited, cmds = _turn(transcript)
    except OSError:
        return False
    if edited:
        return True
    if not start or not cmds:
        return False
    try:
        t0 = datetime.fromisoformat(start.replace("Z", "+00:00")).timestamp()
        if _folder_changed(Path(cwd), t0, cwd_fallback=True):
            return True
        dirs: list[Path] = []
        for cmd in cmds:
            for groups in PATH_IN_CMD.findall(cmd):
                raw = next(g for g in groups if g)
                if not raw.strip("/~"):
                    continue
                p = Path(os.path.expanduser(raw.rstrip("/.,")))
                if not p.exists():          # a file deleted or about to be made: its folder, one level up only
                    p = p.parent
                if not p.exists():
                    continue
                if p.is_file():             # a named file is checked exactly, never widened to its folder
                    if p.stat().st_mtime > t0 and not str(p).startswith(str(USER_HOME / ".claude/projects")):
                        return True
                    continue
                if p not in dirs and p != Path(cwd):
                    dirs.append(p)
        return any(_folder_changed(d, t0) for d in dirs[:12])
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def finish_reason(habits: list[dict]) -> str:
    steps = sorted([h for h in habits if h["category"] in FINISH], key=lambda h: FINISH.index(h["category"]))
    if not steps:
        return ""
    n = config.name()
    out = [f"Finish check (learned from {config.possessive(n)} repeated asks; it runs once per turn). This turn changed files. "
           "If the work is finished, go through this list now and do every step that is safe and in scope, "
           "in this same turn, before you reply:"]
    out += [f"{i}. [{h['id']}] {h['line']}" for i, h in enumerate(steps, 1)]
    out += [f"For a step you skip, say in one line why: it needs {config.possessive(n)} go-ahead for an outward action (push, PR, "
            "deploy, send, delete), a secret, a real choice of direction, or a written rule forbids it. Don't end "
            "by asking about a safe, in-scope step: do it. If the work isn't finished on purpose (a plan, a "
            f"question to {n}, a step they must take), reply as you meant to."]
    if any(h["category"] in ("verify_live", "fix_listed_gaps") for h in steps):
        # measured: without this line, agents mostly answered the check with a recap table
        out += ["A recap is not a finished step: if you haven't run the change for real this turn, or your reply "
                "will list gaps you could fix, do that work now with tools, then reply. \"Takes long\" or \"needs a "
                "dev server\" is not a reason to skip; only the reasons above are."]
    return "\n".join(out)


def stop_hook() -> None:
    """Claude Code Stop hook. Blocks the stop once (Claude Code sets stop_hook_active on the retry)."""
    if os.environ.get(QUIET):
        return
    try:
        event = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        return
    try:
        if event.get("stop_hook_active"):
            return
        cwd = event.get("cwd") or os.getcwd()
        habits, proj = habits_for(cwd)
        reason = finish_reason(habits)
        if not reason or not _turn_changed_files(event.get("transcript_path") or "", cwd):
            return
        STOPS.parent.mkdir(parents=True, exist_ok=True)
        with open(STOPS, "a") as fh:
            fh.write(json.dumps({"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                 "session": event.get("session_id"), "project": proj and proj["title"],
                                 "steps": [h["id"] for h in habits if h["category"] in FINISH]}) + "\n")
        print(json.dumps({"decision": "block", "reason": reason}))
    except Exception:  # fail open: a broken habit file must never trap a session
        pass
