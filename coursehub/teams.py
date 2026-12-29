"""Local QQ recruitment feed. Unmatched text and attachments never enter the index."""
import re
import unicodedata
from datetime import timedelta
from .extract import _stamp, _deadline, _urls

WORDS=('数学建模','数模')
COURSE='数学建模'
def compact(value):
    return re.sub(r'\s+','',unicodedata.normalize('NFKC',value)).casefold()

def watch_titles(config):
    w=config.get('teamWatch') or {}
    if not config.get('enabled') or not w.get('enabled'):return []
    return [w['group']] if w.get('group') else list(WORDS)

def watched(config,name):
    name=compact(name)
    if not name or len(name)>140 or not watch_titles(config):return False
    exact=config['teamWatch'].get('group','')
    if exact:return name==compact(exact)
    return bool(re.search(r'数学建模|数模(?!转换|电路|混合|信号|采样|器件|设计电路)',name))

def team_notice(config,title,parts,at):
    """Require a QQ group heading and a separate speaker. No matching on body mentions."""
    if not watch_titles(config):return
    name=title.strip()
    sender=''
    body='\n'.join(parts[1:]).strip()
    annotated=re.fullmatch(r'([^:：\n]{1,48}?)(?:在| @ | · )([^:：\n]{2,140})',name)
    if not annotated:
        annotated=re.fullmatch(r'([^:：\n]{1,48}?)[(（]([^:：\n]{2,140})[)）]',name)
    if annotated and watched(config,annotated[2]):
        sender,name=annotated[1].strip(),annotated[2].strip()
    if not watched(config,name) or re.search(r'[:：\n]',name):return
    if not config['teamWatch'].get('group') and not sender:
        if not re.search(r'群|竞赛|协会|组队|招募|讨论|交流|俱乐部|联赛|大赛|^数学建模$|^数模$',compact(name)):return
    if not sender:
        speaker=re.fullmatch(r'([^:：\n]{1,48})\s*[:：]\s*(.+)',body,re.S)
        if speaker:
            sender,body=speaker[1].strip(),speaker[2].strip()
        elif len(parts)>=3 and len(parts[1])<=48:
            sender,body=parts[1],'\n'.join(parts[2:]).strip()
    if not sender or not body or compact(sender) in ('http','https','通知','转发','系统消息','招募','急招','要求','招聘'):return
    if re.fullmatch(r'(你有)?\d*条?新消息|收到一条消息',body):return
    return dict(source='QQ',group=name,sender=sender,text=body,at=at,course=COURSE,focus='team',files=[])

ROLE=r'编程|程序员|代码|coding|python|matlab|建模(?:手|位|选手|队友|人才|同学|方向)?|建模师|模型手|论文|写作|撰写|写手|排版|画图|绘图|可视化|美工|队友|队员|伙伴|搭子|同学|小伙伴|大佬|佬|人手'
COUNT=r'[一二两三123]'
RATIO=re.compile(r'(?<!\d)(?:[2两二](?:缺|差|等|=|招)[1一]|[1一](?:缺|差|等|=|招)[2二两])(?!\d)')
SEEK=re.compile(r'求(?:个|个能收我的)?(?:队伍|队收留|收留|捞|带走|入队|组队|上车)|个人求|有没有.{0,8}(?:队|组)|(?:有无|有木有|有|哪个|哪支|哪一?个|什么)(?:没有)?(?:队伍?|团队|组|车队).{0,7}(?:缺|差|要|招|收|带)|(?:还缺|缺人|收人|还招|还要|缺不缺|差人|还差|有位置|招满|有队).{0,14}(?:[?？]|[吗嘛么不啊]$)|(?:想|求|想要|希望)(?:加入|进)(?:一?个|已有)?|(?:找|没找到|没组到|蹲)(?:个|支|一支|一个)?(?:队伍|团队|队$)|^蹲(?:个)?队|招不招|要不要我|本人.{0,12}(?:求队|找队|想进队)')
EXCLUDE=re.compile(r'培训班|付费|代写|代做|有偿|代打|保奖|保过|包奖|接单|招生|课程推广|推广群|群推广|辅导班|公开课|接广告|卖课|代报名|免费发布|发招募信息|发布招募|缺人(?:的|可|请|可以|就)|缺队友的|如果.{0,8}缺人|招募模板|组队模板|招募示例|招募格式|禁止.{0,6}招|[找招]队友的.{0,6}(?:进|加|可以|请)')
CLOSE=re.compile(r'招满|人(?:数)?(?:已经|已)?满|满员|满编|已满|满了|人齐|(?:三人|队伍|队友|人员|人)(?:都|已|已经)?(?:齐了?|找齐|到齐)|不(?:再|用再)?(?:招人?|缺人|缺了|找了)|不用再(?:私|联系)|停止招募|招募(?:已|已经)?(?:结束|取消|截止了)|放弃参赛|(?:已|已经)找到(?:人|队友)|^找到了[了哈。，!！]*$')
VACANCY=re.compile(rf'(?:缺|差|急需|需要补|需补|再要|招募?|诚邀|想找|寻找|求(?:个|一[个名位])|来个|蹲个|补一|找个|找)(?:再|急|最后|少|了)?(?:{COUNT}[名个位人]?|[个位名])?(?:人(?:选)?|{ROLE})|(?:缺|差|补招|空出)(?:个|{COUNT}(?:[个位名人]|$))|(?:缺|差|招|找|求|需要).{{0,10}}(?:{ROLE})|(?:已有|现有|我们|目前|队里有)[两二2]人.{{0,14}}(?:招|找|缺|求|差)|(?:队伍|本队|团队|组队|队里|队内)(?:还在|正在)?(?:招新|招募|招人|缺人)|招募令|急招|招人|补位|缺人')
CONTEST=[('美赛',r'美赛|\bmcm\b|\bicm\b|美国大学生数学建模'),('国赛',r'国赛|高教社|cumcm|全国大学生数学建模'),('校赛',r'校赛|校内赛'),('研赛',r'研赛|研究生数学建模')]
ROLE_NAMES=[('编程',r'程序员|编程|代码|python|matlab|coding'),('建模',r'建模|模型手'),('论文',r'论文|写作|撰写|写手'),('排版',r'排版'),('绘图',r'画图|绘图|可视化|美工')]
def classify(text):
    s=compact(text)
    if not s or EXCLUDE.search(s) or SEEK.search(s):return 'ignore'
    if re.search(r'你们.{0,10}(缺|招|收)|缺.{0,12}(?:吗|么|嘛|[?？])|(?:请问|问下|问一下|有无|有没有).{0,12}(?:缺|要人|招人|需要人)|(?:有|哪个)(?:队|组).{0,8}缺',s):return 'ignore'
    if re.search(r'^(?:我|单人|个人|本人|一个人).{0,10}(?:求队友|找队友|找个队|求带|找队$)',s) and not re.search(r'我们|我队|二缺一|2缺1|已[有经][两二2]',s):return 'ignore'
    clean=re.sub(r'(?:还没|没|尚未|未)(?:有)?(?:招满|满员|满|找齐|找到人)','',s)
    if CLOSE.search(clean):
        later=re.split(r'(?:现在|目前|但(?:是)?|重新|又|仍然)',clean)
        if len(later)<2 or not VACANCY.search(later[-1]):return 'closed'
        clean=later[-1]
    if RATIO.search(clean):return 'open'
    clean=re.sub('数学建模','数模',clean)
    if re.search(r'(?:求组|怎么|大家|有人).{0,6}(?:找|招|缺).{0,12}[?？]',clean):return 'ignore'
    if VACANCY.search(clean) or re.search(r'急需.{0,6}(?:编程|建模|论文|队友)|招[一两二12]位|差个人|还差个|来[一1]个(?:队友|人|编程|建模|写手|论文)|队伍缺[一1]人',clean):return 'open'
    return 'ignore'

def requirements(s):
    s=compact(s).replace('数学建模','数模')
    ratio=RATIO.search(s)
    number=''
    if ratio:
        number='1' if ratio[0][-1] in '1一' else '2'
    else:
        n=re.search(r'(?:缺|差|招|找|补|求|需要|再来)(?:少|最后)?([一两二三123])(?:[名个位人]|$)',s)
        if n and len(re.findall(r'[一两二三123][位名个]',s[n.start():]))<2:
            number=n[1].translate(str.maketrans('一二两三','1223'))
    if not number and re.search(r'(?:已[有经]|现有|目前|我们)[两二2]人.{0,10}(?:缺|差)(?:个|一)',s):number='1'
    roles=[]
    for clause in re.split(r'[。!；;，,\n]',s):
        if re.search(r'到位|已找到|已招到|有人负责|已经有|找到了',clause):continue
        cue=re.search(r'缺|差|等[一1]|招|补|来个|需要|想找|求|找|蹲个|应聘|岗位|要求',clause)
        if not cue:continue
        wanted=clause[cue.start():]
        wanted=re.split(r'我(?:们)?(?:是|会|负责)|已有|现有|队里有|不需要|已找到',wanted)[0]
        for label,pattern in ROLE_NAMES:
            if re.search(pattern,wanted) and label not in roles:roles.append(label)
    role='、'.join(roles) or ('角色不限' if re.search(r'(?:角色|分工|位置|方向)不限',s) else '')
    return number,role

def team_task(event,existing):
    text=event['text']
    kind=classify(text)
    if kind=='ignore':return
    when=_stamp(event['at'])
    sender=event.get('sender','').strip()
    race=next((name for name,pattern in CONTEST if re.search(pattern,text,re.I)),'')
    same=[]
    if sender and when:
        for t in existing:
            if t.get('kind')!='team' or t['sender']!=sender or t['status']=='cancelled':continue
            if race and t.get('race') and t['race']!=race:continue
            sent=_stamp(t['history'][-1]['at'])
            if sent and timedelta(0)<=when-sent<=timedelta(days=7):same.append(t)
    if kind=='closed':
        if len(same)!=1:return
        return dict(same[0],status='cancelled',notes='同一发言人后续表示招募已结束，请以群内最新消息为准。')
    if any(compact(t['history'][-1]['text'])==compact(text)
           and when-_stamp(t['history'][-1]['at'])<timedelta(days=1) for t in same):return
    count,role=requirements(text)
    title=(race or '数模')+('缺 '+count+' 人' if count else '队伍招人')+(' · '+role if role else '')
    deadline=''
    for line in re.split(r'[。！!；;\n]',text):
        if re.search(r'(?:截止|截至|最晚|之前|前.{0,5}(?:联系|私聊|私戳|报名|加我)|限时)',line) and not re.search(r'比赛|竞赛报名|交卷|交论文|提交论文',line):
            deadline=_deadline(unicodedata.normalize('NFKC',line),when,'')[0]
            break
    links,_=_urls(text)
    return dict(id='',title=title,course=COURSE,kind='team',deadline=deadline,platform='QQ',
                race=race,vacancies=count,role=role,submit_url='',requirements=[],report=[],links=links,
                steps=[],status='open',notes='仅记录招募信息，名额以对方最新回复为准。')
