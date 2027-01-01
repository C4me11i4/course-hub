"""Fixed synthetic cases for notice-audit. No external input, writes, or live imports."""
import json
import runpy
from pathlib import Path

HERE = Path(__file__).resolve().parent
audit_notice = runpy.run_path(str(HERE / "notice_audit.py"))["audit_notice"]
calendar = runpy.run_path(str(HERE / "offline-replay-1.0.0" / "timecheck-0101" / "deadline_guard.py"))["check"]
BASE = "2027-01-02T00:05:00+08:00"
ORIG = "2027-01-01T23:50:00+08:00"
NOTICE = "练习请在明天18:00前交"
D2 = "2027-01-02T18:00:00+08:00"
D3 = "2027-01-03T18:00:00+08:00"

# id, body, observation, is_forward, original timestamp, expected status/reason/deadline
CASES = (
    ("direct", NOTICE, BASE, False, None, "candidate", "explicit_deadline", D3),
    ("forward-crosses-midnight", NOTICE, BASE, True, ORIG, "candidate", "explicit_deadline", D2),
    ("equivalent-utc-anchor", NOTICE, BASE, True, "2027-01-01T15:50:00Z", "candidate", "explicit_deadline", D2),
    ("same-utc-receipt", NOTICE, "2027-01-01T16:05:00Z", True, ORIG, "candidate", "explicit_deadline", D2),
    ("forward-unknown-anchor", NOTICE, BASE, True, None, "review", "missing_or_invalid_original_time", None),
    ("forward-future-anchor", NOTICE, BASE, True, D3, "review", "original_after_receipt", None),
    ("forward-naive-anchor", NOTICE, BASE, True, "2027-01-01 23:50", "review", "missing_or_invalid_original_time", None),
    ("unknown-forward", NOTICE, BASE, 1, None, "review", "unknown_forward_status", None),
    ("contradictory-envelope", NOTICE, BASE, False, ORIG, "review", "unexpected_original_time", None),
    ("expired-forward", NOTICE, D3, True, ORIG, "expired", "elapsed_by_receipt", D2),
    ("exactly-due", NOTICE, D2, True, ORIG, "expired", "elapsed_by_receipt", D2),
    ("release", "明天18:00发布题目", BASE, False, None, "review", "non_deadline_role", None),
    ("not-before", "明天18:00后方可提交", BASE, False, None, "review", "non_deadline_role", None),
    ("open", "明天18:00开始接受报名", BASE, False, None, "review", "non_deadline_role", None),
    ("remind", "提醒时间：明天18:00", BASE, False, None, "review", "non_deadline_role", None),
    ("exam", "明天18:00考试", BASE, False, None, "review", "no_deadline_cue", None),
    ("explicit-window", "明天09:00开放，明天18:00截止", BASE, False, None, "candidate", "explicit_deadline", D3),
    ("unrelated-named-window", "实验甲明天09:00开放，实验乙明天18:00截止", BASE, False, None, "review", "unlinked_window_subject", None),
    ("reversed-window", "明天19:00开放，明天18:00截止", BASE, False, None, "review", "invalid_window_order", None),
    ("opening-missing-clock", "明天开放，明天18:00截止", BASE, False, None, "review", "unresolved_opening", None),
    ("unrelated-exam-time", "明天18:00开会。作业截止时间另定", BASE, False, None, "review", "deadline_cue_without_local_time", None),
    ("unrelated-meeting", "明天15:00开会。明天18:00作业截止", BASE, False, None, "review", "mixed_time_roles", None),
    ("multiple-assignments", "练习甲明天18:00截止；练习乙后天18:00截止", BASE, False, None, "review", "multiple_deadline_clauses", None),
    ("uncertain-in-separate-clause", "待确认。明天18:00截止", BASE, False, None, "review", "calendar:uncertain_or_alternative", None),
    ("nested-quote", "原消息：明天18:00前交", BASE, True, ORIG, "review", "embedded_or_nested_quote", None),
    ("no-deadline", "截止时间还未确定，明天18:00再通知", BASE, False, None, "review", "negated_or_conditional", None),
    ("hypothetical", "假如安排不变，明天18:00截止", BASE, False, None, "review", "negated_or_conditional", None),
    ("trailing-question", "明天18:00截止?", BASE, False, None, "review", "question_or_unverified", None),
    ("question-no-mark", "是明天18:00截止吗", BASE, False, None, "review", "question_or_unverified", None),
    ("question-before-window", "明天09:00开放？明天18:00截止", BASE, False, None, "review", "question_or_unverified", None),
    ("unconfirmed-report", "听说明天18:00截止", BASE, False, None, "review", "question_or_unverified", None),
    ("emphatic-not-question", "明天18:00前交！", BASE, False, None, "candidate", "explicit_deadline", D3),
    ("bad-offset-minute", NOTICE, "2027-01-02T00:05:00+08:99", False, None, "review", "invalid_receipt_time", None),
    ("bad-offset-west", NOTICE, "2027-01-02T00:05:00-14:01", False, None, "review", "invalid_receipt_time", None),
    ("unknown-utc-offset", NOTICE, "2027-01-02T00:05:00-00:00", False, None, "review", "invalid_receipt_time", None),
    ("bad-date", NOTICE, "2027-02-31T11:00:00Z", False, None, "review", "invalid_receipt_time", None),
    ("bad-body", 123, BASE, False, None, "review", "invalid_text", None),
    ("too-long", "测" * 501, BASE, False, None, "review", "invalid_text", None),
    ("no-clock", "本周三截止", BASE, False, None, "review", "calendar:missing_clock", None),
    ("fullwidth-clock", "明天１８：００前交", BASE, False, None, "candidate", "explicit_deadline", D3),
    ("end-label", "提交截止：明天18:00", BASE, False, None, "candidate", "explicit_deadline", D3),
    ("leap-year", NOTICE, "2028-02-28T23:55:00+08:00", False, None, "candidate", "explicit_deadline", "2028-02-29T18:00:00+08:00"),
    ("new-year-cross", NOTICE, "2027-01-01T00:05:00+08:00", True, "2026-12-31T23:50:00+08:00", "candidate", "explicit_deadline", "2027-01-01T18:00:00+08:00"),
)


def run():
    rows = []
    for cid, body, seen, forwarded, orig, status, reason, due in CASES:
        actual = audit_notice(body, seen, forwarded=forwarded, original_sent_at=orig, calendar=calendar)
        ok = (actual["status"], actual["reason"], actual["deadline"]) == (status, reason, due)
        rows.append(dict(case=cid, passed=ok, **actual))
    # Targeted before/after evidence. v1's helper is a calendar parser; this
    # comparison demonstrates what happens if it is used without a notice gate.
    compare_ids = {"direct", "forward-crosses-midnight", "release", "not-before", "open", "remind"}
    differences = []
    for spec, row in zip(CASES, rows):
        if row["case"] in compare_ids:
            baseline = calendar(spec[1], spec[2])
            differences.append(dict(case=row["case"], calendar_only=baseline["deadline"],
                                    notice_gate=row["deadline"], gate_status=row["status"]))
    return dict(mode="notice-audit", simulation_only=True, tests=len(rows),
                passed=sum(x["passed"] for x in rows), comparison=differences, cases=rows)


if __name__ == "__main__":
    result = run()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(0 if result["passed"] == result["tests"] else 1)
