"""Build a deterministic *source-only* offline review bundle from a sealed Git commit."""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import zipfile

ROOT = Path(__file__).resolve().parent.parent
precheck = runpy.run_path(str(ROOT / "tools" / "publication_check.py"))
KIT = "tools/offline-replay-1.0.0/"
FIXED = ("LICENSE", "tools/REPLAY.md", "tools/replay_cli.py", "tools/notice_audit.py",
         "tools/notice_audit_demo.py", "tools/revision_guard.py", "tools/revision_audit_demo.py",
         "tools/review_demo.py", "tools/preview_transaction.py", "tools/transaction_demo.py",
         "tools/reminder_preview.py", "tools/REMINDER-PREVIEW.md",
         "tools/publication_check.py", "tools/OFFLINE-BUNDLE.md")


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def package(out, *, head="HEAD"):
    out = Path(out).resolve()
    if out.suffix.lower() != ".zip" or out.exists() or not out.parent.is_dir():
        raise ValueError("new_zip_in_existing_directory_required")
    gate = precheck["audit"](ROOT, head=head)
    if gate["status"] != "PASS":
        raise ValueError("publication_check_blocked")
    commit = gate["head"]
    git = precheck["git"]
    manifest = json.loads(git(ROOT, "show", commit + ":" + KIT + "MANIFEST.json"))
    # The immutable release has its own authenticated file set; do not include
    # arbitrary directory additions, even when Git-tracked.
    actual = git(ROOT, "ls-tree", "-r", "--name-only", commit, "--", KIT).decode("utf-8").splitlines()
    expected_kit = {KIT + p for p in manifest["files"]} | {KIT + "MANIFEST.json"}
    if manifest["version"] != "1.0.0" or len(expected_kit) != 25 or set(actual) != expected_kit:
        raise ValueError("unexpected_v1_kit_contents")
    names = sorted(set(FIXED) | set(actual))
    if any(not precheck["path_allowed"](n) for n in names):
        raise ValueError("bundle_path_forbidden")
    entries = {name: git(ROOT, "show", commit + ":" + name) for name in names}
    for path, expected in manifest["files"].items():
        raw = entries[KIT + path]
        if len(raw) != expected["bytes"] or sha(raw) != expected["sha256"]:
            raise ValueError("v1_manifest_mismatch")
    seal = dict(kind="offline-review-source-bundle", commit=commit, live_runtime=False,
                files={name: dict(bytes=len(blob), sha256=sha(blob)) for name, blob in entries.items()},
                history=dict(commits=gate["commits"], paths=gate["paths"], findings=len(gate["findings"])))
    # Only caller-selected new destination, never changes the Git checkout.
    # Create a deterministic zip with fixed metadata; 'x' never overwrites.
    entries["BUNDLE-MANIFEST.json"] = (json.dumps(seal, ensure_ascii=False, sort_keys=True, indent=2)+"\n").encode("utf-8")
    with zipfile.ZipFile(out, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for name, raw in sorted(entries.items()):
            info = zipfile.ZipInfo(name, (2000, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            z.writestr(info, raw, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    with zipfile.ZipFile(out) as z:
        if z.testzip() is not None or sorted(z.namelist()) != sorted(entries) or any(
                sha(z.read(name)) != sha(raw) for name, raw in entries.items()):
            raise ValueError("bundle_verification_failed")
    return dict(kind=seal["kind"], commit=commit, archive=out.name, bytes=out.stat().st_size,
                sha256=sha(out.read_bytes()), entries=len(entries), crc="PASS", history=seal["history"])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--head", default="HEAD")
    args = ap.parse_args(argv)
    try:
        result = package(args.out, head=args.head)
    except (ValueError, OSError):
        print(json.dumps({"status": "BLOCK", "reason": "build_or_privacy_preflight_failed"}))
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
