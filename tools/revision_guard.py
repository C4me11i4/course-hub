"""Pure preflight for already validated synthetic shadow pages; no live integration.

A platform message ID is scoped to room and source. Text, assignment numbers and
minute precision can signal an ambiguity but never prove two message IDs are one.
"""
from collections import defaultdict


def event_key(r):
    return r["room"], r["source"], r["id"]


def _fingerprint(r):
    return r["at"], r["actor"], r["text"], r["target"]


def gate_pages(pages, original_item):
    """Return filtered copies plus decisions; don't mutate the caller's snapshot.

    pages must already have passed the closed-vocabulary v1 exchange parser.
    original_item returns the assignment key for original notices only, or None.
    Re-evaluate all supplied pages as one offline batch, not an online stream.
    """
    if not pages or pages[0][0] != "baseline":
        raise ValueError("missing_curated_baseline")
    rows = [(batch, r) for batch, page in pages for r in page]
    baseline = {}
    variants = defaultdict(set)
    originals = defaultdict(set)
    corrections = defaultdict(set)
    for batch, r in rows:
        key, fp = event_key(r), _fingerprint(r)
        variants[key].add(fp)
        if batch == "baseline":
            if key in baseline and baseline[key] != fp:
                raise ValueError("conflicting_curated_baseline_id")
            baseline[key] = fp
        item = original_item(r)
        if item is not None:
            originals[(r["room"], item)].add(key)
        elif r["target"]:
            # Different revision IDs carrying the same instruction cannot safely
            # redirect a later explicit reply to one another.
            scope, src, author = r["room"], r["source"], r["actor"]
            corrections[(scope, src, author, r["target"], r["text"])].add(key)
    disputed = {key: "id_content_conflict" for key, fps in variants.items() if len(fps) > 1}
    for groups, label in ((originals, "unlinked_same_assignment"),
                          (corrections, "unlinked_repeat_revision")):
        for keys in groups.values():
            if len(keys) < 2:
                continue
            fixed = keys.intersection(baseline)
            # Old baseline already declares these as distinct; do not rewrite it.
            # Without a committed root we refuse to pick a winner by arrival.
            for k in keys - fixed:
                disputed.setdefault(k, label)
    # Close the dependency graph before applying any arrival; a child of a
    # held cancellation/correction is unsafe even if it arrived first.
    children = defaultdict(set)
    for _, r in rows:
        if r["target"]:
            children[(r["room"], r["source"], r["target"])].add(event_key(r))
    frontier = list(disputed)
    while frontier:
        for child in children[frontier.pop()]:
            if child not in disputed:
                disputed[child] = "target_requires_review"
                frontier.append(child)
    accepted, actions, seen = [], [], {}
    for batch, page in pages:
        clean = []
        for r in page:
            key, fp = event_key(r), _fingerprint(r)
            if key in disputed and batch != "baseline":
                verdict = "review:" + disputed[key]
            elif key in seen:
                verdict = "exact_redelivery"
            else:
                seen[key] = fp
                clean.append(r.copy())
                verdict = "pass"
            actions.append(dict(batch=batch, room=key[0], source=key[1], id=key[2], gate=verdict))
        accepted.append((batch, clean))
    return accepted, actions
