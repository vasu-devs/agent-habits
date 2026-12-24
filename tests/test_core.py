import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "skills/habits/scripts"))
from agent_habits import cluster
from agent_habits.features import own_words as _own_words
from agent_habits.scrub import has_secret, scrub


class ScrubTest(unittest.TestCase):
    def test_flags_key_shapes(self):
        for s in ["sk-" + "a" * 30, "ghp_" + "b" * 30, "OPENAI_API_KEY=abcdefghij", "password: hunter2xyz",
                  "-----BEGIN OPENSSH PRIVATE KEY-----"]:
            self.assertTrue(has_secret(s), s)

    def test_passes_normal_chat(self):
        self.assertFalse(has_secret("ok open in browser and show me, then commit it"))

    def test_masks_email_and_hex(self):
        self.assertEqual(scrub("mail a@b.co id " + "f" * 40), "mail <email> id <hex>")


class OwnWordsTest(unittest.TestCase):
    def test_paste_blocks_are_replaced(self):
        self.assertEqual(_own_words('fix this <pasted_content id="1">LOG</pasted_content id="1">'),
                         "fix this [pasted text]")


def _write(path, rows):
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n")


class ClusterTest(unittest.TestCase):
    def run_group(self, specs):
        """specs: (pair_id, thread, project, category, is_correction)"""
        tmp = tempfile.TemporaryDirectory(dir="/var/tmp")
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name)
        _write(d / "p.jsonl", [{"pair_id": i, "thread": t, "project": pr, "at": "2026-12-01T00:00:00Z"}
                               for i, t, pr, _, _ in specs])
        _write(d / "l.jsonl", [{"pair_id": i, "is_followup_ask": True, "category": c, "trigger": "t",
                                "expected_default": "d", "is_correction": k, "is_negative": False, "quote": "q"}
                               for i, _, _, c, k in specs])
        return {(c["category"], c["scope"], c["project"]): c for c in cluster.group(d / "p.jsonl", d / "l.jsonl")}

    def test_three_projects_is_global(self):
        out = self.run_group([(f"m{i}", f"t{i}", f"P{i}", "visual_proof", False) for i in range(3)])
        self.assertIn(("visual_proof", "global", None), out)

    def test_three_threads_one_project_is_local(self):
        out = self.run_group([(f"m{i}", f"t{i}", "Code", "write_notes", False) for i in range(3)])
        self.assertIn(("write_notes", "local", "Code"), out)

    def test_same_thread_counts_once_and_stays_below(self):
        out = self.run_group([(f"m{i}", "t1", "Code", "commit", False) for i in range(5)])
        self.assertIn(("commit", "below-threshold", None), out)

    def test_corrections_count_double_in_score(self):
        out = self.run_group([("a", "t1", "A", "x", True), ("b", "t2", "B", "x", False), ("c", "t3", "C", "x", False)])
        self.assertEqual(out[("x", "global", None)]["score"], 4)


class MonthCategoriesTest(unittest.TestCase):
    """Three asks the labeller once had no category for."""
    def test_reader_names_map_to_the_new_categories(self):
        self.assertEqual(cluster.canonical("new:close_open_items"), "fix_listed_gaps")
        self.assertEqual(cluster.canonical("new:check_messages_first"), "read_team_messages")
        self.assertEqual(cluster.canonical("new:ask_decisions_as_mcq"), "ask_decisions_upfront")

    def test_categories_are_in_the_label_prompt_and_fixing_gaps_is_a_finish_step(self):
        from agent_habits import inject, label
        for c in ("fix_listed_gaps", "read_team_messages", "ask_decisions_upfront"):
            self.assertIn(f"- {c}:", label.system_prompt())
        f = inject.FINISH
        self.assertLess(f.index("verify_live"), f.index("fix_listed_gaps"))
        self.assertLess(f.index("fix_listed_gaps"), f.index("status_update"))


if __name__ == "__main__":
    unittest.main()
