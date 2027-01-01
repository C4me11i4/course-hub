"""Generate only synthetic, closed-vocabulary test vectors."""
from pathlib import Path
import json,sys,uuid
BASE=Path(__file__).resolve().parent
ORIGINAL='2026-12-31T23:58:15+08:00'
CHANGE='2027-01-01T00:01:01+08:00'
LATER='2027-01-02T00:02:02+08:00'

def msg(n,lab=4,text='作业请明晚22:00前提交。',target=0,at=ORIGINAL,**overrides):
    row=dict(id=f'sim-m{n}',at=at,text=f'Lab{lab} {text}',target=f'sim-m{target}' if target else '',
             actor='sim-t1',source='sim-a',room='sim-g1',channel='notice')
    row.update(overrides)
    return row

def delay(n,target=1,lab=4,at=CHANGE,**kw):
    return msg(n,lab,'延期两天。',target,at,**kw)

def document(baseline,*batches):
    return dict(schema='sim-shadow/v1',baseline=baseline,
                batches=[dict(id=f'sim-b{i}',messages=lst) for i,lst in enumerate(batches,1)])

def demo():
    return document([msg(1),msg(2,3,source='sim-b')],
        [msg(1,channel='backfill'),delay(4,3,5,room='sim-g2'),delay(6),
         msg(5,text='作业请明晚22:00前提交…')],
        [msg(3,5,room='sim-g2',channel='backfill'),delay(7,at=LATER,channel='backfill'),
         delay(8,actor='sim-t2'),delay(9,source='sim-b'),msg(10,text='作业撤回。'),
         delay(11,99,lab=7),msg(12,3,'作业取消。',2,CHANGE,source='sim-b')])

def emit(doc,name=None):
    name=name or ('sim-test-'+uuid.uuid4().hex[:12]+'.json')
    path=BASE/'exchange'/name
    with path.open('x',encoding='utf8') as stream:
        json.dump(doc,stream,ensure_ascii=False,indent=2)
        stream.write('\n')
    return name

if __name__=='__main__':emit(demo(),'sim-demo.json')
