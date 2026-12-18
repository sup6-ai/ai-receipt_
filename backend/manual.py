# Module-level docstring declaring that manual review routes only evaluate user-submitted comparisons and never issue model inference requests or mutate prompts automatically.
# Why this module exists: Provides explicit user-initiated prompt review, receipt comparison, and manual decision endpoints on top of deterministic analysis, pricing, and approved-answer lookup helpers.
"""User-initiated comparisons. No inference requests or automatic edits."""

# Import `secrets` to generate cryptographically random 64-hex-char session identifiers for manual review analysis records.
import secrets
# Import `Literal` to enforce explicit `True` consent/confirmation flags in strict request schemas.
from typing import Literal
# Import FastAPI `Depends` and `HTTPException` for authenticated route dependencies and HTTP error responses.
from fastapi import Depends, HTTPException
# Import Pydantic `Field` to constrain string lengths, regex patterns, and defaults on review payloads.
from pydantic import Field
# Import SQLAlchemy `select` and `func` to query personal inference receipts and count matching tool telemetry events.
from sqlalchemy import select, func
# Import deterministic `fingerprint` (SHA-256 prompt hash) and `token_estimate` (heuristic token count) without invoking external models.
from analysis_rules import fingerprint, token_estimate
# Import `number` and `convert` to translate USD cost figures into the organisation's preferred display currency.
from currency import number, convert
# Import `Lookup` and `lookup_answer` to check for approved reusable answers when matching consent and context are supplied.
from execution import Lookup, lookup_answer
# Import core request models, auth dependencies, analysis/decision orchestration, and singleton NLP/routing helpers from `function`.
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
# Import `resolve_price` to look up per-token model pricing for original and revised prompt cost estimates.
from price import resolve_price
# Import `safe_routing_text` to reject prompts or revisions containing sensitive secret patterns before review analysis.
from privacy import safe_routing_text
# Import the `events` table, database `engine`, and current-timestamp helper `ts` from `store`.
from store import events, engine, ts


# Why we need it: Validates user-initiated manual prompt review requests with strict field limits, safe identifier patterns, and mandatory explicit consent.
# What it does: Defines the Pydantic request schema for `POST /api/review` inheriting `Strict` (`extra="forbid"`).
class Review(Strict):
    # Prompt text to evaluate, bounded between 1 and 12,000 characters.
    prompt: str = Field(min_length=1, max_length=12000)
    # Target platform identifier restricted to lowercase alphanumeric, underscore, and hyphen characters.
    platform: str = Field(pattern=r"^[a-z0-9_-]{1,60}$")
    # Primary model identifier being evaluated by the user.
    model: str = Field(min_length=1, max_length=180)
    # Optional alternative model identifier for side-by-side price estimation.
    alternative: str = Field(default="", max_length=180)
    # Optional user-supplied prompt revision to compare against the original prompt instead of running automatic compression proposals.
    revision: str = Field(default="", max_length=12000)
    # Optional safe context key used to scope approved team-answer lookups.
    context: str = Field(default="", max_length=120, pattern=r"^[a-zA-Z0-9._/-]*$")
    # Explicit affirmative consent required (`True` only) before running any review analysis.
    consent: Literal[True]
    # Opt-in flag enabling prompt matching / approved-answer lookup during the review.
    matching: bool = False
    # Opt-in flag enabling routing evaluation on the submitted prompt text.
    routing: bool = False
    # Opt-in flag enabling deterministic compression proposals when no manual revision is provided.
    compression: bool = False


# Why we need it: Validates receipt-pair comparison requests so users only compare two distinct receipt IDs after confirming they belong to the same task.
# What it does: Defines the Pydantic request schema for `POST /api/review/receipts` inheriting `Strict`.
class Comparison(Strict):
    # Event ID of the earlier ("before") completed inference receipt.
    before: str = Field(min_length=1, max_length=150)
    # Event ID of the later ("after") completed inference receipt.
    after: str = Field(min_length=1, max_length=150)
    # Explicit confirmation (`True` only) that both receipts represent the same underlying task.
    same_task: Literal[True]


# Why we need it: Users need a fair, side-by-side comparison of token usage, converted cost, carbon emissions, and tool calls between two personal inference receipts.
# What it does: Loads two completed personal inference events in chronological order, computes per-receipt metrics and deltas, and returns both snapshots with the display currency.
def compare_receipts(u, d):
    # Reject comparisons where the user selected the exact same receipt ID twice.
    if d.before == d.after:
        # Return HTTP 422 because two distinct receipts are required for a meaningful diff.
        raise HTTPException(422, "Choose two different receipts")
    # Open a read-only database connection to fetch both receipts, tool event counts, and org currency settings.
    with engine.connect() as c:
        # Scope all queries strictly to the caller's organisation and personal user ID.
        own = [events.c.org_id == u["org_id"], events.c.user_id == u["id"]]
        # Fetch both requested successful inference events and index them by event ID.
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
        # Ensure both receipt IDs were found, belong to the user, and represent completed inference calls.
        if len(rows) != 2:
            # Return HTTP 404 when either receipt is missing, failed, or owned by someone else.
            raise HTTPException(404, "Two personal completed receipts are required")
        # Enforce chronological ordering so `before` occurred no later than `after`.
        if rows[d.before]["at"] > rows[d.after]["at"]:
            # Return HTTP 422 if the user selected the newer receipt as `before`.
            raise HTTPException(422, "Select the earlier call first")
        # Load the caller's organisation settings (preferred display currency and FX rate) for cost conversion.
        conf = settings(c, u)

        # Why we need it: Both the `before` and `after` receipts require identical token, cost, carbon, and trace-scoped tool-count normalization.
        # What it does: Extracts metrics from a single event mapping `r`, counting associated `telemetry_tool` events if `r["trace"]` is present.
        def measures(r):
            # Unpack recorded input and output token counts from the event row.
            a, b = r["input_tokens"], r["output_tokens"]
            # Default `tool_events` to `None` when the inference receipt has no trace ID to correlate tool telemetry.
            tools = None
            # When the receipt carries a trace identifier, count personal `telemetry_tool` events sharing that trace and source.
            if r["trace"]:
                # Query the total number of matching tool telemetry events in the same trace and platform source.
                tools = c.execute(
                    select(func.count()).where(
                        *own,
                        events.c.kind == "telemetry_tool",
                        events.c.trace == r["trace"],
                        events.c.source == r["source"],
                    )
                ).scalar_one()
            # Return the normalized metric dictionary for this receipt.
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

        # Compute normalized metric dictionaries for the `before` and `after` receipts.
        before, after = measures(rows[d.before]), measures(rows[d.after])
        # Suppress `tool_events` if both receipts share the exact same trace ID, because trace-level tool counts cannot be attributed separately to each call.
        if rows[d.before]["trace"] == rows[d.after]["trace"]:
            # Clear both tool counts to `None` so shared-trace tool totals are not double-counted or misattributed.
            before["tool_events"] = after["tool_events"] = None
        # Return both receipt metric snapshots, per-metric `before - after` differences, and the display currency code.
        return dict(
            before=before,
            after=after,
            difference={
                k: before[k] - after[k] if None not in (before[k], after[k]) else None
                for k in before
            },
            currency=conf["preferred_currency"],
        )


# Why we need it: Exposes the manual review, receipt comparison, and manual decision endpoints on the FastAPI application without coupling them directly to `function.py`.
# What it does: Registers `/api/review/receipts`, `/api/review/decision`, and `/api/review` POST routes on `app`.
def install(app):
    # Why we need it: Allows authenticated browser users to compare two of their own completed inference receipts.
    # What it does: Validates the `Comparison` payload via FastAPI and delegates to `compare_receipts(u, d)`.
    @app.post("/api/review/receipts")
    def receipts(d: Comparison, u=Depends(web_user)):
        # Delegate comparison logic and metric calculation to `compare_receipts`.
        return compare_receipts(u, d)

    # Why we need it: Browser manual-review users should only record explicit manual acceptance or rejection decisions, not automated execution statuses.
    # What it does: Restricts `d.decision` to `"accepted_manual"` or `"rejected"` and delegates persistence to `decide(d, u)`.
    @app.post("/api/review/decision")
    def decision(d: Decision, u=Depends(web_user)):
        # Reject any decision value outside the manual accept/decline pair.
        if d.decision not in ("accepted_manual", "rejected"):
            # Return HTTP 422 so automated/proxy decision states cannot be submitted through the manual review route.
            raise HTTPException(422, "Choose accept or decline")
        # Persist the decision against the user's offered findings via `decide`.
        return decide(d, u)

    # Why we need it: Gives users an interactive sandbox to evaluate prompt compression, model pricing, routing readiness, and approved team answers before running inference.
    # What it does: Sanitizes inputs, optionally proposes compression, runs `analyse`, estimates model input costs, optionally looks up an approved answer, and returns the combined review report.
    @app.post("/api/review")
    def review(d: Review, u=Depends(web_user)):
        # Validate that prompt/revision texts contain no detected secrets and that model identifiers match safe label syntax.
        if (
            not safe_routing_text(d.prompt)
            or (d.revision and not safe_routing_text(d.revision))
            or not label(d.model)
            or (d.alternative and not label(d.alternative))
        ):
            # Return HTTP 422 if sensitive content or invalid model labels are detected.
            raise HTTPException(
                422, "Check the model identifiers and remove sensitive content"
            )
        # Compute a deterministic SHA-256 fingerprint of the original prompt for matching and analysis tracking.
        fp = fingerprint(d.prompt)
        # Run deterministic compression only when compression is requested and the user has not supplied a manual revision.
        result = (
            compressor.compress(d.prompt) if d.compression and not d.revision else {}
        )
        # Choose the effective candidate text in priority order: user revision, compressor proposal, or original prompt.
        candidate = d.revision or result.get("proposal") or d.prompt
        # Estimate the token count of the original prompt.
        n = token_estimate(d.prompt)
        # Estimate the token count of the candidate (revised or compressed) prompt.
        m = token_estimate(candidate)
        # Deduplicate non-empty primary and alternative model IDs while preserving order.
        models = list(dict.fromkeys(filter(None, [d.model, d.alternative])))
        # Open a database connection to load organisation settings, currency preferences, and policy config for this platform/token size.
        with engine.connect() as c:
            # Fetch merged org preferences, central routing policy, FX rate, and platform rates.
            conf = settings(c, u, d.platform, n)
        # Determine whether org routing is enabled and a routing policy exists for the target platform.
        policy = conf.get("routing_enabled") and d.platform in conf.get(
            "routing_policies", {}
        )
        # Construct an `Analyse` payload reflecting the manual review consent flags and token counts without client embeddings.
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
        # Run the central `analyse` pipeline to generate recommendations and findings for the review session.
        report = analyse(meta, u)

        # Why we need it: Cost comparison across primary/alternative models and original/revised token counts reuses the exact same rate lookup and currency conversion.
        # What it does: Resolves the per-1M input rate for `model` and converts the estimated input cost for `count` tokens into the org's preferred currency.
        def estimate(model, count):
            # Look up the effective input pricing rate for the given platform, model, timestamp, and token count without triggering background refreshes.
            rate = resolve_price(d.platform, model, ts(), count, False)
            # Return `None` when no reference rate is available for this model/platform combination.
            if not rate:
                return None
            # Scale the per-million-token USD input rate by `count`, convert to `preferred_currency`, and cast to a JSON-safe float.
            return number(
                convert(
                    count * rate["rates"]["input"] / 1e6,
                    "USD",
                    conf["preferred_currency"],
                    conf["fx"],
                )
            )

        # Compute original and revised input cost estimates for every requested model in `models`.
        costs = [
            dict(model=model, original=estimate(model, n), revised=estimate(model, m))
            for model in models
        ]
        # Default `answer` to `None` when matching or context is omitted.
        answer = None
        # When matching consent and a context key are provided, check for an approved team answer and record a manual-review preview event on hit.
        if d.matching and d.context:
            # Query `lookup_answer` with explicit consent and extract the answer string if a valid publication matches.
            answer = lookup_answer(
                Lookup(fingerprint=fp, context=d.context, consent=True), u,
                record_hit=True, source="manual-review"
            ).get("answer")
        # Return the complete review summary including analysis report, token counts, proposed text, compression status, cost estimates, optional answer, and readiness flags.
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
