"""Public CLI adapter for the versioned synthetic-only course-replay kit."""
import argparse
import subprocess
import sys
from pathlib import Path

KIT = Path(__file__).resolve().parent / "offline-replay-1.0.0"


def main(argv):
    cli = argparse.ArgumentParser(
        prog="app.py --offline-replay",
        description="Synthetic offline replay. No account, listener, notifications or task writes.",
    )
    cli.add_argument("mode", choices=("demo", "selfcheck", "notice-audit", "revision-audit"))
    args = cli.parse_args(argv)
    command = {
        "demo": [KIT / "shadow-0101" / "shadow.py", "--dry-run", "sim-demo.json"],
        "selfcheck": [KIT / "selfcheck.py"],
        "notice-audit": [KIT.parent / "notice_audit_demo.py"],
        "revision-audit": [KIT.parent / "revision_audit_demo.py"],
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
