"""Exercise the same app.py entry point as a user; never load the live service."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ReplayCLI(unittest.TestCase):
    def invoke(self, *argv):
        # Block live package/HTTP imports in the launcher. The isolated worker has
        # its own audit hook and permits only shipped synthetic fixtures.
        guard = (
            "import runpy,sys; "
            "forbid=lambda name,args: (_ for _ in ()).throw(RuntimeError('live import')) "
            "if name=='import' and (str(args[0]).startswith('coursehub') "
            "or args[0]=='http.server') else None; "
            "sys.addaudithook(forbid); sys.argv=sys.argv[1:]; "
            "runpy.run_path(sys.argv[0],run_name='__main__')"
        )
        with tempfile.TemporaryDirectory() as d:
            child = subprocess.run(
                [sys.executable, "-I", "-S", "-B", "-X", "utf8", "-c", guard,
                 str(ROOT / "app.py"), *argv],
                cwd=d, capture_output=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(list(Path(d).iterdir()), [])
            return child

    def test_demo_real_entry(self):
        result = self.invoke("--offline-replay", "demo")
        self.assertEqual(result.returncode, 0, result.stderr)
        out = json.loads(result.stdout)
        self.assertEqual(out["mode"], "dry-run")
        self.assertTrue(out["simulation_only"] and out["full_replay_equal"])
        self.assertEqual(out["changed_tasks"], 3)
        self.assertEqual(out["counts"], {"合法变更": 4, "待核对": 6, "无变化": 1})
        self.assertEqual(out["result_hash"], "f3588b15d4ca6a17701fa1699388d2ab03109e6fc85500d88e7ffb58136c628c")

    def test_integrity_and_semantics(self):
        result = self.invoke("--offline-replay", "selfcheck")
        self.assertEqual(result.returncode, 0, result.stderr)
        out = json.loads(result.stdout)
        self.assertEqual((out["version"], out["status"], out["tests"]), ("1.0.0", "PASS", 128))
        self.assertEqual(out["verified_files"], 24)

    def test_rejects_private_inputs_and_live_flags(self):
        for args in [("--offline-replay", "demo", "not-a-fixture.json"),
                     ("--offline-replay", "apply"), ("--offline-replay",),
                     ("--data", "never-create", "--offline-replay", "demo")]:
            with self.subTest(args=args):
                child = self.invoke(*args)
                self.assertEqual(child.returncode, 2)
                self.assertNotIn("live import", child.stderr)


if __name__ == "__main__":
    unittest.main()
