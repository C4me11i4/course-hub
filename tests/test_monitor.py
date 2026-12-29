import json
import tempfile
import threading
import unittest
from datetime import datetime
from urllib.request import urlopen
from app import Server, Handler
from coursehub.extract import _deadline
from coursehub.runtime import Runtime

class MonitorTests(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        rt=self.rt=Runtime(folder.name,False)
        self.addCleanup(rt.data.db.close)
        self.addCleanup(rt.close)
        rt.change(dict(enabled=True,rules=[dict(group='示例课程群',course='示例',source='QQ',senders='')],folders=[]))
        self.event=dict(group_id=9,post_type='message',message_type='group',sender={'card':'老师'},
                        message='请明天交第一份作业',time=1800000000)
    def test_live_dedup_and_id(self):
        rt=self.rt
        rt.data.put('qq_names',{'9':'示例课程群'})
        for _ in range(2):rt.onebot(self.event)
        rt.jobs.join()
        result=rt.state()
        self.assertEqual(1,len(result['tasks']))
        self.assertEqual(1,result['monitor']['received'][0]['count'])
        self.assertNotIn('老师',str(result['monitor']))
        self.assertNotIn('第一份',str(result['monitor']))
    def test_title_only(self):
        rt=self.rt
        for title in ['某某','示例课程群2：某某','测绘课程群','测绘课程群']:
            rt.onebot(dict(self.event,group_name=title))
        rt.jobs.join()
        self.assertEqual([],rt.data.tasks())
        self.assertEqual([],rt.state()['monitor']['received'])
        hints=rt.state()['monitor']['candidates']
        self.assertEqual(['测绘课程群'],[h['group'] for h in hints])
        self.assertNotIn('老师',str(hints))
        self.assertNotIn('第一份',str(hints))
        rt.change(dict(enabled=True,rules=[dict(source='QQ',group='测绘课程群',course='测绘',senders='')],folders=[]))
        self.assertFalse(rt.state()['monitor']['candidates'])
    def test_disabled_and_private(self):
        rt=self.rt
        rt.onebot(dict(self.event,message_type='private',group_name='示例课程群'))
        rt.change(dict(rt.config,enabled=False))
        for group in ['测绘课程群','示例课程群']:rt.onebot(dict(self.event,group_name=group))
        rt.jobs.join()
        self.assertFalse(rt.state()['monitor']['received'])
        self.assertFalse(rt.state()['monitor']['candidates'])
        self.assertFalse(rt.data.tasks())
    def test_history_is_separate(self):
        rt=self.rt
        rt.data.put('audit',{'history':[dict(group='示例课程群',source='QQ',note='旧通知')]})
        rt.ingest(dict(group='示例课程群',source='QQ',text='请明天提交作业',sender='教师',
                       at='2026-10-05T15:00:00+08:00',course='示例',files=[]),manual=True)
        self.assertTrue(rt.data.tasks())
        self.assertTrue(rt.state()['monitor']['history'])
        self.assertFalse(rt.state()['monitor']['received'])
    def test_navigation(self):
        server=Server(('127.0.0.1',0),Handler)
        server.runtime=self.rt
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base='http://127.0.0.1:'+str(server.server_port)
        with urlopen(base+'/?view=monitor') as res:self.assertIn(b'app.js',res.read())
        with urlopen(base+'/api/state') as res:self.assertIn('monitor',json.load(res))
    def test_parenthetical_weekday(self):
        date=datetime(2026,11,23)
        self.assertEqual(('2026-12-07',''),_deadline('请在12.7（星期一）之前提交',date,''))
        self.assertEqual(('2026-12-07 17:30',''),_deadline('12月7日(周一)下午5点半截止',date,''))
        self.assertIn('不一致',_deadline('12月7日(周三)截止',date,'')[1])
