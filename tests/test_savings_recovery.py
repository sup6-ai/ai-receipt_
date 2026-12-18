from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
from unittest.mock import patch
from sqlalchemy import select, insert, update
from store import engine, events, findings
from backfill_prices import recover_comparison, backfill_reviews
from optimisation import prompt_comparison
from test_savings_flow import account
from fastapi.testclient import TestClient
from main import app
from uuid import uuid4
import hashlib
import pytest


def rate(platform, model, timestamp, input_tokens=None, *args):
    if model == 'test-model':
        return {'rates': {'input': 2.0, 'output': 8.0}, 'kind':'public_api_reference', 'source':'test-fixture', 'snapshot':'2026-12-17', 'model':model}


def test_reuse_includes_estimated_output():
    with patch('price.resolve_price', side_effect=rate):
        c=prompt_comparison('copilot','test-model',100,0,1,{},expected_output=200)
    assert c['potential_usd_saved']==pytest.approx(.0018)
    assert c['potential_input_tokens_saved']==100
    assert c['after']['output']==0
    assert 'cached-answer output' in c['basis']


def test_same_session_recovery_is_scoped_and_ambiguous_models_not_priced():
    with TestClient(app) as client, patch('price.resolve_price', side_effect=rate):
        web, device=account(client)
        _, other=account(client)
        session=hashlib.sha256(uuid4().hex.encode()).hexdigest()
        body=dict(request_id=uuid4().hex, platform='copilot', kind='exact_response_cache', decision='accepted_block_requested', tokens=100, proposed=0, expected_output=200, session=session)
        path='/api/hooks/local-decision'
        r=client.post(path,headers=device,json=body);r.raise_for_status(); key=r.json()['id']
        other_body=dict(body,request_id=uuid4().hex)
        r=client.post(path,headers=other,json=other_body);r.raise_for_status(); other_key=r.json()['id']
        with engine.begin() as c:
            row=c.execute(select(findings).where(findings.c.id==key)).mappings().one()
            otherrow=c.execute(select(findings).where(findings.c.id==other_key)).mappings().one()
            def event(row,model,source='copilot-otel'):
                c.execute(insert(events).values(id=uuid4().hex,org_id=row['org_id'],user_id=row['user_id'],at=row['at'],source=source,kind='inference',session=session,model=model,details={},failed=False,dept='x',team='x',member='x'))
            event(otherrow,'test-model')
            assert recover_comparison(c,row) is None
            event(row,'test-model','codex-local-log')
            assert recover_comparison(c,row) is None
            event(row,'test-model')
            fixed=recover_comparison(c,row)
            assert fixed['potential_usd_saved']==pytest.approx(.0018)
            assert 'same session' in fixed['model_basis']
            assert fixed['price_references'][0]['source']=='test-fixture'
            event(row,'different-model')
            assert recover_comparison(c,row) is None
        assert backfill_reviews()[1] >= 1 # other tenant independently has its own model evidence
        assert client.post(path,headers=device,json=body).json()['duplicate']
        result=client.get('/api/dashboard',headers=web).json()
        assert result['optimization_performance']['estimated_savings'] is None


def test_no_session_requires_explicit_model_and_no_overwrite():
    with TestClient(app) as client, patch('price.resolve_price',side_effect=rate):
        web, device=account(client)
        body=dict(request_id=uuid4().hex,platform='copilot',kind='prompt_compression',decision='accepted_manual',tokens=1000,proposed=557)
        r=client.post('/api/hooks/local-decision',headers=device,json=body);r.raise_for_status();key=r.json()['id']
        with engine.begin() as c:
            row=c.execute(select(findings).where(findings.c.id==key)).mappings().one()
            assert recover_comparison(c,row) is None
        assert backfill_reviews(model_map={key:'test-model'})[1]>=1
        assert backfill_reviews(model_map={key:'test-model'})[1]==0
        with engine.connect() as c:
            row=c.execute(select(findings).where(findings.c.id==key)).mappings().one()
            assert row['comparison']['potential_usd_saved']==pytest.approx(.000886)
            assert 'Operator-supplied' in row['comparison']['model_basis']


def test_ingest_automatically_recovers_late_model():
    from test_telemetry import batch, span
    import time
    with TestClient(app) as client, patch('price.resolve_price', side_effect=rate):
        web, device=account(client)
        raw=uuid4().hex
        body=dict(request_id=uuid4().hex,platform='copilot',kind='prompt_compression',decision='accepted_manual',tokens=1000,proposed=557,session=hashlib.sha256(raw.encode()).hexdigest())
        response=client.post('/api/hooks/local-decision',headers=device,json=body)
        response.raise_for_status(); key=response.json()['id']
        payload=span('chat model', sid=uuid4().hex[:16], **{'gen_ai.request.model':'test-model','gen_ai.conversation.id':raw,'gen_ai.usage.input_tokens':557,'gen_ai.usage.output_tokens':100})
        payload['startTimeUnixNano']=str(int(time.time()*1e9)); payload['endTimeUnixNano']=str(int(time.time()*1e9)+1000000)
        response=client.post('/v1/traces',headers=device,json=batch(payload));response.raise_for_status()
        with engine.connect() as c:
            row=c.execute(select(findings).where(findings.c.id==key)).mappings().one()
            assert row['comparison']['potential_usd_saved']==pytest.approx(.000886)
        assert client.get('/api/dashboard',headers=web).json()['optimization_performance']['estimated_savings'] is not None
