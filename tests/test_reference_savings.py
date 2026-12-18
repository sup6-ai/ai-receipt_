"""Test the deployed reference-estimate policy using the shipped price catalogue."""
from datetime import datetime, timezone
from pathlib import Path
import hashlib
import sys
from uuid import uuid4
from unittest.mock import patch
import pytest
from sqlalchemy import select, update, insert
from fastapi.testclient import TestClient
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
from main import app
from store import engine, findings, events
from test_savings_flow import account
from backfill_prices import recover_comparison, backfill_reviews

AT = datetime(2026, 12, 17, tzinfo=timezone.utc).timestamp()


def test_benchmark_legacy_recovery_and_upgrade(monkeypatch):
    monkeypatch.setenv('SAVINGS_REFERENCE_ESTIMATES','1')
    with TestClient(app) as client, patch('price.get_platform_prices', return_value={}), patch('price.get_model_prices', return_value=None):
        web, device = account(client)
        sid = hashlib.sha256(uuid4().hex.encode()).hexdigest()
        def local(kind, tokens, proposed, model=None, expected_output=None):
            body = dict(request_id=uuid4().hex, platform='copilot', kind=kind, decision='accepted_manual',
                        tokens=tokens, proposed=proposed, model=model, session=sid, expected_output=expected_output)
            with patch('function.ts', return_value=AT):
                # LocalDecision has no dependence on wall-clock provider tokens.
                response=client.post('/api/hooks/local-decision',headers=device,json=body)
            response.raise_for_status()
            return response.json()['id']
        key = local('prompt_compression', 1000, 557)
        reuse = local('exact_response_cache', 100, 0, 'hawk-goshawk', 200)
        repo = local('repository_context', 100, 80)
        with engine.connect() as c:
            records={r['id']:r for r in c.execute(select(findings).where(findings.c.id.in_([key,reuse,repo]))).mappings()}
        first=records[key]['comparison']
        assert first['estimate_quality']=='reference_benchmark'
        assert first['potential_usd_saved']>0
        assert first['potential_input_tokens_saved']==443
        assert first['before']['model'] is None
        assert first['price_references'][0]['source']
        assert 'Not provider billing' in first['basis']
        assert records[reuse]['comparison']['before']['model']=='hawk-goshawk'
        assert records[reuse]['comparison']['before']['output']==200
        assert records[reuse]['comparison']['potential_usd_saved']>0
        assert records[repo]['comparison'].get('potential_usd_saved') is None
        result=client.get('/api/dashboard',headers=web).json()
        history={r['id']:r for r in result['optimisation_history']}
        assert history[key]['comparison']['potential_cost_saved']>0
        assert history[reuse]['comparison']['potential_cost_saved']>0
        assert result['optimization_performance']['estimated_savings']>0
        # Recover an old review which had neither platform nor model.
        with engine.begin() as c:
            old=dict(first)
            old['potential_usd_saved']=None; old.pop('estimate_quality'); old.pop('platform')
            c.execute(update(findings).where(findings.c.id==key).values(comparison=old))
            # A prompt event gives the platform but not the actual model.
            c.execute(insert(events).values(id=uuid4().hex,org_id=records[key]['org_id'],user_id=records[key]['user_id'],at=AT,
                      source='copilot-hook',kind='prompt',session=sid,model=None,details={},failed=False,dept='x',team='x',member='x'))
        assert backfill_reviews()[1] >= 1
        with engine.connect() as c:
            row=c.execute(select(findings).where(findings.c.id==key)).mappings().one()
            assert row['comparison']['platform']=='copilot'
            assert row['comparison']['potential_usd_saved']>0
        # Once an unambiguous actual model appears, upgrade the benchmark.
        with engine.begin() as c:
            c.execute(insert(events).values(id=uuid4().hex,org_id=records[key]['org_id'],user_id=records[key]['user_id'],at=AT,
                      source='copilot-otel',kind='inference',session=sid,model='mai-code-2',details={},failed=False,dept='x',team='x',member='x'))
        assert backfill_reviews()[1]>=1
        with engine.connect() as c:
            row=c.execute(select(findings).where(findings.c.id==key)).mappings().one()
            assert row['comparison']['estimate_quality']=='model_reference'
            assert row['comparison']['before']['model']=='mai-code-2'
            assert row['comparison']['potential_usd_saved']==pytest.approx(443*0.5/1e6)
            assert recover_comparison(c,row) is None
            # Reference pricing never changes usage receipt charges.
            assert c.execute(select(events.c.estimated_usd).where(events.c.user_id==row['user_id'],events.c.kind=='inference')).scalar_one() is None
        assert backfill_reviews()[1]==0


def test_benchmark_never_invents_platform_or_missing_measurements(monkeypatch):
    monkeypatch.setenv('SAVINGS_REFERENCE_ESTIMATES','1')
    with TestClient(app) as client, patch('price.get_platform_prices',return_value={}), patch('price.get_model_prices',return_value=None):
        web,device=account(client)
        body=dict(request_id=uuid4().hex,kind='prompt_compression',platform='unknown-platform',decision='accepted_manual',tokens=500,proposed=200)
        res=client.post('/api/hooks/local-decision',headers=device,json=body);res.raise_for_status()
        rowid=res.json()['id']
        with engine.connect() as c:
            row=c.execute(select(findings).where(findings.c.id==rowid)).mappings().one()
            assert row['comparison']['potential_usd_saved'] is None
            assert recover_comparison(c,dict(row,kind='model_switch')) is None
            assert recover_comparison(c,dict(row,kind='exact_repetition',comparison=None)) is None


def test_approval_and_existing_reference_worker_automatically_price_late_catalogue(monkeypatch):
    """Real API/SQLite, with deterministic external catalogue responses.
    No backfill CLI or additional telemetry needed for a blocked request."""
    from reference_data import worker
    from threading import Event
    from sqlalchemy import insert
    monkeypatch.setenv('SAVINGS_REFERENCE_ESTIMATES', '0')
    catalogue = {}
    def lookup(platform, model, timestamp, input_tokens=None, *args):
        return catalogue.get(model)
    with TestClient(app) as client, patch('price.resolve_price', side_effect=lookup):
        web, device = account(client)
        # A decision made while the reference catalogue is unavailable.
        response = client.post('/api/hooks/local-decision', headers=device, json=dict(
            request_id=uuid4().hex, kind='exact_response_cache', platform='copilot',
            model='late-model', decision='accepted_block_requested', tokens=100, proposed=0,
            expected_output=200))
        response.raise_for_status(); key = response.json()['id']
        with engine.begin() as c:
            row = c.execute(select(findings).where(findings.c.id==key)).mappings().one()
            assert row['comparison']['potential_usd_saved'] is None
            offered = dict(row, id=uuid4().hex, status='offered', decision_at=None)
            c.execute(insert(findings).values(**offered))
        # Catalogue becomes available. Acceptance should recover the offer now.
        catalogue['late-model'] = dict(rates=dict(input=2, output=8), kind='platform_reference', source='fixture', snapshot='2026-12-17', model='late-model')
        result=client.post('/api/review/decision',headers=web,json=dict(ids=[offered['id']],decision='accepted_manual'))
        result.raise_for_status()
        assert result.json()['updated']==1
        with engine.connect() as c:
            assert c.execute(select(findings.c.comparison).where(findings.c.id==offered['id'])).scalar_one()['potential_usd_saved']==pytest.approx(.0018)
        # Run one real cycle of the existing background worker, without network.
        stop=Event()
        def stop_after_cycle(seconds):
            stop.set()
            return True
        with patch('reference_data.refresh'), patch('reference_data.refresh_model_prices'), patch('reference_data.refresh_platform_prices'), patch.object(stop,'wait',side_effect=stop_after_cycle):
            worker(stop)
        with engine.connect() as c:
            comp=c.execute(select(findings.c.comparison).where(findings.c.id==key)).scalar_one()
            assert comp['potential_usd_saved']==pytest.approx(.0018)
            assert comp['price_references'][0]['rates_usd_per_million']==dict(input=2,output=8)
        result=client.get('/api/dashboard',headers=web).json()
        history={r['id']:r for r in result['optimisation_history']}
        assert history[key]['comparison']['potential_cost_saved'] is not None
        assert result['confirmed_savings']['status']=='not_verified'


def test_pricing_failure_does_not_block_decision(monkeypatch):
    monkeypatch.setenv('SAVINGS_REFERENCE_ESTIMATES','1')
    with TestClient(app) as client, patch('backfill_prices.recover_comparison',side_effect=RuntimeError('pricing offline')):
        web,device=account(client)
        response=client.post('/api/hooks/local-decision',headers=device,json=dict(request_id=uuid4().hex,
            platform='copilot', kind='prompt_compression', decision='accepted_manual',tokens=1000,proposed=557))
        response.raise_for_status()
        key=response.json()['id']
        with engine.connect() as c:
            row=c.execute(select(findings).where(findings.c.id==key)).mappings().one()
            assert row['status']=='accepted_manual'
            assert row['comparison']['potential_input_tokens_saved']==443
