"""Synthetic private-data gate exercises; never open real exports or repositories."""
import subprocess
import tempfile
import unittest
from pathlib import Path

from tools.publication_check import audit, content_findings, path_allowed


class PublicationCheck(unittest.TestCase):
    def test_public_artifacts_are_allowlisted(self):
        for path in ("coursehub/extract.py", "tests/test_extract.py", "docs/guide.md", "extract.py",
                     ".github/workflows/coursehub-offline-review.yml",
                     "tools/offline-replay-1.0.0/shadow-0101/exchange/sim-demo.json"):
            self.assertTrue(path_allowed(path))
        for path in ("data/anything.py", "coursehub/private/notes.md", "tests/account.json",
                     "docs/record.pdf", "tools/notes.txt", "docs/~$export.docx",
                     "tests/export.csv", "docs/backup/notes.md", "ui/data/app.js", "anything.py",
                     ".github/workflows/deploy.yml"):
            self.assertFalse(path_allowed(path))

    def test_content_findings_report_only_rule_and_line(self):
        fixture = "real" + "person" + "@" + "not-example.invalid"
        path = "C:" + "\\" + "Users" + "\\" + "sample"
        fake_mobile = "138" + "00000000"
        credential = "ghp" + "_" + "X" * 20
        lines = "\n".join((fixture, path, fake_mobile, credential, "user@example.test"))
        self.assertEqual(content_findings(lines.encode()), [
            ("known_token_prefix", 4), ("non_example_email", 1),
            ("phone_like", 3), ("private_host_path", 2)])
        self.assertEqual(content_findings(b"\x00"), [("binary_content", None)])

    def test_removed_file_still_blocks_release(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            def git(*args):
                subprocess.run(["git", "-C", str(root), "-c",
                                "user.name=Synthetic", "-c",
                                "user.email=synthetic@example.test", *args],
                               capture_output=True, check=True, timeout=20)
            git("init", "-q")
            original = root / "README.md"
            original.write_text("synthetic\n", encoding="utf-8")
            git("add", "README.md")
            git("commit", "-qm", "synthetic public")
            before = audit(root)
            self.assertEqual(before["status"], "PASS")
            (root / "data").mkdir()
            extra = root / "data" / "fictional-private-export.csv"
            extra.write_text("fictional", encoding="utf-8")
            git("add", "data/fictional-private-export.csv")
            git("commit", "-qm", "accidentally tracked")
            git("rm", "-q", "data/fictional-private-export.csv")
            git("commit", "-qm", "later removed")
            after = audit(root)
            self.assertEqual(after["commits"], 3)
            self.assertEqual(after["status"], "BLOCK")
            self.assertEqual({f["reason"] for f in after["findings"]}, {"unapproved_path"})
            self.assertNotIn("fictional-private-export", repr(after))

    def test_untracked_private_files_are_never_opened(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            def git(*args):
                subprocess.run(["git", "-C", str(root), "-c",
                                "user.name=Synthetic", "-c",
                                "user.email=synthetic@example.test", *args],
                               capture_output=True, check=True, timeout=20)
            git("init", "-q")
            (root / "README.md").write_text("fixture", encoding="utf-8")
            git("add", "README.md")
            git("commit", "-qm", "public")
            (root / "local-only.bin").write_bytes(b"\x00")
            result = audit(root)
            self.assertEqual((result["status"], result["paths"]), ("PASS", 1))
