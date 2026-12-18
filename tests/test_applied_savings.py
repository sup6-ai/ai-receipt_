"""Approval, execution, and financial estimates remain separate in the API."""
from pathlib import Path
import sys, hashlib, json, time
from datetime import datetime, timezone
from uuid import uuid4
from unittest.mock import patch
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, func, insert
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend'))
from main import app
from store import engine, findings, events, optimisation_executions, reconciled
from test_savings_flow import account
from backfill_prices import backfill_batch


def setup_decision(client, device, *, kind='prompt_compression', decision='accepted_transform_requested', platform='copilot', model='mai-code-2-flash'):
    session=hashlib.sha256(uuid4().hex.encode()).hexdigest()
    body=dict(request_id=uuid4().hex,platform=platform,model=model,kind=kind,decision=decision,
        tokens=1000,proposed=557 if kind=='prompt_compression' else 0,session=session)
    r=client.post('/api/hooks/local-decision',headers=device,json=body);r.raise_for_status()
    return r.json()['id'], session


def test_native_proof_approval_is_not_applied_and_retries_are_idempotent(monkeypatch):
    monkeypatch.setenv('SAVINGS_REFERENCE_ESTIMATES','1')
    with TestClient(app) as client, patch('price.get_platform_prices',return_value={}):
        web,device=account(client)
        foreign,foreign_device=account(client)
        key,sid=setup_decision(client,device,model=None)
        def dashboard(h):return client.get('/api/dashboard',headers=h).json()
        initial=dashboard(web)
        assert initial['optimization_performance']['estimated_savings'] is not None
        assert initial['confirmed_savings']['usd'] is None
        body=dict(finding_id=key,session=sid,evidence_id=uuid4().hex*2,basis='native_transformed_turn')
        route='/api/hooks/execution'
        assert client.post(route,headers=web,json=body).status_code==403
        assert client.post(route,headers=foreign_device,json=body).status_code==404
        assert client.post(route,headers=device,json=dict(body,session='a'*64)).status_code==409
        r=client.post(route,headers=device,json=body);r.raise_for_status();assert not r.json()['duplicate']
        assert client.post(route,headers=device,json=body).json()['duplicate']
        result=dashboard(web)
        assert result['confirmed_savings']['status']=='execution_backed_estimate'
        assert result['confirmed_savings']['usd']>0
        assert result['confirmed_savings']['reference_executions']==1
        assert result['confirmed_savings']['executions']==1
        assert result['optimisation_history'][0]['status']=='accepted_executed'
        assert result['summary']['calls']==0  # don't invent inference calls
        assert dashboard(foreign)['confirmed_savings']['usd'] is None
        another,s2=setup_decision(client,device)
        assert client.post(route,headers=device,json=dict(body,finding_id=another,session=s2)).status_code==409
        rejected,s3=setup_decision(client,device,decision='rejected')
        assert client.post(route,headers=device,json=dict(body,finding_id=rejected,session=s3,evidence_id='b'*64)).status_code==409
        reuse,s4=setup_decision(client,device,kind='exact_response_cache',decision='accepted_block_requested')
        assert client.post(route,headers=device,json=dict(body,finding_id=reuse,session=s4,evidence_id='c'*64)).status_code==409


def test_sdk_compression_receipt_is_priced_and_late_rate_recovers():
    with TestClient(app) as client:
        web,device=account(client)
        key,_=setup_decision(client,device,decision='accepted_manual',platform='custom',model='fixture-model')
        payload=dict(request_id=uuid4().hex,platform='custom',model='fixture-model',input_tokens=557,output_tokens=10,finding_id=key)
        with patch('execution.estimate_usage_cost',return_value=None):
            r=client.post('/api/sdk/receipt',headers=device,json=payload);r.raise_for_status()
        eid=r.json()['id']
        data=client.get('/api/dashboard',headers=web).json()
        assert data['confirmed_savings']['executions']==1
        assert data['confirmed_savings']['usd'] is None
        def price(row,*args,**kwargs):return row['input_tokens']*2/1e6+row['output_tokens']*4/1e6
        with patch('execution.estimate_usage_cost',side_effect=price),patch('backfill_prices.estimate_usage_cost',side_effect=price):
            assert backfill_batch()[1]>=1
        data=client.get('/api/dashboard',headers=web).json()
        assert data['confirmed_savings']['usd']==pytest.approx(443*2/1e6)
        assert client.post('/api/sdk/receipt',headers=device,json=payload).json()['duplicate']
        with engine.connect() as c:
            f=c.execute(select(findings).where(findings.c.id==key)).mappings().one()
            assert f['status']=='accepted_executed'
            assert f['comparison']['execution_estimated_usd']==pytest.approx(443*2/1e6)
            assert c.execute(select(events.c.details).where(events.c.id==eid)).scalar_one()['estimate_delta_usd']==pytest.approx(443*2/1e6)
        # A reconciled receipt replaces only its own estimate.
        key2,sid=setup_decision(client,device,kind='exact_response_cache',decision='accepted_block_requested')
        client.post('/api/hooks/execution',headers=device,json=dict(finding_id=key2,session=sid,evidence_id='d'*64,basis='sdk_reuse')).raise_for_status()
        with engine.begin() as c:
            c.execute(insert(reconciled).values(event_id=eid,evidence=uuid4().hex*2,reviewer='reviewer',reviewed_at=time.time(),baseline_usd='0.003',charged_usd='0.002'))
        data=client.get('/api/dashboard',headers=web).json()
        assert data['confirmed_savings']['status']=='mixed_execution_and_reviewed'
        assert data['confirmed_savings']['usd']>0.001
        assert data['confirmed_savings']['executions']==2


def test_native_transcript_requires_fresh_matching_completed_message(tmp_path,monkeypatch):
    sys.path.insert(0,str(ROOT/'integration'))
    import native_execution as ne
    monkeypatch.setattr(ne,'HOME',tmp_path/'receipt')
    cfg={'token':'secret-token','url':'http://localhost:8000','user':{'id':'user','org_id':'org'},'compression_consent':True}
    event={'sessionId':'session-test','cwd':str(tmp_path),'stopReason':'end_turn'}
    transcript=tmp_path/'events.jsonl'
    monkeypatch.setattr(ne.auto_cache,'path_for',lambda _:transcript)
    monkeypatch.setattr(ne,'load',lambda:cfg)
    key=str(uuid4());rewrite='compressed model-facing input'
    ne.arm(cfg,event,key,rewrite)
    p=ne.path_for(cfg,event);marker=json.loads(p.read_text())
    assert rewrite not in p.read_text() and cfg['token'] not in p.read_text()
    header={'type':'session.start','data':{'version':1,'sessionId':'session-test'}}
    user={'type':'user.message','id':str(uuid4()),'timestamp':datetime.fromtimestamp(marker['created']-1,timezone.utc).isoformat(),'data':{'content':rewrite}}
    reply={'type':'assistant.message','data':{'content':'Answer'}}
    sent=[]
    def request(path,body,*args,**kwargs):sent.append((path,body));return {'id':key}
    def write(rows):transcript.write_text('\n'.join(json.dumps(r) for r in rows))
    write([header,user,reply]);assert not ne.confirm(cfg,event,request)
    user['timestamp']=datetime.now(timezone.utc).isoformat()
    user['data']['content']='original longer content';write([header,user,reply]);assert not ne.confirm(cfg,event,request)
    user['data']['content']=rewrite
    write([header,user,reply,{'type':'abort','data':{}}]);assert not ne.confirm(cfg,event,request)
    write([header,user,reply]);assert not ne.confirm(cfg,dict(event,stopReason='abort'),request)
    assert not ne.confirm(dict(cfg,token='other'),event,request)
    assert ne.confirm(cfg,event,request)
    assert len(sent)==1 and sent[0][0]=='/api/hooks/execution'
    assert sent[0][1]['finding_id']==key and rewrite not in json.dumps(sent)
    assert not ne.confirm(cfg,event,request)


def test_native_hook_to_dashboard_without_manual_backfill(tmp_path,monkeypatch):
    """Real authenticated API + existing hook + transcript fixture; no provider inference."""
    sys.path.insert(0,str(ROOT/'integration'))
    import hook, native_execution as ne
    monkeypatch.setenv('SAVINGS_REFERENCE_ESTIMATES','1')
    monkeypatch.setattr(ne,'HOME',tmp_path/'device')
    monkeypatch.setattr(hook.auto_cache,'HOME',tmp_path/'device')
    with TestClient(app) as client, patch('price.get_platform_prices',return_value={}):
        web,device=account(client)
        me=client.get('/api/me',headers=device).json()
        cfg={'token':device['Authorization'].split(' ',1)[1], 'url':'http://localhost:8000','user':me,
             'compression_consent':True,'private_reuse_enabled':False,'cache_enabled':False,'auto_cache':False}
        monkeypatch.setattr(ne,'load',lambda:cfg)
        original='ERROR logic bug found!! '*100
        proposal='ERROR logic bug found!!'
        monkeypatch.setattr(hook,'caveman_proposal',lambda *_:(proposal,['caveman']))
        monkeypatch.setattr(hook,'popup',lambda *_args,**_kw:{'kind':'prompt_compression','status':'accepted_transform_requested'})
        def request(path,body=None,*args,**kw):
            response=(client.post(path,headers=device,json=body) if body is not None else client.get(path,headers=device));response.raise_for_status();return response.json()
        monkeypatch.setattr(hook,'request',request)
        event={'sessionId':'fresh-turn','cwd':str(tmp_path),'prompt':original,'transformedPrompt':original}
        assert hook.main('transform',event,cfg)=={'modifiedTransformedPrompt':proposal}
        initial=client.get('/api/dashboard',headers=web).json()
        f=next(r for r in initial['optimisation_history'] if r['kind']=='prompt_compression')
        assert f['status']=='accepted_transform_requested'
        assert initial['confirmed_savings']['usd'] is None
        transcript=tmp_path/'events.jsonl'
        transcript.write_text('\n'.join(json.dumps(r) for r in [
            {'type':'session.start','data':{'version':1,'sessionId':'fresh-turn'}},
            {'type':'user.message','id':str(uuid4()),'timestamp':datetime.now(timezone.utc).isoformat(),'data':{'content':proposal}},
            {'type':'assistant.message','data':{'content':'Investigate the reported bug.'}},
            {'type':'assistant.turn_end','data':{}}]))
        monkeypatch.setattr(ne.auto_cache,'path_for',lambda _:transcript)
        hook.main('stop',dict(event,stopReason='end_turn'),cfg)
        after=client.get('/api/dashboard',headers=web).json()
        assert after['confirmed_savings']['usd']>0
        assert after['confirmed_savings']['status']=='execution_backed_estimate'
        assert next(r for r in after['optimisation_history'] if r['id']==f['id'])['status']=='accepted_executed'
