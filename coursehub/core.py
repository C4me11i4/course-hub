"""The only persistence boundary: filtered course events and indexed materials."""
import hashlib
import json
import os
import re
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from .extract import extract
from .teams import team_notice, team_task
from .library import Library, read_text, COURSES

BJ = timezone(timedelta(hours=8))
EXT = set("pdf ppt pptx doc docx xls xlsx txt md zip rar 7z jpg jpeg png webp mp4 csv".split())
FILE = re.compile(r"(?:^|\n|[\]】》：:])\s*(?:\[文件\]|【文件】)?\s*([^\n/\\:*?\"<>|]{1,140}\.(?:"+"|".join(sorted(EXT))+r"))(?=\s|$|[，。；])",re.I)
ACTION = re.compile(r"选课|选修|补选|退选|改选|报告|作业|截止|提交|上传|填报|试卷|布置|报名|考试|任务|课后|deadline|\bddl\b|延期|注意|补充|下周|推迟|改到|更正|公布|https?://|请.{0,12}(?:完成|填写|准备|预习|领取|参加|登记|签字)|lab\s*\d+",re.I)

def now():
    return datetime.now(BJ).isoformat(timespec="seconds")

def dump(obj):
    return json.dumps(obj,ensure_ascii=False,separators=(',',':'))

def norm(s):
    return re.sub(r"\s+","",str(s)).casefold()

def clean(x,limit=140):
    return str(x or '').strip()[:limit]

def normal_path(raw):
    p=Path(raw)
    if not p.is_absolute() or str(p).startswith(('//','\\\\')) or '..' in p.parts:
        raise ValueError("请选择本地课程文件夹")
    if os.name=='nt':
        import ctypes
        if ctypes.windll.kernel32.GetDriveTypeW(p.anchor)!=3:
            raise ValueError('仅支持本地固定磁盘')
    dest=p.resolve(strict=True)
    if not dest.is_dir() or dest.parent==dest or dest in (Path.home(),Path.home()/'Documents'):
        raise ValueError("请选择具体科目的文件夹")
    return dest

def settings(raw):
    rules,folders=[],[]
    for r in raw.get('rules',[])[:100]:
        group=clean(r.get('group'))
        if not group:continue
        source=r.get('source')
        if source not in ('QQ','微信','任意'): raise ValueError('请选择平台')
        rules.append(dict(source=source,group=group,course=clean(r.get('course')) or group,
                          senders=clean(r.get('senders'),600)))
    for r in raw.get('folders',[])[:40]:
        if not clean(r.get('path'),500):continue
        try:p=normal_path(r['path'])
        except OSError:raise ValueError("文件夹不存在或无法访问，请检查路径") from None
        if any(Path(x['path'])==p or p.is_relative_to(x['path']) or Path(x['path']).is_relative_to(p) for x in folders):
            raise ValueError('文件夹有重复或互相包含')
        folders.append(dict(path=str(p),course=clean(r.get('course'))))
    watch=raw.get('teamWatch') or {}
    return dict(enabled=bool(raw.get('enabled')),rules=rules,folders=folders,
                downloadWatch=raw.get('downloadWatch') is True,
                qqCatchup=raw.get('qqCatchup',False) is True,scutNotices=raw.get('scutNotices',False) is True,
                teamWatch=dict(enabled=watch.get('enabled') is True,group=clean(watch.get('group'))))

def notice_event(raw,config):
    """Only a structurally matched group heading is eligible. Body mentions cannot opt in."""
    if not config.get('enabled'):return
    source=raw.get('source')
    parts=[clean(x,8000) for x in raw.get('parts',[]) if str(x).strip()]
    if not parts or source not in ('QQ','微信'):return
    if parts[0] in ('QQ','微信','WeChat','Weixin','腾讯QQ'):parts=parts[1:]
    if not parts:return
    title=re.sub(r"^(?:\[\d+条\]|\(\d+\)|【\d+条】)\s*","",parts[0])
    title=re.sub(r"\s*[(（]\d+(?:条(?:新消息|消息)?)?[)）]$","",title)
    if source=='QQ':
        team=team_notice(config,title,parts,raw.get('at') or now())
        if team:return team
    for rule in config['rules']:
        if rule['source'] not in (source,'任意'): continue
        group=rule['group']
        body='\n'.join(parts[1:]).strip()
        sender=''
        g=r'\s*'.join(map(re.escape,group.split()))
        if norm(title)!=norm(group):
            m=re.fullmatch(r'(.{1,56}?)\s*(?:在\s*'+g+r'|[（(]'+g+r'[)）]|[ @·-]'+g+r')',title,re.I)
            n=re.fullmatch(g+r'\s*[:：]\s*(.+)',title,re.I)
            if m:sender=m[1].strip()
            elif n:body=n[1]+'\n'+body
            else:continue
        body=re.sub(r'^\s*(?:\[\d+条\]|【\d+条】)\s*','',body)
        if not sender:
            m=re.match(r'^([^:\n：]{1,48})\s*[:：]\s*(.+)$',body,re.S)
            if m and not re.search(r'选课|选修课|补选|退改选|报名时间',m[1]) and m[1] not in ('https','http','作业要求','报告要求','截止时间','作业','通知','文件'):
                sender,body=m[1].strip(),m[2].strip()
            elif not m and len(parts)>=3 and len(parts[1])<36 and parts[1] not in ('[文件]','[图片]') and not re.search(r'选课|选修课|补选|退改选',parts[1]):
                sender,body=parts[1],'\n'.join(parts[2:])
        allowed={norm(s) for s in re.split(r'[,，;；、\n]',rule['senders']) if norm(s)}
        if allowed and norm(sender) not in allowed:continue
        if not body or re.fullmatch(r'(?:你有)?\d*条?新消息|收到一条消息',body):continue
        return dict(source=source,group=group,sender=sender,course=rule['course'],
                    text=body.strip(),at=raw.get('at') or now(),files=raw.get('files',[]))

def evidence(row):
    ev={k:row.get(k,'') for k in ('at','source','group','sender','text')}
    if row.get('method'):ev['method']=row['method']
    return ev

def dedup(event):
    ev=evidence(event)
    ev.pop('method',None)
    return hashlib.sha256(dump(ev).encode()).hexdigest()

class Store:
    def __init__(self,path):
        self.lock=threading.RLock()
        self.db=sqlite3.connect(path,check_same_thread=False)
        self.db.row_factory=sqlite3.Row
        self.db.executescript("""PRAGMA journal_mode=WAL;
         CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY, doc TEXT);
         CREATE TABLE IF NOT EXISTS options(key TEXT PRIMARY KEY,value TEXT);
         CREATE TABLE IF NOT EXISTS seen(hash TEXT PRIMARY KEY);""")
        self.lib=Library(self.db)

    def get(self,key,default=None):
        with self.lock:
            r=self.db.execute('SELECT value FROM options WHERE key=?',(key,)).fetchone()
            return json.loads(r[0]) if r else default

    def put(self,key,value):
        with self.lock,self.db:
            self.db.execute("INSERT OR REPLACE INTO options VALUES(?,?)",(key,dump(value)))

    def tasks(self):
        with self.lock:
            return [json.loads(r[0]) for r in self.db.execute("SELECT doc FROM tasks ORDER BY rowid DESC")]

    def save(self,task):
        self.db.execute('INSERT OR REPLACE INTO tasks VALUES(?,?)',(task['id'],dump(task)))

    def edit(self,changes):
        with self.lock,self.db:
            task=next((t for t in self.tasks() if t['id']==changes.get('id')),None)
            if not task:raise ValueError("未找到待办")
            if 'title' in changes:
                title=clean(changes['title'])
                if not title:raise ValueError('标题不能为空')
                task['title']=title
            if 'deadline' in changes:
                s=clean(changes['deadline'],20).replace('T',' ')
                if s:
                    if not re.fullmatch(r'\d{4}-\d\d-\d\d(?: \d\d:\d\d)?',s):raise ValueError('日期格式有误')
                    datetime.fromisoformat(s)
                task['deadline']=s
            if 'checked' in changes:
                task['checked']=[s for s in task['steps'] if s in changes['checked']]
            if 'done' in changes:task['done']=bool(changes['done'])
            if changes.get('status') in ('open','review','cancelled'):
                task['status']=changes['status']
            self.save(task)

    def accept(self,event,manual=False,attachment=None):
        with self.lock,self.db:
            text=event['text'].strip()[:10000]
            if not text:raise ValueError('消息不能为空')
            try:at=datetime.fromisoformat(event.get('at',''))
            except ValueError:at=datetime.now(BJ)
            event['at']=(at if at.tzinfo else at.replace(tzinfo=BJ)).astimezone(BJ).isoformat(timespec='seconds')
            names=list(dict.fromkeys([*event.get('files',[]),*(m[1].strip() for m in FILE.finditer(text))]))[:15]
            names=[clean(n,200) for n in names if isinstance(n,str) and n.split('.')[-1].lower() in EXT]
            event.update(text=text,files=names)
            recruitment=event.get('focus')=='team' and event.get('source')=='QQ'
            if recruitment:
                names=[]
                event['files']=[]
            elif not manual and not attachment and not names and not ACTION.search(text) and not self.db.execute("SELECT 1 FROM tasks LIMIT 1").fetchone():return None
            fingerprint=dedup(event)
            if self.db.execute('SELECT 1 FROM seen WHERE hash=?',(fingerprint,)).fetchone():return None
            existing=[t for t in self.tasks() if t['course']==event['course'] and t['group']==event['group']
                      and t['source']==event['source'] and (t.get('kind')=='team')==recruitment]
            pure=bool(names) and not ACTION.search(text) and len(text)<=len(names[0])+12
            task=team_task(event,existing) if recruitment else None if pure else extract(event,existing)
            if not task and manual and not names:
                task=dict(id='',course=event['course'],title=text.splitlines()[0][:64],deadline='',platform='',submit_url='',
                          requirements=[text],report=[],links=[],steps=[text[:120]],status='review',notes='手动收录，请核对要求与截止时间')
            if not task and not names:return None
            self.db.execute("INSERT INTO seen VALUES(?)",(fingerprint,))
            tid=''
            if task:
                old=next((t for t in existing if t['id']==task.get('id')),{})
                tid=old.get('id') or uuid.uuid4().hex
                history=old.get('history',[])
                if not history or history[-1]['text']!=text:history.append(evidence(event))
                if not manual and not event.get('sender') and task['status']=='cancelled':
                    task.update(status='review',notes='发言人不明，取消通知待核对')
                task.update(id=tid,group=event['group'],sender=event['sender'],source=event['source'],
                            history=history,updated=event['at'],done=old.get('done',False),
                            checked=[a for a in old.get('checked',[]) if a in task['steps']])
                if task['platform'] and '百步梯' in task['platform'] and not task['submit_url']:
                    if not any(x['url']=='https://bbtxt.scut.edu.cn/' for x in task['links']):
                        task['links'].append(dict(label='百步梯学堂 · 平台首页',url='https://bbtxt.scut.edu.cn/'))
                self.save(task)
                if recruitment:
                    return '数模招募已结束' if task['status']=='cancelled' else '收到新的数模招募'
                if attachment:self.lib.link(attachment,tid)
            for name in names:
                self.lib.add('',event['course'],event['group'],event['sender'],event['at'],tid,name,event['source'])
            return '已更新待办' if task else '已登记资料，等待原件'

    def add_file(self,path,course='',associated=None,parse=True):
        with self.lock,self.db:
            p=Path(path)
            if p.suffix[1:].lower() not in EXT or p.name.startswith(('~','.')) or not p.is_file():return False
            if not 0<p.stat().st_size<=1024**3:return False
            prev=self.db.execute("SELECT stamp,size FROM materials WHERE path=? ORDER BY rowid DESC LIMIT 1",(str(p),)).fetchone()
            if (prev and (prev['stamp'],prev['size'])==(p.stat().st_mtime_ns,p.stat().st_size)
                    and not (associated or {}).get('id')):return False
            a=associated or {}
            f=self.lib.add(str(p),course=course or a.get('course',''),group=a.get('group',''),sender=a.get('sender',''),
                           source=a.get('source') or '课程目录',task_id=a.get('task_id',''))
            if not parse:return True
            if not f['task_id'] and not re.search('作业|要求|指南|任务|提交|通知|报告|assign|homework|submission|guide',p.name,re.I):
                return True
            raw=read_text(p)
            lines=[x.strip() for x in raw.splitlines() if x.strip()]
            selected=[x[:480] for x in lines if ACTION.search(x) or re.search('命名|格式|页数|PDF|模板|截图|至少|不得|必须|需要|时间|截止|附件',x,re.I)]
            if not selected:return True
            t=next((t for t in self.tasks() if t['id']==f['task_id']),None)
            event=dict(group=f['group'] or '资料目录',course=f['course'],sender=f['sender'],
                       source=f['source'],at=now(),files=[],text='附件说明\n'+'\n'.join(selected[:14]))
            if t:
                for key in ('source','group','sender','course'):event[key]=t[key]
                event['text']=t['title']+' 补充\n'+event['text']
            self.accept(event,attachment=f['id'])
            return True
