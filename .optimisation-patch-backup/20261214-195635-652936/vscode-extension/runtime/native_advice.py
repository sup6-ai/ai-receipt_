"""Claude/Gemini optional prompt review. No automatic model switching or response caching.
If accepted, block current turn so the user can paste the reviewed rewrite.
"""
import json,sys
from client import load,request
from features import features,matching_metadata
from compression_client import caveman_proposal
from hook import popup

def run(platform,payload,config=None):
    cfg=config or load()
    if platform not in cfg.get('portable_advice',[]):return {}
    p=payload.get('prompt')
    if not isinstance(p,str) or not p.strip():return {}
    candidate,engines=caveman_proposal(p,cfg)
    meta,proposal=features(p,str(payload.get('session_id','unknown')),proposal=candidate)
    matching_metadata(meta,p,cfg)
    meta.update(platform=platform,cache_eligible=False,cache_hit=False)
    result=request('/api/analyse',meta,cfg,timeout=8)
    items=result.get('findings',[])
    # Do not claim context completeness or a real cached answer from a bare prompt.
    offered=[i for i in items if i['kind'] in ('prompt_compression','redaction','exact_repetition','lexical_similarity','semantic_similarity')]
    offered=[i for i in offered if i['kind']!='prompt_compression' or (engines and proposal!=p)]
    if not offered:return {}
    choice=popup(offered,p,proposal,legacy=True,currency=result.get('currency_inr'),timeout_ms=35000)
    blocked=choice.get('status')=='accepted_block_requested' and choice.get('kind') in ('prompt_compression','redaction') and proposal!=p
    selected=[i['id'] for i in items if i['kind']==choice.get('kind') and choice.get('status','').startswith('accepted')]
    rejected=[i['id'] for i in items if i['id'] not in selected]
    for ids,decision in ((selected,'accepted_block_requested' if blocked else 'accepted_manual'),(rejected,'rejected')):
        if ids:
            try:request('/api/decision',{'ids':ids,'decision':decision},cfg,timeout=2)
            except Exception:pass
    if blocked:
        reason='AI Receipt: reviewed prompt copied. Paste it to submit the optimised request.'
        return {'decision':'block','reason':reason} if platform=='claude' else {'decision':'deny','reason':reason}
    return {}

if __name__=='__main__':
    try:print(json.dumps(run(sys.argv[1],json.load(sys.stdin))))
    except Exception:print('{}')
