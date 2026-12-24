"""Source "claude-code" (the default): pairs from Claude Code's own transcripts, read-only.

Claude Code keeps every session as JSONL under ~/.claude/projects/<folder>/<session>.jsonl. A pair links
one of the developer's typed messages to everything the agent did since their previous message in the same
session: files it edited, commands it ran, tools it used, and the end of its last reply. The first message
of a session is a new task, never a follow-up; it is kept (marked "first") only to be read for stated rules. No model is used.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Iterator

from . import config, files
from .features import VISUAL_TOOLS, changed, command, empty, finish, own_words
from .scrub import has_secret, scrub

AGENT_TAIL_CHARS = 700
ASK_CHARS = 700
EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
# Text Claude Code itself puts in the user's turn: slash commands, hook feedback, interruptions.
NOT_TYPED = ("<command-name>", "<local-command", "<command-message>", "Caveat:", "Stop hook feedback",
             "[Request interrupted", "<task-notification>", "<system-reminder>",
             # T3 Code, when it hosts the session: results of delegated tasks, messages from other agents,
             # context handoffs, restart notes and its own resume prompt
             "Delegated task node:", "[T3 Code: the agent in", "Context handoff (", "Note: the T3 server restarted",
             "Continue where you left off. Your last turn was cut short", "Update on pull request #")
RESUME = {"Continue where you left off."}
DELEGATED = re.compile(r"^Act as (?:the|a|an) [\w -]{1,40} sub-?agent", re.I)  # a brief written by another agent
HEADLESS = {"sdk-cli"}  # `claude -p` runs: scripts, not a person typing


def _typed(entry: dict) -> str | None:
    """The developer's typed text, or None if this entry is a tool result, hook output or meta message."""
    if entry.get("type") != "user" or entry.get("isMeta") or entry.get("isCompactSummary"):
        return None
    content = (entry.get("message") or {}).get("content")
    if isinstance(content, list):
        if not content or not all(isinstance(c, dict) and c.get("type") == "text" for c in content):
            return None
        content = "\n".join(c.get("text", "") for c in content)
    if not isinstance(content, str):
        return None
    text = content.strip()
    if not text or text.startswith(NOT_TYPED) or text.startswith("/") or text in RESUME:
        return None
    return text


def _project(cwd: str, cache: dict) -> tuple[str, str]:
    """A project is the main git checkout a session ran in (worktrees count as their repo), else its folder."""
    if cwd not in cache:
        root = cwd
        try:
            out = subprocess.run(["git", "-C", cwd, "rev-parse", "--path-format=absolute", "--git-common-dir"],
                                 capture_output=True, text=True, timeout=3).stdout.strip()
            if out.endswith("/.git"):
                root = os.path.dirname(out)
        except (OSError, subprocess.SubprocessError):
            pass
        cache[cwd] = (root, os.path.basename(root.rstrip("/")) or root)
    return cache[cwd]


def _session_pairs(path: Path, since: str, cache: dict, skip: set) -> Iterator[dict]:
    f, tools, last_text, started, cwd, headless = empty(), set(), "", False, None, False
    with path.open("rb") as fh:
        for line in fh:
            if b'"type":"tool_result"' in line:  # tool output: most of the file, and never typed
                continue
            try:
                e = json.loads(line.decode("utf-8", "ignore"))
            except ValueError:
                continue
            if e.get("entrypoint") in HEADLESS:
                headless = True
            cwd = e.get("cwd") or cwd
            text = _typed(e)
            if text is not None:
                if headless or (not started and DELEGATED.search(text)):
                    return
                if started and last_text and e.get("timestamp", "") >= since and e.get("uuid") not in skip:
                    own = own_words(text)
                    tail = last_text[-AGENT_TAIL_CHARS:]
                    if len(own.replace("[pasted text]", "").strip()) >= 3 and not (has_secret(own) or has_secret(tail)):
                        root, title = _project(cwd or str(path.parent), cache)
                        yield {"pair_id": e["uuid"], "thread": e.get("sessionId") or path.stem,
                               "project_id": root, "project": title, "prev_run": None, "provider": "claude",
                               "at": e["timestamp"][:19] + "Z", "features": finish(f, tools, last_text),
                               "agent_tail": scrub(tail), "ask": scrub(own[:ASK_CHARS])}
                elif not started and e.get("timestamp", "") >= since and e.get("uuid") not in skip:
                    own = own_words(text)  # a session's first message: a new task, but it can state a rule
                    if len(own.replace("[pasted text]", "").strip()) >= 3 and not has_secret(own):
                        root, title = _project(cwd or str(path.parent), cache)
                        yield {"pair_id": e["uuid"], "thread": e.get("sessionId") or path.stem,
                               "project_id": root, "project": title, "prev_run": None, "provider": "claude",
                               "at": e["timestamp"][:19] + "Z", "features": {}, "agent_tail": "",
                               "ask": scrub(own[:ASK_CHARS]), "first": True}
                started, f, tools, last_text = True, empty(), set(), ""
                continue
            if e.get("type") != "assistant":
                continue
            for c in (e.get("message") or {}).get("content") or []:
                if not isinstance(c, dict):
                    continue
                if c.get("type") == "text" and c.get("text", "").strip():
                    last_text = c["text"]
                elif c.get("type") == "tool_use":
                    name, inp = c.get("name") or "", c.get("input") or {}
                    tools.add(name.split("__")[-1])
                    if name in EDIT_TOOLS:
                        changed(f, str(inp.get("file_path") or inp.get("notebook_path") or ""))
                    elif name == "Bash":
                        command(f, str(inp.get("command") or ""))
                    f["showed_visual"] |= bool(VISUAL_TOOLS.search(name))
                    f["opened_pr"] |= "pull_request_create" in name


def iter_pairs(days: float = 45, skip: set | None = None, root: Path | None = None) -> Iterator[dict]:
    root = root or Path(config.load()["claude_projects"])
    since_ts = time.time() - days * 86400
    since = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(since_ts))
    yield from files.pairs(_session_pairs, files.recent(root.glob("*/*.jsonl"), since_ts), since, skip or set())


def project_map(pairs: list[dict]) -> list[dict]:
    """Projects seen in the pairs, with their folders, for the session hook."""
    seen = {}
    for p in pairs:
        if p.get("project_id") and p["project_id"] not in seen:
            seen[p["project_id"]] = {"project_id": p["project_id"], "title": p["project"], "root": p["project_id"]}
    return list(seen.values())
