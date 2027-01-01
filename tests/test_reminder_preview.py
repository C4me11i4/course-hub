"""Synthetic deadline export preview tests at both offline entry points."""
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
m = runpy.run_path(str(ROOT / "tools" / "reminder_preview.py"))
preview, tx, review, demo = (m[k] for k in ("preview", "tx", "review", "demo"))


def cli(script, *args):
    with tempfile.TemporaryDirectory() as folder:
        result = subprocess.run([sys.executable, "-I", "-S", "-B", "-X", "utf8",
                                 str(ROOT / script), *args], cwd=folder,
                                capture_output=True, encoding="utf-8", timeout=30)
        if list(Path(folder).iterdir()):
            raise AssertionError("unexpected external output")
        return result


class ReminderPreview(unittest.TestCase):
    def test_actual_cli_both_entry_points(self):
        a = cli("app.py", "--offline-replay", "reminder-preview")
        b = cli("tools/replay_cli.py", "reminder-preview")
        self.assertEqual(a.returncode, 0, a.stderr)
        self.assertEqual(b.returncode, 0, b.stderr)
        self.assertEqual(json.loads(a.stdout), json.loads(b.stdout))
        phases = json.loads(a.stdout)["phases"]
        for phase in phases.values():
            self.assertFalse(phase["delivery_supported"])
            self.assertFalse(phase["calendar_write_supported"])
            self.assertFalse(phase["reminder_sent"])
        initial, change, same, cancel = [phases[p] for p in ("initial", "reschedule", "redelivery", "cancel")]
        self.assertEqual([a["action"] for a in initial["operations"]], ["add", "add"])
        self.assertEqual(len({a["uid"] for a in initial["operations"]}), 2)
        self.assertEqual({a["course"] for a in initial["operations"]}, {"sim-course-a", "sim-course-b"})
        a, b, c = [p["operations"][0] for p in (initial, change, cancel)]
        self.assertEqual(a["uid"], b["uid"])
        self.assertEqual(a["uid"], c["uid"])
        self.assertEqual((a["sequence"], b["sequence"], c["sequence"]), (0, 1, 2))
        self.assertEqual((b["action"], c["action"]), ("reschedule", "cancel"))
        self.assertEqual(a["due"], "2027-01-02T18:00:00+08:00")
        self.assertEqual(a["due_utc"], "2027-01-02T10:00:00+00:00")
        self.assertEqual(a["reminder_at"], "2027-01-02T17:00:00+08:00")
        self.assertEqual(same["exact_redelivery_count"], 1)
        self.assertTrue(all(a["action"] == "unchanged" and a["reminder_at"] is None for a in same["operations"]))
        self.assertEqual(cancel["operations"][1]["action"], "past_no_reminder")
        self.assertIn("SUMMARY:sim-course-a / sim-exercise-a", initial["icalendar_preview"])
        self.assertIn("SUMMARY:sim-course-b / sim-exercise-a", initial["icalendar_preview"])
        reasons = {r["id"]: r["reason"] for r in cancel["review_queue"]}
        self.assertEqual(reasons["sim-m11"], "invalid_received_at")
        self.assertEqual(reasons["sim-m12"], "time:calendar:missing_clock")
        self.assertEqual(reasons["sim-m13"], "time:no_deadline_cue")
        self.assertEqual(phases["stale_cursor"]["status"], "BLOCK")
        self.assertEqual(phases["ambiguous"]["status"], "REVIEW_CONFLICT")
        self.assertIsNone(phases["ambiguous"]["next_preview_cursor"])
        self.assertIsNone(phases["ambiguous"]["icalendar_preview"])

    def test_calendar_preview_is_due_task_not_notification(self):
        phases = m["run_demo"]()["phases"]
        for phase, count, status in (("initial", 2, "NEEDS-ACTION"),
                                     ("reschedule", 1, "NEEDS-ACTION"),
                                     ("redelivery", 0, None), ("cancel", 1, "CANCELLED")):
            with self.subTest(phase=phase):
                data = phases[phase]["icalendar_preview"]
                self.assertTrue(data.endswith("\r\n"))
                self.assertTrue(all(len(line.encode("ascii")) <= 75 for line in data.split("\r\n")))
                logical = data.replace("\r\n ", "")
                self.assertEqual(logical.count("BEGIN:VTODO\r\n"), count)
                self.assertNotIn("VALARM", data)
                self.assertNotIn("METHOD:", data)
                if status:
                    self.assertIn("STATUS:" + status + "\r\n", data)
                    self.assertIn("UID:" + phases[phase]["operations"][0]["uid"] + "\r\n", logical)

    def test_explicit_clock_policy_cursors_and_no_db_side_effect(self):
        pages = review["sample_pages"]()
        baseline = review["simulate"](pages[:1])
        base, change, cancel, _, _ = demo["fixtures"]()
        with tx["Store"](":memory:", create=True) as store:
            store.seed(base)
            saved = store.snapshot()
            valid = preview(store, baseline, as_of="2027-01-02T08:30:00+08:00")
            self.assertEqual(valid["status"], "REVIEW")
            for time in ("2027-01-02T08:30:00", "2027-01-02T08:30:00-00:00",
                         "2027-01-02T08:30:00+14:59", "2027-01-01T23:00:00+08:00"):
                self.assertEqual(preview(store, baseline, as_of=time)["status"], "BLOCK")
            self.assertEqual(preview(store, baseline, as_of="2027-01-02T09:00:00+08:00",
                                     previous=valid["next_preview_cursor"], lead_minutes=120)["status"], "BLOCK")
            tampered = dict(valid["next_preview_cursor"], chain_hash="f" * 64)
            self.assertEqual(preview(store, baseline, as_of="2027-01-02T09:00:00+08:00",
                                     previous=tampered)["status"], "BLOCK")
            backwards = dict(valid["next_preview_cursor"], reviewed_as_of="2027-01-01T14:59:00+08:00")
            self.assertEqual(preview(store, baseline, as_of="2027-01-02T09:00:00+08:00",
                                     previous=backwards)["reason"], "cursor_predates_ledger_fact")
            late = preview(store, baseline, as_of="2027-01-02T17:30:00+08:00")
            self.assertTrue(all(r["action"] == "add" and r["reminder_status"] == "lead_elapsed" and
                                r["reminder_at"] is None for r in late["operations"]))
            passed = preview(store, baseline, as_of="2027-01-02T18:01:00+08:00")
            self.assertTrue(all(r["action"] == "past_no_reminder" for r in passed["operations"]))
            self.assertEqual(store.snapshot(), saved)
            self.assertIsNone(preview(store, baseline, as_of="2027-01-02T09:00:00+08:00",
                                      previous=dict(valid["next_preview_cursor"], entries=True))["icalendar_preview"])
            store.apply(store.prepare(change)["token"], confirm=True)
            store.apply(store.prepare(cancel)["token"], confirm=True)
            no_prior = preview(store, baseline, as_of="2027-01-03T09:00:00+08:00")
            self.assertEqual(no_prior["operations"][0]["action"], "unchanged")
            uncertain = preview(store, baseline, as_of="2027-01-03T09:00:00+08:00",
                                previous=passed["next_preview_cursor"])
            self.assertEqual(uncertain["status"], "REVIEW_CONFLICT")
            self.assertIsNone(uncertain["icalendar_preview"])

    def test_corrupted_ledger_is_refused_instead_of_exporting(self):
        base, *_ = demo["fixtures"]()
        with tx["Store"](":memory:", create=True) as store:
            store.seed(base)
            store.db.execute("UPDATE tasks SET revision=revision+1")
            result = preview(store, review["simulate"](review["sample_pages"]()[:1]),
                             as_of="2027-01-02T09:00:00+08:00")
            self.assertEqual(result["status"], "BLOCK")
            self.assertEqual(result["reason"], "projection_audit_mismatch")
            self.assertEqual(result["operations"], [])

    def test_reschedule_to_elapsed_deadline_reconciles_previous_future_plan(self):
        e = dict(review["sample_pages"]()[0][1][1],
                 body="1月5日18:00截止")
        change = dict(e, id="sim-change", target=e["id"], kind="change",
                      body="截止改为1月3日18:00。",
                      received_at="2027-01-02T09:00:00+08:00")
        original = review["simulate"]([("baseline", [e])])
        updated = review["simulate"]([("baseline", [e]), ("change", [change])])
        with tx["Store"](":memory:", create=True) as store:
            store.seed(original["rows"])
            planned = preview(store, original, as_of="2027-01-02T08:00:00+08:00")
            store.apply(store.prepare(updated["rows"][-1])["token"], confirm=True)
            late = preview(store, updated, as_of="2027-01-04T09:00:00+08:00",
                           previous=planned["next_preview_cursor"])
            self.assertEqual(late["status"], "REVIEW_CONFLICT")
            self.assertIsNone(late["next_preview_cursor"])
            self.assertIn("changed_to_elapsed_deadline_needs_reconciliation",
                          {r["reason"] for r in late["review_queue"]})

    def test_no_external_inputs_write_flags_or_service_route(self):
        for args in (("reminder-preview", "fiction.json"), ("reminder-preview", "--apply"),
                     ("reminder-preview", "--html"), ("reminder-preview", "--repo", "."),
                     ("reminder-preview", "--ics")):
            self.assertEqual(cli("tools/replay_cli.py", *args).returncode, 2)


if __name__ == "__main__":
    unittest.main()
