"""Fictional-only temporary SQLite confirmation, compensation and crash checks."""
import json
from pathlib import Path
import runpy
import sqlite3
import sys
import tempfile

HERE = Path(__file__).resolve().parent
tx = runpy.run_path(str(HERE / "preview_transaction.py"))
review = runpy.run_path(str(HERE / "review_demo.py"))
Store, Refusal, Failure = (tx[k] for k in ("Store", "Refusal", "InjectedFailure"))
ROOT_A = "sim-course-a/sim-qq/sim-room-a/sim-m1"
ROOT_B = "sim-course-b/sim-qq/sim-room-a/sim-m1"


def fixtures():
    pages = review["sample_pages"]()
    result = review["simulate"](pages)
    baseline = [r for r in result["rows"] if r["batch"] == "baseline"]
    revision = next(r for r in result["rows"] if r["evidence"]["id"] == "sim-m2")
    cancellation = next(r for r in result["rows"] if r["evidence"]["id"] == "sim-m3")
    rejected = next(r for r in result["rows"] if r["evidence"]["id"] == "sim-m5")
    competitor = dict(revision["evidence"], id="sim-m10", body="截止改为1月5日18:00。")
    rival = review["simulate"]([pages[0], ("alternative", [competitor])])["rows"][-1]
    return baseline, revision, cancellation, rejected, rival


def blocked(fn, reason, db, cls=Refusal):
    snapshot = db.snapshot()
    try:
        fn()
    except cls as exc:
        if cls is Refusal:
            assert str(exc) == reason
        elif cls is sqlite3.OperationalError:
            assert "locked" in str(exc).lower()
        else:
            assert str(exc) == reason
    else:
        raise AssertionError("expected refusal: " + reason)
    assert not db.db.in_transaction
    assert db.snapshot() == snapshot


def run_demo():
    base, change, cancel, bad, rival = fixtures()
    cases = []

    def record(name, fn):
        with tempfile.TemporaryDirectory(prefix="coursehub-tx-sim-") as tmp:
            path = Path(tmp) / "simulation.sqlite"
            with Store(path, create=True) as s:
                s.seed(base)
                details = fn(s, path)
                cases.append(dict(case=name, passed=True, detail=details))

    def normal(s, path):
        p = s.prepare(change)
        blocked(lambda: s.apply(p["token"]), "explicit_confirmation_required", s)
        result = s.apply(p["token"], confirm=True)
        assert result["status"] == "applied"
        saved = s.snapshot()
        with Store(path) as reopened:
            assert reopened.apply(p["token"], confirm=True)["status"] == "idempotent"
            assert reopened.snapshot() == saved
            trail = reopened.verify_state()
        assert s.task(ROOT_A)["revision"] == 2 and s.task(ROOT_B)["revision"] == 1
        return dict(preview=p, receipt=result["receipt"], audit=trail)

    def failure_at(point):
        def go(s, _):
            p = s.prepare(change)
            blocked(lambda: s.apply(p["token"], confirm=True, fault=point), point, s, Failure)
            assert s.apply(p["token"], confirm=True)["status"] == "applied"
            assert len(s.verify_state()) == 3
            return "identical snapshot after injected failure; safe retry, one receipt"
        return go

    def stale(s, path):
        p, rival_plan = s.prepare(change), s.prepare(rival)
        with Store(path) as writer:
            writer.apply(rival_plan["token"], confirm=True)
        blocked(lambda: s.apply(p["token"], confirm=True), "stale_preview", s)
        assert s.task(ROOT_A)["value"]["deadline"] == rival["after"]["deadline"]
        assert len(s.verify_state()) == 3
        return "other confirmed edit wins; previously viewed revision refused"

    def locked(s, path):
        p = s.prepare(change)
        with Store(path) as writer:
            writer.db.execute("BEGIN IMMEDIATE")
            try:
                blocked(lambda: s.apply(p["token"], confirm=True), "locked", s, sqlite3.OperationalError)
            finally:
                writer.db.execute("ROLLBACK")
        assert s.apply(p["token"], confirm=True)["status"] == "applied"
        return "competing write lock causes refusal with no partial changes; retry works"

    def undo(s, _):
        p = s.prepare(change)
        other = s.prepare(rival)
        s.apply(p["token"], confirm=True)
        blocked(lambda: s.undo(p["token"]), "explicit_confirmation_required", s)
        assert s.undo(p["token"], confirm=True)["status"] == "undone"
        saved = s.snapshot()
        assert s.undo(p["token"], confirm=True)["status"] == "idempotent"
        assert s.apply(p["token"], confirm=True)["undone"]
        assert s.snapshot() == saved
        assert s.task(ROOT_A) == {"revision": 3, "value": change["before"]}
        blocked(lambda: s.apply(other["token"], confirm=True), "stale_preview", s)
        return dict(restored=s.task(ROOT_A), audit=s.verify_state())

    def undo_failure(s, _):
        p = s.prepare(change)
        s.apply(p["token"], confirm=True)
        blocked(lambda: s.undo(p["token"], confirm=True, fault="after_audit"), "after_audit", s, Failure)
        assert s.event(p["fact"]["event"])["active"] == 1
        assert s.undo(p["token"], confirm=True)["status"] == "undone"
        assert len(s.verify_state()) == 4
        return "undo crash has no stale tombstone or half audit"

    def late_undo(s, _):
        p = s.prepare(change)
        blocked(lambda: s.prepare(cancel), "referenced_fact_not_active", s)
        s.apply(p["token"], confirm=True)
        c = s.prepare(cancel)
        s.apply(c["token"], confirm=True)
        blocked(lambda: s.undo(p["token"], confirm=True), "stale_undo", s)
        assert s.task(ROOT_A)["value"]["status"] == "cancelled"
        assert s.task(ROOT_B)["value"]["status"] == "open"
        return "cannot roll back an earlier edit across a later cancellation"

    def untrusted(s, _):
        blocked(lambda: s.prepare(bad), "review_not_candidate", s)
        bogus = dict(change, evidence=dict(change["evidence"], verified_source=False))
        blocked(lambda: s.prepare(bogus), "source_not_verified", s)
        bogus = dict(change, authored_at=change["before"]["deadline"])
        blocked(lambda: s.prepare(bogus), "conflicting_authored_time", s)
        return "non-candidate, unverified source or changed authored time cannot create a token"

    def edited_token(s, _):
        p = s.prepare(change)
        tampered = dict(p)
        tampered.pop("token")
        tampered["expected_revision"] = 999
        s.db.execute("UPDATE previews SET plan=? WHERE token=?", (tx["pack"](tampered), p["token"]))
        blocked(lambda: s.apply(p["token"], confirm=True), "preview_digest_mismatch", s)
        return "saved preview changed; original confirmation token rejected"

    def audit_corruption(s, _):
        p = s.prepare(change)
        s.db.execute("UPDATE audit SET hash=? WHERE seq=1", ("f"*64,))
        blocked(lambda: s.apply(p["token"], confirm=True), "audit_chain_mismatch", s)
        return "audit corruption blocks confirmation"

    def state_drift(s, _):
        p = s.prepare(change)
        s.db.execute("UPDATE tasks SET revision=revision+1 WHERE id=?", (ROOT_A,))
        blocked(lambda: s.apply(p["token"], confirm=True), "projection_audit_mismatch", s)
        return "out-of-ledger update blocks confirmation"

    for name, case in (
        ("explicit-confirm-and-reopen-idempotency", normal),
        ("rollback-after-task", failure_at("after_task")),
        ("rollback-after-audit", failure_at("after_audit")),
        ("stale-preview-competing-confirmation", stale),
        ("competing-immediate-write-lock", locked),
        ("undo-idempotent-and-aba-revision", undo),
        ("rollback-failed-undo", undo_failure),
        ("cannot-undo-through-later-cancel", late_undo),
        ("missing-source-trust", untrusted),
        ("tampered-preview-token", edited_token),
        ("audit-tamper-refuses-confirmation", audit_corruption),
        ("projection-drift-refuses-confirmation", state_drift),
    ):
        record(name, case)
    return dict(mode="transaction-demo", simulation_only=True, live_write_supported=False,
                tests=len(cases), passed=sum(c["passed"] for c in cases), cases=cases)


def main(argv=None):
    if (sys.argv[1:] if argv is None else argv):
        print("transaction-demo only accepts the bundled synthetic fixture", file=sys.stderr)
        return 2
    def offline(action, arguments):
        if action.startswith(("socket.", "subprocess.", "os.exec", "os.spawn", "os.system", "os.startfile")):
            raise RuntimeError("offline_only")
    sys.addaudithook(offline)
    result = run_demo()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
