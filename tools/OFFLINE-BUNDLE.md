# CourseHub offline review source bundle / 离线研发审查源代码包

This archive contains reviewed Python source, the immutable synthetic replay kit and its documentation; it is not a Windows installer, compiled Receiver.exe, production service, or an official GitHub Release. Nothing in it connects to a live course account or task database.

## Quick verification

Extract to a new directory and run from that directory with Python 3.11+ and the standard library:

```powershell
python -I -S -B -X utf8 tools/replay_cli.py selfcheck
python -I -S -B -X utf8 tools/replay_cli.py notice-audit
python -I -S -B -X utf8 tools/replay_cli.py revision-audit
python -I -S -B -X utf8 tools/replay_cli.py review-demo
python -I -S -B -X utf8 tools/replay_cli.py transaction-demo
python -I -S -B -X utf8 tools/replay_cli.py reminder-preview
```

Expected: 128 original checks and 24 sealed kit files; 43 notice and 25 revision checks; 12 evidence rows; 12 transaction scenarios. The transaction mode uses and removes its own temporary SQLite stores, not a user-selected database.
The [reminder preview](REMINDER-PREVIEW.md) adds six fictional phases (create, reschedule, redelivery, cancel, conflicting cursor and ambiguous original). It emits only stdout JSON with a VTODO preview, not a delivered reminder or an imported calendar.

`BUNDLE-MANIFEST.json` lists the committing SHA and SHA-256/byte length for every other archive member. Compare it with the supplied archive SHA before reuse. A release check requires an explicit full CourseHub Git checkout: `tools/replay_cli.py release-check --repo <trusted checkout>`. The extracted bundle is not itself a complete Git checkout. See [REPLAY.md](REPLAY.md) for mode details.

## Build from a full Git checkout

Run `python -B tools/build_review_bundle.py --out <new ZIP path>` in a complete trusted source checkout. The builder checks committed history and the original kit manifest first; then it includes only the explicit source/fixture list from the selected commit, never working-tree data. It refuses to overwrite an existing ZIP, checks CRC and each blob, and emits SHA-256. Manual source/context review is still required before sharing.
