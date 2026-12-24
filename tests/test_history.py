"""Small local transcripts in each supported format. Never reads the user's agent folders."""
import json
import sqlite3
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/habits/scripts"))
from agent_habits import history


class HistoryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.now = datetime.now(timezone.utc)
        self.at = self.now.isoformat()

    def check(self, kind, src):
        items = list(history.iter_pairs(kind, src, 7, set()))
        self.assertEqual([p["ask"] for p in items], ["Build it", "Show me proof"])
        self.assertTrue(items[0]["first"])
        self.assertEqual(items[1]["agent_tail"], "Finished.")
        self.assertTrue(items[1]["features"]["ran_tests"])
        self.assertTrue(items[1]["features"]["claimed_done"])
        self.assertEqual(items[1]["provider"], kind)
        self.assertEqual(list(history.iter_pairs(kind, src, 7, {p["pair_id"] for p in items})), [])
        return items

    def test_gemini_json_and_incremental_records(self):
        directory = self.home / "slug/chats"
        directory.mkdir(parents=True)
        rows = [{"type": "user", "content": [{"text": "Build it"}]},
                {"type": "gemini", "content": "Finished.", "toolCalls": [
                    {"name": "run_shell_command", "args": {"command": "pytest"}}]},
                {"type": "user", "displayContent": "Show me proof", "content": "Injected instruction"},
                {"type": "gemini", "content": "Anything else?"},
                {"type": "user", "content": "password=abc123456789"}]
        rows = [dict(row, timestamp=self.at, id=str(i)) for i, row in enumerate(rows)]
        header = dict(sessionId="s1", projectHash="p")
        f = directory / "session-a.json"
        f.write_text(json.dumps(dict(header, messages=rows)))
        self.check("gemini", self.home)
        f.write_text(json.dumps(dict(header, kind="subagent", messages=rows)))
        f.with_suffix(".jsonl").write_text("\n".join(map(json.dumps, [header, *rows])) + "\n{")
        self.check("gemini", self.home)

    def test_opencode_and_synthetic_content(self):
        path = self.home / "opencode.db"
        with sqlite3.connect(path) as db:
            db.executescript("""CREATE TABLE session(id,directory,parent_id);
                CREATE TABLE message(id,session_id,time_created,data);
                CREATE TABLE part(id,message_id,data);
                INSERT INTO session VALUES ('s','/app',null),('sub','/app','s');""")
            for i, (role, text) in enumerate([("user", "Build it"), ("assistant", "Finished."),
                                             ("user", "Show me proof"), ("user", "Delegated task")]):
                db.execute("INSERT INTO message VALUES (?,?,?,?)",
                           (i, "sub" if i == 3 else "s", int(self.now.timestamp()*1000), json.dumps(dict(role=role))))
                db.execute("INSERT INTO part VALUES (1,?,?)", (i, json.dumps(dict(type="text", text=text))))
            db.execute("INSERT INTO part VALUES (2,0,?)", (json.dumps(dict(type="text", synthetic=True, text="skip")),))
            db.execute("INSERT INTO part VALUES (2,1,?)", (json.dumps(
                dict(type="tool", tool="bash", state=dict(input=dict(command="pytest")))),))
        db.close()
        before = path.read_bytes()
        self.check("opencode", path)
        self.assertEqual(path.read_bytes(), before)

    def test_openclaw_legacy_and_sqlite(self):
        root = self.home / "main"
        (root / "sessions").mkdir(parents=True)
        turns = [("user", "Build it"), ("assistant", [{"type": "toolCall", "name": "exec",
                  "arguments": {"command": "pytest"}}, {"type": "text", "text": "Finished."}]),
                 ("user", "Show me proof")]
        rows = [dict(type="message", timestamp=self.at, id=str(i), message=dict(role=r, content=c))
                for i, (r,c) in enumerate(turns)]
        (root / "sessions/s.jsonl").write_text("\n".join(map(json.dumps, [dict(type="session",id="s"), *rows])))
        self.check("openclaw", self.home)
        (root / "agent").mkdir()
        with sqlite3.connect(root / "agent/openclaw-agent.sqlite") as db:
            db.execute("CREATE TABLE transcript_events(session_id, seq, event_json, event_zstd)")
            db.executemany("INSERT INTO transcript_events VALUES ('s',?,?,null)",
                           [(i,json.dumps(row)) for i,row in enumerate(rows)])
        db.close()
        self.check("openclaw", self.home)
        with sqlite3.connect(root / "agent/openclaw-agent.sqlite") as db:  # a rewound message is not in the active list
            db.executemany("INSERT INTO transcript_events VALUES ('s',?,?,null)", [
                (i, json.dumps({**rows[2], "id": str(i), "message": dict(role=r, content=c)}))
                for i, r, c in ((3, "assistant", "Here it is."), (4, "user", "Rewound message"))])
            db.execute("CREATE TABLE session_transcript_active_events(session_id, active_position, event_seq)")
            db.executemany("INSERT INTO session_transcript_active_events VALUES ('s',?,?)", [(i, i) for i in range(4)])
        db.close()
        self.check("openclaw", self.home)
        if shutil.which("zstd"):
            compressed = subprocess.check_output(["zstd", "-qc"], input=json.dumps(rows[0]).encode())
            with sqlite3.connect(root / "agent/openclaw-agent.sqlite") as db:
                db.execute("UPDATE transcript_events SET event_json=null,event_zstd=? WHERE seq=0",(compressed,))
                db.execute("CREATE TABLE session_nodes(current_session_id,entry_json)")
                db.execute("INSERT INTO session_nodes VALUES ('child',?)",(json.dumps(dict(spawnedBy="s")),))
                db.execute("INSERT INTO transcript_events SELECT 'child',seq,event_json,event_zstd FROM transcript_events")
            db.close()
            self.check("openclaw", self.home)
