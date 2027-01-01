"""Reversible confirmation protocol for the fictional review demo, not live CourseHub.

The caller supplies trusted review rows; the shipped CLI uses only fixed sim-* fixtures.
No real task/receiver database is accepted by the CLI.
"""
from contextlib import contextmanager
from datetime import datetime
import hashlib
import json
import re
import sqlite3

SIM = re.compile(r"sim-[a-z0-9-]{1,32}")
ZERO = "0" * 64


class Refusal(ValueError):
    pass


class InjectedFailure(RuntimeError):
    pass


def require(condition, reason):
    if not condition:
        raise Refusal(reason)


def pack(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(pack(value).encode("utf-8")).hexdigest()


def instant(value):
    try:
        dt = datetime.fromisoformat(value)
        require(dt.utcoffset() is not None, "timezone_required")
        return dt
    except (TypeError, ValueError) as exc:
        raise Refusal("invalid_fact_time") from exc


def proof(row):
    """Use only a candidate from the reviewed synthetic source pipeline."""
    require(row.get("status") == "candidate", "review_not_candidate")
    e = row.get("evidence") or {}
    require(e.get("verified_source") is True, "source_not_verified")
    fields = ("course", "source", "room", "author", "id", "item")
    require(all(isinstance(e.get(k), str) and SIM.fullmatch(e[k]) for k in fields),
            "missing_stable_identity")
    require(type(e.get("forwarded")) is bool, "missing_forward_provenance")
    observed = instant(e.get("received_at"))
    authored = instant(row.get("authored_at"))
    if e["forwarded"]:
        require(instant(e.get("original_sent_at")) == authored and authored <= observed,
                "invalid_forward_provenance")
    else:
        require(e.get("original_sent_at") is None and authored == observed, "conflicting_authored_time")
    namespace = "/".join((e["course"], e["source"], e["room"]))
    event = namespace + "/" + e["id"]
    root = row.get("root_key")
    require(isinstance(root, str) and root.startswith(namespace + "/") and
            SIM.fullmatch(root[len(namespace)+1:]), "unscoped_root")
    kind = e.get("kind")
    require(kind in ("original", "change", "cancel"), "unknown_action")
    target = e.get("target")
    if kind == "original":
        require(root == event and target == "", "bad_original_reference")
        parent = None
    else:
        require(isinstance(target, str) and SIM.fullmatch(target) and target != e["id"]
                and row.get("link_reason") == "reference", "explicit_target_required")
        parent = namespace + "/" + target
    after = row.get("after")
    before = row.get("before")
    def value(v):
        require(type(v) is dict and set(v) == {"status", "deadline", "item"} and
                v["status"] in ("open", "cancelled") and v["item"] == e["item"],
                "invalid_reviewed_task_value")
        instant(v["deadline"])
    value(after)
    if kind == "original":
        require(before is None and after["status"] == "open", "invalid_baseline")
    else:
        value(before)
        require(before["status"] == "open", "previous_not_active")
        if kind == "cancel":
            require(e.get("body") == "作业取消。" and after["status"] == "cancelled" and
                    before["deadline"] == after["deadline"], "invalid_cancellation")
        else:
            require(after["status"] == "open", "invalid_change")
    # Exclude receive time from native fact identity: the same verified original
    # may be received again. Preserve observation time separately for evidence.
    fact = dict(event=event, root=root, author=e["author"], item=e["item"], kind=kind,
                parent=parent, authored_at=row["authored_at"], forwarded=e["forwarded"],
                original_sent_at=e["original_sent_at"], body=e["body"], verified_source=True)
    return dict(fact=fact, event_digest=digest(fact), received_at=e["received_at"],
                before=before, after=after)


SCHEMA = """
CREATE TABLE tasks (id TEXT PRIMARY KEY, revision INTEGER NOT NULL CHECK(revision>=1), value TEXT NOT NULL);
CREATE TABLE events (id TEXT PRIMARY KEY, root TEXT NOT NULL REFERENCES tasks(id), author TEXT NOT NULL,
                     item TEXT NOT NULL, authored_at TEXT NOT NULL, fact_hash TEXT NOT NULL,
                     receipt TEXT, active INTEGER NOT NULL CHECK(active IN (0,1)));
CREATE TABLE previews (token TEXT PRIMARY KEY, plan TEXT NOT NULL);
CREATE TABLE receipts (token TEXT PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE audit (seq INTEGER PRIMARY KEY, prev TEXT NOT NULL, hash TEXT NOT NULL, payload TEXT NOT NULL);
"""


class Store:
    """Use a dedicated temporary connection. Transaction+receipt+audit commit together."""
    def __init__(self, path, *, create=False):
        self.db = sqlite3.connect(path, timeout=0.05, isolation_level=None)
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("PRAGMA synchronous=FULL")
        if create:
            self.db.executescript(SCHEMA)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        self.db.close()

    @contextmanager
    def atomic(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.execute("COMMIT")
        except BaseException:
            if self.db.in_transaction:
                self.db.execute("ROLLBACK")
            raise

    def task(self, key):
        row = self.db.execute("SELECT revision,value FROM tasks WHERE id=?", (key,)).fetchone()
        return dict(revision=row[0], value=json.loads(row[1])) if row else None

    def event(self, key):
        row = self.db.execute("SELECT root,author,item,authored_at,fact_hash,receipt,active FROM events WHERE id=?",
                              (key,)).fetchone()
        return dict(zip(("root", "author", "item", "authored_at", "fact_hash", "receipt", "active"), row)) if row else None

    def receipt(self, token):
        row = self.db.execute("SELECT payload FROM receipts WHERE token=?", (token,)).fetchone()
        return json.loads(row[0]) if row else None

    def _audit(self, payload):
        last = self.db.execute("SELECT seq,hash FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
        seq, previous = (last[0]+1, last[1]) if last else (1, ZERO)
        seal = digest([seq, previous, payload])
        self.db.execute("INSERT INTO audit VALUES (?,?,?,?)", (seq, previous, seal, pack(payload)))
        return seal

    def audit_trail(self):
        data = []
        previous = ZERO
        for seq, prev, seal, raw in self.db.execute("SELECT seq,prev,hash,payload FROM audit ORDER BY seq"):
            rev = json.loads(raw)
            require(seq == len(data)+1 and prev == previous and seal == digest([seq, previous, rev]),
                    "audit_chain_mismatch")
            data.append(dict(seq=seq, previous=prev, hash=seal, **rev))
            previous = seal
        return data

    def verify_state(self):
        """Rebuild the task/receipt/native-event projection from the audit chain."""
        tasks, events, receipts = {}, {}, {}
        trail = self.audit_trail()
        for record in trail:
            payload = {k: v for k, v in record.items() if k not in ("seq", "previous", "hash")}
            key, action, event = record["root"], record["action"], record["event"]
            if action == "seed":
                require(key not in tasks and event not in events and record["before"] is None and
                        record["revision"] == 1, "invalid_seed_audit")
            else:
                previous = tasks.get(key)
                require(previous == dict(revision=record["prior_revision"], value=record["before"])
                        and record["revision"] == record["prior_revision"] + 1, "audit_transition_mismatch")
                token = record["token"]
                require(token not in receipts, "duplicate_receipt_in_audit")
                receipts[token] = dict(payload, audit_hash=record["hash"])
            if action in ("seed", "apply"):
                f = record["fact"]
                require(f["event"] == event and f["root"] == key and
                        digest(f) == record["fact_hash"] and event not in events, "audit_fact_mismatch")
                events[event] = dict(root=key, author=f["author"], item=f["item"],
                                     authored_at=f["authored_at"], fact_hash=record["fact_hash"],
                                     receipt=record.get("token"), active=1)
            elif action == "undo":
                prior = receipts.get(record["undo_of"])
                require(prior is not None and prior["action"] == "apply" and prior["event"] == event
                        and prior["root"] == key and prior["fact_hash"] == record["fact_hash"]
                        and events[event]["active"], "invalid_undo_audit")
                events[event]["active"] = 0
            else:
                raise Refusal("unknown_audit_action")
            tasks[key] = dict(revision=record["revision"], value=record["after"])
        for table, expected in (("tasks", tasks), ("events", events), ("receipts", receipts)):
            field = "token" if table == "receipts" else "id"
            keys = {row[0] for row in self.db.execute("SELECT " + field + " FROM " + table)}
            getter = {"tasks": self.task, "events": self.event, "receipts": self.receipt}[table]
            require(keys == set(expected) and all(getter(k) == expected[k] for k in keys),
                    "projection_audit_mismatch")
        return trail

    def seed(self, rows):
        """Create only the demo's curated baseline; not an import mechanism."""
        with self.atomic():
            require(self.db.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 0, "baseline_not_empty")
            for row in rows:
                plan = proof(row)
                f = plan["fact"]
                require(f["kind"] == "original", "baseline_requires_original")
                self.db.execute("INSERT INTO tasks VALUES (?,?,?)", (f["root"], 1, pack(plan["after"])))
                self.db.execute("INSERT INTO events VALUES (?,?,?,?,?,?,?,1)",
                                (f["event"], f["root"], f["author"], f["item"], f["authored_at"],
                                 plan["event_digest"], None))
                self._audit(dict(action="seed", root=f["root"], event=f["event"], before=None,
                                 after=plan["after"], revision=1, fact=f,
                                 fact_hash=plan["event_digest"], received_at=plan["received_at"]))

    def _check_target(self, fact):
        target = self.event(fact["parent"])
        require(target is not None and target["active"] and target["root"] == fact["root"] and
                target["author"] == fact["author"] and target["item"] == fact["item"],
                "referenced_fact_not_active")
        require(instant(target["authored_at"]) < instant(fact["authored_at"]),
                "referenced_fact_not_earlier")

    def prepare(self, row):
        p = proof(row)
        f = p["fact"]
        require(f["kind"] in ("change", "cancel"), "revision_or_cancel_only")
        with self.atomic():
            self.verify_state()
            require(self.event(f["event"]) is None, "native_event_already_consumed")
            self._check_target(f)
            cur = self.task(f["root"])
            require(cur is not None and cur["value"] == p["before"], "review_snapshot_changed")
            p["expected_revision"] = cur["revision"]
            token = digest(p)
            self.db.execute("INSERT OR IGNORE INTO previews VALUES (?,?)", (token, pack(p)))
        # Token binds evidence, exact affected task, before/after and its revision.
        return dict(token=token, **p)

    def _plan(self, token):
        row = self.db.execute("SELECT plan FROM previews WHERE token=?", (token,)).fetchone()
        require(row is not None, "unknown_preview")
        p = json.loads(row[0])
        require(digest(p) == token, "preview_digest_mismatch")
        return p

    def _change_task(self, key, old_rev, value):
        new_rev = old_rev + 1
        d = self.db.execute("UPDATE tasks SET revision=?,value=? WHERE id=? AND revision=?",
                            (new_rev, pack(value), key, old_rev))
        require(d.rowcount == 1, "stale_preview")
        return new_rev

    def _fault(self, fault, here):
        if fault == here:
            raise InjectedFailure(here)

    def apply(self, token, *, confirm=False, fault=None):
        require(confirm is True, "explicit_confirmation_required")
        with self.atomic():
            self.verify_state()
            p = self._plan(token)
            f = p["fact"]
            old_receipt = self.receipt(token)
            if old_receipt:
                return dict(status="idempotent", receipt=old_receipt,
                            undone=bool(self.receipt("undo:" + token)))
            require(self.event(f["event"]) is None, "native_event_already_consumed")
            self._check_target(f)
            cur = self.task(f["root"])
            require(cur == dict(revision=p["expected_revision"], value=p["before"]), "stale_preview")
            new_revision = self._change_task(f["root"], p["expected_revision"], p["after"])
            self._fault(fault, "after_task")
            self.db.execute("INSERT INTO events VALUES (?,?,?,?,?,?,?,1)",
                            (f["event"], f["root"], f["author"], f["item"], f["authored_at"],
                             p["event_digest"], token))
            payload = dict(action="apply", root=f["root"], event=f["event"], token=token,
                           before=p["before"], after=p["after"], prior_revision=p["expected_revision"],
                           revision=new_revision, fact_hash=p["event_digest"], fact=f,
                           received_at=p["received_at"])
            seal = self._audit(payload)
            receipt = dict(payload, audit_hash=seal)
            self.db.execute("INSERT INTO receipts VALUES (?,?)", (token, pack(receipt)))
            self._fault(fault, "after_audit")
            return dict(status="applied", receipt=receipt)

    def undo(self, applied_token, *, confirm=False, fault=None):
        require(confirm is True, "explicit_confirmation_required")
        token = "undo:" + applied_token
        with self.atomic():
            self.verify_state()
            already = self.receipt(token)
            if already:
                return dict(status="idempotent", receipt=already)
            applied = self.receipt(applied_token)
            require(applied is not None and applied["action"] == "apply", "unknown_applied_receipt")
            cur = self.task(applied["root"])
            require(cur == dict(revision=applied["revision"], value=applied["after"]), "stale_undo")
            new_revision = self._change_task(applied["root"], applied["revision"], applied["before"])
            self._fault(fault, "after_task")
            bought = self.db.execute("UPDATE events SET active=0 WHERE id=? AND receipt=? AND active=1",
                                     (applied["event"], applied_token))
            require(bought.rowcount == 1, "applied_fact_not_active")
            payload = dict(action="undo", token=token, undo_of=applied_token, root=applied["root"],
                           event=applied["event"], before=applied["after"], after=applied["before"],
                           prior_revision=applied["revision"], revision=new_revision,
                           fact_hash=applied["fact_hash"])
            seal = self._audit(payload)
            receipt = dict(payload, audit_hash=seal)
            self.db.execute("INSERT INTO receipts VALUES (?,?)", (token, pack(receipt)))
            self._fault(fault, "after_audit")
            return dict(status="undone", receipt=receipt)

    def snapshot(self):
        return {table: self.db.execute("SELECT * FROM " + table + " ORDER BY 1").fetchall()
                for table in ("tasks", "events", "previews", "receipts", "audit")}
