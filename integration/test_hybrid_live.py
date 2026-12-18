"""Developer-only smoke test of the actual running backend; no AI provider calls."""
import json,time
from client import load,request
from analysis_rules import token_estimate

def main():
    cfg=load()
    if not cfg.get('compression_consent'):raise SystemExit('Enable server compression in AI Receipt Setup first.')
    health=request('/api/health',config=cfg,timeout=8).get('compression',{})
    print('Server:',json.dumps(health))
    if not health.get('caveman_installed'):raise SystemExit('Caveman is not ready. Follow the provisioning guide.')
    prompts=[
        'can you pls help me understnd the meanig of the word python and explain in the simplest way possible',
        'brooooo please pls help me understand the defination of the coding laguage python code langauge',
        'Please do not delete the 23 records in production',
        'ERROR database connection refused\n'*80,
        'Please help me understand why the database connection keeps failing and explain how to solve it.\n'+'ERROR database connection refused\n'*80,
    ]
    for p in prompts:
        t=time.monotonic();result=request('/api/compress',{'prompt':p,'consent':True},cfg,timeout=30)
        q=result['proposal'];print(json.dumps({'original':p if len(p)<300 else p[:200]+'… (preview)','proposal':q if len(q)<1000 else q[:1000]+'… (preview)','engines':result['engines'],'status':result['status'],'estimated_before':token_estimate(p),'estimated_after':token_estimate(q),'elapsed_ms':round((time.monotonic()-t)*1000)},ensure_ascii=False,indent=2))
    print('Review meaning and latency. Unchanged prompts are valid; these are not provider-reported savings.')
if __name__=='__main__':main()
