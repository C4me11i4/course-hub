"""Optional, synthetic-only date gate for the existing shadow and append engines."""
from datetime import datetime
from collections import defaultdict
from pathlib import Path
import sys,re,hashlib,importlib.util,sqlite3
sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT.parent/p) for p in ('append-0101','timecheck-0101')]
import append_runner as original
import deadline_guard as guard
import exchange as base
from event_link import resolve
from samples import document,msg,delay,CHANGE,LATER

def private_module(name,file):
    """Load private instances for callbacks. Never modify the shared runner or input validator."""
    spec=importlib.util.spec_from_file_location(name,file)
    module=importlib.util.module_from_spec(spec)
    sys.modules[name]=module
    spec.loader.exec_module(module)
    return module

engine=private_module('_guarded_append',original.__file__)
sim=private_module('_guarded_exchange',base.__file__)
CASES=private_module('_guard_cases',ROOT.parent/'timecheck-0101'/'cases.py').CASES
engine.ROOT=ROOT
engine.ENGINE=base.digest([original.ENGINE,*[hashlib.sha256(Path(p).read_bytes()).hexdigest()
                                           for p in (__file__,guard.__file__)]])
# Only the following exact existing regression sentences can supplement the old Lab grammar.
PHRASES={r['source'][4:]:r['text'] for r in CASES if r['source'][4:] in
         {'bad-shift','relative-conflict','consistent','tonight-missing','wrong-wed','year','next'}}
# Preserve group 1 (trusted Lab id) for both the historical and the labelled messages.
sim.TEXT=re.compile(r'Lab([1-9][0-9]?) (?:'+base.TEXT.pattern.split(' ',1)[1]+'|'+
                    '|'.join(map(re.escape,PHRASES.values()))+')')

def bundle(label):
    """Closed, in-memory combinations of the existing authorised synthetic cases."""
    bad=msg(2,text=PHRASES['bad-shift'],target=1,at=CHANGE)
    ambiguous=msg(3,lab=5,text=PHRASES['tonight-missing'])
    past=msg(4,text='截止改为1月1日22:00。',target=1,at=LATER)
    old=[msg(1)]
    variants={
        'sim-audit':document(old,[bad,ambiguous,msg(5,lab=6),msg(6,text='作业撤回。')]),
        'sim-block':document(old,[bad]),
        'sim-past':document([msg(1),delay(2)],[past]),
        'sim-stale':document([msg(1),delay(2)],[dict(past,at='2027-01-01T00:00:01+08:00',
                                                       text='Lab4 截止改为1月2日22:00。')]),
        'sim-chain':document(old,[bad],[delay(3,2,at=LATER)]),
        'sim-consistent':document(old,[dict(bad,text='Lab4 '+PHRASES['consistent'])]),
        'sim-ambiguous':document([],[ambiguous]),
        'sim-conflict':document([],[msg(7,text=PHRASES['relative-conflict'])]),
        'sim-cancel':document(old,[msg(8,text='作业取消。',at=CHANGE,target=1)]),
        'sim-withdraw':document(old,[msg(9,text='作业撤回。')]),
        'sim-no-content':document([],[dict(msg(7),text='消息内容已隐藏')]),
        'sim-two':document(old,[delay(2)],[delay(3,2,at=LATER)]),
        'sim-before':document(old,[bad],[msg(10,lab=5)]),
        'sim-empty':document([],[])}
    base.require(label in variants,'unknown_simulation')
    return sim.parse(base.pack(variants[label]).encode('utf8'))

def read(name):
    if name=='sim-demo.json':return base.load(name)
    if isinstance(name,str) and name.endswith('.json'):return original.read(name)
    return bundle(name)

def source(r):
    return '/'.join(r[k] for k in ('room','source','id'))

def audit(e,row,prior=None):
    if e.data.endswith(' 作业取消。'):
        return dict(status='not_applicable',reason='explicit_cancellation',source=source(row))
    previous=(prior['deadline'].replace(' ','T')+':00+08:00') if prior else None
    return guard.check(e.data,row['at'],previous,source(row))

def block(row,why):
    row.update(classification=base.REVIEW,reason=why)

def guarded_preflight(pages):
    batches=sim.preflight(pages)
    by_room=defaultdict(list)
    bindings={}
    for b,(_,raw) in zip(batches,pages):
        events=iter(b.events)
        for row,record in zip(b.rows,raw):
            if 'classification' in row:
                if base.RETRACT.search(record['text']):
                    row['guard']=guard.check(record['text'],row['at'],source=source(row))
                continue
            ev=next(events)
            by_room[ev.scope].append(ev)
            bindings[ev]=(row,b.token=='baseline')
    # Resolve all candidates before applying any date. Delivery order never supplies the old due.
    rejected=set()
    for events in by_room.values():
        decisions=resolve(events)
        latest={}
        for e in events:
            link=decisions[e.key]
            if bindings[e][1] and link.root:
                k=(e.origin,link.root)
                latest[k]=max(e.at,latest.get(k,''))
        values={}
        stopped=set()
        for e in sorted(events,key=lambda x:(x.at,x.origin,x.uid)):
            row,baseline=bindings[e]
            link=decisions[e.key]
            root=(e.origin,link.root)
            prior=values.get(root) if e.kind=='correction' else None
            g=audit(e,row,prior)
            row['guard']=g
            if link.state not in ('original','applied'):
                # Keep unresolved facts for the original waiting/isolated audit, never mutate a task.
                continue
            if not baseline and root in latest and e.at<=latest[root]:
                row['guard']=dict(status='ambiguous',source=source(row),review=True,deadline=None,
                                  reason='older_than_baseline',candidate=g)
                block(row,'补录早于已有更正，保留已核实的截止时间')
                rejected.add(e)
                continue
            cause=None
            if root in stopped or (e.kind=='correction' and not prior):
                cause='前序更正未核实，禁止继续推算'
                row['guard']=dict(status='ambiguous',reason='blocked_predecessor',
                                  source=source(row),review=True,deadline=None)
            elif g['status'] not in ('resolved','not_applicable'):
                cause='截止时间未核实，保留原安排'
            else:
                try:projected=base.reduce_notice(e,prior)
                except base.Refused:
                    cause='原提取器未能确认同一任务'
                else:
                    if projected.get('held'):cause='已取消或变更无法安全执行'
                    elif g['status']=='resolved' and projected['deadline']!=g['deadline'][:16].replace('T',' '):
                        cause='日期校验与原提取不一致'
                    else:values[root]=projected
            if cause:
                base.require(not baseline,'baseline_needs_review')
                stopped.add(root)
                rejected.add(e)
                block(row,cause)
    for b in batches:
        b.events=[e for e in b.events if e not in rejected]
    return batches

def validate(view):
    """Postcondition checked before snapshot commit and on every restored result."""
    for row in view['messages']:
        if row['classification']!=base.CHANGE:continue
        g=row.get('guard',{})
        after=row.get('after',{})
        if g.get('status')=='not_applicable':
            base.require(g.get('reason')=='explicit_cancellation' and after.get('status')=='cancelled'
                         and row['before']['deadline']==after['deadline'],'invalid_cancellation')
        else:
            base.require(g.get('status')=='resolved' and
                         g['deadline'][:16].replace('T',' ')==after.get('deadline'),'unchecked_mutation')
    return view

# Reuse the complete in-memory journal, projection audit, diff and append implementation.
engine.read=read
engine.preflight=guarded_preflight
_evaluate=engine.evaluate
engine.evaluate=lambda pages:validate(_evaluate(pages))

def run(stream,name,*,force=False):
    return validate(engine.run(stream,name,force=force))

def main(args):
    sys.addaudithook(original.offline)
    try:
        base.require(len(args)==2,'expected_sim_stream_and_fixture')
        print(base.pack(run(*args)))
        return 0
    except (base.Refused,sim.Refused) as error:print(base.pack(dict(refused=str(error))),file=sys.stderr)
    except (OSError,ValueError,RuntimeError,KeyError,TypeError,sqlite3.Error):
        print(base.pack(dict(refused='invalid_simulation')),file=sys.stderr)
    return 2

if __name__=='__main__':sys.exit(main(sys.argv[1:]))
