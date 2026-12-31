#!/usr/bin/env python3
"""Run the existing extraction and monitor tests on a small synthetic local copy."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

# Explicit source and test files only: no live database, account cache, downloads, or receiver binary.
FILES=("app.py","coursehub/__init__.py","coursehub/core.py","coursehub/delivery.py",
       "coursehub/extract.py","coursehub/library.py","coursehub/monitor.py","coursehub/qqcache.py",
       "coursehub/runtime.py","coursehub/school.py","coursehub/teams.py","coursehub/updates.py",
       "tests/__init__.py","tests/test_extract.py","tests/test_monitor.py",
       "ui/app.js","ui/index.html","ui/style.css")
def smoke(root):
    root=Path(root).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="course-hub-smoke-") as td:
        base=Path(td); run=base/"source"; run.mkdir()
        home=base/"home"; home.mkdir()
        for name in ("Downloads","AppData/Local","AppData/Roaming","Temp"):
            (home/name).mkdir(parents=True,exist_ok=True)
        for name in FILES:
            source=root/name
            # Never follow source symlinks out of the selected trusted checkout.
            if source.is_symlink() or not source.is_file() or not source.resolve().is_relative_to(root):
                raise ValueError("Missing or out-of-scope source: "+name)
            if source.stat().st_size>2*1024*1024:
                raise ValueError("Unexpected large source: "+name)
            target=run/name; target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(source,target)
        env=os.environ.copy()
        for key in ("COURSEHUB_TEST_INDEX","PYTHONHOME","PYTHONPATH"):
            env.pop(key,None)
        env.update(HOME=str(home),USERPROFILE=str(home),LOCALAPPDATA=str(home/"AppData/Local"),
                   APPDATA=str(home/"AppData/Roaming"),TEMP=str(home/"Temp"),TMP=str(home/"Temp"))
        # Tests use Runtime(..., False), temporary SQLite and loopback HTTP. Do not inspect real QQ process state.
        code=("import unittest; from unittest.mock import patch; "
              "with_patch=patch('coursehub.runtime.qq_state',return_value='synthetic'); with_patch.start(); "
              "suite=unittest.defaultTestLoader.loadTestsFromNames(['tests.test_extract','tests.test_monitor']); "
              "result=unittest.TextTestRunner(verbosity=2).run(suite); "
              "with_patch.stop(); raise SystemExit(0 if result.wasSuccessful() else 1)")
        return subprocess.run([sys.executable,"-B","-X","utf8","-c",code],cwd=run,env=env,timeout=90).returncode

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo-root",type=Path,default=Path(__file__).resolve().parent.parent)
    args=p.parse_args()
    try:
        sys.exit(smoke(args.repo_root))
    except (ValueError,OSError,subprocess.TimeoutExpired) as exc:
        print("Smoke test blocked:",type(exc).__name__,file=sys.stderr)
        sys.exit(2)
