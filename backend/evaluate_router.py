"""Score real evaluation examples and propose thresholds, without provider calls.
Input JSONL rows: prompt, split ('calibration'/'test'), small_ok, moderate_ok,
strong_ok (booleans from independent reviewed model task outcomes). Strong fallback
is not assumed successful. This script does not enable an organisation policy.
"""
import argparse, json, itertools, math
from pathlib import Path
from model_router import router
from privacy import safe_routing_text

def metrics(rows, a, b):
    tiers=[0 if r['score']<a else 1 if r['score']<b else 2 for r in rows]
    successes=sum(r[('small_ok','moderate_ok','strong_ok')[i]] for r,i in zip(rows,tiers))
    return {'accuracy':successes/len(rows),'counts':[tiers.count(i) for i in range(3)],'n':len(rows)}

def choose(cal, test, min_quality):
    values=sorted(set([0.000001,0.999999]+[r['score'] for r in cal if 0<r['score']<1]))
    if len(values)>101: values=[values[round(i*(len(values)-1)/100)] for i in range(101)]
    options=[]
    for a,b in itertools.combinations(values,2):
        m=metrics(cal,a,b)
        if m['accuracy']>=min_quality and all(m['counts']):
            options.append((m['counts'][2]*2+m['counts'][1],-m['accuracy'],a,b,m))
    if not options:return None
    _,_,a,b,m=min(options,key=lambda r:r[:4]);heldout=metrics(test,a,b)
    return {'small_max':a,'moderate_max':b,'calibration':m,'test':heldout,'passes_target':heldout['accuracy']>=min_quality and all(heldout['counts'])}

def main():
    p=argparse.ArgumentParser();p.add_argument('dataset');p.add_argument('--quality-target',type=float,required=True);a=p.parse_args()
    if not 0<a.quality_target<=1:p.error('Quality target must be in (0,1]')
    router.load()
    if router.model is None:raise SystemExit('Router weights unavailable')
    groups={'calibration':[],'test':[]};seen=set()
    for line in Path(a.dataset).read_text(encoding='utf-8').splitlines():
        if not line.strip():continue
        r=json.loads(line);prompt=r.pop('prompt');split=r.pop('split')
        if split not in groups or not safe_routing_text(prompt) or prompt in seen or not all(type(r.get(k)) is bool for k in ('small_ok','moderate_ok','strong_ok')):raise SystemExit('Invalid, duplicate or sensitive evaluation row')
        seen.add(prompt);score=router.score(prompt)
        if score is None:raise SystemExit('Unscorable evaluation prompt; curate dataset')
        groups[split].append(r|{'score':score})
    if min(map(len,groups.values()))<30:raise SystemExit('Provide at least 30 distinct tasks in each split; more needed for production evidence')
    result=choose(groups['calibration'],groups['test'],a.quality_target)
    print(json.dumps({'router_revision':router.revision,'result':result,'warning':'Candidate thresholds only; evaluate representative tasks, model versions and quality confidence before enabling.'},indent=2))
if __name__=='__main__':main()
