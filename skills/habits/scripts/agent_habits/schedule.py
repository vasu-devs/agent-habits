"""The end-of-day run: once a day the operating system starts `nightly`, which reads only that day's new chats.

systemd user timer on Linux, launchd on macOS, a crontab line anywhere else. systemd and launchd run a missed
time at the next chance (laptop asleep or off); with cron, the Claude Code session hook is the catch-up.
"""
from __future__ import annotations

import os
import plistlib
import re
import shutil
import subprocess
import sys
from pathlib import Path

UNITS = Path.home() / ".config/systemd/user"
PLIST = Path.home() / "Library/LaunchAgents/com.agent-habits.daily.plist"
MARK = "# agent-habits daily"


def _run(*cmd: str, **kw) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=20, **kw)
    except (OSError, subprocess.SubprocessError):
        return subprocess.CompletedProcess(cmd, 1, "", "")


def _path() -> str:
    """Schedulers start with a bare PATH; the agent CLIs usually live in ~/.local/bin or a node folder."""
    dirs = [str(Path(p).parent) for p in (shutil.which("claude"), shutil.which("codex"), shutil.which("node"),
                                          shutil.which("git"), sys.executable) if p]
    return ":".join(dict.fromkeys(dirs + ["/usr/local/bin", "/usr/bin", "/bin"]))


def _env() -> dict[str, str]:
    keep = {k: os.environ[k] for k in ("HABITS_HOME", "CLAUDE_CONFIG_DIR", "CODEX_HOME") if os.environ.get(k)}
    return {"PATH": _path(), **keep}


def _systemd() -> bool:
    return bool(shutil.which("systemctl")) and _run("systemctl", "--user", "show-environment").returncode == 0


def on(command: list[str], at: str) -> str:
    """Start `command` every day at HH:MM. Returns a sentence saying what was set up."""
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", at):
        sys.exit("Give the time as HH:MM, for example 21:00.")
    off()
    hour, minute = map(int, at.split(":"))
    if sys.platform == "darwin":
        PLIST.parent.mkdir(parents=True, exist_ok=True)
        PLIST.write_bytes(plistlib.dumps({
            "Label": "com.agent-habits.daily", "ProgramArguments": command, "EnvironmentVariables": _env(),
            "StartCalendarInterval": {"Hour": hour, "Minute": minute}, "ProcessType": "Background"}))
        done = _run("launchctl", "bootstrap", f"gui/{os.getuid()}", str(PLIST)).returncode == 0
        how = "launchd"
    elif _systemd():
        quote = lambda s: '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%") + '"'
        UNITS.mkdir(parents=True, exist_ok=True)
        (UNITS / "agent-habits.service").write_text(
            "[Unit]\nDescription=agent-habits: learn from today's chats\n\n[Service]\nType=oneshot\n"
            + "".join(f"Environment={quote(f'{k}={v}')}\n" for k, v in _env().items())
            + "ExecStart=" + " ".join(quote(c) for c in command) + "\n")
        (UNITS / "agent-habits.timer").write_text(
            f"[Unit]\nDescription=agent-habits every day\n\n[Timer]\nOnCalendar=*-*-* {at}:00\nPersistent=true\n\n"
            "[Install]\nWantedBy=timers.target\n")
        _run("systemctl", "--user", "daemon-reload")
        done = _run("systemctl", "--user", "enable", "--now", "agent-habits.timer").returncode == 0
        how = "a systemd timer"
    elif shutil.which("crontab"):
        import shlex
        env = " ".join(f"{k}={shlex.quote(v)}" for k, v in _env().items())
        job = f"{env} {shlex.join(command)} >/dev/null 2>&1".replace("%", r"\%")
        done = _run("crontab", "-", input=_crontab() + f"{minute} {hour} * * * {job} {MARK}\n").returncode == 0
        how = "cron"
    else:
        return "No scheduler found (systemd, launchd or cron), so there is no daily run. /habits still works by hand."
    if not done:
        off()
        return f"Could not start {how}, so there is no daily run. /habits still works by hand."
    return f"Learns every day at {at}, through {how}."


def _crontab() -> str:
    """The current crontab without our line."""
    lines = _run("crontab", "-l").stdout.splitlines(keepends=True)
    return "".join(l for l in lines if not l.rstrip().endswith(MARK))


def off() -> bool:
    """Remove the daily run, whichever scheduler holds it. True if there was one."""
    had = PLIST.exists() or (UNITS / "agent-habits.timer").exists()
    if PLIST.exists():
        _run("launchctl", "bootout", f"gui/{os.getuid()}/com.agent-habits.daily")
        PLIST.unlink()
    if (UNITS / "agent-habits.timer").exists():
        _run("systemctl", "--user", "disable", "--now", "agent-habits.timer")
        for name in ("agent-habits.service", "agent-habits.timer"):
            (UNITS / name).unlink(missing_ok=True)
        _run("systemctl", "--user", "daemon-reload")
    if shutil.which("crontab") and MARK in _run("crontab", "-l").stdout:
        _run("crontab", "-", input=_crontab())
        had = True
    return had


def status() -> str:
    timer = UNITS / "agent-habits.timer"
    if timer.exists():
        return "every day at " + re.search(r"OnCalendar=\S+ (\d\d:\d\d)", timer.read_text() + "OnCalendar=* 00:00")[1]
    if PLIST.exists():
        t = plistlib.loads(PLIST.read_bytes())["StartCalendarInterval"]
        return f"every day at {t['Hour']:02d}:{t['Minute']:02d}"
    if shutil.which("crontab"):
        for l in _run("crontab", "-l").stdout.splitlines():
            if l.rstrip().endswith(MARK):
                minute, hour = l.split()[:2]
                return f"every day at {int(hour):02d}:{int(minute):02d}"
    return ""
