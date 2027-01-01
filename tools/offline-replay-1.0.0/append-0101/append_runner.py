"""Synthetic prefix replay. Only the new suffix reaches the event pipeline on a proven append."""
from contextlib import closing
from dataclasses import asdict
import hashlib,json,re,sqlite3,sys
from pathlib import Path
from time import perf_counter_ns

sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT.parent/'shadow-0101'))
import shadow
from exchange import parse,local_file,require,Refused,MAX_BYTES,pack,digest,preflight,REVIEW
from shadow import reference,diff,Memory,verify_projection,offline

VERSION=1
APP=0x41505031
DEPENDENCIES=('shadow','exchange','adaptive','shards','incremental','persistent','event_link',
              'preflight','extract')
ENGINE=digest([hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in
               [__file__]+[sys.modules[n].__file__ for n in DEPENDENCIES]])
KEYS=('messages','tasks','counts','changed_tasks')
SCHEMA="""CREATE TABLE state(id INTEGER PRIMARY KEY CHECK(id=1),
 dirty INTEGER,version INTEGER,engine TEXT,body TEXT,seal TEXT)"""

def read(name):
    require(isinstance(name,str) and re.fullmatch(r'sim-[a-z0-9-]{1,40}\.json',name),'fixture_name')
    p=ROOT/'exchange'/name
    require(local_file(p) and p.stat().st_size<=MAX_BYTES,'fixture_boundary')
    with p.open('rb') as f:return parse(f.read(MAX_BYTES+1))

def location(stream):
    require(isinstance(stream,str) and re.fullmatch('sim-[a-z0-9-]{1,28}',stream),'stream_id')
    p=ROOT/'runs'/(stream+'.sqlite')
    require(p.parent.is_dir() and p.parent.resolve()==p.parent,'cache_root')
    for ext in ('','-journal','-wal','-shm'):
        q=p.with_name(p.name+ext)
        require(not q.is_symlink() and (not q.exists() or local_file(q)),'cache_boundary')
    return p

def prepare(db,new):
    db.execute('PRAGMA locking_mode=EXCLUSIVE')
    db.execute('PRAGMA synchronous=FULL')
    db.execute('PRAGMA trusted_schema=OFF')
    if new:
        with db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('PRAGMA application_id='+str(APP))
            db.execute(SCHEMA)
            db.execute('INSERT INTO state VALUES(1,0,0,NULL,NULL,NULL)')
    if db.execute('PRAGMA application_id').fetchone()!=(APP,):return False
    return db.execute("SELECT type,name FROM sqlite_schema WHERE name NOT LIKE 'sqlite_%'").fetchall()==[('table','state')]

def seal(stream,body):
    return hashlib.sha256((str(VERSION)+'\n'+ENGINE+'\n'+stream+'\n'+body).encode()).hexdigest()

def inspect(db,stream):
    row=db.execute('SELECT dirty,version,engine,body,seal FROM state WHERE id=1').fetchone()
    if not row:return None,'missing_state'
    dirty,v,engine,body,tag=row
    if dirty!=0:return None,'interrupted'
    if v==0 and body is None:return None,'initial'
    if v!=VERSION or engine!=ENGINE:return None,'incompatible'
    if not isinstance(body,str) or tag!=seal(stream,body):return None,'bad_checksum'
    try:
        state=json.loads(body)
        if len(state['prefix'])!=len(state['view']['receipts']):raise ValueError
        if state['schema']!=VERSION or state['stream']!=stream:raise ValueError
        return state,None
    except (ValueError,TypeError,KeyError,RecursionError):
        return None,'invalid_snapshot'

def save(db,stream,state):
    raw=pack(state)
    with db:
        db.execute('INSERT OR REPLACE INTO state VALUES(1,0,?,?,?,?)',
                   (VERSION,ENGINE,raw,seal(stream,raw)))

def index(pages):
    hashes=[]
    high=''
    ids=set()
    count=0
    for page in pages:
        hashes.append(digest(page))
        for r in page[1]:
            high=max(high,r['at'][:16])
            ids.add(r['id'])
            count+=1
    return dict(prefix=hashes,minute=high,ids=sorted(ids),count=count)

def plan(old,reason,pages,meta):
    if reason:return 'full',reason,0
    n=len(old['prefix'])
    if not n or old['prefix']!=meta['prefix'][:n]:return 'full','prefix_changed',0
    if n==len(pages):return 'cache','same_input',n
    if old['view']['counts'][REVIEW]:return 'full','unresolved_history',0
    seen=set(old['ids'])
    watermark=old['minute']
    for _,rows in pages[n:]:
        for r in rows:
            if r['target'] or '作业请明晚' not in r['text'] or not r['text'].endswith('提交。'):
                return 'full','correction_or_unclear',0
            if r['id'] in seen:return 'full','reused_identity',0
            if r['at'][:16]<=watermark:return 'full','late_or_ambiguous_minute',0
            watermark=r['at'][:16]
            seen.add(r['id'])
    return 'append','verified_suffix',n

def evaluate(pages):
    batches=preflight(pages)
    expected=reference(batches)
    receipts=[]
    with Memory() as db:
        for i,b in enumerate(batches):
            db.append(b.token,b.events)
            values,links,_,_=verify_projection(db,expected[i])
            db.save()
            receipts.append(dict(batch=b.token,accepted=len(b.events),decisions=len(links),
                waiting=sum(d.state=='waiting' for d in links.values()),
                isolated=sum(d.state=='isolated' for d in links.values())))
        values,links,_,_=verify_projection(db,expected[-1])
    result=diff(batches,expected[0][0],values,links)
    audit=[dict(room=s,source=o,id=u,**asdict(d)) for (s,o,u),d in sorted(links.items())]
    return dict(**result,decisions=audit,receipts=receipts)

def merge(old,delta):
    offset=old['receipts'][-1]
    extra=delta['receipts'][1:]
    for r in extra:
        for key in ('decisions','waiting','isolated'):r[key]+=offset[key]
    def ordered(key,field):
        return sorted(old[key]+delta[key],key=lambda r:(r['room'],r['source'],r[field]))
    return dict(messages=old['messages']+delta['messages'],tasks=ordered('tasks','root'),
                decisions=ordered('decisions','id'),receipts=old['receipts']+extra,
                counts={k:v+delta['counts'][k] for k,v in old['counts'].items()},
                changed_tasks=old['changed_tasks']+delta['changed_tasks'])

def update(db,stream,pages,meta,force):
    old,reason=inspect(db,stream)
    if force:reason='forced'
    mode,reason,n=plan(old,reason,pages,meta)
    if mode=='cache':return old['view'],mode,reason,n
    # Commit the intent independently. A killed writer cannot leave a clean old snapshot.
    with db:db.execute('UPDATE state SET dirty=1 WHERE id=1')
    if mode=='append':
        delta=evaluate([('baseline',[])]+pages[n:])
        if delta['counts'][REVIEW] or len(delta['decisions'])!=meta['count']-old['count']:
            mode,reason,n='full','suffix_unproved',0
        else:view=merge(old['view'],delta)
    if mode=='full':view=evaluate(pages)
    save(db,stream,dict(**meta,stream=stream,schema=VERSION,view=view))
    return view,mode,reason,n

def run(stream,name,*,force=False):
    started=perf_counter_ns()
    fingerprint,pages=read(name)
    meta=index(pages)
    path=location(stream)
    fresh=not path.exists()
    try:
        with closing(sqlite3.connect(path,timeout=1)) as db:
            if not prepare(db,fresh):raise sqlite3.DatabaseError('untrusted schema')
            view,mode,reason,n=update(db,stream,pages,meta,force)
    except sqlite3.DatabaseError:
        # Never overwrite an unrecognized database or present its contents as verified.
        view,mode,reason,n=evaluate(pages),'full','cache_unavailable',0
    key=digest([{k:view[k] for k in KEYS},view['decisions']])
    reused=sum(len(rows) for _,rows in pages[:n])
    return dict(simulation_only=True,mode=mode,reason=reason,version=VERSION,run=fingerprint,
                cached=reason!='cache_unavailable',reused_messages=reused,
                processed_messages=meta['count']-reused,result_hash=key,**view,
                total_ms=round((perf_counter_ns()-started)/1e6,5))

def main(argv):
    sys.addaudithook(offline)
    try:
        require(len(argv)==2,'expected_sim_stream_and_sim_file')
        print(pack(run(*argv)))
        return 0
    except Refused as e:print(pack(dict(refused=str(e))),file=sys.stderr)
    except (OSError,ValueError,TypeError,KeyError,RuntimeError,sqlite3.Error):
        print(pack(dict(refused='invalid_fixture_or_store')),file=sys.stderr)
    return 2

if __name__=='__main__':sys.exit(main(sys.argv[1:]))
