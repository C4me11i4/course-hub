"""Pure deadline audit for synthetic notices. No scheduler, system clock or network."""
from datetime import datetime,date,time,timedelta
from pathlib import Path
import argparse,json,re,sys,unicodedata
sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT.parent/'coursehub'))
import extract as old

ZONE='Asia/Shanghai'
TZ=old.BJT   # Shanghai, limited modern window. No machine timezone or online tzdata.
SHIFT=re.compile(r'(顺延|延期|延长|延后|延迟|推迟|提前)\s*了?\s*('+old.NUM+r')\s*(天|周|小时)')
RANGE=re.compile(r'\s*(?:至|到|[-~—–]+)\s*')
STAMP=re.compile(r'20\d\d-\d\d-\d\d[T ]\d\d:\d\d(?::\d\d)?(?:Z|[+-]\d\d:\d\d)')
class Review(Exception):
    def __init__(self,status,reason):self.status,self.reason=status,reason

def hold(code):raise Review('ambiguous',code)
def conflict(code):raise Review('conflict',code)

def instant(raw):
    if not isinstance(raw,str) or not STAMP.fullmatch(raw):hold('aware_time_required')
    try:t=datetime.fromisoformat(raw).astimezone(TZ)
    except (ValueError,OverflowError):hold('invalid_timestamp')
    if not 2000<=t.year<=2098:hold('unsupported_year')
    return t

def stamp(t):
    if t is None:return None
    return t.isoformat(timespec='seconds')

def normalize(text):
    return unicodedata.normalize('NFKC',text).strip()

def check(text,at,previous=None,source='synthetic'):
    """previous is an explicitly linked original deadline, never an import timestamp."""
    result=dict(status='ambiguous',source=source,zone=ZONE,zone_basis='fixed +08:00 (2000-2098)',
                sent_at=None,previous=None,deadline=None,interval=None,evidence=[],review=True)
    def evidence(kind,token,parsed=None,role='target'):
        result['evidence'].append(dict(kind=kind,token=token,value=parsed,role=role))
    try:
        base=instant(at)
        result['sent_at']=stamp(base)
        if not isinstance(text,str) or not text.strip() or len(text)>500:hold('invalid_text')
        s=normalize(text)
        if re.search(r'撤回|撤销|作废|取消|删除了消息|无需提交|不用交',s):hold('withdrawal_requires_link')
        if re.search(r'不是|并非|请勿|不要交|不要提交|不能交|不得提交|并不截止|无需上交|不必交|不再提交',s):
            hold('negated_instruction')
        if re.search(r'暂定|待定|另行通知|可能|待确认|待通知|或|二选一|大约|左右|[?…]|\.\.\.',s):hold('uncertain_or_alternative')
        if re.search(r'UTC|GMT|美东|纽约|伦敦|东京|香港时间|当地时间|[0-9]Z\b|\+\d\d:\d\d\b|T\d\d:\d\d-\d\d:\d\d',s,re.I):
            hold('unsupported_zone_in_body')
        if re.search(r'上周|上星期|昨天|昨晚|前天|工作日|节假日|放假后|下次课|课前|课后|开学后|周末|周内|下旬|月底|除夕|农历|明年(?!元旦|\d+月)',s):
            hold('unsupported_calendar_context')
        if re.search(r'\d:\d\d:\d|(?<!\d)\d{1,2}:\d(?!\d)|\d{3,}:|\d:\d{3,}',s):
            hold('unsupported_clock_format')
        s=old._temporal_text(s)
        # The shared NUM pattern accepts Chinese and Arabic numbers. Separate 周三14:00.
        s=re.sub(r'((?:周|星期|礼拜)[一二三四五六日天1-7])(?=\d{1,2}[:点时])',r'\1 ',s)
        if re.search(r'(?<!\d)\d{2,4}年',s) and re.search(r'(?<!\d)(?!20\d\d年)\d{2,4}年',s):
            hold('unsupported_year')
        if previous is not None:
            prior=instant(previous)
            result['previous']=stamp(prior)
        else:prior=None
        def parse_date(m,role):
            token=m[0]
            if m['single'] and not m['mshift']:hold('missing_month')
            d=old._resolve_date(m,base.date())
            kind='relative'
            if m['day'] or m['ed']:
                kind='absolute'
                if not any(m[x] for x in ('year','yearword','ey')):
                    if base.month==12 and d.month==1:
                        d=d.replace(year=base.year+1)
                        kind='december_to_january'
                    elif d.year!=base.year or (base.month==1 and d.month==12) or d<base.date():
                        evidence('year_unspecified',token,d.isoformat(),role)
                        hold('year_uncertain')
                    else:kind='inferred_current_year'
            if m['wday'] or m['ewd']:kind='weekday'
            if not 2000<=d.year<=2098:hold('unsupported_year')
            evidence(kind,token,d.isoformat(),role)
            return d

        def clock(m,role,inherit=None):
            p=m['period'] or inherit
            raw=old._number(m['h'] or m['eh'])
            if p in ('今晚','明晚','晚','晚上','晚间') and raw==12:hold('midnight_ambiguous')
            if not (p or m['ampm'] or m['em']) and 1<=raw<=12 and ':' not in m[0]:
                hold('missing_am_pm')
            if p in ('凌晨','上午','早','今早','明早','早上') and raw>12:conflict('clock_period_mismatch')
            if p in ('今晚','明晚','晚','晚上','晚间') and raw in (0,13,14,15,16):conflict('clock_period_mismatch')
            h,mi=old._time(m,inherit)
            if not(0<=h<=24 and 0<=mi<60) or (h==24 and mi):conflict('invalid_clock')
            evidence('clock',m[0].strip(),f'{h:02d}:{mi:02d}',role)
            return timedelta(hours=h,minutes=mi)

        def point(segment,role='target',inherited_day=None,inherited_period=None,inherit_clock=False):
            dates=list(old.DATE_PAT.finditer(segment))
            clocks=list(old.CLOCK.finditer(segment))
            ds=[]
            for m in dates:
                if (m['wday'] or m['ewd']) and not (m['wmod'] or m['emod']):
                    if not ds:hold('unspecified_week')
                    weekday=old._resolve_date(m,base.date()).weekday()
                    evidence('weekday_check',m[0],weekday+1,role)
                    if ds[-1].weekday()!=weekday:conflict('weekday_disagrees')
                    continue
                ds.append(parse_date(m,role))
            if len(set(ds))>1:
                if re.search(r'发布|开放|开课|通知时间|开始|布置|另一个|分别',segment):
                    hold('multiple_contexts')
                conflict('dates_disagree')
            day=ds[0] if ds else inherited_day
            if not day:hold('missing_date')
            if len(clocks)>1:hold('multiple_clocks')
            if not clocks:
                if inherit_clock and prior:
                    evidence('previous_clock','时间不变',prior.strftime('%H:%M'),role)
                    return datetime.combine(day,prior.timetz()),None
                hold('missing_clock')
            c=clocks[0]
            period=inherited_period
            if not period and not c['period']:
                for token in ('今晚','明晚','明早','今早'):
                    if token in segment:period=token
            delta=clock(c,role,period)
            return datetime.combine(day,time(),TZ)+delta,c['period'] or period

        moves=list(old.MOVE_TO.finditer(s))
        shifts=list(SHIFT.finditer(s))
        if len(moves)>1 or len(shifts)>1:hold('multiple_changes')
        shift=shifts[0] if shifts else None
        change=moves[0] if moves else None
        target=s
        if change:
            left,target=s[:change.start()],s[change.end():]
            if old.DATE_PAT.search(left):
                prior_in_message,_=point(left,'original')
                if prior and prior!=prior_in_message:conflict('prior_mismatch')
                prior=prior_in_message
                result['previous']=stamp(prior)
            if not prior:hold('unlinked_change')
        elif old.CHANGE.search(s) and not shift:hold('unlinked_change')
        shifted=None
        if shift:
            if not prior:hold('missing_previous')
            amount=old._number(shift[2])
            if amount<=0:hold('invalid_shift')
            hours=amount*{'小时':1,'天':24,'周':168}[shift[3]]
            shifted=prior+timedelta(hours=hours*(-1 if shift[1]=='提前' else 1))
            evidence('offset',shift[0],stamp(shifted))
            if not change:target=s[:shift.start()]+s[shift.end():]
        if shifted and not old.DATE_PAT.search(target):
            if old.CLOCK.search(target) or change:hold('incomplete_change')
            due=shifted
            rule='relative_shift'
        else:
            dates=list(old.DATE_PAT.finditer(target))
            clocks=list(old.CLOCK.finditer(target))
            ranges=[]
            if len(clocks)==2:
                l,r=clocks
                if RANGE.fullmatch(target[l.end():r.start()]):
                    ranges=[(l.end(),r.start())]
                elif len(dates)>=2:
                    for m in dates[1:]:
                        if l.end()<=m.start()<=r.start() and RANGE.fullmatch(target[l.end():m.start()]):
                            ranges.append((l.end(),m.start()))
            if len(ranges)==1:
                a,b=ranges[0]
                start,p=point(target[:a],'start')
                same_day=not old.DATE_PAT.search(target[b:])
                due,_=point(target[b:],'end',start.date(),p if same_day else None)
                if due<=start:
                    if same_day and start.hour>=18 and due.hour<8:hold('overnight_unmarked')
                    conflict('reversed_interval')
                result['interval']=dict(start=stamp(start),end=stamp(due))
                rule='interval_end'
            else:
                if len(clocks)<2 and any(RANGE.fullmatch(target[a.end():b.start()])
                                         for a,b in zip(dates,dates[1:])):
                    hold('incomplete_interval')
                due,_=point(target,inherit_clock='时间不变' in target)
                rule='explicit_change' if change else 'calendar'
            if shifted and due!=shifted:conflict('shift_disagrees')
        if prior and change:
            if re.search('延|推迟',change[0]) and due<=prior:conflict('extension_not_later')
            if '提前' in change[0] and due>=prior:conflict('advance_not_earlier')
        if not 2000<=due.year<=2098:hold('unsupported_year')
        if due<=base:hold('not_after_message')
        result.update(status='resolved',deadline=stamp(due),reason=rule,review=False)
    except Review as e:
        result.update(status=e.status,reason=e.reason)
    except (OverflowError,ValueError,IndexError,KeyError):
        result.update(status='conflict',reason='invalid_date_or_time')
    return result

def main():
    a=argparse.ArgumentParser(description='Offline synthetic deadline audit')
    a.add_argument('--at',required=True)
    a.add_argument('--text',required=True)
    a.add_argument('--previous')
    a.add_argument('--source',default='synthetic')
    print(json.dumps(check(**vars(a.parse_args())),ensure_ascii=False,indent=2))
if __name__=='__main__':main()
