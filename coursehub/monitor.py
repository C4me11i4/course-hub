"""Only live event receipts count. Historical evidence stays in a separate view."""
from collections import deque
import re
from .core import COURSES, norm, dedup, now
from .teams import watched

def configured(source,group,settings):
    return any(r['source'] in (source,'任意') and norm(r['group'])==norm(group) for r in settings['rules'])

def classify_group(name):
    if not isinstance(name,str) or not name.strip() or len(name)>90 or re.search(r'[/\\:@：\r\n]',name):
        return ''
    for course,pattern in COURSES:
        if re.search(pattern,name,re.I):return course
    if re.search(r'教学群|课程群|课后作业群|课堂群|课程交流|实验群|实训群|课程设计',name):
        return name
    if re.search(r'(学院|书院|年级|学生|教学|本科生|辅导员|班级|\d{2}级).*(通知群|同学群|班级群|[0-9]班$|学习群)',name):
        return '班级通知'
    return ''

class Monitor:
    def __init__(self,data):
        self.data=data
        self.recent=deque(maxlen=512)
        with data.lock,data.db:
            data.db.execute("""CREATE TABLE IF NOT EXISTS receipts(
                source TEXT, grp TEXT, at TEXT NOT NULL, count INTEGER NOT NULL,
                PRIMARY KEY(source,grp))""")
    def record(self,event):
        if event['source'] not in ('QQ','微信'):return False
        with self.data.lock,self.data.db:
            digest=dedup(event)
            if digest in self.recent:return False
            self.data.db.execute("""INSERT INTO receipts VALUES(?,?,?,1)
              ON CONFLICT(source,grp) DO UPDATE SET at=excluded.at, count=count+1""",
              (event['source'],event['group'],now()))
            self.recent.append(digest)
        return True

    def suggest(self,source,name,settings):
        if source not in ('QQ','微信') or not settings['enabled']:return False
        course=classify_group(name)
        if not course or configured(source,name,settings):return False
        with self.data.lock:
            current=self.data.get('group_hints',[])
            if any(x['source']==source and norm(x['group'])==norm(name) for x in current):return False
            current.append(dict(source=source,group=name,course=course,
                   reason='新事件的群名与课程或班级相符。只记录群名，未收录消息。'))
            self.data.put('group_hints',current[-100:])
            return True

    def view(self,settings):
        with self.data.lock:
            audit=self.data.get('audit',{})
            result={}
            for h in audit.get('candidates',[])+self.data.get('group_hints',[]):
                if not configured(h['source'],h['group'],settings):
                    result.setdefault((h['source'],norm(h['group'])),h)
            receipts=[dict(r) for r in self.data.db.execute(
                'SELECT source,grp AS "group",at,count FROM receipts ORDER BY at DESC')]
            teams=[r for r in receipts if r['source']=='QQ' and watched(settings,r['group'])]
            return dict(teamReceipts=teams,history=audit.get('history',[]),checkedAt=audit.get('checkedAt',''),
                        coverage=audit.get('coverage','历史核对与新消息实收分开统计。'),
                        candidates=list(result.values()),received=receipts)
