"""Connect agents to the habits, and disconnect them: the Claude Code hooks, a marked block in every other
agent's own instructions file, and the daily run.

Edits ~/.claude/settings.json only after copying it to settings.json.bak-agent-habits-<time>. Every hook
it adds runs `<this agent-habits> inject|stop`, which is how uninstall finds them again.
"""
from __future__ import annotations

import json
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import config
from .store import CONFIG, HOME, read_json, write_json


def _exe() -> str:
    """The command the hooks and the daily run use: this very copy, never another version that is on PATH."""
    if "/archive-v" in sys.prefix and shutil.which("uvx"):  # run through uvx: its environment is a cache entry
        return "uvx agent-habits"
    entry = Path(__file__).resolve().parent.parent / "habits.py"
    if entry.exists():  # run as a skill, a plugin or a checkout
        return f"{shlex.quote(_python())} {shlex.quote(str(entry))}"
    beside = Path(sys.executable).parent / "agent-habits"  # a venv install, not activated
    return (shutil.which("agent-habits") or (str(beside) if beside.exists() else None)
            or f"{shlex.quote(sys.executable)} -m agent_habits")


def _python() -> str:
    """A Python that will still be there after an upgrade: `python3` from PATH when it is new enough."""
    found = shutil.which("python3")
    if found:
        try:
            ok = subprocess.run([found, "-c", "import sys; sys.exit(sys.version_info < (3, 9))"], timeout=5).returncode == 0
        except (OSError, subprocess.SubprocessError):
            ok = False
        if ok:
            return found
    return sys.executable


def _ours(group: dict) -> bool:
    for h in group.get("hooks", []):
        cmd = h.get("command") or ""
        if ("agent-habits" in cmd or "agent_habits" in cmd or "habits/scripts/habits.py" in cmd) and cmd.split()[-1:] in (["inject"], ["stop"]):
            return True
    return False


def _backup(settings: Path) -> None:
    if settings.exists():
        base = settings.name + f".bak-agent-habits-{time.strftime('%Y%m%d-%H%M%S')}"
        dest, n = settings.with_name(base), 1
        while dest.exists():  # never overwrite an earlier backup, even within the same second
            dest, n = settings.with_name(f"{base}-{n}"), n + 1
        shutil.copy2(settings, dest)


def add_hooks(settings: Path) -> None:
    """The Claude Code hooks: habits at session start, the finish check at the end of a turn."""
    data = read_json(settings, {}) if settings.exists() else {}
    if settings.exists() and not (isinstance(data, dict) and data):
        if settings.read_text(encoding="utf-8").strip() not in ("", "{}"):
            sys.exit(f"{settings} is not valid JSON; fix it first")
        data = {}
    _backup(settings)
    hooks = data.setdefault("hooks", {})
    exe = _exe()
    entry = shlex.split(exe)[-1]
    if entry.endswith("habits.py"):
        # Deleting the skill folder must leave a hook that does nothing: Python exits 2 on a missing file, and
        # Claude Code reads a Stop hook's 2 as "do not let the agent stop".
        exe = f"test ! -f {shlex.quote(entry)} || {exe}"
    for event, sub in (("SessionStart", "inject"), ("Stop", "stop")):
        groups = [g for g in hooks.get(event, []) if not _ours(g)]
        groups.append({"matcher": "" if event == "SessionStart" else ".*",
                       "hooks": [{"type": "command", "command": f"{exe} {sub}", "timeout": 10}]})
        hooks[event] = groups
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Claude Code: hooks added to {settings}" + (" (backup next to it)" if len(data) > 1 or data != {"hooks": hooks} else ""))


def hooked(settings: Path) -> bool:
    return any(_ours(g) for g in read_json(settings, {}).get("hooks", {}).get("SessionStart", []))


def install(settings: Path, agents: list[str], daily: str | None = None, model_cli: str | None = None) -> None:
    """Connect exactly these agents. `daily` is HH:MM, "off", or None to leave the daily run as it is."""
    from . import deliver, model, schedule, setup
    from .store import load_state
    missing = [a for a in agents if a != "claude-code" and a not in deliver.detect()]
    if missing:
        sys.exit("Not installed on this machine: " + ", ".join(deliver.NAMES[a] for a in missing))
    cfg = {k: v for k, v in config.DEFAULTS.items() if k in ("name", "source")}
    cfg.update(read_json(CONFIG, {}))
    if model_cli:
        cfg["model_cli"] = model_cli
    dropped = set(deliver.enabled()) - set(agents)
    cfg.update(write_to=[a for a in agents if a != "claude-code"], codex=False)
    write_json(CONFIG, cfg)
    if "claude-code" in agents and setup.plugin_installed():
        print("Claude Code: the plugin brings its own hooks")
    elif "claude-code" in agents:
        add_hooks(settings)
    elif hooked(settings):
        remove_hooks(settings)
    for a in dropped:
        deliver.write_block(deliver.path(a), "")
        print(f"{deliver.NAMES[a]}: block removed from {deliver.path(a)}")
    deliver.sync(load_state())
    for a in deliver.enabled():
        print(f"{deliver.NAMES[a]}: a marked block in {deliver.path(a)}")
    if daily == "off":
        schedule.off()
        write_json(CONFIG, {**cfg, "auto_learn_hours": 0})  # the session hook must not learn either
        print("Nothing is read on its own any more. /habits still works by hand.")
    elif daily:
        if model.cli():
            write_json(CONFIG, {**cfg, "auto_learn_hours": config.DEFAULTS["auto_learn_hours"]})
            print(schedule.on([*shlex.split(_exe()), "nightly"], daily) + f" It uses your {model.cli()} login.")
        elif model.available():
            sys.exit("Choose who does the daily reading: --model-cli " + " or --model-cli ".join(model.available()))
        else:
            print("No daily run: it needs the claude or codex command, logged in. /habits still works by hand.")


def remove_hooks(settings: Path) -> None:
    data = read_json(settings, None)
    if not hooked(settings) or not isinstance(data, dict):
        return
    _backup(settings)
    for event in ("SessionStart", "Stop"):
        kept = [g for g in data["hooks"].get(event, []) if not _ours(g)]
        if kept:
            data["hooks"][event] = kept
        else:
            data["hooks"].pop(event, None)
    settings.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Claude Code: hooks removed from {settings}")


def uninstall(settings: Path) -> None:
    from . import deliver, schedule
    remove_hooks(settings)
    for f in deliver.remove_all():
        print(f"Block removed from {f}")
    if schedule.off():
        print("Daily run removed.")
    print(f"Your habits and their evidence stay in {HOME} until you delete it.")
