"""Read-only adapters for local chat histories. Never import tool output or reasoning."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import re
import subprocess
import time
from contextlib import closing
from datetime import datetime, timezone
from itertools import groupby
from pathlib import Path

from . import config
from .extract_claude import ASK_CHARS, AGENT_TAIL_CHARS, NOT_TYPED, RESUME, _project
from .features import VISUAL_TOOLS, changed, command, empty, finish, own_words
from .scrub import has_secret, scrub


def _time(value):
    try:
        if isinstance(value, (float, int)):
            return value / 1000 if value > 1e11 else value
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp()
    except (ValueError, OverflowError, OSError):
        return 0


def _json(raw):
    try:
        obj = json.loads(raw)
        return obj if isinstance(obj, dict) else {}
    except (ValueError, TypeError, UnicodeError):
        return {}


def _parts(content):
    for p in content if isinstance(content, list) else [content]:
        if isinstance(p, str):
            yield {"text": p}
        elif isinstance(p, dict) and not (p.get("ignored") or p.get("synthetic") or p.get("thought")):
            yield p


def _text(content):
    return "\n".join(p["text"] for p in _parts(content)
                     if p.get("type", "text") == "text" and isinstance(p.get("text"), str)).strip()


def _pairs(source, sid, directory, turns, since, skip, cache):
    thread = f"{source}:{sid}"
    first, last, f, tools = True, "", empty(), set()
    for mid, stamp, role, content, calls in turns:
        text = _text(content)
        if role in ("assistant", "gemini"):
            last = text or last
            for tool in _parts(calls):
                name = str(tool.get("name") or tool.get("tool") or "")
                if not name:
                    continue
                tools.add(name)
                args = tool.get("arguments") or tool.get("args") or (tool.get("state") or {}).get("input")
                args = args if isinstance(args, dict) else {}
                if name.lower() in ("edit", "write", "write_file", "replace", "multiedit", "apply_patch"):
                    changed(f, str(args.get("filePath") or args.get("file_path") or args.get("path") or ""))
                if args.get("command"):
                    command(f, str(args["command"]))
                f["showed_visual"] |= bool(VISUAL_TOOLS.search(name))
            continue
        if role != "user" or not text or text.startswith(NOT_TYPED + ("/", "<", "# AGENTS.md", "[Historical user",
                "HEARTBEAT", "Read HEARTBEAT.md", "[cron:", "[System Message]", "A new session was started")) or text in RESUME:
            continue
        stamp = _time(stamp)
        own = own_words(text)
        tail = last[-AGENT_TAIL_CHARS:]
        if not mid:
            mid = hashlib.sha256(f"{stamp}|{own}".encode()).hexdigest()[:24]
        pid = f"{thread}:{mid}"
        if (stamp >= since and pid not in skip and (first or last) and
                len(own.replace("[pasted text]", "").strip()) >= 3 and not (has_secret(own) or has_secret(tail))):
            root, title = _project(str(directory), cache)
            yield dict(pair_id=pid, thread=thread, project_id=root, project=title,
                       prev_run=None, provider=source, at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(stamp)),
                       features={} if first else finish(f, tools, last), agent_tail=scrub(tail),
                       ask=scrub(own[:ASK_CHARS]), **({"first": True} if first else {}))
        first, last, f, tools = False, "", empty(), set()


def _database(path):
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)
    db.execute("PRAGMA query_only=ON")
    db.execute("PRAGMA trusted_schema=OFF")
    return closing(db)


def _opencode(path, since):
    with _database(path) as db:
        rows = db.execute("""
            SELECT s.id, s.directory, m.id, m.time_created, m.data, p.data
            FROM session s JOIN message m ON m.session_id=s.id
            JOIN part p ON p.message_id=m.id
            WHERE s.parent_id IS NULL AND s.id IN (SELECT session_id FROM message WHERE time_created >= ?)
            ORDER BY s.id, m.time_created, m.id, p.id
        """, (int(since * 1000),))
        for sid, session in groupby(rows, lambda r: r[0]):
            turns = []
            for mid, parts in groupby(session, lambda r: r[2]):
                content, tools = [], []
                for _, directory, _, at, info, data in parts:
                    part = _json(data)
                    if part.get("type") == "tool":
                        tools.append(part)
                    elif part.get("type") == "text":
                        content.append(part)
                turns.append((mid, at, _json(info).get("role"), content, tools))
            yield sid, directory or path.parent, turns


def _lines(path):
    with path.open(errors="replace") as stream:
        for line in stream:
            if obj := _json(line):
                yield obj


def _gemini(root, since):
    registry = root.parent / "projects.json"
    mapping = _json(registry.read_bytes()).get("projects", {}) if registry.is_file() else {}
    paths = {v: k for k, v in mapping.items() if isinstance(v, str)} if isinstance(mapping, dict) else {}
    for path in root.glob("*/chats/session-*.json*"):
        if path.suffix not in (".json", ".jsonl") or path.stat().st_mtime < since:
            continue
        if path.suffix == ".json":
            meta = _json(path.read_bytes())
            messages = meta.get("messages", [])
        else:
            meta, records = {}, {}
            for row in _lines(path):
                if isinstance(row.get("$set"), dict):
                    meta.update(row["$set"])
                elif "$rewindTo" in row:
                    while records and next(reversed(records)) != row["$rewindTo"]:
                        records.popitem()
                elif "$patch" in row:
                    if row.get("id") in records and isinstance(row["$patch"], dict):
                        records[row["id"]].update(row["$patch"])
                elif row.get("id") and row.get("type"):
                    records[row["id"]] = row
                elif row.get("sessionId"):
                    meta.update(row)
            messages = records.values()
        if meta.get("kind") == "subagent" or meta.get("subagentMetadata"):
            continue
        base = path.parent.parent
        directory = paths.get(base.name, base)
        marker = base / ".project_root"
        if marker.is_file():
            directory = marker.read_text(errors="replace").strip() or directory
        yield meta.get("sessionId") or path.stem, directory, (
            (m.get("id"), m.get("timestamp"), m.get("type"), m.get("displayContent") or m.get("content"),
             m.get("toolCalls")) for m in messages if isinstance(m, dict))


def _claw_turns(events):
    for e in events:
        if e.get("type") != "message" or not isinstance(e.get("message"), dict):
            continue
        m = e["message"]
        if (m.get("provenance") or {}).get("kind") in ("inter_session", "internal_system"):
            continue
        content = m.get("content")
        yield (e.get("supersedesEntryId") or e.get("id"), e.get("timestamp") or m.get("timestamp"),
               m.get("role"), content, [p for p in _parts(content) if p.get("type") == "toolCall"])


def _event(payload, compressed):
    if compressed:
        try:
            from compression import zstd
        except ImportError:  # Before Python 3.14, use the system decoder if present
            run = subprocess.run(["zstd", "-qdc", "-M32MB"], input=compressed, capture_output=True, timeout=10)
            if run.returncode:
                raise ValueError("Invalid compressed transcript")
            payload = run.stdout
        else:
            payload = zstd.decompress(compressed)
    return _json(payload)


def _openclaw(root, since):
    for agent in root.iterdir():
        database = agent / "agent/openclaw-agent.sqlite"
        if database.is_file():
            with _database(database) as db:
                columns = {row[1] for row in db.execute("PRAGMA table_info(transcript_events)")}
                blob = "event_zstd" if "event_zstd" in columns else "NULL"
                nodes = {row[1] for row in db.execute("PRAGMA table_info(session_nodes)")}
                skip = set()
                if {"current_session_id", "entry_json"} <= nodes:
                    for sid, raw in db.execute("SELECT current_session_id, entry_json FROM session_nodes"):
                        entry = _json(raw)
                        if (entry.get("spawnedBy") or entry.get("groupId")
                                or entry.get("chatType") in ("group", "channel")
                                or re.search(r":(cron|subagent|heartbeat):", str(entry.get("sessionKey", "")))):
                            skip.add(sid)
                active = {row[1] for row in db.execute("PRAGMA table_info(session_transcript_active_events)")}
                restrict = ""
                seq = "event_seq" if "event_seq" in active else "seq"  # OpenClaw 2026.12.20 has event_seq
                if {"session_id", seq} <= active:
                    restrict = (" WHERE EXISTS (SELECT 1 FROM session_transcript_active_events a "
                                f"WHERE a.session_id=e.session_id AND a.{seq}=e.seq)")
                rows = db.execute(f"SELECT session_id, event_json, {blob} FROM transcript_events e"
                                  f"{restrict} ORDER BY session_id,seq")
                for sid, session in groupby(rows, lambda r: r[0]):
                    if sid in skip:
                        continue
                    workspace = agent.parent.parent / ("workspace" if agent.name == "main" else f"workspace-{agent.name}")
                    yield f"{agent.name}:{sid}", workspace, _claw_turns(_event(r[1], r[2]) for r in session)
            continue
        for path in (agent / "sessions").glob("*.jsonl"):
            if path.stat().st_mtime < since:
                continue
            records = _lines(path)
            header = next(records, {})
            if header.get("type") != "session" or header.get("parentSession"):
                continue
            sid = header.get("id") or path.stem
            yield f"{agent.name}:{sid}", header.get("cwd") or agent, _claw_turns(records)


READERS = {"opencode": _opencode, "gemini": _gemini, "openclaw": _openclaw}


def iter_pairs(source, root, days, skip):
    since, cache = time.time() - days * 86400, {}
    for sid, directory, turns in READERS[source](root, since):
        yield from _pairs(source, sid, directory, turns, since, skip, cache)
