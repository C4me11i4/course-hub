"""Anonymous invented notices and hand-authored outcome labels. No live inputs."""
from dataclasses import dataclass,replace
from datetime import datetime,timedelta,timezone

CLOCK=datetime(2032,2,1,12,tzinfo=timezone(timedelta(hours=8)))
@dataclass(frozen=True)
class Message:
    uid:str
    at:str
    role:str
    text:str
    room:str='sim-room'

def m(n,role,text,minute=None):
    at=CLOCK+timedelta(minutes=n if minute is None else minute)
    return Message('sim-e'+str(n),at.isoformat(),role,text)

A='2032年春季学期《雾岛制图》第一轮选课报名'
B='2032年秋季学期《雾岛制图》第一轮选课报名'
C='2032年春季学期《雾岛制图》第二轮选课报名'
D='2032年春季学期《雾岛制图》第一轮选课资格确认'
END='2032年2月20日18:00'
LATE='2032年2月21日18:00'
AUTUMN='2032年8月20日18:00'
def notice(n,title,when=END):
    return m(n,'board',title+'，截止'+when+'。')

spring=notice(1,A)
fall=notice(2,B,AUTUMN)
second=notice(3,C,LATE)
confirm=notice(4,D)
conditional=m(1,'board',spring.text+'若仍有名额，第二轮选课报名将于'+END+'开始。')
ref=m(5,'guide','当前事项：'+A+'。')
done=m(6,'self','完成了')
jobs=m(1,'board','登记任务：绘制星图、校对风表、上传色卡。')
mixed=m(2,'guide','待办清单：①绘制星图；②上传色卡了吗？；③校对风表。')
all_done=m(3,'self','都做了')
def point(n,what):return m(n,'guide','当前事项：'+what+'。')
def listing(text):return m(2,'guide','待办清单：'+text)

# Each label spells out the entire expected task set, what can close, which conditional
# windows remain inactive, how many items need review, and ignored question count.
@dataclass(frozen=True)
class Case:
    name:str
    events:tuple
    tasks:tuple=()
    closed:tuple=()
    conditional:tuple=()
    reviews:int=0
    questions:int=0

J=('绘制星图','校对风表','上传色卡')
CASES=[
 Case('terms',(spring,fall),(A,B)),
 Case('rounds',(spring,second),(A,C)),
 Case('matters',(spring,confirm),(A,D)),
 Case('four-keys',(spring,fall,second,confirm),(A,B,C,D)),
 Case('same-instant',(conditional,),(A,),conditional=(C,)),
 Case('conditional-not-active',(conditional,point(5,C),done),(A,),conditional=(C,),reviews=1),
 Case('two-possible',(conditional,done),(A,),conditional=(C,),reviews=1),
 Case('exact-ref',(spring,fall,ref,done),(A,B),(A,)),
 Case('last-notice',(spring,done),(A,),(A,)),
 Case('bare',(done,),reviews=1),
 Case('no-term',(spring,fall,point(5,'《雾岛制图》选课报名'),done),(A,B),reviews=1),
 Case('multiple',(spring,fall,point(5,A+'、'+B),done),(A,B),reviews=1),
 Case('intervening',(spring,ref,m(6,'guide','请稍候。'),m(7,'self','完成了')),(A,),reviews=1),
 Case('other-room',(spring,ref,replace(done,room='sim-other')),(A,),reviews=1),
 Case('question-ref',(spring,point(5,A+'？'),done),(A,),reviews=1,questions=1),
 Case('wrong-matter',(confirm,point(5,D),done),(D,),reviews=1),
 Case('order',(done,fall,ref,spring),(A,B),(A,)),
 Case('duplicate',(spring,ref,ref,done,done),(A,),(A,)),
 Case('tie',(spring,ref,replace(done,at=ref.at)),(A,),reviews=1),
 Case('early-reply',(m(1,'self','完成了'),notice(2,A)),(A,),reviews=1),
 Case('same-id-conflict',(spring,replace(spring,text=fall.text),ref,done),reviews=2),
 Case('different-deadlines',(spring,notice(2,A,LATE),ref,done),(A,),reviews=2),
 Case('mixed-list',(jobs,mixed,all_done),J,(J[0],J[1]),questions=1),
 Case('only-listed',(jobs,listing('①校对风表。'),all_done),J,(J[1],)),
 Case('question-only',(jobs,listing('①上传色卡？'),all_done),J,reviews=1,questions=1),
 Case('all-no-list',(jobs,all_done),J,reviews=1),
 Case('implicit-question',(jobs,listing('①绘制星图；②是否上传色卡；③校对风表。'),all_done),J,(J[0],J[1]),questions=1),
 Case('list-duplicate',(jobs,mixed,all_done,all_done),J,(J[0],J[1]),questions=1),
 Case('list-order',(all_done,jobs,mixed),J,(J[0],J[1]),questions=1),
 Case('unlisted',(jobs,listing('①星图；②上传色卡。'),all_done),J,(J[2],),reviews=1),
 Case('all-mixed-registration',(jobs,notice(2,A),m(3,'guide',mixed.text),m(4,'self','都做了')),J+(A,),(J[0],J[1]),questions=1),
 Case('list-reply-question',(jobs,mixed,m(3,'self','都做了？')),J,questions=2),
 Case('explicit-list-registration',(spring,m(2,'board',jobs.text),
       m(3,'guide','待办清单：①'+A+'；②绘制星图；③上传色卡了吗？'),m(4,'self','都做了')),
       J+(A,),(A,J[0]),questions=1),
 Case('list-title-only',(spring,fall,m(3,'guide','待办清单：①《雾岛制图》选课报名'),
       m(4,'self','都做了')),(A,B),reviews=2),
 Case('list-conditional',(conditional,listing('①'+C),all_done),(A,),conditional=(C,),reviews=2),
 Case('combined',(conditional,fall,ref,done,replace(jobs,uid='sim-e7',at=(CLOCK+timedelta(minutes=7)).isoformat()),
                   m(8,'guide',mixed.text),m(9,'self','都做了')),J+(A,B),(A,J[0],J[1]),(C,),questions=1),
]
