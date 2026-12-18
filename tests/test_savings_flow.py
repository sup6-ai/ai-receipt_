"""Exercise the device and web API using real authentication and SQL."""
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from fastapi.testclient import TestClient
from main import app
from store import engine, findings
from sqlalchemy import select, update
from backfill_prices import backfill_reviews
from datetime import datetime, timezone
from unittest.mock import patch


def account(client):
    name = uuid4().hex
    credentials = dict(email=name+"@example.test", password=uuid4().hex)
    def headers(response):
        response.raise_for_status()
        return {"Authorization": "Bearer " + response.json()["token"]}
    web = headers(client.post("/api/register", json=dict(credentials, name="Owner", organisation=name)))
    device = headers(client.post("/api/login", json=dict(credentials, kind="device", label="Laptop")))
    return web, device


def test_retry_and_isolation():
    with TestClient(app) as client:
        web, device = account(client)
        other_web, other_device = account(client)
        path = "/api/hooks/local-decision"
        body = dict(request_id=uuid4().hex, kind="exact_response_cache", platform="copilot",
                    model="mai-code-2-flash", decision="accepted_block_requested", tokens=100, proposed=0)
        def submit(_):
            return client.post(path, headers=device, json=body)
        assert client.post(path, headers=web, json=body).status_code == 403
        with ThreadPoolExecutor(8) as pool:
            results = list(pool.map(submit, range(16)))
        assert all(r.status_code == 200 for r in results)
        assert sum(not r.json()["duplicate"] for r in results) == 1
        assert client.post(path, headers=device, json=dict(body, tokens=1)).status_code == 409
        assert client.post(path, headers=other_device, json=dict(body, model=None)).status_code == 200
        def performance(headers):
            return client.get("/api/dashboard", headers=headers).json()["optimization_performance"]
        assert performance(other_web)["estimated_savings"] is None
        assert performance(web)["accepted_reviews"] == 1
        assert performance(web)["accepted_input_tokens"] == 100
        key = results[0].json()["id"]
        with engine.begin() as connection:
            value = connection.execute(select(findings.c.comparison).where(findings.c.id == key)).scalar_one()
            value["potential_usd_saved"] = None
            connection.execute(update(findings).where(findings.c.id == key).values(
                comparison=value, at=datetime(2026,12,10,tzinfo=timezone.utc).timestamp()))
        with patch("price.get_platform_prices", return_value={}):
            assert backfill_reviews()[1] >= 1
            assert backfill_reviews()[1] == 0
        with engine.connect() as connection:
            value = connection.execute(select(findings.c.comparison).where(findings.c.id == key)).scalar_one()
            assert value["potential_usd_saved"] == 0.000005


def test_private_cache_cannot_be_removed_as_team_publication():
    with TestClient(app) as client:
        web, device = account(client)
        data = {"fingerprint": "a"*64}
        result = client.post("/api/hooks/private/publish", headers=device, json=dict(data, answer="A private explanation."))
        result.raise_for_status()
        client.delete("/api/team-answers/" + result.json()["id"], headers=web)
        assert client.post("/api/hooks/private/reuse", headers=device, json=data).json()["hit"]


def test_open_unpriced_tokens_and_manual_model_comparison():
    from pytest import approx
    from analysis_rules import token_estimate
    with TestClient(app) as client:
        web, _ = account(client)
        other, _ = account(client)
        data = dict(prompt='Please explain the Python list comprehension syntax with an example.',
                    revision='Explain Python list comprehensions with an example.',
                    model='unknown-model', alternative='other-unknown-model', platform='custom', consent=True)
        response = client.post('/api/review', headers=web, json=data)
        response.raise_for_status()
        reviews = response.json()['report']['findings']
        comparison = next(r for r in reviews if r['mode'] == 'manual_price_comparison')
        compressed = next(r for r in reviews if r['kind'] == 'prompt_compression')
        delta = token_estimate(data['prompt']) - token_estimate(data['revision'])
        assert delta > 0
        assert comparison['comparison']['review_id'] == compressed['comparison']['review_id']
        def perf(headers):
            return client.get('/api/dashboard', headers=headers).json()['optimization_performance']
        assert perf(web)['available_input_tokens'] == delta
        assert perf(web)['available_savings'] is None
        assert perf(other)['available_input_tokens'] is None
        assert perf(web)['open_priced_reviews'] == 0
        client.post('/api/review/decision', headers=web, json={'ids':[comparison['id']], 'decision':'accepted_manual'}).raise_for_status()
        assert perf(web)['available_input_tokens'] is None
        assert perf(web)['accepted_input_tokens'] == delta
        assert perf(web)['estimated_savings'] is None
        # A priced, explicitly chosen model comparison uses the central price lookup.
        def rate(platform, model, timestamp, tokens=None, *args):
            return {'rates': {'input': 4.0 if model == 'test-expensive' else 1.0, 'output': 1.0}}
        with patch('price.resolve_price', side_effect=rate), patch('manual.resolve_price', side_effect=rate):
            response = client.post('/api/review', headers=web, json=dict(data, model='test-expensive', alternative='test-cheap'))
            response.raise_for_status()
            result = response.json()
            comparison = next(r for r in result['report']['findings'] if r['mode'] == 'manual_price_comparison')['comparison']
            expected = (4 * token_estimate(data['prompt']) - token_estimate(data['revision'])) / 1e6
            assert comparison['potential_usd_saved'] == approx(expected)
            assert perf(web)['available_reviews'] == 1
            assert perf(web)['available_input_tokens'] == delta
            assert perf(web)['available_savings'] is not None or perf(web)['currency'] == 'INR'


def test_readonly_history_includes_declines_and_avoids_unmeasured_repository_savings():
    with TestClient(app) as client:
        web, device = account(client)
        other, _ = account(client)
        path = '/api/hooks/local-decision'
        body = dict(request_id=uuid4().hex, kind='exact_response_cache', platform='copilot',
                    model='mai-code-2-flash', decision='rejected', tokens=100, proposed=0)
        response = client.post(path, headers=device, json=body)
        response.raise_for_status()
        assert client.post(path, headers=device, json=body).json()['duplicate']
        repo = dict(body, request_id=uuid4().hex, kind='repository_context', decision='accepted_manual', proposed=10)
        client.post(path, headers=device, json=repo).raise_for_status()
        result = client.get('/api/dashboard', headers=web).json()
        history = result['optimisation_history']
        assert len(history) == 2
        assert {r['status'] for r in history} == {'rejected', 'accepted_manual'}
        assert next(r for r in history if r['kind']=='exact_response_cache')['comparison']['potential_input_tokens_saved'] == 100
        assert result['optimization_performance']['accepted_input_tokens'] is None
        assert result['optimization_performance']['estimated_savings'] is None
        assert not client.get('/api/dashboard', headers=other).json()['optimisation_history']
