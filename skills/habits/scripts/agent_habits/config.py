"""User settings, in <HABITS_HOME>/config.json. Everything personal lives here, not in the code.

  name              who the agents work for, as it appears in prompts and habit lines ("the developer")
  source            "t3" reads a T3 Code database instead of the agents' own logs
  sources           agents whose logs are read: ["claude-code", "codex"]; empty = every one installed
  codex_sessions    Codex's session logs folder
  model_cli         which CLI labels chats: "claude", "codex" or "auto" (setup prompts when both are installed)
  codex_model       model for codex exec (empty: Codex's default)
  claude_projects   the Claude Code transcripts folder
  t3_db             the T3 Code database, read-only (source "t3")
  model             model alias passed to `claude -p` for labelling and wording
  categories        extra kinds of follow-up ask, {"name": "one-line definition"}
  drop_categories   built-in kinds to switch off
  codex             also write the habits into a marked block of `codex_agents` (true/false)
  codex_agents      Codex's global instructions file
  learn_since       the nightly run labels nothing older than this (set when an agent reads the backlog)
  auto_learn_hours  a session start runs a background catch-up when the last run is older than this (0: off)
"""
from __future__ import annotations

import os

from .store import CONFIG, read_json

DEFAULTS = {
    "name": "the developer",
    "source": "claude-code",
    "claude_projects": "~/.claude/projects",
    "t3_db": "~/.t3/userdata/statev2.sqlite",
    "codex_sessions": "~/.codex/sessions",
    "gemini_tmp": "~/.gemini/tmp",
    "openclaw_agents": os.path.join(os.getenv("OPENCLAW_STATE_DIR", "~/.openclaw"), "agents"),
    "opencode_db": os.path.join(os.getenv("XDG_DATA_HOME", "~/.local/share"), "opencode/opencode.db"),
    "sources": [],
    "model_cli": "auto",
    "codex_model": "",
    "model": "sonnet",
    "categories": {},
    "drop_categories": [],
    "codex": False,
    "codex_agents": "~/.codex/AGENTS.md",
    "learn_since": "",
    "auto_learn_hours": 24,
}


def load() -> dict:
    cfg = {**DEFAULTS, **read_json(CONFIG, {})}
    for key in ("claude_projects", "t3_db", "codex_agents", "codex_sessions", "gemini_tmp", "opencode_db", "openclaw_agents"):
        cfg[key] = os.path.expanduser(cfg[key])
    return cfg


def name() -> str:
    return load()["name"]


def possessive(n: str | None = None) -> str:
    n = n or name()
    return n + ("'" if n.endswith("s") else "'s")
