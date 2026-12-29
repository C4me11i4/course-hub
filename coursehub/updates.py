"""Local read receipts. Acknowledge only the versions actually shown."""
import hashlib
import json
import uuid

from .core import now


def fingerprint(kind, row):
    if kind == 'tasks':
        # Checkbox progress, confirming a task, and clock updates aren't news.
        fields = ('title', 'course', 'starts', 'deadline', 'requirements', 'report',
                  'steps', 'notes', 'platform', 'submit_url', 'links', 'sender', 'group')
        content = [row.get(k) for k in fields]
        content += [row.get('status') == 'cancelled', [h.get('text') for h in row.get('history', [])]]
    elif kind == 'files':
        content = [row.get(k) for k in ('name', 'title', 'course', 'category', 'chapter', 'state')]
    elif kind == 'exams':
        content = {k: v for k, v in row.items() if k != 'revision'}
    else:
        content = [row.get(k) for k in ('title', 'date', 'url', 'starts', 'deadline')]
    return hashlib.sha256(json.dumps(content, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def sync(data, groups, read=()):
    """Caller holds the store lock. Keep one receipt per visible record, no message copies."""
    previous = data.get('read_receipts')
    first_run = previous is None
    previous = previous or {}
    linked = {t.get('officialId') for t in groups['tasks']}
    current, unread = {}, []
    changed = False
    stamp = now()
    for kind, rows in groups.items():
        for row in rows:
            ident = str(row['id'])
            key = kind + ':' + ident
            old = previous.get(key)
            digest = fingerprint(kind, row)
            if kind == 'school' and old and (row.get('stale') or not row.get('inspected')
                                              and old.get('inspected')):
                # Failed detail requests are not edits to the notice.
                digest = old['digest']
            if old and old['digest'] == digest:
                rec = old
            else:
                # One alert when a new notice also generates a task.
                quiet = first_run or (kind == 'school' and not old and ident in linked)
                rec = dict(digest=digest)
                if kind == 'school' and row.get('inspected'):
                    rec['inspected'] = True
                if not quiet:
                    rec.update(token=uuid.uuid4().hex, at=stamp, new=not old)
            if rec.get('token') in read:
                rec = {k: v for k, v in rec.items() if k not in ('token', 'new', 'at')}
                changed = True
            if 'token' in rec:
                unread.append(dict(kind=kind, id=ident, token=rec['token'], at=rec['at'], new=rec['new']))
            current[key] = rec
    if first_run or current != previous:
        data.put('read_receipts', current)
    return sorted(unread, key=lambda u: u['at'], reverse=True), changed
