"""Public CLI adapter for the versioned synthetic-only course-replay kit."""
import argparse
import subprocess
import sys
from pathlib import Path

KIT = Path(__file__).resolve().parent / "offline-replay-1.0.0"


def main(argv):
    cli = argparse.ArgumentParser(
        prog="replay_cli.py (also available via app.py --offline-replay in the public checkout)",
        description="Synthetic replay or explicit committed-source review. No live course task access.",
    )
    cli.add_argument("mode", choices=("demo", "selfcheck", "notice-audit", "revision-audit",
                                     "review-demo", "transaction-demo", "reminder-preview", "release-check"))
    cli.add_argument("--html", action="store_true", help="static HTML for review-demo only")
    cli.add_argument("--repo", help="explicitly chosen CourseHub Git checkout for release-check")
    cli.add_argument("--head", help="commit SHA for release-check (default HEAD)")
    args = cli.parse_args(argv)
    if args.html and args.mode != "review-demo":
        cli.error("--html is only available with review-demo")
    if (args.repo is not None or args.head is not None) and args.mode != "release-check":
        cli.error("--repo and --head are only available with release-check")
    if args.mode == "release-check" and not args.repo:
        cli.error("release-check requires an explicit CourseHub --repo")
    command = {
        "demo": [KIT / "shadow-0101" / "shadow.py", "--dry-run", "sim-demo.json"],
        "selfcheck": [KIT / "selfcheck.py"],
        "notice-audit": [KIT.parent / "notice_audit_demo.py"],
        "revision-audit": [KIT.parent / "revision_audit_demo.py"],
        "review-demo": [KIT.parent / "review_demo.py", *(["--html"] if args.html else [])],
        "transaction-demo": [KIT.parent / "transaction_demo.py"],
        "reminder-preview": [KIT.parent / "reminder_preview.py"],
        "release-check": [KIT.parent / "publication_check.py", "--repo", args.repo or "",
                          "--head", args.head or "HEAD"],
    }[args.mode]
    # The upstream kit has its own import namespaces. Never import it in the live service.
    # Keep the user's Python mutations, user site, .pth files and bytecode out of the worker.
    return subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-X", "utf8", *command],
        stdin=subprocess.DEVNULL,
        cwd=KIT,
        check=False,
    ).returncode


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
