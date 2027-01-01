"""Scoped identity, cancellation and linked changes on fictional classroom events."""
import copy
import itertools
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from tools.revision_guard import gate_pages

ROOT = Path(__file__).resolve().parents[1]


class RevisionAudit(unittest.TestCase):
    def test_cli_runs_full_and_incremental_projections(self):
        with tempfile.TemporaryDirectory() as temp:
            result = subprocess.run([sys.executable, "-I", "-S", "-B", "-X", "utf8",
                                     str(ROOT / "app.py"), "--offline-replay", "revision-audit"],
                                    cwd=temp, capture_output=True, encoding="utf-8", timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            data = json.loads(result.stdout)
            self.assertTrue(data["simulation_only"])
            self.assertEqual((data["passed"], data["tests"]), (25, 25))
            rows = {r["case"]: r for r in data["cases"]}
            self.assertEqual(len(rows), 25)
            self.assertEqual(rows["out-of-order-edit-and-cancel"]["tasks"],
                             rows["linked-edit-and-cancel"]["tasks"])
            self.assertEqual(rows["wrong-alias-cancellation"]["held"], 2)
            self.assertEqual(rows["stable-id-redelivery"]["redeliveries"], 1)
            root = "sim-g1/sim-a/sim-m1"
            self.assertEqual(data["comparison"]["legacy"][root][0], "cancelled")
            self.assertEqual(data["comparison"]["guarded"][root][0], "open")
            self.assertEqual(list(Path(temp).iterdir()), [])

    def test_review_is_arrival_independent_and_does_not_change_inputs(self):
        a = dict(room="sim-g1", source="sim-a", id="sim-m1", actor="sim-t1", target="",
                 at="2026-12-31T23:58:15+08:00", channel="notice", text="Lab4 作业请明晚22:00前提交。")
        dup = dict(a, id="sim-m2", at="2026-12-31T23:58:55+08:00")
        x = dict(a, id="sim-m3", target="sim-m2", text="Lab4 延期两天。", at="2027-01-01T00:01:01+08:00")
        y = dict(x, id="sim-m4", target="sim-m3", text="Lab4 作业取消。", at="2027-01-02T00:01:01+08:00")
        independent = dict(a, room="sim-g2")
        task = lambda row: None if row["target"] else row["text"].split()[0]
        expected = {"sim-m2": "review:unlinked_same_assignment", "sim-m3": "review:target_requires_review",
                    "sim-m4": "review:target_requires_review"}
        for values in itertools.permutations((dup, x, y, independent)):
            with self.subTest(order=[r["id"] for r in values]):
                pages = [("baseline", [a]), ("sim-b1", list(values))]
                snapshot = copy.deepcopy(pages)
                eligible, decisions = gate_pages(pages, task)
                self.assertEqual(pages, snapshot)
                self.assertEqual(eligible[0][1], [a])
                self.assertEqual(eligible[1][1], [independent])
                self.assertEqual({r["id"]: r["gate"] for r in decisions if r["gate"].startswith("review:")}, expected)

    def test_corrupt_curated_baseline_fails_closed(self):
        a = dict(room="sim-g1", source="sim-a", id="sim-m1", actor="sim-t1", target="",
                 at="2026-12-31T23:58:15+08:00", channel="notice", text="Lab4 作业请明晚22:00前提交。")
        with self.assertRaisesRegex(ValueError, "conflicting_curated_baseline_id"):
            gate_pages([("baseline", [a, dict(a, actor="sim-t2")])], lambda row: 4)

    def test_cli_refuses_live_data_paths(self):
        r = subprocess.run([sys.executable, "-B", str(ROOT/"app.py"), "--offline-replay",
                            "revision-audit", "--apply", "never-read.json"], capture_output=True, timeout=30)
        self.assertEqual(r.returncode, 2)


if __name__ == "__main__":
    unittest.main()
