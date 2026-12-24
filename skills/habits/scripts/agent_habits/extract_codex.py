"""Source "codex": pairs from Codex's own session logs (~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl), read-only.

Same pair shape as extract_claude: one typed message from the developer, plus what the agent did since their
previous message (files changed, commands run, tools used, the end of its last reply). Only sessions a person
typed into count: `codex exec` runs and sub-agent sessions are skipped, and so is text Codex or a host app puts
in the user's turn (AGENTS.md, environment context, review requests, handoffs).

Codex logs tools two ways and both are read: plain calls (`shell`, `exec_command`, `apply_patch`) and code
mode, where one `exec` call holds a script that calls `tools.exec_command({cmd: ...})` and so on.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path
from typing import Iterator

from . import config, files
from .extract_claude import AGENT_TAIL_CHARS, ASK_CHARS, DELEGATED, NOT_TYPED, RESUME, _project
from .features import VISUAL_TOOLS, changed, command, empty, finish, own_words
from .scrub import has_secret, scrub

TYPED_SOURCES = {"cli", "vscode"}  # interactive sessions; "exec" and {"subagent": ...} are not a person typing
NOT_TYPED_CODEX = NOT_TYPED + ("<", "# AGENTS.md instructions", "[Historical user",
                               "Automatic approval review", "[T3 Code:")
NOISE = re.compile(rb'"type":"(?:event_msg|reasoning|function_call_output|custom_tool_call_output)"')
CODE_TOOL = re.compile(r"\btools\.(\w+)\(")
CODE_CMD = re.compile(r"""\bcmd\s*:\s*(?:"((?:[^"\\]|\\.)*)"|'((?:[^'\\]|\\.)*)'|`([^`]*)`)""")
PATCH_FILE = re.compile(r"\*\*\* (?:Update|Add) File: (\S+)")


def _typed(p: dict) -> str | None:
    if p.get("type") != "message" or p.get("role") != "user":
        return None
    parts = [c.get("text", "") for c in p.get("content") or [] if isinstance(c, dict) and c.get("type") == "input_text"]
    text = "\n".join(parts).strip()
    if not text or text.startswith(NOT_TYPED_CODEX) or text.startswith("/") or text in RESUME:
        return None
    return text


def _questions(p: dict) -> list[str]:
    """Questions the agent put to the developer. Some hosts file the answer as a user message that starts
    with the question, which would read as the developer's own words."""
    if not str(p.get("name") or "").startswith("request_user_input"):
        return []
    try:
        items = json.loads(p.get("arguments") or p.get("input") or "").get("questions", [])
        return [str(q[k]).strip() for q in items for k in ("title", "question") if q.get(k)]
    except (ValueError, AttributeError, TypeError):
        return []


def _tool(p: dict, f: dict, tools: set) -> None:
    """Fold one tool call into the run's features."""
    name = p.get("name") or ""
    raw = p.get("input") if p.get("type") == "custom_tool_call" else p.get("arguments")
    raw = raw if isinstance(raw, str) else json.dumps(raw or {})
    if name in ("exec", "js"):  # code mode: the script names the real tools
        tools.update(CODE_TOOL.findall(raw))
        for m in CODE_CMD.finditer(raw):
            command(f, next(g for g in m.groups() if g is not None))
    else:
        tools.add(name)
        if name in ("shell", "exec_command", "local_shell"):
            try:
                args = json.loads(raw)
            except ValueError:
                args = {}
            cmd = args.get("cmd") or args.get("command") or ""
            command(f, " ".join(cmd) if isinstance(cmd, list) else str(cmd))
    for path in PATCH_FILE.findall(raw):
        changed(f, path)
    f["showed_visual"] |= bool(VISUAL_TOOLS.search(" ".join(tools)))


def _session_pairs(path: Path, since: str, cache: dict, skip: set) -> Iterator[dict]:
    f, tools, last_text, started, cwd, thread = empty(), set(), "", False, None, path.stem
    asked: list[str] = []
    with path.open("rb") as fh:
        for line in fh:
            if NOISE.search(line, 0, 300):  # tool output, reasoning, UI events: most of the file, never typed
                continue
            try:
                e = json.loads(line.decode("utf-8", "ignore"))
            except ValueError:
                continue  # a live session's last line can be half written
            p = e.get("payload") or {}
            kind = e.get("type")
            if kind == "session_meta":
                if not isinstance(p.get("source"), str) or p["source"] not in TYPED_SOURCES or p.get("originator") == "codex_exec":
                    return
                cwd, thread = p.get("cwd") or cwd, p.get("id") or thread
                continue
            if kind == "turn_context":
                cwd = p.get("cwd") or cwd
                continue
            if kind != "response_item":
                continue
            text = _typed(p)
            if text is not None:
                for question in asked:
                    text = text.replace(question, "")
                text = text.strip()
                at = (e.get("timestamp") or "")[:19]
                if not started and DELEGATED.search(text):
                    return  # a sub-agent thread opened by another agent's brief
                pid = "codex:" + (p.get("id") or hashlib.sha1(f"{thread}|{at}|{text[:200]}".encode()).hexdigest()[:20])
                if at >= since[:19] and pid not in skip:
                    own = own_words(text)
                    tail = last_text[-AGENT_TAIL_CHARS:]
                    ok = len(own.replace("[pasted text]", "").strip()) >= 3 and not has_secret(own)
                    if ok and started and last_text and not has_secret(tail):
                        root, title = _project(cwd or str(path.parent), cache)
                        yield {"pair_id": pid, "thread": thread, "project_id": root, "project": title,
                               "prev_run": None, "provider": "codex", "at": at + "Z",
                               "features": finish(f, tools, last_text), "agent_tail": scrub(tail),
                               "ask": scrub(own[:ASK_CHARS])}
                    elif ok and not started:  # a thread's first message: a new task, read only for rules
                        root, title = _project(cwd or str(path.parent), cache)
                        yield {"pair_id": pid, "thread": thread, "project_id": root, "project": title,
                               "prev_run": None, "provider": "codex", "at": at + "Z", "features": {},
                               "agent_tail": "", "ask": scrub(own[:ASK_CHARS]), "first": True}
                started, f, tools, last_text = True, empty(), set(), ""
                continue
            if p.get("type") == "message" and p.get("role") == "assistant":
                said = "\n".join(c.get("text", "") for c in p.get("content") or []
                                 if isinstance(c, dict) and c.get("type") == "output_text").strip()
                if said:
                    last_text = said
            elif p.get("type") in ("function_call", "custom_tool_call"):
                _tool(p, f, tools)
                asked += _questions(p)


def iter_pairs(days: float = 45, skip: set | None = None, root: Path | None = None) -> Iterator[dict]:
    root = root or Path(config.load()["codex_sessions"])
    since_ts = time.time() - days * 86400
    since = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(since_ts))
    yield from files.pairs(_session_pairs, files.recent(root.glob("**/*.jsonl"), since_ts), since, skip or set())
