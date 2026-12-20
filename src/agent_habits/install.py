"""Install and remove the Claude Code hooks, the opt-in Codex block and the hourly timer.

Edits ~/.claude/settings.json only after copying it to settings.json.bak-agent-habits-<time>. Every hook
it adds runs `<this agent-habits> inject|stop`, which is how uninstall finds them again.
"""
from __future__ import annotations

import json
import shlex
import shutil
import sys
import time
from pathlib import Path

from . import config
from .store import CONFIG, read_json, write_json

UNIT_DIR = Path.home() / ".config/systemd/user"


def _exe() -> str:
    """The command the hooks run. Prefer the installed script (uv tool, pipx, a venv); run from a source
    checkout, name the source folder, since nothing else would find the package."""
    beside = Path(sys.executable).parent / "agent-habits"  # a venv install, not activated
    found = shutil.which("agent-habits") or (str(beside) if beside.exists() else None)
    if found and "/plugins/" not in found:  # the plugin's bin/ is on PATH only inside its own sessions
        return found
    src = Path(__file__).resolve().parent.parent
    return f"env PYTHONPATH={shlex.quote(str(src))} {shlex.quote(sys.executable)} -m agent_habits.cli"


def _unit_path() -> str:
    """systemd user units get a bare PATH; `claude` usually lives in ~/.local/bin or a node bin folder."""
    dirs = [str(Path(p).parent) for p in (shutil.which("claude"), shutil.which("git"), sys.executable) if p]
    dirs += ["/usr/local/bin", "/usr/bin", "/bin"]
    return ":".join(dict.fromkeys(dirs))


def _ours(group: dict) -> bool:
    for h in group.get("hooks", []):
        cmd = h.get("command") or ""
        if ("agent-habits" in cmd or "agent_habits" in cmd) and cmd.split()[-1:] in (["inject"], ["stop"]):
            return True
    return False


def _backup(settings: Path) -> None:
    if settings.exists():
        base = settings.name + f".bak-agent-habits-{time.strftime('%Y%m%d-%H%M%S')}"
        dest, n = settings.with_name(base), 1
        while dest.exists():  # never overwrite an earlier backup, even within the same second
            dest, n = settings.with_name(f"{base}-{n}"), n + 1
        shutil.copy2(settings, dest)


def install(settings: Path, codex: bool = False, timer: bool = False, quiet: bool = False) -> None:
    data = read_json(settings, {}) if settings.exists() else {}
    if settings.exists() and not isinstance(data, dict):
        sys.exit(f"{settings} is not valid JSON; fix it first")
    _backup(settings)
    hooks = data.setdefault("hooks", {})
    exe = _exe()
    for event, sub in (("SessionStart", "inject"), ("Stop", "stop")):
        groups = [g for g in hooks.get(event, []) if not _ours(g)]
        groups.append({"matcher": "" if event == "SessionStart" else ".*",
                       "hooks": [{"type": "command", "command": f"{exe} {sub}", "timeout": 10}]})
        hooks[event] = groups
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(json.dumps(data, indent=2) + "\n")
    print(f"hooks added to {settings} (backup next to it)")
    if quiet:  # setup has already written the settings and run the first scan
        return

    cfg = read_json(CONFIG, {})
    if codex:
        cfg["codex"] = True
    write_json(CONFIG, {**{k: v for k, v in config.DEFAULTS.items() if k in ("name", "source")}, **cfg})
    print(f"settings: {CONFIG} (set \"name\" to how agents should call you)")
    if codex:
        from .cli import sync_codex
        from .store import load_state
        sync_codex(load_state())
        print(f"habits written to {config.load()['codex_agents']} (if it exists), and kept in sync by nightly")

    if timer:
        UNIT_DIR.mkdir(parents=True, exist_ok=True)
        (UNIT_DIR / "agent-habits.service").write_text(
            "[Unit]\nDescription=agent-habits: learn repeated follow-up asks\n\n"
            f"[Service]\nType=oneshot\nEnvironment=PATH={_unit_path()}\nExecStart={exe} nightly\n")
        (UNIT_DIR / "agent-habits.timer").write_text(
            "[Unit]\nDescription=Run agent-habits hourly\n\n"
            "[Timer]\nOnCalendar=hourly\nPersistent=true\n\n[Install]\nWantedBy=timers.target\n")
        print("timer written; start it with: systemctl --user daemon-reload && "
              "systemctl --user enable --now agent-habits.timer")
    print("first run: `agent-habits setup` reads your last month of chats and lets you review each habit")


def uninstall(settings: Path) -> None:
    data = read_json(settings, None)
    if isinstance(data, dict) and data.get("hooks"):
        _backup(settings)
        for event in ("SessionStart", "Stop"):
            kept = [g for g in data["hooks"].get(event, []) if not _ours(g)]
            if kept:
                data["hooks"][event] = kept
            else:
                data["hooks"].pop(event, None)
        settings.write_text(json.dumps(data, indent=2) + "\n")
        print(f"hooks removed from {settings}")
    agents = Path(config.load()["codex_agents"])
    if agents.exists():
        from .cli import BEGIN, END
        text = agents.read_text()
        if BEGIN in text and END in text:
            head, rest = text.split(BEGIN, 1)
            agents.write_text(head.rstrip("\n") + "\n" + rest.split(END, 1)[1].lstrip("\n"))
            print(f"habit block removed from {agents}")
    if (UNIT_DIR / "agent-habits.timer").exists():
        print("timer files removed; if it was running: systemctl --user disable --now agent-habits.timer")
    for name in ("agent-habits.service", "agent-habits.timer"):
        (UNIT_DIR / name).unlink(missing_ok=True)
    print("done; your habit data stays in the data folder until you delete it")
