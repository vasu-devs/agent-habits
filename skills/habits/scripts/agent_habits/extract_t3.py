"""Source "t3": (what the agent just did -> what the developer asked next) pairs from the T3 Code
database, read-only. T3 Code runs Claude and Codex agents in threads; each pair links one of the
developer's messages to the run before it in the same thread. No model is used.
"""
from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator

from . import config
from .features import VISUAL_TOOLS, changed, command, empty, finish, own_words
from .scrub import has_secret, scrub

AGENT_TAIL_CHARS = 700
ASK_CHARS = 700


def connect(db: Path | None = None) -> sqlite3.Connection:
    db = db or Path(config.load()["t3_db"])
    return sqlite3.connect(f"file:{db}?mode=ro", uri=True)


def _features(conn: sqlite3.Connection, run_id: str) -> tuple[dict, str]:
    f = empty()
    last_text = ""
    tools = set()
    for typ, payload in conn.execute(
            "select type, payload_json from orchestration_v2_projection_turn_items where run_id=? order by ordinal",
            (run_id,)):
        try:
            p = json.loads(payload)
        except ValueError:
            continue
        if typ == "file_change":
            paths = [c.get("path", "") for c in p.get("changes") or []] or [p.get("fileName") or ""]
            for path in paths:
                changed(f, path)
        elif typ == "command_execution":
            cmd = p.get("input") if isinstance(p.get("input"), str) else json.dumps(p.get("input") or "")
            command(f, cmd)
        elif typ == "dynamic_tool":
            name = p.get("toolName") or ""
            tools.add(name.split(".")[-1])
            f["showed_visual"] |= bool(VISUAL_TOOLS.search(name))
            f["opened_pr"] |= "pull_request_create" in name
        elif typ == "assistant_message" and p.get("text"):
            last_text = p["text"]
    return finish(f, tools, last_text), last_text


def iter_pairs(days: float = 45, conn: sqlite3.Connection | None = None, skip: set | None = None) -> Iterator[dict]:
    conn = conn or connect()
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S")
    projects = dict(conn.execute("select project_id, title from projection_projects"))
    skip = skip or set()
    thread_project = dict(conn.execute("select thread_id, project_id from orchestration_v2_projection_threads"))
    rows = conn.execute(
        """select m.message_id, m.thread_id, m.run_id, m.created_at, json_extract(m.payload_json,'$.text'),
                  r.ordinal, r.provider
           from orchestration_v2_projection_messages m
           join orchestration_v2_projection_runs r on r.run_id = m.run_id
           where m.role='user' and m.created_at >= ?
             and coalesce(json_extract(m.payload_json,'$.createdBy'),'user')='user'
           order by m.created_at""", (since,)).fetchall()
    seen_runs = set()
    for msg_id, thread, run_id, at, text, ordinal, provider in rows:
        if run_id in seen_runs:  # one pair per run: the message that started it
            continue
        seen_runs.add(run_id)
        if msg_id in skip:  # already stored; the run is still marked seen above
            continue
        own = own_words(text or "")
        if len(own.replace("[pasted text]", "").strip()) < 3 or own.lstrip().startswith("/"):
            continue
        prev = conn.execute(
            """select run_id from orchestration_v2_projection_runs
               where thread_id=? and ordinal<? and status not in ('rolled_back','queued')
               order by ordinal desc limit 1""", (thread, ordinal)).fetchone()
        if not prev:  # a thread's first message: a new task, never a follow-up, but it can state a rule
            if not has_secret(own):
                yield {"pair_id": msg_id, "thread": thread, "project_id": thread_project.get(thread),
                       "project": projects.get(thread_project.get(thread), "?"), "prev_run": None,
                       "source": "t3", "provider": provider, "at": at[:19] + "Z", "features": {}, "agent_tail": "",
                       "ask": scrub(own[:ASK_CHARS]), "first": True}
            continue
        features, agent_text = _features(conn, prev[0])
        if not agent_text:
            continue
        if has_secret(own) or has_secret(agent_text[-AGENT_TAIL_CHARS:]):
            continue  # drop, never redact-and-send
        yield {
            "pair_id": msg_id,
            "thread": thread,
            "project_id": thread_project.get(thread),
            "project": projects.get(thread_project.get(thread), "?"),
            "prev_run": prev[0],
            "source": "t3", "provider": provider,
            "at": at[:19] + "Z",
            "features": features,
            "agent_tail": scrub(agent_text[-AGENT_TAIL_CHARS:]),
            "ask": scrub(own[:ASK_CHARS]),
        }


def project_map(conn: sqlite3.Connection | None = None) -> list[dict]:
    """T3 projects with their folders, for the session hook (which never opens the database)."""
    conn = conn or connect()
    rows = conn.execute("select project_id, title, workspace_root from projection_projects where deleted_at is null")
    return [{"project_id": pid, "title": t, "root": root} for pid, t, root in rows if root]
