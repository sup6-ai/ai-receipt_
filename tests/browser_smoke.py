"""Optional browser end-to-end smoke test; uses synthetic metadata, not live Copilot.
Requires playwright and Chromium. Run with `python tests/browser_smoke.py`.
"""
import os,sys,tempfile,subprocess,time,json,urllib.request,shutil
from pathlib import Path
from playwright.sync_api import sync_playwright
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'integration'))
from features import features

def main():
    with tempfile.TemporaryDirectory() as d:
        base='http://127.0.0.1:8765';env=os.environ|{'DATABASE_URL':'sqlite:///'+str(Path(d)/'smoke.db'),'PYTHONPATH':str(ROOT/'backend')};env.pop('REDIS_URL',None)
        p=subprocess.Popen([sys.executable,'-m','uvicorn','main:app','--host','127.0.0.1','--port','8765'],cwd=ROOT/'backend',env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        def api(path,body=None,token=None):
            headers={'Content-Type':'application/json'}
            if token:headers['Authorization']='Bearer '+token
            req=urllib.request.Request(base+path,data=json.dumps(body).encode() if body is not None else None,headers=headers)
            with urllib.request.urlopen(req,timeout=10) as r:return json.load(r)
        try:
            for _ in range(100):
                try:api('/api/health');break
                except Exception:time.sleep(.1)
            else:raise RuntimeError('Test server failed to start')
            with sync_playwright() as pw:
                executable=shutil.which('chromium') or shutil.which('google-chrome');browser=pw.chromium.launch(executable_path=executable,args=['--no-sandbox'] if executable else [],headless=True)
                page=browser.new_page(viewport={'width':1280,'height':900});errors=[];page.on('pageerror',lambda err:errors.append(str(err)))
                page.goto(base);page.get_by_role('button',name='New organisation').click();page.get_by_label('Full name').fill('Owner');page.get_by_label('Email').fill('owner@example.com');page.get_by_label('Password (12+ characters for new accounts)').fill('owner-password-123');page.get_by_label('Organisation name').fill('Demo Team');page.get_by_role('button',name='Create account').click();page.get_by_role('heading',name='Overview',exact=True).wait_for();page.get_by_text('Model calls',exact=True).first.wait_for();print('Browser: registration and dashboard PASS')
                page.get_by_role('button',name='Members',exact=True).click();page.get_by_label('Member email').fill('engineer@example.com');page.get_by_label('Department',exact=True).first.fill('Engineering');page.get_by_label('Team',exact=True).first.fill('Platform');page.get_by_role('button',name='Create invitation').click();page.get_by_text('Invitation created.',exact=False).wait_for();code=page.locator('.invite input').input_value();assert code
                page.get_by_role('button',name='Configuration').click();page.get_by_label('Monthly estimated consumption budget (USD)').fill('100');page.get_by_role('button',name='Save preferences').click();page.get_by_text('Saved.',exact=True).wait_for();print('Browser: team invitation and business settings PASS')
                member=browser.new_page();member.goto(base+'/?invite='+code);member.get_by_label('Full name').fill('Engineer');member.get_by_label('Email').fill('engineer@example.com');member.get_by_label('Password (12+ characters for new accounts)').fill('engineer-password-123');member.get_by_role('button',name='Create account').click();member.get_by_role('heading',name='Overview',exact=True).wait_for();assert member.get_by_role('button',name='Members',exact=True).count()==0
                dev=api('/api/login',{'email':'engineer@example.com','password':'engineer-password-123','kind':'device','label':'Browser smoke laptop'})['token'];meta,_=features('Can you please explain binary search in Python','test-session','mai-code-2-flash',proposal='explain binary search in Python');meta['platform']='copilot';r=api('/api/analyse',meta,dev);assert any(f['kind']=='prompt_compression' for f in r['findings']);fid=next(f['id'] for f in r['findings'] if f['kind']=='prompt_compression');api('/api/decision',{'ids':[fid],'decision':'accepted_manual'},dev)
                def attr(k,v):return {'key':k,'value':{'intValue' if isinstance(v,int) else 'stringValue':v}}
                batch={'resourceSpans':[{'resource':{'attributes':[attr('service.name','copilot-chat')]},'scopeSpans':[{'spans':[{'name':'chat mai-code-2-flash','traceId':'aa'*16,'spanId':'bb'*8,'startTimeUnixNano':str(time.time_ns()),'attributes':[attr('gen_ai.response.model','mai-code-2-flash'),attr('input_tokens',1000),attr('output_tokens',200)]}]}]}]};api('/otel/v1/traces',batch,dev)
                page.get_by_role('button',name='Receipts').click();page.get_by_role('cell',name='Engineer',exact=True).wait_for(timeout=10000);page.get_by_role('cell',name='1,000',exact=True).wait_for();page.get_by_role('button',name='Optimisation',exact=True).click();page.get_by_role('heading',name='prompt compression',exact=True).wait_for();page.get_by_text('accepted manual',exact=True).first.wait_for();page.get_by_role('button',name='Organisation',exact=True).click();page.get_by_role('cell',name='Engineering',exact=True).wait_for();page.get_by_role('cell',name='Platform',exact=True).wait_for();assert not errors,errors;print('Browser: live ingestion, receipts, comparison, team aggregation and member permissions PASS');browser.close()
        finally:p.terminate();p.wait(timeout=5)
if __name__=='__main__':main()
