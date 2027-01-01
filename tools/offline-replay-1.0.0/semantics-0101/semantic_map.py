"""Bounded synthetic semantic adapter. No write-back, messaging, accounts or external inputs."""
from collections import defaultdict
from datetime import datetime
from pathlib import Path
import sys,re,json,itertools
sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT),str(ROOT.parent/'guarded-0101')]
import guarded as g
from fiction import CASES,Message

IDENTITY=r'(?P<term>20\d\d年[春秋]季学期)《(?P<course>雾岛制图)》(?P<stage>第[一二三]轮)选课(?P<matter>报名|资格确认)'
NOTICE=re.compile(IDENTITY+r'，截止(?P<end>[^。]+)。(?P<tail>.*)')
CONDITIONAL=re.compile(r'若仍有名额，(?P<stage>第[一二三]轮)选课报名将于(?P<start>[^。]+)开始。')
QUESTION=re.compile(r'[?？]|是否|怎么|能否|何时|什么时候|吗|有没有|哪[个里]|可否')
JOBS={'绘制星图','校对风表','上传色卡'}
ROLES={'self','guide','board'}

def event(m):
    g.base.require(type(m) is Message and m.room in {'sim-room','sim-other'} and
                   re.fullmatch(r'sim-e[0-9]{1,4}',m.uid) and m.role in ROLES,'synthetic_only')
    return g.base.Event(m.room,'sim-feed',m.role,m.uid,m.at,'original',data=m.text)

def ordered(events):
    """Restore in RAM through the previous runner and compare its decisions with pure replay."""
    rooms=defaultdict(list)
    for m in events:rooms[m.room].append(event(m))
    expect={(s,*k):v for s,es in rooms.items() for k,v in g.resolve(es).items()}
    with g.original.Memory() as db:
        db.append('fiction',list(itertools.chain.from_iterable(rooms.values())))
        db.save()
        actual=g.original.shadow.flatten(db.read(cold=True))
        g.base.require(actual==expect,'snapshot_mismatch')
    return actual

def date_check(text,m,role):
    result=g.guard.check(text,m.at,source=m.room+'/'+m.uid+'/'+role)
    if result['status']=='resolved':return result['deadline']
    return None

def identity(parts):
    return (parts['course'],parts['term'],parts['stage'],parts['matter'])

def title(key):
    course,term,stage,matter=key
    return f'{term}《{course}》{stage}选课{matter}'

def task_key(room,label):
    known=re.fullmatch(IDENTITY,label)
    if known:return (room,*identity(known))
    if label in JOBS:return (room,'job',label)
    return None

def run(events):
    events=tuple(events)
    decisions=ordered(events)
    entries=defaultdict(set)
    for m in events:entries[m.room,m.uid].add(m)
    tasks={}
    windows={}
    reviews=[]
    ignored=[]
    closures=[]
    rejected=set()
    timeline=[]
    def review(m,reason):reviews.append(dict(room=m.room,uid=m.uid,reason=reason))
    for (room,uid),variants in sorted(entries.items()):
        if decisions[room,'sim-feed',uid].reason=='collision':
            reviews.append(dict(room=room,uid=uid,reason='id_conflict'))
            for v in variants:
                timeline.append((datetime.fromisoformat(v.at),None))
        else:
            m=next(iter(variants))
            timeline.append((datetime.fromisoformat(m.at),m))
    def add(m,label,deadline=None):
        k=task_key(m.room,label)
        if not k:
            review(m,'unknown_item')
            return None
        if k in tasks:
            if tasks[k]['deadline']!=deadline:
                review(m,'deadline_conflict')
                rejected.add(k)
            return k
        enrollment=len(k)==5
        task=dict(label=label,room=m.room,source=m.uid,deadline=deadline,status='open',
                  kind='enrollment' if enrollment else 'job')
        if enrollment:
            task.update(course=k[1],term=k[2],stage=k[3],matter=k[4],registration_result=None)
        tasks[k]=task
        return k

    def note(m):
        match=NOTICE.fullmatch(m.text)
        if match:
            label=title(identity(match))
            end=date_check(match['end'],m,'deadline')
            if not end:
                review(m,'deadline_uncertain')
                return None
            k=add(m,label,end)
            if match['tail']:
                extra=CONDITIONAL.fullmatch(match['tail'])
                start=date_check(extra['start'],m,'conditional_start') if extra else None
                if not start or start<end or extra['stage']==match['stage']:
                    review(m,'conditional_uncertain')
                    return None
                other=title((match['course'],match['term'],extra['stage'],'报名'))
                wkey=task_key(m.room,other)
                if wkey in windows and windows[wkey]['starts_at']!=start:
                    review(m,'conditional_conflict')
                else:
                    windows[wkey]=dict(room=m.room,label=other,starts_at=start,deadline=None,
                                      condition='若仍有名额',active=False,source=m.uid)
                return None
            return ('single',[k])
        if m.text.startswith('登记任务：'):
            for label in m.text[5:].rstrip('。').split('、'):add(m,label)
            return None
        review(m,'notice_unmapped')
        return None

    def reference(m):
        s=m.text.rstrip('。')
        if s.startswith('待办清单：'):
            keys=[]
            for i,part in enumerate(re.split(r'[；;\n]',s[5:]),1):
                part=part.strip()
                if QUESTION.search(part):
                    ignored.append((m.uid,i))
                    continue
                hit=re.fullmatch(r'(?:[①②③④⑤]|[1-9][.、])\s*(.+?)。?',part)
                k=task_key(m.room,hit[1]) if hit else None
                # A full registration key can be listed alongside a job. No title-only matching.
                if not k or k not in tasks or (len(k)==5 and k[-1]!='报名'):
                    review(m,'unverified_list_item')
                elif k not in keys:keys.append(k)
            return ('list',keys)
        if QUESTION.search(s):
            ignored.append((m.uid,1))
            return None
        if s.startswith('当前事项：'):
            k=task_key(m.room,s[5:])
            if k and k in tasks:return ('single',[k])
        return None

    def complete(m,prior):
        if QUESTION.search(m.text):
            ignored.append((m.uid,1))
            return
        text=m.text.strip().rstrip('。！!')
        if text not in ('完成了','都做了'):
            review(m,'unrecognized_confirmation')
            return
        kind='single' if text=='完成了' else 'list'
        if not prior or prior[0]!=kind or not prior[1]:
            review(m,'missing_explicit_context')
            return
        keys=prior[1]
        if kind=='single' and (len(keys)!=1 or len(keys[0])!=5 or keys[0][-1]!='报名'):
            review(m,'not_one_registration')
            return
        for k in keys:
            if not k or k[0]!=m.room or k not in tasks or k in rejected:
                review(m,'unsafe_target')
                continue
            if tasks[k]['status']=='open':
                tasks[k]['status']='closed'
                closures.append(dict(reply=m.uid,context=prior[2],label=tasks[k]['label']))
    context=None
    for when,group in itertools.groupby(sorted(timeline,key=lambda x:x[0]),key=lambda x:x[0]):
        peers=[m for _,m in group]
        prior=context
        context=None
        for m in sorted((m for m in peers if m),key=lambda m:(m.room,m.uid)):
            if m.role=='self':
                complete(m,prior if len(peers)==1 else None)
                continue
            pointer=note(m) if m.role=='board' else reference(m)
            if pointer and len(peers)==1:context=(*pointer,m.uid)
    return dict(simulation_only=True,tasks=[tasks[k] for k in sorted(tasks)],
                conditional_windows=[windows[k] for k in sorted(windows)],
                closures=closures,review=reviews,ignored_questions=ignored,answers=[])

def main(argv):
    sys.addaudithook(g.original.offline)
    fixtures={c.name:c.events for c in CASES}
    if len(argv)!=1 or argv[0] not in fixtures:
        print('Use one named fictional case from fiction.py',file=sys.stderr)
        return 2
    print(json.dumps(run(fixtures[argv[0]]),ensure_ascii=False,indent=2))
    return 0

if __name__=='__main__':sys.exit(main(sys.argv[1:]))
