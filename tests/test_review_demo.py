"""Integrated synthetic evidence/identity/chronology smoke at actual CLI."""
import json
import runpy
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools" / "review_demo.py"
review = runpy.run_path(str(SCRIPT))


class ReviewDemo(unittest.TestCase):
    def invoke(self, *args):
        with tempfile.TemporaryDirectory() as folder:
            result = subprocess.run([sys.executable, "-I", "-S", "-B", "-X", "utf8",
                                     str(ROOT / "tools" / "replay_cli.py"), *args],
                                    cwd=folder, capture_output=True, encoding="utf-8", timeout=30)
            self.assertEqual(list(Path(folder).iterdir()), [])
            return result

    def test_real_cli_evidence_and_final_simulated_state(self):
        p = self.invoke("review-demo")
        self.assertEqual(p.returncode, 0, p.stderr)
        data = json.loads(p.stdout)
        self.assertTrue(data["simulation_only"])
        self.assertFalse(data["write_supported"])
        self.assertEqual(len(data["rows"]), 12)
        rows = data["rows"]
        self.assertEqual(sum(x["status"] == "candidate" for x in rows), 4)
        self.assertEqual(sum(x["status"] == "unchanged" for x in rows), 1)
        self.assertEqual(sum(x["status"] == "review" for x in rows), 7)
        self.assertEqual(rows[0]["authored_at"], "2027-01-01T23:50:00+08:00")
        self.assertEqual(rows[0]["after"]["deadline"], "2027-01-02T18:00:00+08:00")
        self.assertEqual(rows[4]["before"]["deadline"], rows[0]["after"]["deadline"])
        self.assertEqual(rows[4]["after"]["deadline"], "2027-01-04T18:00:00+08:00")
        self.assertEqual(rows[3]["after"]["status"], "cancelled")
        self.assertEqual(len(data["proposed_tasks"]), 2)
        self.assertEqual(data["proposed_tasks"]["sim-course-b/sim-qq/sim-room-a/sim-m1"]["status"], "open")

    def test_arrival_permutation_same_preview(self):
        ordered = review["sample_pages"]()
        baseline = review["simulate"](ordered)
        shuffled = [ordered[0], *reversed(ordered[1:])]
        other = review["simulate"](shuffled)
        self.assertEqual(other["proposed_tasks"], baseline["proposed_tasks"])

    def test_missing_metadata_cannot_override_trusted_root(self):
        pages = review["sample_pages"]()
        copied = dict(pages[0][1][0], original_sent_at=None)
        pages.append(("broken-copy", [copied]))
        result = review["simulate"](pages)
        self.assertEqual(result["proposed_tasks"]["sim-course-a/sim-qq/sim-room-a/sim-m1"],
                         {"status": "open", "deadline": "2027-01-02T18:00:00+08:00", "item": "sim-exercise-a"})
        self.assertTrue(all(row["status"] == "review" for row in result["rows"] if row["evidence"]["target"] == "sim-m1"))

    def test_static_html_has_no_scripts_or_unescaped_message(self):
        p = self.invoke("review-demo", "--html")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("Content-Security-Policy", p.stdout)
        self.assertIn("原消息 ID", p.stdout)
        sample = review["simulate"](review["sample_pages"]())
        sample["rows"][0]["evidence"]["body"] = "<script>fiction</script>"
        html = review["html_report"](sample)
        self.assertIn("&lt;script&gt;fiction&lt;/script&gt;", html)
        self.assertNotIn("<script>", html)

    def test_no_external_fixture_or_live_mode(self):
        for args in (("review-demo", "--apply"), ("review-demo", "outside.json"),
                     ("notice-audit", "--repo", "unrelated"), ("release-check",),
                     ("demo", "--html")):
            with self.subTest(args=args):
                self.assertEqual(self.invoke(*args).returncode, 2)


if __name__ == "__main__":
    unittest.main()
