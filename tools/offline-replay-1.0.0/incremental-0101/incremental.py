"""Snapshot + component replay for an append-only event journal. Python stdlib, SQLite JSON1.
Use a new isolated directory; the prior event adapter and its databases are not migrated.
"""
from __future__ import annotations
from collections import defaultdict
from dataclasses import dataclass, fields
from hashlib import sha256
import json
from pathlib import Path
from types import MappingProxyType
import sqlite3
import sys
import uuid
import zlib

ROOT=Path(__file__).resolve().parent
if not (ROOT/'persistent.py').exists():
    sys.path.insert(0,str(ROOT.parent/'event-disk-0101'))
from persistent import Event, BatchConflict, _normalize, _fields
from event_link import Decision, resolve, project_resolved, REASONS

VERSION=1
FILE='synthetic-journal.sqlite'
APP=0x454C4931
INIT=f"""
BEGIN IMMEDIATE;
PRAGMA application_id={APP};
PRAGMA user_version={VERSION};
CREATE TABLE meta(uid TEXT PRIMARY KEY) WITHOUT ROWID;
CREATE TABLE journal(seq INTEGER PRIMARY KEY,token TEXT NOT NULL UNIQUE,
  batch_hash TEXT NOT NULL,chain TEXT NOT NULL,delta TEXT NOT NULL);
CREATE TABLE facts(id INTEGER PRIMARY KEY,scope TEXT,origin TEXT,author TEXT,uid TEXT,
  at TEXT,role INTEGER,raw TEXT,UNIQUE(scope,origin,uid,raw));
CREATE INDEX ix_scope_time ON facts(scope,at,id);
CREATE INDEX ix_uid ON facts(scope,uid);
CREATE INDEX ix_owner ON facts(scope,origin,author,role,uid);
CREATE TABLE identities(scope TEXT,origin TEXT,uid TEXT,variants INTEGER,
  PRIMARY KEY(scope,origin,uid)) WITHOUT ROWID;
CREATE INDEX ix_conflicts ON identities(scope,origin,uid,variants) WHERE variants>1;
CREATE TABLE denied(scope TEXT,origin TEXT,uid TEXT,PRIMARY KEY(scope,origin,uid)) WITHOUT ROWID;
CREATE TABLE edges(scope TEXT,src TEXT,dst TEXT,PRIMARY KEY(scope,src,dst)) WITHOUT ROWID;
CREATE TABLE checkpoint(slot INTEGER PRIMARY KEY CHECK(slot=1),version INTEGER,
  journal_id TEXT,seq INTEGER,batch_hash TEXT,chain TEXT,payload BLOB,checksum TEXT);
COMMIT;
"""
# The graph contains dependencies, not accepted links. A rejected or colliding
# identifier can still affect other decisions, so dependency edges never disappear.
CLOSURE="""
WITH RECURSIVE touched(scope,node) AS (
 SELECT json_extract(value,'$[0]'),'U'||json_extract(value,'$[1]') FROM json_each(?)
 UNION
 SELECT e.scope,e.dst FROM touched t JOIN edges e ON e.scope=t.scope AND e.src=t.node
)
SELECT f.scope,f.raw,d.uid IS NOT NULL
FROM touched t CROSS JOIN facts f INDEXED BY ix_uid
LEFT JOIN denied d ON d.scope=f.scope AND d.origin=f.origin AND d.uid=f.uid
WHERE substr(t.node,1,1)='U' AND f.scope=t.scope AND f.uid=substr(t.node,2)
"""
RANGE='SELECT raw FROM facts WHERE scope=? AND at>=? AND at<? ORDER BY at,id'
CONFLICTS='SELECT origin,uid,variants FROM identities INDEXED BY ix_conflicts WHERE scope=? AND variants>1 ORDER BY origin,uid'
ALL='''SELECT f.scope,f.raw,d.uid IS NOT NULL FROM facts f LEFT JOIN denied d
 ON d.scope=f.scope AND d.origin=f.origin AND d.uid=f.uid'''
METADATA="""SELECT h.seq,h.batch_hash,h.chain,c.version,c.journal_id,c.seq,c.batch_hash,
 c.chain,c.payload,c.checksum,a.batch_hash,a.chain
 FROM (SELECT 1) seed
 LEFT JOIN journal h ON h.seq=(SELECT max(seq) FROM journal)
 LEFT JOIN checkpoint c ON c.slot=1
 LEFT JOIN journal a ON a.seq=c.seq"""
_DECISION_FIELDS=tuple(f.name for f in fields(Decision))

class BadSnapshot(ValueError):pass
class BadJournal(ValueError):pass
class StaleView(RuntimeError):pass

def _dump(x):
    return json.dumps(x,ensure_ascii=False,separators=(',',':'))
def _hash(*args):
    return sha256(_dump(args).encode('utf8')).hexdigest()
def _checksum(meta,body):
    return sha256(_dump(meta).encode()+b'\n'+body).hexdigest()

@dataclass(frozen=True)
class Metrics:
    mode:str
    batches:int
    inserted:int
    examined:int
    scopes:int
    keys:int

class History:
    @classmethod
    def create(cls,directory):
        home=Path(directory).absolute()
        home.mkdir(exist_ok=False)
        return cls(home,True)

    @classmethod
    def open(cls,directory,*,rebuild=False):
        home=Path(directory).absolute()
        path=home/FILE
        if not path.is_file() or path.resolve()!=path or path.stat().st_nlink!=1:
            raise ValueError('Expected a dedicated fixture')
        return cls(home,False,rebuild)

    def __init__(self,home,create,rebuild=False):
        self.db=db=sqlite3.connect((home/FILE).as_uri()+('?mode=rwc' if create else '?mode=rw'),
                                   uri=True,isolation_level=None,timeout=2)
        try:
            if create:
                db.execute('PRAGMA journal_mode=WAL')
                db.executescript(INIT)
                db.execute('INSERT INTO meta VALUES(?)',(uuid.uuid4().hex,))
            if db.execute('PRAGMA application_id').fetchone()[0]!=APP or db.execute('PRAGMA user_version').fetchone()[0]!=VERSION:
                raise BadJournal('Unknown store or journal schema')
            db.execute('PRAGMA synchronous=FULL')
            self.identity=db.execute('SELECT uid FROM meta').fetchone()[0]
            self.restore(rebuild=rebuild)
        except BaseException:
            db.close()
            raise

    @property
    def links(self):
        """Read-only current decisions. Call .copy() to keep a point-in-time view."""
        return MappingProxyType(self._links)

    def close(self):self.db.close()
    def __enter__(self):return self
    def __exit__(self,*args):self.close()

    def _head(self):
        return self.db.execute('SELECT seq,batch_hash,chain FROM journal ORDER BY seq DESC LIMIT 1').fetchone() or (
            0,'',_hash(self.identity))
    def _check_head(self):
        if self._head()!=self.head:raise StaleView('Refresh before writing or projecting')

    def _add(self,e):
        role=1 if e.kind=='original' else 2 if not (e.target or e.item) else 0
        q=self.db.execute
        if not q('INSERT OR IGNORE INTO facts(scope,origin,author,uid,at,role,raw) VALUES(?,?,?,?,?,?,?)',
                 (e.scope,e.origin,e.author,e.uid,e.at,role,_dump(_fields(e)))).rowcount:
            return False
        q('INSERT INTO identities VALUES(?,?,?,1) ON CONFLICT(scope,origin,uid) DO UPDATE SET variants=variants+1',
          (e.scope,e.origin,e.uid))
        node='U'+e.uid
        neighbors=set()
        if e.item:neighbors.add('K'+e.item)
        if e.target:neighbors.add('U'+e.target)
        if role:
            # Unkeyed corrections can depend on all originals from this exact issuer.
            neighbors.update('U'+r[0] for r in q(
                'SELECT uid FROM facts WHERE scope=? AND origin=? AND author=? AND role=?',
                (e.scope,e.origin,e.author,3-role)))
        if neighbors:
            self.db.executemany('INSERT OR IGNORE INTO edges VALUES(?,?,?)',
                ((e.scope,a,b) for other in neighbors for a,b in ((node,other),(other,node))))
        return True

    def _compute(self,seeds=None):
        if seeds is not None and not seeds:return {},0,0
        cursor=(self.db.execute(ALL) if seeds is None else
                self.db.execute(CLOSURE,(_dump(sorted(seeds)),)))
        groups=defaultdict(list)
        denied=defaultdict(set)
        count=0
        for scope,raw,blocked in cursor:
            e=Event(*json.loads(raw))
            groups[scope].append(e)
            count+=1
            if blocked:denied[scope].add(e.key)
        result={}
        for scope,events in groups.items():
            for (origin,uid),d in resolve(events,denied[scope]).items():
                result[scope,origin,uid]=d
        return result,count,len(groups)

    def append(self,token,events=(),*,reject=()):
        if not isinstance(token,str) or not token.strip():raise ValueError('Missing token')
        events,reject,fingerprint=_normalize(events,reject)
        db=self.db
        db.execute('BEGIN IMMEDIATE')
        try:
            self._check_head()
            old=db.execute('SELECT batch_hash FROM journal WHERE token=?',(token,)).fetchone()
            if old:
                if old[0]!=fingerprint:raise BatchConflict('Batch content changed')
                db.execute('ROLLBACK')
                self.metrics=Metrics('duplicate',0,0,0,0,0)
                return self.metrics
            seeds=set()
            inserted=0
            for e in events:
                if self._add(e):
                    seeds.add((e.scope,e.uid))
                    inserted+=1
            for key in reject:
                if db.execute('INSERT OR IGNORE INTO denied VALUES(?,?,?)',key).rowcount:
                    seeds.add((key[0],key[2]))
            delta=_dump([inserted,sorted(seeds)])
            seq=self.head[0]+1
            chain=_hash(self.head[2],seq,token,fingerprint,delta)
            db.execute('INSERT INTO journal VALUES(?,?,?,?,?)',(seq,token,fingerprint,chain,delta))
            changes,n,scopes=self._compute(seeds)
            db.execute('COMMIT')
        except BaseException:
            if db.in_transaction:db.execute('ROLLBACK')
            raise
        self.head=(seq,fingerprint,chain)
        self._links.update(changes)
        self.metrics=Metrics('append',1,inserted,n,scopes,len(changes))
        return self.metrics

    def save(self):
        db=self.db
        db.execute('BEGIN IMMEDIATE')
        try:
            self._check_head()
            meta=(VERSION,self.identity,*self.head)
            payload=zlib.compress(_dump([[*k,*(getattr(d,f) for f in _DECISION_FIELDS)]
                                         for k,d in sorted(self._links.items())]).encode(),1)
            db.execute('INSERT OR REPLACE INTO checkpoint VALUES(1,?,?,?,?,?,?,?)',
                       (*meta,payload,_checksum(meta,payload)))
            db.execute('COMMIT')
            return len(payload)
        except BaseException:
            if db.in_transaction:db.execute('ROLLBACK')
            raise

    def _snapshot(self,row):
        ver,identity,seq,batch,chain,body,checksum=row[:7]
        if all(value is None for value in row):return None
        if ver!=VERSION or identity!=self.identity:raise BadSnapshot('Wrong schema or journal')
        if not isinstance(body,bytes) or _checksum(row[:5],body)!=checksum:
            raise BadSnapshot('Damaged checkpoint')
        anchor=row[7:9] if seq else ('',_hash(self.identity))
        if anchor!=(batch,chain):raise BadSnapshot('Batch hash or sequence mismatch')
        try:
            links={}
            for scope,origin,uid,*fields in json.loads(zlib.decompress(body)):
                d=Decision(*fields)
                if d.reason not in REASONS or (scope,origin,uid) in links:raise ValueError('Invalid link')
                links[scope,origin,uid]=d
            return seq,chain,links
        except (ValueError,TypeError,zlib.error) as ex:raise BadSnapshot('Unreadable checkpoint') from ex

    def restore(self,*,full=False,rebuild=False):
        db=self.db
        db.execute('BEGIN')
        repair=False
        try:
            if full:head=self._head()
            else:
                meta=db.execute(METADATA).fetchone()
                head=meta[:3] if meta[0] is not None else (0,'',_hash(self.identity))
            try:prior=None if full else self._snapshot(meta[3:])
            except BadSnapshot:
                if not rebuild:raise
                prior=None
                repair=True
            seq,chain,links=prior if prior else (0,_hash(self.identity),{})
            start=seq
            seeds=set()
            added=0
            tail=() if seq==head[0] else db.execute(
                'SELECT seq,token,batch_hash,chain,delta FROM journal WHERE seq>? ORDER BY seq',(seq,))
            for pos,token,fingerprint,expected,delta in tail:
                if pos!=seq+1 or _hash(chain,pos,token,fingerprint,delta)!=expected:
                    raise BadJournal('Discontinuous or damaged batch journal')
                count,changed=json.loads(delta)
                added+=count
                if prior:seeds.update(map(tuple,changed))
                seq,chain=pos,expected
            if seq!=head[0] or chain!=head[2]:raise BadJournal('Journal head mismatch')
            changes,n,scopes=self._compute(seeds if prior else None)
            links.update(changes)
        finally:db.execute('ROLLBACK')
        self.head,self._links=head,links
        mode='repaired' if repair else 'incremental' if prior else 'full'
        self.metrics=Metrics(mode,seq-start,added,n,scopes,len(changes))
        if repair:self.save()
        return self.metrics

    def between(self,scope,begin,end):
        """ISO instants with offsets. Half-open interval [begin, end)."""
        from datetime import datetime,timezone
        def utc(value):
            t=datetime.fromisoformat(value)
            if t.utcoffset() is None:raise ValueError('Offset required')
            return t.astimezone(timezone.utc).isoformat(timespec='microseconds')
        return [Event(*json.loads(r[0])) for r in self.db.execute(RANGE,(scope,utc(begin),utc(end)))]

    def collisions(self,scope):
        return self.db.execute(CONFLICTS,(scope,)).fetchall()

    def project(self,scope,start,step):
        self.db.execute('BEGIN')
        try:
            self._check_head()
            events=[Event(*json.loads(r[0])) for r in self.db.execute('SELECT raw FROM facts WHERE scope=?',(scope,))]
        finally:self.db.execute('ROLLBACK')
        decisions={e.key:self._links[scope,e.origin,e.uid] for e in events}
        return project_resolved(events,decisions,start,step)

