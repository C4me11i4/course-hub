"""Pure event association. No input/output, network, database or wall-clock dependency.

scope identifies a tenant/course. origin identifies a single platform + group.
uid must be stable within (scope, origin); author must be an authenticated upstream ID.
item is an optional trusted object key, not a fuzzy title. sequence is optional trusted
per-origin order within a timestamp. data is opaque to this module.
"""
from __future__ import annotations
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Iterable, Callable, TypeVar

@dataclass(frozen=True, slots=True)
class Event:
    scope: str
    origin: str
    author: str
    uid: str
    at: str
    kind: str
    item: str = ''
    target: str = ''
    target_origin: str = ''
    sequence: int | None = None
    data: str = ''

    def __post_init__(self):
        for field in ('scope','origin','author','uid','at','kind','item','target','target_origin','data'):
            value=getattr(self,field)
            if not isinstance(value,str) or (field!='data' and (value!=value.strip() or '\x00' in value)):
                raise ValueError('Malformed '+field)
        if not all((self.scope,self.origin,self.author,self.uid)):
            raise ValueError('Missing event identity')
        if self.kind not in ('original','correction') or (
            self.kind=='original' and (self.target or self.target_origin)):
            raise ValueError('Invalid event kind or reference')
        if self.sequence is not None and (type(self.sequence) is not int or self.sequence<0):
            raise ValueError('Invalid source sequence')
        instant=datetime.fromisoformat(self.at)
        if instant.utcoffset() is None:
            raise ValueError('Explicit timezone required')
        object.__setattr__(self,'at',instant.astimezone(timezone.utc).isoformat(timespec='microseconds'))

    @property
    def key(self):
        return self.origin,self.uid

@dataclass(frozen=True, slots=True)
class Decision:
    state: str
    reason: str
    confidence: str='none'
    root: str=''
    parent: str=''
    previous: str=''
    candidates: int=0
    @property
    def explanation(self):
        return REASONS[self.reason]

REASONS={
 'original':'原始事件','reference':'同来源、同发言人且引用标识明确',
 'unique_item':'同来源、同发言人且对象编号唯一','missing_target':'对应原件尚未出现',
 'multiple':'存在多个可匹配的原件','weak':'缺少原件引用或明确的对象编号',
 'other_origin':'目标指向其他来源','other_author':'更正人与原发布人不一致',
 'item_conflict':'引用和对象编号不一致','unknown_order':'同一时刻缺少可靠先后顺序',
 'earlier':'更正的原始时间早于被更正事件','blocked_parent':'引用的更正尚未安全关联',
 'blocked_chain':'同一对象的前序更正存在内容或顺序冲突','collision':'同一事件标识对应不同内容',
 'invalid_target':'目标标识冲突或已被拒绝','self':'事件引用自身','rejected':'人工已拒绝',
 'catalog_conflict':'同编号的原件存在标识冲突，不能推断唯一目标',
}

def _order(e):
    return e.at,(-1 if e.sequence is None else e.sequence),e.origin,e.uid

def _position(e):
    return e.at,(-1 if e.sequence is None else e.sequence)

def _relative(a,b):
    """True if a was authored before b, False if later, None for an unknown order."""
    if a.at != b.at:
        return a.at < b.at
    if a.sequence is None or b.sequence is None or a.sequence==b.sequence:
        return None
    return a.sequence < b.sequence

def _hold(reason,n=0):
    return Decision('isolated',reason,'low' if n else 'none',candidates=n)

def resolve(events: Iterable[Event], rejected=()) -> dict[tuple[str,str],Decision]:
    """Resolve one scope from facts. Results are independent of arrival order."""
    by_key={}
    reasons={}
    conflicted_items=set()
    unsafe=set()
    denied=set(rejected)
    scope=None
    for ev in events:
        if scope is None: scope=ev.scope
        if ev.scope!=scope:
            raise ValueError('Partition different scopes before calling resolve')
        existing=by_key.setdefault(ev.key,ev)
        if existing!=ev and ev.key not in denied:
            reasons[ev.key]=_hold('collision')
            for variant in (existing,ev):
                if variant.kind=='original' and variant.item:
                    conflicted_items.add((variant.origin,variant.author,variant.item))
                elif variant.kind=='correction':
                    unsafe.add(variant)
        if ev.key in denied:
            reasons[ev.key]=Decision('rejected','rejected')
    identifiers=defaultdict(set)
    by_item=defaultdict(list)
    by_owner=defaultdict(list)
    owners=defaultdict(set)
    changes=[]
    for e in by_key.values():
        if e.key in reasons: continue
        identifiers[e.uid].add(e.origin)
        if e.kind=='original':
            reasons[e.key]=Decision('original','original','high',root=e.uid)
            by_owner[e.origin,e.author].append(e)
            if e.item:
                by_item[e.origin,e.author,e.item].append(e)
                owners[e.item].add((e.origin,e.author))
        else:
            changes.append(e)
    for pool in by_item.values():
        if len(pool)>1:pool.sort(key=_position)
    changes.sort(key=_order)
    ties=defaultdict(list)
    for e in changes:
        def decide():
            if e.target_origin and e.target_origin!=e.origin:
                return _hold('other_origin')
            if e.target:
                key=e.origin,e.target
                if key==e.key: return _hold('self')
                target=by_key.get(key)
                if not target:
                    if e.target in identifiers: return _hold('other_origin')
                    return Decision('waiting','missing_target')
                if key in reasons and reasons[key].reason in ('collision','rejected'):
                    return _hold('invalid_target')
                if target.author!=e.author: return _hold('other_author')
                how,conf='reference','high'
            else:
                if not e.item:
                    n=len(by_owner[e.origin,e.author])
                    return _hold('multiple' if n>1 else 'weak',n)
                item_key=e.origin,e.author,e.item
                if item_key in conflicted_items: return _hold('catalog_conflict')
                pool=by_item[item_key]
                if not pool:
                    if e.item in owners:
                        return _hold('other_author' if any(a==e.origin for a,_ in owners[e.item]) else 'other_origin')
                    return Decision('waiting','missing_target')
                limit=(e.at,e.sequence if e.sequence is not None else float('inf'))
                count=bisect_right(pool,limit,key=_position)
                if not count: return _hold('earlier')
                if count>1: return _hold('multiple',count)
                target=pool[0]
                how,conf='unique_item','medium'
            rel=_relative(target,e)
            if rel is None:
                unsafe.add(e)
                return _hold('unknown_order',1)
            if not rel: return _hold('earlier')
            parent=reasons.get(target.key)
            if not parent or parent.state not in ('original','applied'):
                return _hold('blocked_parent')
            main=by_key[e.origin,parent.root]
            if e.item and main.item and e.item!=main.item: return _hold('item_conflict')
            if parent.confidence=='medium': conf='medium'
            return Decision('applied',how,conf,parent.root,target.uid,candidates=1)
        verdict=decide()
        reasons[e.key]=verdict
        if verdict.state=='applied':
            ties[e.origin,verdict.root,e.at].append(e)

    # Sorting serves replay only. IDs never break an unknown semantic tie.
    blocked=set()
    for group in ties.values():
        seq={e.sequence for e in group}
        if len(group)>1 and (None in seq or len(seq)!=len(group)):
            blocked.update(e.key for e in group)
    # If an unresolved change has a unique object, deriving later values from
    # that object is unsafe. A different object in the same course can proceed.
    barriers={}
    for e in unsafe:
        if e.target_origin and e.target_origin!=e.origin:continue
        if e.target:
            target=by_key.get((e.origin,e.target))
        else:
            pool=by_item.get((e.origin,e.author,e.item),())
            target=pool[0] if len(pool)==1 else None
        if not target or target.author!=e.author or _relative(target,e) is False:
            continue
        link=reasons.get(target.key)
        if not link or not link.root: continue
        root=(e.origin,link.root)
        if e.item and by_key[root].item and e.item!=by_key[root].item:continue
        barriers[root]=min(barriers.get(root,e.at),e.at)
    paused=set()
    last={}
    for e in changes:
        d=reasons[e.key]
        if d.state!='applied': continue
        root=e.origin,d.root
        if e.key in blocked:
            reasons[e.key]=_hold('unknown_order',1)
            paused.add(root)
        elif reasons[e.origin,d.parent].state not in ('original','applied'):
            reasons[e.key]=_hold('blocked_parent')
        elif root in paused or (root in barriers and e.at>=barriers[root]):
            reasons[e.key]=_hold('blocked_chain')
        else:
            reasons[e.key]=replace(d,previous=last.get(root,d.root))
            last[root]=e.uid
    return reasons

T=TypeVar('T')
def replay(events: Iterable[Event], start:Callable[[Event],T], step:Callable[[T,Event],T],
           rejected=()):
    """Build a new projection with pure callbacks; never invoke a side effect here."""
    batch=list(events)
    decisions=resolve(batch,rejected)
    return project_resolved(batch,decisions,start,step)

def project_resolved(batch, decisions, start, step):
    """Fold the decisions and facts from the same single-scope snapshot."""
    values={}
    unique={e.key:e for e in batch}
    for e in sorted(unique.values(),key=_order):
        d=decisions[e.key]
        if d.state=='original': values[e.key]=start(e)
        if d.state=='applied':
            key=e.origin,d.root
            values[key]=step(values[key],e)
    return values,decisions

