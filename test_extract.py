import copy
import unittest
from datetime import datetime, timedelta

if __package__:
    from .extract import extract
else:
    from extract import extract


def event(text, minutes=0, **kwargs):
    stamp = datetime.fromisoformat("2026-12-24T13:26:00+08:00") + timedelta(minutes=minutes)
    data = dict(text=text, source="QQ", sender="周老师", group="计组群",
                course="计算机组成", at=stamp.isoformat(), files=[])
    return {**data, **kwargs}


def stored(text, existing=(), minutes=0, id="A"):
    e = event(text, minutes)
    task = extract(e, list(existing))
    assert task
    return {**task, 'id':id, 'source':e['source'], 'group':e['group'], 'sender':e['sender'],
            'updated':e['at'], 'done':False, 'history':[e]}


class TestExtraction(unittest.TestCase):
    def test_enrollment_titles(self):
        for text in ("选修课选课通知", "关于2026-2027学年第二学期本科生选课的通知",
                     "[文件] 选课通知.pdf", "选课时间为12月25日9:00开始", "选修课选课通知，请看附件"):
            with self.subTest(text=text):
                t=extract(event(text),[])
                self.assertEqual((t["kind"],t["deadline"],t["status"]),("enrollment","","review"))
        for text in ("你选课了吗？", "请问什么时候开始选课", "选修课选课怎么选", "我想选课", "选课系统怎么进？"):
            self.assertIsNone(extract(event(text),[]))

    def test_enrollment_intervals(self):
        cases={"12月26日 9:00–16:00":"2026-12-26 16:00",
               "12月26日上午九点至下午四点":"2026-12-26 16:00",
               "12月26日9:00-12月28日16:00":"2026-12-28 16:00",
               "12月25日—27日":"2026-12-27",
               "2026年12月26日9:00至2027年1月5日16:00":"2027-01-05 16:00",
               "12月25日（星期五）9:00至12月26日（星期六）16:00":"2026-12-26 16:00",
               "12月25日9:00开始，12月28日16:00截止":"2026-12-28 16:00",
               "12月25日9:00开始，截止时间为12月27日9:00":"2026-12-27 09:00",
               "12月25日16:00前":"2026-12-25 16:00",
               "12月25日截止，12月26日公布结果":"2026-12-25",
               "12月25日9:00至12月25日8:00":"",
               "务必在12月28日22:00前完成":"2026-12-28 22:00",
               "第一轮12月25日9:00-16:00，第二轮12月27日9:00-16:00":"",
               "12月28日9:00至12月27日16:00":"","12月25日9:00至8:00":""}
        for window,end in cases.items():
            with self.subTest(window=window):
                t=extract(event("选修课选课通知，"+window),[])
                self.assertEqual((t["deadline"],t["status"]),(end,"open" if end else "review"))
                self.assertIn(window.replace("（","(").replace("）",")").replace("，",","),"".join(t["requirements"]))

    def test_enrollment_isolated(self):
        e=event("选修课选课通知")
        first=stored(e["text"])
        self.assertIsNone(extract(event(e["text"],4),[first]))
        window=extract(event("12月25日9:00到12月27日16:00",2),[first])
        self.assertEqual((window["id"],window["deadline"]),("A","2026-12-27 16:00"))
        second=stored("补充，12月26日16:00截止，选课系统：https://example.org/x",[first],1)
        self.assertEqual((second["id"],second["deadline"],second["platform"],second["submit_url"]),
                         ("A","2026-12-26 16:00","选课系统","https://example.org/x"))
        t=extract(event("报名表请在12月25日21:00前提交",2),[second])
        self.assertFalse(t["id"])
        self.assertFalse(extract(event("选修课选课通知",3),[stored("请提交作业")])["id"])
        self.assertFalse(extract(event("第二轮选课通知",2),[stored("第一轮选课通知")])["id"])
        self.assertFalse(extract(event("选课通知，明天17:00截止",2,group="另一群"),[first])["id"])
        placeholder=dict(id="seed",kind="enrollment",title="核对选修课选课通知",course=e["course"],source=e["source"],group=e["group"])
        self.assertEqual(extract(e,[placeholder])["id"],"seed")

    def test_trivial(self):
        for text in ["谢谢老师", "收到！", "什么时候交作业？", "今天课件见附件", "第 3 次作业答案",
                     "Lab4 课件和参考资料", "", "报告已提交", "大家好", "本周没有作业", "请查收 PPT", "文件已更新"]:
            with self.subTest(text=text):
                self.assertIsNone(extract(event(text,files=['课件.pdf']),[]))

    def test_dates(self):
        cases = {
            "今晚十点半": "2026-12-24 22:30",
            "下周三晚上十点": "2026-12-30 22:00",
            "明天中午12点": "2026-12-25 12:00",
            "周日23：59": "2026-12-27 23:59",
            "2026年12月26日 8点15分": "2026-12-26 08:15",
            "后天下午3点半": "2026-12-26 15:30",
            "1月2日": "2027-01-02",
            "下周五": "2027-01-01",
            "12月30号24:00": "2026-12-31 00:00",
            "12/28 22:00": "2026-12-28 22:00",
            "12.29晚上九点": "2026-12-29 21:00",
            "Dec 30, 2026 at 11:59 PM": "2026-12-30 23:59",
            "tomorrow at 9 am": "2026-12-25 09:00",
            "next Friday 9:30 PM": "2027-01-01 21:30",
            "2026-12-30T23:10:00Z": "2026-12-31 07:10",
        }
        for text,deadline in cases.items():
            with self.subTest(text=text):
                task = extract(event("Lab 4 DDL "+text),[])
                self.assertEqual(task["deadline"],deadline)
                self.assertEqual(task["status"],"open")

    def test_bjt(self):
        e = event("请在明天10:00前交实验报告",at="2026-12-24T18:00:00+00:00")
        self.assertEqual(extract(e,[])["deadline"],"2026-12-26 10:00")

    def test_title_preserves_assignment_name(self):
        t=extract(event("明天18:00截止，请提交实验报告到百步梯，报告要求附截图。"),[])
        self.assertIn('实验报告',t['title'])

    def test_incomplete(self):
        for text in ["请在下节课前提交报告", "Lab4 DDL 2月31日", "请提交实验报告", "请填写问卷，截止时间待定",
                     "Lab4 截止12月30日26:22","Lab4 暂定下周三提交", "Lab4 截止12月27日、12月28日"]:
            with self.subTest(text=text):
                task = extract(event(text),[])
                self.assertEqual((task["deadline"],task["status"]),("","review"))

    def test_three_messages_and_update(self):
        first = stored("同学们，Lab4 的实验报告可以开始写了。")
        second = stored("下周三晚上十点前交到百步梯。",[first],1)
        third = stored("记得附上仿真截图，PDF 格式。",[second],2)
        self.assertEqual(second["deadline"],"2026-12-30 22:00")
        self.assertEqual(third["deadline"],second["deadline"])
        self.assertIn("百步梯",third["platform"])
        self.assertIn("截图","".join(third["report"]))
        self.assertEqual(third["status"],"open")
        for text,deadline in [("延期到周五","2027-01-01"),("延长两天","2027-01-01 22:00"),
                              ("Lab 4 截止由12月30日改为1月2日晚上十点","2027-01-02 22:00")]:
            result = extract(event(text,3),[third])
            self.assertEqual((result["id"],result["deadline"]),("A",deadline))
        self.assertEqual(extract(event("这次作业不用交了。",4),[third])["status"],"cancelled")

    def test_detailed_task(self):
        e = event("第4次作业：完成第3章全部习题。作业要求：https://example.com/doc\n"
                  "报告要求：至少2000字，附运行截图。报告模板：https://example.com/template.pdf\n"
                  "12月30日22:00前提交到学习通。提交入口：https://example.com/submit?id=4")
        t = extract(e,[])
        self.assertEqual(t['title'],'第4次作业')
        self.assertEqual(t["submit_url"],"https://example.com/submit?id=4")
        self.assertEqual(t["platform"],"学习通")
        self.assertEqual(len(t["links"]),3)
        self.assertIn("第3章","".join(t['requirements']))
        self.assertIn("2000字","".join(t['report']))
        fields = "id title course deadline platform submit_url requirements report links notes status steps"
        self.assertEqual(set(t),set(fields.split()))

    def test_no_overwrite(self):
        task = stored("Lab4 作业截止12月30日22:00。")
        snapshot = copy.deepcopy(task)
        for key,value in [('sender','王老师'),('course','数学'),('group','班群'),('source','微信')]:
            t = extract(event("Lab4 延期到下周五",3,**{key:value}),[task])
            self.assertFalse(t and t['id'])
        for text in ['Lab5 作业下周五提交','请填写问卷，明天下午3点截止','第1次作业：请完成第3题']:
            self.assertEqual(extract(event(text,4),[task])['id'],'')
        for updated in [{'done':True},{'status':'cancelled'}]:
            self.assertFalse(extract(event('Lab4 延期到下周五',4),[{**task,**updated}])['id'])
        self.assertEqual(task,snapshot)

    def test_multiple(self):
        tasks=[stored("Lab4 作业截止12月30日22:00。"),stored("Lab5 作业截止12月31日22:00。",id="B")]
        update=extract(event("作业延期到下周五晚上十点",3),tasks)
        self.assertEqual((update['id'],update['status']),('','review'))
        self.assertEqual(extract(event("Lab5 延期到下周五晚上十点",4),tasks)['id'],"B")
        self.assertFalse(extract(event("Lab4 和 Lab5 都延期至下周日",4),tasks)['id'])

    def test_no_unsafe_urls(self):
        t=extract(event("请提交实验报告，提交链接：https://evil:pass@example.test/abc"),[])
        self.assertEqual(t["links"],[])
        self.assertFalse(t["submit_url"])

    def test_followup_date_only(self):
        task = stored("Lab 4 要求：实现四位计数器，提交报告和代码。")
        update = extract(event("下周五晚上10点",4),[task])
        self.assertEqual(update["deadline"],"2027-01-01 22:00")
        self.assertEqual(update["id"],"A")
        self.assertIn("计数器","".join(update["requirements"]))
        self.assertIn("报告","".join(update["report"]))

    def test_unrelated_followups(self):
        task = stored("Lab 4 要求：实现四位计数器。")
        for text in ["会议取消","明天上课延期到下周三","这份讲义已发到群文件","课程PPT大家记得下载。","请大家下载本周课件"]:
            with self.subTest(text=text):
                self.assertIsNone(extract(event(text,5),[task]))

    def test_update_using_attachment_name(self):
        tasks = [stored("Lab4 作业截止12月30日22:00。"), stored("Lab5 作业截止12月31日22:00。",id="B")]
        change = event("报告要求补充：正文不超过4页。",3,files=["Lab 5 报告说明.pdf"])
        self.assertEqual(extract(change,tasks)["id"],"B")


if __name__ == "__main__":
    unittest.main()
