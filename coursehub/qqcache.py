"""A local, bounded QQ catch-up inbox. No scraping, login or message database access."""
import ctypes
import json
import os
import re
import stat
from io import StringIO
from datetime import datetime, timedelta
from ctypes import wintypes as wt
from .core import BJ, FILE, dedup, dump, norm
from .teams import watched, classify

KEEP=timedelta(days=14)
def allowed(event,cfg):
    if not cfg.get('enabled'):return False
    if event.get('focus')=='team':
        return event['source']=='QQ' and watched(cfg,event['group'])
    for rule in cfg.get('rules',[]):
        if rule['source'] not in (event['source'],'任意') or rule['group']!=event['group']:continue
        names={norm(s) for s in re.split(r'[,，;；、\n]',rule['senders']) if norm(s)}
        if not names or norm(event['sender']) in names:
            event['course']=rule['course']
            return True
    return False

class Blob(ctypes.Structure):
    _fields_=[('size',wt.DWORD),('pointer',ctypes.c_void_p)]

def protect(raw,decode=False):
    if os.name!='nt':raise OSError('本功能仅支持 Windows')
    buf=ctypes.create_string_buffer(raw)
    src=Blob(len(raw),ctypes.cast(buf,ctypes.c_void_p))
    dst=Blob()
    api=ctypes.windll.crypt32
    func=api.CryptUnprotectData if decode else api.CryptProtectData
    # Current-user DPAPI, with UI forbidden. No unprotected storage fallback.
    if not func(ctypes.byref(src),None,None,None,None,1,ctypes.byref(dst)):
        raise ctypes.WinError()
    try:return ctypes.string_at(dst.pointer,dst.size)
    finally:ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(dst.pointer))

def moment(v):
    d=datetime.fromisoformat(v)
    return (d if d.tzinfo else d.replace(tzinfo=BJ)).astimezone(BJ).replace(microsecond=0)

def eligible(ev,cfg,clock):
    if ev.get('source')!='QQ' or not allowed(ev,cfg):return False
    if ev.get('focus')=='team' and classify(ev['text'])=='ignore':return False
    try:t=moment(ev['at'])
    except (ValueError,TypeError,KeyError):return False
    if not clock-KEEP<=t<=clock+timedelta(minutes=3):return False
    ev['at']=t.isoformat(timespec='seconds')
    return True

class QQCache:
    def __init__(self,data):
        self.data=data
        with data.lock,data.db:
            data.db.execute('CREATE TABLE IF NOT EXISTS qq_inbox(hash TEXT PRIMARY KEY, sent INTEGER NOT NULL, body BLOB NOT NULL)')
            data.db.execute('CREATE INDEX IF NOT EXISTS qq_inbox_sent ON qq_inbox(sent)')
        self.expire()
    def expire(self,clock=None):
        clock=clock or datetime.now(BJ)
        with self.data.lock,self.data.db:
            self.data.db.execute('DELETE FROM qq_inbox WHERE sent<?',(int((clock-KEEP).timestamp()),))
    def add(self,event,cfg,clock=None):
        clock=clock or datetime.now(BJ)
        if not eligible(event,cfg,clock):return False
        when=int(moment(event['at']).timestamp())
        key=dedup(event)
        with self.data.lock,self.data.db:
            db=self.data.db
            db.execute('DELETE FROM qq_inbox WHERE sent<?',(int((clock-KEEP).timestamp()),))
            if db.execute('SELECT 1 FROM qq_inbox WHERE hash=?',(key,)).fetchone():return False
            db.execute('INSERT INTO qq_inbox VALUES(?,?,?)',(key,when,protect(dump(event).encode())))
        return True
    def events(self,cfg,clock=None,prune=False):
        clock=clock or datetime.now(BJ)
        self.expire(clock)
        with self.data.lock:
            rows=self.data.db.execute('SELECT hash,body FROM qq_inbox ORDER BY sent,rowid').fetchall()
        failures=0
        for row in rows:
            try:
                ev=json.loads(protect(row['body'],True))
                if eligible(ev,cfg,clock):yield ev
                elif prune and cfg.get('enabled'):
                    with self.data.lock,self.data.db:
                        self.data.db.execute('DELETE FROM qq_inbox WHERE hash=?',(row['hash'],))
            except (OSError,ValueError,KeyError,TypeError):
                failures+=1
        if failures:raise ValueError('有暂存通知无法读取')
    def count(self):
        with self.data.lock:
            cutoff=int((datetime.now(BJ)-KEEP).timestamp())
            return self.data.db.execute('SELECT COUNT(*) FROM qq_inbox WHERE sent>=?',(cutoff,)).fetchone()[0]

# Local, explicitly supplied single-group exports. A file must be named
# after an exact, configured QQ group. No discovery in unrelated directories.
HEADER=re.compile(r'^(\d{4}[-/]\d{1,2}[-/]\d{1,2})\s+(\d{1,2}:\d{2}(?::\d{2})?)\s+(.{1,90})$')
EXPORT_EXT=('.txt','.json','.jsonl')
MAX_BYTES=8*1024*1024

def _export_groups(cfg):
    if not cfg.get('enabled'):return
    seen=set()
    for rule in cfg.get('rules',[]):
        name=rule['group']
        if rule['source'] not in ('QQ','任意') or not name or name in seen:continue
        if name in ('.','..') or re.search(r'[\\/:*?"<>|\x00-\x1f]',name):continue
        if hasattr(os.path,'isreserved') and os.path.isreserved(name+'.txt'):continue
        seen.add(name)
        yield name

def is_export_name(filename,cfg):
    """Match a basename only, without consulting the filesystem."""
    stem,ext=os.path.splitext(filename)
    return ext in EXPORT_EXT and stem in _export_groups(cfg)

def _text_rows(blob,name):
    if blob.startswith((b'\xff\xfe',b'\xfe\xff')):text=blob.decode('utf-16')
    else:
        try:text=blob.decode('utf-8-sig')
        except UnicodeError:text=blob.decode('gb18030')
    if any(norm(t)!=norm(name) for t in re.findall(r'(?m)^消息对象[：:][ \t]*(.+)$',text)):return
    at=None
    lines=[]
    for line in [*text.splitlines(),None]:
        match=HEADER.fullmatch(line) if line is not None else None
        if match or line is None:
            if at and lines:yield at,sender,'\n'.join(lines)
            if line is None:break
            at=None
            lines=[]
            time=match[2]+(':00' if len(match[2].split(':'))==2 else '')
            try:at=datetime.strptime(match[1].replace('/','-')+' '+time,'%Y-%m-%d %H:%M:%S').replace(tzinfo=BJ)
            except ValueError:continue
            sender=re.sub(r'\s*[(<（]\d{5,}[)>）]\s*$','',match[3]).strip()
        elif at and len(lines)<200:lines.append(line)

def _check_header(header,name):
    if not isinstance(header,dict):raise ValueError('记录格式错误')
    h,meta=header.get('chatlab'),header.get('meta')
    if (not isinstance(h,dict) or h.get('version')!='0.0.2' or
            type(h.get('exportedAt')) is not int or not 0<h['exportedAt']<10**11 or
            not isinstance(meta,dict) or meta.get('platform')!='qq' or
            meta.get('type')!='group' or meta.get('name')!=name):
        raise ValueError('请检查 ChatLab 版本和群信息')

def _chatlab_messages(blob,name,ext):
    text=blob.decode('utf-8-sig')
    if ext=='.json':
        doc=json.loads(text)
        _check_header(doc,name)
        if not isinstance(doc.get('messages'),list):raise ValueError('缺少消息列表')
        yield from doc['messages']
        return
    # The first non-comment record authorizes exactly one group.
    lines=(s for s in StringIO(text) if s.strip() and not s.lstrip().startswith('#'))
    header=json.loads(next(lines,''))
    _check_header(header,name)
    if header.get('_type')!='header':raise ValueError('缺少 JSONL 文件头')
    found=False
    for line in lines:
        row=json.loads(line)
        if not isinstance(row,dict):raise ValueError('JSONL 格式错误')
        if row.get('_type')=='member' and not found:continue
        if row.get('_type')!='message':raise ValueError('只支持单群记录')
        found=True
        yield row
    if not found:raise ValueError('缺少消息记录')

def _chatlab_rows(blob,name,ext):
    for msg in _chatlab_messages(blob,name,ext):
        if not isinstance(msg,dict) or type(msg.get('type')) is not int:raise ValueError('消息格式错误')
        if msg['type'] not in (0,4):continue
        text=msg.get('content')
        if msg['type']==4:
            # ChatLab 0.0.2 FILE has nullable content, no mandatory filename field.
            # Accept a single explicit basename only. Never follow a file link.
            if not isinstance(text,str) or re.search(r'[\x00-\x1f/\\:]',text):continue
            card=FILE.fullmatch(text.strip())
            if not card or (hasattr(os.path,'isreserved') and os.path.isreserved(card[1])):continue
            text='[文件] '+card[1]
        stamp=msg.get('timestamp')
        if type(stamp) is not int or not 0<stamp<10**11:raise ValueError('消息时间应为秒')
        sender=msg.get('groupNickname') or msg.get('accountName')
        if not all(isinstance(s,str) and s.strip() for s in (sender,msg.get('sender'),msg.get('accountName'))):
            raise ValueError('缺少发言人')
        if not isinstance(text,str):raise ValueError('文本消息格式错误')
        yield datetime.fromtimestamp(stamp,BJ),sender.strip(),text

def _linked(info):
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info,'st_file_attributes',0)&stat.FILE_ATTRIBUTE_REPARSE_POINT)

def exported(folder,cfg,clock):
    if not cfg.get('enabled'):return
    try:root=folder.lstat()
    except FileNotFoundError:return
    if _linked(root) or not stat.S_ISDIR(root.st_mode):return
    seen=set()
    failed=False
    for name in _export_groups(cfg):
        for ext in EXPORT_EXT:
            path=folder/(name+ext)
            try:
                info=path.lstat()
                if _linked(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:continue
                resolved=path.resolve(strict=True)
                if resolved.parent!=folder.resolve() or resolved.name!=path.name:continue
                if info.st_size>MAX_BYTES:raise ValueError('文件过大')
                with path.open('rb') as handle:blob=handle.read(MAX_BYTES+1)
                if len(blob)>MAX_BYTES:raise ValueError('文件过大')
                rows=_text_rows(blob,name) if ext=='.txt' else _chatlab_rows(blob,name,ext)
                for at,sender,text in rows:
                    ev=dict(source='QQ',group=name,sender=sender,at=at.isoformat(),files=[],
                            text=text.strip()[:8000],method='导入群记录')
                    if not ev['text'] or not eligible(ev,cfg,clock):continue
                    key=dedup(ev)
                    if key not in seen:
                        seen.add(key)
                        yield ev
            except FileNotFoundError:continue
            except (OSError,ValueError,TypeError,OverflowError,RecursionError):failed=True
    # Defer error reporting until other, independent group files have been read.
    if failed:raise ValueError('部分群记录无法读取')
