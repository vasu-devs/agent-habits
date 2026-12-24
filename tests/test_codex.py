"""Codex support on synthetic data: the session-log reader, file delivery to several agents, the strict schema
for `codex exec`, and the hook command when run through uvx. Scratch HOME and HABITS_HOME only."""
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "skills/habits/scripts"
SCRATCH = "/var/tmp" if os.path.isdir("/var/tmp") else None


def rec(kind, payload, at="2026-12-19T10:00:00.000Z"):
    return json.dumps({"timestamp": at, "type": kind, "payload": payload})


def user(text, at, mid=None):
    return rec("response_item", {"type": "message", "role": "user", "id": mid,
                                 "content": [{"type": "input_text", "text": text}]}, at)


def said(text, at):
    return rec("response_item", {"type": "message", "role": "assistant",
                                 "content": [{"type": "output_text", "text": text}]}, at)


def meta(source, originator="codex_cli_rs", sid="s1", cwd="/srv/app"):
    return rec("session_meta", {"id": sid, "source": source, "originator": originator, "cwd": cwd})


CODE_MODE = ('const r = await Promise.allSettled([tools.exec_command({cmd:"pytest -q && git commit -m x"}), '
             'tools.view_image({path:"/tmp/a.png"})]);')
PATCH = "*** Begin Patch\n*** Update File: web/page.tsx\n@@\n-a\n+b\n*** End Patch"


def sessions(root: Path) -> None:
    day = root / "2026/12/19"
    day.mkdir(parents=True)
    (day / "rollout-typed.jsonl").write_text("\n".join([
        meta("cli", sid="typed"),
        user("# AGENTS.md instructions for /srv/app\n...", "2026-12-19T10:00:00Z"),
        user("<environment_context><cwd>/srv/app</cwd></environment_context>", "2026-12-19T10:00:01Z"),
        user("build the settings page", "2026-12-19T10:00:02Z", "m1"),
        rec("response_item", {"type": "custom_tool_call", "name": "exec", "input": CODE_MODE}),
        rec("response_item", {"type": "custom_tool_call", "name": "apply_patch", "input": PATCH}),
        said("Done, the page is ready.", "2026-12-19T10:05:00Z"),
        user("Update on pull request #12: checks passed", "2026-12-19T10:06:00Z"),
        user("did you actually run it in the browser?", "2026-12-19T10:07:00Z", "m2"),
        rec("response_item", {"type": "function_call", "name": "shell",
                               "arguments": json.dumps({"command": ["bash", "-lc", "git push"]})}),
        said("Ran it, all good.", "2026-12-19T10:09:00Z"),
        rec("response_item", {"type": "function_call", "name": "request_user_input_async",
                               "arguments": json.dumps({"questions": [{"title": "Shall I check it on a phone?"}]})}),
        user("Shall I check it on a phone?\nshow me a screenshot", "2026-12-19T10:10:00Z", "m3"),  # only the answer is theirs
        '{"timestamp": "2026-12-19T10:11:00Z", "type": "response_item", "payload": {"type": "mess',  # half written
    ]) + "\n")
    (day / "rollout-exec.jsonl").write_text("\n".join([
        meta("exec", "T3 Code", sid="exec"), user("label these records", "2026-12-19T11:00:00Z", "x1"),
        said("ok", "2026-12-19T11:00:01Z"), user("another", "2026-12-19T11:00:02Z", "x2")]) + "\n")
    (day / "rollout-sub.jsonl").write_text("\n".join([
        rec("session_meta", {"id": "sub", "source": {"subagent": {"other": "guardian"}}, "cwd": "/srv/app"}),
        user("review this", "2026-12-19T12:00:00Z", "g1")]) + "\n")
    (day / "rollout-delegated.jsonl").write_text("\n".join([
        meta("vscode", "T3 Code", sid="deleg"), user("Act as the review sub-agent for this change.", "2026-12-19T13:00:00Z", "d1"),
        said("Reviewed.", "2026-12-19T13:01:00Z"), user("Looks fine, continue", "2026-12-19T13:02:00Z", "d2")]) + "\n")


class CodexReaderTest(unittest.TestCase):
    def test_reads_only_what_a_person_typed_with_what_the_agent_did(self):
        with tempfile.TemporaryDirectory(dir=SCRATCH) as tmp:
            root = Path(tmp) / "sessions"
            sessions(root)
            code = textwrap.dedent(f"""
                import json, sys
                from pathlib import Path
                sys.path.insert(0, {str(SRC)!r})
                from agent_habits import extract_codex
                print(json.dumps(list(extract_codex.iter_pairs(days=100000, root=Path({str(root)!r})))))
            """)
            env = {**os.environ, "HABITS_HOME": str(Path(tmp) / "h")}
            out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=30)
            self.assertEqual(out.returncode, 0, out.stderr)
            pairs = json.loads(out.stdout)
            self.assertEqual([p["ask"] for p in pairs], ["build the settings page", "did you actually run it in the browser?",
                                                          "show me a screenshot"])
            self.assertEqual({p["thread"] for p in pairs}, {"typed"})
            first, second, third = pairs
            self.assertTrue(first["first"])
            self.assertEqual(second["pair_id"], "codex:m2")
            f = second["features"]
            self.assertTrue(f["ran_tests"] and f["committed"] and f["changed_ui"] and f["showed_visual"] and f["claimed_done"])
            self.assertIn("exec_command", f["tools"])
            self.assertEqual(f["files_changed"], 1)
            self.assertEqual(second["agent_tail"], "Done, the page is ready.")
            self.assertTrue(third["features"]["pushed"])
            self.assertEqual(third["provider"], "codex")


class DeliveryTest(unittest.TestCase):
    def test_writes_to_each_chosen_agent_and_removes_cleanly(self):
        with tempfile.TemporaryDirectory(dir=SCRATCH) as tmp:
            home = Path(tmp)
            for d in (".codex", ".gemini", ".config/opencode"):
                (home / d).mkdir(parents=True)
            (home / ".codex/AGENTS.md").write_text("mine\n")
            data = home / "h"
            data.mkdir()
            (data / "config.json").write_text(json.dumps({"name": "Sam", "write_to": ["codex", "gemini"]}))
            state = {"version": 1, "habits": {"g.commit": {"id": "g.commit", "scope": "global", "category": "commit",
                     "line": "Commit finished work.", "status": "live", "evidence": {"threads": 3}}}}
            (data / "state.json").write_text(json.dumps(state))
            code = textwrap.dedent(f"""
                import json, sys
                sys.path.insert(0, {str(SRC)!r})
                from agent_habits import deliver
                from agent_habits.store import load_state
                print(json.dumps({{"detect": deliver.detect(), "wrote": [str(p) for p in deliver.sync(load_state())]}}))
            """)
            env = {**os.environ, "HOME": str(home), "HABITS_HOME": str(data)}
            r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr)
            out = json.loads(r.stdout)
            self.assertEqual(out["detect"], ["codex", "gemini", "opencode"])
            self.assertEqual(len(out["wrote"]), 2)
            self.assertTrue((home / ".codex/AGENTS.md").read_text().startswith("mine\n\n<!-- agent-habits:begin"))
            self.assertIn("Commit finished work.", (home / ".gemini/GEMINI.md").read_text())
            self.assertFalse((home / ".config/opencode/AGENTS.md").exists(), "not chosen: untouched")
            code = f"import sys; sys.path.insert(0, {str(SRC)!r}); from agent_habits import deliver; deliver.remove_all()"
            subprocess.run([sys.executable, "-c", code], env=env, check=True, timeout=30)
            self.assertEqual((home / ".codex/AGENTS.md").read_text(), "mine\n")
            self.assertFalse((home / ".gemini/GEMINI.md").exists())  # it held nothing else


class StrictSchemaTest(unittest.TestCase):
    def test_every_object_closed_and_required(self):
        sys.path.insert(0, str(SRC))
        from agent_habits import label, model
        s = model._strict(label.SCHEMA)
        item = s["properties"]["labels"]["items"]
        self.assertFalse(s["additionalProperties"])
        self.assertFalse(item["additionalProperties"])
        self.assertEqual(set(item["required"]), set(item["properties"]))
        self.assertNotIn("minimum", item["properties"]["firmness"])
        self.assertIn("minimum", label.SCHEMA["properties"]["labels"]["items"]["properties"]["firmness"])


class UvxHookTest(unittest.TestCase):
    def test_hook_command_survives_a_uvx_run(self):
        code = textwrap.dedent(f"""
            import shutil, sys
            sys.path.insert(0, {str(SRC)!r})
            from agent_habits import install
            sys.prefix = "/home/u/.cache/uv/archive-v0/abc123"
            shutil.which = lambda name: "/usr/bin/" + name
            print(install._exe())
        """)
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.stdout.strip(), "uvx agent-habits", r.stderr)


if __name__ == "__main__":
    unittest.main()
