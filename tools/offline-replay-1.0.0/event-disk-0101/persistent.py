"""Durable transaction adapter for the event-link prototype. Standard library only.

Create a fresh store with Durable.create(new_directory). Use Durable.open(directory)
to recover it. One dedicated connection per worker. The only network-free dependencies
are tx_core.py and the sibling event-link module. Receipts cover normalized event sets.
"""
from __future__ import annotations
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import sqlite3
import sys

BASE=Path(__file__).resolve().parent
if not (BASE/'event_link.py').exists():
    sys.path.insert(0,str(BASE.parent/'event-link-0101'))
from tx_core import EventStore, Stats, Event, _fields

APP_ID=0x454C5431
VERSION=1
NAME='events.sqlite'
TABLES={'el_facts','el_links','el_rejected','el_batches'}
class BatchConflict(ValueError):
    """A caller reused an acknowledged token for a different logical batch."""

@dataclass(frozen=True,slots=True)
class Ack:
    token:str
    fingerprint:str
    replayed:bool
    stats:Stats
    committed_inserts:int

def _normalize(events,reject):
    """Canonical identity ignores ordering, duplicate rows and timezone spelling."""
    rows=tuple(events)
    tombstones=tuple(reject)
    for e in rows:
        if not isinstance(e,Event):raise TypeError('Expected Event')
    for x in tombstones:
        if not isinstance(x,tuple) or len(x)!=3 or not all(
                isinstance(k,str) and k.strip() and k==k.strip() for k in x):
            raise ValueError('Malformed rejection key')
    def pack(obj):
        return json.dumps(obj,separators=(',',':'),ensure_ascii=False).encode('utf8')
    raw=sorted({pack(_fields(e)) for e in rows})
    digest=hashlib.sha256(b'event-batch-v1\n')
    for row in raw:
        digest.update(row+b'\n')
    digest.update(b'reject\n'+pack(sorted(set(tombstones))))
    return rows,tombstones,digest.hexdigest()

class Durable(EventStore):
    def __init__(self,connection,*,initialize=False,persistent=True):
        db=connection
        try:
            if initialize:
                if persistent:
                    db.execute('PRAGMA page_size=2048')
                    if db.execute('PRAGMA journal_mode=WAL').fetchone()[0]!='wal':
                        raise RuntimeError('WAL not supported')
                db.execute('PRAGMA synchronous=FULL')
                super().__init__(db)
                db.execute('BEGIN IMMEDIATE')
                db.execute("""CREATE TABLE el_batches(
                    token TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, inserted INTEGER NOT NULL
                    ) WITHOUT ROWID""")
                db.execute(f'PRAGMA application_id={APP_ID}')
                db.execute(f'PRAGMA user_version={VERSION}')
                db.execute('COMMIT')
            else:
                if db.execute('PRAGMA application_id').fetchone()[0]!=APP_ID:
                    raise ValueError('Not an event lab store')
                if db.execute('PRAGMA user_version').fetchone()[0]!=VERSION:
                    raise ValueError('Unsupported event store version')
                names={r[0] for r in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
                if not TABLES.issubset(names):raise ValueError('Incomplete schema')
                if db.execute('PRAGMA journal_mode').fetchone()[0]!='wal':
                    raise ValueError('Unexpected journal mode')
                db.execute('PRAGMA synchronous=FULL')
                self.db=db
            if db.execute('PRAGMA synchronous').fetchone()[0]!=2:
                raise RuntimeError('Durable sync is unavailable')
            self._own=True
        except BaseException:
            db.close()
            raise

    @classmethod
    def memory(cls):
        return cls(sqlite3.connect(':memory:',isolation_level=None),initialize=True,persistent=False)

    @classmethod
    def create(cls,directory,*,timeout=2.0):
        directory=Path(directory).absolute()
        directory.mkdir(exist_ok=False)
        return cls(sqlite3.connect(str(directory/NAME),isolation_level=None,timeout=timeout),initialize=True)

    @classmethod
    def open(cls,directory,*,timeout=2.0):
        directory=Path(directory).absolute()
        file=directory/NAME
        if (file.resolve()!=file or not file.is_file() or file.stat().st_nlink!=1):
            raise ValueError('A dedicated store is required')
        for suffix in ('-wal','-shm','-journal'):
            side=Path(str(file)+suffix)
            if side.is_symlink() or (side.exists() and (not side.is_file() or side.stat().st_nlink!=1)):
                raise ValueError('Unsafe sidecar')
        return cls(sqlite3.connect(file.as_uri()+'?mode=rw',uri=True,isolation_level=None,timeout=timeout))

    def receipt(self,token):
        return self.db.execute('SELECT fingerprint,inserted FROM el_batches WHERE token=?',(token,)).fetchone()

    def submit(self,token,events=(),*,reject=()):
        """Commit facts, decisions, human rejections and a delivery token together."""
        if not isinstance(token,str) or not token or token.strip()!=token or len(token)>192 or '\x00' in token:
            raise ValueError('Invalid batch token')
        rows,rejections,digest=_normalize(events,reject)
        db=self.db
        if db.in_transaction:
            raise RuntimeError('Submit requires a dedicated connection outside any transaction')
        def previous_ack(prev):
            if prev[0]!=digest:
                raise BatchConflict('Different input for this token; no changes applied')
            return Ack(token,digest,True,Stats(len(rows),0,0,0,0,(),()),prev[1])
        # Committed receipts are immutable. A retry must not wait on an unrelated writer.
        existing=self.receipt(token)
        if existing is not None:
            return previous_ack(existing)
        db.execute('BEGIN IMMEDIATE')
        try:
            # A competing transaction could have committed since the first lookup.
            prev=self.receipt(token)
            if prev is not None:
                result=previous_ack(prev)
            else:
                stats=self._ingest_active(rows,reject=rejections)
                db.execute('INSERT INTO el_batches VALUES(?,?,?)',(token,digest,stats.inserted))
                result=Ack(token,digest,False,stats,stats.inserted)
            db.execute('COMMIT')
            return result
        except BaseException:
            if db.in_transaction:db.execute('ROLLBACK')
            raise

