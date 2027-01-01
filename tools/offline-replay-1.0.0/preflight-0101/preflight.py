"""Narrow local replacement for app-dependent preflight imports. Synthetic data only."""
from dataclasses import dataclass
from datetime import datetime,timezone,timedelta
from pathlib import Path
import hashlib,json,re,sys,unicodedata
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'coursehub'))
from extract import CANCEL,CHANGE
BJ=timezone(timedelta(hours=8))
LIVE,IMPORT='实时通知','离线补录'
RETRACT=re.compile(r'撤回|消息已删除|收回了?一条消息')

@dataclass(frozen=True)
class Sample:
    text:str
    stamp:str
    channel:str=IMPORT
    platform:str='QQ'
    sender:str='甲老师'
    group:str='预检模拟课程群'

def missing_content(body):
    if not body or body=='消息内容已隐藏':return '通知没有可读正文'
    if re.search(r'(?:…+|\.{3})\s*$',body):return '通知可能被截断'
    return ''

def decode(s):
    if s.channel not in (LIVE,IMPORT) or s.platform not in ('QQ','微信'):raise ValueError('simulation only')
    if s.group!='预检模拟课程群' or s.sender not in ('甲老师','乙老师'):raise ValueError('simulation only')
    when=datetime.fromisoformat(s.stamp)
    if when.utcoffset()!=timedelta(hours=8):raise ValueError('fixture time')
    return dict(at=s.stamp,source=s.platform,group=s.group,sender=s.sender,text=s.text,course='示例课')

def dedup(ev):
    evidence={k:ev[k] for k in ('at','source','group','sender','text')}
    return hashlib.sha256(json.dumps(evidence,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()

def minute(ev):
    at=datetime.fromisoformat(ev['at']).astimezone(BJ).isoformat(timespec='minutes')[:16]
    return dedup(dict(ev,at=at))

def change_key(ev):
    text=re.sub(r'\s+','',unicodedata.normalize('NFKC',ev['text'])).rstrip('。.!！')
    if CHANGE.search(text) or CANCEL.search(text):return dedup(dict(ev,at='',text=text))
