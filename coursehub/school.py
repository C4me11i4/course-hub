"""SCUT public listings only. Never include private parameters, cookies or local data."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from html import unescape
from urllib.request import build_opener, HTTPRedirectHandler, Request
import json
import re
from .core import BJ, now

HOME='https://jw.scut.edu.cn/zhinan/cms/index.do'
FEED='https://jw.scut.edu.cn/zhinan/cms/article/v2/findInformNotice.do'
ARTICLE='https://jw.scut.edu.cn/zhinan/cms/article/view.do?type=posts&id='
SITE='https://www2.scut.edu.cn'
SOURCES={
    '本科生院':HOME,
    '未来技术学院 · 本科事务':SITE+'/ft/30245/list.htm',
    '未来技术学院 · 教务':SITE+'/ft/jwtz/list.htm',
    '未来技术学院 · 学院事务':SITE+'/ft/29758/list.htm',
    '国际校区 · 教研':SITE+'/gzic/30307/list.htm',
    '国际校区 · 校区事务':SITE+'/gzic/30283/list.htm',
    '国际校区 · 海外学习':SITE+'/gzic/hwxx/list.htm',
    '学生工作部':SITE+'/student/xxgg/list.htm',
    '学生资助中心':SITE+'/aid/tzgg/list.htm',
    '数学学院':SITE+'/math/6976/list.htm',
}

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None

def read(req):
    with build_opener(NoRedirect()).open(req,timeout=7) as r:
        raw=r.read(1024001)
    if len(raw)>1024000:raise ValueError('页面过大')
    return raw.decode('utf-8-sig')

def fetch():
    body=b'category=0&tag=&keyword=&pageNum=1&pageSize=60'
    req=Request(FEED,body,{'Referer':HOME,'Content-Type':'application/x-www-form-urlencoded'})
    data=json.loads(read(req))
    if not isinstance(data.get('list'),list) or data.get('success') is False or not data['list']:
        raise ValueError('公告列表暂不可用')
    return data['list']

LINK=re.compile(r'<a\b([^>]{0,1500})>(.{0,2400}?)</a\s*>',re.I|re.S)
ATTR=re.compile(r"""(?:^|\s)(href|title)\s*=\s*(["'])(.*?)\2""",re.S|re.I)
PATH=re.compile(r'/(ft|gzic|student|aid|math)/(\d{4})/(\d{2})(\d{2})/c\d+a(\d+)/page\.htm')
def plain(value):
    return ' '.join(unescape(re.sub(r'<[^>]*>',' ',value)).split())

def listing(name,html):
    """Parse only public links on the expected site. Never follow a link from the HTML."""
    section=SOURCES[name].split('/')[3]
    rows=[]
    for attrs,body in LINK.findall(html):
        fields={k.lower():v for k,_,v in ATTR.findall(attrs)}
        path=fields.get('href','').removeprefix(SITE)
        match=PATH.fullmatch(path)
        if not match or match[1]!=section:continue
        paragraph=re.search(r'<p\b[^>]*>(.*?)</p>',body,re.S|re.I)
        title=plain(fields.get('title') or (paragraph[1] if paragraph else body))
        if not title:continue
        rows.append(dict(id='article-'+match[5],url=SITE+path,title=title,
                         createTime='.'.join(match.group(2,3,4))))
    if not rows:raise ValueError('无法解析公告列表')
    return rows

SKIP=re.compile('教务员|报送|征集|开课计划|课程申报|教师|研究生|选课培训|拟录|公示|拟聘|招聘|博士|硕士|辅导员|学工干部|值班|岗位|报备|获奖名单|评审结果|录取名单|推免|津贴|职称|毕业生|教学竞赛|新生|招生简章|教职工|同意.{0,30}转专业|提交.{0,25}课程成绩')
LABELS=[
    ('选课',r'选课|补选|退改选|退选|跨学院选修|课程停开|停开的通知|课程.{0,6}调停'),
    ('数学建模',r'数学建模|数模竞赛|MCM/ICM'),
    ('考试',r'计算机等级考试|大学英语四|四六级|CET[-46]|期末考试|补考|缓考|考试安排|考场变更'),
    ('教学',r'重修|教材征订|学籍注册|本科生注册|转专业|课程安排|学分认定|工程创新训练|工程训练|实习安排|实习报名|体质测试|体测|教学安排|停课|调课'),
    ('学生事务',r'助学金|奖学金|助学贷款|困难学生|资助申请|救助申请|勤工助学|返校安排|假期留校|留校申请|宿舍搬迁|本科生住宿|本科生.{0,20}(?:留校|返校)|放假安排'),
    ('交流',r'境.{0,3}外.{0,15}交流|交流学习|交换生|交换学习|海外学习'),
    ('竞赛',r'大学生数学竞赛|(?:大数据|计算机设计|人工智能|智能体|程序设计|创新创业).{0,12}(?:竞赛|大赛)')]
def category(title):
    if SKIP.search(title) or re.search('名单|做好.*期末考试工作',title):return ''
    if re.search(r'20\d\d级',title) and '2025级' not in title:return ''
    for label,pattern in LABELS:
        if re.search(pattern,title,re.I):return label
    return ''

def candidates(rows,day=None,source='本科生院'):
    day=day or datetime.now(BJ).date()
    for r in rows:
        if not isinstance(r,dict):continue
        ident=str(r.get('id',''))
        title=plain(str(r.get('title','')))
        try:date=datetime.strptime(r.get('createTime',''),'%Y.%m.%d').date()
        except (TypeError,ValueError):continue
        if source=='本科生院':
            if not re.fullmatch('[0-9a-fA-F]{32}',ident) or str(r.get('tag'))=='5':continue
            url=ARTICLE+ident
        else:
            url=str(r.get('url',''))
            path=PATH.fullmatch(url.removeprefix(SITE))
            if not url.startswith(SITE+'/') or not path or ident!='article-'+path[5]:continue
        label=category(title)
        if not label or len(title)>180:continue
        # Long advance notices are common for modelling and final exams.
        horizon=40 if '期末考试' in title else {'数学建模':60,'选课':14}.get(label,21)
        if not day-timedelta(days=horizon)<=date<=day:continue
        yield dict(id=ident,date=date.isoformat(),source=source,topic=label,title=title,url=url)

DAY=r'(?:20\d\d年)?\d{1,2}月\d{1,2}日'
DATE=DAY+r'(?:[012]?\d:\d\d)?'
DEADLINE=re.compile(r'(?:报名|选课|申请|提交|填报|办理)(?:截止(?:时间|日期)?|(?:时间)?截至)(?:为|是)?[：:]?(?P<end>'+DATE+r')')
# Official enrollment prose can mix weekdays, day parts and 24-hour times.
SLOT=(r'('+DAY+r')(?:\((?:周|星期)([一二三四五六日天])\))?'
      r'(?:(上午|中午|下午)?(\d{1,2})(?::(\d\d)|时(?:(\d{1,2})分)?))?')
PERIOD=r'(?P<start>'+SLOT+r')(?:至|到|[-—~～])(?P<end>'+SLOT+r')'
WINDOW=re.compile(r'(?:(?:报名|选课|申请|办理)时间(?:为|是)?[：:]?|选课将于)'+PERIOD+r'(?:进行)?')
MORE_PERIOD=re.compile(r'[，,；;、。](?:或|及|和)?(?:第[一二三四1-4]轮|'+PERIOD+r')')

def window(text):
    """Only use one unambiguous, explicitly labelled period. Never treat an exam as a deadline."""
    text=re.sub(r'\s+','',text).translate(str.maketrans('：（）',':()'))
    found=set()
    def stamp(raw,year=''):
        day,weekday,period,hour,minute,zh_minute=re.fullmatch(SLOT,raw).groups()
        if '年' not in day:
            if not year:raise ValueError
            day=year+'年'+day
        d=datetime.strptime(day,'%Y年%m月%d日')
        if weekday and weekday.replace('天','日')!='一二三四五六日'[d.weekday()]:raise ValueError
        if not hour:return d.date().isoformat()
        h=int(hour)
        if (period=='中午' and h in (1,2)) or (period=='下午' and 0<h<12):h+=12
        if ((period=='上午' and h>12) or (period=='中午' and not 11<=h<=14)
                or (period=='下午' and h<12)):
            raise ValueError
        return d.replace(hour=h,minute=int(minute or zh_minute or 0)).strftime('%Y-%m-%d %H:%M')
    for pattern in [DEADLINE,WINDOW]:
        for match in pattern.finditer(text):
            tail=text[match.end():]
            if tail and tail[0] not in '。；！,，;、)前截至.(':return {}
            if re.match(r'[(，,](?:暂定|待定|待确认)',tail) or MORE_PERIOD.match(tail):return {}
            try:
                start=stamp(match['start']) if pattern is WINDOW else ''
                end=stamp(match['end'],start[:4])
            except ValueError:return {}
            if start and end<=start:return {}
            found.add((start,end))
    if len(found)!=1:return {}
    start,end=found.pop()
    return dict(starts=start,deadline=end)

def detail(item):
    # URLs here have been built from a strict public article path or a 32-hex CMS id.
    # Verify the address again independently. No attachments, embedded URLs or scripts.
    url=item['url']
    if not ((url.startswith(SITE+'/') and PATH.fullmatch(url[len(SITE):])) or
            (url.startswith(ARTICLE) and re.fullmatch('[0-9a-fA-F]{32}',url[len(ARTICLE):]))):
        return {}
    try:
        raw=read(url)
        raw=re.sub(r'<(script|style)\b[^>]*>.*?</\1\s*>','',raw,flags=re.I|re.S)
        text=''.join(plain(raw).split())
        if ''.join(item['title'].split()) not in text:return {}
        if re.search(r'适用对象[：:]?五山校区、大学城校区',text) and '广州国际校区' not in text.split('适用对象',1)[1][:58]:
            return dict(outside=True)
        return dict(inspected=True,**window(text))
    except Exception:return {}

def scan_source(source,day):
    try:
        rows=fetch() if source=='本科生院' else listing(source,read(SOURCES[source]))
        return list(candidates(rows,day,source)),len(rows)
    except Exception:
        return [],0

def scan(previous=None,day=None):
    """Return the per-list result and reuse last-known links only on a failed source."""
    day=day or datetime.now(BJ).date()
    prior={s['name']:s for s in (previous or {}).get('sources',[])}
    sources=[]
    records=[]
    ids=set()
    titles=set()
    stamp=now()
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs={name:pool.submit(scan_source,name,day) for name in SOURCES}
        for name,job in jobs.items():
            rows,n=job.result()
            last=stamp if n else prior.get(name,{}).get('lastOk','')
            sources.append(dict(name=name,url=SOURCES[name],read=n,matched=len(rows),ok=bool(n),lastOk=last))
            if not n:
                rows=[dict(item,stale=True) for item in (previous or {}).get('items',[])
                      if item['source']==name and item['date']>=(day-timedelta(days=60)).isoformat()]
            for item in rows:
                key=re.sub(r'\s+','',item['title'])
                if item['id'] in ids or key in titles:continue
                ids.add(item['id'])
                titles.add(key)
                records.append(item)
    records.sort(key=lambda v:v['date'],reverse=True)
    with ThreadPoolExecutor(max_workers=2) as pool:
        pending=[v for v in records if not v.get('stale')][:10]
        for item,info in zip(pending,pool.map(detail,pending)):item.update(info)
    records=[v for v in records if not v.get('outside')]
    count=sum(s['ok'] for s in sources)
    return dict(ok=bool(count),at=stamp,success=count,total=len(sources),sources=sources,
                matched=sum(not item.get('stale') for item in records),items=records,added=0)

def auto(entry):
    if entry.get('stale'):return False
    today=datetime.now(BJ).date().isoformat()
    if entry.get('deadline') and entry['deadline'][:10]<today:return False
    if entry['topic']=='选课':return True
    if entry['topic']=='数学建模' and entry.get('deadline'):return True
    # Older or optional public notices remain available without creating outdated tasks.
    if entry['date']<(datetime.now(BJ).date()-timedelta(days=14)).isoformat():return False
    return (entry['topic']=='数学建模' and bool(re.search('报名|组队|补充|变更|延期',entry['title']))
            or bool(re.search('期末考试.{0,8}(?:时间|安排|调整|变更)|考场变更|缓考申请|重修报名|体测安排|工程创新训练.{0,6}安排',entry['title'])))

def add_notices(data,entries):
    added=0
    with data.lock,data.db:
        tasks=data.tasks()
        known={t.get('officialId') for t in tasks}
        for entry in entries:
            ident=entry['id']
            if ident in known or any(entry['url'] in [ref.get('url') for ref in t.get('links',[])] for t in tasks):
                continue
            known.add(ident)
            source=entry['source']
            topic=entry['topic']
            enroll=topic=='选课'
            task=dict(id='scut-'+ident,officialId=ident,kind='school' if enroll else 'campus',
                      course='班级通知' if enroll else topic,source=source,title=entry['title'],
                      group='',sender='',deadline=entry.get('deadline',''),starts=entry.get('starts',''),status='review',done=False,
                      platform='教务管理系统' if enroll else '学校官网',submit_url='',updated=now(),checked=[],report=[],
                      requirements=['打开学校原文，确认本人适用的年级、院系、办理时段与操作路径。'],
                      steps=['确认是否适用','核对公告中的具体安排'],notes=('日期从公告正文提取，请核对时间和个人资格。' if entry.get('deadline') else '尚未确认截止时间、班级补充要求或个人资格。'),
                      links=[dict(label='学校公告原文',url=entry['url']),dict(label='公告列表',url=SOURCES[source])],
                      history=[dict(source=source,text=entry['title'],at=entry['date'],summary=True)])
            data.save(task)
            added+=1
    return added
