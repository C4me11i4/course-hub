"""Dry-run deadline reminder projection from the existing verified synthetic ledger.

No scheduler, external calendar, filesystem output or delivery acknowledgement.
"""
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import runpy
import sys

HERE = Path(__file__).resolve().parent
tx = runpy.run_path(str(HERE / "preview_transaction.py"))
review = runpy.run_path(str(HERE / "review_demo.py"))
demo = runpy.run_path(str(HERE / "transaction_demo.py"))
POLICY = "coursehub-reminder-preview-v1"
BJT = timezone(timedelta(hours=8))
UTC = timezone.utc
SIM, ZERO = tx["SIM"], tx["ZERO"]
Refusal = tx["Refusal"]
need = tx["require"]


def instant(value):
    # Prior notice gate returns exact resolved times with a known offset.
    result = review["notice"]["_instant"](value)
    need(result is not None, "explicit_precise_timezone_required")
    return result


def snapshot(trail):
    return {r["root"]: dict(revision=r["revision"], value=r["after"]) for r in trail}


def cursor(trail, lead, as_of):
    return dict(policy=POLICY, lead_minutes=lead, entries=len(trail),
                chain_hash=trail[-1]["hash"] if trail else ZERO,
                reviewed_as_of=as_of.isoformat(timespec="seconds"))


def uid(root):
    need(isinstance(root, str) and len(root.split("/")) == 4 and
         all(SIM.fullmatch(p) for p in root.split("/")), "non_synthetic_root")
    return hashlib.sha256((POLICY + ":" + root).encode("ascii")).hexdigest() + "@calendar.example"


def hold_roots(store, state, diagnostics):
    need(diagnostics.get("simulation_only") is True and diagnostics.get("write_supported") is False,
         "synthetic_review_required")
    holds, queue, duplicate = set(), [], 0
    for r in diagnostics["rows"]:
        if r["status"] == "unchanged":
            duplicate += 1
            continue
        if r["status"] != "review":
            continue
        e = r["evidence"]
        queue.append(dict(id=e.get("id") if SIM.fullmatch(str(e.get("id"))) else None,
                          reason=r["reason"]))
        # Only authenticated same-course/source/room/owner/item disputes can hold
        # an existing root. A foreign sender cannot suppress an unrelated deadline.
        fields = ("course", "source", "room", "author", "item")
        if (e.get("verified_source") is not True or
                not all(isinstance(e.get(k), str) and SIM.fullmatch(e[k]) for k in fields)):
            continue
        ns = "/".join(e[k] for k in fields[:3])
        for key in ("id", "target"):
            native = e.get(key)
            fact = store.event(ns + "/" + native) if isinstance(native, str) and SIM.fullmatch(native) else None
            if (fact and fact["root"] in state and fact["author"] == e["author"] and
                    fact["item"] == e["item"]):
                holds.add(fact["root"])
        # A differently identified original announcing the same assignment
        # cannot be silently treated as a new reminder or an exact redelivery.
        if r["reason"] in ("review:unlinked_same_assignment", "link:catalog_conflict"):
            for root, current in state.items():
                fact = store.event(root)
                if (root.startswith(ns + "/") and fact and fact["author"] == e["author"] and
                        current["value"]["item"] == e["item"]):
                    holds.add(root)
    return holds, queue, duplicate


def utc_stamp(dt):
    return dt.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def fold(line):
    # All output fields are ASCII validated fixture identifiers and timestamps.
    return "\r\n ".join([line[:75]] + [line[i:i + 74] for i in range(75, len(line), 74)])


def icalendar(actions, now):
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//CourseHub//Synthetic Review//EN",
             "CALSCALE:GREGORIAN"]
    for a in actions:
        if a["action"] not in ("add", "reschedule", "cancel", "restore"):
            continue
        lines.extend(["BEGIN:VTODO", "UID:" + a["uid"], "SEQUENCE:" + str(a["sequence"]),
                      "DTSTAMP:" + utc_stamp(now), "SUMMARY:" + a["course"] + " / " + a["item"],
                      "DUE:" + utc_stamp(instant(a["due"])),
                      "STATUS:" + ("CANCELLED" if a["action"] == "cancel" else "NEEDS-ACTION"),
                      "END:VTODO"])
    lines.append("END:VCALENDAR")
    return "\r\n".join(fold(s) for s in lines) + "\r\n"


def preview(store, diagnostics, *, as_of, previous=None, lead_minutes=60):
    blank = dict(mode="reminder-preview", simulation_only=True, delivery_supported=False,
                 calendar_write_supported=False, reminder_sent=False)
    try:
        need(type(lead_minutes) is int and 0 <= lead_minutes <= 10080, "invalid_explicit_lead")
        now = instant(as_of)
        trail = store.verify_state()
        for r in trail:
            if r.get("received_at") is not None:
                need(instant(r["received_at"]) <= now, "future_ledger_fact")
        if previous is None:
            prefix = []
            before_time = None
        else:
            need(type(previous) is dict and type(previous.get("entries")) is int and
                 0 <= previous["entries"] <= len(trail), "invalid_review_cursor")
            prefix = trail[:previous["entries"]]
            before_time = instant(previous.get("reviewed_as_of"))
            need(before_time <= now and previous == cursor(prefix, lead_minutes, before_time),
                 "stale_or_conflicting_review_cursor")
            need(all(r.get("received_at") is None or instant(r["received_at"]) <= before_time
                     for r in prefix), "cursor_predates_ledger_fact")
        prior, current = snapshot(prefix), snapshot(trail)
        need(set(prior) <= set(current), "ledger_root_disappeared")
        held, queue, duplicate = hold_roots(store, current, diagnostics)
        operations = []
        for root, row in sorted(current.items()):
            value = row["value"]
            old = prior.get(root)
            item = value["item"]
            need(isinstance(item, str) and SIM.fullmatch(item), "invalid_fixture_item")
            due = instant(value["deadline"])
            old_value = old["value"] if old else None
            old_due = instant(old_value["deadline"]) if old_value else None
            # A cancellation is a tombstone only for a previously reviewed,
            # open identity. A never-reviewed cancelled assignment creates nothing.
            if root in held:
                action = "conflict"
            elif value["status"] == "cancelled":
                if old_value and old_value["status"] == "open" and old_due <= before_time:
                    # A cursor reviewing an elapsed deadline is not evidence that
                    # a calendar ever had the item; don't emit an ambiguous tombstone.
                    action = "conflict"
                    held.add(root)
                    queue.append(dict(id=None, reason="prior_calendar_state_not_proven"))
                else:
                    action = "cancel" if old_value and old_value["status"] == "open" else "unchanged"
            elif due <= now:
                if old_value and old_value["status"] == "open" and old_due > now:
                    action = "conflict"
                    held.add(root)
                    queue.append(dict(id=None, reason="changed_to_elapsed_deadline_needs_reconciliation"))
                else:
                    action = "past_no_reminder"
            elif not old:
                action = "add"
            elif old_value["status"] == "cancelled":
                action = "restore"
            elif due != old_due:
                action = "reschedule"
            else:
                action = "unchanged"
            remind = due - timedelta(minutes=lead_minutes)
            operation = dict(root=root, uid=uid(root), sequence=row["revision"] - 1,
                             course=root.split("/")[0], item=item,
                             action=action, due=due.isoformat(timespec="seconds"),
                             due_utc=due.astimezone(UTC).isoformat(timespec="seconds"),
                             old_due=old_due.isoformat(timespec="seconds") if old_due else None,
                             reminder_at=(remind.isoformat(timespec="seconds")
                                          if action in ("add", "restore", "reschedule") and remind > now else None),
                             reminder_status=("planned_only" if action in ("add", "restore", "reschedule")
                                              and remind > now else
                                              "lead_elapsed" if action in ("add", "restore", "reschedule")
                                              else "no_new_reminder"))
            operations.append(operation)
        # Do not advance one global cursor across an unresolved root or provide
        # a partial calendar delta that could be mistaken for a complete view.
        blocked = bool(held)
        return dict(blank, status="REVIEW_CONFLICT" if blocked else "REVIEW",
                    as_of=now.isoformat(timespec="seconds"), operations=operations,
                    review_queue=queue, exact_redelivery_count=duplicate,
                    next_preview_cursor=None if blocked else cursor(trail, lead_minutes, now),
                    icalendar_preview=None if blocked else icalendar(operations, now))
    except (Refusal, KeyError, TypeError, ValueError, OverflowError) as exc:
        return dict(blank, status="BLOCK", reason=str(exc), operations=[],
                    next_preview_cursor=None, icalendar_preview=None)


def run_demo():
    pages = review["sample_pages"]()
    base, change, cancel, _, rival = demo["fixtures"]()
    example = pages[0][1][1]
    explicit_gaps = [
        dict(example, id="sim-m11", item="sim-unknown-zone", received_at="2027-01-02T08:00:00"),
        dict(example, id="sim-m12", item="sim-date-only", body="1月5日截止"),
        dict(example, id="sim-m13", item="sim-class", body="明天18:00上课"),
    ]
    full = review["simulate"]([*pages, ("explicit-gaps", explicit_gaps)])
    baseline = review["simulate"](pages[:1])
    with tx["Store"](":memory:", create=True) as store:
        store.seed(base)
        initial = preview(store, baseline, as_of="2027-01-02T08:30:00+08:00")
        store.apply(store.prepare(change)["token"], confirm=True)
        changed = preview(store, review["simulate"]([pages[0], pages[1], pages[3]]),
                          as_of="2027-01-02T09:00:00+08:00", previous=initial["next_preview_cursor"])
        again = preview(store, review["simulate"]([pages[0], pages[1], pages[3]]),
                        as_of="2027-01-02T09:05:00+08:00", previous=changed["next_preview_cursor"])
        store.apply(store.prepare(cancel)["token"], confirm=True)
        final = preview(store, full, as_of="2027-01-03T09:00:00+08:00",
                        previous=again["next_preview_cursor"])
        # Same prefix length, different confirmed change: stale cursor must block.
        with tx["Store"](":memory:", create=True) as alternative:
            alternative.seed(base)
            alternative.apply(alternative.prepare(rival)["token"], confirm=True)
            conflict = preview(alternative, baseline, as_of="2027-01-03T09:00:00+08:00",
                               previous=changed["next_preview_cursor"])
        # Explicit unresolved competing original with a different native ID.
        ambiguous = dict(pages[0][1][0], id="sim-extra")
        doubts = review["simulate"]([pages[0], ("ambiguous", [ambiguous])])
        held = preview(store, doubts, as_of="2027-01-03T09:00:00+08:00",
                       previous=again["next_preview_cursor"])
    return dict(mode="reminder-preview", synthetic_only=True, phases=dict(
        initial=initial, reschedule=changed, redelivery=again, cancel=final,
        stale_cursor=conflict, ambiguous=held))


def main():
    if len(sys.argv) != 1:
        print("reminder-preview accepts only bundled fictional data", file=sys.stderr)
        return 2
    def offline(event, args):
        if event.startswith(("socket.", "subprocess.", "os.exec", "os.spawn", "os.system", "os.startfile")):
            raise RuntimeError("offline_only")
    sys.addaudithook(offline)
    print(json.dumps(run_demo(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
