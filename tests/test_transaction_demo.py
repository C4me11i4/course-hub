"""Synthetic transaction workflow tests including actual child-process exit."""
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "tools" / "transaction_demo.py"
WORKER = ROOT / "tools" / "preview_transaction.py"
tx = runpy.run_path(str(DEMO))
Store, fixtures = tx["Store"], tx["fixtures"]


class TransactionDemo(unittest.TestCase):
    def invoke(self, *args):
        with tempfile.TemporaryDirectory() as folder:
            child = subprocess.run([sys.executable, "-I", "-S", "-B", "-X", "utf8",
                                    str(ROOT / "tools" / "replay_cli.py"), *args],
                                   cwd=folder, capture_output=True, encoding="utf-8", timeout=30)
            self.assertEqual(list(Path(folder).iterdir()), [])
            return child

    def test_real_cli_receipts_and_twelve_cases(self):
        p = self.invoke("transaction-demo")
        self.assertEqual(p.returncode, 0, p.stderr)
        data = json.loads(p.stdout)
        self.assertTrue(data["simulation_only"])
        self.assertFalse(data["live_write_supported"])
        self.assertEqual((data["tests"], data["passed"]), (12, 12))
        clean = data["cases"][0]["detail"]
        self.assertEqual(clean["preview"]["expected_revision"], 1)
        self.assertEqual(clean["receipt"]["revision"], 2)
        self.assertEqual(clean["preview"]["before"], clean["receipt"]["before"])
        self.assertEqual(clean["preview"]["fact"]["event"], clean["receipt"]["event"])
        self.assertEqual(clean["audit"][-1]["hash"], clean["receipt"]["audit_hash"])
        self.assertEqual(clean["audit"][-1]["previous"], clean["audit"][-2]["hash"])
        undo = next(c for c in data["cases"] if c["case"] == "undo-idempotent-and-aba-revision")
        self.assertEqual(undo["detail"]["restored"]["revision"], 3)

    def test_process_exit_after_writes_reopens_exact_snapshot(self):
        base, change, *_ = fixtures()
        # The subprocess performs a real abrupt exit (no Python rollback or
        # connection close). SQLite itself must recover any hot journal.
        code = ("import os,runpy,sys; m=runpy.run_path(sys.argv[1]); s=m['Store'](sys.argv[2]);"
                "s._fault=lambda _,where: os._exit(73) if where==sys.argv[4] else None;"
                "s.apply(sys.argv[3],confirm=True)")
        for point in ("after_task", "after_audit"):
            with self.subTest(point=point), tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "crash.sqlite"
                with Store(path, create=True) as s:
                    s.seed(base)
                    p = s.prepare(change)
                    snapshot = s.snapshot()
                child = subprocess.run([sys.executable, "-I", "-S", "-B", "-X", "utf8",
                                        "-c", code, str(WORKER), str(path), p["token"], point],
                                       capture_output=True, timeout=20)
                self.assertEqual(child.returncode, 73, child.stderr)
                with Store(path) as s:
                    self.assertEqual(s.snapshot(), snapshot)
                    self.assertEqual(len(s.verify_state()), 2)
                    self.assertEqual(s.apply(p["token"], confirm=True)["status"], "applied")
                    self.assertEqual(len(s.verify_state()), 3)

    def test_confirmation_cannot_accept_same_timestamp_reference(self):
        base, change, *_ = fixtures()
        exact = base[0]["authored_at"]
        suspicious = dict(change, authored_at=exact,
                          evidence=dict(change["evidence"], received_at=exact))
        with tempfile.TemporaryDirectory() as folder, Store(Path(folder)/"sim.sqlite", create=True) as s:
            s.seed(base)
            with self.assertRaisesRegex(tx["Refusal"], "referenced_fact_not_earlier"):
                s.prepare(suspicious)
            self.assertEqual(len(s.verify_state()), 2)

    def test_no_real_input_paths_or_apply_mode(self):
        for extra in (("--apply",), ("task.sqlite",), ("--repo", "other"), ("--html",)):
            with self.subTest(extra=extra):
                self.assertEqual(self.invoke("transaction-demo", *extra).returncode, 2)


if __name__ == "__main__":
    unittest.main()
