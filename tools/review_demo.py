"""Fixed synthetic-only end-to-end evidence preview. No receiver, database or write mode."""
import argparse
from collections import defaultdict
from html import escape
import json
from pathlib import Path
import re
import runpy
import sys

HERE = Path(__file__).resolve().parent
KIT = HERE / "offline-replay-1.0.0"
notice = runpy.run_path(str(HERE / "notice_audit.py"))
gate_pages = runpy.run_path(str(HERE / "revision_guard.py"))["gate_pages"]
calendar = runpy.run_path(str(KIT / "timecheck-0101" / "deadline_guard.py"))["check"]
sys.path.insert(0, str(KIT / "event-link-0101"))
from event_link import Event, resolve

TOKEN = re.compile(r"sim-[a-z0-9-]{1,32}")
ALLOWED_KINDS = {"original", "change", "cancel"}


def _token(value):
    return isinstance(value, str) and TOKEN.fullmatch(value) is not None


def _key(row):
    if all(_token(row.get(k)) for k in ("course", "source", "room", "id")):
        return row["course"], row["source"] + "/" + row["room"], row["id"]
    return None


def _normalize(row):
    key = _key(row)
    if key is None or not all(_token(row.get(k)) for k in ("author", "item")):
        return None, "missing_native_identity"
    if row.get("verified_source") is not True:
        return None, "source_unverified"
    seen = notice["_instant"](row.get("received_at"))
    if seen is None:
        return None, "invalid_received_at"
    if row.get("forwarded") is True:
        sent = notice["_instant"](row.get("original_sent_at"))
        if sent is None or sent > seen:
            return None, "missing_or_invalid_original_time"
    elif row.get("forwarded") is False and row.get("original_sent_at") is None:
        sent = seen
    else:
        return None, "ambiguous_forward_provenance"
    if row.get("kind") not in ALLOWED_KINDS:
        return None, "unknown_action"
    if (row["kind"] == "original" and row.get("target") != "") or (
            row["kind"] != "original" and not _token(row.get("target"))):
        return None, "explicit_target_required"
    body = row.get("body")
    if not isinstance(body, str) or not body.strip() or len(body) > 500:
        return None, "invalid_body"
    # Transport observations can repeat. Stable source ID, item, body and exact
    # authored clock must agree. Do not treat a look-alike as a native ID.
    authored = sent.isoformat(timespec="seconds")
    fingerprint = json.dumps([row["item"], row["kind"], body], ensure_ascii=False)
    return dict(room=key[0], source=key[1], id=key[2], at=authored,
                actor=row["author"], text=fingerprint, target=row["target"],
                item=row["item"], kind=row["kind"], raw=row), None


def simulate(pages):
    """Review a fixed, fictional normalized platform stream. All changes are proposals."""
    if not pages or pages[0][0] != "baseline":
        raise ValueError("curated_baseline_required")
    rows, checked = [], []
    invalid = set()
    for batch, page in pages:
        prepared = []
        for source in page:
            source = dict(source)
            candidate, reason = _normalize(source)
            index = len(rows)
            rows.append(dict(batch=batch, evidence=source, authored_at=None,
                             status="review", reason=reason, before=None, after=None))
            if candidate is None:
                if batch == "baseline":
                    raise ValueError("invalid_demo_baseline")
                key = _key(source)
                if key is not None:
                    invalid.add(key)
            else:
                candidate["index"] = index
                rows[index]["authored_at"] = candidate["at"]
                prepared.append(candidate)
        checked.append((batch, prepared))
    # An invalid receipt with a known conflicting identity also quarantines all
    # its descendants; filtering it out alone would erase crucial uncertainty.
    changed = True
    while changed:
        changed = False
        for batch, page in checked:
            for r in page:
                key = (r["room"], r["source"], r["id"])
                target = (r["room"], r["source"], r["target"])
                if target in invalid and key not in invalid:
                    invalid.add(key)
                    changed = True
    clean = []
    for batch, page in checked:
        safe = []
        for r in page:
            if (r["room"], r["source"], r["id"]) in invalid and batch != "baseline":
                rows[r["index"]]["reason"] = "identity_or_target_incomplete"
            else:
                safe.append(r)
        clean.append((batch, safe))
    accepted, gates = gate_pages(clean, lambda r: r["item"] if r["kind"] == "original" else None)
    for r, verdict in zip((r for _, page in clean for r in page), gates):
        g = verdict["gate"]
        rows[r["index"]].update(status="unchanged" if g == "exact_redelivery" else "review", reason=g)
    scopes = defaultdict(list)
    events = {}
    for _, page in accepted:
        for r in page:
            ev = Event(r["room"], r["source"], r["actor"], r["id"], r["at"],
                       "original" if r["kind"] == "original" else "correction",
                       r["item"], r["target"], data=r["kind"])
            scopes[ev.scope].append(ev)
            events[(ev.scope, *ev.key)] = r
    state = {}
    successful = set()
    for scope, group in scopes.items():
        decisions = resolve(group)
        for ev in sorted(group, key=lambda e: (e.at, e.origin, e.uid)):
            entry = rows[events[(scope, *ev.key)]["index"]]
            source = entry["evidence"]
            d = decisions[ev.key]
            if d.state not in ("original", "applied"):
                entry["reason"] = "link:" + d.reason
                continue
            root = (scope, ev.origin, d.root)
            entry["root_key"] = "/".join(root)
            entry["link_reason"] = d.reason
            prior = state.get(root)
            entry["before"] = dict(prior) if prior else None
            if ev.kind == "correction":
                prev = (scope, ev.origin, d.previous)
                parent = (scope, ev.origin, d.parent)
                if prior is None or prev not in successful or parent not in successful:
                    entry["reason"] = "previous_not_accepted"
                    continue
                if prior["status"] == "cancelled":
                    entry["reason"] = "already_cancelled"
                    continue
            if ev.data == "cancel":
                if source["body"] != "作业取消。":
                    entry["reason"] = "not_explicit_cancellation"
                    continue
                proposal = dict(prior, status="cancelled")
                explanation = "verified_explicit_cancel"
            else:
                # On a linked revision pass only this root's previous candidate
                # deadline to the immutable calendar evaluator.
                def evaluate(text, at):
                    return calendar(text, at, previous=prior["deadline"] if prior else None)
                audited = notice["audit_notice"](
                    source["body"], source["received_at"], forwarded=source["forwarded"],
                    original_sent_at=source["original_sent_at"], calendar=evaluate)
                entry["timing"] = audited
                if audited["status"] != "candidate":
                    entry["reason"] = "time:" + audited["reason"]
                    continue
                proposal = dict(status="open", deadline=audited["deadline"], item=ev.item)
                explanation = "verified_new_deadline" if ev.kind == "original" else "verified_linked_change"
            state[root] = proposal
            successful.add((scope, *ev.key))
            entry.update(status="candidate", reason=explanation, after=dict(proposal))
    return dict(simulation_only=True, write_supported=False, rows=rows,
                proposed_tasks={"/".join(key): value for key, value in sorted(state.items())})


def sample_pages():
    def e(uid, at, **kwargs):
        fields = dict(course="sim-course-a", source="sim-qq", room="sim-room-a",
                      author="sim-teacher", item="sim-exercise-a", id=uid,
                      received_at=at, original_sent_at=None, forwarded=False,
                      verified_source=True, body="明天18:00前交", kind="original", target="")
        fields.update(kwargs)
        return fields
    origin = e("sim-m1", "2027-01-02T00:05:00+08:00", forwarded=True,
               original_sent_at="2027-01-01T23:50:00+08:00")
    later = "2027-01-02T08:00:00+08:00"
    next_day = "2027-01-03T08:00:00+08:00"
    revision = e("sim-m2", later, body="截止改为1月4日18:00。", kind="change", target="sim-m1")
    cancellation = e("sim-m3", next_day, body="作业取消。", kind="cancel", target="sim-m2")
    independent = e("sim-m1", "2027-01-01T15:00:00+08:00", course="sim-course-b")
    return [
        ("baseline", [origin, independent]),
        ("reposted", [dict(origin, received_at="2027-01-02T00:09:00+08:00")]),
        ("late-arrival", [cancellation]),
        ("update-arrival", [revision]),
        ("evidence-gaps", [
            e("", later),
            e("sim-m4", later, item="sim-exercise-b", forwarded=True),
            e("sim-m5", later, item="sim-exercise-c", verified_source=False),
            e("sim-m6", later, item="sim-exercise-b", body="明天18:00开始报名"),
            e("sim-m7", next_day, course="sim-course-c", kind="cancel", body="作业取消。", target="sim-m2"),
            e("sim-m8", next_day, author="sim-other", kind="cancel", body="作业取消。", target="sim-m2"),
            e("sim-m9", next_day, kind="change", body="截止改为1月6日18:00。", target="sim-m4"),
        ]),
    ]


def html_report(result):
    def cell(value):
        if isinstance(value, dict):
            value = " / ".join(str(value[k]) for k in ("status", "deadline") if k in value)
        return escape(str(value if value not in (None, "") else "—"))
    def row(r):
        e = r["evidence"]
        fields = (r["batch"], e["course"], e["source"] + "/" + e["room"], e["id"],
                  e["author"], e["body"], r["authored_at"], e["received_at"], e["target"],
                  r["status"], r["reason"], r["before"], r["after"])
        return "<tr>" + "".join("<td>" + cell(x) + "</td>" for x in fields) + "</tr>"
    headers = ("批次", "模拟课程", "原来源/群", "原消息 ID", "原发布者", "通知内容", "原发送时间",
               "观测时间", "原件引用", "判定", "依据", "变更前", "候选变更后")
    return ("<!doctype html><html lang='zh-CN'><meta charset='utf-8'>"
            "<meta http-equiv='Content-Security-Policy' content=\"default-src 'none'; style-src 'unsafe-inline'\">"
            "<title>课程助手 · 证据与变更预演</title><style>"
            "body{font:15px system-ui;margin:28px;color:#24313c;background:#f7fafc}h1{font-size:26px}"
            "table{border-collapse:collapse;background:white}td,th{border:1px solid #bbcbd5;padding:8px;vertical-align:top}"
            "th{background:#e6edf4}td{white-space:normal;overflow-wrap:anywhere}small{color:#46586a}"
            "</style><h1>课程助手 · 证据和变更预演</h1><p>固定虚构样本，仅供核对，无写入、提交、撤销、提醒或联网能力。</p>"
            "<p><small>以已核实的原始来源 ID 和发送时间为基础；证据缺失时保留待核对。观察时间不能替代转发原始发送时间。</small></p>"
            "<table><thead><tr>" + "".join("<th>" + cell(h) + "</th>" for h in headers) +
            "</tr></thead><tbody>" + "".join(row(r) for r in result["rows"]) + "</tbody></table></html>")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--html", action="store_true")
    args = p.parse_args(argv)
    def offline(event, arguments):
        if event.startswith(("socket.", "subprocess.", "os.exec", "os.spawn", "os.system", "os.startfile")):
            raise RuntimeError("offline_only")
    sys.addaudithook(offline)
    result = simulate(sample_pages())
    print(html_report(result) if args.html else json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
