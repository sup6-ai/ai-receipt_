# Module-level comment: Exists to manage team/private answer publications, SDK provider receipts, and verified vs. estimated savings reconciliation.
# What it does: Defines Pydantic schemas, key derivation helpers, receipt ingestion, savings aggregation, and FastAPI reuse/publish endpoints.
"""Team publications, provider receipts and separate billing reconciliation."""

# Import hashlib for deterministic SDK receipt ID hashing and json for canonical key/cache serialization.
import hashlib, json
# Import Decimal for exact financial type compatibility (used alongside SQLAlchemy Numeric reconciliation).
from decimal import Decimal
# Import FastAPI Depends, HTTPException, and Request for dependency injection, HTTP error responses, and path inspection.
from fastapi import Depends, HTTPException, Request
# Import Pydantic Field to enforce regex patterns, length bounds, and numeric constraints on request schemas.
from pydantic import Field
# Import SQLAlchemy query builders and SQL func for select, update, delete, insert, and aggregate sums/counts.
from sqlalchemy import select, update, delete, insert, func
# Import IntegrityError to catch duplicate primary-key inserts when recording provider receipts concurrently.
from sqlalchemy.exc import IntegrityError
# Import Strict base model, auth dependencies (device, web_user), event writer, and org preference reader from function.
from function import Strict, device, web_user, add_event, read_preferences
# Import database engine, table definitions (orgs, answers, events, findings, reconciled), and timestamp helper ts from store.
from store import engine, orgs, answers, events, findings, reconciled, ts
# Import prompt_match_digest to derive keyed/scoped SHA-style digests for team and private answer cache keys.
from security import prompt_match_digest
# Import safe_routing_text to screen published answers so sensitive or empty text cannot be stored for reuse.
from privacy import safe_routing_text
# Import estimate_usage_cost to compute fallback USD cost estimates from token counts when billing reconciliation is unavailable.
from price import estimate_usage_cost
# Import number and convert helpers to format amounts and convert USD savings into the organization's preferred currency.
from currency import number, convert
# Import require to enforce RBAC permissions (such as optimisation.use and policy.manage) on endpoints.
from rbac import require


# Why we need it: Validates incoming lookup requests for team/shared cached answers before deriving keys or querying storage.
# What it does: Defines a strict Pydantic schema requiring a 64-char hex prompt fingerprint, bounded context slug, and explicit consent flag.
class Lookup(Strict):
    # Require a lowercase 64-character hexadecimal SHA-256 prompt fingerprint.
    fingerprint: str = Field(pattern="^[a-f0-9]{64}$")
    # Require a bounded context identifier (1-120 safe path/identifier characters) to scope shared answer lookups.
    context: str = Field(pattern=r"^[a-zA-Z0-9._/-]{1,120}$")
    # Require a boolean consent flag confirming user approval for cross-user matching.
    consent: bool


# Why we need it: Validates lookup/acceptance requests for a user's own private native answers without requiring team context or cross-user consent.
# What it does: Defines a strict Pydantic schema containing only the 64-char hex prompt fingerprint.
class PrivateLookup(Strict):
    # Require a lowercase 64-character hexadecimal prompt fingerprint to locate the caller's private cached answer.
    fingerprint: str = Field(pattern="^[a-f0-9]{64}$")


# Why we need it: Validates payloads when publishing a personal/private native answer from a hook.
# What it does: Extends PrivateLookup with a non-empty answer string capped at 100,000 characters.
class PrivatePublication(PrivateLookup):
    # Require a non-empty answer body up to 100,000 characters for personal cache storage.
    answer: str = Field(min_length=1, max_length=100000)


# Why we need it: Isolates private cached answers per organization and user so one user's fingerprint never collides with another's.
# What it does: Serializes a private namespace tuple and computes a prompt_match_digest against the request fingerprint.
def private_key(u, d):
    # Build a compact JSON namespace scoped to org_id and user id, then hash it with d.fingerprint via prompt_match_digest.
    return prompt_match_digest(json.dumps(["private-native-answer", u["org_id"], u["id"]], separators=(",", ":")), d.fingerprint)


# Why we need it: Validates device/hook publication payloads where department and team come from the authenticated device identity.
# What it does: Extends Lookup with a bounded answer string (1-16,000 chars) and an expiration lifetime in hours (1-720).
class DevicePublication(Lookup):
    # Require a non-empty answer string up to 16,000 characters for shared team reuse.
    answer: str = Field(min_length=1, max_length=16000)
    # Require a cache TTL between 1 hour and 720 hours (30 days).
    lifetime_hours: int = Field(ge=1, le=720)


# Why we need it: Validates web-admin publication payloads where an admin specifies the target department and team explicitly.
# What it does: Extends Lookup with department, team, answer text, and expiration lifetime in hours.
class Publication(Lookup):
    # Require a target department name between 1 and 120 characters.
    department: str = Field(min_length=1, max_length=120)
    # Require a target team name between 1 and 120 characters.
    team: str = Field(min_length=1, max_length=120)
    # Require a non-empty answer string up to 16,000 characters.
    answer: str = Field(min_length=1, max_length=16000)
    # Require a cache TTL between 1 hour and 720 hours (30 days).
    lifetime_hours: int = Field(ge=1, le=720)


# Why we need it: Scopes shared team answers by organization, department, team, and context so answers never leak across boundaries.
# What it does: Serializes the team namespace into compact JSON and returns its prompt_match_digest with the prompt fingerprint.
def key(u, d, dept, team):
    # Encode the org, department, team, and context tuple into deterministic compact JSON as the digest namespace.
    namespace = json.dumps(
        ["team-answer", u["org_id"], dept, team, d.context], separators=(",", ":")
    )
    # Combine the namespace with the prompt fingerprint to produce the storage/cache key.
    return prompt_match_digest(namespace, d.fingerprint)


# Why we need it: Checks whether cross-user repetition/matching is currently enabled for the user's organization while locking the org row.
# What it does: Fetches and row-locks the organization's config JSON, reads preferences, and returns the cross_user_repetition flag.
def enabled(c, u):
    # Query the org's config column with FOR UPDATE to serialize against concurrent org setting/toggle updates.
    conf = c.execute(
        select(orgs.c.config).where(orgs.c.id == u["org_id"]).with_for_update()
    ).scalar_one()
    # Parse normalized preferences from conf and return the boolean cross_user_repetition setting.
    return read_preferences(conf)["cross_user_repetition"]


# Why we need it: Validates SDK provider execution receipts before calculating energy/cost estimates and updating findings.
# What it does: Enforces strict types and bounds on request_id, platform, model, token counts, optional cache counts, and optional finding_id.
class Receipt(Strict):
    # Require a provider request identifier (1-200 chars) used for idempotent deduplication.
    request_id: str = Field(min_length=1, max_length=200)
    # Require a lowercase slug identifying the inference platform/provider (1-60 chars).
    platform: str = Field(pattern=r"^[a-z0-9_-]{1,60}$")
    # Require the executed model identifier (1-180 chars).
    model: str = Field(min_length=1, max_length=180)
    # Require a strict non-negative integer input token count capped at 100,000,000.
    input_tokens: int = Field(ge=0, strict=True, le=100000000)
    # Require a strict non-negative integer output token count capped at 100,000,000.
    output_tokens: int = Field(ge=0, strict=True, le=100000000)
    # Allow an optional strict non-negative count of cache-read tokens.
    cached_tokens: int | None = Field(default=None, ge=0, strict=True)
    # Allow an optional strict non-negative count of cache-write tokens.
    cache_write: int | None = Field(default=None, ge=0, strict=True)
    # Allow an optional UUID/string (max 36 chars) linking this execution to an offered recommendation finding.
    finding_id: str | None = Field(default=None, max_length=36)


# Why we need it: Generates deterministic, collision-resistant event IDs for SDK receipts so duplicate submissions can be detected.
# What it does: Hashes `[org, platform, request_id]` with SHA-256 and prefixes the hex digest with `"sdk-"`.
def receipt_id(org, platform, request_id):
    # Serialize the tuple to JSON, compute its SHA-256 hex digest, and prepend "sdk-" to mark SDK-backed events.
    return (
        "sdk-"
        + hashlib.sha256(json.dumps([org, platform, request_id]).encode()).hexdigest()
    )


# Why we need it: Persists provider execution telemetry from SDKs, ties executions to accepted recommendations, and prevents duplicate accounting.
# What it does: Validates cache token sums, estimates energy/CO2/USD, deduplicates receipts, transitions matching findings to accepted_executed, and inserts the event.
def record(u, d):
    # Reject receipts whose cached plus cache-write tokens exceed total input tokens.
    if (d.cached_tokens or 0) + (d.cache_write or 0) > d.input_tokens:
        # Return HTTP 422 Unprocessable Entity for physically inconsistent token breakdowns.
        raise HTTPException(422, "Inconsistent cache usage")
    # Compute the deterministic event ID scoped to organization, platform, and provider request_id.
    eid = receipt_id(u["org_id"], d.platform, d.request_id)
    # Capture the current epoch timestamp for event and decision recording.
    now = ts()
    # Assemble the base inference event payload before environmental and pricing enrichment.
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
    # Import environmental proxy estimator lazily to avoid circular imports at module load time.
    from environment import proxy

    # Estimate energy consumption (kWh) and carbon emissions (kg CO2) from the event row.
    energy, kg = proxy(row)
    # Store energy_kwh and convert carbon from kilograms to grams when kg is available.
    row.update(energy_kwh=energy, co2_g=kg * 1000 if kg is not None else None)
    # Estimate the USD usage cost for the executed model without marking it as reconciled billing.
    row["estimated_usd"] = estimate_usage_cost(row, False)
    # Run deduplication, finding validation/update, and event insertion inside a single atomic transaction.
    try:
        # Open a transactional database connection.
        with engine.begin() as c:
            # Check whether this user already recorded an event with the same deterministic receipt ID.
            if c.execute(
                select(events.c.id).where(
                    events.c.id == eid, events.c.user_id == u["id"]
                )
            ).first():
                # Return idempotently with duplicate=True so retries do not error or double-count.
                return {"id": eid, "duplicate": True}
            # If the receipt references a recommendation finding, validate and transition it atomically.
            if d.finding_id:
                # Build filter matching an offered model_switch or prompt_compression finding owned by this user and org.
                cond = (
                    (findings.c.id == d.finding_id)
                    & (findings.c.org_id == u["org_id"])
                    & (findings.c.user_id == u["id"])
                    & (findings.c.status == "offered")
                    & (findings.c.kind.in_(["model_switch", "prompt_compression"]))
                )
                # Lock and fetch the matching finding row to prevent concurrent receipts from claiming it twice.
                f = (
                    c.execute(select(findings).where(cond).with_for_update())
                    .mappings()
                    .first()
                )
                # Verify the finding exists and its recommended target model and platform match the executed receipt.
                if (
                    not f
                    or f["comparison"]["after"]["model"] != d.model
                    or f["comparison"].get("platform") != d.platform
                ):
                    # Abort with HTTP 409 Conflict if the finding is missing, already claimed, or mismatched.
                    raise HTTPException(
                        409, "Recommendation is unavailable or does not match execution"
                    )
                # Extract the original baseline model from the finding's before-comparison snapshot.
                original = f["comparison"]["before"]["model"]
                # Record the linked finding ID and baseline model in the event details JSON.
                row["details"].update(finding=d.finding_id, baseline_model=original)
                # For model_switch recommendations, compute the estimated USD delta versus running the baseline model.
                if f["kind"] == "model_switch":
                    # Estimate what the same token usage would have cost on the baseline model.
                    baseline = estimate_usage_cost(
                        dict(row, model=original, details={}), False
                    )
                    # Record positive or negative savings delta when both baseline and executed estimates exist.
                    if baseline is not None and row["estimated_usd"] is not None:
                        # Store estimated baseline minus executed USD cost for fallback savings aggregation.
                        row["details"]["estimate_delta_usd"] = (
                            baseline - row["estimated_usd"]
                        )
                # Mark the finding as accepted_executed and require exactly one updated row.
                if (
                    c.execute(
                        update(findings)
                        .where(cond)
                        .values(status="accepted_executed", decision_at=now)
                    ).rowcount
                    != 1
                ):
                    # Raise HTTP 409 if the finding state changed unexpectedly before update.
                    raise HTTPException(409, "Recommendation already recorded")
            # Insert the enriched inference event for the user.
            add_event(c, u, **row)
    # Catch primary-key or unique-constraint collisions (e.g., race across users/devices with identical receipt_id).
    except IntegrityError:
        # Return HTTP 409 Conflict instead of leaking a database integrity error.
        raise HTTPException(409, "Duplicate provider receipt")
    # Return the created event ID and its estimated USD cost.
    return {"id": eid, "estimated_usd": row["estimated_usd"]}


# Why we need it: Aggregates verified billing-reconciled savings and falls back to execution-backed SDK estimates when billing data is absent.
# What it does: Queries reconciled baseline-vs-charged deltas, SDK estimate deltas, and reviewed token/carbon deltas, then converts currency.
def savings(c, filters, conf):
    # Import Numeric and cast locally for exact decimal arithmetic on reconciled USD columns.
    from sqlalchemy import Numeric, cast

    # Compute per-row verified USD savings as baseline_usd minus charged_usd at 30-digit, 12-decimal precision.
    verified = cast(reconciled.c.baseline_usd, Numeric(30, 12)) - cast(
        reconciled.c.charged_usd, Numeric(30, 12)
    )
    # Sum verified savings and count reconciled execution rows matching the caller's event filters.
    value, count = c.execute(
        select(func.sum(verified), func.count())
        .select_from(events.join(reconciled, reconciled.c.event_id == events.c.id))
        .where(filters)
    ).one()
    # Reference the JSON float field holding per-receipt estimated USD deltas on SDK events.
    delta = events.c.details["estimate_delta_usd"].as_float()
    # Sum fallback SDK estimated savings and count SDK events that recorded an estimate_delta_usd.
    estimate, n = c.execute(
        select(func.sum(delta), func.count(delta)).where(
            filters, events.c.id.like("sdk-%")
        )
    ).one()

    # Why we need it: Reuses the same reconciled-events join query for reviewed token and carbon savings fields.
    # What it does: Sums a named float key from events.details across reconciled events matching filters.
    def reviewed_delta(field):
        # Extract the requested numeric field from the JSON details column as a float expression.
        v = events.c.details[field].as_float()
        # Sum the field across joined reconciled events matching the active filters.
        return c.execute(
            select(func.sum(v))
            .select_from(events.join(reconciled, reconciled.c.event_id == events.c.id))
            .where(filters)
        ).scalar()

    # Read the organization's preferred display currency code from config.
    currency = conf["preferred_currency"]
    # Prefer verified billing-reconciled savings whenever reconciled executions exist; otherwise use SDK estimates.
    amount = value if count else estimate
    # Return the structured savings summary with verification status, reviewed deltas, USD and converted amounts, and execution count.
    return dict(
        # Label status as verified if reconciled rows exist, execution_backed_estimate if SDK estimates exist, else not_verified.
        status="verified"
        if count
        else "execution_backed_estimate"
        if n
        else "not_verified",
        # Include total reviewed token delta across reconciled executions.
        tokens=reviewed_delta("reviewed_token_delta"),
        # Format the raw USD savings amount.
        usd=number(amount),
        # Convert the USD savings amount into the organization's preferred currency using configured FX rates.
        amount=number(convert(amount, "USD", currency, conf["fx"])),
        # Include the target currency code for display.
        currency=currency,
        # Report the count of reconciled executions, or SDK-estimated executions when unverified.
        executions=count or n,
        # Include total reviewed carbon delta (grams CO2) across reconciled executions.
        co2_g=reviewed_delta("reviewed_carbon_delta_g"),
    )


# Why we need it: Ensures revoking, overwriting, or disabling publications invalidates both Redis hot-cache entries and database rows.
# What it does: Builds scope filters (all shared org answers or one specific answer ID), purges matching Redis keys, and deletes matching DB rows.
def clear_publications(c, org, aid=None):
    # Import function module inside helper to access the live redis_client attribute dynamically.
    import function

    # Always restrict deletion to the target organization.
    where = [answers.c.org_id == org]
    # Narrow deletion to a single answer ID when replacing or revoking one specific publication.
    if aid is not None:
        # Filter by exact answer ID.
        where.append(answers.c.id == aid)
    # Otherwise, when clearing org-wide shared publications, preserve personal private caches.
    else:
        # Turning off organisation sharing must not erase personal caches.
        where.append(answers.c.context != "private-native-answer")
    # Fetch the active Redis client reference if Redis caching is configured.
    redis = function.redis_client
    # Purge corresponding Redis keys before deleting database rows so stale answers are never served from cache.
    if redis is not None:
        # Iterate over matching answer IDs and expiry timestamps to delete all derived Redis keys.
        for key_id, expiry in c.execute(
            select(answers.c.id, answers.c.expires).where(*where)
        ):
            # Construct the versioned approved-answer Redis key prefix for this ID and expiry.
            name = f"ar:approved:{key_id}:{expiry}"
            # Attempt Redis deletion, stopping early if Redis raises a connection/runtime error.
            try:
                # Delete the base key, seen marker, and current-pointer key for this answer.
                redis.delete(name, name + ":seen", f"ar:approved-current:{key_id}")
            # Ignore Redis failures so database cleanup still proceeds cleanly.
            except Exception:
                # Break out of the Redis purge loop once Redis is unreachable/failing.
                break
    # Delete the matching answer records from the database.
    c.execute(delete(answers).where(*where))


# Why we need it: Registers all execution-engine HTTP endpoints for SDK receipts, private hook caches, team answer publications, and answer reuse on the FastAPI app.
# What it does: Installs semantic reuse routes first, then binds receipt, private publish/reuse, device/web team publish/list/revoke, and reuse endpoints.
def install(app):
    # Import semantic_reuse installer lazily so its routes register alongside execution routes without circular imports.
    from semantic_reuse import install as install_semantic_reuse
    # Mount semantic reuse endpoints onto the FastAPI application.
    install_semantic_reuse(app)

    # Why we need it: Exposes the SDK endpoint for reporting completed provider executions and optional finding attribution.
    # What it does: Authenticates the calling device and delegates receipt recording to record(u, d).
    @app.post("/api/sdk/receipt")
    def receipt(d: Receipt, u=Depends(device)):
        # Persist the provider receipt and return its event ID and cost estimate (or duplicate marker).
        return record(u, d)

    # Why we need it: Lets copilot hooks cache a user's personal non-sensitive answer privately for later single-user reuse.
    # What it does: Enforces optimisation.use permission, validates text safety, locks the org row, clears any prior copy, and stores the private answer.
    @app.post("/api/hooks/private/publish")
    def publish_private(d: PrivatePublication, u=Depends(device)):
        # Require optimisation.use permission on the authenticated device user.
        require(u, "optimisation.use")
        # Reject empty or sensitive answer text via safe_routing_text before storing.
        if not safe_routing_text(d.answer):
            # Return HTTP 422 when answer text fails safety or non-empty checks.
            raise HTTPException(422, "Sensitive or empty answer")
        # Import match_history_seconds lazily to determine the retention TTL for private answers.
        from store import match_history_seconds
        # Derive the org- and user-scoped private answer key from the prompt fingerprint.
        aid = private_key(u, d)
        # Replace any existing private answer with the same key inside an atomic transaction.
        with engine.begin() as c:
            # Serialize writers for the same organisation, as for shared answers.
            c.execute(select(orgs.c.id).where(orgs.c.id == u["org_id"]).with_for_update()).scalar_one()
            # Purge any prior DB and Redis entries for this private answer ID.
            clear_publications(c, u["org_id"], aid)
            # Insert the new private answer row with retention set to match_history_seconds().
            c.execute(insert(answers).values(id=aid, org_id=u["org_id"], author=u["id"],
                department=u["department"], team=u["team"], context="private-native-answer",
                answer=d.answer, expires=ts()+match_history_seconds()))
        # Return the stored private answer identifier.
        return {"id": aid}

    # Why we need it: Lets copilot hooks preview a matching private cached answer and record a preview event.
    # What it does: Checks optimisation.use permission and looks up the user's private answer with hit recording enabled.
    @app.post("/api/hooks/private/reuse")
    def reuse_private(d: PrivateLookup, u=Depends(device)):
        # Require optimisation.use permission on the authenticated device user.
        require(u, "optimisation.use")
        # Look up the private answer and log a private_answer_preview event on hit.
        return lookup_answer(d, u, record_hit=True, source="copilot-hook", private=True)

    # Why we need it: Lets copilot hooks confirm and fetch a private answer upon user acceptance without double-logging a preview hit.
    # What it does: Checks optimisation.use permission and revalidates/returns the private answer with record_hit=False (default).
    @app.post("/api/hooks/private/reuse/accept")
    def accept_private(d: PrivateLookup, u=Depends(device)):
        # Require optimisation.use permission on the authenticated device user.
        require(u, "optimisation.use")
        # Fetch the authoritative private answer without logging another preview event.
        return lookup_answer(d, u, private=True)

    # Why we need it: Allows devices (hooks or SDKs) to publish consented, non-sensitive answers to their department/team cache.
    # What it does: Validates consent and text safety, confirms org sharing is enabled, blocks overwriting another author's live answer, and inserts the publication.
    @app.post("/api/hooks/publish")
    @app.post("/api/sdk/publish")
    def publish_from_device(d: DevicePublication, u=Depends(device)):
        # Require optimisation.use permission on the authenticated device user.
        require(u, "optimisation.use")
        # Require both explicit user consent and safe non-sensitive answer text.
        if not d.consent or not safe_routing_text(d.answer):
            # Reject unconsented or sensitive/empty publications with HTTP 422.
            raise HTTPException(422, "Explicitly approved non-sensitive answer required")
        # Perform policy check, conflict detection, and publication replacement atomically.
        with engine.begin() as c:
            # Verify organization-wide cross-user matching is enabled (also locks the org row).
            if not enabled(c, u):
                # Return HTTP 403 Forbidden if cross-user matching is turned off for the org.
                raise HTTPException(403, "Organisation matching disabled")
            # Derive the team-scoped answer key using the device user's department and team.
            aid = key(u, d, u["department"], u["team"])
            # Check if an unexpired publication with this key already exists and who authored it.
            existing = c.execute(select(answers.c.author).where(
                answers.c.id == aid, answers.c.expires > ts()
            )).scalar_one_or_none()
            # Prevent a developer from overwriting an active approved answer authored by someone else.
            if existing is not None and existing != u["id"]:
                # Return HTTP 409 Conflict when another author holds the active publication.
                raise HTTPException(409, "An approved answer already exists")
            # Clear expired copies or the current author's prior copy from DB and Redis.
            clear_publications(c, u["org_id"], aid)
            # Insert the newly approved team answer with the requested lifetime in hours.
            c.execute(insert(answers).values(
                id=aid, org_id=u["org_id"], author=u["id"],
                department=u["department"], team=u["team"],
                context=d.context, answer=d.answer,
                expires=ts() + 3600 * d.lifetime_hours,
            ))
        # Return the published team answer ID.
        return {"id": aid}

    # Why we need it: Revalidates authorization and expiry after a developer reviews and accepts a previewed team answer.
    # What it does: Checks optimisation.use permission and fetches the team answer without logging a second preview event.
    @app.post("/api/hooks/reuse/accept")
    @app.post("/api/sdk/reuse/accept")
    def accept_reuse(d: Lookup, u=Depends(device)):
        # Require optimisation.use permission on the authenticated device user.
        require(u, "optimisation.use")
        # Revalidate current permissions after the developer's review.
        return lookup_answer(d, u, record_hit=False)

    # Why we need it: Lets policy managers publish or replace approved team answers for any specified department and team via the web API.
    # What it does: Enforces policy.manage permission, checks consent and text safety, verifies org matching is enabled, and upserts the answer.
    @app.post("/api/team-answers")
    def publish(d: Publication, u=Depends(web_user)):
        # Require policy.manage permission on the authenticated web user.
        require(u, "policy.manage")
        # Require explicit approval consent and safe non-sensitive answer content.
        if not d.consent or not safe_routing_text(d.answer):
            # Reject invalid or sensitive publications with HTTP 422.
            raise HTTPException(422, "Only reviewed non-sensitive text is allowed")
        # Verify org policy and replace any existing answer with the same key atomically.
        with engine.begin() as c:
            # Confirm cross-user matching is enabled for the org while locking the org row.
            if not enabled(c, u):
                # Return HTTP 403 if organization matching is disabled.
                raise HTTPException(403, "Organisation matching disabled")
            # Compute the team-scoped key using the admin-specified department and team.
            aid = key(u, d, d.department, d.team)
            # Remove any existing DB/Redis copy for this answer ID before inserting the updated one.
            clear_publications(c, u["org_id"], aid)
            # Insert the approved team answer row with configured TTL.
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
        # Return the created/replaced publication ID.
        return {"id": aid}

    # Why we need it: Lets policy managers list all active shared team publications in their organization.
    # What it does: Enforces policy.manage permission and queries non-expired, non-private answer metadata for the caller's org.
    @app.get("/api/team-answers")
    def publications(u=Depends(web_user)):
        # Require policy.manage permission on the authenticated web user.
        require(u, "policy.manage")
        # Open a read-only database connection to list active shared publications.
        with engine.connect() as c:
            # Select public metadata columns (excluding answer body) for unexpired shared org publications.
            q = select(
                answers.c.id,
                answers.c.department,
                answers.c.team,
                answers.c.context,
                answers.c.expires,
            ).where(answers.c.org_id == u["org_id"], answers.c.expires > ts(), answers.c.context != "private-native-answer")
            # Materialize each SQLAlchemy row mapping into a plain dict for JSON serialization.
            return [dict(x) for x in c.execute(q).mappings()]

    # Why we need it: Lets policy managers immediately revoke a published team answer and invalidate its Redis cache.
    # What it does: Enforces policy.manage permission and deletes the specified publication ID within the caller's org.
    @app.delete("/api/team-answers/{aid}")
    def revoke(aid: str, u=Depends(web_user)):
        # Require policy.manage permission on the authenticated web user.
        require(u, "policy.manage")
        # Delete the specified publication and purge its Redis keys inside a transaction.
        with engine.begin() as c:
            # Remove the answer from DB and Redis scoped to the caller's organization.
            clear_publications(c, u["org_id"], aid)
        # Return standard acknowledgement payload.
        return {"ok": True}

    # Why we need it: Lets hooks and SDKs query for an approved team answer matching a prompt fingerprint and record a preview event.
    # What it does: Enforces optimisation.use permission, identifies hook vs. SDK source from the URL path, and calls lookup_answer with record_hit=True.
    @app.post("/api/hooks/reuse")
    @app.post("/api/sdk/reuse")
    def reuse(d: Lookup, req: Request, u=Depends(device)):
        # Require optimisation.use permission on the authenticated device user.
        require(u, "optimisation.use")
        # Perform team answer lookup and log a preview event tagged with copilot-hook or sdk source.
        return lookup_answer(d, u, record_hit=True, source="copilot-hook" if req.url.path.startswith("/api/hooks/") else "sdk")


# Why we need it: Centralizes permission checks, Redis promotion/lookup, DB fallback, and preview event logging for both team and private answer reuse.
# What it does: Validates consent/org policy (for team lookups), reads optional Redis cache, verifies live DB expiry/ownership, promotes repeated previews to Redis, and logs preview hits.
def lookup_answer(d, u, record_hit=False, source="sdk", private=False):
    # Import function lazily to read the current redis_client reference.
    import function

    # Run lookup, authorization verification, and optional preview event logging in a transaction.
    with engine.begin() as c:
        # For shared team lookups, short-circuit as a miss if consent is false or org sharing is disabled.
        if not private and (not d.consent or not enabled(c, u)):
            # Return cache miss without revealing any stored state.
            return {"hit": False}
        # Derive either the user-scoped private key or the department/team-scoped shared key.
        aid = private_key(u, d) if private else key(u, d, u["department"], u["team"])
        # Grab the active Redis client if available.
        redis = function.redis_client
        # Build the Redis pointer key holding the latest promoted answer and expiry for this ID.
        pointer = f"ar:approved-current:{aid}"
        # Initialize candidate payload to None in case Redis is unavailable or misses.
        candidate = None
        # Attempt a fast Redis read of the promoted answer payload before DB verification.
        if redis is not None:
            # Guard against transient Redis failures so DB lookup remains resilient.
            try:
                # Read the raw JSON string stored at the current-answer pointer key.
                raw = redis.get(pointer)
                # Deserialize the cached JSON dict if a value was present.
                if raw:
                    # Parse cached payload containing expected expires timestamp and answer text.
                    candidate = json.loads(raw)
            # Swallow Redis errors and fall back cleanly to the database.
            except Exception:
                # Continue with DB authoritative lookup even if Redis fails.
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
        # For private lookups, also enforce author ownership and the private-native-answer context.
        if private:
            # Append author and private context predicates to the authoritative DB filter list.
            rules += [answers.c.author == u["id"], answers.c.context == "private-native-answer"]
        # Query the authoritative expiry timestamp from the database to verify the answer is still live and authorized.
        expires = c.execute(
            select(answers.c.expires).where(*rules)
        ).scalar_one_or_none()
        # Return a miss if no unexpired authorized publication exists in the database.
        if expires is None:
            # Signal cache miss when expired, revoked, or unauthorized.
            return {"hit": False}
        # Construct the versioned Redis key tied to the authoritative expiry timestamp.
        cache_key = f"ar:approved:{aid}:{expires}"
        # Initialize verified cached answer text to None before checking the Redis candidate.
        cached = None
        # Accept the Redis candidate only if its expiry matches the authoritative DB expiry.
        if isinstance(candidate, dict) and candidate.get("expires") == expires:
            # Extract the candidate answer string.
            answer = candidate.get("answer")
            # Ensure the cached answer is a non-blank string before trusting it.
            if isinstance(answer, str) and answer.strip():
                # Use the validated Redis answer and skip fetching the full answer column from DB.
                cached = answer
        # Fall back to loading the answer body from the database on a Redis miss or invalid candidate.
        if cached is None:
            # Query the authoritative answer text from the answers table.
            cached = c.execute(
                select(answers.c.answer).where(*rules)
            ).scalar_one_or_none()
            # Guard against empty/missing answer rows after the expiry check.
            if not cached:
                # Return a miss if no answer text was found.
                return {"hit": False}
            # On preview hits when Redis is enabled, track first-seen and promote on second preview.
            if redis is not None and record_hit:
                # Best-effort Redis cache promotion; ignore Redis failures.
                try:
                    # A second preview promotes a repeated approved answer.
                    ttl = max(1, int(expires - ts()))
                    # Set a NX seen marker on first preview; if it already exists, promote the answer into the pointer key.
                    if not redis.set(cache_key + ":seen", "1", nx=True, ex=ttl):
                        # Cache the validated expiry and answer JSON in Redis for remaining lifetime ttl.
                        redis.setex(pointer, ttl, json.dumps({"expires": expires, "answer": cached}))
                # Ignore any Redis write errors so answer delivery still succeeds.
                except Exception:
                    # Fall through safely without failing the lookup.
                    pass
        # Record a preview telemetry event when called from reuse/preview endpoints rather than accept endpoints.
        if record_hit:
            # Write either a private_answer_preview or team_answer_preview event for the caller.
            add_event(c, u, source=source, kind="private_answer_preview" if private else "team_answer_preview", details={})
        # Return the validated answer to the caller.
        return {"hit": True, "answer": cached}
