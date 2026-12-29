"""Offline tests. No QQ session, network calls or live messages required."""
import json
import os
import tempfile
import unittest
from datetime import datetime,timedelta
from coursehub.core import BJ,notice_event,settings
from coursehub.runtime import Runtime
from coursehub.qqcache import MAX_BYTES,exported,is_export_name
from coursehub import school

class CatchupTest(unittest.TestCase):
    def setUp(self):
        path=tempfile.TemporaryDirectory()
        self.addCleanup(path.cleanup)
        self.rt=rt=Runtime(path.name,False)
        self.addCleanup(rt.data.db.close)
        self.addCleanup(rt.close)
        self.cfg=rt.config=settings(dict(enabled=True,qqCatchup=True,rules=[
            dict(group="示例课程群",course="示例课",source="QQ",senders="老师")]))
        self.clock=datetime.now(BJ).replace(microsecond=0)
        self.ev=notice_event(dict(source='QQ',parts=['示例课程群','老师：专业选修课选课通知，请在明天16:00前完成选课。'],
                                at=(self.clock-timedelta(days=8)).isoformat()),self.cfg)
    def run_scan(self,*events,ok=True):
        self.rt.catch_up(dict(config=self.cfg,events=events,ok=ok,reason='test'))
        return self.rt.data.get('qq_scan')

    @unittest.skipUnless(os.name=='nt','Requires Windows DPAPI')
    def test_retention_and_scope(self):
        box=self.rt.qqcache
        for wrong in [dict(source='微信'),dict(group='群外'),dict(sender='其他人'),
                      dict(at=(self.clock-timedelta(days=15)).isoformat()),dict(at='bad date')]:
            self.assertFalse(box.add({**self.ev,**wrong},self.cfg))
        self.assertTrue(box.add(self.ev,self.cfg))
        self.assertFalse(box.add(dict(self.ev,method='通知中心回查'),self.cfg))
        body=self.rt.data.db.execute('SELECT body FROM qq_inbox').fetchone()[0]
        self.assertNotIn(self.ev['text'].encode(),body)
        self.assertEqual([self.ev],list(box.events(self.cfg)))
        box.expire(self.clock+timedelta(days=7))
        self.assertEqual(box.count(),0)

    @unittest.skipUnless(os.name=='nt','Requires Windows DPAPI')
    def test_replay_when_windows_is_empty_and_restarts(self):
        self.rt.qqcache.add(self.ev,self.cfg)
        self.assertEqual(self.run_scan(ok=False)['added'],1)
        t=self.rt.data.tasks()[0]
        self.assertEqual(t['kind'],'enrollment')
        self.assertEqual(t['deadline'],(self.clock-timedelta(days=7)).strftime('%Y-%m-%d 16:00'))
        self.assertEqual(t['history'][0]['method'],'本机通知回查')
        with self.rt.data.db:self.rt.data.save(dict(t,done=True))
        self.assertEqual(self.run_scan(self.ev)['added'],0)
        self.assertEqual(len(self.rt.data.tasks()),1)
        self.assertTrue(self.rt.data.tasks()[0]['done'])
        self.rt.change(dict(self.cfg,qqCatchup=False))
        self.assertEqual(self.rt.qqcache.count(),0)
        self.assertEqual(len(self.rt.data.tasks()),1)

    @unittest.skipUnless(os.name=='nt','Requires Windows DPAPI')
    def test_realtime_and_manual(self):
        self.rt.jobs.put(('event',dict(self.ev)))
        self.rt.jobs.join()
        self.assertEqual(self.rt.qqcache.count(),1)
        self.assertEqual(self.run_scan(self.ev)['added'],0)
        self.assertEqual(len(self.rt.data.tasks()),1)
        self.rt.change(dict(self.cfg,rules=[]))
        self.assertEqual(self.rt.qqcache.count(),0)

    def test_exports(self):
        folder=self.rt.exports
        folder.mkdir()
        def msg(age,sender):
            at=self.clock-timedelta(days=age)
            return f"{at:%Y-%m-%d %H:%M:%S} {sender}(123456)\n选课通知\n第二行\n"
        text=msg(16,'老师')+msg(8,'老师')+msg(2,'其他')
        (folder/'其他群.txt').write_text(text,encoding='utf-8')
        path=folder/'示例课程群.txt'
        path.write_text('消息对象: 其他群\n'+text,encoding='utf-8')
        self.assertFalse(list(exported(folder,self.cfg,self.clock)))
        path.write_text(text,encoding='utf-16')
        records=list(exported(folder,self.cfg,self.clock))
        self.assertEqual([r['text'] for r in records],['选课通知\n第二行'])
        self.assertEqual(records[0]['sender'],'老师')

    def chatlab_example(self):
        self.rt.exports.mkdir(exist_ok=True)
        head=dict(chatlab=dict(version='0.0.2',exportedAt=int(self.clock.timestamp())),
                  meta=dict(name='示例课程群',platform='qq',type='group'))
        msg=dict(type=0,sender='123',groupNickname='老师',accountName='昵称',
                 content=self.ev['text'],timestamp=int(datetime.fromisoformat(self.ev['at']).timestamp()))
        return head,msg

    def test_export_basenames(self):
        for ext in ('.txt','.json','.jsonl'):
            self.assertTrue(is_export_name('示例课程群'+ext,self.cfg))
        for bad in ('示例课程群','.json','示例课程群.json.tmp','../示例课程群.json',r'目录\示例课程群.txt','其他群.txt'):
            self.assertFalse(is_export_name(bad,self.cfg))
        for name in ('../越界',r'..\越界','嵌套/目录','QQ:流','..'):
            malicious=settings(dict(enabled=True,rules=[dict(source='QQ',group=name)]))
            self.assertFalse(is_export_name(name+'.json',malicious))
        for cfg in (dict(self.cfg,enabled=False),settings(dict(enabled=True,rules=[dict(source='微信',group='示例课程群')]))):
            self.assertFalse(is_export_name('示例课程群.json',cfg))

    def test_chatlab_formats_scope_time_and_dedup(self):
        head,msg=self.chatlab_example()
        folder=self.rt.exports
        member=dict(platformId='123',accountName='昵称')
        messages=[msg,dict(msg,type=1,content='图片'),dict(msg,groupNickname='其他',accountName='老师'),
                  dict(msg,timestamp=int((self.clock-timedelta(days=15)).timestamp()))]
        (folder/'示例课程群.json').write_text(json.dumps(dict(head,members=[member],messages=messages)),encoding='utf-8-sig')
        second=dict(msg,content='第二条',groupNickname='',accountName='老师')
        lines=[dict(head,_type='header'),dict(member,_type='member'),
               *[dict(m,_type='message') for m in [*messages,second]]]
        body='\n'.join(json.dumps(m) for m in lines)
        (folder/'示例课程群.jsonl').write_text('# ChatLab\n'+body,encoding='utf-8')
        at=datetime.fromtimestamp(msg['timestamp'],BJ)
        (folder/'示例课程群.txt').write_text(f"{at:%Y-%m-%d %H:%M:%S} 老师\n{msg['content']}",encoding='utf-8')
        records=list(exported(folder,self.cfg,self.clock))
        self.assertEqual([ev['text'] for ev in records],[self.ev['text'],'第二条'])
        self.assertEqual(records[0],dict(self.ev,method='导入群记录'))
        self.assertEqual(records[1]['sender'],'老师')

    def test_chatlab_file_cards_are_names_only(self):
        head,msg=self.chatlab_example()
        folder=self.rt.exports
        first=dict(msg,type=4,content='第 5 讲.pdf',url='https://example.org/secret')
        second=dict(first,content='[文件] 复习课件(1).PPTX')
        rejected=[dict(first,content=body) for body in [
            None,'[文件]','https://example.org/report.pdf','../课件.pdf',r'C:\inbox\课件.pdf',
            '课件.pdf\n明天交作业','危险.exe','课件\x00.pdf',{'fileName':'未知.pdf'}]]
        rejected.extend([dict(first,groupNickname='其他',content='群外.pdf'),
                         dict(first,type=1,content='图片.pdf'),
                         dict(first,timestamp=int((self.clock-timedelta(days=15)).timestamp()),content='过期.pdf')])
        (folder/'示例课程群.json').write_text(json.dumps(dict(head,messages=[*rejected,first])),encoding='utf-8')
        body='\n'.join(json.dumps(r) for r in [dict(head,_type='header'),
            dict(first,_type='message'),dict(second,_type='message')])
        (folder/'示例课程群.jsonl').write_text(body,encoding='utf-8')
        events=list(exported(folder,self.cfg,self.clock))
        self.assertEqual([r['text'] for r in events],['[文件] 第 5 讲.pdf','[文件] 复习课件(1).PPTX'])
        self.assertNotIn('example.org',json.dumps(events))
        for event in events:self.rt.ingest(event)
        files=self.rt.state()['files']
        self.assertEqual({f['name'] for f in files},{'第 5 讲.pdf','复习课件(1).PPTX'})
        self.assertEqual([f['state'] for f in files],['pending','pending'])
        self.assertFalse(self.rt.data.tasks())

    def test_chatlab_invalid_headers_and_sizes(self):
        head,msg=self.chatlab_example()
        folder=self.rt.exports
        path=folder/'示例课程群.json'
        for patch in [dict(chatlab=dict(version='0.0.1',exportedAt=msg['timestamp'])),dict(chatlab=None),
                      dict(meta=dict(head['meta'],platform='wechat')),dict(meta=dict(head['meta'],type='private')),
                      dict(meta=dict(head['meta'],name='示例 课程群')),dict(messages=[dict(msg,timestamp=msg['timestamp']*1000)])]:
            data={**head,'messages':[msg],**patch}
            path.write_text(json.dumps(data),encoding='utf-8')
            with self.assertRaises(ValueError):next(exported(folder,self.cfg,self.clock))
        with path.open('wb') as f:f.truncate(MAX_BYTES+1)
        with self.assertRaises(ValueError):next(exported(folder,self.cfg,self.clock))
        path.unlink()
        line=dict(msg,**head,_type='message')
        (folder/'示例课程群.jsonl').write_text(json.dumps(line),encoding='utf-8')
        with self.assertRaises(ValueError):next(exported(folder,self.cfg,self.clock))

    @unittest.skipUnless(os.name=='nt','Requires Windows DPAPI')
    def test_broken_json_does_not_block_jsonl_replay(self):
        head,msg=self.chatlab_example()
        folder=self.rt.exports
        (folder/'示例课程群.json').write_text('{',encoding='utf-8')
        body=json.dumps(dict(head,_type='header'))+'\n'+json.dumps(dict(msg,_type='message'))
        (folder/'示例课程群.jsonl').write_text(body,encoding='utf-8')
        for added in (1,0):
            r=self.run_scan()
            self.assertEqual((r['local'],r['added'],r['errors']),(1,added,1))
        self.assertEqual(self.rt.data.tasks()[0]['history'][0]['method'],'导入群记录')

    def test_export_ignores_links(self):
        head,msg=self.chatlab_example()
        folder=self.rt.exports
        outside=folder.parent/'other.json'
        outside.write_text(json.dumps(dict(head,messages=[msg])),encoding='utf-8')
        link=folder/'示例课程群.json'
        link.hardlink_to(outside)
        self.assertEqual(list(exported(folder,self.cfg,self.clock)),[])
        link.unlink()
        try:link.symlink_to(outside)
        except OSError:return  # Creating symbolic links may require Windows developer mode.
        self.assertEqual(list(exported(folder,self.cfg,self.clock)),[])

    def test_enrollment_heading_and_private_text(self):
        cfg=settings(dict(enabled=True,rules=[dict(source='QQ',group='示例课程群')]))
        for msg in ['选课时间：明天13:00开始','专业选修课选课通知：请查看附件']:
            ev=notice_event(dict(source='QQ',parts=['示例课程群',msg]),cfg)
            self.assertEqual(ev['text'],msg)
            self.assertIsNone(notice_event(dict(source='QQ',parts=['其他人','示例课程群 '+msg]),cfg))

    def test_public_feed(self):
        day=self.clock.date()
        row=dict(id='b'*32,title='关于本科生选课的通知',createTime=day.strftime('%Y.%m.%d'))
        candidates=list(school.candidates([row,dict(row,id='../other'),
            dict(row,title='面向教师选课培训'),dict(row,title='放假通知'),
            dict(row,createTime=(day-timedelta(days=15)).strftime('%Y.%m.%d'))],day))
        self.assertEqual(len(candidates),1)
        for n in (1,0):
            self.assertEqual(school.add_notices(self.rt.data,candidates),n)
        t=self.rt.data.tasks()[0]
        self.assertEqual((t['source'],t['deadline'],t['status']),('本科生院','','review'))


class SchoolTest(unittest.TestCase):
    def setUp(self):
        from unittest.mock import patch
        self.patch=patch
        self.day=datetime.now(BJ).date()
        self.title='关于本科生选课的通知'
        self.row=dict(id='a'*32,title=self.title,createTime=self.day.strftime('%Y.%m.%d'))
    def test_formats_and_external_links(self):
        path=self.day.strftime('/%Y/%m%d/c123a234/page.htm')
        for name,section,snip in [
            ('数学学院','math',"<a href='/math%s' title='关于数模竞赛报名的通知'>省略...</a>"%path),
            ('国际校区 · 教研','gzic','<a href="/gzic%s"><span>今天</span><p>选课安排</p></a>'%path),
            ('学生工作部','student',"<a href='/student%s' title='本科生助学金申请'>申请</a>"%path)]:
            bad="<a href='https://example.org/"+section+path+"'>外链</a>"
            rows=school.listing(name,bad+snip)
            self.assertEqual(len(rows),1)
            self.assertEqual(rows[0]['id'],'article-234')
            self.assertEqual(len(list(school.candidates(rows,self.day,name))),1)
            with self.assertRaises(ValueError):school.listing(name,bad)
        with self.patch('coursehub.school.read',side_effect=AssertionError('unsafe fetch')) as read:
            self.assertEqual(school.detail(dict(url='https://example.org/ft'+path)),{})
            read.assert_not_called()

    def test_scope_and_filter(self):
        for title in ('教师教学竞赛','新生选课补充说明','2026级课程安排','研究生选课','月保车辆缴费','公示奖学金名单','本科生成绩报送','提交本学期本科生课程成绩'):
            self.assertFalse(school.category(title),title)
        with self.patch('coursehub.school.read',return_value=self.title+'适用对象：五山校区、大学城校区的本科生'):
            self.assertTrue(school.detail(next(school.candidates([self.row])))['outside'])
        self.assertEqual(school.category('2025级学生体测安排'),'教学')
        self.assertEqual(school.category('全国计算机等级考试报考通知'),'考试')

    def test_explicit_dates_only(self):
        self.assertEqual(school.window('报名时间为：2027 年 1 月 5 日 10：00 至 1 月 12 日 16:00。'),
                         dict(starts='2027-01-05 10:00',deadline='2027-01-12 16:00'))
        self.assertEqual(school.window('报名截止时间为2027年1月3日。')['deadline'],'2027-01-03')
        for text in ['2027年4月2日发布','考试时间2027年1月1日至2027年1月9日',
                     '报名时间为2027年1月5日开始','申请截止2027年2月30日',
                     '报名截止2027年1月1日。提交截止2027年1月2日。',
                     '报名截止2027年1月1日下午4点','报名截止1月8日']:
            self.assertFalse(school.window(text),text)

    def test_enrollment_with_weekdays_and_hour_units(self):
        period='2026 年 12 月 29 日（周二）中午 13 时至 12 月 31 日（周四）下午 17 时'
        html=f'<h2>{self.title}</h2><p>网上选课将于<b>{period}</b>进行，限一门。</p>' \
             '<p>修课时间：2027年1月18日至2027年2月28日。</p>'
        with self.patch('coursehub.school.read',return_value=html):
            info=school.detail(next(school.candidates([self.row])))
        self.assertEqual(info,dict(inspected=True,starts='2026-12-29 13:00',deadline='2026-12-31 17:00'))
        self.assertEqual(school.window('选课时间：2026年12月29日(星期二)上午9时至12月31日下午5时30分。'),
                         dict(starts='2026-12-29 09:00',deadline='2026-12-31 17:30'))
        for text in [period.replace('周二','周三'),period.replace('17 时','待定'),
                     period.replace('17 时','25 时'),period.replace('中午 13','上午 13'),
                     period.replace('2026 年',''),period+'（暂定）',
                     period+'，1月2日9时至1月3日10时', period+'进行，第二轮时间另行通知',
                     period+'进行。第二轮选课时间为2027年1月2日至1月3日']:
            self.assertFalse(school.window('选课将于'+text+'。'),text)

    def test_repeated_notice_preserves_reviewed_fields(self):
        with tempfile.TemporaryDirectory() as folder:
            rt=Runtime(folder,False)
            try:
                entry=next(school.candidates([self.row]))
                self.assertEqual(school.add_notices(rt.data,[entry]),1)
                task=rt.data.tasks()[0]
                task.update(deadline='2026-12-30',notes='人工核对')
                with rt.data.lock,rt.data.db:rt.data.save(task)
                updated=dict(entry,starts='2026-12-29 13:00',deadline='2026-12-31 17:00')
                self.assertEqual(school.add_notices(rt.data,[updated]),0)
                self.assertEqual(rt.data.tasks(),[task])
            finally:
                rt.close()
                rt.data.db.close()

    def test_partial_outage_and_duplicate_titles(self):
        item=next(school.candidates([self.row]))
        duplicate=dict(item,id='other')
        stale=dict(item,id='lost',title='期末考试安排',source='数学学院')
        def result(name,day):
            if name=='数学学院':return [],0
            if name=='本科生院':return [item,duplicate],2
            return [],1
        with self.patch('coursehub.school.scan_source',side_effect=result),self.patch('coursehub.school.detail',return_value={}):
            scan=school.scan(dict(items=[stale]))
        self.assertEqual(scan['success'],len(school.SOURCES)-1)
        self.assertEqual(scan['matched'],1)
        self.assertEqual(len(scan['items']),2)
        self.assertFalse(school.auto(scan['items'][1]))
        self.assertTrue(scan['items'][1]['stale'])

    def test_promote_only_known_notice(self):
        with tempfile.TemporaryDirectory() as folder:
            rt=Runtime(folder,False)
            try:
                entry=next(school.candidates([dict(self.row,title='全国计算机等级考试报名')]))
                rt.data.put('school_scan',dict(items=[entry]))
                with self.assertRaises(ValueError):rt.action('school',dict(id='made-up'))
                for _ in range(2):rt.action('school',dict(id=entry['id'],url='https://example.com'))
                saved=rt.data.tasks()
                self.assertEqual(len(saved),1)
                self.assertEqual(saved[0]['kind'],'campus')
                self.assertEqual(saved[0]['links'][0]['url'],entry['url'])
                self.assertEqual(saved[0]['status'],'review')
            finally:
                rt.close()
                rt.data.db.close()

if __name__=='__main__':
    unittest.main()
