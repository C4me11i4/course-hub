import json, os, sqlite3, tempfile, threading, time, unittest
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from app import Server, Handler
from coursehub.runtime import Runtime, HERE
from coursehub.core import notice_event,settings

class Interop(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)
        self.folder=self.path/'lecture'
        self.folder.mkdir()
        self.rt=Runtime(self.path/'data',False)
        self.addCleanup(self.rt.data.db.close)
        self.addCleanup(self.rt.close)
        self.rt.change(dict(rules=[dict(group='示例班',source='任意',course='中文课',senders='王老师,张老师')],
                            enabled=True,folders=[dict(path=str(self.folder),course='中文课')]))
    def notice(self,title,body,sender='王老师',source='QQ'):
        return notice_event(dict(parts=[title,sender+'：'+body],source=source),self.rt.config)
    def test_exam_storage_is_separate(self):
        a=dict(course='示例课程',room='A 项目楼',start='2027-01-03 09:30',end='2027-01-03 11:00')
        self.rt.action('exam',a)
        state=self.rt.state()
        self.assertEqual((1,0,0),(len(state['exams']),len(state['tasks']),len(state['files'])))
        row=state['exams'][0]
        with self.assertRaises(ValueError):self.rt.action('exam',a)
        self.rt.action('exam',dict(row,room='B 楼',cancelled=True))
        with self.assertRaises(ValueError):self.rt.action('exam',row)
        saved=self.rt.state()['exams'][0]
        self.assertTrue(saved['cancelled'])
        self.assertEqual(saved['room'],'B 楼')
        self.rt.action('exam',dict(saved,cancelled=False))
        self.assertFalse(self.rt.data.get('exams')[0]['cancelled'])
    def test_exam_checks(self):
        a=dict(course='实训',start='2027-02-02 09:00',end='2027-02-02 17:00')
        for delta in [dict(course=' '),dict(end=a['start']),dict(end='2027-02-03 08:00'),
                      dict(start='2027-02-29 12:00'),dict(start='2027-02-02 25:05'),
                      dict(resume='2027-02-02 14:00'),dict(pause='2027-02-02 15:00',resume='2027-02-02 14:00')]:
            with self.assertRaises(ValueError):self.rt.action('exam',dict(a,**delta))
        self.rt.action('exam',dict(a,pause='2027-02-02 11:30',resume='2027-02-02 14:00'))
        self.rt.action('exam',dict(a,course='线上测验',mode='window',end='2027-02-05 16:00'))
        self.assertEqual(2,len(self.rt.state()['exams']))
    def test_exam_http(self):
        server=Server(('127.0.0.1',0),Handler)
        server.runtime=self.rt
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        base='http://127.0.0.1:'+str(server.server_port)
        with urlopen(base+'/?view=exams') as r:self.assertIn(b'exam-total',r.read())
        raw=json.dumps(dict(course='示例课',start='2026-12-28 10:00',end='2026-12-28 11:30',
                            sourceUrl='https://example.org')).encode()
        with urlopen(Request(base+'/api/exam',raw,{'X-Course-Hub':'1'})) as r:self.assertTrue(json.load(r)['ok'])
        with urlopen(base+'/api/state') as r:row=json.load(r)['exams'][0]
        self.assertEqual('示例课',row['course'])
        self.assertNotIn('sourceUrl',row)
    def test_gate(self):
        for title in ('私人会话','示例班2','同学',''):
            self.assertIsNone(self.notice(title,'示例班：请明天提交作业'))
        self.assertFalse(self.notice('示例班','请明天提交作业','某同学'))
        self.assertTrue(self.notice('示例班 (12)','作业要求：第二题','王老师','微信'))
        self.assertTrue(self.notice('示例班','作业要求：第二题','张老师'))
        self.assertIsNone(self.notice('示例班','实验','张老师','外部'))
        off={**self.rt.config,'enabled':False}
        self.assertIsNone(notice_event(dict(parts=['示例班','王老师：作业要求'],source='QQ'),off))

    def team_setup(self,name=''):
        self.rt.change(dict(enabled=True,rules=[],folders=[],teamWatch=dict(enabled=True,group=name)))
    def test_team_scope_and_silence(self):
        self.team_setup()
        text='数模队招人，2缺1，缺一名编程手'
        for title in ['普通班','私聊','王同学','数模转换电路群']:
            self.assertIsNone(self.notice(title,text))
        self.assertIsNone(self.notice('数学建模交流群',text,source='微信'))
        self.assertIsNone(notice_event(dict(parts=['数模交流群','2缺1'],source='QQ'),self.rt.config))
        for line in ['个人求组队，求收留','有队伍还缺人吗？','培训班招生','[文件] 作业要求.pdf','明天交作业','请问你们缺编程手吗？','数模比赛周三报名']:
            self.assertFalse(self.rt.data.accept(self.notice('数学建模交流群',line)))
        self.assertFalse(self.rt.data.tasks())
        self.assertFalse(self.rt.data.lib.items())
        self.team_setup('指定队伍群')
        self.assertFalse(self.notice('数学建模交流群',text))
        self.assertTrue(self.notice('指定队伍群',text))
        self.assertFalse(self.notice('指定队伍群2',text))
    def test_team_post_update_and_dedup(self):
        self.team_setup()
        def push(text,sender='甲',stamp='2026-12-23T11:00:00+08:00'):
            ev=self.notice('[2条] 数学建模交流群 (3)',text,sender)
            ev['at']=stamp
            self.rt.jobs.put(('event',ev))
            self.rt.jobs.join()
        line='美赛二缺一，缺一个论文手，12月25日20:00前私聊'
        push(line)
        push(line)
        push(line,stamp='2026-12-23T11:03:00+08:00')
        t,=self.rt.state()['tasks']
        self.assertEqual(('team','1','论文','2026-12-25 20:00','甲'),tuple(t[k] for k in ('kind','vacancies','role','deadline','sender')))
        self.assertEqual(2,self.rt.state()['monitor']['teamReceipts'][0]['count'])
        push('人齐了','乙')
        self.assertEqual('open',self.rt.data.tasks()[0]['status'])
        push('我们队已经招满了',stamp='2026-12-24T11:30:00+08:00')
        t,=self.rt.state()['tasks']
        self.assertEqual('cancelled',t['status'])
        self.assertEqual(2,len(t['history']))
    def test_qq_team_bridge(self):
        self.team_setup()
        for kind in ('private','group'):
            self.rt.onebot(dict(group_id=12,group_name='数模队伍交流群',post_type='message',message_type=kind,
                           sender=dict(card='队长'),message='国赛1缺2，想找一名编程手和一名论文手'))
        self.rt.jobs.join()
        t,=self.rt.data.tasks()
        self.assertEqual(('2','编程、论文',''),(t['vacancies'],t['role'],t['deadline']))
        self.assertEqual(1,self.rt.state()['monitor']['teamReceipts'][0]['count'])
        self.rt.change(dict(self.rt.config,enabled=False))
        self.assertIsNone(self.notice('数学建模群','还差一人，找编程手'))
    def test_team_ambiguous_closure(self):
        self.team_setup()
        for msg in ['国赛二缺一，缺建模手','美赛二缺一，找论文手','人齐了']:
            self.rt.data.accept(self.notice('数学建模交流群',msg))
        self.assertEqual(['open','open'],[t['status'] for t in self.rt.data.tasks()])
    def test_thread(self):
        for line in ['Lab4的实验报告可以开始写了。','下周三晚上十点前交到百步梯。','记得附上仿真截图，PDF格式。','Lab4延期两天。']:
            ev=self.notice('示例班',line)
            ev['at']='2026-12-24T13:48:00+08:00'
            self.rt.ingest(ev)
            self.rt.ingest(ev)
        tasks=self.rt.data.tasks()
        self.assertEqual(1,len(tasks))
        t=tasks[0]
        self.assertEqual('2027-01-01 22:00',t['deadline'])
        self.assertEqual(4,len(t['history']))
        self.assertTrue(t['report'] and '百步梯' in t['platform'])
        self.rt.action('task',dict(id=t['id'],checked=t['steps'][:1],done=True))
        self.assertTrue(self.rt.data.tasks()[0]['done'])
    def test_attachments(self):
        self.rt.inboxes={str(self.path/'inbox'):'QQ'}
        inbox=self.path/'inbox';inbox.mkdir()
        f=inbox/'第七章.pptx'
        f.write_bytes(b"fixture")
        self.assertFalse(self.rt.new_file(f))
        self.rt.data.accept(self.notice('示例班','[文件] 第七章.pptx'))
        self.assertTrue(self.rt.new_file(f))
        self.assertFalse(self.rt.new_file(f))
        self.assertEqual(1,len(self.rt.data.lib.items()))
        self.assertEqual(self.rt.data.lib.items()[0]['state'],'ready')
        self.assertEqual([],self.rt.data.tasks())
        self.assertFalse(self.rt.new_file(inbox/'私人.docx'))

    def download_setup(self):
        self.rt.downloads=self.path/'Downloads'
        self.rt.downloads.mkdir()
        self.rt.change(dict(enabled=True,qqCatchup=True,downloadWatch=True,
            rules=[dict(group='示例班',source='QQ',course='复变函数Ⅰ')],
            folders=[dict(path=str(self.folder),course='复变函数Ⅰ')]))
        return self.rt.downloads

    def test_download_recovery_offline_and_private(self):
        root=self.download_setup()
        name='6.1Residues_English(1).pdf'
        paper=root/name
        paper.write_bytes(b'%PDF-mock\nbody\n%%EOF')
        other=root/'private'
        other.mkdir()
        (other/'6.2Residue_Theorem_English.pdf').write_bytes(b'not in scope')
        (root/'notes.pdf').write_bytes(b'private')
        (root/'5.1Family_English.pdf').write_bytes(b'private')
        (root/'6.1Residues_English.pdf.exe').write_bytes(b'not in scope')
        def recover():
            self.rt.catch_up(dict(config=self.rt.config,reason='启动',ok=True,events=[]))
        recover()
        state=self.rt.state()
        self.assertEqual([name],[f['name'] for f in state['files']])
        self.assertEqual('复变函数Ⅰ',state['files'][0]['course'])
        self.assertEqual('课堂课件',state['files'][0]['category'])
        self.assertFalse(state['files'][0]['group'])
        self.assertEqual('ready',state['files'][0]['state'])
        self.assertEqual((self.folder/name).read_bytes(),paper.read_bytes())
        self.assertEqual(1,len(state['unread']))
        self.assertFalse(state['tasks'])
        self.assertFalse(state['monitor']['received'])
        self.rt.action('read',dict(tokens=[state['unread'][0]['token']]))
        recover()
        self.assertEqual(1,len(self.rt.state()['files']))
        self.assertFalse(self.rt.state()['unread'])

    def test_download_pending_copy_and_disabled(self):
        root=self.download_setup()
        self.rt.ingest(self.notice('示例班','[文件] 教师补充讲义.pdf'))
        pending,=self.rt.state()['files']
        copy=root/'教师补充讲义 (1).pdf'
        copy.write_bytes(b'%PDF-mock\nbody\n%%EOF')
        os.utime(copy,(0,0))
        self.rt.catch_up(dict(config=self.rt.config,reason='手动回查',ok=True,events=[]))
        ready,=self.rt.state()['files']
        self.assertEqual((pending['id'],'ready','王老师'),(ready['id'],ready['state'],ready['sender']))
        self.rt.change(dict(self.rt.config,downloadWatch=False))
        (root/'5.2Isolated_Singularities_English.pdf').write_bytes(b'%PDF-ignored\n%%EOF')
        self.rt.catch_up(dict(config=self.rt.config,reason='手动回查',ok=True,events=[]))
        self.assertEqual(1,len(self.rt.state()['files']))

    def test_recover_dedicated_and_pending_inbox(self):
        self.rt.change(dict(self.rt.config,qqCatchup=True))
        inbox=self.path/'qq'
        inbox.mkdir()
        self.rt.inboxes={str(inbox):'QQ'}
        self.rt.ingest(self.notice('示例班','[文件] 第一节讲义.pptx'))
        (inbox/'第一节讲义(2).pptx').write_bytes(b'first')
        (inbox/'随手记.pdf').write_bytes(b'private')
        (self.folder/'Chapter_2.pdf').write_bytes(b'second')
        self.rt.catch_up(dict(config=self.rt.config,reason='打开',ok=True,events=[]))
        self.assertEqual(['ready','ready'],[f['state'] for f in self.rt.state()['files']])

    def test_download_scope_and_integrity(self):
        from unittest.mock import patch
        root=self.download_setup()
        secret=root/'私人.pdf'
        secret.write_bytes(b'%PDF-private\n%%EOF')
        trap=root/'5.1Laurent_Expansions_English.pdf'
        os.link(secret,trap)
        file=root/'5.2Isolated_Singularities_English.pdf'
        file.write_bytes(b'%PDF-start')
        self.rt.change(dict(self.rt.config,rules=[*self.rt.config['rules'],
            dict(group='另一个班',source='QQ',course='数学')]))
        for group in ['示例班','另一个班']:
            self.rt.ingest(self.notice(group,'[文件] 重名.pdf'))
        (root/'重名.pdf').write_bytes(b'%PDF-unknown\n%%EOF')
        opened=[]
        read=Path.open
        def track(path,*a,**kwargs):
            if path.parent==root:opened.append(path.name)
            return read(path,*a,**kwargs)
        with patch.object(Path,'open',track):
            self.rt.recover_files(self.rt.config)
        self.assertEqual({file.name},set(opened))
        self.assertEqual(1,self.rt.recovery['errors'])
        self.assertEqual(2,len(self.rt.state()['files']))
        self.assertFalse(list(self.folder.iterdir()))
        file.write_bytes(b'%PDF-ready\n%%EOF')
        self.rt.recover_files(self.rt.config)
        self.assertEqual(1,self.rt.recovery['added'])
        copy=root/'5.2Isolated_Singularities_English (1).pdf'
        copy.write_bytes(file.read_bytes())
        self.rt.recover_files(self.rt.config)
        self.assertEqual(0,self.rt.recovery['added'])
        self.assertEqual(1,len(list(self.folder.iterdir())))
        file.write_bytes(b'%PDF-revised\n%%EOF')
        self.rt.recover_files(self.rt.config)
        self.assertEqual(2,len(list(self.folder.iterdir())))
        self.assertEqual(b'%PDF-ready\n%%EOF',(self.folder/file.name).read_bytes())
        self.assertEqual(2,sum(f['state']=='ready' for f in self.rt.state()['files']))

    def test_no_name_inference_with_restricted_sender(self):
        root=self.download_setup()
        self.rt.config['rules'][0]['senders']='王老师'
        (root/'5.3Analytic_Functions_at_Infinity_English.pdf').write_bytes(b'%PDF-ignored\n%%EOF')
        self.rt.recover_files(self.rt.config)
        self.assertFalse(self.rt.state()['files'])
    def test_attachment_action(self):
        f=self.folder/'实验要求.txt'
        f.write_text('Lab 3 作业要求：请完成倒计时。报告要求：需要附上波形截图。请在明天22:00前提交到百步梯。',encoding='utf8')
        self.assertTrue(self.rt.new_file(f))
        state=self.rt.state()
        self.assertTrue(state['tasks'])
        self.assertEqual(state['files'][0]['task_id'],state['tasks'][0]['id'])
    def test_unread_versions_and_restart(self):
        ev=self.notice('示例班','请明天提交实验报告')
        self.rt.ingest(ev)
        self.rt.ingest(ev)
        first,=self.rt.state()['unread']
        self.assertTrue(first['new'])
        self.assertEqual(first,self.rt.state()['unread'][0])
        self.rt.action('task',dict(id=first['id'],deadline='2027-02-01 21:00'))
        self.rt.action('read',dict(tokens=[first['token']]))
        newer,=self.rt.state()['unread']
        self.assertNotEqual(first['token'],newer['token'])
        self.assertFalse(newer['new'])
        self.rt.action('read',dict(tokens=[newer['token']]))
        self.assertFalse(self.rt.data.tasks()[0]['done'])
        self.rt.action('task',dict(id=first['id'],checked=[],done=True,status='open'))
        self.assertFalse(self.rt.state()['unread'])
        self.rt.ingest(self.notice('示例班','[文件] 练习课件.pdf',source='微信'))
        second=Runtime(self.path/'data',False)
        self.addCleanup(second.data.db.close)
        self.addCleanup(second.close)
        file,=second.state()['unread']
        self.assertEqual(file['kind'],'files')
        self.rt.action('read',dict(tokens=[file['token']]))
        self.assertFalse(second.state()['unread'])
        self.rt.action('task',dict(id=first['id'],status='cancelled'))
        self.assertEqual('tasks',second.state()['unread'][0]['kind'])

    def test_school_read_dedup_and_updates(self):
        row=dict(id='test',title='选课通知',source='本科生院',date='2026-12-26',
                 inspected=True,topic='选课',url='https://example.org/notice',deadline='2027-01-01')
        def scan(item):
            self.rt.data.put('school_scan',dict(items=[item]))
        scan(row)
        self.rt.action('school',dict(id='test'))
        task,=self.rt.state()['unread']
        self.assertEqual(task['kind'],'tasks')
        self.rt.action('read',dict(tokens=[task['token']]))
        scan(dict(row,stale=True))
        self.assertFalse(self.rt.state()['unread'])
        scan(dict(row,inspected=False,deadline=''))
        self.assertFalse(self.rt.state()['unread'])
        scan(dict(row,deadline='2027-01-02'))
        changed,=self.rt.state()['unread']
        self.assertEqual(changed['kind'],'school')
        self.assertFalse(changed['new'])
        self.assertEqual(self.rt.data.tasks()[0]['deadline'],'2027-01-01')
        self.rt.action('read',dict(tokens=[changed['token']]))
        self.assertFalse(self.rt.state()['unread'])

    def test_unread_batch_and_baseline(self):
        exam=dict(course='示例课程',room='A 楼',start='2027-01-03 09:30',end='2027-01-03 11:00')
        self.rt.action('exam',exam)
        self.rt.data.put('school_scan',dict(items=[dict(id='other',title='选报通知')]))
        shown=self.rt.state()['unread']
        self.assertEqual({'exams','school'},{u['kind'] for u in shown})
        for tokens in [None,[],[None],['*'],'all']:
            with self.assertRaises(ValueError):self.rt.action('read',dict(tokens=tokens))
        self.rt.action('exam',dict(self.rt.state()['exams'][0],room='B 楼'))
        self.rt.action('read',dict(tokens=[u['token'] for u in shown]))
        updated,=self.rt.state()['unread']
        self.assertEqual('exams',updated['kind'])
        self.assertFalse(updated['new'])
        with self.rt.data.db:
            self.rt.data.db.execute("DELETE FROM options WHERE key='read_receipts'")
        self.assertFalse(self.rt.state()['unread'])

    def test_http(self):
        self.rt.key='only-for-this-test'
        server=Server(('127.0.0.1',0),Handler)
        server.runtime=self.rt
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        base='http://127.0.0.1:'+str(server.server_port)
        def call(path,raw,headers=None):
            req=Request(base+path,json.dumps(raw).encode(),headers or {})
            with urlopen(req,timeout=3) as res:return json.load(res)
        for path in ('/','/style.css','/app.js','/api/state'):
            with urlopen(base+path,timeout=3) as resp:self.assertEqual(200,resp.status)
        for path,headers in [('/api/message',{}),('/api/message',{'X-Course-Hub':'1','Origin':'https://example.org'}),('/onebot/event',{})]:
            with self.assertRaises(HTTPError) as ctx:call(path,{},headers)
            self.assertEqual(403,ctx.exception.code)
            ctx.exception.close()
        self.assertTrue(call('/api/message',dict(text='请明天下午五点前交作业',course='测试'),{'X-Course-Hub':'1'})['ok'])
        data=dict(tokens=[self.rt.state()['unread'][0]['token']])
        with self.assertRaises(HTTPError) as ctx:call('/api/read',data)
        self.assertEqual(ctx.exception.code,403)
        ctx.exception.close()
        self.assertTrue(call('/api/read',data,{'X-Course-Hub':'1'})['ok'])
        self.assertFalse(self.rt.state()['unread'])
        call('/onebot/event',dict(group_id=123,group_name='示例班',post_type='message',message_type='group',
              sender=dict(card='王老师'),message=[dict(type='text',data=dict(text='请下周三提交计算机作业'))]),
              {'Authorization':'Bearer only-for-this-test'})
        self.rt.jobs.join()
        self.assertEqual(2,len(self.rt.data.tasks()))
    @unittest.skipUnless(os.name=='nt' and (HERE/'Receiver.exe').exists(),'Windows receiver required')
    def test_real_file_event(self):
        self.rt.config['enabled']=False
        self.rt.native=True
        self.rt.start()
        def until(condition):
            end=time.monotonic()+6
            while not condition() and time.monotonic()<end:time.sleep(.06)
            self.assertTrue(condition())
        until(lambda:'1 / 1' in self.rt.status['watch'])
        tmp=self.folder/'chapter.tmp'
        tmp.write_text('课件文件')
        tmp.rename(self.folder/'Chapter_6.txt')
        until(lambda:len(self.rt.state()['files'])==1)
        self.assertFalse(self.rt.data.tasks())

if __name__=='__main__':unittest.main()
