"""First-run setup and the session hook's catch-up, on synthetic data in a scratch HOME and HABITS_HOME
(subprocesses, so the real data folder is never read or written). The wording model is faked."""
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "skills/habits/scripts"
SCRATCH = "/var/tmp" if os.path.isdir("/var/tmp") else None

DRIVER = textwrap.dedent(r'''
import functools, json, os, sys
from datetime import date, timedelta
from pathlib import Path
sys.path.insert(0, sys.argv[1])
home = Path(os.environ["HABITS_HOME"]); (home / "data").mkdir(parents=True, exist_ok=True)
today = date.today()
day = lambda n: (today - timedelta(days=n)).isoformat()
pairs, labels = [], []
def add(pid, thread, proj, cat, n):
    pairs.append({"pair_id": pid, "thread": thread, "project_id": proj, "project": proj.upper(),
                  "at": f"{day(n)}T10:00:00Z", "features": {}, "ask": "a", "agent_tail": ""})
    labels.append({"pair_id": pid, "is_followup_ask": True, "category": cat, "trigger": "said done",
                   "expected_default": "x", "is_correction": False, "is_negative": False, "quote": "q " + pid})
for i, n in enumerate([2, 4, 6, 8, 10, 12]):
    add(f"vl{i}", f"vlt{i}", ["pA", "pB", "pC"][i % 3], "verify_live", n)
for i, n in enumerate([3, 5, 7, 9, 11]):
    add(f"dr{i}", f"drt{i}", ["pA", "pB", "pC"][i % 3], "draft_reply", n)
for i, n in enumerate([2, 5, 9, 12]):
    add(f"cm{i}", f"cmt{i}", "pA", "commit", n)
for i, n in enumerate([3, 6, 9, 13]):
    add(f"ks{i}", f"kst{i}", "pA", "keep_going", n)
(home / "data/pairs.jsonl").write_text("".join(json.dumps(p) + "\n" for p in pairs))
(home / "data/labels.jsonl").write_text("".join(json.dumps(l) + "\n" for l in labels))
(home / "projects.json").write_text(json.dumps([{"project_id": k, "title": k.upper(), "root": "/srv/" + k} for k in ("pA", "pB", "pC")]))
from agent_habits import promote, cli
promote.promote = functools.partial(promote.promote, word=lambda items, live=None: {i["id"]: "line for " + i["id"] for i in items})
cli.main(sys.argv[2:])
''')


class SetupTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=SCRATCH)
        self.home = Path(self.tmp.name)
        self.data = self.home / "habits"
        (self.home / "chats").mkdir()
        bin_ = self.home / "bin"
        bin_.mkdir()
        claude = bin_ / "claude"  # setup checks it exists; nothing here may reach it (all pairs are labelled)
        claude.write_text("#!/bin/sh\necho called >> \"$HOME/claude-called\"\nexit 1\n")
        claude.chmod(0o755)
        self.data.mkdir()
        (self.data / "config.json").write_text(json.dumps({"claude_projects": str(self.home / "chats")}))
        self.env = {**os.environ, "HOME": str(self.home), "HABITS_HOME": str(self.data),
                    "PATH": f"{bin_}:/usr/bin:/bin"}
        self.env.pop("AGENT_HABITS_LABELLING", None)
        self.env.pop("CLAUDE_PLUGIN_ROOT", None)

    def tearDown(self):
        self.tmp.cleanup()

    def setup_run(self, args, stdin=""):
        driver = self.home / "driver.py"
        driver.write_text(DRIVER)
        return subprocess.run([sys.executable, str(driver), str(SRC), "setup", *args], input=stdin, env=self.env,
                              capture_output=True, text=True, timeout=60)

    def state(self):
        return json.loads((self.data / "state.json").read_text())

    def test_review_keeps_dumps_rewords_and_installs(self):
        settings = self.home / ".claude/settings.json"
        # name, then: dump the 1st habit, reword the 2nd, keep the rest with Enter
        r = self.setup_run(["--settings", str(settings)], "Sam\ny\nd\ne\nAlways show the diff.\n\n\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        st = self.state()
        added = st["last_nightly"]["changes"]["added"]
        self.assertGreater(len(added), 2, "setup must lift the 2-a-day cap")
        self.assertEqual(st["habits"][added[0]]["status"], "dropped")
        self.assertEqual(st["habits"][added[1]]["line"], "Always show the diff.")
        self.assertTrue(all(st["habits"][h]["status"] == "live" for h in added[1:]))
        self.assertTrue(st["last_nightly"]["setup"])
        self.assertEqual(json.loads((self.data / "config.json").read_text())["name"], "Sam")
        hooks = json.loads(settings.read_text())["hooks"]
        self.assertIn("inject", hooks["SessionStart"][0]["hooks"][0]["command"])
        self.assertIn("stop", hooks["Stop"][0]["hooks"][0]["command"])
        self.assertIn("habits are live", r.stdout)
        self.assertFalse((self.home / "claude-called").exists())

    def test_dumping_a_global_habit_gives_back_the_project_one(self):
        st = {"version": 1, "habits": {"pa.verify_live": {
            "id": "pa.verify_live", "scope": "local", "project_id": "pA", "project": "PA", "category": "verify_live",
            "line": "old", "status": "live", "created": "2026-01-01", "since": "2026-01-01T00:00:00",
            "evidence": {"threads": 3}}}}
        (self.data / "state.json").write_text(json.dumps(st))
        r = self.setup_run(["--name", "Sam", "--no-hooks"], "y\nd\nd\nd\nd\nd\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        st = self.state()
        self.assertEqual(st["habits"]["g.verify_live"]["status"], "dropped")
        self.assertEqual(st["habits"]["pa.verify_live"]["status"], "live")

    def test_json_mode_asks_nothing_and_leaves_settings(self):
        settings = self.home / ".claude/settings.json"
        driver = self.home / "driver.py"
        driver.write_text(DRIVER)
        r = subprocess.run([sys.executable, str(driver), str(SRC), "setup", "--json", "--no-hooks", "--settings",
                            str(settings)], env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           text=True, timeout=60)  # one shared log, as a background shell keeps it
        self.assertEqual(r.returncode, 0, r.stdout)
        out = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertGreater(len(out["habits"]), 2)
        self.assertTrue(all({"id", "line", "evidence"} <= set(h) for h in out["habits"]))
        self.assertIn("threads", out["habits"][0]["evidence"])
        self.assertFalse(settings.exists())
        self.assertEqual(json.loads((self.data / "config.json").read_text())["name"], "the developer")

    def test_plugin_install_means_settings_stay_untouched(self):
        cfg = self.home / "claude-config"
        (cfg / "plugins").mkdir(parents=True)
        (cfg / "plugins/installed_plugins.json").write_text(json.dumps(
            {"version": 2, "plugins": {"agent-habits@agent-habits": [{"scope": "user"}]}}))
        self.env["CLAUDE_CONFIG_DIR"] = str(cfg)
        settings = self.home / ".claude/settings.json"
        r = self.setup_run(["--yes", "--settings", str(settings)])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(settings.exists(), "the plugin brings its own hooks; two sets would inject twice")
        self.assertIn("plugin brings its own", r.stdout)

    def test_no_claude_cli_stops_before_reading(self):
        env = {**self.env, "PATH": "/usr/bin:/bin"}
        if subprocess.run(["sh", "-c", "command -v claude"], env=env, capture_output=True).returncode == 0:
            self.skipTest("a system-wide claude is on /usr/bin")
        r = subprocess.run([sys.executable, "-c", f"import sys; sys.path.insert(0, {str(SRC)!r}); "
                            "from agent_habits.cli import main; main(['setup', '--yes'])"],
                           env=env, capture_output=True, text=True, timeout=30)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("install `claude` (Claude Code)\nor `codex`", r.stderr)
        self.assertFalse((self.data / "state.json").exists())


class CodexOnlyTest(unittest.TestCase):
    """A machine with Codex and no Claude Code: setup labels with codex, writes AGENTS.md, touches no Claude files."""

    def test_codex_only_machine(self):
        with tempfile.TemporaryDirectory(dir=SCRATCH) as tmp:
            home = Path(tmp)
            data, bin_ = home / "habits", home / "bin"
            for d in (data, bin_, home / ".codex/sessions"):
                d.mkdir(parents=True)
            (home / ".codex/AGENTS.md").write_text("# my own Codex rules\nKeep this line.\n")
            fake = bin_ / "codex"
            fake.write_text("#!/bin/sh\nexit 1\n")
            fake.chmod(0o755)
            (data / "config.json").write_text(json.dumps({"claude_projects": str(home / "no-claude")}))
            env = {**os.environ, "HOME": str(home), "HABITS_HOME": str(data), "PATH": f"{bin_}:/usr/bin:/bin"}
            env.pop("CLAUDE_PLUGIN_ROOT", None)
            if subprocess.run(["sh", "-c", "command -v claude"], env=env, capture_output=True).returncode == 0:
                self.skipTest("a system-wide claude is on /usr/bin")
            (home / "driver.py").write_text(DRIVER)
            run = lambda args, answers="": subprocess.run(
                [sys.executable, str(home / "driver.py"), str(SRC), "setup", "--name", "Sam", *args],
                input=answers, env=env, capture_output=True, text=True, timeout=60)
            r = run(["--yes"])  # a script: keeps every habit, writes no other agent's file
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertNotIn("agent-habits:begin", (home / ".codex/AGENTS.md").read_text())
            r = run([], "y\ny\n")  # a person (habits already kept by the run above): yes to Codex
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("from Codex", r.stdout)
            agents = (home / ".codex/AGENTS.md").read_text()
            self.assertTrue(agents.startswith("# my own Codex rules\nKeep this line.\n"))
            self.assertIn("agent-habits:begin", agents)
            self.assertIn("line for g.verify_live", agents)
            self.assertFalse((home / ".claude").exists(), "no Claude Code here: no settings, no hooks")
            self.assertIn("agent-habits nightly", r.stdout)


class CatchUpTest(unittest.TestCase):
    """The session hook starts a background learning run when the last one is stale, and only then."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=SCRATCH)
        self.home = Path(self.tmp.name)
        self.data = self.home / "habits"
        (self.home / "chats").mkdir()
        self.data.mkdir()
        (self.data / "config.json").write_text(json.dumps({"claude_projects": str(self.home / "chats"),
                                                             "model_cli": "claude"}))
        claude = self.home / "bin/claude"  # a chosen login; never reached, since there is nothing to label
        claude.parent.mkdir()
        claude.write_text("#!/bin/sh\nexit 1\n")
        claude.chmod(0o755)
        self.env = {**os.environ, "HOME": str(self.home), "HABITS_HOME": str(self.data),
                    "PATH": f"{claude.parent}:{os.environ['PATH']}"}
        self.env.pop("AGENT_HABITS_LABELLING", None)
        self.env.pop("CLAUDE_PLUGIN_ROOT", None)

    def tearDown(self):
        self.tmp.cleanup()

    def hook(self, env=None):
        return subprocess.run([sys.executable, "-c", f"import sys; sys.path.insert(0, {str(SRC)!r}); "
                               "from agent_habits import inject; inject.hook()"],
                              input=json.dumps({"cwd": str(self.home)}), env=env or self.env,
                              capture_output=True, text=True, timeout=30)

    def last(self, at):
        (self.data / "state.json").write_text(json.dumps({"version": 1, "habits": {}, "last_nightly": {"at": at}}))

    def wait_for_run(self, old):
        for _ in range(100):
            at = json.loads((self.data / "state.json").read_text())["last_nightly"]["at"]
            if at != old:
                return at
            time.sleep(0.1)
        return old

    def test_stale_run_starts_a_catch_up(self):
        self.last("2020-01-01T00:00:00Z")
        self.hook()
        self.assertNotEqual(self.wait_for_run("2020-01-01T00:00:00Z"), "2020-01-01T00:00:00Z")

    def test_fresh_run_does_nothing(self):
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        self.last(now)
        self.hook()
        time.sleep(1.5)
        self.assertEqual(json.loads((self.data / "state.json").read_text())["last_nightly"]["at"], now)
        self.assertFalse((self.data / "data/catch-up.log").exists())

    def test_never_before_setup_and_nudges_once(self):
        first = self.hook()
        self.assertIn("/habits", first.stdout)
        self.assertEqual(self.hook().stdout.strip(), "")
        time.sleep(1)
        self.assertFalse((self.data / "state.json").exists(), "no scan may start before setup")

    def test_labeller_sessions_stay_quiet(self):
        self.last("2020-01-01T00:00:00Z")
        r = self.hook({**self.env, "AGENT_HABITS_LABELLING": "1"})
        self.assertEqual(r.stdout.strip(), "")
        time.sleep(1.5)
        self.assertFalse((self.data / "data/catch-up.log").exists())


if __name__ == "__main__":
    unittest.main()
