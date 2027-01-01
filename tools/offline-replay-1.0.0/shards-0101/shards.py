"""Lazy, domain-partitioned event projections. One writer, independent readers.
A route explicitly places one correction in another domain; never infer it from text.
"""
from __future__ import annotations
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from types import MappingProxyType
import json, sqlite3, sys, uuid, zlib

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT.parent/'incremental-0101'))
from incremental import (History, INIT, Event, BadJournal, BadSnapshot, BatchConflict,
    _normalize, _hash, _checksum, _dump, _DECISION_FIELDS, Decision, resolve,
    REASONS, project_resolved, StaleView)

FORMAT=1
APP_ID=0x53484331
FILE='domain-journal.sqlite'
SCHEMA=f"""
BEGIN IMMEDIATE;
PRAGMA application_id={APP_ID};
CREATE TABLE domains(scope TEXT PRIMARY KEY, revision INTEGER NOT NULL, latest INTEGER NOT NULL,
  saved INTEGER NOT NULL DEFAULT 0, anchor INTEGER NOT NULL DEFAULT 0,
  wide INTEGER NOT NULL DEFAULT 0, seal TEXT NOT NULL DEFAULT '',proof TEXT NOT NULL DEFAULT '') WITHOUT ROWID;
CREATE INDEX ix_dirty ON domains(scope) WHERE revision!=saved;
CREATE TABLE fragments(scope TEXT PRIMARY KEY, format INTEGER, store TEXT, revision INTEGER,
  seq INTEGER, batch_hash TEXT, chain TEXT, size INTEGER, body BLOB, seal TEXT) WITHOUT ROWID;
CREATE TABLE routes(src TEXT,origin TEXT,uid TEXT,dst TEXT,PRIMARY KEY(src,origin,uid)) WITHOUT ROWID;
CREATE INDEX ix_reverse ON routes(dst,src);
CREATE TABLE pending(scope TEXT,uid TEXT,PRIMARY KEY(scope,uid)) WITHOUT ROWID;
COMMIT;
"""
REACH="""WITH RECURSIVE reach(s) AS (
  SELECT value FROM json_each(?)
  UNION SELECT r.dst FROM reach t JOIN routes r ON r.src=t.s
  UNION SELECT r.src FROM reach t JOIN routes r ON r.dst=t.s)
  SELECT s FROM reach"""
FETCH="""SELECT d.scope,d.revision,d.saved,d.wide,d.anchor,d.seal,f.format,f.store,
 f.revision,f.seq,f.batch_hash,f.chain,f.size,f.body,f.seal,j.batch_hash,j.chain,
 d.latest,d.proof,t.chain
 FROM json_each(?) wanted JOIN domains d ON d.scope=wanted.value
 LEFT JOIN fragments f ON f.scope=d.scope LEFT JOIN journal j ON j.seq=d.anchor
 LEFT JOIN journal t ON t.seq=d.latest"""

@dataclass(frozen=True)
class Route:
    source:str
    origin:str
    uid:str
    destination:str   # empty removes an existing binding
    @property
    def key(self):return self.source,self.origin,self.uid

@dataclass
class Cost:
    loaded:int=0
    read_bytes:int=0
    unpacked_bytes:int=0
    decisions_decoded:int=0
    examined:int=0
    calculated:int=0
    passes:int=0
    rebuilt:int=0

def pack(scope,store,rev,head,records):
    payload=_dump([[o,u,*(getattr(d,k) for k in _DECISION_FIELDS)]
                  for (o,u),d in sorted(records.items())]).encode()
    body=zlib.compress(payload,1)
    meta=(scope,FORMAT,store,rev,*head,len(payload))
    return (*meta,body,_checksum(meta,body))

class Shards:
    _add=History._add
    _compute=History._compute
    _head=History._head
    _check_head=History._check_head

    @classmethod
    def create(cls,directory):
        path=Path(directory).absolute()
        path.mkdir(exist_ok=False)
        return cls(path,True)

    @classmethod
    def open(cls,directory,*,fallback=False):
        path=Path(directory).absolute()
        file=path/FILE
        if not file.is_file() or file.resolve()!=file or file.stat().st_nlink!=1:
            raise ValueError('Expected a dedicated shard store')
        return cls(path,False,fallback)

    def __init__(self,path,create,fallback=False):
        self.db=db=sqlite3.connect((path/FILE).as_uri()+('?mode=rwc' if create else '?mode=rw'),
                                    uri=True,isolation_level=None,timeout=2)
        try:
            if create:
                db.execute('PRAGMA journal_mode=WAL')
                db.executescript(INIT+SCHEMA)
                db.execute('INSERT INTO meta VALUES(?)',(uuid.uuid4().hex,))
            if db.execute('PRAGMA application_id').fetchone()[0]!=APP_ID or db.execute('PRAGMA user_version').fetchone()[0]!=1:
                raise BadJournal('Wrong database or schema')
            db.execute('PRAGMA synchronous=FULL')
            self.identity=db.execute('SELECT uid FROM meta').fetchone()[0]
            self.fallback=fallback
            self.restore()
        except BaseException:
            db.close()
            raise

    def close(self):self.db.close()
    def __enter__(self):return self
    def __exit__(self,*args):self.close()

    @contextmanager
    def _transaction(self,write=False):
        self.db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
        try:
            yield
            self.db.execute('COMMIT' if write else 'ROLLBACK')
        except BaseException:
            if self.db.in_transaction:self.db.execute('ROLLBACK')
            raise

    def _reach(self,scopes):
        if not scopes:return set()
        return {row[0] for row in self.db.execute(REACH,(_dump(sorted(scopes)),))}

    def _pending(self,scopes):
        out=defaultdict(list)
        if scopes:
            for s,u in self.db.execute('SELECT scope,uid FROM pending WHERE scope IN '
                    '(SELECT value FROM json_each(?)) ORDER BY scope,uid',(_dump(sorted(scopes)),)):
                out[s].append(u)
        return out

    def _route(self,r):
        src,o,uid=r.key
        if any(not isinstance(x,str) or not x.strip() for x in r.key) or not isinstance(r.destination,str):
            raise ValueError('Invalid route')
        if not r.destination:
            self.db.execute('DELETE FROM routes WHERE src=? AND origin=? AND uid=?',r.key)
            return
        if src==r.destination or not r.destination.strip():raise ValueError('Invalid route target')
        facts=[Event(*json.loads(row[0])) for row in self.db.execute(
            'SELECT raw FROM facts WHERE scope=? AND origin=? AND uid=?',r.key)]
        if not facts or any(e.kind!='correction' or not e.target for e in facts):
            raise ValueError('Only an explicit correction may be routed')
        self.db.execute('INSERT OR REPLACE INTO routes VALUES(?,?,?,?)',(*r.key,r.destination))

    def append(self,token,events=(),*,reject=(),routes=()):
        if not isinstance(token,str) or not token.strip():raise ValueError('Invalid batch token')
        rows,rejected,fp=_normalize(events,reject)
        bindings=tuple(routes)
        if len({r.key for r in bindings})!=len(bindings):raise ValueError('Ambiguous route update')
        if bindings:fp=_hash(fp,sorted((*r.key,r.destination) for r in bindings))
        q=self.db.execute
        with self._transaction(True):
            self._check_head()
            old=q('SELECT batch_hash FROM journal WHERE token=?',(token,)).fetchone()
            if old:
                if old[0]!=fp:raise BatchConflict('Batch content changed')
                return ()
            seeds={(e.scope,e.uid) for e in rows if self._add(e)}
            for k in rejected:
                if q('INSERT OR IGNORE INTO denied VALUES(?,?,?)',k).rowcount:seeds.add((k[0],k[2]))
            direct={s for s,_ in seeds}|{r.source for r in bindings}
            previous=self._reach(direct)
            for r in bindings:self._route(r)
            affected=previous|self._reach(direct)
            # Both former and current neighbors need invalidation on a retarget.
            wide=affected if bindings else set()
            if not bindings and affected:
                endpoints=q('SELECT src,dst FROM routes WHERE src IN (SELECT value FROM json_each(?))',
                            (_dump(sorted(affected)),))
                wide={s for pair in endpoints for s in pair}
            seq=self.head[0]+1
            delta=_dump([sorted(seeds),sorted(affected),sorted(wide)])
            chain=_hash(self.head[2],seq,token,fp,delta)
            q('INSERT INTO journal VALUES(?,?,?,?,?)',(seq,token,fp,chain,delta))
            self.db.executemany('INSERT OR IGNORE INTO pending VALUES(?,?)',sorted(seeds))
            self.db.executemany("""INSERT INTO domains(scope,revision,latest,wide) VALUES(?,1,?,?)
              ON CONFLICT(scope) DO UPDATE SET revision=revision+1,latest=excluded.latest,
              wide=max(wide,excluded.wide)""",[(s,seq,int(s in wide)) for s in sorted(affected)])
            keys=self._pending(affected)
            revisions=q('SELECT scope,revision,wide FROM domains WHERE scope IN '
                        '(SELECT value FROM json_each(?))',(_dump(sorted(affected)),)).fetchall()
            self.db.executemany('UPDATE domains SET proof=? WHERE scope=?',
                [(_hash(s,r,seq,w,chain,keys[s]),s) for s,r,w in revisions])
        self.head=(seq,fp,chain)
        for s in affected:self._cache.pop(s,None)
        return tuple(sorted(affected))

    def _read(self,row):
        s,rev,saved,wide,anchor,seal,ver,store,fr,seq,batch,chain,size,body,tag,expected,history=row[:17]
        if not saved and not anchor and body is None:return {}
        if isinstance(body,bytes):self.cost.read_bytes+=len(body)
        meta=(s,ver,store,fr,seq,batch,chain,size)
        if (ver!=FORMAT or store!=self.identity or fr!=saved or seq!=anchor or
            (batch,chain)!=(expected,history) or not isinstance(body,bytes) or tag!=seal
            or tag!=_checksum(meta,body) or type(size)!=int or size<0):
            raise BadSnapshot('Invalid domain header, anchor or payload')
        try:
            payload=zlib.decompress(body)
            if len(payload)!=size:raise BadSnapshot('Invalid unpacked size')
            self.cost.unpacked_bytes+=len(payload)
            out={}
            for o,u,*fields in json.loads(payload):
                d=Decision(*fields)
                if d.reason not in REASONS or (o,u) in out:raise ValueError('Invalid decision')
                out[o,u]=d
            self.cost.decisions_decoded+=len(out)
            return out
        except (ValueError,zlib.error,TypeError) as error:
            raise BadSnapshot('Invalid domain decisions') from error

    def _effective(self,scopes):
        """Only explicit references move. Other same-name objects remain domain-local."""
        if not scopes:return {},{}
        keys=_dump(sorted(scopes))
        routes={(s,o,u):dst for s,o,u,dst in self.db.execute(
            'SELECT src,origin,uid,dst FROM routes WHERE src IN (SELECT value FROM json_each(?))',(keys,))}
        groups={s:[] for s in scopes}
        rejected=defaultdict(set)
        for s,o,u in self.db.execute('SELECT scope,origin,uid FROM denied WHERE scope IN '
                                      '(SELECT value FROM json_each(?))',(keys,)):
            rejected[s].add((o,u))
        for scope,raw,denied in self.db.execute("""SELECT f.scope,f.raw,d.uid IS NOT NULL
              FROM facts f LEFT JOIN denied d ON (d.scope,d.origin,d.uid)=(f.scope,f.origin,f.uid)
              WHERE f.scope IN (SELECT value FROM json_each(?))""",(keys,)):
            e=Event(*json.loads(raw))
            dst=routes.get((scope,*e.key),scope)
            if dst not in groups:raise BadJournal('Incomplete dependency set')
            groups[dst].append(replace(e,scope=dst) if dst!=scope else e)
            if denied:rejected[dst].add(e.key)
        return groups,rejected

    def _load(self,requested):
        missing=set(requested)-self._cache.keys()
        if not missing:return
        fetch=self.db.execute(FETCH,(_dump(sorted(missing)),)).fetchall()
        pending=self._pending({r[0] for r in fetch if r[1]!=r[2]})
        tmp={}
        wide=set()
        for row in fetch:
            s,rev,saved,broad=row[:4]
            latest,proof,chain=row[17:]
            if rev!=saved and (not chain or proof!=_hash(s,rev,latest,broad,chain,pending[s])):
                raise BadJournal('Domain delta metadata mismatch')
            try:tmp[s]=self._read(row)
            except BadSnapshot:
                if not self.fallback:raise
                tmp[s]={}
                wide.add(s)
                self._repair.add(s)
                self.cost.rebuilt+=1
            if broad:wide.add(s)
        if set(tmp)!=missing:raise KeyError('Unknown domain')
        if wide:
            wide=self._reach(wide)
            groups,rejected=self._effective(wide)
            for s,events in groups.items():
                tmp[s]=resolve(events,rejected[s])
                self.cost.examined+=len(events)
                self.cost.calculated+=len(tmp[s])
                self.cost.passes+=1
        narrow=missing-wide
        if narrow:
            seeds={(s,u) for s in narrow for u in pending[s]}
            delta,n,passes=self._compute(seeds)
            self.cost.examined+=n
            self.cost.passes+=passes
            self.cost.calculated+=len(delta)
            for (s,o,u),d in delta.items():tmp[s][o,u]=d
        self.cost.loaded+=len(missing)
        self._cache.update(tmp)

    def _dirty(self):
        return {s for s, in self.db.execute('SELECT scope FROM domains INDEXED BY ix_dirty WHERE revision!=saved')}

    def restore(self):
        self._cache={}
        self._repair=set()
        self.cost=Cost()
        with self._transaction():
            self.head=self._head()
            dirty=self._dirty()
            self._load(dirty)
        return self.cost

    @property
    def cached(self):return frozenset(self._cache)

    def domain(self,s):
        with self._transaction():
            self._check_head()
            self._load({s})
            return MappingProxyType(self._cache[s])

    def all_links(self):
        with self._transaction():
            self._check_head()
            scopes={r[0] for r in self.db.execute('SELECT scope FROM domains')}
            self._load(scopes)
            return {(s,o,k):d for s in scopes for (o,k),d in self._cache[s].items()}

    def project(self,s,start,step):
        with self._transaction():
            self._check_head()
            self._load({s})
            groups,_=self._effective(self._reach({s}))
            decisions=self._cache[s].copy()
        return project_resolved(groups[s],decisions,start,step)

    def save(self):
        with self._transaction(True):
            self._check_head()
            dirty=self._dirty()|self._repair
            self._load(dirty)
            for s in sorted(dirty):
                rev=self.db.execute('SELECT revision FROM domains WHERE scope=?',(s,)).fetchone()[0]
                row=pack(s,self.identity,rev,self.head,self._cache[s])
                self.db.execute('INSERT OR REPLACE INTO fragments VALUES(?,?,?,?,?,?,?,?,?,?)',row)
                self.db.execute("UPDATE domains SET saved=revision,anchor=?,seal=?,wide=0,proof='' WHERE scope=?",
                                (self.head[0],row[-1],s))
                self.db.execute('DELETE FROM pending WHERE scope=?',(s,))
        self._repair.clear()
        return tuple(sorted(dirty))
