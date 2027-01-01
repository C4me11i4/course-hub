"""In-memory repeat/change/cancel audit at the same v1 projection boundary as demo."""
import json
import runpy
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
gate_pages = runpy.run_path(str(HERE / "revision_guard.py"))["gate_pages"]
sys.path.insert(0, str(HERE / "offline-replay-1.0.0" / "shadow-0101"))
import shadow
import exchange as ex
import samples as sm

BASE = "2027-01-01 22:00"
EXT = "2027-01-03 22:00"
A, B = "sim-g1/sim-a/sim-m1", "sim-g2/sim-a/sim-m1"
SAME = "2026-12-31T23:58:55+08:00"
NEXT = "2027-01-01T00:02:02+08:00"


def cancel(uid, target, at=NEXT, **other):
    return sm.msg(uid, text="作业取消。", target=target, at=at, **other)


def parsed_item(row):
    if not row["target"] and "作业请" in row["text"]:
        return ex.TEXT.fullmatch(row["text"])[1]
    return None


def evaluate(doc, *, guarded):
    _, pages = ex.parse(ex.pack(doc).encode("utf-8"))
    before = ex.pack(pages)
    if guarded:
        checked, gate = gate_pages(pages, parsed_item)
    else:
        checked, gate = pages, []
    if ex.pack(pages) != before:
        raise AssertionError("modified input")
    batches = ex.preflight(checked)
    reference = shadow.reference(batches)
    # Exercise incremental SQLite projection, not just the pure event reducer.
    with shadow.Memory() as db:
        for batch, expected in zip(batches, reference):
            db.append(batch.token, batch.events)
            values, decisions, _, _ = shadow.verify_projection(db, expected)
            db.save()
        if db._dirty() or shadow.audit_prefix(db, batches) != len(batches):
            raise AssertionError("incomplete memory replay")
    projection = {"/".join(k): [v["status"], v["deadline"]] for k, v in values.items()}
    return projection, gate, decisions


def build_cases():
    m, late, doc = sm.msg, sm.delay, sm.document
    original = m(1)
    different = m(2, at=SAME)
    correction = late(3)
    another_room = m(1, room="sim-g2")
    baseline = {A: ["open", BASE]}
    larger = {A: ["open", EXT]}
    closed = {A: ["cancelled", BASE]}
    amended_closed = {A: ["cancelled", EXT]}
    # name, input, expected task projection, required gate decisions
    return [
        ("stable-id-redelivery", doc([original], [dict(original, channel="backfill")]),
         baseline, [("sim-m1", "exact_redelivery")]),
        ("wrong-alias-cancellation", doc([original], [different], [cancel(3, 2)]),
         baseline, [("sim-m2", "review:unlinked_same_assignment"), ("sim-m3", "review:target_requires_review")]),
        ("same-text-different-minute", doc([original], [m(2, at=sm.CHANGE)]),
         baseline, [("sim-m2", "review:unlinked_same_assignment")]),
        ("copy-target-arrives-late", doc([original], [cancel(3, 2)], [different]),
         baseline, [("sim-m3", "review:target_requires_review")]),
        ("scoped-same-id", doc([original, another_room], [late(2, room="sim-g2")]),
         {A: ["open", BASE], B: ["open", EXT]}, []),
        ("course-item-conflict", doc([original], [late(2, lab=5)]), baseline, []),
        ("other-author-cannot-cancel", doc([original], [cancel(2, 1, actor="sim-t2")]), baseline, []),
        ("legitimate-linked-edit", doc([original], [correction], [dict(correction, channel="backfill")]),
         larger, [("sim-m3", "exact_redelivery")]),
        ("linked-edit-and-cancel", doc([original], [correction], [cancel(4, 3)]), amended_closed, []),
        ("new-revision-new-deadline", doc([original], [correction],
            [m(4, text="截止改为1月5日22:00。", target=3, at=NEXT)]),
         {A: ["open", "2027-01-05 22:00"]}, []),
        ("same-time-competing-edits", doc([original], [correction,
            m(4, text="截止改为1月5日22:00。", target=1, at=sm.CHANGE)]), baseline, []),
        ("different-assignment-survives", doc([original], [different, m(7,lab=5)]),
         {A: ["open", BASE], "sim-g1/sim-a/sim-m7": ["open", BASE]},
         [("sim-m2", "review:unlinked_same_assignment")]),
        ("out-of-order-edit-and-cancel", doc([original], [cancel(4, 3)], [correction]), amended_closed, []),
        ("cancel-redelivery", doc([original], [cancel(2, 1)], [cancel(2, 1, channel="backfill")]),
         closed, [("sim-m2", "exact_redelivery")]),
        ("cannot-reopen-cancelled", doc([original], [cancel(2, 1, at=sm.CHANGE)], [late(3, target=2, at=sm.LATER)]),
         closed, []),
        ("same-id-new-text", doc([original], [m(1, text="作业请明晚18:00前提交。")], [cancel(2,1)]),
         baseline, [("sim-m1", "review:id_content_conflict"), ("sim-m2", "review:target_requires_review")]),
        ("same-id-new-seconds", doc([original], [m(1, at=SAME)], [cancel(2,1)]),
         baseline, [("sim-m1", "review:id_content_conflict")]),
        ("chain-of-ambiguous-reference", doc([original], [cancel(4,3,at=sm.LATER)], [late(3,target=2)], [different]),
         baseline, [("sim-m3", "review:target_requires_review"), ("sim-m4", "review:target_requires_review")]),
        ("cross-source-no-proof", doc([original], [m(2, source="sim-b")], [cancel(3,2,source="sim-b")]),
         baseline, [("sim-m2", "review:unlinked_same_assignment"), ("sim-m3", "review:target_requires_review")]),
        ("two-new-no-winner", doc([], [original,different], [cancel(3,2)]), {},
         [("sim-m1", "review:unlinked_same_assignment"), ("sim-m2", "review:unlinked_same_assignment")]),
        ("two-new-reversed", doc([], [different,original], [cancel(3,2)]), {},
         [("sim-m1", "review:unlinked_same_assignment"), ("sim-m2", "review:unlinked_same_assignment")]),
        ("duplicate-edit-id-ambiguous", doc([original], [correction,late(4,at=NEXT)], [cancel(5,4,at=sm.LATER)]),
         baseline, [("sim-m3", "review:unlinked_repeat_revision"), ("sim-m5", "review:target_requires_review")]),
        ("unaffected-peer-with-collision", doc([original,another_room], [m(1,at=SAME), late(2,room="sim-g2")]),
         {A: ["open", BASE], B: ["open", EXT]}, [("sim-m1", "review:id_content_conflict")]),
        ("no-copy-wrong-scope", doc([original], [cancel(2,1,room="sim-g2")]), baseline, []),
        ("unknown-reference", doc([original], [late(3,target=99)]), baseline, []),
    ]


def main():
    sys.addaudithook(shadow.offline)
    cases = []
    for name, doc, expected, needed in build_cases():
        state, actions, _ = evaluate(doc, guarded=True)
        evidence = {(row["id"], row["gate"]) for row in actions}
        cases.append(dict(case=name, passed=(state == expected and set(needed) <= evidence),
                          tasks=state, held=sum(x["gate"].startswith("review:") for x in actions),
                          redeliveries=sum(x["gate"] == "exact_redelivery" for x in actions)))
    keydoc = next(doc for n,doc,_,_ in build_cases() if n == "wrong-alias-cancellation")
    previous, _, _ = evaluate(keydoc, guarded=False)
    sample = next(r for r in cases if r["case"]=="wrong-alias-cancellation")
    result = dict(mode="revision-audit", simulation_only=True, tests=len(cases),
                  passed=sum(x["passed"] for x in cases),
                  comparison={"legacy": previous, "guarded": sample["tasks"]}, cases=cases)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(result["passed"] != result["tests"])


if __name__ == "__main__":
    raise SystemExit(main())
