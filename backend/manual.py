"""User-initiated comparisons. No inference requests or automatic edits."""

import secrets
from typing import Literal
from fastapi import Depends, HTTPException
from pydantic import Field
from sqlalchemy import select, func
from analysis_rules import fingerprint, token_estimate
from currency import number, convert
from execution import Lookup, lookup_answer
from function import (
    Strict,
    Analyse,
    analyse,
    settings,
    web_user,
    compressor,
    router,
    semantic_encoder,
    similarity_threshold,
    Decision,
    decide,
    label,
)
from price import resolve_price
from privacy import safe_routing_text
from store import events, engine, ts


class Review(Strict):
    prompt: str = Field(min_length=1, max_length=12000)
    platform: str = Field(pattern=r"^[a-z0-9_-]{1,60}$")
    model: str = Field(min_length=1, max_length=180)
    alternative: str = Field(default="", max_length=180)
    revision: str = Field(default="", max_length=12000)
    context: str = Field(default="", max_length=120, pattern=r"^[a-zA-Z0-9._/-]*$")
    consent: Literal[True]
    matching: bool = False
    routing: bool = False
    compression: bool = False


class Comparison(Strict):
    before: str = Field(min_length=1, max_length=150)
    after: str = Field(min_length=1, max_length=150)
    same_task: Literal[True]


def compare_receipts(u, d):
    if d.before == d.after:
        raise HTTPException(422, "Choose two different receipts")
    with engine.connect() as c:
        own = [events.c.org_id == u["org_id"], events.c.user_id == u["id"]]
        rows = {
            r["id"]: r
            for r in c.execute(
                select(events).where(
                    *own,
                    events.c.kind == "inference",
                    events.c.failed == False,
                    events.c.id.in_([d.before, d.after]),
                )
            ).mappings()
        }
        if len(rows) != 2:
            raise HTTPException(404, "Two personal completed receipts are required")
        if rows[d.before]["at"] > rows[d.after]["at"]:
            raise HTTPException(422, "Select the earlier call first")
        conf = settings(c, u)

        def measures(r):
            a, b = r["input_tokens"], r["output_tokens"]
            tools = None
            if r["trace"]:
                tools = c.execute(
                    select(func.count()).where(
                        *own,
                        events.c.kind == "telemetry_tool",
                        events.c.trace == r["trace"],
                        events.c.source == r["source"],
                    )
                ).scalar_one()
            return dict(
                input_tokens=a,
                output_tokens=b,
                tokens=a + b if None not in (a, b) else None,
                cost=number(
                    convert(
                        r["estimated_usd"],
                        "USD",
                        conf["preferred_currency"],
                        conf["fx"],
                    )
                ),
                co2_g=r["co2_g"],
                tool_events=tools,
            )

        before, after = measures(rows[d.before]), measures(rows[d.after])
        if rows[d.before]["trace"] == rows[d.after]["trace"]:
            before["tool_events"] = after["tool_events"] = None
        return dict(
            before=before,
            after=after,
            difference={
                k: before[k] - after[k] if None not in (before[k], after[k]) else None
                for k in before
            },
            currency=conf["preferred_currency"],
        )


def install(app):
    @app.post("/api/review/receipts")
    def receipts(d: Comparison, u=Depends(web_user)):
        return compare_receipts(u, d)

    @app.post("/api/review/decision")
    def decision(d: Decision, u=Depends(web_user)):
        if d.decision not in ("accepted_manual", "rejected"):
            raise HTTPException(422, "Choose accept or decline")
        return decide(d, u)

    @app.post("/api/review")
    def review(d: Review, u=Depends(web_user)):
        if (
            not safe_routing_text(d.prompt)
            or (d.revision and not safe_routing_text(d.revision))
            or not label(d.model)
            or (d.alternative and not label(d.alternative))
        ):
            raise HTTPException(
                422, "Check the model identifiers and remove sensitive content"
            )
        fp = fingerprint(d.prompt)
        result = (
            compressor.compress(d.prompt) if d.compression and not d.revision else {}
        )
        candidate = d.revision or result.get("proposal") or d.prompt
        n = token_estimate(d.prompt)
        m = token_estimate(candidate)
        models = list(dict.fromkeys(filter(None, [d.model, d.alternative])))
        with engine.connect() as c:
            conf = settings(c, u, d.platform, n)
        policy = conf.get("routing_enabled") and d.platform in conf.get(
            "routing_policies", {}
        )
        meta = Analyse(
            hash=fp,
            embedding_kind="none",
            embedding=[],
            tokens=n,
            compressed_tokens=min(n, m),
            platform=d.platform,
            model=d.model,
            available_model_ids=models,
            routing_text=d.prompt if d.routing else None,
            routing_consent=d.routing,
            routing_context_complete=d.routing,
            matching_consent=d.matching,
            semantic_text=d.prompt if d.matching else None,
            session=secrets.token_hex(32),
        )
        report = analyse(meta, u, manual_alternative=d.alternative, manual_proposed_tokens=m)

        def estimate(model, count):
            rate = resolve_price(d.platform, model, ts(), count, False)
            if not rate:
                return None
            return number(
                convert(
                    count * rate["rates"]["input"] / 1e6,
                    "USD",
                    conf["preferred_currency"],
                    conf["fx"],
                )
            )

        costs = [
            dict(model=model, original=estimate(model, n), revised=estimate(model, m))
            for model in models
        ]
        answer = None
        if d.matching and d.context:
            answer = lookup_answer(
                Lookup(fingerprint=fp, context=d.context, consent=True), u,
                record_hit=True, source="manual-review"
            ).get("answer")
        return dict(
            report=report,
            original=n,
            revised=m,
            proposal=candidate if candidate != d.prompt else None,
            compression="manual edit" if d.revision else result.get("status", "off"),
            prices=costs,
            answer=answer,
            policy_ready=bool(policy and router.model is not None),
            semantic_ready=semantic_encoder.model is not None
            and similarity_threshold() is not None,
        )
