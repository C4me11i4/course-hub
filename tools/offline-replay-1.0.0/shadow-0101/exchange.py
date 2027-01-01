"""Versioned, synthetic-only exchange boundary. No user-supplied platform or store paths."""
from collections import defaultdict
from dataclasses import dataclass,replace
from datetime import datetime
import hashlib,json,re,sys
from pathlib import Path

ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT.parent/d) for d in ('adaptive-0101','preflight-0101')]
from adaptive import Event
from preflight import (BJ,LIVE,IMPORT,Sample,decode,minute,change_key,missing_content,RETRACT)
from extract import extract

SCHEMA='sim-shadow/v1'
MAX_BYTES=65536
SOURCES={'sim-a':'QQ','sim-b':'微信'}
ACTORS={'sim-t1':'甲老师','sim-t2':'乙老师'}
CHANNELS={'notice':LIVE,'backfill':IMPORT}
REVIEW, SAME, CHANGE='待核对','无变化','合法变更'
TEXT=re.compile(r'Lab([1-9][0-9]?) (作业请明晚(?:18|20|22):00前提交[。…]|延期[一二两三]天。|作业取消。|作业撤回。|截止改为1月[1-9]日22:00。)')
STAMP=re.compile(r'(?:2026-12-(?:29|30|31)|2027-01-0[12])T[0-9]{2}:[0-9]{2}:[0-9]{2}\+08:00')
MSG=re.compile(r'sim-m[1-9][0-9]{0,3}')
class Refused(ValueError):pass

def require(condition,code):
    if not condition:raise Refused(code)

def local_file(path):
    return (path.is_file() and not path.is_symlink() and path.resolve()==path
            and path.stat().st_nlink==1)

def pairs(items):
    d=dict(items)
    require(len(d)==len(items),'duplicate_json_key')
    return d

def pack(val):
    return json.dumps(val,sort_keys=True,ensure_ascii=False,separators=(',',':'))

def digest(val):
    return hashlib.sha256(pack(val).encode('utf8')).hexdigest()

def exact(obj,keys):
    require(type(obj) is dict and set(obj)==set(keys.split()),'unexpected_fields')

def load(name):
    require(type(name) is str and re.fullmatch(r'sim-[a-z0-9-]{1,48}\.json',name),'fixture_name')
    path=ROOT/'exchange'/name
    require(local_file(path) and path.stat().st_size<=MAX_BYTES,'fixture_boundary')
    with path.open('rb') as fh:raw=fh.read(MAX_BYTES+1)
    return parse(raw)

def parse(raw):
    require(type(raw) is bytes and len(raw)<=MAX_BYTES,'fixture_size')
    try:doc=json.loads(raw.decode('utf-8-sig'),object_pairs_hook=pairs)
    except (UnicodeError,json.JSONDecodeError,RecursionError):raise Refused('invalid_json') from None
    exact(doc,'schema baseline batches')
    require(doc['schema']==SCHEMA,'simulation_only')
    batches=doc['batches']
    require(type(batches) is list and len(batches)<=24,'batch_limit')
    ids=set()
    pages=[('baseline',doc['baseline'])]
    for b in batches:
        exact(b,'id messages')
        token=b['id']
        require(type(token) is str and re.fullmatch(r'sim-b[1-9][0-9]{0,3}',token),'batch_id')
        require(token not in ids,'duplicate_batch_id')
        ids.add(token)
        pages.append((token,b['messages']))
    count=0
    for token,page in pages:
        require(type(page) is list,'message_list')
        count+=len(page)
        require(count<=200,'message_limit')
        for r in page:
            exact(r,'room source actor id at text channel target')
            require(all(type(v) is str for v in r.values()),'string_required')
            require(r['room'] in ('sim-g1','sim-g2') and r['actor'] in ACTORS
                    and r['source'] in SOURCES and r['channel'] in CHANNELS,'simulated_identity_only')
            require(MSG.fullmatch(r['id']) and (not r['target'] or MSG.fullmatch(r['target'])),'simulated_id_only')
            require(STAMP.fullmatch(r['at']),'synthetic_time_required')
            try:datetime.fromisoformat(r['at'])
            except ValueError:raise Refused('invalid_time') from None
            require(TEXT.fullmatch(r['text']) or r['text'] in ('消息内容已隐藏','甲老师撤回了一条消息'),'synthetic_text_only')
    return digest(doc),pages

@dataclass
class Prepared:
    token:str
    events:list
    rows:list

def preflight(pages):
    """Keep blocked evidence out of the journal. Resolve aliases before linking late arrivals."""
    staged=[]
    variants=defaultdict(set)
    for token,page in pages:
        for r in page:
            key=(r['room'],r['source'],r['id'])
            ev=decode(Sample(r['text'],r['at'],CHANNELS[r['channel']],SOURCES[r['source']],ACTORS[r['actor']]))
            gap='无法预检' if not ev else ev.get('gap') or missing_content(ev.get('text',''))
            if RETRACT.search(r['text']):gap='撤回缺少可靠指向'
            if not gap:
                change=bool(change_key(ev))
                if change!=bool(r['target']):gap='更正需要明确引用，原件不得带引用'
            fingerprint=None if gap else (minute(ev),r['target'])
            if fingerprint:variants[key].add(fingerprint)
            staged.append((token,r,key,gap,fingerprint,ev))
    blocked={k for k,v in variants.items() if len(v)>1}
    aliases={}
    seen={}
    repeated=set()
    out={token:Prepared(token,[],[]) for token,page in pages}
    for token,r,key,gap,fp,ev in staged:
        prefix=key[:2]
        row=dict(batch=token,room=key[0],source=key[1],id=key[2],channel=r['channel'],at=r['at'])
        out[token].rows.append(row)
        if token!='baseline' and (key in blocked or (*prefix,r['target']) in blocked):
            gap='同一标识存在冲突，保留原基线'
        if gap:
            row.update(classification=REVIEW,reason=gap)
            continue
        marker=prefix+fp
        if marker in seen:
            aliases[key]=seen[marker]
            row.update(classification=SAME,reason='同来源同分钟内容及引用重复',duplicate_of=seen[marker])
            continue
        seen[marker]=r['id']
        kind='correction' if r['target'] else 'original'
        item=TEXT.fullmatch(r['text'])[1]
        out[token].events.append(Event(*prefix,r['actor'],r['id'],r['at'],kind,item,r['target'],data=r['text']))
    # Retarget exact transport duplicates, including references arriving before the copy.
    for batch in out.values():
        it=iter(batch.events)
        accepted=[]
        for row in batch.rows:
            if 'classification' in row:continue
            e=next(it)
            if e.target:
                target=aliases.get((e.scope,e.origin,e.target),e.target)
                e=replace(e,target=target)
                repeat=(e.scope,e.origin,e.author,target,e.data)
                if repeat in repeated:
                    row.update(classification=REVIEW,reason='不同时间重复更正，暂缓叠加')
                    continue
                repeated.add(repeat)
            accepted.append(e)
        batch.events=accepted
    require(all('classification' not in r for r in out['baseline'].rows),'ambiguous_baseline')
    return list(out.values())

def public_value(task):
    if task is None:return None
    return {k:task[k] for k in ('title','deadline','status')}

def reduce_notice(e,prior=None):
    ev=dict(group='预检模拟课程群',source=SOURCES[e.origin],sender=ACTORS[e.author],
            course='示例课',text=e.data,at=datetime.fromisoformat(e.at).astimezone(BJ).isoformat())
    task=extract(ev,[dict(prior)] if prior else [])
    valid=task and task['status'] in ('open','cancelled') and task['deadline']
    # A verified reference establishes identity only. Do not reopen cancelled work.
    if prior and (prior.get('held') or prior['status']=='cancelled' or not valid or task['id']!=prior['id']):
        return dict(prior,held=(*prior.get('held',()),e.uid))
    require(valid,'unprojectable')
    history=prior['transitions'] if prior else ()
    return dict(id=prior['id'] if prior else e.uid,title=task['title'],deadline=task['deadline'],
                status=task['status'],course=ev['course'],source=ev['source'],group=ev['group'],
                sender=ev['sender'],updated=ev['at'],
                transitions=(*history,(e.uid,public_value(prior),public_value(task))))

def step(prior,e):
    return reduce_notice(e,prior)

