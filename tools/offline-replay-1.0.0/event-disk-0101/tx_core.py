# Isolated variant of event-link-0101/event_store.py. The transaction body is reusable.
"""Transactional adapter for event_link. The default database is private to this process."""
from __future__ import annotations
from dataclasses import dataclass
from operator import attrgetter
import json
import sqlite3
from event_link import Event, Decision, resolve, project_resolved

_SCHEMA=(
    'CREATE TABLE IF NOT EXISTS el_facts(scope TEXT,origin TEXT,uid TEXT,raw TEXT,PRIMARY KEY(scope,origin,uid,raw)) WITHOUT ROWID',
    'CREATE TABLE IF NOT EXISTS el_rejected(scope TEXT,origin TEXT,uid TEXT,PRIMARY KEY(scope,origin,uid)) WITHOUT ROWID',
    'CREATE TABLE IF NOT EXISTS el_links(scope TEXT,origin TEXT,uid TEXT,raw TEXT,PRIMARY KEY(scope,origin,uid)) WITHOUT ROWID',
)
_fields=attrgetter(*Event.__dataclass_fields__)
_values=attrgetter(*Decision.__dataclass_fields__)

@dataclass(frozen=True,slots=True)
class Stats:
    received:int
    inserted:int
    passes:int
    examined:int
    writes:int
    affected:tuple[str,...]
    invalidated:tuple[tuple[str,str,str],...]

class EventStore:
    """Use a dedicated SQLite connection; callers retain ownership of supplied connections."""
    def __init__(self, connection=None):
        self._own=connection is None
        self.db=connection if connection is not None else sqlite3.connect(':memory:',isolation_level=None)
        if self.db.in_transaction: raise ValueError('Dedicated connection required')
        for statement in _SCHEMA: self.db.execute(statement)
    def close(self):
        if self._own: self.db.close()
    def __enter__(self): return self
    def __exit__(self,*args): self.close()

    def facts(self,scope):
        return [Event(*json.loads(raw)) for raw, in self.db.execute(
            'SELECT raw FROM el_facts WHERE scope=?',(scope,))]
    def rejected(self,scope):
        return {tuple(row) for row in self.db.execute('SELECT origin,uid FROM el_rejected WHERE scope=?',(scope,))}
    def decisions(self,scope):
        return {(origin,uid):Decision(*json.loads(raw)) for origin,uid,raw in self.db.execute(
            'SELECT origin,uid,raw FROM el_links WHERE scope=?',(scope,))}
    def unresolved(self,scope):
        """Return isolated and waiting decisions without reading message bodies."""
        return {k:d for k,d in self.decisions(scope).items() if d.state in ('waiting','isolated')}
    def project(self,scope,start,step):
        self.db.execute('BEGIN')
        try:
            snapshot=self.facts(scope),self.decisions(scope)
        finally:
            self.db.execute('ROLLBACK')
        return project_resolved(*snapshot,start,step)

    def ingest(self, events=(), *, reject=()):
        """Ingest a complete batch. Reject entries are (scope, origin, uid) tombstones."""
        db=self.db
        db.execute('BEGIN IMMEDIATE')
        try:
            result=self._ingest_active(events,reject=reject)
            db.execute('COMMIT')
            return result
        except BaseException:
            if db.in_transaction:db.execute('ROLLBACK')
            raise

    def _ingest_active(self,events,*,reject=()):
        if not self.db.in_transaction:raise RuntimeError('Outer transaction required')
        received=inserted=examined=0
        invalidated=[]
        changed=set()
        seen=set()
        db=self.db
        initial=db.total_changes
        for ev in events:
            if not isinstance(ev,Event): raise TypeError('Expected Event')
            received+=1
            if ev in seen: continue
            seen.add(ev)
            record=json.dumps(_fields(ev),ensure_ascii=False,separators=(',',':'))
            result=db.execute('INSERT OR IGNORE INTO el_facts VALUES(?,?,?,?)',
                              (ev.scope,ev.origin,ev.uid,record))
            if result.rowcount:
                changed.add(ev.scope)
                inserted+=1
        for entry in reject:
            if not isinstance(entry,tuple) or len(entry)!=3 or not all(
                isinstance(p,str) and p and p==p.strip() for p in entry):
                raise ValueError('Supply (scope,origin,uid)')
            if db.execute('INSERT OR IGNORE INTO el_rejected VALUES(?,?,?)',entry).rowcount:
                changed.add(entry[0])
        for scope in sorted(changed):
            events_in_scope=self.facts(scope)
            examined+=len(events_in_scope)
            old=self.decisions(scope)
            new=resolve(events_in_scope,self.rejected(scope))
            updates=[]
            for key,d in new.items():
                prev=old.get(key)
                if d==prev: continue
                if prev and prev.state in ('original','applied'):
                    invalidated.append((scope,*key))
                updates.append((scope,*key,json.dumps(_values(d),ensure_ascii=False,separators=(',',':'))))
            db.executemany('INSERT INTO el_links VALUES(?,?,?,?) ON CONFLICT(scope,origin,uid) '
                           'DO UPDATE SET raw=excluded.raw',updates)
        writes=db.total_changes-initial
        return Stats(received,inserted,len(changed),examined,writes,tuple(sorted(changed)),tuple(sorted(invalidated)))
