"""One-command verification of the portable synthetic replay kit. No network or accounts."""
import collections,hashlib,json,os,sqlite3,sys,tempfile
from pathlib import Path
from contextlib import closing
from time import perf_counter
ROOT=Path(__file__).resolve().parent
sys.dont_write_bytecode=True
VERSION='1.0.0'
counts=collections.Counter()

def check(group,condition,name):
    if not condition:raise AssertionError(group+' / '+name)
    counts[group]+=1

def guard(event,args):
    if event.startswith(('socket.','subprocess.','os.system','os.startfile','os.exec','os.spawn')):
        raise RuntimeError('offline self-check')
sys.addaudithook(guard)

def integrity():
    m=json.loads((ROOT/'MANIFEST.json').read_text('utf8'))
    if m['version']!=VERSION or m['fixture_scope']!='synthetic-only':raise ValueError('manifest version')
    for name,record in m['files'].items():
        path=ROOT/name
        if path.resolve()!=path or not path.is_relative_to(ROOT) or '..' in Path(name).parts:
            raise ValueError('manifest path')
        data=path.read_bytes()
        if len(data)!=record['bytes'] or hashlib.sha256(data).hexdigest()!=record['sha256']:
            raise ValueError('File mismatch: '+name)
    return len(m['files'])

def run():
    started=perf_counter()
    verified=integrity()
    if sys.version_info<(3,11):raise RuntimeError('Use Python 3.11+')
    with closing(sqlite3.connect(':memory:')) as db:
        if db.execute("SELECT value FROM json_each('[1]')").fetchone()!=(1,):raise RuntimeError('SQLite JSON required')
    sys.path.insert(0,str(ROOT/'semantic-append-0101'))
    import entry as e
    g=e.g
    sm=e.sm
    shadow=g.original.shadow
    for mod in (e,sm,e.f,g,g.guard,g.original,g.base,shadow,g.engine,e.lab,e.app,
                *(sys.modules[n] for n in g.original.DEPENDENCIES)):
        if not Path(mod.__file__).resolve().is_relative_to(ROOT):
            raise RuntimeError('external module: '+mod.__name__)
    if any(name in sys.modules for name in ('core','monitor','qqcache','teams','library')):
        raise RuntimeError('unexpected application module')
    for c in g.CASES:
        result=g.guard.check(c['text'],c['at'],c['previous'],c['source'])
        def minute(t):return t[:16].replace('T',' ') if t else None
        begin=minute((result['interval'] or {}).get('start'))
        check('date', (result['status'],minute(result['deadline']),begin,result['source'])==
              (c['expected'],c['due'],c['start'],c['source']),c['source'])
    for c in sm.CASES:
        r=sm.run(c.events)
        check('scope',sorted(t['label'] for t in r['tasks'])==sorted(c.tasks) and
          sorted(t['label'] for t in r['tasks'] if t['status']=='closed')==sorted(c.closed) and
          sorted(t['label'] for t in r['conditional_windows'])==sorted(c.conditional) and
          not any(t['active'] or t['deadline'] for t in r['conditional_windows']) and
          len(r['review'])==c.reviews and len(r['ignored_questions'])==c.questions and not r['answers']
          and all(t.get('registration_result') is None for t in r['tasks']),c.name)
    demo=shadow.process('sim-demo.json')
    check('shadow',demo['result_hash']=='f3588b15d4ca6a17701fa1699388d2ab03109e6fc85500d88e7ffb58136c628c'
          and demo['counts']=={'合法变更':4,'待核对':6,'无变化':1} and demo['changed_tasks']==3,'synthetic golden')
    # Redirect only cache roots. Fixture paths stay under the extracted kit.
    plain=g.private_module('_selftest_append',g.original.__file__)
    plain.read=g.original.read
    scratch=Path(tempfile.mkdtemp(prefix='replay-check-')).resolve()
    runs=scratch/'runs'
    names=['sim-prefix','sim-guard','sim-timeline','sim-reference','sim-schema','sim-order']
    try:
        runs.mkdir()
        for app in (plain,g.engine,e.app,e.lab):app.ROOT=scratch
        a=plain.run(names[0],'sim-tiny.json')
        b=plain.run(names[0],'sim-tinyadd.json')
        c=plain.run(names[0],'sim-tinyadd.json',force=True)
        check('append',a['mode']=='full' and b['mode']=='append' and b['processed_messages']==1,'first and tail')
        check('append',b['result_hash']==c['result_hash'] and b['receipts']==c['receipts'],'tail equality')
        for name,why in [('sim-block','shift_disagrees'),('sim-past','year_uncertain'),
                         ('sim-stale','older_than_baseline'),('sim-ambiguous','missing_clock'),
                         ('sim-conflict','dates_disagree'),('sim-withdraw','withdrawal_requires_link')]:
            result=g.run(names[1],name)
            check('guard',result['changed_tasks']==0 and result['messages'][0]['guard']['reason']==why
                  and all(t['before']==t['after'] for t in result['tasks']),name)
        old=e.run(names[4],'sim-demo.json')
        check('guard',old['tasks']==demo['tasks'] and old['counts']==demo['counts'],'legacy route')
        for i,name in enumerate(['step1','step2','step3','step4','step5','correct','withdraw','review']):
            a=e.run(names[2],name)
            b=e.run(names[3],name,force=True)
            fields=(*e.app.KEYS,'amendments','baseline','decisions','receipts','policy','result_hash')
            check('integration',all(a[k]==b[k] for k in fields) and
                  a['mode']==('append' if 1<=i<=4 else 'full'),name)
        check('integration',len(a['changes'])==6 and len(a['closures'])==3 and len(a['review'])==2
              and a['amendments'][0]['after']=='2032-08-21T18:00:00+08:00'
              and not a['answers'] and all(x['evidence'] for x in a['changes']),'trace')
        repeat=e.run(names[2],'review')
        check('integration',repeat['mode']=='cache' and repeat['result_hash']==a['result_hash'],'duplicate')
        e.run(names[5],'step2')
        late=e.run(names[5],'delayed')
        check('integration',late['reason']=='out_of_order' and late['tasks']==e.run(names[5],'step3')['tasks'],'late')
        migrated=e.run(names[4],'step1')
        check('cache',migrated['reason']=='incompatible' and migrated['mode']=='full','prior schema')
        path=e.app.location(names[4])
        for key in ('identity','guard','registration_result'):
            with closing(sqlite3.connect(path)) as db:
                state,reason=e.app.inspect(db,names[4])
                if reason:raise ValueError('invalid starting state')
                del state['view']['tasks'][0][key]
                e.app.save(db,names[4],state)
            result=e.run(names[4],'step1')
            check('cache',result['reason']=='missing_guard_evidence' and
                  result['result_hash']==migrated['result_hash'],key)
        for sql,why in [("UPDATE state SET seal='bad'",'bad_checksum'),
                        ('UPDATE state SET dirty=1','interrupted')]:
            with closing(sqlite3.connect(path)) as db,db:db.execute(sql)
            result=e.run(names[4],'step1')
            check('cache',result['reason']==why and result['result_hash']==migrated['result_hash'],why)
    finally:
        # Only the six known databases of this new temporary directory. No recursive operations.
        for name in names:
            for suffix in ('','.sqlite-journal','.sqlite-shm','.sqlite-wal'):
                p=runs/(name+(suffix or '.sqlite'))
                if p.parent==runs and p.is_file() and not p.is_symlink():p.unlink()
        if runs.is_dir():runs.rmdir()
        scratch.rmdir()
    print(json.dumps(dict(status='PASS',version=VERSION,verified_files=verified,tests=sum(counts.values()),
        groups=counts,python=sys.version.split()[0],sqlite=sqlite3.sqlite_version,
        elapsed_ms=round((perf_counter()-started)*1000,2)),ensure_ascii=False))
if __name__=='__main__':run()
