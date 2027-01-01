"""Inspect committed CourseHub history for publication blockers, never private working files.

Heuristic, fail-closed release preflight; it neither publishes nor proves anonymization.
"""
import argparse
import hashlib
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ROOT_NAMES = frozenset((".gitignore", ".gitattributes", "README.md", "README.en.md",
                        "LICENSE", "Receiver.cs", "app.py", "open_hub.pyw",
                        "build.ps1", "requirements.txt", ".github/workflows/coursehub-offline-review.yml"))
# Exact flat names from the older public layout; never allow arbitrary root files.
HISTORICAL_NAMES = frozenset(("core.py", "delivery.py", "extract.py", "library.py",
                              "monitor.py", "qqcache.py", "runtime.py", "school.py",
                              "teams.py", "updates.py", "test_catchup.py", "test_extract.py",
                              "test_library.py", "test_monitor.py", "test_runtime.py"))
FIXTURES = frozenset("tools/offline-replay-1.0.0/" + p for p in (
    "MANIFEST.json", "shadow-0101/exchange/sim-demo.json",
    "append-0101/exchange/sim-tiny.json", "append-0101/exchange/sim-tinyadd.json"))
BLOCK_DIRS = frozenset(("data", "runs", "backups", "backup", "rollback", "cache", "private",
                        ".venv", "__pycache__", "downloads", "secrets", "exports", "logs"))
SOURCE_FILE = re.compile(r"[A-Za-z0-9._/-]+\.(?:py|md|js|css|html|txt)")
SAFE_EMAIL = re.compile(r"[^@\s]+@(example\.(?:com|net|org)|[^@\s]+\.example|example\.test|localhost)$", re.I)
CONFLICTS = (
    ("private_host_path", re.compile(r"(?i)(?:[a-z]:[\\/]+(?:users|codexdata)[\\/]+[^\\/\s'\"]+|/home/[a-z0-9_][^/\s'\"]*)")),
    ("private_key", re.compile(r"-{5}BEGIN (?:RSA |EC |DSA |OPENSSH |ENCRYPTED )?PRIVATE KEY-{5}")),
    ("known_token_prefix", re.compile(r"(?<![\w-])(?:gh[pousr]_|github_pat_|sk-(?:proj-)?|xox[baprs]-)[\w-]{20,}")),
    ("credential_literal", re.compile(r"""(?ix)\b(?:password|passwd|secret|access_token|api_key|bridge_key)\s*['"]?\s*[:=]\s*['"][A-Za-z0-9_+./-]{16,}['"]""")),
    ("phone_like", re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")),
    ("student_id_like", re.compile(r"(?<!\d)20[2-3]\d{9,11}(?!\d)")),
)
EMAIL = re.compile(r"(?<![\w.])[\w.+-]+@(?:[\w-]+\.)+[\w-]+", re.I)


class Blocked(ValueError):
    pass


def git(root, *args):
    p = subprocess.run(["git", "-C", str(root), *args], stdin=subprocess.DEVNULL,
                       capture_output=True, timeout=30, check=False)
    if p.returncode:
        raise Blocked("git_read_failed")
    return p.stdout


def path_allowed(path):
    if path in ROOT_NAMES or path in HISTORICAL_NAMES or path in FIXTURES:
        return True
    if not SOURCE_FILE.fullmatch(path) or path.split("/")[0] not in (
            "docs", "coursehub", "tests", "tools", "ui"):
        return False
    if BLOCK_DIRS.intersection(p.lower() for p in path.split("/")[:-1]):
        return False
    return not path.endswith(".txt") or path.endswith("/requirements.txt")


def fingerprint(path):
    # A blocked filename may itself contain private identity. Never print it.
    return hashlib.sha256(path.encode("utf-8", errors="surrogateescape")).hexdigest()[:16]


def content_findings(payload):
    if b"\x00" in payload:
        return [("binary_content", None)]
    try:
        text = payload.decode("utf-8-sig")
    except UnicodeDecodeError:
        return [("non_utf8_content", None)]
    found = set()
    for n, line in enumerate(text.splitlines(), 1):
        for rule, rx in CONFLICTS:
            if rx.search(line):
                found.add((rule, n))
        for email in EMAIL.findall(line):
            if not SAFE_EMAIL.fullmatch(email):
                found.add(("non_example_email", n))
    return sorted(found)


def audit(root=ROOT, head="HEAD"):
    if not re.fullmatch(r"(?:HEAD|[0-9a-f]{7,40})", head):
        raise Blocked("commit_required")
    full = git(root, "rev-parse", "--verify", head + "^{commit}").decode("ascii").strip()
    # A shallow checkout could hide a blob from a deleted earlier revision.
    if git(root, "rev-parse", "--is-shallow-repository").strip() != b"false":
        raise Blocked("shallow_history")
    commits = git(root, "rev-list", "--max-count=2001", full).decode("ascii").split()
    if not commits or len(commits) > 2000:
        raise Blocked("unsupported_history_size")
    findings, inspected = [], set()
    report_keys = set()
    for commit in commits:
        for record in git(root, "ls-tree", "-rz", commit).split(b"\x00"):
            if not record:
                continue
            meta, path_bytes = record.split(b"\t", 1)
            mode, kind, oid = meta.decode("ascii").split()
            path = path_bytes.decode("utf-8", errors="surrogateescape")
            # Refuse all nonregular entries, including symlinks and submodules.
            entry = (mode, oid, path)
            if entry in inspected:
                continue
            inspected.add(entry)
            tag = fingerprint(path)
            report_keys.add(tag)
            findings_for_blob = []
            if mode not in ("100644", "100755") or kind != "blob":
                findings_for_blob = [("non_regular_file", None)]
            elif not path_allowed(path):
                findings_for_blob = [("unapproved_path", None)]
            else:
                sz = int(git(root, "cat-file", "-s", oid))
                if sz > 2 * 1024 * 1024:
                    findings_for_blob = [("oversized_source", None)]
                else:
                    findings_for_blob = content_findings(git(root, "cat-file", "blob", oid))
            for reason, line in findings_for_blob:
                findings.append(dict(commit=commit[:12], path_hash=tag, line=line, reason=reason))
    return dict(head=full, mode="committed-history-only", commits=len(commits),
                paths=len(report_keys), blob_path_versions=len(inspected), findings=findings,
                status="BLOCK" if findings else "PASS",
                limitation="heuristic; manual review still required")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--head", default="HEAD", help="committed candidate SHA (default HEAD)")
    p.add_argument("--repo", type=Path, help="explicit CourseHub checkout; must be its Git root")
    args = p.parse_args(argv)
    try:
        root = ROOT if args.repo is None else args.repo.resolve(strict=True)
        if args.repo is not None:
            # A mistaken path under some unrelated Git root must not silently
            # expand inspection to that repository.
            actual = Path(git(root, "rev-parse", "--show-toplevel").decode("utf-8").strip()).resolve()
            if actual != root:
                raise Blocked("explicit_repository_root_required")
            names = set(git(root, "ls-tree", "-r", "--name-only", "HEAD").decode("utf-8").splitlines())
            if not {"app.py", "coursehub/extract.py",
                    "tools/offline-replay-1.0.0/MANIFEST.json"} <= names:
                raise Blocked("coursehub_checkout_required")
        result = audit(root, head=args.head)
    except Blocked as exc:
        print(json.dumps(dict(status="BLOCK", reason=str(exc))))
        return 2
    except (OSError, subprocess.TimeoutExpired, UnicodeError, ValueError):
        print(json.dumps(dict(status="BLOCK", reason="incomplete_history_audit")))
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return int(result["status"] != "PASS")


if __name__ == "__main__":
    raise SystemExit(main())
