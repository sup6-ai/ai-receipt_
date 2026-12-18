"""Team publications, provider receipts and separate billing reconciliation."""

import hashlib, json
from decimal import Decimal
from fastapi import Depends, HTTPException, Request
from pydantic import Field, field_validator
from sqlalchemy import select, update, delete, insert, func
from sqlalchemy.exc import IntegrityError
from function import Strict, device, web_user, add_event, read_preferences
from store import engine, orgs, answers, events, findings, reconciled, ts
from security import prompt_match_digest
from privacy import safe_routing_text
from price import estimate_usage_cost
from currency import number, convert
from rbac import require


class Lookup(Strict):
    fingerprint: str = Field(pattern="^[a-f0-9]{64}$")
    context: str = Field(pattern=r"^[a-zA-Z0-9._/-]{1,120}$")
    consent: bool

    @field_validator("context")
    @classmethod
    def public_context(cls, value):
        if value == "private-native-answer":
            raise ValueError("Reserved context")
        return value


class PrivateLookup(Strict):
    fingerprint: str = Field(pattern="^[a-f0-9]{64}$")


class PrivatePublication(PrivateLookup):
    answer: str = Field(min_length=1, max_length=100000)


def private_key(u, d):
    return prompt_match_digest(json.dumps(["private-native-answer", u["org_id"], u["id"]], separators=(",", ":")), d.fingerprint)


class DevicePublication(Lookup):
    answer: str = Field(min_length=1, max_length=16000)
    lifetime_hours: int = Field(ge=1, le=720)


class Publication(Lookup):
    department: str = Field(min_length=1, max_length=120)
    team: str = Field(min_length=1, max_length=120)
    answer: str = Field(min_length=1, max_length=16000)
    lifetime_hours: int = Field(ge=1, le=720)


def key(u, d, dept, team):
    namespace = json.dumps(
        ["team-answer", u["org_id"], dept, team, d.context], separators=(",", ":")
    )
    return prompt_match_digest(namespace, d.fingerprint)


def enabled(c, u):
    conf = c.execute(
        select(orgs.c.config).where(orgs.c.id == u["org_id"]).with_for_update()
    ).scalar_one()
    return read_preferences(conf)["cross_user_repetition"]


class Receipt(Strict):
    request_id: str = Field(min_length=1, max_length=200)
    platform: str = Field(pattern=r"^[a-z0-9_-]{1,60}$")
    model: str = Field(min_length=1, max_length=180)
    input_tokens: int = Field(ge=0, strict=True, le=100000000)
    output_tokens: int = Field(ge=0, strict=True, le=100000000)
    cached_tokens: int | None = Field(default=None, ge=0, strict=True)
    cache_write: int | None = Field(default=None, ge=0, strict=True)
    finding_id: str | None = Field(default=None, max_length=36)


def receipt_id(org, platform, request_id):
    return (
        "sdk-"
        + hashlib.sha256(json.dumps([org, platform, request_id]).encode()).hexdigest()
    )


def estimate_receipt_delta(row, finding, actual_cost):
    """Counterfactual at the same request date, never an invoice difference."""
    import math
    if actual_cost is None:
        return None
    comp = finding.get('comparison') or {}
    if finding['kind'] == 'model_switch':
        original = (comp.get('before') or {}).get('model')
        if not original:
            return None
        baseline = estimate_usage_cost(dict(row, model=original, details={}), False)
    elif finding['kind'] == 'prompt_compression':
        delta = comp.get('potential_input_tokens_saved')
        if not isinstance(delta, (int, float)) or not math.isfinite(delta) or delta <= 0 or row.get('input_tokens') is None:
            return None
        # Same output and cache usage; only the estimated prompt delta changes.
        baseline = estimate_usage_cost(dict(row, input_tokens=row['input_tokens'] + delta, details={}), False)
    else:
        return None
    return baseline - actual_cost if baseline is not None else None


def record(u, d):
    require(u, "optimisation.use")
    if (d.cached_tokens or 0) + (d.cache_write or 0) > d.input_tokens:
        raise HTTPException(422, "Inconsistent cache usage")
    eid = receipt_id(u["org_id"], d.platform, d.request_id)
    now = ts()
    row = dict(
        id=eid,
        source=d.platform,
        at=now,
        kind="inference",
        model=d.model,
        input_tokens=d.input_tokens,
        output_tokens=d.output_tokens,
        cached_tokens=d.cached_tokens,
        cache_write=d.cache_write,
        details={"sdk": True},
    )
    from environment import proxy

    energy, kg = proxy(row)
    row.update(energy_kwh=energy, co2_g=kg * 1000 if kg is not None else None)
    row["estimated_usd"] = estimate_usage_cost(row, False)
    try:
        with engine.begin() as c:
            existing = c.execute(select(events).where(
                events.c.id == eid, events.c.org_id == u["org_id"]
            )).mappings().first()
            if existing:
                fields = ("model", "input_tokens", "output_tokens", "cached_tokens", "cache_write")
                if (existing["user_id"] != u["id"] or any(existing[k] != row[k] for k in fields)
                        or existing["details"].get("finding") != d.finding_id):
                    raise HTTPException(409, "Conflicting provider receipt")
                return {"id": eid, "duplicate": True}
            if d.finding_id:
                cond = (
                    (findings.c.id == d.finding_id)
                    & (findings.c.org_id == u["org_id"])
                    & (findings.c.user_id == u["id"])
                    & findings.c.status.in_(("offered", "accepted_manual"))
                    & (findings.c.kind.in_(["model_switch", "prompt_compression"]))
                )
                f = (
                    c.execute(select(findings).where(cond).with_for_update())
                    .mappings()
                    .first()
                )
                if (
                    not f
                    or f["comparison"]["after"]["model"] != d.model
                    or f["comparison"].get("platform") != d.platform
                ):
                    raise HTTPException(
                        409, "Recommendation is unavailable or does not match execution"
                    )
                original = f["comparison"]["before"]["model"]
                row["details"].update(finding=d.finding_id, baseline_model=original)
                comparison = dict(f['comparison'], execution_basis='sdk_provider_receipt')
                delta = estimate_receipt_delta(row, f, row['estimated_usd'])
                if delta is not None:
                    row['details']['estimate_delta_usd'] = delta
                    comparison['execution_estimated_usd'] = delta
                if (
                    c.execute(
                        update(findings)
                        .where(cond)
                        .values(status="accepted_executed", decision_at=now, comparison=comparison)
                    ).rowcount
                    != 1
                ):
                    raise HTTPException(409, "Recommendation already recorded")
            add_event(c, u, **row)
    except IntegrityError:
        raise HTTPException(409, "Duplicate provider receipt")
    return {"id": eid, "estimated_usd": row["estimated_usd"]}


def savings(c, filters, conf, execution_filters=None):
    from sqlalchemy import Numeric, cast
    from applied_savings import totals

    # A reconciled receipt replaces its estimate. It must not hide other
    # unreconciled executed requests or count the same receipt twice.
    joined = events.outerjoin(reconciled, reconciled.c.event_id == events.c.id)
    verified = cast(reconciled.c.baseline_usd, Numeric(30, 12)) - cast(reconciled.c.charged_usd, Numeric(30, 12))
    value, count = c.execute(select(func.sum(verified), func.count(reconciled.c.event_id))
        .select_from(joined).where(filters, reconciled.c.event_id.is_not(None))).one()
    delta = events.c.details['estimate_delta_usd'].as_float()
    estimate, n = c.execute(select(func.sum(delta), func.count(delta))
        .select_from(joined).where(filters, events.c.id.like('sdk-%'), reconciled.c.event_id.is_(None))).one()
    sdk_count = c.execute(select(func.count()).select_from(joined).where(filters, events.c.id.like('sdk-%'),
        events.c.details['finding'].as_string().is_not(None), reconciled.c.event_id.is_(None))).scalar() or 0
    native = totals(c, execution_filters) if execution_filters is not None else dict(usd=None, priced=0, executions=0, reference_executions=0)
    def reviewed_delta(field):
        v = events.c.details[field].as_float()
        return c.execute(select(func.sum(v)).select_from(events.join(reconciled, reconciled.c.event_id == events.c.id)).where(filters)).scalar()
    amounts = [Decimal(str(v)) for v in (value, estimate, native['usd']) if v is not None]
    amount = sum(amounts, Decimal(0)) if amounts else None
    currency = conf['preferred_currency']
    estimates = n + native['priced']
    status = ('mixed_execution_and_reviewed' if count and estimates else
              'verified' if count else 'execution_backed_estimate' if estimates else 'not_verified')
    return dict(status=status, tokens=reviewed_delta('reviewed_token_delta'),
        usd=number(amount), amount=number(convert(amount, 'USD', currency, conf['fx'])), currency=currency,
        executions=count+sdk_count+native['executions'], priced_executions=count+estimates,
        reference_executions=native['reference_executions'], verified_usd=number(value),
        estimated_usd=number(sum((Decimal(str(v)) for v in (estimate,native['usd']) if v is not None),Decimal(0))) if estimates else None,
        co2_g=reviewed_delta('reviewed_carbon_delta_g'))


def clear_publications(c, org, aid=None, *, private=False):
    import function

    where = [answers.c.org_id == org]
    if aid is not None:
        where.append(answers.c.id == aid)
    if private:
        where.append(answers.c.context == "private-native-answer")
    else:
        where.append(answers.c.context != "private-native-answer")
    redis = function.redis_client
    if redis is not None:
        for key_id, expiry in c.execute(
            select(answers.c.id, answers.c.expires).where(*where)
        ):
            name = f"ar:approved:{key_id}:{expiry}"
            try:
                redis.delete(name, name + ":seen", f"ar:approved-current:{key_id}")
            except Exception:
                break
    c.execute(delete(answers).where(*where))


def install(app):
    from semantic_reuse import install as install_semantic_reuse
    install_semantic_reuse(app)

    @app.post("/api/sdk/receipt")
    def receipt(d: Receipt, u=Depends(device)):
        return record(u, d)

    @app.post("/api/hooks/private/publish")
    def publish_private(d: PrivatePublication, u=Depends(device)):
        require(u, "optimisation.use")
        if not safe_routing_text(d.answer):
            raise HTTPException(422, "Sensitive or empty answer")
        from store import match_history_seconds
        aid = private_key(u, d)
        with engine.begin() as c:
            # Serialize writers for the same organisation, as for shared answers.
            c.execute(select(orgs.c.id).where(orgs.c.id == u["org_id"]).with_for_update()).scalar_one()
            clear_publications(c, u["org_id"], aid, private=True)
            c.execute(insert(answers).values(id=aid, org_id=u["org_id"], author=u["id"],
                department=u["department"], team=u["team"], context="private-native-answer",
                answer=d.answer, expires=ts()+match_history_seconds()))
        return {"id": aid}

    @app.post("/api/hooks/private/reuse")
    def reuse_private(d: PrivateLookup, u=Depends(device)):
        require(u, "optimisation.use")
        return lookup_answer(d, u, record_hit=True, source="copilot-hook", private=True)

    @app.post("/api/hooks/private/reuse/accept")
    def accept_private(d: PrivateLookup, u=Depends(device)):
        require(u, "optimisation.use")
        return lookup_answer(d, u, private=True)

    @app.post("/api/hooks/publish")
    @app.post("/api/sdk/publish")
    def publish_from_device(d: DevicePublication, u=Depends(device)):
        require(u, "optimisation.use")
        if not d.consent or not safe_routing_text(d.answer):
            raise HTTPException(422, "Explicitly approved non-sensitive answer required")
        with engine.begin() as c:
            if not enabled(c, u):
                raise HTTPException(403, "Organisation matching disabled")
            aid = key(u, d, u["department"], u["team"])
            existing = c.execute(select(answers.c.author).where(
                answers.c.id == aid, answers.c.expires > ts()
            )).scalar_one_or_none()
            if existing is not None and existing != u["id"]:
                raise HTTPException(409, "An approved answer already exists")
            clear_publications(c, u["org_id"], aid)
            c.execute(insert(answers).values(
                id=aid, org_id=u["org_id"], author=u["id"],
                department=u["department"], team=u["team"],
                context=d.context, answer=d.answer,
                expires=ts() + 3600 * d.lifetime_hours,
            ))
        return {"id": aid}

    @app.post("/api/hooks/reuse/accept")
    @app.post("/api/sdk/reuse/accept")
    def accept_reuse(d: Lookup, u=Depends(device)):
        require(u, "optimisation.use")
        # Revalidate current permissions after the developer's review.
        return lookup_answer(d, u, record_hit=False)

    @app.post("/api/team-answers")
    def publish(d: Publication, u=Depends(web_user)):
        require(u, "policy.manage")
        if not d.consent or not safe_routing_text(d.answer):
            raise HTTPException(422, "Only reviewed non-sensitive text is allowed")
        with engine.begin() as c:
            if not enabled(c, u):
                raise HTTPException(403, "Organisation matching disabled")
            aid = key(u, d, d.department, d.team)
            clear_publications(c, u["org_id"], aid)
            c.execute(
                insert(answers).values(
                    id=aid,
                    org_id=u["org_id"],
                    author=u["id"],
                    department=d.department,
                    team=d.team,
                    context=d.context,
                    answer=d.answer,
                    expires=ts() + 3600 * d.lifetime_hours,
                )
            )
        return {"id": aid}

    @app.get("/api/team-answers")
    def publications(u=Depends(web_user)):
        require(u, "policy.manage")
        with engine.connect() as c:
            q = select(
                answers.c.id,
                answers.c.department,
                answers.c.team,
                answers.c.context,
                answers.c.expires,
            ).where(answers.c.org_id == u["org_id"], answers.c.expires > ts(), answers.c.context != "private-native-answer")
            return [dict(x) for x in c.execute(q).mappings()]

    @app.delete("/api/team-answers/{aid}")
    def revoke(aid: str, u=Depends(web_user)):
        require(u, "policy.manage")
        with engine.begin() as c:
            clear_publications(c, u["org_id"], aid)
        return {"ok": True}

    @app.post("/api/hooks/reuse")
    @app.post("/api/sdk/reuse")
    def reuse(d: Lookup, req: Request, u=Depends(device)):
        require(u, "optimisation.use")
        return lookup_answer(d, u, record_hit=True, source="copilot-hook" if req.url.path.startswith("/api/hooks/") else "sdk")


def lookup_answer(d, u, record_hit=False, source="sdk", private=False):
    import function

    with engine.begin() as c:
        if not private and (not d.consent or not enabled(c, u)):
            return {"hit": False}
        aid = private_key(u, d) if private else key(u, d, u["department"], u["team"])
        redis = function.redis_client
        pointer = f"ar:approved-current:{aid}"
        candidate = None
        if redis is not None:
            try:
                raw = redis.get(pointer)
                if raw:
                    candidate = json.loads(raw)
            except Exception:
                pass
        # Even a Redis hit needs current authorization and expiry validation.
        # No answer is released until the authoritative publication is checked.
        rules = [
            answers.c.org_id == u["org_id"],
            answers.c.department == u["department"],
            answers.c.team == u["team"],
            answers.c.id == aid,
            answers.c.expires > ts(),
        ]
        if private:
            rules += [answers.c.author == u["id"], answers.c.context == "private-native-answer"]
        expires = c.execute(
            select(answers.c.expires).where(*rules)
        ).scalar_one_or_none()
        if expires is None:
            return {"hit": False}
        cache_key = f"ar:approved:{aid}:{expires}"
        cached = None
        if isinstance(candidate, dict) and candidate.get("expires") == expires:
            answer = candidate.get("answer")
            if isinstance(answer, str) and answer.strip():
                cached = answer
        if cached is None:
            cached = c.execute(
                select(answers.c.answer).where(*rules)
            ).scalar_one_or_none()
            if not cached:
                return {"hit": False}
            if redis is not None and record_hit:
                try:
                    # A second preview promotes a repeated approved answer.
                    ttl = max(1, int(expires - ts()))
                    if not redis.set(cache_key + ":seen", "1", nx=True, ex=ttl):
                        redis.setex(pointer, ttl, json.dumps({"expires": expires, "answer": cached}))
                except Exception:
                    pass
        if record_hit:
            add_event(c, u, source=source, kind="private_answer_preview" if private else "team_answer_preview", details={})
        return {"hit": True, "answer": cached}
