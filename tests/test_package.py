"""Parts that make the package usable by anyone: reading Claude Code transcripts, install/uninstall, and
the configurable name. Each runs against scratch folders; the real ~/.claude is never read or written."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "skills/habits/scripts"
sys.path.insert(0, str(SRC))
SCRATCH = "/var/tmp" if os.path.isdir("/var/tmp") else None


def cli(args, home, extra_env=None, stdin=""):
    env = {**os.environ, "HABITS_HOME": str(home / "data"), "HOME": str(home), "PYTHONPATH": str(SRC)}
    env.update(extra_env or {})
    r = subprocess.run([sys.executable, "-m", "agent_habits.cli", *args], cwd=SRC, env=env, input=stdin,
                       capture_output=True, text=True)
    if r.returncode:
        raise AssertionError(r.stderr)
    return r.stdout


def entry(kind, uid, t, content, **kw):
    return {"type": kind, "uuid": uid, "timestamp": t, "sessionId": "s1", "cwd": "/srv/app",
            "message": {"role": kind, "content": content}, **kw}


class ClaudeTranscriptTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=SCRATCH)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "proj").mkdir()

    def write(self, name, rows):
        (self.root / "proj" / name).write_text("".join(json.dumps(r) + "\n" for r in rows))

    def pairs(self):
        from agent_habits import extract_claude
        return list(extract_claude.iter_pairs(days=36500, root=self.root))

    def test_a_typed_followup_pairs_with_what_the_agent_did(self):
        now = "2026-06-01T10:0{}:00Z"
        self.write("s1.jsonl", [
            entry("user", "u1", now.format(0), "add a login page"),
            entry("assistant", "a1", now.format(1), [{"type": "tool_use", "name": "Edit",
                                                      "input": {"file_path": "/srv/app/login.tsx"}}]),
            entry("user", "r1", now.format(2), [{"type": "tool_result", "content": "ok"}]),
            entry("user", "c1", now.format(3), "<command-name>/clear</command-name>"),
            entry("assistant", "a2", now.format(4), [{"type": "text", "text": "Done, the page is ready."}]),
            entry("user", "u2", now.format(5), "did you run the tests?"),
        ])
        got = self.pairs()
        self.assertEqual([(p["pair_id"], p.get("first", False)) for p in got], [("u1", True), ("u2", False)])
        self.assertEqual((got[0]["features"], got[0]["agent_tail"]), ({}, ""))  # kept only to read for rules
        p = got[1]
        self.assertEqual(p["ask"], "did you run the tests?")
        self.assertIn("page is ready", p["agent_tail"])
        self.assertEqual(p["project"], "app")
        f = p["features"]
        self.assertTrue(f["changed_ui"])
        self.assertEqual(f["files_changed"], 1)
        self.assertTrue(f["claimed_done"])

    def test_scripted_sessions_and_secrets_are_skipped(self):
        t = "2026-06-01T10:0{}:00Z"
        self.write("headless.jsonl", [
            entry("user", "h1", t.format(0), "run the job", entrypoint="sdk-cli"),
            entry("assistant", "h2", t.format(1), [{"type": "text", "text": "done"}]),
            entry("user", "h3", t.format(2), "again", entrypoint="sdk-cli"),
        ])
        self.write("secret.jsonl", [
            entry("user", "k1", t.format(0), "deploy it"),
            entry("assistant", "k2", t.format(1), [{"type": "text", "text": "Deployed."}]),
            entry("user", "k3", t.format(2), "use OPENAI_API_KEY=sk-abcdefghijklmnopqrstuvwx next time"),
        ])
        self.assertEqual([(p["pair_id"], p.get("first")) for p in self.pairs()], [("k1", True)])


    def test_messages_a_host_app_sends_are_not_the_developers(self):
        t = "2026-06-01T10:{:02d}:00Z"
        rows, n = [entry("user", "u0", t.format(0), "build it")], 1
        for i, text in enumerate(["Delegated task node:x finished", "[T3 Code: the agent in T3 thread sent this]",
                                  "Continue where you left off.",
                                  '[Terminal: Terminal 1 lines 1-2; ref=t]\n\n<t3_context version="1">ls\n</t3_context>',
                                  'why is it red? [Terminal: T1]\n<t3_context version="1">FAIL\n</t3_context>']):
            rows.append(entry("assistant", f"a{i}", t.format(n), [{"type": "text", "text": "Done."}]))
            rows.append(entry("user", f"m{i}", t.format(n + 1), text))
            n += 2
        self.write("host.jsonl", rows)
        got = [p for p in self.pairs() if not p.get("first")]
        self.assertEqual([p["pair_id"] for p in got], ["m4"])
        self.assertEqual(got[0]["ask"], "why is it red? [pasted text]")


class InstallTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=SCRATCH)
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.settings = self.home / ".claude/settings.json"
        self.settings.parent.mkdir()
        self.other = {"matcher": "", "hooks": [{"type": "command", "command": "my-own-hook"}]}
        self.settings.write_text(json.dumps({"model": "opus", "hooks": {"SessionStart": [self.other]}}))

    def test_install_twice_then_uninstall_leaves_other_settings_alone(self):
        for _ in range(2):
            cli(["install", "--settings", str(self.settings)], self.home)
        data = json.loads(self.settings.read_text())
        self.assertEqual(data["model"], "opus")
        starts = data["hooks"]["SessionStart"]
        self.assertEqual(starts[0], self.other)
        self.assertEqual(len(starts), 2)                                  # ours once, not twice
        self.assertTrue(starts[1]["hooks"][0]["command"].endswith(" inject"))
        self.assertTrue(data["hooks"]["Stop"][0]["hooks"][0]["command"].endswith(" stop"))
        self.assertTrue(list(self.settings.parent.glob("settings.json.bak-agent-habits-*")))
        self.assertEqual(json.loads((self.home / "data/config.json").read_text())["name"], "the developer")

        cli(["uninstall", "--settings", str(self.settings)], self.home)
        data = json.loads(self.settings.read_text())
        self.assertEqual(data["hooks"], {"SessionStart": [self.other]})
        backups = sorted(self.settings.parent.glob("settings.json.bak-agent-habits-*"))
        self.assertEqual(len(backups), 3)                                 # install, install, uninstall: none lost
        original = {"model": "opus", "hooks": {"SessionStart": [self.other]}}
        self.assertIn(original, [json.loads(b.read_text()) for b in backups])  # the pre-install file survives

    def test_codex_block_is_opt_in_and_removed_on_uninstall(self):
        agents = self.home / ".codex/AGENTS.md"
        agents.parent.mkdir()
        agents.write_text("# my rules\n")
        data = self.home / "data"
        data.mkdir()
        (data / "state.json").write_text(json.dumps({"version": 3, "habits": {"g.commit": {
            "id": "g.commit", "scope": "global", "project_id": None, "project": None, "category": "commit",
            "line": "Commit finished work locally.", "status": "live", "created": "2026-06-01",
            "since": "2026-06-01T00:00:00", "evidence": {"threads": 3, "corrections": 0}}}}))
        (data / "projects.json").write_text("[]")
        cli(["install", "--settings", str(self.settings)], self.home)
        cli(["list"], self.home)
        self.assertEqual(agents.read_text(), "# my rules\n")              # not opted in: untouched
        cli(["install", "--agents", "claude-code", "codex", "--settings", str(self.settings)], self.home)
        from agent_habits import cli as cli_mod
        self.assertIn("codex", json.loads((data / "config.json").read_text())["write_to"])
        text = agents.read_text()
        self.assertTrue(text.startswith("# my rules\n"))
        self.assertIn(cli_mod.BEGIN, text)                                # written at install, not next nightly
        self.assertIn("[g.commit] Commit finished work locally.", text)
        cli(["uninstall", "--settings", str(self.settings)], self.home)
        self.assertNotIn(cli_mod.BEGIN, agents.read_text())
        self.assertIn("# my rules", agents.read_text())


    def test_other_text_in_settings_is_not_rewritten(self):
        self.settings.write_text(json.dumps({"note": "caf\u00e9 \u2014 ok", "hooks": {}}, ensure_ascii=False), encoding="utf-8")
        for step in ("install", "uninstall"):
            cli([step, "--settings", str(self.settings)], self.home)
            self.assertIn("caf\u00e9 \u2014 ok", self.settings.read_text(encoding="utf-8"), step)

    def test_uninstall_removes_a_file_that_only_held_the_block(self):
        from agent_habits import deliver
        made, link = self.home / "GEMINI.md", self.home / "linked.md"
        deliver.write_block(made, "- a habit")
        deliver.write_block(made, "")
        self.assertFalse(made.exists())
        (self.home / "dotfile.md").write_text("")                         # a file kept elsewhere and linked in
        link.symlink_to(self.home / "dotfile.md")
        deliver.write_block(link, "- a habit")
        deliver.write_block(link, "")
        self.assertTrue(link.is_symlink())
        self.assertEqual(link.read_text().strip(), "")


class NameTest(unittest.TestCase):
    def test_session_context_uses_the_configured_name(self):
        with tempfile.TemporaryDirectory(dir=SCRATCH) as tmp:
            home = Path(tmp)
            data = home / "data"
            data.mkdir()
            (data / "config.json").write_text(json.dumps({"name": "Sam"}))
            (data / "projects.json").write_text("[]")
            (data / "state.json").write_text(json.dumps({"version": 3, "habits": {"g.verify_live": {
                "id": "g.verify_live", "scope": "global", "project_id": None, "project": None,
                "category": "verify_live", "line": "Run it for real before saying done.", "status": "live",
                "created": "2026-06-01", "since": "2026-06-01T00:00:00",
                "evidence": {"threads": 3, "corrections": 0}}}}))
            out = cli(["inject"], home, stdin=json.dumps({"cwd": str(home)}))
            ctx = json.loads(out)["hookSpecificOutput"]["additionalContext"]
            self.assertIn("from Sam's repeated asks", ctx)
            self.assertIn("only Sam can give", ctx)
            self.assertIn("[g.verify_live]", ctx)


if __name__ == "__main__":
    unittest.main()
