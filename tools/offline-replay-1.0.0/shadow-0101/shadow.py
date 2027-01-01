"""Offline command. Print a proposal only. No send/apply operation exists."""
from collections import Counter,defaultdict
from dataclasses import asdict
from pathlib import Path
from time import perf_counter_ns
import json,sqlite3,sys

ROOT=Path(__file__).resolve().parent
if __name__=='__main__':sys.dont_write_bytecode=True
sys.path.insert(0,str(ROOT))
from exchange import (load,preflight,reduce_notice,step,digest,pack,local_file,require,Refused,
                      SAME,REVIEW,CHANGE,SCHEMA,public_value as value)
from adaptive import Adaptive,CREATE
from shards import INIT,SCHEMA as PARTS,FILE,_hash
from persistent import _normalize,_fields
from event_link import replay

class Memory(Adaptive):
    """Use the adapter's schemas with a private RAM-only SQLite connection."""
    def __init__(self):
        self.db=sqlite3.connect(':memory:',isolation_level=None)
        self.db.executescript(INIT+PARTS+CREATE+';')
        self.identity='sim-memory-v1'
        self.db.execute('INSERT INTO meta VALUES(?)',(self.identity,))
        self.fallback=True
        self.restore()

def open_store(run_id,persist):
    if not persist:return Memory()
    import re
    require(re.fullmatch('[0-9a-f]{64}',run_id),'fixture_key')
    parent=ROOT/'runs'
    folder=parent/run_id
    require(parent.is_dir() and parent.resolve()==parent and folder.resolve()==folder,'unsafe_directory')
    if not folder.exists():
        db=Adaptive.create(folder)
        try:
            with db._transaction(True):
                db.db.execute('CREATE TABLE sim_run(version TEXT, digest TEXT)')
                db.db.execute('INSERT INTO sim_run VALUES(?,?)',(SCHEMA,run_id))
            return db
        except BaseException:
            db.close()
            raise
    allowed={FILE,FILE+'-shm',FILE+'-wal'}
    require(folder.is_dir() and all(p.name in allowed and local_file(p) for p in folder.iterdir())
            and local_file(folder/FILE),'unsafe_store')
    db=Adaptive.open(folder)
    try:
        require(db.db.execute('SELECT * FROM sim_run').fetchall()==[(SCHEMA,run_id)],'wrong_run')
        return db
    except BaseException:
        db.close()
        raise

def audit_prefix(db,batches):
    """Reject a different run, changed receipts or foreign facts before appending anything."""
    records=db.db.execute('SELECT seq,token,batch_hash,chain,delta FROM journal ORDER BY seq').fetchall()
    require(len(records)<=len(batches),'unexpected_receipts')
    chain=_hash(db.identity)
    expected=set()
    for n,((seq,token,fp,seal,delta),b) in enumerate(zip(records,batches),1):
        chain=_hash(chain,n,b.token,fp,delta)
        require((seq,token,fp,seal)==(n,b.token,_normalize(b.events,())[2],chain),'receipt_mismatch')
        expected.update(tuple(_fields(e)) for e in b.events)
    actual={tuple(json.loads(r[0])) for r in db.db.execute('SELECT raw FROM facts')}
    require(actual==expected and not db.db.execute('SELECT 1 FROM routes UNION ALL SELECT 1 FROM denied LIMIT 1').fetchone(),
            'unexpected_facts')
    return len(records)

def flatten(groups):
    return {(s,*key):value for s,pool in groups.items() for key,value in pool.items()}

def reference(batches):
    """Full in-memory replay of each prefix. No incremental index or checkpoint reads."""
    by_room=defaultdict(list)
    states=[]
    for b in batches:
        for e in b.events:by_room[e.scope].append(e)
        pairs={s:replay(group,reduce_notice,step) for s,group in by_room.items()}
        values=flatten({s:v[0] for s,v in pairs.items()})
        decisions=flatten({s:v[1] for s,v in pairs.items()})
        if b.token=='baseline':
            require(all(d.state in ('original','applied') for d in decisions.values()),'invalid_baseline')
            require(not any(v.get('held') for v in values.values()),'unsafe_baseline')
        states.append((values,decisions))
    return states

def verify_projection(db,expected):
    links=flatten(db.read(cold=True))
    mode=db.mode
    issues=[m for m,_ in db.failures]
    require(links==expected[1],'decision_divergence')
    projected={}
    for scope in sorted({k[0] for k in links}):
        values,decisions=db.project(scope,reduce_notice,step)
        require(all(links[scope,*k]==v for k,v in decisions.items()),'projection_divergence')
        projected[scope]=values
    values=flatten(projected)
    require(values==expected[0],'value_divergence')
    return values,links,mode,issues

def diff(batches,before,after,links):
    require(before.keys()<=after.keys(),'unsafe_baseline_loss')
    tasks=[]
    rows=[]
    transitions={(s,o,uid):(a,b) for (s,o,_),task in after.items()
                 for uid,a,b in task['transitions']}
    for k,t in sorted(after.items()):
        old,now=value(before.get(k)),value(t)
        tasks.append(dict(room=k[0],source=k[1],root=k[2],before=old,after=now,
                          classification=SAME if old==now else CHANGE))
    for batch in batches[1:]:
        for record in batch.rows:
            r=dict(record)
            if 'classification' not in r:
                key=r['room'],r['source'],r['id']
                d=links[key]
                r.update(reason=d.explanation,decision=asdict(d))
                r['classification']=REVIEW
                if d.state in ('original','applied'):
                    root=(*key[:2],d.root)
                    if key[2] in after[root].get('held',()):
                        r['reason']='原任务已取消或无法安全更新，保留前一状态'
                    else:
                        a,b=transitions[key]
                        r.update(before=a,after=b,classification=CHANGE if a!=b else SAME)
            rows.append(r)
    counts=Counter(r['classification'] for r in rows)
    return dict(messages=rows,tasks=tasks,counts={c:counts[c] for c in (REVIEW,SAME,CHANGE)},
                changed_tasks=sum(t['classification']==CHANGE for t in tasks))

def process(name,*,persist=False):
    require(type(persist) is bool,'invalid_mode')
    start=perf_counter_ns()
    run_id,pages=load(name)
    validated=perf_counter_ns()
    batches=preflight(pages)
    prepared=perf_counter_ns()
    expected=reference(batches)
    checked=perf_counter_ns()
    receipts=[]
    fallbacks=[]
    with open_store(run_id,persist) as db:
        prior=audit_prefix(db,batches)
        if prior:
            fallbacks.extend(verify_projection(db,expected[prior-1])[3])
        for i,b in enumerate(batches):
            values,links=expected[i]
            receipt=dict(batch=b.token,accepted=len(b.events),decisions=len(links),
                         waiting=sum(d.state=='waiting' for d in links.values()),
                         isolated=sum(d.state=='isolated' for d in links.values()),
                         new_commit=i>=prior)
            if i>=prior:
                db.append(b.token,b.events)
                fallbacks.extend(verify_projection(db,expected[i])[3])
                db.save()
            elif i==prior-1:
                # A process may have died between the journal commit and the checkpoint.
                db.save()
            receipts.append(receipt)
        require(audit_prefix(db,batches)==len(batches),'incomplete')
        current,decisions,mode,issues=verify_projection(db,expected[-1])
        require(not db._dirty(),'pending_checkpoint')
    persisted=perf_counter_ns()
    result=diff(batches,expected[0][0],current,decisions)
    audit=[dict(room=s,source=o,id=u,**asdict(d)) for (s,o,u),d in sorted(decisions.items())]
    fingerprint=digest([result,audit])
    end=perf_counter_ns()
    ticks=[start,validated,prepared,checked,persisted,end]
    stages=['json_validation','preflight','reference','store_and_check','diff']
    elapsed={label:round((b-a)/1e6,5) for label,a,b in zip(stages,ticks,ticks[1:])}
    return dict(schema=SCHEMA,mode='shadow' if persist else 'dry-run',simulation_only=True,
                run=run_id,reused_batches=prior,receipts=receipts,decisions=audit,
                restore=mode,fallbacks=fallbacks+issues,full_replay_equal=True,result_hash=fingerprint,
                **result,stage_ms=elapsed,total_ms=round((end-start)/1e6,5))

def offline(event,args):
    if event.startswith(('socket.','subprocess.','os.exec','os.spawn','os.system','os.startfile')):
        raise Refused('offline_only')

def main(argv):
    sys.addaudithook(offline)
    try:
        if argv==['--help']:
            print('python -I -B -X utf8 shadow.py [--dry-run|--shadow] sim-demo.json')
            return 0
        if len(argv)==1:argv=['--dry-run',argv[0]]
        require(len(argv)==2 and argv[0] in ('--dry-run','--shadow'),'offline_modes_only')
        payload=process(argv[1],persist=argv[0]=='--shadow')
        print(pack(payload))
        return 0
    except Refused as e:
        print(pack(dict(refused=str(e))),file=sys.stderr)
        return 2
    except (sqlite3.Error,ValueError,OSError,KeyError,TypeError,RuntimeError,AssertionError):
        print(pack(dict(refused='invalid_fixture_or_store')),file=sys.stderr)
        return 2

if __name__=='__main__':sys.exit(main(sys.argv[1:]))
