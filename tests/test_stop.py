"""The Stop hook (finish check), run as the real CLI in a subprocess against a scratch HABITS_HOME and
scratch git repo (the real data folder is never touched)."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "skills/habits/scripts"
SCRATCH = "/var/tmp" if os.path.isdir("/var/tmp") else None  # outside /tmp, which the finish check never scans


def habit(hid, cat, line):
    return {"id": hid, "scope": "global", "project_id": None, "project": None, "category": cat, "line": line,
            "status": "live", "created": "2026-06-01", "since": "2026-06-01T00:00:00",
            "evidence": {"threads": 3, "corrections": 0}}


def ts(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat().replace("+00:00", "Z")


class StopHookTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=SCRATCH)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root / "habits"
        (self.home / "data").mkdir(parents=True)
        self.write_state([habit("g.verify_live", "verify_live", "Run it for real before saying done."),
                          habit("g.keep_going", "keep_going", "Keep going on safe steps."),
                          habit("g.commit", "commit", "Commit finished work locally.")])
        (self.home / "projects.json").write_text("[]")
        self.repo = self.root / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        (self.repo / "a.txt").write_text("one\n")
        subprocess.run(["git", "-C", str(self.repo), "add", "a.txt"], check=True)   # tracked, as in a real repo
        old = time.time() - 3600
        os.utime(self.repo / "a.txt", (old, old))           # untouched before any turn starts
        self.transcript = self.root / "t.jsonl"

    def write_state(self, habits):
        (self.home / "state.json").write_text(json.dumps({"version": 3, "habits": {h["id"]: h for h in habits}}))

    def turns(self, *entries):
        self.transcript.write_text("".join(json.dumps(e) + "\n" for e in entries))

    def user(self, t, text="do it"):
        return {"type": "user", "timestamp": ts(t), "message": {"role": "user", "content": text}}

    def tool(self, t, name):
        return {"type": "assistant", "timestamp": ts(t),
                "message": {"role": "assistant", "content": [{"type": "tool_use", "name": name, "input": {}}]}}

    def result(self, t):
        return {"type": "user", "timestamp": ts(t),
                "message": {"role": "user", "content": [{"type": "tool_result", "content": "ok"}]}}

    def stop(self, active=False):
        event = {"hook_event_name": "Stop", "session_id": "s1", "cwd": str(self.repo),
                 "transcript_path": str(self.transcript), "stop_hook_active": active}
        r = subprocess.run([sys.executable, "-m", "agent_habits.cli", "stop"], cwd=SRC, input=json.dumps(event),
                           env={**os.environ, "HABITS_HOME": str(self.home)}, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout) if r.stdout.strip() else None

    def test_edit_tool_in_this_turn_sends_back_with_ordered_finish_list(self):
        now = time.time()
        self.turns(self.user(now - 60), self.tool(now - 50, "Edit"), self.result(now - 49))
        out = self.stop()
        self.assertEqual(out["decision"], "block")
        self.assertIn("1. [g.verify_live]", out["reason"])
        self.assertIn("2. [g.commit]", out["reason"])
        self.assertNotIn("g.keep_going", out["reason"])  # not a finish step
        rows = (self.home / "data/stops.jsonl").read_text().splitlines()
        self.assertEqual(json.loads(rows[0])["steps"], ["g.verify_live", "g.commit"])

    def test_real_run_in_the_list_asks_for_work_not_a_recap(self):
        now = time.time()
        self.turns(self.user(now - 60), self.tool(now - 50, "Edit"))
        self.assertIn("A recap is not a finished step", self.stop()["reason"])
        self.write_state([habit("g.status_update", "status_update", "Give a status table.")])
        self.assertNotIn("A recap is not", self.stop()["reason"])   # nothing to run: no push for work

    def test_only_once_per_turn(self):
        now = time.time()
        self.turns(self.user(now - 60), self.tool(now - 50, "Write"))
        self.assertIsNone(self.stop(active=True))

    def test_edit_in_an_earlier_turn_does_not_count(self):
        now = time.time()
        self.turns(self.user(now - 600), self.tool(now - 590, "Edit"), self.user(now - 60, "what is X?"),
                   self.tool(now - 50, "Read"))
        os.utime(self.repo / "a.txt", (now - 590, now - 590))
        self.assertIsNone(self.stop())

    def test_shell_edit_during_the_turn_counts(self):
        now = time.time()
        self.turns(self.user(now - 60), self.tool(now - 50, "Bash"))
        os.utime(self.repo / "a.txt", (now - 600, now - 600))
        self.assertIsNone(self.stop())                     # changed file, but before this turn
        (self.repo / "a.txt").write_text("two\n")          # changed now, through the shell
        self.assertEqual(self.stop()["decision"], "block")

    def bash(self, t, command):
        return {"type": "assistant", "timestamp": ts(t), "message": {"role": "assistant", "content": [
            {"type": "tool_use", "name": "Bash", "input": {"command": command}}]}}

    def test_new_untracked_file_counts(self):
        # a python heredoc wrote files git doesn't track, and the check never fired
        now = time.time()
        self.turns(self.user(now - 60), self.bash(now - 50, "python3 - <<'EOF'\nopen('b.js','w')\nEOF"))
        self.assertIsNone(self.stop())
        (self.repo / "b.js").write_text("x\n")
        self.assertEqual(self.stop()["decision"], "block")

    def test_shell_edit_in_another_folder_named_in_the_command_counts(self):
        # cwd was the main checkout, edits went to a worktree under /var/tmp
        other = self.root / "other wt"
        other.mkdir()
        (other / "old.ts").write_text("old\n")
        now = time.time()
        os.utime(other / "old.ts", (now - 600, now - 600))
        self.turns(self.user(now - 60), self.bash(now - 50, f"cd '{other}' && sed -i 's/a/b/' old.ts"))
        self.assertIsNone(self.stop())                      # only read, nothing newer than the turn
        (other / "old.ts").write_text("new\n")
        self.assertEqual(self.stop()["decision"], "block")

    def test_reading_an_old_file_elsewhere_does_not_count(self):
        log = self.root / "logs" / "run.log"
        log.parent.mkdir()
        log.write_text("done\n")
        now = time.time()
        os.utime(log, (now - 600, now - 600))
        self.turns(self.user(now - 60), self.bash(now - 50, f"tail -5 {log}"))
        self.assertIsNone(self.stop())

    def test_reading_an_old_file_beside_busy_files_does_not_count(self):
        # `cat ~/.claude/CLAUDE.md` once fired, because the scan widened to ~/.claude, which changes by itself
        busy = self.root / "busy"
        busy.mkdir()
        (busy / "rules.md").write_text("rules\n")
        now = time.time()
        os.utime(busy / "rules.md", (now - 600, now - 600))
        (busy / "history.jsonl").write_text("written by something else just now\n")
        self.turns(self.user(now - 60), self.bash(now - 50, f"cat {busy / 'rules.md'}"))
        self.assertIsNone(self.stop())

    def test_commit_only_turn_counts(self):
        now = time.time()
        g = ["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
        old = ts(now - 600).replace("Z", "+00:00")
        oldenv = {**os.environ, "GIT_COMMITTER_DATE": old, "GIT_AUTHOR_DATE": old}
        subprocess.run(g + ["commit", "-q", "-m", "one"], env=oldenv, check=True)
        os.utime(self.repo / "a.txt", (now - 600, now - 600))
        self.turns(self.user(now - 60), self.bash(now - 50, "git commit -m two"))
        self.assertIsNone(self.stop())                      # the only commit is older than the turn
        (self.repo / "a.txt").write_text("two\n")
        subprocess.run(g + ["commit", "-q", "-am", "two"], check=True)
        os.utime(self.repo / "a.txt", (now - 600, now - 600))  # only the commit is new
        self.assertEqual(self.stop()["decision"], "block")

    def test_off_paths_disables_habits_there(self):
        now = time.time()
        self.turns(self.user(now - 60), self.tool(now - 50, "Edit"))
        (self.home / "off-paths.txt").write_text(str(self.repo) + "\n")
        self.assertIsNone(self.stop())
        r = subprocess.run([sys.executable, "-m", "agent_habits.cli", "inject"], cwd=SRC,
                           input=json.dumps({"cwd": str(self.repo / "sub")}),
                           env={**os.environ, "HABITS_HOME": str(self.home)}, capture_output=True, text=True)
        self.assertEqual(r.stdout.strip(), "")

    def test_off_by_branch(self):
        now = time.time()
        self.turns(self.user(now - 60), self.tool(now - 50, "Edit"))
        subprocess.run(["git", "-C", str(self.repo), "checkout", "-q", "-b", "control-run"], check=True)
        (self.home / "off-paths.txt").write_text("branch:other\n")
        self.assertEqual(self.stop()["decision"], "block")
        (self.home / "off-paths.txt").write_text("branch:control-run\n")
        self.assertIsNone(self.stop())

    def test_no_finish_habits_means_no_check(self):
        self.write_state([habit("g.keep_going", "keep_going", "Keep going on safe steps.")])
        now = time.time()
        self.turns(self.user(now - 60), self.tool(now - 50, "Edit"))
        self.assertIsNone(self.stop())


if __name__ == "__main__":
    unittest.main()
