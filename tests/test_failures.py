"""Exercise setup and nightly with private scratch homes and offline CLI stand-ins."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from datetime import date

ENTRY = Path(__file__).resolve().parents[1] / "skills/habits/scripts/habits.py"
FAKE = r'''
import json, os, sys
from pathlib import Path
home = Path.home()
mode = os.environ["REPLY"]
with (home / "calls").open("a") as log:
    print(Path(sys.argv[0]).name, file=log)
if mode == "login":
    sys.exit("Not logged in. PRIVATE_SENTINEL")
if mode == "wording":
    print(json.dumps({"structured_output": {"lines": []}}))
    sys.exit(0)
records = [json.loads(line) for line in sys.argv[2].split("\n")[1:]]
if mode == "quota" or (mode == "partial" and records[0]["pair_id"] == "25"):
    print(json.dumps({"is_error": True, "result": "Weekly limit reached PRIVATE_SENTINEL"}))
    sys.exit(1)
if mode == "empty":
    records = []
if mode == "duplicate":
    records[-1] = records[0]
labels = [dict(pair_id=p["pair_id"], is_followup_ask=False, category="none", trigger="",
               expected_default="", is_correction=False, quote="", rule="", rule_name="",
               firmness=0, sound=False, rule_scope="") for p in records]
print(json.dumps({"structured_output": {"labels": labels}}))
'''


class FailureTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.data = self.home / "habits"
        (self.data / "data").mkdir(parents=True)
        (self.home / ".claude/projects").mkdir(parents=True)
        (self.home / ".codex").mkdir()
        self.settings = self.home / ".claude/settings.json"
        self.state = self.data / "state.json"
        self.labels = self.data / "data/labels.jsonl"
        self.calls = self.home / "calls"
        (self.data / "config.json").write_text(json.dumps({"model_cli": "claude"}))
        for name in ("claude", "codex"):
            path = self.home / name
            path.write_text("#!" + sys.executable + "\n" + FAKE)
            path.chmod(0o700)
        with (self.data / "data/pairs.jsonl").open("w") as pairs:
            for i in range(100):
                print(json.dumps(dict(pair_id=str(i), features={}, ask="x", agent_tail="",
                                      project_id="/app", project="app", thread="t", at=date.today().isoformat()+"T00:00:00Z")),
                      file=pairs)

    def invoke(self, mode, *args):
        env = dict(PATH=str(self.home), HOME=str(self.home), HABITS_HOME=str(self.data), REPLY=mode)
        r = subprocess.run([sys.executable, str(ENTRY), *args], input="", text=True, env=env,
                           capture_output=True, timeout=20)
        self.assertNotIn("PRIVATE_SENTINEL", r.stdout + r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        if mode != "ok":
            self.assertNotEqual(r.returncode, 0, r.stdout)
            self.assertNotIn("No habits yet", r.stdout)
            self.assertNotIn("Done.", r.stdout)
        return r

    def test_quota_stops_first_batch_before_install_or_fallback(self):
        r = self.invoke("quota", "setup", "--yes")
        self.assertIn("limit reached", r.stderr)
        self.assertIn("Saved 0 of 100", r.stderr)
        self.assertEqual(self.calls.read_text().splitlines(), ["claude"])
        self.assertFalse(self.state.exists())
        self.assertFalse(self.settings.exists())

    def test_invalid_output_never_looks_like_a_successful_plugin_result(self):
        for mode in ("empty", "duplicate"):
            with self.subTest(mode=mode):
                r = self.invoke(mode, "setup", "--json")
                self.assertIn("invalid labels", r.stderr)
                self.assertEqual(r.stdout, "")
                self.assertEqual(self.labels.read_bytes(), b"")
                self.assertFalse(self.state.exists())

    def test_partial_failure_keeps_completed_batches_and_resumes(self):
        r = self.invoke("partial", "setup", "--yes")
        self.assertIn("Saved 75 of 100", r.stderr)
        self.assertFalse(self.settings.exists())
        self.assertFalse(self.state.exists())
        self.assertEqual(len(self.labels.read_text().splitlines()), 75)
        r = self.invoke("ok", "setup", "--yes")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("No habits yet", r.stdout)
        self.assertTrue(self.settings.exists())
        self.assertEqual(json.loads(self.state.read_text())["last_nightly"]["labeled"], 25)
        self.assertEqual(len(self.calls.read_text().splitlines()), 5)
        ids = [json.loads(line)["pair_id"] for line in self.labels.read_text().splitlines()]
        self.assertCountEqual(ids, map(str, range(100)))

    def test_failed_codex_nightly_preserves_last_success_and_instructions(self):
        original = '{"habits": {}, "last_nightly": {"at": "2026-01-01T00:00:00Z"}}'
        self.state.write_text(original)
        (self.data / "config.json").write_text('{"model_cli":"codex","write_to":["codex"]}')
        agents = self.home / ".codex/AGENTS.md"
        block = "<!-- agent-habits:begin (generated by `agent-habits`, do not edit) -->\nkeep\n<!-- agent-habits:end -->"
        agents.write_text(block)
        r = self.invoke("login", "nightly")
        self.assertIn("codex: authentication failed", r.stderr)
        self.assertEqual(self.calls.read_text().splitlines(), ["codex"])
        self.assertEqual(self.state.read_text(), original)
        self.assertEqual(agents.read_text(), block)

    def test_empty_wording_does_not_permanently_reject_candidates(self):
        from datetime import date, timedelta
        with (self.data / "data/pairs.jsonl").open("w") as pairs, self.labels.open("w") as labels:
            for i in range(4):
                day = (date.today() - timedelta(days=i + 1)).isoformat()
                print(json.dumps(dict(pair_id=str(i), project_id="/app", project="app", thread=str(i),
                                      at=f"{day}T12:00:00Z")), file=pairs)
                print(json.dumps(dict(pair_id=str(i), is_followup_ask=True, category="verify_live",
                                      trigger="finished", expected_default="run it", quote="run it",
                                      is_correction=False)), file=labels)
        r = self.invoke("wording", "setup", "--yes")
        self.assertIn("Incomplete habit wording", r.stderr)
        self.assertFalse(self.state.exists())
        self.assertFalse(self.settings.exists())
        self.assertEqual(len(self.labels.read_text().splitlines()), 4)
