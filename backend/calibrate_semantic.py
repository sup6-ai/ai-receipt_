"""Calibrate using YOUR labelled representative pairs; never generates labels.
Input JSONL: {"left": "...", "right": "...", "equivalent": true,
              "split": "calibration" or "test"}
Equivalent means one answer actually answers both prompts under the same context.
Run on server with already-provisioned MiniLM, no extra model installation.
"""
import argparse,json,math
from pathlib import Path
from model_router import semantic_encoder
from privacy import safe_routing_text


def select_cutoff(cal,test):
    for rows in (cal,test):
        if {label for score,label in rows}!={True,False}:
            raise ValueError('Each split must contain positive and negative labelled pairs')
        if not all(math.isfinite(score) and -1<=score<=1 and type(label) is bool for score,label in rows):
            raise ValueError('Invalid scores or labels')
    # Smallest cutoff excluding every labelled negative in calibration.
    threshold=max(0.,math.nextafter(max(s for s,y in cal if not y),math.inf))
    def evaluate(rows):
        return {'n':len(rows),'true_positive':sum(s>=threshold and y for s,y in rows),
                'false_positive':sum(s>=threshold and not y for s,y in rows),
                'false_negative':sum(s<threshold and y for s,y in rows)}
    a,b=evaluate(cal),evaluate(test)
    # Not proof of production quality; do not publish a failed threshold.
    supported=threshold<=1 and a['true_positive']>0 and b['true_positive']>0 and b['false_positive']==0
    return {'candidate_threshold':threshold if supported else None,'calibration':a,'test':b,
            'warning':'Finite labelled sample only; not a guarantee of answer equivalence.'}


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('dataset');args=p.parse_args()
    semantic_encoder.load()
    if semantic_encoder.model is None:raise SystemExit('Existing semantic encoder is unavailable')
    groups={'calibration':[],'test':[]};seen=set()
    for line in Path(args.dataset).read_text(encoding='utf-8').splitlines():
        if not line.strip():continue
        r=json.loads(line);left,right=r['left'],r['right'];key=tuple(sorted([left,right]))
        if key in seen or not safe_routing_text(left) or not safe_routing_text(right) or type(r['equivalent']) is not bool or r['split'] not in groups:
            raise SystemExit('Invalid, duplicate or sensitive example')
        seen.add(key);v=semantic_encoder.encode(left);w=semantic_encoder.encode(right)
        if v is None or w is None:raise SystemExit('Encoder could not score a pair')
        n=math.sqrt(sum(x*x for x in v)*sum(x*x for x in w))
        if not n:raise SystemExit('Zero vector')
        groups[r['split']].append((max(-1.,min(1.,sum(x*y for x,y in zip(v,w))/n)),r['equivalent']))
    print(json.dumps({'encoder_revision':semantic_encoder.revision,**select_cutoff(groups['calibration'],groups['test'])},indent=2))

if __name__=='__main__':main()
