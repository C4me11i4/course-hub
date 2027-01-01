"""Offline, evidence-based extraction of a single coursework task from one event.

The caller owns the event log, sender/group allowlist, storage and check marks.
This module never opens a URL or an attachment and does not use the system clock.
"""
import re
import unicodedata
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlsplit

BJT = timezone(timedelta(hours=8))
NUM = r"[零〇一二两三四五六七八九十\d]{1,4}"
URL = re.compile(r"""https?://[^\s<>"'，。！？、；（）【】《》「」“”\u4e00-\u9fff]+""", re.I)
ID = re.compile(
    rf"(?:(lab|hw|assignment|project|实验(?:报告)?|作业|习题|测验|任务|项目)\s*[#第]?\s*({NUM})(?:次|号)?"
    rf"|第\s*({NUM})\s*(?:次|个|份)?\s*(实验(?:报告)?|作业|习题|测验|任务|项目))", re.I)
CANCEL = re.compile(
    r"(?:本次|这次|本周|此次|本轮|该)?(?:作业|任务|实验|报告|提交|测验|考试|报名|活动|课程设计)?"
    r"(?:已|正式|宣布)?取消(?:了)?(?:[。!！,，\s]|$)|取消(?:这次|本次|这项|本周)?(?:作业|任务|实验|测验|考试|提交)"
    r"|(?:不用|不必|不需要|无需|不再)(?:再)?(?:提交|交|上交|做)(?:了|啦|作业|报告)?(?:[。!！,，\s]|$)"
    r"|\bcancell?ed\b", re.I)
CHANGE = re.compile(
    rf"延期|延交|延至|顺延|延长|推迟|改到|改成|改为|调整[为至到]|提前(?=到|至|\s*{NUM}\s*(?:天|周|小时))|更正|改期|延后|延迟|往后延|延\s*{NUM}\s*天"
    r"|\b(?:extended|postponed|rescheduled)\b", re.I)
DUE = re.compile(r"截止|截至|最晚|最迟|不晚于|收取时间|交稿|交作业|交报告|前(?:交|提|上|发|完)|"
                 r"\b(?:due|deadline|ddl|by)\b|ddl", re.I)
SUBMIT = re.compile(r"提交|交到|交给|交至|上交|交齐|交上|上传|递交|上载|发到|发送至|发至|"
                    r"发给|收齐|交(?:报告|作业|实验|论文)|交\s*(?:PDF|ZIP)|(?:前|[点分日号])交|"
                    r"(?:请|记得|要|需)交|交[。！!，,\s]*$|\b(?:submit|upload|turn in|hand in)\b", re.I)
ACTION = re.compile(
    r"请(?:大家|同学们|各位|全体|各组)?(?:务必|尽快|按时|自行|提前|课后)?(?:完成|填写|填报|报名|参加|预习|复习|准备|阅读|下载|查收并|签名|签字|签到|确认|反馈|登记|带上|做|观看)"
    r"|完成(?:第|本|下|这|以|作业|实验|练习|问卷|报告|预习|测试)|(?:请|需要|务必|记得|开始|分别|独立|同学们|大家)(?:做|撰写|写|实现)"
    r"|填写|填报|报名表|报名链接|交回|收集表|问卷调查|布置(?:了)?作业|作业(?:要求|如下|[:：])"
    r"|(?:今日|今天|这周|本周|课后|周末|本次|本节课?|今晚)(?:的)?作业(?:是|为|如下|见|做|[:：\s]|$)"
    r"|(?:课后|本周|本节课?|今日|今天|本次)(?:的)?(?:练习|习题|作业)(?=】|\]|[，,。:\s]|第|请|要|需|完成|习题|课本|教材)"
    r"|(?:课后|请(?:各位)?同学们?|大家|务必|记得|需)(?:自行|分别|独立|按时|尽快|认真)?(?:做完|完成|做|写完)(?:课本|教材|书上|课后|习题|练习|章节|在线测验|随堂|小测)"
    r"|(?:课后|大家|同学们)(?:请)?把(?:练习|习题|作业|课本|教材)[^。!\n]{0,25}(?:做完|完成|写完)"
    r"|(?:报告|作业|论文)(?:文件)?(?:请|务必|统一|需|须|应|按|的)?[^,。!\n]{0,32}(?:命名|收取时间|收取日期)"
    r"|(?:实验)?报告(?:要求|格式|应当|须|需|应|必须|务必|至少|不得|包含|包括)|"
    r"(?:实验报告|报告|作业).{0,6}(?:开始写|可以写|写起来|要写)|\b(?:complete|register|fill out)\b", re.I)
SUPPLEMENT = re.compile(
    r"补充|另外|还有|别忘|注意|记得|要求|模板|格式|文件名|命名|附件|附上|附带|截图|正文|首页|封面|"
    r"压缩|页数|打包|链接|入口|地址|代码也|报告.{0,4}(?:写|含|附|需|要)|[. ]?(?:PDF|ZIP|DOCX)\b", re.I)
REPORT = re.compile(r"报告|论文|正文|截图|页数|封面|首页|排版|摘要|参考文献|字体|字号|行距|"
                    r"实验目的|实验原理|结论|心得|字数|页以内|pdf|docx?|report", re.I)
QUESTION = re.compile(r"啥时|何时|什么时候|怎么(?:提交|交|上传|填写|命名)|咋(?:交|提交|命名)|在哪(?:里)?交|哪里交|截止了吗|"
                      r"能不能|可不可以|有人知道|谁知道|有谁|求问|请问|是不是|要不要|交不交|(?:哪天|周几|星期几)(?:交|截止|提交)|"
                      r"几点(?:钟)?(?:前|截止|交|提交)|(?:交|提交|上传|发)(?:到|给)(?:谁|哪|什么)|"
                      r"(?:吗|么|呢|没|嘛|是啥|没有|对不对|是吧|对吧|还是.+?交)(?:呀|啊|哇|了)?[?？。！!~]*$|[?？]$")
CHATTER = re.compile(
    r"(?:^|[,\s])(?:我的?|本人|咱|我俩)(?!们)(?:[^\n,。!]{0,16})(?:提交|交作业|交报告|上交|上传|发到|发给|交给|交了|写完|做完)"
    r"|(?:模板|答案|课件|讲义|资料|文件)(?:我)?(?:刚刚?|已经|已)?(?:发到|上传至|发在|发给)"
    r"|(?:已经|刚刚?|早就|都)(?:提交|交过|交了|上交|做完|写完)(?:过|完毕|了|啦|好)?(?:$|[,\s。!~])"
    r"|(?:作业|报告|习题)(?:太难|好难|真难|好烦|好多|太多|写不完|不会做|交得|写得|做得)"
    r"|(?:已经?|刚)(?:讲评|批改|批阅|讲解|评讲|发到|上传到|上传至|交(?:了|过)?(?:$|[,\s。!~]))"
)
DIRECTIVE = re.compile(
    r"(?:请(?!问)|务必|记得|未(?:提交|交|完成)的同学|没(?:有)?交的同学|各位同学|同学们|大家)"
    r"[^。!\n]{0,40}(?:提交|交到|交给|上交|交作业|交报告|填写|填报|完成|上传|报名|补交|重交|截止|之前|前交)")
NOTICE_PREFIX = re.compile(
    r"^(?:(?:@(?:所有人|全体成员|全体同学|全体|大家)|(?:\[|【)?(?:群公告|群通知)(?:\]|】)?)"
    r"[\s,:!。]*)+")
UNCLEAR = re.compile(r"暂定|待定|另行通知|还没定|待通知|待确认|可能|先不定|不确定|下(?:节|次)课|课前|上课前|"
                     r"尽早|本周末|这周末|下周末|下课前|考前|稍后通知|tbd\b", re.I)
MATERIAL = re.compile(r"课件|讲义|参考资料|参考答案|题解|作业答案|作业讲评|课堂笔记|示例代码|复习资料|"
                      r"课堂回放|课程录像|仅供参考|供大家参考|优秀作业|答案公布|教学视频|slides?\b|课程PPT", re.I)
PLATFORMS = (
    ("百步梯学堂", r"百步梯(?:学堂)?|bbtxt\.scut\.edu\.cn"),
    ("学习通", r"(?:超星)?学习通|chaoxing\.com|xuexitong\.com"),
    ("雨课堂", r"雨课堂|yuketang\.cn"), ("优学院", r"优学院|ulearning\.cn"),
    ("中国大学MOOC", r"中国大学\s*MOOC|icourse163\.org"),
    ("腾讯文档", r"腾讯文档|docs\.qq\.com"), ("问卷星", r"问卷星|wjx\.cn"),
    ("腾讯课堂", r"腾讯课堂"), ("慕课堂", r"慕课堂"),
    ("Moodle", r"moodle"), ("Canvas", r"\bcanvas\b"), ("GitHub", r"github"),
    ("QQ 群作业", r"QQ\s*群作业|群作业"), ("QQ 群文件", r"QQ\s*群文件|上传至?群文件"),
    ("邮箱", r"邮箱|邮件|[a-z0-9_.+-]+@[a-z0-9.-]+\.[a-z]{2,}"),
)


def _number(s):
    if s.isdecimal():
        return int(s)
    digits = "零一二三四五六七八九"
    s = s.replace("两", "二").replace("〇", "零")
    if "十" in s:
        tens, ones = s.split("十", 1)
        return digits.index(tens or "一") * 10 + digits.index(ones or "零")
    return int("".join(str(digits.index(x)) for x in s))


def _stamp(value):
    try:
        t = datetime.fromisoformat(str(value))
        return t.astimezone(BJT) if t.tzinfo else t.replace(tzinfo=BJT)
    except ValueError:
        return None


def _identity(text):
    keys = set()
    for m in ID.finditer(text):
        kind, n = (m[1] or m[4]).lower(), (m[2] or m[3])
        if m[1] and (m[0].endswith("号") or re.match(r"(?:[./-]\d|:\d{2}(?![\d月./-])|[月日号点时年])", text[m.end():])):
            continue
        kind = {"实验报告": "lab", "实验": "lab", "作业": "hw",
                "assignment": "hw", "项目": "project"}.get(kind, kind)
        try:
            keys.add((kind, _number(n)))
        except ValueError:
            continue
    return keys


MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
WEEK = "mon tue wed thu fri sat sun".split()
DATE_PAT = re.compile(
    # A minute followed by a range separator in 09:00 - 17:00 is not a month.
    rf"(?<!\d)(?!(?<=\d:)\d{{1,2}}\s*-\s*(?:\d{{1,2}}\s*[:/月.-]|20\d{{2}}))"
    rf"(?:(?:(?P<year>20\d{{2}})\s*[-/.年]|(?P<yearword>明年|今年))\s*)?"
    rf"(?P<month>{NUM})\s*[-/.月]\s*(?P<day>{NUM})(?:日|号)?"
    r"|(?P<eng>Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+(?P<ed>\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(?P<ey>20\d{2}))?"
    r"|(?P<newyear>明年元旦|今年元旦|元旦)(?!假期|放假|期间|后|快乐|晚会)"
    r"|(?P<rel>大后天|后天|明天|明晚|明早|明日|今晚|今天|今日|今早|today|tomorrow|tonight)"
    r"|(?P<wmod>下下|下|本|这)?(?:个)?(?:周|星期|礼拜)\s*(?P<wday>[一二三四五六日天1-7])"
    r"|\b(?P<emod>next\s+|this\s+)?(?P<ewd>mon|tue|wed|thu|fri|sat|sun)[a-z]*\b"
    rf"|(?P<after>{NUM})\s*天后|(?P<mshift>下个?月|本月|这个?月)?(?P<single>\d{{1,2}}|[零〇一二两三四五六七八九十]{{1,3}})[日号]", re.I)
CLOCK = re.compile(
    rf"(?P<period>凌晨|早上|上午|中午|下午|傍晚|晚上|今晚|明晚|明早|今早|晚间|晚|早)?\s*"
    rf"(?P<h>{NUM})\s*(?:(?:[:：](?P<mi>\d{{1,2}}))|(?:点|时)(?P<zh>半|一刻|三刻|{NUM})?分?)"
    r"\s*(?P<ampm>[ap]\.?m\.?)?|(?P<eh>\d{1,2})\s*(?P<em>[ap]\.?m\.?)\b", re.I)


def _resolve_date(m, base):
    if m["newyear"]:
        next_year = m["newyear"].startswith("明") or (m["newyear"] == "元旦" and base.month >= 7)
        return date(base.year + next_year, 1, 1)
    if m["day"] or m["ed"] or m["single"]:
        month = (_number(m["month"]) if m["month"] else
                 MONTHS.index(m["eng"].lower()) + 1 if m["eng"] else base.month)
        day = _number(m["day"] or m["ed"] or m["single"])
        year = int(m["year"] or m["ey"] or base.year)
        if m["mshift"]:
            if m["mshift"].startswith("下"):
                month = base.month % 12 + 1
                year += (base.month == 12)
        elif m["yearword"]:
            year += (m["yearword"] == "明年")
        elif not (m["year"] or m["ey"] or m["single"]) and (
                base - date(year, month, 1)).days - day + 1 > 180:
            year += 1
        return date(year, month, day)
    if m["after"]:
        return base + timedelta(days=_number(m["after"]))
    if m["rel"]:
        s = m["rel"].lower()
        days = 3 if s == "大后天" else 2 if s == "后天" else int(s.startswith("明") or s == "tomorrow")
        return base + timedelta(days=days)
    day = m["wday"]
    if day:
        i = 6 if day in "日天" else _number(day) - 1
    else:
        i = WEEK.index(m["ewd"].lower())
    modifier = (m["wmod"] or m["emod"] or "").lower().strip()
    if modifier:
        weeks = {"下下": 2, "下": 1, "next": 1}.get(modifier, 0)
        return base + timedelta(days=weeks * 7 + i - base.weekday())
    return base + timedelta(days=(i - base.weekday()) % 7)


def _time(m, inherit=None):
    h = _number(m["h"] or m["eh"])
    ampm = (m["ampm"] or m["em"] or "").lower()
    period = m["period"] or (inherit if not ampm else None)
    if period in {"晚上", "今晚", "明晚", "晚", "晚间", "傍晚", "下午"} or ampm.startswith("p"):
        h += 12 if 0 < h < 12 else 0
    elif period == "中午" and h < 6:
        h += 12
    elif h == 12 and (ampm.startswith("a") or period == "凌晨"):
        h = 0
    if h == 12 and period in {"晚上", "今晚", "明晚", "晚", "晚间"}:
        h = 24
    minute = m["mi"] or m["zh"] or "0"
    mi = {"半": 30, "一刻": 15, "三刻": 45}.get(minute)
    mi = _number(minute) if mi is None else mi
    if h > 24 or mi >= 60 or (h == 24 and mi):
        raise ValueError
    return h, mi


SPAN = re.compile(r"\s*(?:至|到|[-~—–]+)\s*")
DEADLINE_LEFT = re.compile(
    r"(?:截止|截至|最晚|不晚于|最迟|结束|关闭|收取|deadline|ddl|\bdue|\bby)(?:提交)?(?:日期|时间|时刻)?"
    r"\s*(?:在|为|到|于|至|是|定为|[:=])?\s*$", re.I)
DEADLINE_RIGHT = re.compile(r"^\s*(?:之?前|以前|截止|截至|到期|结束|关闭|为止|\bdue\b|\bdeadline\b|\bddl\b)", re.I)
CONTEXT_LEFT = re.compile(r"(?:提醒|发布|布置|上课|开课|通知|开放|开始|开启|公布|讲评|开会)(?:日期|时间)?\s*(?:在|为|是|于|:)?\s*$")
CONTEXT_RIGHT = re.compile(
    r"^\s*(?:我会|已经|已|将于|将|会|起|才)?(?:提醒|通知|发布|布置|发的|讲的|上课|课堂|开课|"
    r"开始|开放|开启|开通|讲评|开会|公布|统计|讲解|答疑|直播|放假|讲座|考试|开班会|开讲|见面)"
)
MOVE_TO = re.compile(
    r"更改为|改为|改到|改成|调整(?:为|至|到)|延至|(?:推迟|顺延|提前|延期|延长|延后|延迟)(?:到|至)|"
    r"\b(?:extended|postponed|rescheduled) to\b", re.I)


def _end_clock(segment, start, stop):
    """Bind a time to its date. Keep alternatives ambiguous unless one is explicitly the end."""
    times = list(CLOCK.finditer(segment, start, stop))
    if not times:
        return None, ""
    if len(times) == 1:
        return times[0], _time(times[0])
    first, last = times[0], times[-1]
    if len(times) == 2 and SPAN.fullmatch(segment[first.end():last.start()]):
        end = _time(last, first["period"])
        if _time(first) >= end:
            return None, None
        return last, end
    marked = [k for k in times if DEADLINE_LEFT.search(segment[max(start, k.start()-16):k.start()])
              or DEADLINE_RIGHT.search(segment[k.end():stop])]
    if len(marked) == 1:
        return marked[0], _time(marked[0])
    if len({_time(k) for k in times}) == 1:
        return last, _time(last)
    return None, None


def _date_spans(segment, base):
    """A weekday next to an explicit date is a consistency check, not a second event."""
    dates = []
    for m in DATE_PAT.finditer(segment):
        prior = dates[-1] if dates else None
        if (prior and (prior["day"] or prior["ed"] or prior["single"] or prior["rel"])
                and (m["wday"] or m["ewd"]) and not (m["wmod"] or m["emod"])
                and re.fullmatch(r"\s*\(?\s*", segment[prior.end():m.start()])):
            if _resolve_date(prior, base).weekday() != _resolve_date(m, base).weekday():
                return None
            continue
        dates.append(m)
    return dates


def _temporal_text(text):
    """Keep page ranges and exercise numbers out of the calendar scanner."""
    text = re.sub(r"(?:第\s*)?\d+\.\d+\s*(?:版|分|页|章|节|题|MB|GB)", "", text, flags=re.I)
    text = re.sub(r"(?:习题|练习题?|课后题|第|章节|题号)\s*[:：]?\s*\d+\.\d+(?:\s*[,、和]\s*\d+\.\d+)*", "", text)
    text = re.sub(r"(?:[pP]\.?\s*|第\s*)\d+\s*[-~—–]\s*\d+\s*(?:页|题)?", "", text)
    # In “明天下午2-5点”, the first number is also an hour, not a month.
    return re.sub(r"(?<![\d:/.-])(\d{1,2})(\s*(?:[-~—–]|至|到)\s*\d{1,2}\s*[点时])", r"\1点\2", text)


def _deadline(text, now, previous):
    """Return (deadline, reason to review). A blank result is never a fabricated date."""
    # Other callers may supply full-width parentheses and digits directly.
    text = unicodedata.normalize("NFKC", text)
    if not now:
        return "", "缺少消息时间"
    if re.search(r"暂定|待定|另行通知|待通知|待确认|可能|还没定|不确定|tbd\b", text, re.I):
        return "", "截止时间待确认"
    try:
        iso = re.findall(r"20\d\d-\d\d-\d\dT\d\d:\d\d(?::\d\d)?(?:Z|[+-]\d\d:\d\d)?",text)
        if len(iso)==1 and len(DATE_PAT.findall(text))==1:
            t = _stamp(iso[0])
            if t:
                return t.strftime("%Y-%m-%d %H:%M"), ""
            return "", "日期或时间无效，请核对原文"
        # Explicit replacement dates take precedence over a relative extension.
        parts = MOVE_TO.split(text)
        part = parts[-1] if len(parts) > 1 and DATE_PAT.search(parts[-1]) else text
        shift = re.search(rf"(顺延|延期|延长|延后|延迟|推迟|提前|延)\s*(?:了)?\s*({NUM})\s*(天|周|小时)", part)
        if shift and not DATE_PAT.search(part[shift.end():]):
            if not previous or (len(previous) == 10 and shift[3] == "小时"):
                return "", "缺少可推算的原截止时间"
            n = _number(shift[2]) * (-1 if shift[1] == "提前" else 1)
            span = timedelta(hours=n * {"天":24, "周":168, "小时":1}[shift[3]])
            return (datetime.fromisoformat(previous) + span).isoformat(" ", timespec="minutes")[:len(previous)], ""
        part = _temporal_text(part)
        candidates = []
        for segment in re.split(r"[。;！!\n]", part):
            dates = _date_spans(segment, now.date())
            if dates is None:
                return "", "日期与星期不一致，请核对"
            for i, m in enumerate(dates):
                # Do not let an adjacent date borrow the other one's time or label.
                left = segment[dates[i-1].end() if i else 0:m.start()].rsplit(",", 1)[-1][-30:]
                stop = dates[i+1].start() if i+1 < len(dates) else len(segment)
                start = m.start() if m["rel"] else m.end()
                clock, time = _end_clock(segment, start, stop)
                tail = segment[clock.end() if clock else m.end():stop]
                tail = re.sub(r"^\s*\((?:周|星期|礼拜).\)", "", tail)
                between = segment[dates[i-1].end():m.start()] if i else ""
                between = re.sub(r"\((?:周|星期|礼拜).\)", "", between)
                range_end = bool(i and SPAN.fullmatch(CLOCK.sub("", between)))
                pre_clock = segment[m.end():clock.start()] if clock else ""
                explicit = bool(DEADLINE_LEFT.search(left) or DEADLINE_RIGHT.match(tail)
                                or DEADLINE_LEFT.search(pre_clock))
                if not explicit and not range_end and (CONTEXT_LEFT.search(pre_clock)
                        or (CONTEXT_LEFT.search(left) and not re.match(r"^\s*(?:交|提交|上传|完成|上交)", tail))
                        or CONTEXT_RIGHT.match(tail)
                        or (m["rel"] and re.match(r"的?(?:作业|练习|任务|习题)\s*[:是为,]", tail))):
                    continue
                if (i and re.search(r"(?:或者?|、)\s*$", left)) or (
                        i+1 < len(dates) and re.match(r"^\s*(?:或者?|、)", tail)):
                    return "", "有多个日期，请确认截止时间"
                score = 6 if explicit else 2 if SUBMIT.search(left) or SUBMIT.search(tail.split(",")[0]) else 0
                base = now.date()
                if range_end:
                    previous_date = dates[i-1]
                    begin = _resolve_date(previous_date, base)
                    if m["single"] and not m["mshift"]:
                        base = begin
                    if previous_date["wmod"] and m["wday"] and not m["wmod"]:
                        base = begin - timedelta(days=begin.weekday())
                    end = _resolve_date(m, base)
                    first = CLOCK.search(between)
                    if end < begin or (end == begin and first and time and _time(first) >= time):
                        return "", "起止时间顺序有误，请核对"
                    score = max(5, score)
                if i+1 < len(dates) and SPAN.fullmatch(tail):
                    continue
                candidates.append((score, m, base, time, segment[m.start():stop]))
        if not candidates:
            if UNCLEAR.search(text) or re.search(r"截止|截至|最晚|延期|延至|改期|顺延|推迟|deadline|ddl", text,re.I):
                return "", "截止时间待确认"
            return previous, ""
        best = max(x[0] for x in candidates)
        winners = [(m,base,time,context) for sc,m,base,time,context in candidates if sc == best]
        days = {_resolve_date(m,base) for m,base,time,context in winners}
        if len(days) != 1:
            return "", "有多个日期，请确认截止时间"
        d = days.pop()
        m, _, _, context = winners[-1]
        times = {time for _,_,time,_ in winners if time != ""}
        if None in times or len(times) > 1:
            return "", "有多个时间，请确认截止时间"
        if previous and re.search("延期|延至|延长|顺延|推迟|延后|延迟|extended",text,re.I):
            prior_date = date.fromisoformat(previous[:10])
            if d < prior_date and (m["wday"] or m["ewd"]) and not (m["wmod"] or m["emod"]):
                d += timedelta(days=7 * ((prior_date - d).days // 7 + 1))
            if d < prior_date:
                return previous, "延期后的日期早于原日期，请核实"
        if not times and re.search(r"时间不变|同一时间", text) and len(previous) > 10:
            return d.isoformat() + previous[10:], ""
        if not times:
            reason = "截止时刻未明确" if re.search(r"晚上|明晚|今晚|今早|明早|下午|上午|课前|下课前|中午|周.晚|晚间|早上|傍晚", context) else ""
            return d.isoformat(), reason
        h, mi = times.pop()
        if h == 24:
            d += timedelta(days=1)
        return f"{d.isoformat()} {h%24:02d}:{mi:02d}", ""
    except (ValueError, OverflowError, IndexError):
        return "", "日期或时间无效，请核对原文"


def _urls(text):
    links, submit = [], ""
    previous_end = 0
    for m in URL.finditer(text):
        url = m[0].rstrip(".,;:!?)]}")
        prefix = text[max(previous_end, m.start()-80):m.start()].rstrip()
        previous_end = m.end()
        try:
            parsed = urlsplit(url)
            if not parsed.hostname or parsed.username or parsed.password:
                continue
        except ValueError:
            continue
        context = re.split(r"[\n。；;,，!！]", prefix)[-1][-40:]
        if re.search(r"模板", context) and not re.search(r"模板.*(?:提交|上传|上交)", context):
            label = "报告模板" if REPORT.search(context) else "作业模板"
        elif re.search(r"报告(?:要求|说明|规范|格式|撰写指南)(?:详?见|链接|地址|如下)?[：:\s]*$", context):
            label = "报告要求"
        elif SUBMIT.search(context) or re.search(r"交作业|报名|问卷|填报|填写|收集表|作业入口|提交入口",context) or (
            re.fullmatch(r"\s*(?:链接|入口|网址|地址)?[:： ]*",context)
            and SUBMIT.search(prefix[-50:]) and not links
        ):
            label, submit = "提交入口", url
        elif re.search(r"作业|指导书|要求|题目|实验说明", context):
            label = "作业要求"
        else:
            label = "参考链接"
        if url not in [x["url"] for x in links]:
            links.append({"label": label, "url": url})
    return links, submit


def _match(existing,event,keys,now,followup,change):
    related = []
    for item in existing:
        if item.get("done") or item.get("status") == "cancelled":
            continue
        last = (item.get("history") or [{}])[-1]
        if any(item.get(k) and event.get(k) and item[k] != event[k] for k in ("course","source","group")):
            continue
        sender = item.get("sender") or last.get("sender")
        if sender and sender != event.get("sender"):
            continue
        stamp = _stamp(last.get("at") or item.get("updated"))
        age = (now-stamp).total_seconds() if now and stamp else None
        if age is not None and age < 0:
            continue
        if last.get("text") == event.get("text") and last.get("at") == event.get("at"):
            return item, ""
        item_keys = _identity(item.get("title","")) or _identity(" ".join(str(x) for x in item.get("requirements",[])))
        if keys and not (item_keys & keys):
            continue
        if not keys and not change and (not followup or age is None or age > 1800):
            continue
        related.append(item)
    if len(related) == 1:
        return related[0], ""
    if len(related) > 1:
        return None, "有多个可能关联的任务，请核对"
    return None, ""


def _unique(entries):
    return list(dict.fromkeys(x for x in entries if x))


def _details(text):
    req, report = [], []
    in_report = False
    for part in re.split(r"[。;！!\n]+", text):
        part = re.sub(r"^[@\s]*(?:所有人|全体成员|大家好|同学们)[,: ]*", "", part.strip()).strip(" ,:")
        if re.match(r"^(?:实验)?报告(?:要求|格式|说明|内容|规范|须|需|应|必须|包含|包括)", part):
            in_report = True
        if re.match("^(?:作业|实验|提交)(?:要求|内容|说明)", part):
            in_report = False
        if not part or re.fullmatch(r"(?:作业|实验|报告|实验报告|提交)(?:要求|内容|格式|说明|规范|入口|链接)",part):
            continue
        for phrase in re.split(r",(?=(?:截止|截至|最晚|报告|提交报告|请在|请于|下周|明天|明晚|今晚|本周|[0-9]{1,4}[月./-]|截图|命名|正文|源代码|打包|文件名|纸质版|电子版|黑白|彩色|双面|单面|装订|打印|DDL))",part,flags=re.I):
            phrase = phrase.strip(" ,:")
            if not phrase or CANCEL.search(phrase):
                continue
            if (re.search(r"截止|截至|最晚|deadline|ddl",phrase,re.I) or CHANGE.search(phrase) or DATE_PAT.search(phrase)) and not re.search(
                r"完成|附|PDF|ZIP|打印|装订|双面|单面|文件名|截图|实现|压缩|撰写|格式|写明|命名|必须|包括|包含|页|字数|源码|代码|要求|报告[需须应要]|[0-9]字|教材|习题|课本|第.+题",phrase,re.I):
                continue
            if SUBMIT.search(phrase) and not re.search(r"报告|文件|代码|作业|文档|纸质版|电子版|PDF|ZIP|问卷|报名|\.|要求|完成",phrase,re.I):
                continue
            if re.fullmatch(r"(?:.*?)(?:链接|入口|地址|网址|模板|要求见|详见|请见|见下)",phrase):
                continue
            if ID.fullmatch(phrase):
                continue
            if re.match(r"^(?:补充|注意|提醒|另|大家|还有|谢谢|收到|好)$",phrase):
                continue
            (report if in_report or REPORT.search(phrase) or re.search('打印|装订|双面|单面',phrase) else req).append(phrase)
    return req, report


def _title(text, keys):
    if len(keys) == 1:
        kind, n = next(iter(keys))
        if kind == "lab":
            return f"Lab {n}" + (" 实验报告" if REPORT.search(text) else " 实验")
        if kind == "hw":
            return f"第{n}次作业"
        return f"{kind.title()} {n}"
    clean = re.sub(r"^(?:@所有人|@全体成员|同学们|各位同学|大家好|通知|请大家|请同学们|请)[\s,:]*", "", text)
    clauses = [x.strip(" :") for x in re.split(r"[,。!;\n]", clean) if x.strip(" :")]
    title = next((x for x in clauses if re.search(r"作业|报告|问卷|论文|测验|提交|报名|填写|完成|上传",x)),clean)
    title = re.sub(r"^(?:请|大家|务必|在|于)+","",title)
    action = re.search(r"(?:提交|上交|交|上传|填写|完成)(?:实验报告|报告|作业|论文|问卷|报名表|申请表|实验指导书)",title)
    if action and (DATE_PAT.search(title) or "到" in title):
        title = action[0]
    return title[:42] or "待确认事项"


ENROLL = re.compile(r"选课|选修课(?:程)?(?:的)?(?:安排|通知|报名|补选)|课程(?:补选|退选|改选)")
TERM = re.compile(r"20\d{2}\s*[-—–~至/]+\s*(?:20)?\d{2}\s*学年(?:度)?(?:第?[一二12]学期)?")
PHASE = re.compile(r"第[一二三四1234](?:轮|阶段|次)|预选|初选|补选|退选|改选")


def _enroll_end(text, now):
    """A start or publication date alone is never an enrollment deadline."""
    raw = TERM.sub("", text).replace("第一时间","尽快")
    raw = re.split(r"[,。;\n]\s*(?=[^,。;\n]{0,28}(?:公布|公示|查询结果))",raw)[0]
    if not now or UNCLEAR.search(raw):
        return "", "选课截止时间待核对"
    dates = list(DATE_PAT.finditer(CLOCK.sub(lambda m:" "*len(m[0]),raw)))
    dates = [m for m in dates if not (m["wday"] and re.search(r"\(\s*$",raw[:m.start()]))]
    clocks = list(CLOCK.finditer(raw))
    multi = ("", "有多个时段，按通知逐轮核对选课时间")
    if len(dates)>2 or len(clocks)>2 or len(set(PHASE.findall(raw)))>1:
        return multi
    if len(dates)==2:
        a,b=dates
        mid=raw[a.end():b.start()]
        if not re.search(r"(?:至|到|[-~—–]+|截止(?:时间)?|结束时间)\s*[:为]?\s*$", mid) and not re.match(
                r"[^,。;\n]{0,16}(?:截止|前完成|结束)",raw[b.end():]):
            return multi
        try:
            begin=_resolve_date(a,now.date())
            end=_resolve_date(b,begin if b["single"] else now.date())
            if end<begin:return multi
            if begin==end and len(clocks)==2 and _time(clocks[0])>=_time(clocks[1]):return multi
        except (ValueError,OverflowError):
            return "", "选课日期无效，请核对原文"
        return _deadline(end.isoformat()+" "+raw[b.end():],now,"")
    if len(dates)==1:
        d=dates[0]
        if len(clocks)==2:
            first,last=clocks
            if first.start()<d.end() or not SPAN.fullmatch(raw[first.end():last.start()]):
                return multi
            try:
                if _time(first)>=_time(last):return multi
            except ValueError:
                return "", "选课时间无效，请核对原文"
            return _deadline(raw[d.start():first.start()]+last[0],now,"")
        if re.search(r"开始|开放|开通|启动",raw) and not re.search(r"截止|截至|关闭|结束",raw):
            return "", "仅核实到选课开始时间"
        if DUE.search(raw) or re.search(r"结束|关闭|之前|前(?:完成|选课|登录|确认|办|$|[。!,])|延至|延期至|改为|延长至",raw):
            return _deadline(raw,now,"")
    return "", "未找到明确的选课截止时间，请核对通知"


def _enroll(event,existing,text,raw,now,links):
    direct=bool(ENROLL.search(text))
    if direct and (re.search(r"我想|怎么选|咋选|谁知道|求推荐|有没有|我已经|我选了|选完了|选好啦|不用选课|无需选课",text)
                   or not (re.search(r"通知|安排|时间|提醒|务必|请|选课入口|选课系统|开放|开始|截止|报名|补选|退选|选课链接|选课网址|选课要求|补充",text)
                           or DATE_PAT.search(text) or CHANGE.search(text) or links)):
        return None
    term=TERM.search(text)
    phase=_unique(PHASE.findall(text))
    key=re.sub(r"[^0-9一二]","",term[0]) if term else ""
    stage=phase[0] if len(phase)==1 else ""
    eligible=[]
    for t in existing:
        if any(t.get(k) and t[k]!=event.get(k) for k in ("course","group","source")):continue
        is_entry=t.get("kind")=="enrollment"
        last=(t.get("history") or [{}])[-1]
        at=_stamp(last.get("at") or t.get("updated"))
        if is_entry and any(raw==h.get("text") for h in t.get("history",[])) and at and now and abs(now-at)<timedelta(days=14):
            return None
        if t.get("done") or t.get("status")=="cancelled":continue
        placeholder=is_entry and t.get("title")=="核对选修课选课通知"
        limit=timedelta(days=14) if direct else timedelta(minutes=30)
        if not placeholder and (not at or not now or not timedelta(0)<=now-at<=limit):continue
        if not placeholder and t.get("sender") and t["sender"]!=event.get("sender"):continue
        if not direct and (not event.get("sender") or t.get("sender")!=event["sender"]):continue
        if not direct and not is_entry:return None
        if not is_entry:continue
        if key and t.get("term") and t["term"]!=key:continue
        if stage and t.get("stage") and t["stage"]!=stage:continue
        eligible.append(t)
    old=eligible[0] if len(eligible)==1 else {}
    if not direct and not old:return None
    end,reason=_enroll_end(text,now)
    if old.get("deadline") and not DATE_PAT.search(TERM.sub("",text)) and not CHANGE.search(text) and not UNCLEAR.search(text):
        end,reason=old["deadline"],""
    if len(eligible)>1:reason="选课通知可能涉及多轮，请核对"
    platform=next((p for p in ("选课系统","选课平台","教务系统","教务管理系统","教务管理平台","教务平台","教务管理服务平台","一网通办")
                   if p in text),old.get("platform",""))
    url=old.get("submit_url","")
    refs={x["url"]:x for x in old.get("links",[])}
    for link in links:
        address=link["url"]
        before=re.split(r"[，,。;；!！]",raw.split(address)[0])[-1][-40:]
        if re.search(r"选课(?:系统|平台|网址|入口|链接|地址)|登录.{0,12}教务|教务(?:管理)?(?:系统|平台)|(?:选课|入口)[:：]\s*$",before) and not re.search(r"详见|通知链接|通知原文|操作指南",before):
            url=address
            link["label"]="选课入口"
        refs[address]=link
    category="选修课选课" if "选修" in text or "选修" in old.get("title","") else "完成选课"
    stage=stage or old.get("stage","")
    title=(stage+" " if stage else "")+category
    req=_unique([*old.get("requirements",[]),*re.split(r"[。\n]+",text)])
    return dict(kind="enrollment",term=key or old.get("term",""),stage=stage,id=old.get("id",""),title=title,
                course=event.get("course",""),deadline=end,platform=platform,submit_url=url,links=list(refs.values()),
                requirements=req,report=[],steps=["核对适用年级、课程范围和选课时段","按通知选课并核对结果"],
                status="review" if reason or not end else "open",notes=reason)


def extract(event: dict, existing: list[dict]) -> dict | None:
    """Make a fresh record or return the ID of exactly one unambiguous update."""
    raw = str(event.get("text") or "").strip()
    links, submit_url = _urls(raw)
    text = unicodedata.normalize("NFKC", URL.sub("", raw)).strip()
    text = NOTICE_PREFIX.sub("", text).strip()
    text = re.sub(r"已经?提交(?:者|的同学|过的|的)?(?:请|可|可以)?(?:忽略|无需重复提交|不用再交)[了。!]*", "", text).strip()
    if not text and not links:
        return None
    if QUESTION.search(text) and not re.search(r"请(?:大家|同学们)?(?:务必|按时|在)", text):
        return None
    completed = re.search(r"已提交|交完了|作业已收齐|提交成功|作业已批改|我交了|我要交|无作业|没有作业|不布置作业",text)
    assignment_notice = MATERIAL.search(text) and re.search(r"截止|截至|最迟|最晚|DDL|deadline", text, re.I)
    if (CHATTER.search(text) or completed) and not (DIRECTIVE.search(text) or assignment_notice):
        return None
    now = _stamp(event.get("at"))
    if ENROLL.search(text):
        return _enroll(event,existing,text,raw,now,links)
    if any(t.get("kind")=="enrollment" for t in existing):
        window_only=DATE_PAT.match(text) and _enroll_end(text,now)[0]
        if not re.search(r"作业|实验|报告|填报|问卷|提交|考试|报名|签到|开会|会议|论文|登记|申请|项目|上课|讲座|开讲",text) and (
                window_only or links or re.search(r"教务系统|选课系统|截止|截至|结束时间|开放时间|补充|时间为",text)):
            enriched=_enroll(event,existing,text,raw,now,links)
            if enriched:return enriched
        existing=[t for t in existing if t.get("kind")!="enrollment"]
    keys = _identity(text)
    partial = re.search(r"(?:纸质|电子)(?:版|稿|档)?(?:作业|报告)?(?:仍然?|还是|依然|照常)?"
                        r"(?:照交|照收|要交|需交|请交|必须交|要提交|请提交|需提交|必须提交|仍交)", text)
    cancel = bool(CANCEL.search(text)) and not (partial or re.search(r"不取消|未取消|取消延期|取消资格|取消报名",text))
    change = bool(CHANGE.search(text)) or cancel
    has_date = bool(DATE_PAT.search(_temporal_text(text)))
    due = bool(DUE.search(text))
    action = bool(partial or SUBMIT.search(text) or ACTION.search(text) or (due and has_date) or
                  (keys and re.search("要求|实现|撰写|完成|设计|附上",text)))
    if not keys and action:
        keys = _identity(" ".join(str(name) for name in event.get("files") or []))
    if MATERIAL.search(text) and not re.search(
        r"截止|作业要求|报告要求|请在|提交|需交|上交|请交|前交|完成|做完|填写|deadline|DDL",text,re.I):
        return None
    if change and not keys and re.search(r"会议|上课|课堂|班会|调课|场地|课程时间|座谈会",text) and not re.search(
            r"作业|报告|提交|截止|任务",text):
        return None
    date_only = has_date and not re.search(r"上课|会议|发布|已发|发的|打卡|直播|开会|课堂|课程|下课|讲课|培训|开讲|讲座",text) and (
        len(CLOCK.sub("", DATE_PAT.sub("",text)).strip(" ，,。!前晚早")) <= 1)
    if not keys and not action and not change and not due and not SUPPLEMENT.search(text) and not links and not date_only:
        return None
    followup = bool(SUPPLEMENT.search(text) or due or SUBMIT.search(text) or links or date_only)
    if not keys and re.search("另一个|另一项|另外一项|新作业|新的作业|再布置|还有一项|另一份", text):
        followup = False
    old, conflict = _match(existing,event,keys,now,followup,change)
    if len(keys) > 1:
        old, conflict = None, "包含多项作业，请分开核对"
    if not old and not action and not change and not (keys and has_date):
        return None
    if cancel and not old and not keys and not conflict and (
            re.search("不用|不必|不需要|无需|不再", text) or not re.search("作业|实验|任务|报告|考试|测验",text)):
        return None
    if change and not old and not (action or keys or re.search("作业|实验|任务|报告|考试|测验|截止",text) or conflict):
        return None
    if old and not keys and action and not change:
        category = re.search(r"问卷|报名|登记|填报|签到|论文|申请表|读书笔记|心得体会",text)
        if category and category[0] not in old.get("title",""):
            old = None
    if old and date_only and old.get("deadline"):
        return None
    prior = old or {}
    title = prior.get("title") or _title(partial[0] if partial and CANCEL.search(text) else text, keys)
    deadline, reason = _deadline(text,now,prior.get("deadline",""))
    if not deadline and prior.get("deadline") and not change:
        deadline = prior["deadline"]
    platform = next((name for name,pat in PLATFORMS if re.search(pat,text+" "+submit_url,re.I)),prior.get("platform",""))
    submit_url = submit_url or prior.get("submit_url","")
    merged_links = {l["url"]:dict(l) for l in prior.get("links",[]) if isinstance(l,dict) and l.get("url")}
    for link in links:
        if link["url"] not in merged_links or link["label"] != "参考链接":
            merged_links[link["url"]] = link
    req, report = _details(text)
    requirements = _unique([*prior.get("requirements",[]),*req])
    report = _unique([*prior.get("report",[]),*report])
    notes = [conflict, reason]
    if not prior and change:
        notes.append("未定位原任务，需人工核对变更")
    if not deadline and not reason:
        notes.append("未明确截止时间")
    if not prior and re.search(r"(?:见附件|详见|见图|如图|见文件|见群文件)",text):
        notes.append("请核对原附件，文字可能不完整")
    if not now:
        notes.append("缺少消息时间")
    status = "review" if any(notes) else "open"
    if cancel and prior:
        status, notes = "cancelled", ["已根据通知取消"]
        deadline = prior.get("deadline","")
    steps = _unique(requirements+report)
    if not steps:
        steps = [title]
    if not cancel and (platform or submit_url or SUBMIT.search(text) or prior.get("steps")):
        if platform.startswith("线下交给"):
            steps.append(platform)
        elif platform or submit_url:
            steps.append(f"通过{platform or '提交入口'}提交并核对结果")
        elif SUBMIT.search(text) or "提交并核对结果" in prior.get("steps",[]):
            steps.append("提交并核对结果")
    return dict(id=prior.get("id",""),title=title,course=event.get("course") or prior.get("course",""),
                deadline=deadline, platform=platform,submit_url=submit_url,requirements=requirements,
                report=report,links=list(merged_links.values()),notes="；".join(_unique(notes)),
                status=status,steps=_unique(steps))

_DELIVERY = re.compile(r'(纸质|电子)(?:版|稿|档|报告|作业|材料)')


def _submission_parts(raw, marks, clock):
    """Only split two independent, dated instructions with explicit labels."""
    if (len(marks)!=2 or marks[0][1]==marks[1][1] or not clock or
            QUESTION.search(raw) or CANCEL.search(raw) or ENROLL.search(raw) or
            re.search(r'任选|二选一|或(?:者)?(?:纸质|电子)|不必|无需|不用|不用再|免交|暂缓|取消|不交|不提交',raw)):
        return []
    header=raw[:marks[0].start()].strip(' ，,：:。；;\n')
    if len(header)>160 or URL.search(header) or DATE_PAT.search(header):return []
    if not re.search(r'作业|报告|材料|论文|提交|上交|交给|上传|截止',raw):return []
    result=[]
    for m,stop in zip(marks,[marks[1].start(),len(raw)]):
        block=raw[m.start():stop].strip(' ，,；;\n')
        clean=unicodedata.normalize('NFKC',URL.sub('',block))
        deadline,reason=_deadline(clean,clock,'')
        if not deadline or (reason and '时刻未明确' not in reason):return []
        if not re.search(r'交|发给|上传|提交|收取|截止|截至|收齐|最晚|前|上报|交给|收集|[版稿档]:',clean):return []
        result.append((m[1]+'版',header,block,deadline))
    return result


def extract_many(event,existing):
    """One original event can carry separate printed and electronic submissions."""
    raw=event['text']
    marks=list(_DELIVERY.finditer(raw))
    formats={m[1]+'版' for m in marks}
    parts=_submission_parts(raw,marks,_stamp(event.get('at')))
    if parts:
        tasks=[]
        for medium,header,block,deadline in parts:
            scoped=[t for t in existing if t.get('medium')==medium]
            text=(header+'\n'+block).strip()
            task=extract(dict(event,text=text),scoped)
            if not task or task['deadline']!=deadline or task.get('status')=='cancelled':break
            base=task['title']
            if not task.get('id') and header and not _identity(header):
                base=re.sub(r'(?:的?提交要求|的?提交方式|的?提交时间|的?上交时间)$','',header) or base
            if medium not in base:base=base[:55]+' · '+medium
            task.update(medium=medium,title=base)
            if medium=='纸质版' and not task['platform']:
                recipient=re.search(r'(?:交给?|递交给|上交给|交至|由)(学委|学习委员|班长|课代表)',block)
                if recipient:task['platform']='线下交给'+recipient[1]
            # Dates belong to the editable deadline and the immutable evidence.
            # Repeating them in the checklist would leave a stale instruction after an extension.
            instruction='提交'+medium
            if task['platform'].startswith('线下交给'):instruction='将纸质版'+task['platform'][2:]
            elif task['platform']:instruction='通过'+task['platform']+instruction
            task['requirements']=_unique([*task['requirements'],instruction])
            if header and header in task['report']:task['report'].remove(header)
            if header and header in task['steps']:task['steps'].remove(header)
            if medium=='纸质版' and task['platform'].startswith('线下交给'):
                task['steps']=_unique([s for s in task['steps'] if s!='提交并核对结果']+[task['platform']])
            if not task['steps']:task['steps']=[instruction]
            tasks.append(task)
        if len(tasks)==2:return tasks
    # Separately numbered tasks need their own action, key, and unambiguous deadline.
    if (not marks and not ENROLL.search(raw) and not QUESTION.search(raw) and
            not CHANGE.search(raw) and not re.search(r'二选一|任选|或(?:者)?交|选做',raw)):
        lines=[line.strip() for line in re.split(r'[；;\n]',raw) if line.strip()]
        if 2<=len(lines)<=6 and all(len(_identity(line))==1 and
                (SUBMIT.search(line) or DUE.search(line)) and DATE_PAT.search(line) for line in lines):
            if len(set.union(*(_identity(line) for line in lines)))==len(lines):
                tasks=[extract(dict(event,text=line),existing) for line in lines]
                if all(t and t.get('deadline') and t['status']=='open' for t in tasks):
                    return tasks
    prior=existing
    medium=next(iter(formats)) if len(formats)==1 else ''
    if medium:
        prior=[t for t in existing if not t.get('medium') or t['medium']==medium]
    elif len(formats)>1:
        prior=[t for t in existing if not t.get('medium')]
    task=extract(event,prior)
    if not task:return []
    old=next((t for t in prior if t['id']==task.get('id')),{})
    if old.get('medium'):
        task['medium']=old['medium']
        if not medium and (CHANGE.search(raw) or CANCEL.search(raw)) and any(
                t.get('medium') and t['medium']!=old['medium'] and
                t.get('history',[{}])[0].get('text')==old.get('history',[{}])[0].get('text')
                for t in prior if t.get('history') and old.get('history')):
            task=extract(event,[]) or dict(task,id='',deadline='')
            task.update(status='review',notes='变更未说明适用于纸质版还是电子版，请核对原文')
    elif medium:task['medium']=medium
    if len(formats)>1 and len(list(DATE_PAT.finditer(URL.sub('',raw))))>1:
        # A competing date must never silently overwrite either version.
        task.update(id='',deadline='',status='review',notes='电子版与纸质版的时间未能一一对应，请核对原文')
    return [task]

