"""Adaptive snapshot reader. A new standalone SQLite store, never a migration.
Contents in this prototype are synthetic only. Calls to read never repair on disk.
"""
from __future__ import annotations
from dataclasses import dataclass
from types import MappingProxyType
import json
from pathlib import Path
import sys
import zlib
ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT.parent/'shards-0101'))
from shards import (Shards, Route, Event, Cost, Decision, FETCH, REASONS, pack,
                    _DECISION_FIELDS, _dump, _checksum, _hash, BadSnapshot, BadJournal,
                    resolve, project_resolved)

FORMAT=1
CAT="""SELECT d.scope,d.revision,d.saved,d.wide,d.anchor,d.seal,d.latest,d.proof,
 j.chain,CASE WHEN typeof(f.size)='integer' AND f.size>0 THEN f.size ELSE 0 END
 FROM domains d LEFT JOIN journal j ON j.seq=d.latest
 LEFT JOIN fragments f ON f.scope=d.scope"""
CREATE="""CREATE TABLE bundle(id INTEGER PRIMARY KEY CHECK(id=1),version INTEGER,store TEXT,
 seq INTEGER,batch TEXT,chain TEXT,manifest TEXT,unpacked INTEGER,body BLOB,seal TEXT)"""

@dataclass(frozen=True,slots=True)
class Catalog:
    revision:int
    saved:int
    broad:int
    anchor:int
    seal:str
    latest:int
    proof:str
    chain:str
    size:int

@dataclass
class Meter(Cost):
    inflates:int=0
    attempts:int=0
    hits:int=0

@dataclass(frozen=True)
class Plan:
    choice:str
    reason:str
    total:int
    dirty:int
    propagated:int
    targets:int
    hits:int
    missing:int
    plain_bytes:int
    total_bytes:int

def decide(index,targets,cache,overhead=768):
    """Prices a per-fragment decode in equivalent uncompressed bytes."""
    dirty={s for s,r in index.items() if r.saved!=r.revision}
    need=targets|dirty
    missing=need-cache
    broad={s for s in missing if index[s].broad}
    base={s for s in missing-broad if index[s].saved}
    size=sum(index[s].size for s in base)
    total=sum(r.size for r in index.values() if r.saved)
    if not missing:
        choice,reason='cache','all required revisions cached'
    elif not base:
        choice,reason='direct','new or propagated domains have no reusable base'
    elif any(index[s].size==0 for s in base):
        choice,reason='whole','missing or invalid fragment length'
    elif len(index)==1:
        choice,reason='shards','one payload, no whole-manifest decoding needed'
    elif len(base)==len(index) or size+overhead*len(base)>=total+overhead:
        choice,reason='whole','requested payload plus fragment overhead is dense'
    else:
        choice,reason='shards','partial payload or usable warm entries'
    return Plan(choice,reason,len(index),len(dirty),len(broad),len(targets),
                len(need)-len(missing),len(missing),size,total),missing,broad,base

def _manifest(index):
    return _hash(sorted((s,r.saved,r.anchor,r.seal) for s,r in index.items() if r.saved))

class Adaptive(Shards):
    """One connection per reader. read(None) requests all scopes. read([]) only refreshes changes."""
    def __init__(self,path,create,fallback=True):
        super().__init__(path,create,fallback)
        try:
            if create:self.db.execute(CREATE)
            elif not self.db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='bundle'").fetchone():
                raise BadJournal('Use an adaptive store')
        except BaseException:
            self.close()
            raise

    @classmethod
    def open(cls,directory,*,fallback=True):
        return super().open(directory,fallback=fallback)

    def restore(self):
        # SQLite connection opened. Defer the payload choice until the query is known.
        self.head=self._head()
        self._version=self._data_version()
        self._cache={}
        self._repair=set()
        self._index=None
        self._replace_bundle=False
        self.cost=Meter()
        self.plan=None
        self.mode='idle'
        self.failures=[]

    def _data_version(self):
        # A peer may checkpoint without appending a journal entry.
        return self.db.execute('PRAGMA data_version').fetchone()[0]

    def append(self,*args,**kwargs):
        changed=super().append(*args,**kwargs)
        if changed:self._index=None
        return changed

    def _catalog(self):
        if self._index is None:
            self._index={s:Catalog(*r) for s,*r in self.db.execute(CAT)}
        return self._index

    def _whole(self,index):
        record=self.db.execute("""SELECT b.version,b.store,b.seq,b.batch,b.chain,b.manifest,
              b.unpacked,b.body,b.seal,j.batch_hash,j.chain
              FROM bundle b LEFT JOIN journal j ON j.seq=b.seq WHERE b.id=1""").fetchone()
        if not record:raise BadSnapshot('whole missing')
        version,store,pos,batch,chain,manifest,size,body,seal,fp,prev=record
        if isinstance(body,bytes):self.cost.read_bytes+=len(body)
        if (version!=FORMAT or store!=self.identity or (batch,chain)!=(fp,prev)
                or type(size)!=int or size<=0 or manifest!=_manifest(index) or not isinstance(body,bytes)
                or seal!=_checksum(record[:7],body)):
            raise BadSnapshot('whole header or checksum')
        result={}
        try:
            self.cost.inflates+=1
            plain=zlib.decompress(body)
            self.cost.unpacked_bytes+=len(plain)
            if len(plain)!=size:raise ValueError('whole length')
            for s,rows in json.loads(plain):
                if s in result:raise ValueError('duplicate domain')
                entries={}
                for origin,uid,*state in rows:
                    d=Decision(*state)
                    if d.reason not in REASONS or (origin,uid) in entries:raise ValueError('bad entry')
                    entries[origin,uid]=d
                self.cost.decisions_decoded+=len(entries)
                result[s]=entries
            if set(result)!={s for s,r in index.items() if r.saved}:raise ValueError('missing domain')
        except (ValueError,TypeError,zlib.error) as ex:raise BadSnapshot('whole decoding') from ex
        return result

    def _parts(self,base):
        records=self.db.execute(FETCH,(_dump(sorted(base)),))
        result={}
        for row in records:
            prior=self.cost.unpacked_bytes
            if type(row[12])!=int or row[12]<=0:raise BadSnapshot('invalid fragment length')
            result[row[0]]=super()._read(row)
            if self.cost.unpacked_bytes>prior:self.cost.inflates+=1
        if set(result)!=base:raise BadSnapshot('fragment set incomplete')
        return result

    def _choose_payload(self,index,base,method):
        order=(method,'whole' if method=='shards' else 'shards')
        for mode in order:
            self.cost.attempts+=1
            try:
                loaded=self._whole(index) if mode=='whole' else self._parts(base)
                self.mode=mode
                return loaded
            except BadSnapshot as error:
                self.failures.append((mode,str(error)))
                if mode=='whole':self._replace_bundle=True
                else:self._repair.update(base)
                if not self.fallback:raise
        self.mode='rebuild'
        return {}

    def _materialize(self,targets,strategy,overhead):
        if strategy not in {'auto','shards','whole'}:raise ValueError('Invalid strategy')
        if type(overhead)!=int or overhead<0:raise ValueError('Invalid fragment overhead')
        index=self._catalog()
        wanted=set(index) if targets is None else set(targets)
        if not wanted<=index.keys():raise KeyError('Unknown domain')
        self.plan,missing,wide,base=decide(index,wanted,set(self._cache),overhead)
        self.cost.hits=self.plan.hits
        self.mode=self.plan.choice
        if missing:
            dirty={s for s in missing if index[s].revision!=index[s].saved}
            pending=self._pending(dirty)
            for s in dirty:
                r=index[s]
                if not r.chain or r.proof!=_hash(s,r.revision,r.latest,r.broad,r.chain,pending[s]):
                    raise BadJournal('Untrusted dirty index; snapshot switching cannot repair it')
            work={s:{} for s in missing}
            if base:
                self._repair.update(s for s in base if index[s].size==0)
                mode=self.plan.choice if strategy=='auto' else strategy
                decoded=self._choose_payload(index,base,mode)
                if self.mode=='rebuild':
                    self.cost.rebuilt+=len(base)
                    wide.update(base)
                else:
                    for s in base:work[s]=decoded[s]
                    # The whole representation also yields verified unrequested clean entries.
                    for s,values in decoded.items():
                        if s not in self._cache and s not in work and index[s].saved==index[s].revision:
                            work[s]=values
            if wide:
                wide=self._reach(wide)
                grouped,denied=self._effective(wide)
                for s,events in grouped.items():
                    work[s]=resolve(events,denied[s])
                    self.cost.examined+=len(events)
                    self.cost.calculated+=len(work[s])
                    self.cost.passes+=1
            delta,n,passes=self._compute({(s,u) for s in dirty-wide for u in pending[s]})
            self.cost.examined+=n
            self.cost.calculated+=len(delta)
            self.cost.passes+=passes
            for (s,o,u),decision in delta.items():work[s][o,u]=decision
            self.cost.loaded=len(work)
            self._cache.update(work)
        return {s:MappingProxyType(self._cache[s]) for s in wanted}

    def read(self,targets=None,*,cold=False,strategy='auto',overhead=768):
        """Always return only requested domains. A new journal head invalidates peer caches."""
        if isinstance(targets,str):targets=(targets,)
        with self._transaction():
            now=self._head()
            version=self._data_version()
            if now!=self.head or version!=self._version or cold:
                self.head=now
                self._version=version
                self._cache.clear()
                self._index=None
            self.cost=Meter()
            self.failures=[]
            return self._materialize(targets,strategy,overhead)

    def domain(self,s):return self.read([s])[s]

    def all_links(self):
        return {(s,o,u):d for s,items in self.read().items() for (o,u),d in items.items()}

    def project(self,s,start,step):
        decisions=self.domain(s)
        with self._transaction():
            self._check_head()
            groups,_=self._effective(self._reach({s}))
        return project_resolved(groups[s],decisions,start,step)

    def save(self):
        """Explicit dual checkpoint. Both representations are sealed in a single transaction."""
        with self._transaction(True):
            self._check_head()
            self._index=None
            self.cost=Meter()
            self.failures=[]
            self._materialize(None,'auto',768)
            dirty=self._dirty()|self._repair
            if not dirty and not self._replace_bundle:return ()
            for s in sorted(dirty):
                row=pack(s,self.identity,self._catalog()[s].revision,self.head,self._cache[s])
                self.db.execute('INSERT OR REPLACE INTO fragments VALUES(?,?,?,?,?,?,?,?,?,?)',row)
                self.db.execute("UPDATE domains SET saved=revision,anchor=?,seal=?,wide=0,proof='' WHERE scope=?",
                                (self.head[0],row[-1],s))
                self.db.execute('DELETE FROM pending WHERE scope=?',(s,))
            self._index=None
            index={s:Catalog(*r) for s,*r in self.db.execute(CAT)}
            payload=_dump([[s,[[o,u,*(getattr(d,k) for k in _DECISION_FIELDS)]
                            for (o,u),d in sorted(self._cache[s].items())]] for s in sorted(index)]).encode()
            body=zlib.compress(payload,1)
            meta=(FORMAT,self.identity,*self.head,_manifest(index),len(payload))
            self.db.execute('INSERT OR REPLACE INTO bundle VALUES(1,?,?,?,?,?,?,?,?,?)',
                            (*meta,body,_checksum(meta,body)))
        self._repair.clear()
        self._replace_bundle=False
        self._index=index
        return tuple(sorted(dirty))

