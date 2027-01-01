"""Source-aware notice preflight; all texts and dates are deliberately fictional."""
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tools.notice_audit import audit_notice

ROOT = Path(__file__).resolve().parents[1]
DUE = "2027-01-03T18:00:00+08:00"


class NoticePreflight(unittest.TestCase):
    def test_real_isolated_cli_and_semantic_contract(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = subprocess.run([sys.executable, "-I", "-S", "-B", "-X", "utf8",
                                str(ROOT / "app.py"), "--offline-replay", "notice-audit"],
                               cwd=tmp, capture_output=True, encoding="utf-8", timeout=30)
            self.assertEqual(p.returncode, 0, p.stderr)
            data = json.loads(p.stdout)
            self.assertTrue(data["simulation_only"])
            self.assertEqual(data["passed"], data["tests"])
            rows = {r["case"]: r for r in data["cases"]}
            self.assertEqual(len(rows), data["tests"])
            self.assertGreaterEqual(len(rows), 38)
            self.assertNotEqual(rows["direct"]["deadline"], rows["forward-crosses-midnight"]["deadline"])
            self.assertEqual(rows["explicit-window"]["opens_at"], "2027-01-03T09:00:00+08:00")
            self.assertEqual(rows["forward-crosses-midnight"]["anchor_kind"], "original_sent_at")
            self.assertIsNone(rows["unknown-forward"]["deadline"])
            self.assertEqual(rows["exactly-due"]["status"], "expired")
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_real_entry_refuses_unlisted_input(self):
        p = subprocess.run([sys.executable, "-B", str(ROOT / "app.py"), "--offline-replay",
                            "notice-audit", "do-not-read.json"], capture_output=True, timeout=30)
        self.assertEqual(p.returncode, 2)

    def test_rejected_before_any_calendar_work(self):
        for body in [None, "明天18:00开始报名", "截止还未确定，明天18:00再通知",
                     "转发消息：明天18:00截止", "明天18:00开会。截止时间另定"]:
            with self.subTest(body=body):
                result = audit_notice(body, "2027-01-01T00:10:00+08:00", forwarded=False,
                                      calendar=lambda *args: self.fail("No calendar lookup expected"))
                self.assertEqual(result["status"], "review")
                self.assertIsNone(result["deadline"])

    def test_equivalent_instants_are_normalized_before_calendar(self):
        # Same two actual instants deliberately straddle local midnight in Beijing.
        origin = datetime(2027, 1, 1, 15, 59, tzinfo=timezone.utc)
        receipt = origin + timedelta(minutes=2)
        expect = "2027-01-01T23:59:00+08:00"
        def calendar(body, at):
            self.assertEqual(at, expect)
            return dict(status="resolved", reason="calendar", deadline=DUE)
        for minutes in (-720, -420, -210, 0, 60, 330, 345, 480, 765, 840):
            with self.subTest(minutes=minutes):
                tz = timezone(timedelta(minutes=minutes))
                result = audit_notice("明天18:00截止", receipt.astimezone(tz).isoformat(),
                                      forwarded=True, original_sent_at=origin.astimezone(tz).isoformat(),
                                      calendar=calendar)
                self.assertEqual(result["status"], "candidate")
                self.assertEqual(result["anchor"], expect)


if __name__ == "__main__":
    unittest.main()
