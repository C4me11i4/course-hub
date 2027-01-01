"""Closed fixture extension to guarded/append. No live input, sends or writes outside this lab."""
import json,re,sys,hashlib,sqlite3
from pathlib import Path
from dataclasses import asdict,replace
from datetime import datetime
from collections import Counter
sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT.parent/'semantics-0101'))
import semantic_map as sm
import fiction as f
g=sm.g
require=g.base.require
app=g.private_module('_semantic_append',g.original.__file__)
app.ROOT=ROOT
app.VERSION=2
app.ENGINE=g.base.digest([g.engine.ENGINE,*[hashlib.sha256(Path(p).read_bytes()).hexdigest()
                                           for p in (__file__,sm.__file__,f.__file__)]])
app.KEYS=('tasks','conditional_windows','closures','review','ignored_questions','changes','answers')
FIXTURES={c.name:c.events for c in f.CASES}
# Each page is an immutable transaction. Page zero is the comparison baseline.
combined=FIXTURES['combined']
BASE=(f.conditional,f.fall)
PAGES=[BASE,(f.confirm,),(f.ref,f.done),(combined[4],),combined[5:]]
def correction(n=10,title=f.B,date='2032年8月21日18:00',uid='sim-e2'):
    return f.m(n,'board',f'更正[{uid}] {title}，截止改为{date}。')
UPDATE=correction()
WITHDRAW=f.m(11,'board','撤回[sim-e2]。')
STREAMS={'step'+str(i):PAGES[:i] for i in range(1,6)}
STREAMS.update({
 'correct':PAGES+[(UPDATE,)],
 'withdraw':PAGES+[(UPDATE,),(WITHDRAW,)],
 'review':PAGES+[(UPDATE,),(WITHDRAW,),(f.m(12,'self','完成了'),)],
 'wrong-key':PAGES+[(correction(title=f.A),)],
 'wrong-source':PAGES+[(replace(UPDATE,room='sim-other'),)],
 'unknown-date':PAGES+[(correction(date='今晚'),)],
 'bad-date':PAGES+[(correction(date='2032年2月30日18:00'),)],
 'flow-duplicate':PAGES+[(f.done,)],
 'conflict':PAGES+[(UPDATE,replace(UPDATE,text=correction(date=f.LATE).text))],
 'delayed':[BASE,(f.confirm,),(f.done,),(f.ref,)],
 'flow-tie':[BASE,(f.confirm,),(f.ref,replace(f.done,at=f.ref.at))],
 'two-sources':[(f.spring,replace(f.spring,room='sim-other'),replace(f.confirm,at=f.spring.at))],
 'split-reply':[BASE,(f.confirm,),(f.ref,),(f.done,)],
 'repeat-change':PAGES+[(UPDATE,),(UPDATE,)]})
PATCH=re.compile(r'更正\[(sim-e\d+)\] (.+)，截止改为(.+)。')
require(not set(FIXTURES).intersection(STREAMS),'fixture_name_collision')
def read(name):
    groups=STREAMS.get(name)
    if groups is None:
        require(name in FIXTURES,'named_synthetic_case_only')
        groups=[(),FIXTURES[name]]
    pages=[(str(i),[dict(asdict(m),id=m.uid) for m in batch]) for i,batch in enumerate(groups)]
    return g.base.digest(pages),pages

def unpack(pages):
    return [f.Message(**{k:v for k,v in r.items() if k!='id'}) for _,rows in pages for r in rows]

def key(t):
    return list(sm.task_key(t['room'],t['label']))

def reduced(t):
    return {k:t[k] for k in ('deadline','status')}

def special(m):return m.text.startswith(('更正[','撤回['))

def audit(m,token,old=None):
    return g.guard.check(token,m.at,old,m.room+'/'+m.uid)

def mapped(events):
    # Keep a barrier for each exceptional message so "完成了" cannot jump across it.
    plain=[replace(m,role='guide',text='核对记录 '+m.text) if special(m) else m for m in events]
    v=sm.run(plain)
    byid={(m.room,m.uid):m for m in events}
    for t in v['tasks']:
        t['identity']=key(t)
        m=byid[t['room'],t['source']]
        if t['kind']=='enrollment':
            t['guard']=audit(m,sm.NOTICE.fullmatch(m.text)['end'])
        else:t['guard']=dict(status='not_applicable',reason='listed_job')
    for w in v['conditional_windows']:
        m=byid[w['room'],w['source']]
        tail=sm.NOTICE.fullmatch(m.text)['tail']
        w['guard']=audit(m,sm.CONDITIONAL.fullmatch(tail)['start'])
        w['identity']=key(w)
    collisions={(x['room'],x['uid']) for x in v['review'] if x['reason']=='id_conflict'}
    patches=sorted({m for m in events if special(m)},key=lambda m:(m.at,m.room,m.uid,m.text))
    multiplicity=Counter((m.room,m.at) for m in patches)
    v['amendments']=[]
    for m in patches:
        if (m.room,m.uid) in collisions:continue
        match=PATCH.fullmatch(m.text)
        note=dict(room=m.room,uid=m.uid)
        if not match:
            target=re.fullmatch(r'撤回\[(sim-e\d+)\]。',m.text)
            v['review'].append(dict(note,reason='withdrawal_preserve_state',
                                    target=target[1] if target else None))
            continue
        uid,label,expr=match.groups()
        candidates=[t for t in v['tasks'] if t['room']==m.room and t['source']==uid and t['label']==label]
        source=byid.get((m.room,uid))
        # Do not let unrelated or later reviews roll back an already verified change.
        blocked=False
        for problem in v['review']:
            earlier=byid.get((problem['room'],problem['uid']))
            if problem['room']!=m.room or not earlier or earlier.at>m.at:continue
            if problem.get('target')==uid or (problem['reason']=='deadline_conflict'
                                              and earlier.text.startswith(label+'，')):
                blocked=True
        if (len(candidates)!=1 or m.role!='board' or source is None or source.role!=m.role or
            m.at<=source.at or multiplicity[m.room,m.at]!=1 or candidates[0]['status']!='open'
            or blocked):
            v['review'].append(dict(note,reason='unverified_amendment',target=uid))
            continue
        t=candidates[0]
        proof=audit(m,'改为'+expr,t['deadline'])
        if proof['status']!='resolved':
            v['review'].append(dict(note,reason='deadline_review',target=uid,guard=proof))
            continue
        v['amendments'].append(dict(note,identity=key(t),target=uid,before=t['deadline'],after=proof['deadline']))
        t.update(deadline=proof['deadline'],guard=proof)
    return v

def extend(old,tail,history):
    """Only independent notices or a complete, adjacent guide/reply pair can use a suffix."""
    import copy
    v=copy.deepcopy(old)
    if len(tail)==1 and tail[0].role=='board':
        delta=mapped(tail)
        if delta['review'] or delta['conditional_windows'] or not delta['tasks']:return None
        known={tuple(key(t)) for t in v['tasks']+v['conditional_windows']}
        if any(tuple(key(t)) in known for t in delta['tasks']):return None
        v['tasks'].extend(delta['tasks'])
        v['tasks'].sort(key=key)
    elif len(tail)==2 and [m.role for m in tail]==['guide','self']:
        pointer,reply=tail
        if pointer.room!=reply.room:return None
        involved=[t for t in v['tasks'] if t['room']==pointer.room and t['label'] in pointer.text]
        if not involved or any(t['status']!='open' for t in involved):return None
        ids={t['source'] for t in involved}
        support=[m for m in history if m.room==pointer.room and m.uid in ids]
        if len(support)!=len(ids):return None
        delta=sm.run(support+tail)
        if delta['review'] or not delta['closures']:return None
        index={t['label']:t for t in involved}
        for c in delta['closures']:
            if c['label'] not in index or c['reply']!=reply.uid or c['context']!=pointer.uid:return None
            index[c['label']]['status']='closed'
        v['closures']+=delta['closures']
        v['ignored_questions']+=delta['ignored_questions']
    else:return None
    return v

def finish(v,baseline,pages):
    v.pop('simulation_only',None)
    v['baseline']=baseline
    orig={tuple(key(t)):t for t in baseline}
    changes=[]
    by_id={(e.room,e.uid):e for e in unpack(pages)}
    for t in v['tasks']:
        prior=orig.get(tuple(key(t)))
        before=reduced(prior) if prior else None
        after=reduced(t)
        if before==after:continue
        trail=[t['source']]
        trail.extend(x['uid'] for x in v['amendments'] if x['identity']==key(t))
        if t['status']=='closed':
            matches=[x for x in v['closures'] if x['label']==t['label'] and
                     (t['room'],x['reply']) in by_id and (t['room'],x['context']) in by_id]
            require(len(matches)==1,'unproved_completion')
            trail.extend([matches[0]['context'],matches[0]['reply']])
        evidence=[dict(room=t['room'],uid=u,at=by_id[t['room'],u].at) for u in dict.fromkeys(trail)]
        changes.append(dict(identity=key(t),label=t['label'],source=t['source'],before=before,after=after,
            proof=t['guard']['status'],evidence=evidence))
    v['changes']=changes
    v['receipts']=[dict(batch=b,count=len(rows),digest=g.base.digest(rows)) for b,rows in pages]
    v['decisions']=[dict(identity=key(t),**reduced(t)) for t in v['tasks']]
    v['policy']='semantic-guard-v2'
    return json.loads(g.base.pack(v))

def evaluate(pages):
    baseline=mapped(unpack(pages[:1]))['tasks']
    return finish(mapped(unpack(pages)),baseline,pages)

def valid(v,pages):
    try:
        if v['policy']!='semantic-guard-v2' or v['answers']:return False
        if not set((*app.KEYS,'receipts','decisions','baseline','amendments'))<=v.keys():return False
        if any(not x['evidence'] for x in v['changes']):return False
        if v['receipts']!=[dict(batch=b,count=len(r),digest=g.base.digest(r)) for b,r in pages]:return False
        for t in v['tasks']+v['baseline']:
            if not t['identity'] or key(t)!=t['identity']:return False
            if t['kind']=='enrollment':
                if t['registration_result'] is not None or t['guard']['status']!='resolved' or t['guard']['deadline']!=t['deadline']:return False
            elif t['guard']['status']!='not_applicable':return False
        for w in v['conditional_windows']:
            if w['active'] or w['deadline'] or w['guard']['status']!='resolved' or w['guard']['deadline']!=w['starts_at']:return False
        return True
    except (KeyError,TypeError,ValueError):return False

def update(db,stream,pages,meta,force):
    old,reason=app.inspect(db,stream)
    if force:reason='forced'
    if not reason:
        n=len(old['prefix'])
        if not n or old['prefix']!=meta['prefix'][:n]:reason='prefix_changed'
        elif not valid(old['view'],pages[:n]):reason='missing_guard_evidence'
        elif n==len(pages):return old['view'],'cache','identical',n
        elif old['view']['review'] or old['view']['amendments']:reason='prior_review_or_revision'
        else:
            history=unpack(pages[:n])
            tail=unpack(pages[n:])
            ids={(m.room,m.uid) for m in history}
            high=max((m.at for m in history),default='')
            for m in tail:
                if special(m):reason='amendment_or_withdrawal'
                elif (m.room,m.uid) in ids:reason='duplicate_or_conflict'
                elif m.at<=high:reason='out_of_order'
                if reason:break
                high=m.at
                ids.add((m.room,m.uid))
    with db:db.execute('UPDATE state SET dirty=1 WHERE id=1')
    if not reason:
        next_view=extend(old['view'],tail,history)
        if next_view is None:reason='context_replay'
    if reason:
        v=evaluate(pages)
        mode,n='full',0
    else:
        v=finish(next_view,old['view']['baseline'],pages)
        mode,reason='append','verified_suffix'
    require(valid(v,pages),'unsafe_projection')
    app.save(db,stream,dict(**meta,stream=stream,schema=app.VERSION,view=v))
    return v,mode,reason,n

app.read=read
app.evaluate=evaluate
app.update=update

def run(stream,label,force=False):
    if label.endswith('.json'):
        # Route existing guarded fixtures through the original date policy in this lab only.
        return lab.run(stream,label,force=force)
    return app.run(stream,label,force=force)

lab=g.private_module('_legacy_guarded_in_semantics',g.original.__file__)
lab.ROOT=ROOT
lab.ENGINE=g.engine.ENGINE
lab.read=g.read
lab.evaluate=g.engine.evaluate

if __name__=='__main__':
    sys.addaudithook(g.original.offline)
    try:
        require(len(sys.argv)==3,'expected_sim_stream_and_case')
        print(json.dumps(run(*sys.argv[1:]),ensure_ascii=False,indent=2))
    except (ValueError,sqlite3.Error,OSError,RuntimeError,KeyError,TypeError):
        print('Refused: invalid synthetic case or store',file=sys.stderr)
        sys.exit(2)
