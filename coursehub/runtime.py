import hmac
import json
import logging
import os
import queue
import re
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from .core import EXT, BJ, settings, now, dump, notice_event, Store, norm
from .monitor import Monitor
from .teams import watch_titles, watched, COURSE as TEAM_COURSE
from .qqcache import QQCache, allowed, exported, is_export_name
from .core import dedup
from . import school
from . import updates
from . import delivery

HERE=Path(__file__).resolve().parents[1]
RUNKEY=r'Software\Microsoft\Windows\CurrentVersion\Run'
START_NAME='CourseHubLocal'

def exam_fields(raw):
    """Local Beijing wall times. A split exam has two non-overlapping sittings."""
    def field(key,limit=100):
        val=raw.get(key,'')
        if not isinstance(val,str) or len(val)>limit:raise ValueError('请检查考试信息的格式或长度')
        return val.strip()
    course=field('course')
    if not course:raise ValueError('请填写考试课程')
    def timestamp(key):
        val=field(key)
        if not re.fullmatch(r'20\d\d-\d\d-\d\d (?:[01]\d|2[0-3]):[0-5]\d',val):
            raise ValueError('请填完整考试日期和时间')
        try:datetime.fromisoformat(val)
        except ValueError:raise ValueError('考试日期无效') from None
        return val
    start,end=timestamp('start'),timestamp('end')
    if end<=start:raise ValueError('结束时间应晚于开始时间')
    mode=field('mode') or 'exam'
    if mode not in ('exam','window'):raise ValueError('请选择考试类型')
    if mode=='exam' and start[:10]!=end[:10]:raise ValueError('跨日开放的测试请选择线上考试窗口')
    pause=resume=''
    if field('pause') or field('resume'):
        pause,resume=timestamp('pause'),timestamp('resume')
        if mode!='exam' or not start<pause<resume<end:raise ValueError('请核对两段考试的先后顺序')
    return dict(course=course,room=field('room'),mode=mode,start=start,end=end,pause=pause,
                resume=resume,note=field('note',600),cancelled=raw.get('cancelled') is True)

def save_exam(data,raw):
    values=exam_fields(raw)
    with data.lock:
        rows=data.get('exams',[])
        current=next((r for r in rows if r['id']==raw.get('id')),None)
        if raw.get('id') and (not current or raw.get('revision')!=current['revision']):
            raise ValueError('排考记录已更新，请重新打开后核对')
        if any(r is not current and not r['cancelled'] and not values['cancelled']
               and norm(r['course'])==norm(values['course']) and r['start']==values['start'] for r in rows):
            raise ValueError('这场考试已在日程中')
        if not current:
            current=dict(id=uuid.uuid4().hex,revision=0)
            rows.append(current)
        current.update(values,revision=current['revision']+1)
        data.put('exams',rows)

def startup(change=None):
    if os.name!='nt':return False
    import winreg
    binary=Path(sys.executable).with_name('pythonw.exe')
    cmd=subprocess.list2cmdline([str(binary),'-B','-X','utf8',str(HERE/'app.py')])
    if len(cmd)>=259:raise ValueError('请缩短安装目录路径')
    try:
        flags=winreg.KEY_READ | (winreg.KEY_SET_VALUE if change is not None else 0)
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,RUNKEY,0,flags) as k:
            try:old=winreg.QueryValueEx(k,START_NAME)[0]
            except FileNotFoundError:old=''
            if change is not None:
                if old and old!=cmd:raise ValueError('存在同名的其他启动项，未覆盖')
                if change:
                    if not binary.is_file():raise ValueError('未找到 pythonw.exe')
                    winreg.SetValueEx(k,START_NAME,0,winreg.REG_SZ,cmd)
                elif old:winreg.DeleteValue(k,START_NAME)
                return startup()
            return old==cmd
    except FileNotFoundError:return False

def qq_state():
    if os.name!='nt':return '未启用 Windows'
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,r'Software\Microsoft\Windows\CurrentVersion\Notifications\Settings\QQ') as k:
            if not winreg.QueryValueEx(k,'Enabled')[0]:return 'QQ 系统通知当前关闭 · 事件桥待连接'
    except OSError:pass
    return '待验证 QQ 通知正文或事件桥'

def win_inboxes():
    """Watch names only. Never scan private inboxes or index unmatched files."""
    if os.name!='nt':return {}
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER,r'Software\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders') as k:
        docs=Path(winreg.QueryValueEx(k,'Personal')[0])
    return {str(p.resolve()):'QQ' for p in (docs/'Tencent Files').glob('*/nt_qq/nt_data/File') if p.is_dir()}

class Runtime:
    def __init__(self,base,native=True):
        self.base=Path(base)
        self.base.mkdir(parents=True,exist_ok=True)
        self.data=Store(self.base/'course.db')
        # Establish the initial baseline before enabling any event source.
        if self.data.get('read_receipts') is None:
            self.records()
        self.monitor=Monitor(self.data)
        self.qqcache=QQCache(self.data)
        self.exports=self.base/'QQ-import'
        self.web_lock=threading.Lock()
        self.last_web=0.0
        self.config=self.data.get('settings',dict(enabled=False,rules=[],folders=[]))
        self.inboxes=self.data.get('inboxes',{})
        self.downloads=Path.home()/'Downloads'
        self.recovery={}
        self.key=self.data.get('bridge_key','')
        self.status=dict(windows='等待启动',watch='未启动',qq=qq_state(),last=self.data.get('last','尚未收到匹配的消息'))
        self.native=native
        self.process=None
        self.active=True
        self.lock=threading.RLock()
        self.changes=threading.Condition()
        self.revision=0
        self.jobs=queue.Queue()
        self.pending={}
        threading.Thread(target=self.worker,name='course-events',daemon=True).start()

    def push(self,**info):
        with self.changes:
            self.status.update(info)
            self.revision+=1
            self.changes.notify_all()

    def records(self,read=()):
        with self.data.lock:
            files=self.data.lib.items()
            for f in files:f.pop('path',None)
            school_scan=self.data.get('school_scan',{})
            rows=dict(tasks=self.data.tasks(),files=files,exams=self.data.get('exams',[]))
            unread,changed=updates.sync(self.data,dict(**rows,school=school_scan.get('items',[])),read)
            return dict(**rows,unread=unread),school_scan,changed

    def state(self):
        with self.data.lock:
            rows,school_scan,_=self.records()
            return dict(**rows,
                        catchup=dict(last=self.data.get('qq_scan',{}),school=school_scan,materials=self.recovery,
                                     retained=self.qqcache.count(),folder=str(self.exports) if self.config.get('qqCatchup') else ''),
                        settings=self.config,monitor=self.monitor.view(self.config),
                        health={**self.status,'startup':startup() if self.native else False})

    def change(self,raw):
        raw={**{k:self.config[k] for k in ('teamWatch','qqCatchup','scutNotices','downloadWatch') if k in self.config},**raw}
        updated=settings(raw)
        with self.lock:
            self.data.put('settings',updated)
            self.config=updated
            if not updated['qqCatchup']:
                with self.data.lock,self.data.db:
                    self.data.db.execute('DELETE FROM qq_inbox')
            elif updated['enabled']:
                try:
                    for _ in self.qqcache.events(updated,prune=True):pass
                except ValueError:logging.warning('QQ retention prune incomplete')
            self.start()
        self.push()

    def stop_child(self):
        p,self.process=self.process,None
        if p and p.poll() is None:
            p.stdin.close()
            try:p.wait(timeout=3)
            except subprocess.TimeoutExpired:p.terminate()

    def start(self,authorize=False):
        if not self.native:return
        with self.lock:
            self.stop_child()
            cfg=self.config
            groups=[r['group'] for r in cfg['rules']] if cfg['enabled'] else []
            qqWatch=watch_titles(cfg)
            catch=bool(cfg.get('qqCatchup') and cfg['enabled'] and
                       (qqWatch or any(r['source'] in ('QQ','任意') for r in cfg['rules'])))
            if catch:self.exports.mkdir(exist_ok=True)
            self.status['qqTriggers']='正在注册 QQ 打开事件' if catch else '回查已关闭'
            paths=[f['path'] for f in cfg['folders']]
            if groups:paths.extend(p for p in self.inboxes if Path(p).is_dir())
            if catch and not self.exports.is_symlink() and not self.exports.is_junction():
                paths.append(str(self.exports))
            downloads=''
            if groups and cfg.get('downloadWatch'):
                try:
                    if delivery.safe_folder(self.downloads):downloads=str(self.downloads)
                except OSError:pass
            self.expected=len(paths)+int(bool(groups and cfg.get('downloadWatch')))
            p=subprocess.Popen([str(HERE/'Receiver.exe')],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL,text=True,encoding='utf-8',creationflags=subprocess.CREATE_NO_WINDOW)
            self.process=p
            p.stdin.write(dump(dict(groups=groups,qqWatch=qqWatch,paths=paths,downloadTop=downloads,
                                    authorize=authorize,catchQQ=catch))+'\n')
            p.stdin.flush()
            threading.Thread(target=self.consume,args=(p,),daemon=True).start()

    def consume(self,p):
        batch=None
        cfg=self.config
        try:
            for line in p.stdout:
                if p is not self.process:break
                data=json.loads(line)
                kind=data.get('kind')
                if kind=='status':self.push(windows=data['state'])
                elif kind=='folders':
                    self.push(watch=f"已接入 {data['count']} / {self.expected} 个目录")
                    self.jobs.put(('recover',cfg))
                elif kind=='error':
                    self.push(watch='目录监听异常，请检查后重新保存设置')
                    if data.get('target') in ('files','downloads'):self.jobs.put(('recover',cfg))
                elif kind=='download':
                    self.download_changed(cfg)
                elif kind=='candidate':
                    if self.config['enabled'] and self.monitor.suggest(data['source'],data['group'],self.config):
                        self.push()
                elif kind=='notice':
                    event=notice_event(data,self.config)
                    if event:self.jobs.put(('event',event))
                elif kind=='qqEvents':
                    n=data['count']
                    self.push(qqTriggers='已接入打开、恢复和前台事件' if n==3 else
                              ('已接入部分打开事件' if n else '打开事件不可用，可手动回查'))
                elif kind=='qqStart':
                    batch=dict(config=cfg,reason=data['reason'],events=[])
                elif kind=='qqRetained' and batch is not None and data.get('source')=='QQ':
                    event=notice_event(data,cfg)
                    if event:batch['events'].append(dict(event,method='通知中心回查'))
                elif kind=='qqEnd' and batch is not None:
                    if not data['ok']:logging.warning('QQ notification access %s',data.get('problem','unknown'))
                    self.jobs.put(('catchup',dict(batch,ok=data['ok'])))
                    batch=None
                elif kind=='file':self.changed_file(data['path'])
        except Exception as e:logging.warning('receiver %s',type(e).__name__)
        finally:
            p.stdout.close()
            if not p.stdin.closed:p.stdin.close()
            if p is self.process and self.active:self.push(windows='接收器已停止，请重新保存设置',watch='已停止')

    def folder_for(self,file):
        return next((x for x in self.config['folders'] if file.is_relative_to(x['path'])),None)

    def matching(self,file):
        if not self.config['enabled']:return
        platform=next((v for p,v in self.inboxes.items() if file.is_relative_to(p)),None)
        if not platform:return
        return delivery.match(file.name,delivery.pending_names(self.data,self.config,platform))

    def download_changed(self,cfg):
        # One trailing-edge check per burst (e.g. a multi-file download).
        if not cfg.get('downloadWatch') or not cfg.get('enabled'):return
        key=self.downloads
        with self.lock:
            old=self.pending.pop(key,None)
            if old:old.cancel()
            def ready():
                with self.lock:
                    if self.pending.get(key) is not timer:return
                    self.pending.pop(key,None)
                if self.active and cfg is self.config:self.jobs.put(('downloads',cfg))
            timer=threading.Timer(.85,ready)
            timer.daemon=True
            self.pending[key]=timer
            timer.start()

    def recover_files(self,cfg,downloads_only=False):
        """Recover gaps after startup, QQ/record events, or a manual check."""
        if not self.active or cfg is not self.config:return
        count=errors=0
        def active():
            return self.active and cfg is self.config
        def collect(rows,download=False):
            nonlocal count,errors
            try:
                for path,match in rows:
                    if not active():return
                    try:
                        if download:
                            folders=[Path(r['path']) for r in cfg['folders'] if r['course']==match['course']]
                            archive=delivery.archive(path,folders[0] if len(folders)==1 else None)
                            if active():count+=bool(self.data.add_file(archive,match['course'],match,parse=False))
                        else:
                            count+=bool(self.new_file(path,parse=False))
                    except (OSError,ValueError):errors+=1
            except (OSError,ValueError):errors+=1
        if cfg.get('enabled') and cfg.get('downloadWatch'):
            cards=delivery.pending_names(self.data,cfg)
            collect(delivery.candidates(self.downloads,cards,cfg),True)
        if not downloads_only:
            for folder in cfg['folders']:
                if not active():return
                collect((path,None) for path in delivery.course_files(Path(folder['path'])))
            if cfg.get('enabled'):
                for root,platform in self.inboxes.items():
                    cards=delivery.pending_names(self.data,cfg,platform)
                    if not cards:continue
                    months={row['at'][:7] for group in cards.values() for row in group}
                    for base in [Path(root),*(Path(root)/m for m in months if re.fullmatch(r'\d{4}-\d\d',m))]:
                        if base.is_dir():collect(delivery.candidates(base,cards))
        if active() and (count or errors or not downloads_only):
            self.recovery=dict(at=now(),added=count,errors=errors)
            self.push()

    def changed_file(self,path):
        f=Path(path)
        cfg=self.config
        history=f.parent==self.exports
        if history:
            if not cfg.get('qqCatchup') or not is_export_name(f.name,cfg):return
        else:
            if f.suffix[1:].lower() not in EXT or f.name.startswith(('~','.')):return
            if not self.folder_for(f) and not self.matching(f):return
        # A batch of renamed exports requires only one pass over the allowlist.
        key=self.exports if history else f
        with self.lock:
            old=self.pending.pop(key,None)
            if old:old.cancel()
            def ready():
                with self.lock:
                    if self.pending.get(key) is not timer:return
                    self.pending.pop(key,None)
                if history:
                    self.jobs.put(('catchup',dict(config=cfg,reason='群记录文件更新',events=[],ok=None)))
                else:self.jobs.put(('file',f))
            timer=threading.Timer(.85,ready)
            timer.daemon=True
            self.pending[key]=timer
            timer.start()

    def new_file(self,file,parse=True):
        if not file.is_file() or not delivery.plain(file.lstat()) or file.resolve()!=file:return False
        file=file.resolve()
        folder=self.folder_for(file)
        match=None if folder else self.matching(file)
        if not folder and not match:return False
        if match:
            info=file.stat()
            if info.st_nlink!=1:return False
            age=max(info.st_mtime,getattr(info,'st_birthtime',info.st_ctime))-datetime.fromisoformat(match['at']).timestamp()
            if age < -180:return False
        course=(folder or match)['course']
        return self.data.add_file(file,course,match,parse)

    def ingest(self,event,manual=False,report=False):
        message=self.data.accept(event,manual)
        if message:
            last=now()[5:16].replace('T',' ')+' · '+message
            self.data.put('last',last)
            self.push(last=last)
            # Exact named lookup only, in case a matched file arrived just before its toast.
            if not manual:
                if event['files']:self.download_changed(self.config)
                for name in event['files']:
                    if Path(name).name!=name or ':' in name:continue
                    for root,platform in self.inboxes.items():
                        if platform!=event['source']:continue
                        for parent in [Path(root),Path(root)/event['at'][:7]]:
                            p=parent/name
                            if p.is_file():self.changed_file(str(p))
        if report:return bool(message)
        return message or '这条消息已处理，或没有需要执行的事项'

    def school_check(self,cfg,force=False):
        if not cfg.get('scutNotices') or not cfg.get('enabled') or not self.active:return
        if not self.web_lock.acquire(False):return
        try:
            # Rapid successive foreground changes reuse the recent public index.
            if not force and self.last_web and time.monotonic()-self.last_web<600:return
            self.last_web=time.monotonic()
            try:
                result=school.scan(self.data.get('school_scan',{}))
                if cfg is not self.config or not self.active:return
                result['added']=school.add_notices(self.data,filter(school.auto,result['items']))
                if result['success']<result['total']:self.last_web=0
            except Exception as exc:
                logging.warning('course notices %s',type(exc).__name__)
                self.last_web=0
                items=self.data.get('school_scan',{}).get('items',[])
                result=dict(ok=False,at=now(),items=[dict(x,stale=True) for x in items])
            if cfg is self.config and self.active:
                self.data.put('school_scan',result)
                self.push()
        finally:self.web_lock.release()

    def catch_up(self,batch):
        cfg=batch['config']
        if cfg is not self.config or not cfg.get('enabled') or not cfg.get('qqCatchup'):return
        clock=datetime.now(BJ)
        result=dict(at=now(),reason=batch['reason'],windowsOk=batch['ok'],windows=0,local=0,
                    added=0,errors=0,groups=[])
        def collect(items,key):
            try:
                for ev in items:
                    if not self.active or cfg is not self.config:return
                    if ev.get('source')!='QQ' or not allowed(ev,cfg):continue
                    result[key]+=1
                    self.qqcache.add(ev,cfg,clock)
            except (OSError,ValueError,TypeError):result['errors']+=1
        collect(batch['events'],'windows')
        collect(exported(self.exports,cfg,clock),'local')
        groups=set()
        try:
            for event in self.qqcache.events(cfg,clock):
                if not self.active or cfg is not self.config:return
                groups.add(event['group'])
                # Posting, edits and completion are idempotent even after restarts.
                with self.data.lock:
                    if self.data.db.execute('SELECT 1 FROM seen WHERE hash=?',(dedup(event),)).fetchone():continue
                try:
                    event.setdefault('method','本机通知回查')
                    result['added']+=int(self.ingest(event,report=True))
                except Exception as exc:
                    logging.warning('QQ replay %s',type(exc).__name__)
                    result['errors']+=1
        except (OSError,ValueError,TypeError):result['errors']+=1
        if cfg is not self.config or not self.active:return
        result['groups']=sorted(groups)
        result['retained']=self.qqcache.count()
        self.data.put('qq_scan',result)
        self.recover_files(cfg)
        self.push()
        if cfg.get('scutNotices') and batch['ok'] is not None:
            threading.Thread(target=self.school_check,args=(cfg,batch['reason']=='手动回查'),daemon=True).start()

    def worker(self):
        while self.active:
            kind,data=self.jobs.get()
            try:
                if kind=='exit':return
                if kind=='event':
                    if allowed(data,self.config):
                        if self.config.get('qqCatchup') and data['source']=='QQ':
                            try:self.qqcache.add(data,self.config)
                            except (ValueError,OSError):self.push(qq='本机暂存失败，正在直接解析消息')
                        if self.monitor.record(data):
                            self.push()
                            self.ingest(data)
                elif kind=='catchup':
                    self.catch_up(data)
                elif kind in ('recover','downloads'):
                    self.recover_files(data,downloads_only=kind=='downloads')
                elif kind=='file':
                    for attempt in range(3):
                        try:
                            if self.new_file(data):self.push(last=now()[5:16].replace('T',' ')+' · 已收录课程资料')
                            break
                        except OSError:
                            if attempt==2:raise
                            time.sleep(0.6*(attempt+1))
                elif kind=='import':
                    count=0
                    for f in data.rglob('*'):
                        if f.suffix[1:].lower() in EXT and f.is_file() and f.resolve().is_relative_to(data):
                            count+=bool(self.new_file(f,parse=False))
                    self.push(last=f'目录导入完成 · 新增或更新 {count} 份')
            except Exception as e:
                logging.warning('job %s %s',kind,type(e).__name__)
                self.push(last='有一项无法读取，请检查文件或消息格式')
            finally:self.jobs.task_done()

    def onebot(self,raw):
        if not self.config['enabled']:return
        group_id=str(raw.get('group_id',''))
        if not group_id:return
        source=raw.get('sender') or {}
        sender=source.get('card') or source.get('nickname','')
        parts=[]; files=[]
        if raw.get('post_type')=='message' and raw.get('message_type')=='group':
            for seg in raw.get('message',[]) if isinstance(raw.get('message'),list) else []:
                info=seg.get('data',{})
                if seg.get('type')=='text':parts.append(str(info.get('text','')))
                elif seg.get('type')=='file':files.append(info.get('name') or info.get('file',''))
            if isinstance(raw.get('message'),str):parts.append(raw['message'])
        elif raw.get('notice_type')=='group_upload':
            files.append(raw.get('file',{}).get('name',''))
        else:return
        if not parts and not files:return
        group_names=[group_id,raw.get('group_name') or self.data.get('qq_names',{}).get(group_id,'')]
        if parts and watched(self.config,group_names[-1]):
            at=datetime.fromtimestamp(float(raw.get('time') or time.time()),BJ).isoformat(timespec="seconds")
            self.jobs.put(('event',dict(source='QQ',group=group_names[-1],sender=sender,course=TEAM_COURSE,
                                         text=''.join(parts),files=[],at=at,focus='team')))
            self.push(qq='已收到匹配的 QQ 群事件')
            return
        if not any(g and g in [r['group'] for r in self.config['rules'] if r['source'] in ('QQ','任意')] for g in group_names):
            if self.monitor.suggest('QQ',group_names[-1],self.config):
                self.push()
            return
        for group in group_names:
            if not group:continue
            if group not in [r['group'] for r in self.config['rules'] if r['source'] in ('QQ','任意')]:continue
            body=''.join(parts) or '[文件] '+str(files[0])
            at=datetime.fromtimestamp(float(raw.get('time') or time.time()),BJ).isoformat(timespec="seconds")
            ev=notice_event(dict(source='QQ',parts=[group,(sender+'：' if sender else '')+body],files=files,at=at),self.config)
            if ev:
                self.jobs.put(('event',ev))
                self.push(qq='已收到匹配的 QQ 群事件')
                return

    def close(self):
        self.active=False
        self.stop_child()
        self.jobs.put(('exit',None))
        self.push()

    def action(self,name,obj):
        if name=='read':
            tokens=obj.get('tokens')
            if not isinstance(tokens,list) or not tokens or len(tokens)>1000 or not all(
                    isinstance(t,str) and re.fullmatch('[0-9a-f]{32}',t) for t in tokens):
                raise ValueError('请选择要标为已读的更新')
            if self.records(set(tokens))[2]:self.push()
            return '已更新阅读状态'
        if name=='school':
            rows=self.data.get('school_scan',{}).get('items',[])
            row=next((v for v in rows if v['id']==obj.get('id')),None)
            if not row or row.get('stale'):raise ValueError('请重新核对官网公告')
            if not school.add_notices(self.data,[row]):return '这条公告已在待办中'
            self.push()
            return '已加入待确认，请核对适用条件和日期'
        if name=='recheck':
            with self.lock:
                if not self.config.get('enabled') or not self.config.get('qqCatchup'):
                    raise ValueError('请先在接收设置开启 QQ 回查')
                if not self.process or self.process.poll() is not None:raise ValueError('接收器暂不可用')
                if not watch_titles(self.config) and not any(r['source'] in ('QQ','任意') for r in self.config['rules']):
                    raise ValueError('请先指定 QQ 群')
                self.process.stdin.write('recheck\n')
                self.process.stdin.flush()
            return '已请求回查，请看最近一次结果'
        if name=='settings':
            self.change(obj)
            return '已应用新的接收范围'
        if name=='authorize':
            self.start(True)
            return '已重新检查 Windows 授权'
        if name=='startup' and self.native:
            startup(bool(obj.get('enabled')))
        elif name=='message':
            return self.ingest(dict(source='手动',text=str(obj.get('text',''))[:10000],at=now(),
                                  course=str(obj.get('course') or '未分类')[:120],
                                  group=str(obj.get('group') or '手动录入')[:100],
                                  sender=str(obj.get('sender') or '')[:100],files=[]),True)
        elif name=='task':self.data.edit(obj)
        elif name=='exam':save_exam(self.data,obj)
        elif name=='import':
            path=Path(obj['path'])
            if not any(path==Path(f['path']) for f in self.config['folders']):raise ValueError('先保存文件夹')
            self.jobs.put(('import',path))
            return '正在索引指定目录'
        elif name=='open' and self.native:
            with self.data.lock:f=self.data.lib.get(obj.get('id'))
            if not f or f['state']!='ready' or f['ext'] not in EXT:raise ValueError('原件暂不可用')
            p=Path(f['path'])
            if p.suffix[1:].lower() not in EXT or p.resolve()!=p or not p.is_file():raise ValueError('请核对原件')
            os.startfile(str(p))
            return '已请求打开文件'
        else:raise ValueError('不支持此操作')
        self.push()
        return '已保存'
