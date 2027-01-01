"""Side-effect free semantic preflight for synthetic notices (not a scheduler).

Caller supplies the versioned calendar evaluator; there is no 'now' fallback.
An envelope's received_at is an observation time, not a repost's authored time.
"""
import re
import unicodedata
from datetime import datetime, timedelta, timezone

BJT = timezone(timedelta(hours=8))
STAMP = re.compile(
    r"20[0-9]{2}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}(?::[0-9]{2})?"
    r"(?:Z|(?P<sign>[+-])(?P<h>[0-9]{2}):(?P<m>[0-9]{2}))"
)
END = re.compile(r"截止|截至|最迟|最晚|最后提交时间|(?:之?前|以前)\s*(?:完成|提交|交|上交|报名)|须于.+?前.{0,3}(?:交|完成)")
OTHER = re.compile(r"开放|开启|启用|开通|开课|开始|起接受|后方可|才可|不早于|仅供参考|提醒|发布|公布|布置|开考")
OPEN = re.compile(r"开放|开启|开通|开始")
# Bare field pairs may form a window; don't join different named classes/tasks.
WINDOW_TOKEN = re.compile(r"开放|开启|开通|开始|截止|截至|时间|今天|明天|后天|上午|下午|晚上|凌晨|中午|本周|下周|[零一二三四五六七八九十天日年月号时点分0-9:：\s./-]")
CLAUSE = re.compile(r"[，,；;。！？!?\r\n]+")
TIME_HINT = re.compile(r"[0-9一二三四五六七八九十两]+\s*[:：点时年月日号]|明天|今天|后天|上午|下午|晚上|周[一二三四五六日天]|星期|礼拜")
NEGATIVE = re.compile(r"尚未|还未|并未|并非|不是|不(?:在.{0,16})?截止|不必|无需|取消|撤回|作废|另行通知|不会截止|未定|未确定|未明确|未公布|不能确定|不代表|并不|不算|不是最终|以.+为准")
QUOTE = re.compile(r"转发(?:自|消息|通知|如下)|引用消息|聊天记录|原消息[:：]|原文[:：]")
CONDITIONAL = re.compile(r"如果|假如|假设|示例|举例|例如|预计|拟于|若.+(?:则|就|截止)")
QUESTION = re.compile(r"[?？]|(?:吗|么)\s*(?:$|[，。；！])|请问|是否|能否|是不是|对不对|有没有|求证|想问|听说|听闻")


def _instant(raw):
    match = STAMP.fullmatch(raw) if isinstance(raw, str) and len(raw) <= 25 else None
    if not match:
        return None
    if match["h"]:
        h, m = int(match["h"]), int(match["m"])
        if h > 14 or m > 59 or (h == 14 and m) or raw.endswith("-00:00"):
            return None
    try:
        dt = datetime.fromisoformat(raw).astimezone(BJT)
        return dt if 2000 <= dt.year <= 2098 else None
    except (ValueError, OverflowError):
        return None


def audit_notice(text, received_at, *, forwarded, original_sent_at=None, calendar):
    """Classify one notice as candidate/expired/review, never create or change a task.

    A source must explicitly declare whether this is forwarded; a forwarded notice
    always needs a trusted authored timestamp, not a timestamp guessed from its prose.
    Calendar is the calendar-only deadline checker, typically the immutable v1 kit.
    """
    out = dict(status="review", reason=None, deadline=None, opens_at=None, anchor=None, anchor_kind=None)
    def hold(reason):
        return dict(out, reason=reason)

    seen = _instant(received_at)
    if seen is None:
        return hold("invalid_receipt_time")
    if type(forwarded) is not bool:
        return hold("unknown_forward_status")
    if forwarded:
        anchor = _instant(original_sent_at)
        if anchor is None:
            return hold("missing_or_invalid_original_time")
        if anchor > seen:
            return hold("original_after_receipt")
        basis = "original_sent_at"
    else:
        if original_sent_at is not None:
            return hold("unexpected_original_time")
        anchor, basis = seen, "direct_sent_at"
    out.update(anchor=anchor.isoformat(timespec="seconds"), anchor_kind=basis)
    if not isinstance(text, str) or not text.strip() or len(text) > 500:
        return hold("invalid_text")
    body = unicodedata.normalize("NFKC", text).strip()
    # Inspect before splitting: a sentence-ending question mark is evidence,
    # not decoration. A bare "吗" is common in chat with no trailing mark.
    if QUESTION.search(body):
        return hold("question_or_unverified")
    if QUOTE.search(body):
        return hold("embedded_or_nested_quote")
    if NEGATIVE.search(body) or CONDITIONAL.search(body):
        return hold("negated_or_conditional")
    due, other = END.search(body), OTHER.search(body)
    if not due:
        return hold("non_deadline_role" if other else "no_deadline_cue")

    # Never borrow a time from the next sentence ("明天18:00开会。截止时间另定").
    # A two-point window is accepted only if both explicitly labelled clauses
    # have independent, resolvable times, and their order is credible.
    clauses = [part.strip() for part in CLAUSE.split(body) if part.strip()]
    ends = [part for part in clauses if END.search(part)]
    if len(ends) != 1:
        return hold("multiple_deadline_clauses")
    target = ends[0]
    if not TIME_HINT.search(target):
        return hold("deadline_cue_without_local_time")
    rest = [part for part in clauses if part != target]
    extras = [part for part in rest if OTHER.search(part) or TIME_HINT.search(part)]
    if OTHER.search(target):
        return hold("mixed_time_roles")
    if extras:
        if len(extras) != 1 or not OPEN.search(extras[0]) or any(
                not OPEN.fullmatch(role.group(0)) for role in OTHER.finditer(extras[0])):
            return hold("mixed_time_roles")
        if any(WINDOW_TOKEN.sub("", p) for p in (extras[0], target)):
            return hold("unlinked_window_subject")
        opening = calendar(extras[0], out["anchor"])
        if opening["status"] != "resolved":
            return hold("unresolved_opening")
        opened = _instant(opening["deadline"])
        if opened is None:
            return hold("invalid_calendar_result")
    else:
        opened = None

    # Retain the base guard's notice-wide conflict/qualification checks: an
    # unrelated clause may negate the announced point even if it has no clock.
    if target != body:
        joined = calendar("，".join([p for p in rest if p not in extras] + [target]), out["anchor"])
        if joined["status"] != "resolved":
            return hold("calendar:" + joined["reason"])
    parsed = calendar(target, out["anchor"])
    if parsed["status"] != "resolved":
        return hold("calendar:" + parsed["reason"])
    deadline = _instant(parsed["deadline"])
    if deadline is None:
        return hold("invalid_calendar_result")
    if opened is not None:
        if opened >= deadline:
            return hold("invalid_window_order")
        out["opens_at"] = opened.isoformat(timespec="seconds")
    expired = deadline <= seen
    return dict(out, status="expired" if expired else "candidate",
                reason="elapsed_by_receipt" if expired else "explicit_deadline",
                deadline=deadline.isoformat(timespec="seconds"))
