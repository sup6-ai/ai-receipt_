# Module-level docstring and header: explains why this core backend module exists (providing auth, RBAC-scoped analytics, telemetry ingestion, budget management, and optimisation handlers without proxying model requests).
"""AI Receipt server. Native telemetry only; no model requests are proxied."""

# Import calendar to compute days in a month when projecting end-of-month spend and usage.
import calendar
# Import gzip to decompress gzip-encoded OTLP trace batches during telemetry ingestion.
import gzip
# Import io to wrap raw incoming trace bytes in a BytesIO stream for gzip decompression.
import io
# Import json to parse JSON trace payloads, central routing policies, and JSON-serialized fields.
import json
# Import math for mathematical helpers (e.g., ceiling/rounding/numeric calculations) across analytics.
import math
# Import os to read environment variables such as REDIS_URL.
import os
# Import re to validate emails, labels, and text patterns via regular expressions.
import re
# Import threading to protect the in-memory rate-limiter dictionary when Redis is unavailable.
import threading
# Import deque to store per-IP sliding-window timestamps in the in-memory rate limiter.
from collections import deque
# Import datetime and timezone to compute UTC month boundaries and calendar calculations.
from datetime import datetime, timezone
# Import Decimal for exact fixed-point currency and budget arithmetic without float rounding drift.
from decimal import Decimal
# Import Path to locate sibling configuration files such as routing_policy.json.
from pathlib import Path
# Import Literal to constrain currency fields to exact supported ISO codes ("USD", "INR").
from typing import Literal

# Import currency helpers to convert amounts across currencies and build formatted cost/budget/finding views.
from currency import budget_view, convert, cost_view, finding_view, number
# Import carbon/energy methodology constants and footprint estimator from the environment module.
from environment import BASIS, ENERGY_SOURCE, GRID_SOURCE, METHOD_SOURCE, proxy
# Import FastAPI dependency, exception, and request types used by route handlers and auth dependencies.
from fastapi import Depends, HTTPException, Request
# Import Response to return raw binary/JSON responses such as protobuf OTLP acknowledgements.
from fastapi.responses import Response
# Import MessageToDict to convert parsed protobuf OTLP trace requests into plain Python dicts.
from google.protobuf.json_format import MessageToDict
# Import the hybrid prompt compressor used to detect and measure compressible prompt boilerplate.
from hybrid_compression import compressor
# Import the semantic model router and encoder to evaluate prompt complexity and cache vectors.
from model_router import router, semantic_encoder
# Import the policy-based model selector to recommend right-sized models per tier and budget.
from model_selection import select_model
# Import OTLP protobuf request and response classes for binary OpenTelemetry trace ingestion.
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
    ExportTraceServiceResponse,
)
# Import cosine similarity and optimisation recommendation generators for analytics and savings findings.
from optimisation import cosine, recommendations
# Import pricing helpers to fetch active model rates, estimate token usage costs, and look up unit prices.
from price import current_rates, estimate_usage_cost, get_model_price
# Import Pydantic validation base classes and field helpers to enforce strict API request schemas.
from pydantic import BaseModel, ConfigDict, Field, field_validator
# Import reference price/FX lookup functions and the model pricing source URL.
from reference_data import MODEL_URL, get_fx, get_model_prices
# Import cryptographic hashing, password hashing/verification, and token generation helpers.
from security import digest, password_hash, prompt_match_digest, token, verify_password
# Import SQLAlchemy query builders and SQL expression primitives for database reads and writes.
from sqlalchemy import and_, delete, func, insert, select, text, update
# Import IntegrityError to translate duplicate-email/invite database constraint violations into HTTP 409 responses.
from sqlalchemy.exc import IntegrityError
# Import database engine, table definitions, retention helpers, and timestamp/ID generators from store.
from store import (
    engine,
    enrolments,
    events,
    findings,
    invites,
    match_history_seconds,
    orgs,
    scoped_budgets,
    prompts,
    sessions,
    ts,
    uid,
    users,
)
# Import OTLP span parser to normalize incoming traces into usage, cost, and tool telemetry records.
from telemetry import parse_spans

# Import RBAC role/permission helpers and SQL scope filters to enforce org/department/team/personal isolation.
from rbac import (
    GRANTS,
    roles,
    permissions,
    require,
    scope,
    scope_clause,
    user_filter,
    check_destination,
)

# Attempt to configure an optional Redis client from REDIS_URL for cross-worker rate limiting and prompt-match caching.
try:
    # Import the redis client package when installed in the environment.
    import redis

    # Construct a Redis client with string decoding and a short 1-second socket timeout if REDIS_URL is set, else None.
    redis_client = (
        redis.Redis.from_url(
            os.environ["REDIS_URL"], decode_responses=True, socket_timeout=1
        )
        if os.getenv("REDIS_URL")
        else None
    )
# Fall back gracefully to local in-process behavior if the optional redis package is not installed.
except ImportError:
    # Disable Redis-backed caching and distributed rate limiting by setting the client to None.
    redis_client = None


# Why we need it: Looks up recent prompt-match cache entries in Redis without failing the request if Redis is down.
# What it does: Fetches key `k` from Redis when configured, swallowing transient Redis errors and returning None.
def cache_get(k):
    # Only query Redis if a client instance was initialized at startup.
    if redis_client:
        # Guard the network call so a Redis outage degrades gracefully to a cache miss.
        try:
            # Return the cached string value for key `k` if present.
            return redis_client.get(k)
        # Ignore Redis connection/timeout errors rather than blocking telemetry ingestion.
        except Exception:
            # Let the function fall through and return None on failure.
            pass


# Why we need it: Records a prompt fingerprint in Redis with the configured match-history TTL for repetition detection.
# What it does: Stores `"1"` under key `k` with an expiration of `match_history_seconds()`, ignoring Redis errors.
def cache_put(k):
    # Only write to Redis if a client instance was initialized at startup.
    if redis_client:
        # Guard the write so Redis failures do not break telemetry or prompt recording.
        try:
            # Set key `k` with the retention TTL so old prompt fingerprints expire automatically.
            redis_client.setex(k, match_history_seconds(), "1")
        # Ignore Redis errors so caching remains best-effort.
        except Exception:
            # Continue silently when Redis is unreachable.
            pass


# Why we need it: Provides a shared Pydantic base model that rejects unexpected fields and invalid NaN/Inf floats across all API schemas.
# What it does: Configures Pydantic `Strict` with `extra="forbid"`, exact whitespace preservation, and no Inf/NaN values.
class Strict(BaseModel):
    # Apply strict model validation rules inherited by all request payload schemas below.
    model_config = ConfigDict(
        extra="forbid", str_strip_whitespace=False, allow_inf_nan=False
    )


# Why we need it: Validates credentials and session metadata for web and device login requests.
# What it does: Defines email, password, session kind (`web` or `device`), and label constraints plus email normalization.
class Login(Strict):
    # Require a bounded email string before regex validation runs.
    email: str = Field(min_length=3, max_length=254)
    # Require a non-empty password capped at 256 characters.
    password: str = Field(min_length=1, max_length=256)
    # Restrict session kind to either interactive browser (`web`) or paired integration (`device`).
    kind: str = Field(default="web", pattern="^(web|device)$")
    # Store a human-readable client/device label with a safe length limit.
    label: str = Field(default="Browser", max_length=120)

    # Why we need it: Ensures email comparisons and lookups are canonical and rejects malformed email strings early.
    # What it does: Trims surrounding whitespace, lowercases the email, and validates its basic `user@domain.tld` shape.
    @field_validator("email")
    @classmethod
    def email_format(cls, v):
        # Normalize case and surrounding whitespace so logins/registrations match consistently.
        v = v.strip().lower()
        # Reject any string lacking a single `@`, domain dot, or containing internal whitespace.
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", v):
            # Raise a validation error surfaced by FastAPI as HTTP 422.
            raise ValueError("Enter a valid email address")
        # Return the normalized email string.
        return v


# Why we need it: Extends `Login` for new account registration with stronger password requirements and org/invite targeting.
# What it does: Validates 12+ character passwords, display name, and mutually exclusive organisation name or invite token.
class Register(Login):
    # Enforce a minimum 12-character password for newly registered accounts.
    password: str = Field(min_length=12, max_length=256)
    # Require a non-empty display name for the new user.
    name: str = Field(min_length=1, max_length=120)
    # Optional new organisation name when creating a brand-new tenant.
    organisation: str | None = Field(default=None, min_length=1, max_length=120)
    # Optional invitation token when joining an existing organisation.
    invite: str | None = Field(default=None, max_length=100)


# Why we need it: Validates administrator/manager payloads when inviting a new member into a department and team.
# What it does: Enforces normalized email format and non-empty department and team names.
class Invite(Strict):
    # Validate the invitee's email address length before running the format validator.
    email: str = Field(min_length=3, max_length=254)
    # Specify the target department the invited user will join.
    department: str = Field(min_length=1, max_length=120)
    # Specify the target team within that department.
    team: str = Field(min_length=1, max_length=120)

    # Why we need it: Reuses the exact same canonical email normalization and format check as `Login`.
    # What it does: Delegates validation of the invitee email field to `Login.email_format`.
    @field_validator("email")
    @classmethod
    def email_format(cls, v):
        # Reuse `Login.email_format` so invite and login emails normalize identically.
        return Login.email_format(v)


# Why we need it: Validates payloads for updating a member's department, team, active status, primary role, and extra roles.
# What it does: Constrains required organisational fields and restricts `role` to valid non-owner RBAC roles.
class MemberChange(Strict):
    # Target department for the member after update.
    department: str = Field(min_length=1, max_length=120)
    # Target team for the member after update.
    team: str = Field(min_length=1, max_length=120)
    # Whether the member account remains active (`True`) or is deactivated (`False`).
    active: bool = True
    # Optional updated primary role; excludes `owner` which requires dedicated ownership transfer.
    role: str | None = Field(
        default=None,
        pattern="^(member|finance|finance_manager|department_head|team_lead|admin)$",
    )
    # Optional list of supplemental RBAC roles granted alongside the primary role.
    extra_roles: list[str] | None = None


# Lightweight per-IP rate limiting. Shared Redis counters when available; otherwise per process.
# In-memory mapping from client IP string to a deque of recent request timestamps.
_attempts = {}
# Mutex protecting concurrent reads/writes/pruning on `_attempts`.
_lock = threading.Lock()


# Why we need it: Protects authentication and sensitive password-verification endpoints from brute-force attempts.
# What it does: Allows at most 20 attempts per IP per 60-second window using Redis atomic counters or an in-memory deque fallback.
def throttle(req):
    # Extract the client IP address from the request, defaulting to `"unknown"` when absent (e.g., in tests).
    ip = req.client.host if req.client else "unknown"
    # Build a per-minute bucket key using a hashed IP so raw IPs are not stored in Redis keys.
    key = "ar:auth:" + digest(ip) + ":" + str(int(ts() / 60))
    # Prefer shared Redis counters when configured so rate limits work across multiple server workers.
    if redis_client:
        # Wrap Redis pipeline execution so transient Redis outages fall back to the local limiter.
        try:
            # Atomically increment the current minute counter and ensure it expires after two minutes.
            with redis_client.pipeline() as p:
                # Increment this IP's attempt count for the current minute bucket.
                p.incr(key)
                # Set a 120-second TTL so old minute buckets clean themselves up.
                p.expire(key, 120)
                # Execute the pipeline and read the updated counter from the `incr` result.
                n = p.execute()[0]
            # Reject requests once the IP exceeds 20 attempts in the current bucket.
            if n > 20:
                # Return HTTP 429 Too Many Requests.
                raise HTTPException(
                    429, "Too many authentication attempts; try again in a minute"
                )
            # Exit early because Redis successfully tracked and allowed this request.
            return
        # Re-raise intentional 429 rate-limit exceptions rather than falling through to the fallback.
        except HTTPException:
            raise
        # Ignore Redis failures and fall back to the in-process sliding window limiter.
        except Exception:
            pass
    # Synchronize access to `_attempts` across threads in this process.
    with _lock:
        # Capture the current epoch timestamp once for window checks and pruning.
        now = ts()
        # Retrieve or initialize the timestamp deque for this IP address.
        q = _attempts.setdefault(ip, deque())
        # Discard timestamps older than 60 seconds from the left side of the sliding window.
        while q and q[0] < now - 60:
            # Pop the expired timestamp.
            q.popleft()
        # Reject the request if 20 or more attempts remain inside the active 60-second window.
        if len(q) >= 20:
            # Return HTTP 429 Too Many Requests.
            raise HTTPException(
                429, "Too many authentication attempts; try again in a minute"
            )
        # Record the current request timestamp in the IP's sliding window.
        q.append(now)
        # Periodically prune stale IP entries if the in-memory table grows beyond 5,000 keys.
        if len(_attempts) > 5000:
            # Iterate over a snapshot of keys so expired entries can be removed safely.
            for k in list(_attempts):
                # Remove IPs with no activity in the last 60 seconds to bound memory usage.
                if not _attempts[k] or _attempts[k][-1] < now - 60:
                    # Drop the stale IP entry.
                    _attempts.pop(k, None)


# Tuple of safe user columns exposed in API responses (excluding sensitive fields like password hashes).
PUBLIC_FIELDS = (
    "id",
    "org_id",
    "email",
    "name",
    "department",
    "team",
    "role",
    "active",
)


# Why we need it: Shapes a database user row into a safe, UI-ready profile with resolved RBAC permissions and scopes.
# What it does: Copies `PUBLIC_FIELDS` and attaches `extra_roles`, sorted effective `permissions`, and data/member `scope`s.
def public_user(u):
    # Merge public columns with computed RBAC metadata so the frontend knows what actions and scopes the user has.
    return {k: u[k] for k in PUBLIC_FIELDS} | dict(
        extra_roles=u.get("extra_roles") or [],
        permissions=sorted(permissions(u)),
        scope=scope(u),
        member_scope=scope(u, "members"),
    )


# Why we need it: Creates a new authenticated web or device session token and returns the initial session payload.
# What it does: Purges expired sessions, inserts a hashed bearer token into `sessions`, and returns the raw token, expiry, and user profile.
def issue(c, u, kind, label):
    # Generate a fresh cryptographically random bearer token to return once to the client.
    raw = token()
    # Record the current timestamp for session creation and expiration math.
    now = ts()
    # Grant 30 days for paired device tokens and 12 hours for interactive browser sessions.
    expires = now + (30 * 86400 if kind == "device" else 12 * 3600)
    # Clean out already-expired sessions to keep the `sessions` table tidy.
    c.execute(delete(sessions).where(sessions.c.expires < now))
    # Persist only the SHA-256 digest of the token so a DB leak cannot expose active bearer tokens.
    c.execute(
        insert(sessions).values(
            token_hash=digest(raw),
            user_id=u["id"],
            kind=kind,
            label=label,
            expires=expires,
            created=now,
        )
    )
    # Look up the user's organisation display name to include in the returned user payload.
    org = c.execute(select(orgs.c.name).where(orgs.c.id == u["org_id"])).scalar_one()
    # Return the raw bearer token, expiration timestamp, and public user profile with organisation name.
    return {
        "token": raw,
        "expires": expires,
        "user": public_user(u) | {"organisation": org},
    }


# Import HTTPBearer so FastAPI registers bearer authentication in OpenAPI/Swagger metadata without auto-failing before `auth` runs.
from fastapi.security import HTTPBearer


# Why we need it: Authenticates every protected endpoint using the `Authorization: Bearer <token>` header.
# What it does: Validates the header format, hashes the token, loads the active user, session kind, and org name, or raises HTTP 401.
def auth(req: Request, _bearer=Depends(HTTPBearer(auto_error=False))):
    # Read the Authorization header, defaulting to empty string if omitted.
    raw = req.headers.get("authorization", "")
    # Reject missing, non-Bearer, or abnormally long Authorization headers before hashing.
    if not raw.startswith("Bearer ") or len(raw) > 200:
        # Raise HTTP 401 instructing the caller to authenticate.
        raise HTTPException(401, "Sign in required")
    # Hash the bearer secret (after `"Bearer "`) to match `sessions.token_hash`.
    h = digest(raw[7:])
    # Capture the current epoch time to verify the session has not expired.
    now = ts()
    # Query the active user, session metadata, and organisation name in a single joined read.
    with engine.connect() as c:
        # Execute the join and fetch the single matching session/user row if valid.
        row = (
            c.execute(
                select(
                    users,
                    sessions.c.kind.label("session_kind"),
                    sessions.c.token_hash,
                    orgs.c.name.label("organisation"),
                )
                .join(sessions, sessions.c.user_id == users.c.id)
                .join(orgs, orgs.c.id == users.c.org_id)
                .where(
                    sessions.c.token_hash == h,
                    sessions.c.expires > now,
                    users.c.active == True,
                )
            )
            .mappings()
            .first()
        )
    # Reject unknown, expired, or deactivated-user tokens with HTTP 401.
    if not row:
        # Surface a clear error indicating the session is no longer valid.
        raise HTTPException(401, "Session expired or revoked")
    # Convert the SQLAlchemy RowMapping to a mutable dict for downstream handlers and RBAC checks.
    return dict(row)


# Why we need it: Restricts UI/management endpoints to interactive browser sessions (`web`), blocking paired telemetry device tokens.
# What it does: Checks `session_kind == "web"` on the authenticated principal or raises HTTP 403.
def web_user(u=Depends(auth)):
    # Block device tokens from calling web-only account/dashboard/admin endpoints.
    if u["session_kind"] != "web":
        # Return HTTP 403 Forbidden.
        raise HTTPException(403, "Browser session required")
    # Return the verified web user dict.
    return u


# Why we need it: FastAPI dependency ensuring the caller has permission to view or manage at least their team/department members.
# What it does: Rejects users whose `members` scope is `"personal"` with HTTP 403.
def manager(u=Depends(web_user)):
    # Deny access if the user cannot manage any members beyond themselves.
    if scope(u, "members") == "personal":
        # Return HTTP 403 Forbidden.
        raise HTTPException(403, "Member management permission required")
    # Return the authorized manager user dict.
    return u


# Why we need it: FastAPI dependency gating endpoints that create, update, or delete scoped budgets.
# What it does: Verifies the `budget.manage` RBAC permission on the web user and returns the user dict.
def budget_manager(u=Depends(web_user)):
    # Enforce the `budget.manage` permission (raises HTTP 403 if missing).
    require(u, "budget.manage")
    # Return the authorized budget manager user dict.
    return u


# Why we need it: Restricts telemetry ingestion and device-only endpoints to paired device tokens (`device`).
# What it does: Checks `session_kind == "device"` on the authenticated principal or raises HTTP 403.
def device(u=Depends(auth)):
    # Reject interactive browser sessions on device-only telemetry/routing endpoints.
    if u["session_kind"] != "device":
        # Return HTTP 403 Forbidden.
        raise HTTPException(403, "Device session required")
    # Return the verified device session user dict.
    return u


# Why we need it: Creates a new user account either by redeeming an org invite or founding a new organisation.
# What it does: Rate-limits the request, validates input exclusivity, inserts org/user inside a transaction, and returns an issued session.
def register(d, req):
    # Apply per-IP rate limiting to prevent registration abuse and invite-code brute forcing.
    throttle(req)
    # Reject blank display names or blank organisation names when creating a new org.
    if not d.name.strip() or (
        d.organisation is not None and not d.organisation.strip()
    ):
        # Return HTTP 400 Bad Request for whitespace-only names.
        raise HTTPException(400, "Name cannot be blank")
    # Require exactly one of `invite` or `organisation` (neither both nor neither).
    if bool(d.invite) == bool(d.organisation):
        # Return HTTP 400 when registration mode is ambiguous.
        raise HTTPException(400, "Use either an invitation or a new organisation name")
    # Catch database uniqueness violations (such as an already-registered email) and convert to HTTP 409.
    try:
        # Execute user/org creation and invite consumption atomically in one DB transaction.
        with engine.begin() as c:
            # Redeem an existing invitation when `d.invite` is supplied.
            if d.invite:
                # Look up a matching unexpired invitation for the submitted token hash and email.
                inv = (
                    c.execute(
                        select(invites).where(
                            invites.c.hash == digest(d.invite),
                            invites.c.email == d.email,
                            invites.c.expires > ts(),
                        )
                    )
                    .mappings()
                    .first()
                )
                # Abort if no active invitation matches the token and email.
                if not inv:
                    # Return HTTP 400 so expired or mismatched invite tokens cannot be used.
                    raise HTTPException(400, "Invalid or expired invitation")
                # Atomically consume the invitation by deleting it and checking rowcount to prevent replay races.
                result = c.execute(delete(invites).where(invites.c.hash == inv["hash"]))
                # Reject concurrent requests where another transaction already consumed this invitation.
                if result.rowcount != 1:
                    # Return HTTP 409 Conflict for duplicate invite redemption.
                    raise HTTPException(409, "Invitation already used")
                # Inherit organisation, department, and team from the invite, assigning the default `member` role.
                oid, dep, team, role = (
                    inv["org_id"],
                    inv["department"],
                    inv["team"],
                    "member",
                )
            # Otherwise create a brand-new organisation with the registrant as its founding `owner`.
            else:
                # Generate a new organisation ID and default administrative hierarchy for the founder.
                oid, dep, team, role = (
                    uid(),
                    "Administration",
                    "Administrators",
                    "owner",
                )
                # Insert the newly created organisation record with an empty JSON configuration.
                c.execute(
                    insert(orgs).values(id=oid, name=d.organisation.strip(), config={})
                )
            # Construct the user record dictionary with a newly generated ID and Argon2/PBKDF2 password hash.
            u = dict(
                id=uid(),
                org_id=oid,
                email=d.email,
                name=d.name.strip(),
                department=dep,
                team=team,
                role=role,
                password=password_hash(d.password),
                active=True,
            )
            # Insert the new active user into the `users` table.
            c.execute(insert(users).values(**u))
            # Issue and return the initial bearer session token alongside the user's public profile.
            return issue(c, u, d.kind, d.label)
    # Translate unique-constraint errors into HTTP 409 Conflict instead of leaking SQL tracebacks.
    except IntegrityError:
        # Surface a generic conflict message avoiding account enumeration details.
        raise HTTPException(409, "Account already exists or invitation cannot be used")


# Why we need it: Authenticates an existing active user with email and password and issues a web or device session.
# What it does: Rate-limits the caller, verifies password hash and active flag, and returns `issue(c, u, d.kind, d.label)`.
def login(d, req):
    # Apply per-IP rate limiting before touching credentials.
    throttle(req)
    # Open a transaction so session cleanup/insertion happens alongside credential lookup.
    with engine.begin() as c:
        # Look up the user record by normalized email address.
        u = c.execute(select(users).where(users.c.email == d.email)).mappings().first()
        # Reject unknown emails, invalid passwords, or deactivated accounts with the same generic 401 error.
        if not u or not verify_password(d.password, u["password"]) or not u["active"]:
            # Raise HTTP 401 Unauthorized without distinguishing bad email vs bad password.
            raise HTTPException(401, "Invalid credentials")
        # Issue and return a fresh session token of the requested kind (`web` or `device`).
        return issue(c, u, d.kind, d.label)


# Why we need it: Returns the currently authenticated user's profile and active session context to the web UI.
# What it does: Combines `public_user(u)` with the user's `organisation` name and `session_kind`.
def me(u):
    # Merge standard public user fields with org display name and current session type.
    return public_user(u) | {
        "organisation": u["organisation"],
        "session_kind": u["session_kind"],
    }


# Why we need it: Ends the caller's active session immediately on explicit sign-out.
# What it does: Deletes the current session row matching `u["token_hash"]` and returns `{"ok": True}`.
def logout(u):
    # Delete only the caller's current token hash inside a transaction so other sessions remain intact.
    with engine.begin() as c:
        # Remove the session row corresponding to the authenticated bearer token.
        c.execute(delete(sessions).where(sessions.c.token_hash == u["token_hash"]))
    # Confirm logout succeeded.
    return {"ok": True}


# Why we need it: Lets authorized managers invite new colleagues into an allowed department and team.
# What it does: Validates RBAC destination scope, checks email availability, replaces prior org invites, and stores a 7-day hashed invite token.
def invite(d, u):
    # Verify the caller is permitted to place a member into the target department and team.
    check_destination(u, d)
    # Generate a raw one-time invitation token to return to the inviter.
    raw = token()
    # Persist the hashed invitation token atomically in the database.
    with engine.begin() as c:
        # Refuse to create an invitation if an account with that email already exists.
        if c.execute(select(users.c.id).where(users.c.email == d.email)).first():
            # Return HTTP 409 Conflict when the email is already taken.
            raise HTTPException(409, "Email already registered")
        # Remove any prior pending invite for the same org and email so only the newest invite works.
        c.execute(
            delete(invites).where(
                invites.c.org_id == u["org_id"], invites.c.email == d.email
            )
        )
        # Insert the new invitation storing only `digest(raw)` and a 7-day expiration timestamp.
        c.execute(
            insert(invites).values(
                hash=digest(raw),
                org_id=u["org_id"],
                email=d.email,
                department=d.department,
                team=d.team,
                expires=ts() + 7 * 86400,
            )
        )
    # Return the plaintext invite code (shown once), its TTL in days, and the invitee email.
    return {"invite": raw, "expires_in_days": 7, "email": d.email}


# Why we need it: Lists organisation members visible within the caller's RBAC `members` scope.
# What it does: Queries `users` filtered by `user_filter(u, "members")`, ordered by department, team, and name, formatted via `public_user`.
def members(u):
    # Open a read-only connection to fetch visible member rows.
    with engine.connect() as c:
        # Execute the scoped member query and sanitize each row with `public_user`.
        return [
            public_user(x)
            for x in c.execute(
                select(users)
                .where(user_filter(u, "members"))
                .order_by(users.c.department, users.c.team, users.c.name)
            ).mappings()
        ]


# Why we need it: Prevents race conditions and stale-permission privilege escalations during member edits and ownership transfers.
# What it does: Locks the org and target user rows `FOR UPDATE`, re-verifies the actor's active status/roles/scope, and blocks edits to self or owner.
def locked_accounts(c, u, member_id):
    # Serialize edits and recheck permissions after acquiring the organisation lock.
    c.execute(select(orgs.c.id).where(orgs.c.id == u["org_id"]).with_for_update())
    # Reload the acting user's current DB row so stale token claims cannot authorize edits after role/team changes.
    actor = c.execute(select(users).where(users.c.id == u["id"])).mappings().one()
    # Reject the operation if the actor was deactivated or had roles/department/team changed since login.
    if (
        not actor["active"]
        or roles(actor) != roles(u)
        or actor["team"] != u["team"]
        or actor["department"] != u["department"]
    ):
        # Force the actor to re-authenticate with fresh claims.
        raise HTTPException(403, "Sign in again")
    # Lock and fetch the target member row only if it falls within the actor's current `members` scope.
    row = (
        c.execute(
            select(users)
            .where(user_filter(actor, "members"), users.c.id == member_id)
            .with_for_update()
        )
        .mappings()
        .first()
    )
    # Raise HTTP 404 if the target member does not exist or is outside the caller's scope.
    if not row:
        # Avoid leaking existence of out-of-scope accounts.
        raise HTTPException(404, "Member not found")
    # Prevent users from editing themselves or modifying the protected `owner` account here.
    if member_id == u["id"] or row["role"] == "owner":
        # Return HTTP 403 Forbidden for protected accounts.
        raise HTTPException(403, "Protected account")
    # Return the locked target member row dict/mapping.
    return row


# Why we need it: Immediately invalidates active sessions and pending device pairing codes after role, team, or status changes.
# What it does: Deletes all `sessions` and `enrolments` belonging to the given user IDs.
def revoke_access(c, ids):
    # Terminate every active web and device session for the affected users.
    c.execute(delete(sessions).where(sessions.c.user_id.in_(ids)))
    # Clear any outstanding device pairing enrolments for those users.
    c.execute(delete(enrolments).where(enrolments.c.user_id.in_(ids)))


# Why we need it: Updates a member's department, team, active flag, primary role, and extra roles subject to strict RBAC rules.
# What it does: Locks the org/member, validates destination and role grants, updates `users`, and revokes the member's sessions.
def change_member(member_id, d, u):
    # Perform locking, validation, update, and session revocation in one transaction.
    with engine.begin() as c:
        # Acquire org/member row locks and confirm the caller still holds current permissions.
        row = locked_accounts(c, u, member_id)
        # Ensure the target department and team lie within the caller's allowable destination scope.
        check_destination(u, d)
        # Keep the existing primary role when `d.role` is omitted (`None`).
        primary = d.role or row["role"]
        # Resolve the desired set of supplemental roles, keeping existing ones if `extra_roles` was not sent.
        extra = set(
            d.extra_roles if d.extra_roles is not None else row["extra_roles"] or []
        )
        # Reject unknown role names, reserved roles (`owner`/`member`), or duplicating the primary role in `extra_roles`.
        if extra - (set(GRANTS) - {"owner", "member"}) or primary in extra:
            # Return HTTP 422 Unprocessable Entity for invalid role combinations.
            raise HTTPException(422, "Invalid additional roles")
        # Require `admins.manage` whenever an admin role is currently held or being assigned/removed.
        if "admin" in (roles(row) | {primary} | extra):
            # Enforce admin-management permission (typically owner-only).
            require(u, "admins.manage")
        # Preserve current `active` flag unless explicitly provided in the request payload.
        active = d.active if "active" in d.model_fields_set else row["active"]
        # Restrict non-organisation-wide managers (e.g., department heads) to moving ordinary members between teams only.
        if scope(u, "members") != "organisation":
            # Confirm the caller at least has `members.department` permission.
            require(u, "members.department")
            # Block role changes, extra roles, or activation changes when the caller lacks org-wide member scope.
            if (
                roles(row) != {"member"}
                or primary != "member"
                or extra
                or active != row["active"]
            ):
                # Return HTTP 403 Forbidden for out-of-scope member modifications.
                raise HTTPException(
                    403, "Only team reassignment of ordinary members is allowed"
                )
        # Persist the validated department, team, active state, primary role, and sorted extra roles.
        c.execute(
            update(users)
            .where(users.c.id == member_id)
            .values(
                department=d.department,
                team=d.team,
                active=active,
                role=primary,
                extra_roles=sorted(extra),
            )
        )
        # Revoke the modified user's sessions and pairing codes so new permissions/status take effect immediately.
        revoke_access(c, [member_id])
    # Confirm the member update succeeded.
    return {"ok": True}


# Why we need it: Validates the current owner's password confirmation when transferring organisation ownership.
# What it does: Requires a non-empty `password` field under strict schema validation.
class Transfer(Strict):
    # Require the current owner's password before executing irreversible ownership transfer.
    password: str = Field(min_length=1, max_length=256)


# Why we need it: Transfers organisation `owner` status from the current owner to an active administrator.
# What it does: Verifies `ownership.transfer`, rate-limits, confirms password, swaps `owner`/`admin` roles atomically, and revokes both users' sessions.
def transfer(member_id, d, u, req):
    # Ensure only the current owner (holding `ownership.transfer`) can invoke this operation.
    require(u, "ownership.transfer")
    # Rate-limit password attempts on ownership transfer just like login.
    throttle(req)
    # Run the lock, password check, role swap, and session revocation inside one DB transaction.
    with engine.begin() as c:
        # Lock the org and target member row and ensure target is eligible for edits.
        row = locked_accounts(c, u, member_id)
        # Fetch the acting owner's stored password hash from the database.
        password = c.execute(
            select(users.c.password).where(users.c.id == u["id"])
        ).scalar_one()
        # Reject the transfer if the supplied confirmation password does not match.
        if not verify_password(d.password, password):
            # Return HTTP 403 Forbidden on incorrect password.
            raise HTTPException(403, "Incorrect password")
        # Require the recipient to be an active administrator so org control never transfers to an inactive or unprivileged user.
        if not row["active"] or "admin" not in roles(row):
            # Return HTTP 400 Bad Request when the chosen member is not an active admin.
            raise HTTPException(400, "Choose an active administrator")
        # Demote the outgoing owner to `admin` with no residual extra roles.
        c.execute(
            update(users)
            .where(users.c.id == u["id"])
            .values(role="admin", extra_roles=[])
        )
        # Promote the chosen administrator to `owner` and clear any extra roles.
        c.execute(
            update(users)
            .where(users.c.id == member_id)
            .values(role="owner", extra_roles=[])
        )
        # Force both users to re-authenticate so updated ownership claims take effect immediately.
        revoke_access(c, [u["id"], member_id])
    # Confirm ownership transfer completed.
    return {"ok": True}


# Why we need it: Lists active paired device/integration sessions belonging to the authenticated user.
# What it does: Queries non-expired `device` sessions for `u["id"]` and returns their token hash ID, label, and timestamps.
def devices(u):
    # Open a read-only DB connection to inspect the user's paired device tokens.
    with engine.connect() as c:
        # Select active device sessions that have not yet expired.
        q = select(
            sessions.c.token_hash,
            sessions.c.label,
            sessions.c.created,
            sessions.c.expires,
        ).where(
            sessions.c.user_id == u["id"],
            sessions.c.kind == "device",
            sessions.c.expires > ts(),
        )
        # Format each session row using its `token_hash` as the revocable device identifier.
        return [
            {
                "id": x["token_hash"],
                "label": x["label"],
                "created": x["created"],
                "expires": x["expires"],
            }
            for x in c.execute(q).mappings()
        ]


# Why we need it: Allows a user to revoke a paired CLI/IDE/extension device token from the web UI.
# What it does: Deletes the matching `device` session belonging to `u["id"]` and returns `{"ok": True}`.
def revoke(device_id, u):
    # Delete the targeted device session inside a transaction, scoped to `u["id"]` so users can only revoke their own devices.
    with engine.begin() as c:
        # Remove the matching device session row by `token_hash`.
        c.execute(
            delete(sessions).where(
                sessions.c.user_id == u["id"],
                sessions.c.kind == "device",
                sessions.c.token_hash == device_id,
            )
        )
    # Confirm revocation succeeded.
    return {"ok": True}


# Why we need it: Validates the one-time pairing code and client label submitted when enrolling a local integration/device.
# What it does: Enforces token length bounds on `code` and a bounded `label` string.
class PairCode(Strict):
    # Require a sufficiently long cryptographic pairing code.
    code: str = Field(min_length=32, max_length=100)
    # Human-readable label identifying the integration or machine being paired.
    label: str = Field(default="Integration", max_length=120)


# Why we need it: Generates a short-lived one-time pairing code from a web session so a CLI/hook can enrol without a password.
# What it does: Purges expired enrolments, inserts a 5-minute hashed pairing code for `u["id"]`, and returns the plaintext code once.
def pair_code(u):
    # Generate a random one-time pairing secret.
    raw = token()
    # Store the hashed pairing code atomically while pruning stale enrolments.
    with engine.begin() as c:
        # Remove previously expired pairing codes to keep the `enrolments` table clean.
        c.execute(delete(enrolments).where(enrolments.c.expires < ts()))
        # Insert the hashed pairing code with a 300-second (5-minute) expiration.
        c.execute(
            insert(enrolments).values(
                hash=digest(raw), user_id=u["id"], expires=ts() + 300
            )
        )
    # Return the one-time code and its 300-second lifetime to display to the user.
    return {"code": raw, "expires_in_seconds": 300}


# Why we need it: Exchanges a valid one-time pairing code for a long-lived `device` bearer token.
# What it does: Rate-limits, atomically consumes the matching unexpired enrolment row, verifies active user status, and issues a `device` session.
def pair(d, req):
    # Rate-limit pairing attempts per IP to protect short-lived enrolment codes.
    throttle(req)
    # Validate and consume the pairing code inside a single transaction.
    with engine.begin() as c:
        # Look up an unexpired enrolment matching the SHA-256 digest of the submitted code.
        row = (
            c.execute(
                select(enrolments).where(
                    enrolments.c.hash == digest(d.code), enrolments.c.expires > ts()
                )
            )
            .mappings()
            .first()
        )
        # Reject unknown or expired pairing codes.
        if not row:
            # Return HTTP 400 Bad Request.
            raise HTTPException(400, "Invalid or expired pairing code")
        # Delete the enrolment row and inspect `rowcount` so concurrent replays cannot redeem the same code twice.
        used = c.execute(delete(enrolments).where(enrolments.c.hash == row["hash"]))
        # Fail with conflict if a concurrent request consumed the code first.
        if used.rowcount != 1:
            # Return HTTP 409 Conflict.
            raise HTTPException(409, "Code already used")
        # Load the owning user and confirm their account is still active.
        u = (
            c.execute(
                select(users).where(
                    users.c.id == row["user_id"], users.c.active == True
                )
            )
            .mappings()
            .first()
        )
        # Reject pairing if the user account was deleted or deactivated before code redemption.
        if not u:
            # Return HTTP 403 Forbidden.
            raise HTTPException(403, "Account unavailable")
        # Issue and return a 30-day `device` bearer session labeled with `d.label`.
        return issue(c, u, "device", d.label)


# Why we need it: Validates catalogue metadata for a model entry in `routing_policy.json`.
# What it does: Constrains tier, billing type, context limit, capability tags, and evaluation identifier.
class ModelSpec(Strict):
    # Capability tier used by the model router (`small`, `moderate`, or `strong`).
    tier: str = Field(pattern="^(small|moderate|strong)$")
    # Billing mechanism determining whether token savings apply directly.
    billing: str = Field(pattern="^(token|credit|subscription|unknown)$")
    # Maximum supported context window in tokens.
    context_limit: int = Field(gt=0, le=100000000)
    # List of declared model capability flags (e.g., vision, tool use).
    capabilities: list[str] = Field(default_factory=list, max_length=40)
    # Identifier of the benchmark/evaluation backing this model's tier classification.
    evaluation_id: str = Field(min_length=1, max_length=120)


# Why we need it: Validates per-platform routing score cutoffs and pinned router revision in `routing_policy.json`.
# What it does: Ensures `small_max` and `moderate_max` lie in `(0, 1)`, enforces `small_max < moderate_max`, and checks a 40-hex-char git revision.
class RoutingPolicy(Strict):
    # Upper complexity score threshold for routing prompts to `small` models.
    small_max: float = Field(gt=0, lt=1)
    # Upper complexity score threshold for routing prompts to `moderate` models.
    moderate_max: float = Field(gt=0, lt=1)
    # Evaluation suite ID used to calibrate these cutoffs.
    evaluation_id: str = Field(min_length=1, max_length=120)
    # Exact 40-character SHA-1 revision pinning the expected router model artifact.
    router_revision: str = Field(pattern=r"^[0-9a-f]{40}$")

    # Why we need it: Prevents inverted routing thresholds where `moderate_max <= small_max`.
    # What it does: Validates that `moderate_max` is strictly greater than `small_max`.
    @field_validator("moderate_max")
    @classmethod
    def ordered(cls, v, info):
        # Compare `moderate_max` against `small_max` (defaulting to 1 if `small_max` failed earlier validation).
        if v <= info.data.get("small_max", 1):
            # Reject out-of-order cutoffs.
            raise ValueError("Cutoffs must be ordered")
        # Return the validated cutoff.
        return v


# Why we need it: Validates non-negative per-million-token pricing entries in `Settings`.
# What it does: Constrains input, output, optional cached-read, and optional cache-write prices to `[0, 1e6]`.
class Price(Strict):
    # Input token price per million tokens in USD.
    input: float = Field(ge=0, le=1e6)
    # Output token price per million tokens in USD.
    output: float = Field(ge=0, le=1e6)
    # Optional discounted price per million cached input tokens read.
    cached: float | None = Field(default=None, ge=0, le=1e6)
    # Optional price per million tokens written to provider prompt cache.
    write: float | None = Field(default=None, ge=0, le=1e6)


# Why we need it: Validates legacy/central configuration and `routing_policy.json` fields.
# What it does: Defines typed schemas for model rates, budgets, environmental factors, routing flags, model catalogue, and routing policies.
class Settings(Strict):
    # Map of model identifier to unit token pricing.
    rates: dict[str, Price] = Field(default_factory=dict, max_length=200)
    # Optional legacy monthly USD budget cap.
    budget_usd: float | None = Field(default=None, gt=0, le=1e9)
    # Optional custom energy factor in kWh per million tokens.
    kwh_per_million_tokens: float | None = Field(default=None, ge=0, le=1e6)
    # Optional custom grid carbon intensity in kg CO2 per kWh.
    kg_co2_per_kwh: float | None = Field(default=None, ge=0, le=1000)
    # Optional legacy USD-to-INR exchange rate override.
    usd_to_inr: float | None = Field(default=None, gt=0, le=1000)
    # List of model IDs marked as available in configuration.
    available_models: list[str] = Field(default_factory=list, max_length=200)
    # Whether organisation-wide anonymized prompt repetition matching is enabled.
    cross_user_repetition: bool = False
    # Global kill-switch controlling whether model routing recommendations are generated.
    routing_enabled: bool = False
    # Per-platform mapping of model IDs to their `ModelSpec` capability/tier metadata.
    model_catalogue: dict[str, dict[str, ModelSpec]] = Field(
        default_factory=dict, max_length=40
    )
    # Per-platform complexity thresholds and router revision pins.
    routing_policies: dict[str, RoutingPolicy] = Field(
        default_factory=dict, max_length=40
    )


# Why we need it: Validates organisation-level budget, currency, token allowance, and sharing preferences stored in `orgs.config`.
# What it does: Constrains currency literals (`USD`/`INR`), positive numeric budgets/allowances, and legacy `budget_usd` support.
class OrganisationSettings(Strict):
    # Optional monthly token cap enforced strictly as an integer (preventing bool/float coercion).
    monthly_token_allowance: int | None = Field(
        default=None, gt=0, le=10**15, strict=True
    )
    # Display currency for cost views across the dashboard.
    preferred_currency: Literal["USD", "INR"] = "USD"
    # Currency in which `monthly_budget` is denominated.
    budget_currency: Literal["USD", "INR"] = "USD"
    # Optional monthly spend cap using exact Decimal precision.
    monthly_budget: Decimal | None = Field(default=None, gt=0, le=1e9)
    # Opt-in flag allowing anonymized exact/semantic repetition checks across members of the org.
    cross_user_repetition: bool = False
    # Backward compatibility for older clients.
    budget_usd: float | None = Field(default=None, gt=0, le=1e9)


# Why we need it: Validates department-level or team-level budget and token allowance overrides.
# What it does: Accepts `department`, optional `team` (empty string for whole department), currency, budget, and strict integer token cap.
class ScopedBudget(Strict):
    # Target department name for this budget allocation.
    department: str = Field(min_length=1, max_length=120)
    # Target team name, or `""` when the allocation applies to the entire department.
    team: str = Field(default="", max_length=120)
    # Currency in which `monthly_budget` is specified.
    budget_currency: Literal["USD", "INR"] = "USD"
    # Optional monthly spend limit for the department or team.
    monthly_budget: Decimal | None = Field(default=None, gt=0, le=1e9)
    # Optional monthly token allowance enforced strictly as an integer.
    monthly_token_allowance: int | None = Field(default=None, gt=0, le=10**15, strict=True)


# Why we need it: Lists all active org departments/teams and their configured budget/token allocations for the budget manager UI.
# What it does: Requires `budget.manage`, collects distinct user groups and saved `scoped_budgets`, and returns sorted departments, teams, and allocations.
def get_scoped_budgets(u):
    # Enforce `budget.manage` RBAC permission before revealing org budget structure.
    require(u, "budget.manage")
    # Query distinct department/team pairs from users and all saved scoped budget rows for this org.
    with engine.connect() as c:
        # Build the set of `(department, team)` tuples currently present in org membership.
        groups = {(r.department, r.team) for r in c.execute(
            select(users.c.department, users.c.team).where(users.c.org_id == u["org_id"]).distinct()
        )}
        # Load all existing department/team budget allocations configured for the organisation.
        allocations = [dict(r) for r in c.execute(select(scoped_budgets).where(
            scoped_budgets.c.org_id == u["org_id"]
        )).mappings()]
    # Previously configured groups can still be edited or removed after membership changes.
    for row in allocations:
        # Strip internal `org_id` before returning allocation dictionaries to the client.
        row.pop("org_id")
        # Include previously allocated groups so managers can still inspect or clear orphaned budgets.
        groups.add((row["department"], row["team"]))
    # Return sorted unique department names, non-empty `(department, team)` pairs, and allocation rows.
    return {"departments": sorted({d for d, _ in groups}),
            "teams": [{"department": d, "team": t} for d, t in sorted(groups) if t],
            "allocations": allocations}


# Why we need it: Creates, updates, or removes a department-level or team-level budget/token allocation safely.
# What it does: Locks the org row, validates that new targets exist in membership, replaces the scoped budget row if limits are set, and returns refreshed allocations.
def put_scoped_budget(d, u):
    # Enforce `budget.manage` permission before modifying scoped budgets.
    require(u, "budget.manage")
    # Build the composite primary filter identifying this `(org_id, department, team)` allocation.
    key = and_(scoped_budgets.c.org_id == u["org_id"],
               scoped_budgets.c.department == d.department, scoped_budgets.c.team == d.team)
    # Run validation and replacement atomically inside a transaction.
    with engine.begin() as c:
        # Serialise updates to allocations within the organisation.
        c.execute(select(orgs.c.id).where(orgs.c.id == u["org_id"]).with_for_update()).scalar_one()
        # Check whether an allocation already exists for this group (allowing edits/deletes even if empty).
        existing = c.execute(select(scoped_budgets).where(key)).first()
        # Construct membership predicates to verify the department (and optional team) exists when creating a new allocation.
        valid_group = [users.c.org_id == u["org_id"], users.c.department == d.department]
        # Narrow the membership existence check to the specific team when `d.team` is non-empty.
        if d.team:
            # Require at least one user in that specific department and team.
            valid_group.append(users.c.team == d.team)
        # Reject brand-new allocations targeting nonexistent departments or teams.
        if existing is None and c.execute(select(users.c.id).where(*valid_group).limit(1)).first() is None:
            # Return HTTP 404 Not Found.
            raise HTTPException(404, "Department or team not found")
        # Remove any existing allocation row for this key (which also performs deletion when both limits are None).
        c.execute(delete(scoped_budgets).where(key))
        # Insert the replacement allocation row if either a monetary budget or token allowance is specified.
        if d.monthly_budget is not None or d.monthly_token_allowance is not None:
            # Persist the JSON-serialized `ScopedBudget` fields alongside `org_id`.
            c.execute(insert(scoped_budgets).values(org_id=u["org_id"], **d.model_dump(mode="json")))
    # Return the updated full scoped-budgets payload.
    return get_scoped_budgets(u)


# Why we need it: Resolves which budget limit (if any) accurately applies to the current dashboard filter and caller RBAC scope.
# What it does: Prevents applying org or parent budgets to partial/member views, loads matching `scoped_budgets`, and returns `(config, allowed, label)`.
def dashboard_budget(c, u, dept, team, member, conf):
    """Only compare usage to a limit covering the *same complete reporting scope*."""
    # Determine the caller's dashboard visibility scope (`organisation`, `department`, `team`, or `personal`).
    level = scope(u)
    # Never display an org/group budget when filtering by an individual member or viewing in `personal` scope.
    if member or level == "personal":
        # Return original config with `allowed=False` and no budget scope label.
        return conf, False, None
    # For department- or team-scoped callers, ensure any requested `dept` filter matches their own department.
    if level in ("department", "team"):
        # Suppress budget display if querying a different department than the user's own.
        if dept and dept != u["department"]:
            # Return `allowed=False` because the caller cannot view that department's complete scope.
            return conf, False, None
        # Anchor the effective department to the caller's department.
        dept = u["department"]
    # For team-scoped callers, ensure any requested `team` filter matches their own team.
    if level == "team":
        # Suppress budget display if querying a different team than the user's own.
        if team and team != u["team"]:
            # Return `allowed=False` for out-of-scope team filters.
            return conf, False, None
        # Anchor the effective team to the caller's team.
        team = u["team"]
    # Handle unfiltered org-wide views (or team-only filters lacking a department).
    if not dept:
        # A team name may occur in multiple departments. Never apply one team's
        # budget to aggregated usage across different departments.
        if team:
            # Return `allowed=False` when filtering by team without specifying its parent department.
            return conf, False, None
        # Only expose the organisation-level budget when the caller has full `organisation` scope.
        return conf, level == "organisation", "Organisation" if level == "organisation" else None
    # Build a readable scope label for the selected department or `dept / team`.
    label = f"{dept} / {team}" if team else dept
    # Look up an explicit scoped budget row for `(org_id, dept, team)` (using `""` for whole-department budgets).
    row = c.execute(select(scoped_budgets).where(
        scoped_budgets.c.org_id == u["org_id"], scoped_budgets.c.department == dept,
        scoped_budgets.c.team == (team or "")
    )).mappings().first()
    # Do not inherit a parent limit into a partial view.
    scoped = {**conf, "monthly_budget": None, "monthly_token_allowance": None, "budget_usd": None}
    # Populate the scoped limits and USD conversion only if an exact-scope allocation row exists.
    if row:
        # Copy the department/team monetary budget, currency, and token allowance into the view config.
        scoped.update(monthly_budget=row["monthly_budget"], budget_currency=row["budget_currency"],
                      monthly_token_allowance=row["monthly_token_allowance"])
        # Precompute `budget_usd` in USD using current FX rates for downstream summary calculations.
        scoped["budget_usd"] = number(convert(row["monthly_budget"], row["budget_currency"], "USD", conf["fx"]))
    # Return the scoped config, `allowed=True`, and the human-readable scope label.
    return scoped, True, label


# Why we need it: Normalizes persisted `orgs.config` JSON dictionaries into canonical `OrganisationSettings` format with legacy migration.
# What it does: Migrates legacy `budget_usd` into `monthly_budget`/`budget_currency`, filters unknown keys, and validates via Pydantic.
def read_preferences(saved):
    # Copy the saved JSON dict (or start empty if None) to avoid mutating caller state.
    saved = dict(saved or {})
    # Backfill `monthly_budget` from legacy `budget_usd` when upgrading older org configs.
    if "monthly_budget" not in saved:
        # Copy legacy USD budget amount into `monthly_budget`.
        saved["monthly_budget"] = saved.get("budget_usd")
        # Mark legacy budgets as denominated in USD.
        saved["budget_currency"] = "USD"
    # Remove the deprecated `budget_usd` key so only canonical fields remain.
    saved.pop("budget_usd", None)
    # Validate recognized `OrganisationSettings` fields and dump canonical JSON without `budget_usd`.
    return OrganisationSettings.model_validate(
        {k: v for k, v in saved.items() if k in OrganisationSettings.model_fields}
    ).model_dump(mode="json", exclude={"budget_usd"})


# Path to the local central routing policy JSON file co-located with `function.py`.
POLICY_FILE = Path(__file__).with_name("routing_policy.json")


# Why we need it: Loads centrally managed model-routing policy without allowing invalid or missing files to crash requests.
# What it does: Reads and validates `routing_policy.json` fields via `Settings`, falling back to routing disabled on error.
def central_policy():
    # Attempt to read, parse, and schema-validate the central routing policy file.
    try:
        # Load the JSON file contents from disk as UTF-8.
        value = json.loads(POLICY_FILE.read_text(encoding="utf-8"))
        # Validate only the routing-related keys and return them as a plain dict.
        return Settings.model_validate(
            {
                k: v
                for k, v in value.items()
                if k in ("routing_enabled", "model_catalogue", "routing_policies")
            }
        ).model_dump(include={"routing_enabled", "model_catalogue", "routing_policies"})
    # Fall back safely to routing disabled if the file is missing, unreadable, or fails validation.
    except (OSError, ValueError):
        # Return empty catalogues/policies with `routing_enabled=False`.
        return {"routing_enabled": False, "model_catalogue": {}, "routing_policies": {}}


# Why we need it: Assembles the complete runtime configuration for an organisation including currency FX, model rates, and routing policy.
# What it does: Reads `orgs.config`, merges central routing policy, converts `monthly_budget` to USD, and attaches live rates and carbon basis.
def settings(c, u, platform="copilot", input_tokens=None):
    # Fetch the organisation's saved JSON preferences from `orgs`.
    saved = c.execute(
        select(orgs.c.config).where(orgs.c.id == u["org_id"])
    ).scalar_one()
    # Normalize the org preferences into canonical fields.
    conf = read_preferences(saved)
    # Fetch the current USD-to-INR exchange rate metadata.
    fx = get_fx()
    # Combine org preferences, central routing policy, converted USD budget, platform rates, FX, and carbon basis.
    return (
        conf
        | central_policy()
        | {
            "budget_usd": number(
                convert(conf["monthly_budget"], conf["budget_currency"], "USD", fx)
            ),
            "rates": current_rates(platform, ts(), input_tokens),
            "usd_to_inr": fx["rate"] if fx else None,
            "fx": fx,
            "carbon_basis": BASIS,
        }
    )


# Why we need it: Serves the organisation settings view to the web UI while hiding policy-only flags from unauthorized roles.
# What it does: Loads `settings(c, u)` and filters keys, exposing `routing_enabled` and `cross_user_repetition` only to `policy.manage` holders.
def get_settings(u):
    # Open a read-only connection to build the settings payload.
    with engine.connect() as c:
        # Compute full merged settings for the user's organisation.
        conf = settings(c, u)
        # Return public org settings, gating policy-management flags on the `policy.manage` permission.
        return {
            k: conf[k]
            for k in (
                "preferred_currency",
                "budget_currency",
                "monthly_budget",
                "monthly_token_allowance",
                "budget_usd",
                "cross_user_repetition",
                "fx",
                "carbon_basis",
                "routing_enabled",
            )
            if k not in ("routing_enabled", "cross_user_repetition")
            or "policy.manage" in permissions(u)
        }


# Why we need it: Updates organisation currency, budget, token allowance, and cross-user repetition policy with RBAC and consistency checks.
# What it does: Validates policy permissions and legacy budget fields, locks `orgs.config`, updates settings, clears shared prompts on opt-out, and returns updated preferences.
def put_settings(d, u):
    # Extract only the fields explicitly supplied in the PATCH/PUT request body.
    incoming = d.model_dump(mode="json", exclude_unset=True)
    # Require `policy.manage` when toggling organisation-wide cross-user prompt matching.
    if "cross_user_repetition" in incoming:
        # Enforce `policy.manage` permission (raises HTTP 403 if absent).
        require(u, "policy.manage")
    # Translate legacy `budget_usd` updates if provided, rejecting mixed legacy/modern budget fields.
    if "budget_usd" in incoming:
        # Reject requests that mix deprecated `budget_usd` with `monthly_budget` or `budget_currency`.
        if "monthly_budget" in incoming or "budget_currency" in incoming:
            # Return HTTP 422 Unprocessable Entity.
            raise HTTPException(
                422, "Use either legacy USD budget or amount and currency"
            )
        # Normalize legacy `budget_usd` into `monthly_budget` denominated in USD.
        incoming["monthly_budget"] = incoming.pop("budget_usd")
        # Set currency explicitly to USD for legacy payloads.
        incoming["budget_currency"] = "USD"
    # Lock the org row and perform the read-merge-write transactionally.
    with engine.begin() as c:
        # Fetch and row-lock the existing `orgs.config` JSON value.
        saved = c.execute(
            select(orgs.c.config).where(orgs.c.id == u["org_id"]).with_for_update()
        ).scalar_one()
        # Normalize existing stored settings before merging incoming updates.
        old = read_preferences(saved)
        # Require an explicit `monthly_budget` whenever changing `budget_currency` so old amounts aren't silently reinterpreted in a new currency.
        if (
            incoming.get("budget_currency", old["budget_currency"])
            != old["budget_currency"]
            and "monthly_budget" not in incoming
        ):
            # Return HTTP 422 Unprocessable Entity.
            raise HTTPException(
                422, "Provide the budget amount when changing its currency"
            )
        # Merge incoming changes onto existing preferences and validate via `read_preferences`.
        value = read_preferences(old | incoming)
        # If cross-user repetition was disabled (or remains off), purge shared prompt publications immediately.
        if not value["cross_user_repetition"]:
            # Lazy import to avoid circular import between `function` and `execution`.
            from execution import clear_publications

            # Delete shared prompt matching records for this organisation inside the transaction.
            clear_publications(c, u["org_id"])
        # Persist the updated canonical preferences JSON back to `orgs.config`.
        c.execute(update(orgs).where(orgs.c.id == u["org_id"]).values(config=value))
    # Strip `cross_user_repetition` from the response if the caller lacks `policy.manage`.
    if "policy.manage" not in permissions(u):
        # Remove policy-only field from the returned view.
        value.pop("cross_user_repetition", None)
    # Return the saved preferences augmented with the USD-converted `budget_usd` convenience field.
    return value | {
        "budget_usd": number(
            convert(value["monthly_budget"], value["budget_currency"], "USD", get_fx())
        )
    }


# Why we need it: Exposes pricing, FX, and environmental methodology provenance URLs and snapshots to the UI.
# What it does: Returns static and dynamic reference data sources, FX state, carbon basis constants, and central routing status.
def reference(u):
    # Assemble all provenance URLs, snapshot dates, FX rate info, and carbon methodology metadata.
    return {
        "prices_source": "https://docs.github.com/en/copilot/reference/copilot-billing/models-and-pricing",
        "price_snapshot": "2026-12-09",
        "dynamic_prices_source": MODEL_URL,
        "dynamic_price_snapshot": (get_model_prices() or {}).get("date"),
        "fx": get_fx(),
        "carbon_basis": BASIS,
        "energy_source": ENERGY_SOURCE,
        "grid_source": GRID_SOURCE,
        "methodology_source": METHOD_SOURCE,
        "routing_enabled": central_policy()["routing_enabled"],
    }


# Why we need it: Computes the start-of-month UTC epoch timestamp used across monthly budget, dashboard, and carbon queries.
# What it does: Truncates the current UTC `datetime` to day 1 at 00:00:00.000000 and returns its Unix timestamp float.
def month_start():
    # Return UTC midnight on the first day of the current calendar month as Unix seconds.
    return (
        datetime.now(timezone.utc)
        .replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        .timestamp()
    )


# Why we need it: Sanitizes model and tool identifiers from telemetry/hooks to prevent storing paths, secrets, or arbitrary strings.
# What it does: Accepts strings up to 180 chars matching `[A-Za-z0-9_.:@/+-]+`, returning `default` otherwise.
def label(v, default=None):
    # Do not retain paths, command arguments, or arbitrary content in label attributes.
    return (
        v[:180]
        if isinstance(v, str) and re.fullmatch(r"[A-Za-z0-9_.:@/+-]{1,180}", v)
        else default
    )


# Why we need it: Centralizes inserting telemetry, prompt, and tool events with consistent org/user/team attribution.
# What it does: Builds an `events` row dictionary with defaults for `u` merged with `**kw` and inserts it via connection `c`.
def add_event(c, u, **kw):
    # Merge standard authenticated user attribution and defaults with caller-supplied event fields.
    vals = (
        dict(
            id=uid(),
            org_id=u["org_id"],
            user_id=u["id"],
            at=ts(),
            source="copilot-hook",
            kind="prompt",
            failed=False,
            details={},
            dept=u["department"],
            team=u["team"],
            member=u["name"],
        )
        | kw
    )
    # Insert the constructed event row into the `events` table.
    c.execute(insert(events).values(**vals))


# Why we need it: Receives OpenTelemetry (OTLP) JSON or protobuf trace batches from paired devices and records usage, cost, and environmental telemetry.
# What it does: Streams/decompresses up to 16 MB, parses up to 5,000 OTLP spans, estimates USD cost and energy/CO2, upserts local-log cumulative counts, and returns an OTLP response.
async def ingest(req, u):
    # Buffer the incoming request stream with a strict 16 MB size cap to prevent memory exhaustion.
    raw = bytearray()
    # Read request body chunks asynchronously as they arrive.
    async for chunk in req.stream():
        # Append each chunk to the raw payload buffer.
        raw.extend(chunk)
        # Reject payloads exceeding 16 MB immediately during streaming.
        if len(raw) > 16_000_000:
            # Return HTTP 413 Payload Too Large.
            raise HTTPException(413, "Trace batch too large")
    # Decompress (if gzip) and decode the JSON or protobuf OTLP trace batch.
    try:
        # Handle gzip-compressed OTLP payloads while guarding against zip-bomb expansion beyond 16 MB.
        if req.headers.get("content-encoding") == "gzip":
            # Read at most 16,000,001 decompressed bytes to detect oversized uncompressed batches.
            with gzip.GzipFile(fileobj=io.BytesIO(raw)) as f:
                # Decompress up to one byte past the limit so oversized bodies trigger HTTP 413.
                raw = f.read(16_000_001)
        # Enforce the 16 MB cap on the final uncompressed byte length.
        if len(raw) > 16_000_000:
            # Return HTTP 413 Payload Too Large.
            raise HTTPException(413, "Trace batch too large")
        # Detect JSON OTLP encoding from the Content-Type header; otherwise assume binary protobuf.
        isjson = "json" in req.headers.get("content-type", "")
        # Parse JSON trace body directly into a dict when Content-Type indicates JSON.
        if isjson:
            # Decode UTF-8 JSON into a Python dictionary.
            doc = json.loads(raw)
        # Otherwise decode binary OTLP protobuf and convert it into the equivalent dict shape.
        else:
            # Instantiate an empty OTLP ExportTraceServiceRequest protobuf message.
            msg = ExportTraceServiceRequest()
            # Deserialize the binary protobuf bytes into `msg`.
            msg.ParseFromString(bytes(raw))
            # Convert the protobuf message into a plain dictionary expected by `parse_spans`.
            doc = MessageToDict(msg)
        # Extract normalized event rows from all spans in the trace batch.
        rows = list(parse_spans(doc))
        # Bound per-request span count to 5,000 to keep DB transactions fast.
        if len(rows) > 5000:
            # Return HTTP 413 Payload Too Large.
            raise HTTPException(413, "Too many spans")
    # Re-raise explicit HTTP errors (such as 413) without masking them as 400.
    except HTTPException:
        raise
    # Convert malformed gzip, JSON, or protobuf payloads into HTTP 400 Bad Request.
    except Exception:
        # Return HTTP 400 for invalid trace batches.
        raise HTTPException(400, "Invalid OTLP trace payload")
    # Persist all parsed events inside a single DB transaction.
    with engine.begin() as c:
        # Load org settings (unused directly here beyond ensuring org context/consistency).
        conf = settings(c, u)
        # Process each parsed telemetry span row sequentially.
        for row in rows:
            # Identity is derived from login, never from telemetry attributes.
            eid = u["id"] + ":" + row["id"]
            # Sanitize the reported model name, falling back to `"Unknown"` when present but invalid.
            model = label(row["model"], "Unknown") if row["model"] else None
            # Copy core numeric/status telemetry fields into a clean event dict.
            clean = {
                k: row.get(k)
                for k in (
                    "kind",
                    "input_tokens",
                    "output_tokens",
                    "cached_tokens",
                    "cache_write",
                    "duration_ms",
                    "failed",
                )
            }
            # Attach normalized IDs, timestamps, hashed session ID, and whitelisted detail attributes.
            clean.update(
                id=eid,
                source=row["source"],
                at=row["at"].timestamp(),
                model=model,
                trace=row["trace"],
                session=digest(row["session"]) if row["session"] else None,
                details={
                    k: row["details"][k]
                    for k in (
                        "operation",
                        "parent_span",
                        "span_id",
                        "usage_reported",
                        "timestamp_approximate",
                    )
                    if k in row["details"]
                },
            )
            # Sanitize optional tool name attribute when the span represents a tool call.
            if "tool" in row["details"]:
                # Restrict tool label to safe identifier characters, falling back to `"Unknown"`.
                clean["details"]["tool"] = label(row["details"]["tool"], "Unknown")
            # Estimate USD cost, energy (kWh), and carbon emissions (grams CO2) for model inference spans.
            if row["kind"] == "inference":
                # Compute estimated USD cost from model pricing and token counts.
                clean["estimated_usd"] = estimate_usage_cost(clean)
                # Compute proxy energy consumption (kWh) and carbon footprint (kg CO2).
                energy, carbon = proxy(clean)
                # Record the carbon estimation methodology version/basis on the event details.
                clean["details"]["environment_basis"] = BASIS

                # Store estimated energy consumption in kWh.
                clean["energy_kwh"] = energy
                # Convert carbon footprint from kg to grams when available.
                clean["co2_g"] = carbon * 1000 if carbon is not None else None
            # Check whether an event with this deterministic user-scoped span ID already exists.
            old = (
                c.execute(
                    select(events.c.id, events.c.output_tokens, events.c.source).where(
                        events.c.id == eid
                    )
                )
                .mappings()
                .first()
            )
            # Handle duplicate span IDs: update cumulative local-log metrics or ignore unchanged retries.
            if old:
                # Local logs can append updated cumulative counts to the same record.
                if (
                    row["source"].endswith("-local-log")
                    and old["source"] == row["source"]
                    and (
                        old["output_tokens"] is None
                        or (
                            clean["output_tokens"] is not None
                            and clean["output_tokens"] >= old["output_tokens"]
                        )
                    )
                ):
                    # Update token, cost, energy, and CO2 columns when local logs report newer cumulative totals.
                    c.execute(
                        update(events)
                        .where(events.c.id == eid)
                        .values(
                            **{
                                k: clean[k]
                                for k in (
                                    "input_tokens",
                                    "output_tokens",
                                    "cached_tokens",
                                    "cache_write",
                                    "estimated_usd",
                                    "co2_g",
                                    "energy_kwh",
                                )
                                if k in clean
                            }
                        )
                    )
            # Otherwise insert the new telemetry event inside a savepoint to tolerate concurrent exporter retries.
            else:
                # Use a nested savepoint so an IntegrityError on one duplicate row does not abort the whole batch.
                try:
                    # Open a nested transaction (SAVEPOINT) for the single-row insert.
                    with c.begin_nested():
                        # Persist the new telemetry event attributed to user `u`.
                        add_event(c, u, **clean)
                # Ignore primary-key conflicts caused by concurrent duplicate exports.
                except IntegrityError:
                    pass  # concurrent exporter retry
    # Return `{}` for JSON OTLP clients or serialized protobuf `ExportTraceServiceResponse` for protobuf clients.
    return (
        {}
        if isjson
        else Response(
            ExportTraceServiceResponse().SerializeToString(),
            media_type="application/x-protobuf",
        )
    )


# Why we need it: Validates prompt compression requests requiring explicit user consent and bounded prompt length.
# What it does: Restricts `prompt` to `1..compressor.max_chars` characters and requires `consent` to be literally `True`.
class CompressionRequest(Strict):
    # Prompt text to analyze/compress locally without persisting it.
    prompt: str = Field(min_length=1, max_length=compressor.max_chars)
    # Require explicit boolean `True` consent before running compression.
    consent: Literal[True]


# Why we need it: Compresses repetitive boilerplate in prompts on behalf of a paired device without storing prompt text.
# What it does: Delegates compression of `d.prompt` directly to the configured `compressor` instance.
def compress_prompt(d, u):
    # No prompt text is written to the application database or logged by this endpoint.
    return compressor.compress(d.prompt)


# Why we need it: Validates prompt telemetry, embeddings, routing signals, and consent flags sent to `/analyse`.
# What it does: Enforces hash patterns, embedding bounds, token limits, optional routing/semantic text lengths, and finite normalized vector values.
class Analyse(Strict):
    # SHA-256 hex fingerprint of the prompt produced client-side.
    hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    # Algorithm identifier describing the client-supplied embedding vector (`minilm-v2`, `lexical-v1`, or `none`).
    embedding_kind: str = Field(pattern="^(minilm-v2|lexical-v1|none)$")
    # Embedding vector up to 384 dimensions (checked against `embedding_kind` in `analyse`).
    embedding: list[float] = Field(max_length=384)
    # Estimated token count of the original prompt.
    tokens: int = Field(ge=0, le=2_000_000)
    # Estimated token count after client/proposed compression.
    compressed_tokens: int = Field(ge=0, le=2_000_000)
    # Legacy client-reported complexity tier (overwritten server-side by `analyse`).
    tier: str = Field(
        default="unknown",
        pattern="^(unknown|small|simple|moderate|complex|advanced|strong)$",
    )  # legacy metadata ignored for routing
    # Originating client platform identifier (e.g., `copilot`, `claude-code`).
    platform: str = Field(default="unknown", pattern=r"^[a-z0-9_-]{1,60}$")
    # Optional prompt text supplied solely for server-side complexity routing when `routing_consent` is granted.
    routing_text: str | None = Field(default=None, max_length=12000)
    # Indicates whether the client captured full prompt context needed for safe routing.
    routing_context_complete: bool = False
    # Explicit user consent flag allowing transient server-side routing evaluation.
    routing_consent: bool = False
    # Model IDs currently selectable on the user's client platform.
    available_model_ids: list[str] = Field(default_factory=list, max_length=100)
    # Active model ID selected by the user/client prior to recommendations.
    model: str | None = Field(default=None, max_length=180)
    # Whether the prompt passed basic cache eligibility checks.
    cache_eligible: bool = False
    # Whether the client already served this prompt from a local cache hit.
    cache_hit: bool = False
    # Optional client-reported semantic cache cosine score.
    semantic_cache_score: float | None = Field(default=None, ge=0, le=1)
    # Explicit user consent flag for server-side exact/semantic repetition matching.
    matching_consent: bool = False
    # Optional prompt text used strictly for server-side MiniLM encoding when `matching_consent` is enabled.
    semantic_text: str | None = Field(default=None, max_length=100000)
    # Sensitivity flag suppressing embeddings, routing text, and match hashes when `True`.
    sensitive: bool = False
    # Hint indicating large attached context that should not be downgraded by router heuristics.
    context_heavy: bool = False
    # Hint indicating binary/file attachments are present in the turn.
    attachment_hint: bool = False
    # Hint indicating expected output characteristics.
    output_hint: bool = False
    # SHA-256 hex identifier of the client's local coding/chat session.
    session: str = Field(pattern=r"^[0-9a-f]{64}$")

    # Why we need it: Rejects NaN, Inf, or unnormalized outlier coordinates in client embedding vectors.
    # What it does: Verifies every float in `embedding` is finite and within `[-1.01, 1.01]`.
    @field_validator("embedding")
    @classmethod
    def finite_vec(cls, v):
        # Reject any non-finite component or magnitude exceeding unit-norm tolerance.
        if any(not math.isfinite(x) or abs(x) > 1.01 for x in v):
            # Raise a validation error surfaced as HTTP 422.
            raise ValueError("Invalid embedding component")
        # Return the validated embedding list.
        return v


# Why we need it: Computes a keyed HMAC prompt-match digest without crashing if the match key is unavailable or misconfigured.
# What it does: Wraps `prompt_match_digest(scope, value)` and returns `None` on OS, runtime, or value errors.
def safe_match_digest(scope, value):
    # Guard HMAC derivation against missing environment keys or invalid inputs.
    try:
        # Derive the scoped HMAC digest for exact repetition matching.
        return prompt_match_digest(scope, value)
    # Degrade gracefully to `None` (no matching) if key material is absent or invalid.
    except (OSError, RuntimeError, ValueError):
        # Signal to callers that exact/semantic matching is unavailable.
        return None


# Why we need it: Reads an optional operator-calibrated cosine threshold for surfacing semantic repetition findings.
# What it does: Parses `MATCH_SIMILARITY_THRESHOLD` from the environment if finite and in `[0, 1]`, else returns `None`.
def similarity_threshold():
    # No invented universal threshold. An operator may supply a calibrated
    # threshold after evaluating the pinned encoder on representative prompts.
    try:
        # Parse the configured environment threshold as a float.
        value = float(os.environ["MATCH_SIMILARITY_THRESHOLD"])
        # Accept only finite probabilities/cosine bounds in `[0, 1]`.
        return value if math.isfinite(value) and 0 <= value <= 1 else None
    # Return `None` when unset or unparseable so semantic similarity remains advisory-only.
    except (ValueError, KeyError):
        # Disable thresholded semantic findings when uncalibrated.
        return None


# Why we need it: Allows a user to erase their stored prompt-matching fingerprints and vectors on demand.
# What it does: Deletes all `prompts` rows owned by `u` within their organisation and returns the deleted row count.
def delete_matching_history(u):
    # Run the deletion inside a DB transaction scoped strictly to the caller's org and user ID.
    with engine.begin() as c:
        # Delete the caller's stored prompt history rows and capture how many were removed.
        count = c.execute(
            delete(prompts).where(
                prompts.c.org_id == u["org_id"], prompts.c.user_id == u["id"]
            )
        ).rowcount
    # Report the count of deleted history entries.
    return {"deleted": count}


# Why we need it: Persists recommendation findings generated during prompt or tool analysis under a shared review group ID.
# What it does: Assigns a common `review_id` to comparisons, inserts each item into `findings` as `offered`, and returns items with IDs.
def create_findings(c, u, items, session):
    # Collect enriched finding dictionaries including their newly generated DB IDs.
    result = []
    # Share one `review_id` across all findings from this turn so savings reporting avoids double counting.
    review_id = uid()

    # Insert each recommendation item into `findings` and attach its primary key.
    for item in items:
        # Stamp the shared `review_id` onto cost-comparison metadata when present.
        if item.get("comparison"):
            # Link alternative-model/savings estimates from the same turn via `review_id`.
            item["comparison"]["review_id"] = review_id

        # Construct the `findings` table row with initial `"offered"` status.
        row = dict(
            id=uid(),
            org_id=u["org_id"],
            user_id=u["id"],
            at=ts(),
            session=session,
            status="offered",
            kind=item["kind"],
            reason=item["reason"],
            mode=item["mode"],
            comparison=item.get("comparison"),
        )
        # Persist the finding row in the active transaction.
        c.execute(insert(findings).values(**row))
        # Append the finding payload augmented with its generated DB `id` for client decisions.
        result.append(item | {"id": row["id"]})
    # Return the persisted finding payloads.
    return result


# Why we need it: Evaluates an incoming prompt turn for exact/semantic repetition, model routing, budget pressure, and cost-saving findings.
# What it does: Validates features and consent, computes server-side embeddings/routing outside write locks, updates prompt history, and returns currency-formatted findings.
def analyse(d, u):
    # Map each allowed `embedding_kind` to its required vector dimensionality.
    sizes = {"minilm-v2": 384, "lexical-v1": 256, "none": 0}
    # Reject mismatched embedding sizes, impossible compressed counts, or embeddings sent on sensitive prompts.
    if (
        len(d.embedding) != sizes[d.embedding_kind]
        or d.compressed_tokens > d.tokens
        or (d.sensitive and d.embedding_kind != "none")
    ):
        # Return HTTP 400 Bad Request for malformed feature vectors or counts.
        raise HTTPException(400, "Invalid feature dimensions or count")
    # Build metadata excluding transient raw text fields (`routing_text`, `semantic_text`) so text is never persisted.
    meta = d.model_dump(exclude={"routing_text", "semantic_text"})
    # Sanitize the reported model identifier with `label()`.
    meta["model"] = label(d.model)
    # Ignore any legacy client-supplied tier until server-side routing runs.
    meta["tier"] = "unknown"
    # Read policy before inference; do not hold a DB transaction during ML work.
    # Matching consent controls sharing and server-side semantic processing.
    # Member identity is not part of an organisation-wide lookup key.
    # Import `hashlib` to verify submitted `semantic_text` matches the client's `d.hash` fingerprint.
    import hashlib

    # Import privacy check ensuring prompt text contains no disallowed secrets/PII before ML inference.
    from privacy import safe_routing_text

    # Validate `semantic_text` consent, sensitivity, privacy safety, and hash integrity when provided.
    if d.semantic_text is not None:
        # Require non-sensitive matching consent and clean privacy screening before touching semantic text.
        if (
            not d.matching_consent
            or d.sensitive
            or not safe_routing_text(d.semantic_text)
        ):
            # Return HTTP 422 Unprocessable Entity.
            raise HTTPException(
                422, "Semantic text requires non-sensitive matching consent"
            )
        # Recompute canonical SHA-256 fingerprint of `d.semantic_text` to verify integrity with `d.hash`.
        submitted = hashlib.sha256(
            json.dumps(
                d.semantic_text,
                sort_keys=True,
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        # Reject mismatched text/hash pairs so untrusted text cannot poison another hash's history.
        if submitted != d.hash:
            # Return HTTP 422 Unprocessable Entity.
            raise HTTPException(422, "Semantic text and fingerprint do not match")
    # Read routing settings and check existing exact/semantic prompt history in a short read-only connection.
    with engine.connect() as c:
        # Load org settings, central routing policy, and platform token rates for this prompt size.
        routing_conf = settings(c, u, d.platform, d.tokens)
        # Enable org-wide matching only when both user consent and org policy allow it.
        shared = bool(d.matching_consent and routing_conf.get("cross_user_repetition"))
        # Choose an org-wide HMAC scope (anonymous across members) or a per-member private HMAC scope.
        scope = (
            "org:" + u["org_id"] if shared else "member:" + u["org_id"] + ":" + u["id"]
        )
        # Derive the scoped HMAC digest for non-sensitive prompts.
        match_hash = safe_match_digest(scope, d.hash) if not d.sensitive else None
        # Build the base SQL filter matching org and sharing mode.
        match_filter = and_(prompts.c.org_id == u["org_id"], prompts.c.shared == shared)
        # Restrict lookups to the current user's own rows when org-wide sharing is off.
        if not shared:
            # Add `user_id` predicate for private matching.
            match_filter = and_(match_filter, prompts.c.user_id == u["id"])
        # Compute the earliest valid match timestamp within the configured retention window.
        cutoff = ts() - match_history_seconds()
        # Prepare a limit-1 query checking whether an exact match already exists in history.
        exact_query = (
            select(prompts.c.id)
            .where(match_filter, prompts.c.hash == match_hash, prompts.c.at >= cutoff)
            .limit(1)
        )
        # Flag whether an exact fingerprint match was found in the retention window.
        known = bool(match_hash and c.execute(exact_query).first())
        # Check whether a MiniLM semantic vector is already stored for this exact match (avoids re-encoding).
        has_semantic = bool(
            known
            and c.execute(
                select(prompts.c.id)
                .where(
                    match_filter,
                    prompts.c.hash == match_hash,
                    prompts.c.embedding_kind == "minilm-v2",
                    prompts.c.at >= cutoff,
                )
                .limit(1)
            ).first()
        )
    # Exact lookups precede neural inference. Cross-member embeddings come from
    # the centrally provisioned encoder, not untrusted vectors from clients.
    # Start with client-supplied embedding kind and vector (overridden below when matching consent is used).
    kind = d.embedding_kind
    # Hold the embedding vector to store/search.
    embedding = d.embedding
    # When matching consent is granted, discard untrusted client vectors and encode server-side if needed.
    if d.matching_consent:
        # Reset vector metadata until server-side MiniLM encoding succeeds.
        kind = "none"
        # Clear any client-supplied embedding vector.
        embedding = []
        # Encode `semantic_text` on the server only for new non-sensitive prompts lacking an existing semantic vector.
        if match_hash and not has_semantic and d.semantic_text and not d.sensitive:
            # Run the centrally pinned MiniLM encoder outside any DB lock.
            encoded = semantic_encoder.encode(d.semantic_text)
            # Store the server-generated embedding when the encoder is available and succeeds.
            if encoded is not None:
                # Tag the vector as produced by `minilm-v2`.
                kind = "minilm-v2"
                # Retain the 384-dim normalized server embedding.
                embedding = encoded
    # Enforce zero stored/searched vectors on prompts marked sensitive.
    if d.sensitive:
        # Force embedding kind to `"none"`.
        kind = "none"
        # Drop any vector values.
        embedding = []
    # Record the final effective embedding kind in `meta`.
    meta["embedding_kind"] = kind
    # Initialize complexity router score as `None` (no routing score computed).
    score = None
    # Score prompt complexity only when routing is enabled, consented, complete, non-sensitive, lightweight, and policy-backed.
    if (
        not d.cache_hit
        and d.semantic_cache_score is None
        and routing_conf.get("routing_enabled")
        and d.routing_consent
        and d.routing_context_complete
        and not d.sensitive
        and not d.context_heavy
        and not d.attachment_hint
        and d.routing_text
        and d.platform in routing_conf.get("routing_policies", {})
    ):
        # Re-import privacy validator inside routing branch for `routing_text` screening.
        from privacy import safe_routing_text

        # Only invoke the ML router when `routing_text` passes privacy checks.
        if safe_routing_text(d.routing_text):
            # Compute the scalar complexity score `[0, 1]` using the pinned router model.
            score = router.score(d.routing_text)
            # Populate missing unit pricing for candidate models present in both client availability and platform catalogue.
            for candidate in set(d.available_model_ids) & set(
                routing_conf["model_catalogue"].get(d.platform, {})
            ):
                # Fetch candidate model pricing if not already in `routing_conf["rates"]`.
                if candidate not in routing_conf["rates"]:
                    # Look up live/snapshot rate for this candidate model and prompt token size.
                    rate = get_model_price(d.platform, candidate, ts(), d.tokens)
                    # Cache the fetched rate into `routing_conf["rates"]` for `select_model`.
                    if rate:
                        # Store candidate pricing so cost comparisons can rank alternatives accurately.
                        routing_conf["rates"][candidate] = rate
    # Run deterministic model selection given metadata, routing config, complexity score, and router revision.
    routed = select_model(meta, routing_conf, score, router.revision)
    # Attach the recommended tier and routing details onto `meta` if a route recommendation was produced.
    if routed:
        # Record the selected capability tier (`small`/`moderate`/`strong`).
        meta["tier"] = routed["tier"]
        # Save the full recommendation object for `recommendations()`.
        meta["route_recommendation"] = routed
    # Execute final history lookup, nearest-neighbor search, prompt persistence, and finding creation atomically.
    with engine.begin() as c:
        # Re-read org settings inside the write transaction to guard against concurrent policy opt-outs.
        conf = settings(c, u, d.platform, d.tokens)
        # Recompute retention cutoff timestamp for the write transaction.
        cutoff = ts() - match_history_seconds()
        # Ensure the currently active model's rate is loaded in `conf["rates"]` for cost-saving calculations.
        if (
            meta.get("model")
            and (rate := get_model_price(d.platform, meta["model"], ts(), d.tokens))
            is not None
        ):
            # Store the current model's unit price in `conf["rates"]`.
            conf["rates"][meta["model"]] = rate
        # Recheck the setting in the write transaction. A concurrent opt-out
        # must not turn a private submission into shared metadata.
        if shared and not conf.get("cross_user_repetition"):
            # Downgrade back to private member scope if org sharing was disabled concurrently.
            shared = False
            # Recompute the private member scope string.
            scope = "member:" + u["org_id"] + ":" + u["id"]
            # Recompute the member-scoped HMAC digest for non-sensitive prompts.
            match_hash = safe_match_digest(scope, d.hash) if not d.sensitive else None
            # Rebuild the SQL filter for private member-only matching.
            match_filter = and_(
                prompts.c.org_id == u["org_id"],
                prompts.c.shared == False,
                prompts.c.user_id == u["id"],
            )
        # Confirm exact repetition in the authoritative DB table within the retention window.
        exact = bool(
            match_hash
            and c.execute(
                select(prompts.c.id)
                .where(
                    match_filter, prompts.c.hash == match_hash, prompts.c.at >= cutoff
                )
                .limit(1)
            ).first()
        )
        # Build the Redis cache key corresponding to this scope and match digest.
        key = "ar:match:v1:" + scope + ":" + (match_hash or "")
        # Redis is a bounded presence hint, never authoritative for shared
        # history: deletion/revocation must not leave a false positive.
        if match_hash and cache_get(key) and not exact:
            # Evict stale Redis cache hints if the authoritative DB row was deleted or expired.
            try:
                # Delete the stale key when Redis is configured.
                if redis_client:
                    # Remove the outdated Redis entry.
                    redis_client.delete(key)
            # Ignore Redis deletion failures so analysis still completes.
            except Exception:
                pass
        # Initialize the nearest semantic cosine similarity score as `None`.
        nearest = None
        # Search for the closest distinct prompt vector when no exact match was found and an embedding is available.
        if not exact and embedding and match_hash:
            # Use pgvector cosine-distance operator (`<=>`) in PostgreSQL for fast MiniLM nearest-neighbor lookup.
            if engine.dialect.name == "postgresql" and kind == "minilm-v2":
                # Format the embedding float list into a pgvector literal string `[x,y,...]`.
                vec = "[" + ",".join(str(x) for x in embedding) + "]"
                # Build parameterized native pgvector nearest-neighbor SQL excluding the current `match_hash`.
                query = text(
                    "SELECT 1-(semantic_vec <=> CAST(:vec AS vector)) AS score FROM ar_prompts WHERE org_id=:org_id AND shared=:shared AND embedding_kind=:kind AND at>=:cutoff AND semantic_vec IS NOT NULL AND hash<>:hash"
                    + ("" if shared else " AND user_id=:user_id")
                    + " ORDER BY semantic_vec <=> CAST(:vec AS vector) LIMIT 1"
                )
                # Execute the pgvector similarity query with bound parameters.
                result = c.execute(
                    query,
                    dict(
                        vec=vec,
                        org_id=u["org_id"],
                        shared=shared,
                        kind=kind,
                        user_id=u["id"],
                        cutoff=cutoff,
                        hash=match_hash,
                    ),
                ).scalar_one_or_none()
                # Clamp valid finite cosine scores to `[-1.0, 1.0]`.
                if result is not None and math.isfinite(float(result)):
                    # Store the clamped nearest cosine score.
                    nearest = max(-1.0, min(1.0, float(result)))
            # Use an in-Python cosine scan on SQLite or non-MiniLM embeddings.
            else:
                # SQLite development fallback; production MiniLM uses pgvector.
                rows = c.execute(
                    select(prompts.c.embedding)
                    .where(
                        match_filter,
                        prompts.c.embedding_kind == kind,
                        prompts.c.hash != match_hash,
                        prompts.c.at >= cutoff,
                    )
                    .order_by(prompts.c.at.desc())
                ).scalars()
                # Compute the maximum cosine similarity across matching vectors of identical length.
                nearest = max(
                    (cosine(embedding, v) for v in rows if len(v) == len(embedding)),
                    default=None,
                )
        # Load the optional operator-configured similarity threshold.
        threshold = similarity_threshold()
        # Promote `nearest` to an actionable similarity score only for calibrated MiniLM matches meeting `threshold`.
        sim = (
            nearest
            if kind == "minilm-v2"
            and threshold is not None
            and nearest is not None
            and nearest >= threshold
            else None
        )
        # Store one member-owned observation per fingerprint/algorithm. Member
        # ownership is retained for deletion and accounting, not shared lookup.
        if match_hash:
            # Look up whether this member already has a stored prompt record for `(match_hash, kind)`.
            old = c.execute(
                select(prompts.c.id).where(
                    prompts.c.user_id == u["id"],
                    prompts.c.hash == match_hash,
                    prompts.c.embedding_kind == kind,
                )
            ).scalar_one_or_none()
            # Refresh the timestamp when the member already recorded this `(match_hash, kind)` pair.
            if old:
                # Touch `at` to extend the retention window from the latest occurrence.
                c.execute(update(prompts).where(prompts.c.id == old).values(at=ts()))
            # Otherwise insert a new prompt observation row (and populate `semantic_vec` on PostgreSQL).
            else:
                # Generate a unique ID for the new prompt observation row.
                pid = uid()
                # Guard insertion with a savepoint in case concurrent requests race on the same prompt hash.
                try:
                    # Open a nested savepoint around the insert and vector update.
                    with c.begin_nested():
                        # Insert the prompt fingerprint, embedding metadata, and sharing flag.
                        c.execute(
                            insert(prompts).values(
                                id=pid,
                                org_id=u["org_id"],
                                user_id=u["id"],
                                hash=match_hash,
                                embedding_kind=kind,
                                embedding=embedding,
                                at=ts(),
                                shared=shared,
                            )
                        )
                        # Populate the indexed pgvector column when running on PostgreSQL with MiniLM vectors.
                        if engine.dialect.name == "postgresql" and kind == "minilm-v2":
                            # Cast the formatted vector string into the pgvector column for fast ANN queries.
                            c.execute(
                                text(
                                    "UPDATE ar_prompts SET semantic_vec=CAST(:v AS vector) WHERE id=:id"
                                ),
                                {
                                    "v": "["
                                    + ",".join(str(x) for x in embedding)
                                    + "]",
                                    "id": pid,
                                },
                            )
                # Ignore concurrent duplicate-insert race conditions safely.
                except IntegrityError:
                    pass
            # Keep the previous semantic vector available on subsequent exact matches.
            if exact:
                # Refresh timestamps on this user's matching rows (including prior semantic vectors) on exact hits.
                c.execute(
                    update(prompts)
                    .where(
                        match_filter,
                        prompts.c.user_id == u["id"],
                        prompts.c.hash == match_hash,
                    )
                    .values(at=ts())
                )
        # Prune expired prompt observations belonging to the current user beyond the retention cutoff.
        c.execute(
            delete(prompts).where(prompts.c.user_id == u["id"], prompts.c.at < cutoff)
        )
        # Sum month-to-date inference USD spend across the organisation to check budget exceedance.
        spent = (
            c.execute(
                select(func.sum(events.c.estimated_usd)).where(
                    events.c.org_id == u["org_id"],
                    events.c.at >= month_start(),
                    events.c.kind == "inference",
                )
            ).scalar()
            or 0
        )
        # Read the org's configured monthly budget cap (if any).
        budget = conf["monthly_budget"]
        # Convert accumulated USD spend into the org's budget currency for an apples-to-apples check.
        spend_in_budget_currency = convert(
            spent, "USD", conf["budget_currency"], conf["fx"]
        )
        # Determine whether the organisation has reached or exceeded its monthly monetary budget.
        exceeded = (
            budget is not None
            and spend_in_budget_currency is not None
            and spend_in_budget_currency >= Decimal(str(budget))
        )
        # Merge candidate model rates fetched during routing into `conf["rates"]` for savings calculations.
        if routed:
            # Update rate table so `recommendations()` can price the routed alternative model.
            conf["rates"].update(routing_conf["rates"])
        # Generate actionable and advisory optimisation findings for this prompt turn.
        items = recommendations(meta, exact, sim, conf, exceeded)
        # Redact/clarify reason text on org-shared exact hits so no member attribution or content is implied.
        if exact and shared:
            # Update the `exact_repetition` finding message when matched against org-wide history.
            for item in items:
                # Replace private-history wording with privacy-preserving org-history wording.
                if item["kind"] == "exact_repetition":
                    # Set the anonymized organisation-level explanation string.
                    item["reason"] = (
                        "An identical prompt fingerprint was found in the opted-in organisation history. No other member’s content is disclosed."
                    )
        # Surface an advisory-only cosine score when MiniLM found a nearest neighbor without crossing a calibrated threshold.
        if nearest is not None and sim is None and kind == "minilm-v2":
            # Append an advisory semantic candidate note without recommending blind reuse.
            items.append(
                {
                    "kind": "semantic_candidate"
                    if kind == "minilm-v2"
                    else "lexical_candidate",
                    "reason": f"Nearest {kind} candidate cosine: {nearest:.3f}. Advisory only; not an equivalent answer or a reuse recommendation.",
                    "mode": "advisory",
                }
            )
        # Record a metadata-only `prompt` telemetry event (never storing raw prompt text).
        add_event(
            c,
            u,
            kind="prompt",
            source=d.platform + "-hook",
            model=meta["model"],
            session=d.session,
            details={
                "tier": meta["tier"],
                "estimated_prompt_tokens": d.tokens,
                "exact_repetition": exact,
                "similarity": sim,
                "nearest_similarity": nearest,
                "embedding_kind": kind,
                "match_scope": "organisation" if shared else "private",
                "sensitive": d.sensitive,
            },
        )
        # Stamp the originating platform onto each finding's comparison object before persistence.
        for item in items:
            # Attach `platform` if the finding includes a cost comparison block.
            if item.get("comparison"):
                # Record which platform the comparison applies to.
                item["comparison"]["platform"] = d.platform
        # Persist all generated findings as `offered` in the database and collect their IDs.
        result = create_findings(c, u, items, d.session)
    # Warm the Redis exact-match presence cache when an exact match was observed.
    if match_hash and exact:
        # Store the cache hint with the match-history TTL.
        cache_put(key)
    # Return currency-formatted findings, repetition/similarity indicators, and routing recommendation status.
    return {
        "findings": [finding_view(r, conf) for r in result],
        "exact": exact,
        "similarity": sim,
        "nearest_similarity": nearest,
        "match_scope": "organisation" if shared else "private",
        "embedding_kind": kind,
        "currency": conf["preferred_currency"],
        "currency_inr": conf.get("usd_to_inr")
        if conf["preferred_currency"] == "INR"
        else None,
        "routing": {
            "status": "recommended" if routed else "no_change",
            "tier": meta["tier"],
        },
    }


# Why we need it: Validates user/client decision callbacks recording how offered findings were acted upon.
# What it does: Constrains `ids` to 1..30 finding IDs and `decision` to supported acceptance, rejection, or expiry states.
class Decision(Strict):
    # List of `findings.id` values being resolved by this decision batch.
    ids: list[str] = Field(min_length=1, max_length=30)
    # Recorded outcome status replacing `"offered"`.
    decision: str = Field(
        pattern="^(accepted_manual|rejected|expired|accepted_block_requested|accepted_transform_requested|accepted_local_reuse)$"
    )


# Why we need it: Persists the user's or hook's decision on previously offered findings for savings attribution.
# What it does: Updates `findings` owned by `(u["id"], u["org_id"])` from `"offered"` to `d.decision` and returns the updated row count.
def decide(d, u):
    # Apply the status transition atomically inside a transaction.
    with engine.begin() as c:
        # A request to block/transform is not confirmation that the provider applied it.
        r = c.execute(
            update(findings)
            .where(
                findings.c.user_id == u["id"],
                findings.c.org_id == u["org_id"],
                findings.c.id.in_(d.ids),
                findings.c.status == "offered",
            )
            .values(status=d.decision, decision_at=ts())
        )
    # Return how many `offered` findings were transitioned.
    return {"updated": r.rowcount}


# Why we need it: Validates lifecycle and tool-invocation hook telemetry submitted by IDE/CLI integrations.
# What it does: Restricts event `kind`, SHA-256 `session`, optional argument/result hashes, and bounded `tool` name.
class ToolEvent(Strict):
    # Lifecycle hook phase (`tool_pre`, `tool_post`, `tool_failure`, `stop`, or `precompact`).
    kind: str = Field(pattern="^(tool_pre|tool_post|tool_failure|stop|precompact)$")
    # SHA-256 hex identifier linking hook events to a single agent session.
    session: str = Field(pattern=r"^[0-9a-f]{64}$")
    # Optional SHA-256 hash of the tool name + arguments used to detect identical repeated calls.
    hash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    # Optional SHA-256 hash of the tool output used to detect no-progress agent loops.
    result_hash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    # Optional tool name sanitized later via `label()`.
    tool: str | None = Field(default=None, max_length=180)


# Why we need it: Reads tunable thresholds governing tool-loop and repeated-failure detection without hardcoding magic numbers.
# What it does: Parses positive integer environment overrides with safe V0.2.4 defaults for window, history, review, loop, and failure counts.
def tool_loop_policy():
    """Operational controls, not semantic matching rules. Defaults preserve V0.2.4."""
    # Helper parsing a positive integer env var and falling back to `default` if unset, invalid, or <= 0.
    def positive(name, default):
        # Guard against non-integer environment variable values.
        try:
            # Parse the configured value as an integer.
            value = int(os.environ.get(name, str(default)))
            # Accept only strictly positive integers; otherwise fall back to `default`.
            return value if value > 0 else default
        # Return `default` when parsing fails.
        except (ValueError, TypeError):
            # Preserve the baseline operational threshold.
            return default
    # Return the complete threshold dictionary for tool-loop detection.
    return dict(window=positive("TOOL_LOOP_WINDOW_SECONDS", 1800),
                history=positive("TOOL_LOOP_HISTORY_LIMIT", 12),
                review=positive("TOOL_REPEAT_REVIEW_COUNT", 3),
                loop=positive("TOOL_LOOP_REPEAT_COUNT", 2),
                failure=positive("TOOL_FAILURE_REPEAT_COUNT", 2))


# Why we need it: Records tool/lifecycle hook events and flags redundant tool calls, agent loops, retry storms, and context compaction.
# What it does: Inspects recent session tool history within `policy["window"]`, logs the event, creates matching findings, and returns them.
def tool_event(d, u):
    # Load operational lookback window and repeat thresholds.
    policy = tool_loop_policy()
    # Query recent tool outcomes, log the current event, and persist any triggered findings atomically.
    with engine.begin() as c:
        # Fetch recent `tool_post` and `tool_failure` events in this session within the active lookback window.
        previous = (
            c.execute(
                select(events.c.details, events.c.kind)
                .where(
                    events.c.user_id == u["id"],
                    events.c.session == d.session,
                    events.c.kind.in_(["tool_post", "tool_failure"]),
                    events.c.at > ts() - policy["window"],
                )
                .order_by(events.c.at.desc())
                .limit(policy["history"])
            )
            .mappings()
            .all()
        )
        # Count prior calls having both identical argument hash and identical result hash (true no-progress loop).
        repeat = (
            sum(
                x["details"].get("hash") == d.hash
                and x["details"].get("result_hash") == d.result_hash
                for x in previous
            )
            if d.hash and d.result_hash
            else 0
        )
        # Count prior calls with the same argument hash regardless of result hash.
        same_tool = (
            sum(x["details"].get("hash") == d.hash for x in previous) if d.hash else 0
        )
        # Build sanitized metadata details stored with the tool event.
        details = {
            "hash": d.hash,
            "result_hash": d.result_hash,
            "tool": label(d.tool),
            "repeat_count": repeat + 1,
        }
        # Persist the incoming lifecycle/tool event for this user and session.
        add_event(
            c,
            u,
            kind=d.kind,
            session=d.session,
            details=details,
            failed=d.kind == "tool_failure",
        )
        # Collect any loop/retry/compaction findings triggered by this event.
        items = []
        # Warn before running a tool whose identical invocation has already occurred `policy["review"]` times.
        if d.kind == "tool_pre" and same_tool >= policy["review"]:
            # Propose manual denial/review before executing another redundant tool call.
            items.append(
                {
                    "kind": "redundant_tool",
                    "reason": "This tool with identical arguments has run several times. Check whether the state has changed before repeating.",
                    "mode": "manual_tool_deny",
                }
            )
        # Flag an active agent loop after repeated post/failure calls produce identical argument + result hashes.
        if d.kind in ("tool_post", "tool_failure") and repeat >= policy["loop"]:
            # Emit an advisory agent-loop finding.
            items.append(
                {
                    "kind": "agent_loop",
                    "reason": "Repeated tool arguments and result detected; review whether the agent is making progress.",
                    "mode": "advisory",
                }
            )
        # Flag repeated failures for the same tool invocation so users/agents inspect root causes instead of retrying blindly.
        if d.kind == "tool_failure" and same_tool >= policy["failure"]:
            # Emit an advisory retry-optimisation finding.
            items.append(
                {
                    "kind": "retry_optimisation",
                    "reason": "Repeated failure/retry detected. Inspect the underlying error rather than retrying indefinitely.",
                    "mode": "advisory",
                }
            )
        # Surface an advisory reminder whenever the host platform compacts conversation context.
        if d.kind == "precompact":
            # Emit an advisory context-summarisation finding.
            items.append(
                {
                    "kind": "context_summarisation",
                    "reason": "The platform is compacting context. Review retained instructions and necessary history.",
                    "mode": "advisory",
                }
            )
        # Persist generated findings as `offered` and return them to the hook caller.
        return {"findings": create_findings(c, u, items, d.session)}


# Why we need it: Aggregates month-to-date AI spend, token usage, carbon footprint, savings, and recent telemetry for the web dashboard.
# What it does: Queries RBAC-scoped `events` and `findings`, computes budget/forecast/usage balances and insights, redacts cross-user details, and formats currency views.
def dashboard(dept, team, member, u):
    # Open a read-only DB connection to compute all dashboard aggregates and recent lists consistently.
    with engine.connect() as c:
        # Load org currency, budget, and FX settings.
        conf = settings(c, u)
        # Start the SQL event filter with the caller's RBAC scope and current-month cutoff.
        condition = [scope_clause(events, u), events.c.at >= month_start()]
        # Append optional drill-down filters for department, team, and member ID when supplied.
        for key, val in [("dept", dept), ("team", team), ("user_id", member)]:
            # Only filter by non-empty query parameter values.
            if val:
                # Constrain events to the selected slice.
                condition.append(events.c[key] == val)
        # Bounded display only; aggregates computed from all month rows in SQL.
        filt = and_(*condition)
        # Restrict spend, token, and carbon aggregates strictly to model `inference` events.
        native = and_(filt, events.c.kind == "inference")
        # Lazy import to avoid circular module dependency with `execution`.
        from execution import savings

        # Compute confirmed execution savings (such as cache hits) over the filtered inference slice.
        saved = savings(c, native, conf)
        # Aggregate total inference calls, tokens, priced coverage, USD cost, CO2, energy, and carbon coverage in SQL.
        totals = (
            c.execute(
                select(
                    func.count().label("calls"),
                    func.coalesce(
                        func.sum(
                            func.coalesce(events.c.input_tokens, 0)
                            + func.coalesce(events.c.output_tokens, 0)
                        ),
                        0,
                    ).label("tokens"),
                    func.count(events.c.estimated_usd).label("priced_calls"),
                    func.sum(events.c.estimated_usd).label("estimated_usd"),
                    func.sum(events.c.co2_g).label("co2_g"),
                    func.sum(events.c.energy_kwh).label("energy_kwh"),
                    func.count(events.c.co2_g).label("carbon_coverage"),
                ).where(native)
            )
            .mappings()
            .one()
        )
        # Import SQLAlchemy `case` for conditional per-source counting below.
        from sqlalchemy import case

        # Count how many inference calls reported both input and output token counts.
        coverage = c.execute(
            select(func.count()).where(
                native,
                events.c.input_tokens.is_not(None),
                events.c.output_tokens.is_not(None),
            )
        ).scalar_one()
        # Define grouping columns for the per-member/team/department breakdown table.
        group_cols = [events.c.dept, events.c.team, events.c.member, events.c.user_id]
        # Aggregate calls, tokens, USD spend, and CO2 grouped by department, team, and member.
        groups = [
            dict(x)
            for x in c.execute(
                select(
                    *group_cols,
                    func.count().label("calls"),
                    func.sum(
                        func.coalesce(events.c.input_tokens, 0)
                        + func.coalesce(events.c.output_tokens, 0)
                    ).label("tokens"),
                    func.sum(events.c.estimated_usd).label("estimated_usd"),
                    func.sum(events.c.co2_g).label("co2_g"),
                )
                .where(native)
                .group_by(*group_cols)
                .order_by(events.c.dept, events.c.team, events.c.member)
            ).mappings()
        ]
        # Aggregate calls, tokens, USD spend, and CO2 grouped by model name.
        models = [
            dict(x)
            for x in c.execute(
                select(
                    events.c.model,
                    func.count().label("calls"),
                    func.sum(
                        func.coalesce(events.c.input_tokens, 0)
                        + func.coalesce(events.c.output_tokens, 0)
                    ).label("tokens"),
                    func.sum(events.c.estimated_usd).label("estimated_usd"),
                    func.sum(events.c.co2_g).label("co2_g"),
                )
                .where(native)
                .group_by(events.c.model)
            ).mappings()
        ]
        # Count inference calls and telemetry tool calls broken down by telemetry `source` platform.
        sources = [
            dict(x)
            for x in c.execute(
                select(
                    events.c.source,
                    func.sum(case((events.c.kind == "inference", 1), else_=0)).label(
                        "model_calls"
                    ),
                    func.sum(
                        case((events.c.kind == "telemetry_tool", 1), else_=0)
                    ).label("tool_calls"),
                )
                .where(filt)
                .group_by(events.c.source)
            ).mappings()
        ]
        # Fetch the 200 most recent events matching the active filters for the activity feed.
        rows = [
            dict(x)
            for x in c.execute(
                select(events).where(filt).order_by(events.c.at.desc()).limit(200)
            ).mappings()
        ]
        # Build the base filter for month-to-date optimisation `findings` within the caller's RBAC scope.
        fcond = [scope_clause(findings, u), findings.c.at >= month_start()]
        # Narrow findings to the selected member ID if filtered.
        if member:
            # Restrict findings to `user_id == member`.
            fcond.append(findings.c.user_id == member)
        # Narrow findings by department/team membership when `dept` or `team` filters are active.
        if dept or team:
            # Build a subquery of org user IDs matching the requested department/team.
            uq = select(users.c.id).where(users.c.org_id == u["org_id"])
            # Filter the user subquery by department when provided.
            if dept:
                # Match users in `dept`.
                uq = uq.where(users.c.department == dept)
            # Filter the user subquery by team when provided.
            if team:
                # Match users in `team`.
                uq = uq.where(users.c.team == team)
            # Restrict findings to users returned by the department/team subquery.
            fcond.append(findings.c.user_id.in_(uq))
        # Fetch the 200 most recent findings joined with each member's display name.
        frecs = [
            dict(x)
            for x in c.execute(
                select(findings, users.c.name.label("member"))
                .join(users, users.c.id == findings.c.user_id)
                .where(*fcond)
                .order_by(findings.c.at.desc())
                .limit(200)
            ).mappings()
        ]
        
        # Lazy import to compute deduplicated accepted and available recommendation savings.
        from dashboard_savings import recommendation_totals
        # Aggregate deduplicated savings and priced/unpriced review counts across all matching findings.
        recommendation_summary = recommendation_totals(c, findings, fcond)
        # Extract total USD savings from accepted recommendations.
        total_savings = recommendation_summary["accepted"]
        # Extract count of distinct accepted reviews with known pricing.
        priced_reviews = recommendation_summary["accepted_reviews"]
        # Group all matching findings by `(kind, status)` for optimisation funnel counts.
        counts = [
            dict(x)
            for x in c.execute(
                select(findings.c.kind, findings.c.status, func.count().label("count"))
                .where(*fcond)
                .group_by(findings.c.kind, findings.c.status)
            ).mappings()
        ]
        # Fetch visible filter dropdown options (members, departments, teams) permitted by `user_filter(u)`.
        opts = [
            dict(x)
            for x in c.execute(
                select(
                    users.c.id, users.c.name, users.c.department, users.c.team
                ).where(user_filter(u))
            ).mappings()
        ]
        # Count total telemetry tool calls across the filtered month slice.
        tool_count = c.execute(
            select(func.count()).where(filt, events.c.kind == "telemetry_tool")
        ).scalar_one()
        # Count distinct non-null OTLP trace IDs across the filtered slice.
        trace_count = c.execute(
            select(func.count(func.distinct(events.c.trace))).where(
                filt, events.c.trace.is_not(None)
            )
        ).scalar_one()
        # Count failed model inference calls in the filtered slice.
        failed = c.execute(
            select(func.count()).where(native, events.c.failed == True)
        ).scalar_one()
        # Resolve the exact-scope budget limit (org, dept, or dept/team) if the caller is allowed to see it.
        budget_conf, allowed, budget_scope = dashboard_budget(c, u, dept, team, member, conf)
    # Build the top-level summary dictionary combining SQL aggregates, coverage counts, budget, and FX metadata.
    summary = dict(totals) | {
        "token_coverage": coverage,
        "telemetry_tool_calls": tool_count,
        "failed_calls": failed,
        "trace_groups": trace_count,
        "budget": budget_conf.get("budget_usd") if allowed else None,
        "budget_scope": budget_scope,
        "forecast": None,
        "co2_kg": totals["co2_g"] / 1000 if totals["co2_g"] is not None else None,
        "currency_inr": conf.get("usd_to_inr"),
        "fx": conf.get("fx"),
        "carbon_basis": BASIS,
    }
    # Capture current UTC datetime for month-length projection and renewal date math.
    now = datetime.now(timezone.utc)
    # Compute elapsed days since the start of the UTC month.
    elapsed = (ts() - month_start()) / 86400
    # Default forecast status depending on whether any priced calls exist yet.
    summary["forecast_status"] = (
        "no_priced_usage" if not summary["priced_calls"] else "insufficient_history"
    )
    # Linearly extrapolate end-of-month USD spend once at least 1 full day of priced history exists.
    if (
        summary["priced_calls"]
        and summary["estimated_usd"] is not None
        and elapsed >= 1
    ):
        # Project daily average spend across the total number of days in the current UTC month.
        summary["forecast"] = (
            summary["estimated_usd"]
            / elapsed
            * calendar.monthrange(now.year, now.month)[1]
        )
        # Mark the forecast `"partial"` if some model calls lacked pricing, else `"estimated"`.
        summary["forecast_status"] = (
            "partial" if summary["priced_calls"] < summary["calls"] else "estimated"
        )
    # Restrict finance-only roles (without `policy.manage`) from viewing other users' non-inference hook/tool rows.
    if roles(u) & {"finance", "finance_manager"} and "policy.manage" not in permissions(
        u
    ):
        # Keep all inference billing rows plus the finance user's own events.
        rows = [r for r in rows if r["kind"] == "inference" or r["user_id"] == u["id"]]
    # Format timestamps and redact private session/trace/hash details on other members' events.
    for row in rows:
        # Convert epoch seconds into an ISO-8601 UTC timestamp string.
        row["at"] = datetime.fromtimestamp(row["at"], timezone.utc).isoformat()
        # Strip internal `org_id` from event payloads.
        row.pop("org_id", None)
        # Hide detailed attributes, session IDs, and trace IDs belonging to other organisation members.
        if row["user_id"] != u["id"]:
            # Blank out event details for other users.
            row["details"] = {}
            # Redact other users' session identifiers.
            row["session"] = None
            # Redact other users' trace identifiers.
            row["trace"] = None
        # Attach the organisation display name to each event row.
        row["org"] = u["organisation"]
        # Always strip raw prompt/result hashes from event details before returning to the UI.
        row["details"] = {
            k: v for k, v in row["details"].items() if k not in ("hash", "result_hash")
        }
    # Format timestamps and redact other members' private finding details.
    for row in frecs:
        # Convert epoch seconds into an ISO-8601 UTC timestamp string.
        row["at"] = datetime.fromtimestamp(row["at"], timezone.utc).isoformat()
        # Strip internal `org_id` from finding payloads.
        row.pop("org_id", None)
        # Redact private details, session IDs, and trace IDs when viewing another member's finding.
        if row["user_id"] != u["id"]:
            # Clear finding details for other users.
            row["details"] = {}
            # Redact other users' session identifiers.
            row["session"] = None
            # Redact other users' trace identifiers.
            row["trace"] = None
    # Attach the organisation display name to each grouped usage row.
    for g in groups:
        # Stamp `org` onto the group summary dict.
        g["org"] = u["organisation"]
    # Decisions remain estimates; reporting deduplicates alternatives per review/session.
    # Import usage-balance helper to format remaining budget and token allowance status.
    from currency import usage_balance

    # Convert summary spend, budget, and forecast fields into the org's `preferred_currency`.
    summary = budget_view(summary, budget_conf, allowed)
    # Compute the first moment of next UTC month as the budget/allowance renewal timestamp.
    renewal = now.replace(
        year=now.year + (now.month == 12),
        month=now.month % 12 + 1,
        day=1,
        hour=0,
        minute=0,
        second=0,
        microsecond=0,
    )
    # Attach normalized monetary and token-allowance remaining-balance metrics to `summary`.
    summary["usage_balance"] = usage_balance(
        summary, budget_conf, allowed, renewal.isoformat()
    )
    # Expose `currency_inr` only when the preferred display currency is INR.
    summary["currency_inr"] = (
        conf.get("usd_to_inr") if conf["preferred_currency"] == "INR" else None
    )
    # Build human-readable summary insights highlighting coverage gaps, top cost/token models, and failures.
    insights = []
    # Only generate usage insights when at least one model inference call was recorded this month.
    if summary["calls"]:
        # Warn when unpriced calls make total expenditure incomplete.
        if summary["priced_calls"] < summary["calls"]:
            # Append pricing-coverage caveat insight.
            insights.append(
                f"Pricing covers {summary['priced_calls']} of {summary['calls']} model calls; expenditure is incomplete."
            )
        # Filter models that have known estimated USD cost.
        priced = [m for m in models if m["estimated_usd"] is not None]
        # Highlight the single highest-cost model and its percentage share of estimated spend.
        if priced and summary.get("estimated_usd") and summary["estimated_usd"] > 0:
            # Identify the model with maximum estimated USD cost.
            top = max(priced, key=lambda m: m["estimated_usd"])
            # Append cost-concentration insight.
            insights.append(
                f"{top['model'] or 'Unknown model'} accounts for {100 * top['estimated_usd'] / summary['estimated_usd']:.1f}% of known estimated cost. Review its workload and suitable lower-cost alternatives."
            )
        # Highlight the highest-token model and its share of reported tokens.
        if summary["tokens"] and models:
            # Identify the model with the largest token volume.
            top = max(models, key=lambda m: m["tokens"] or 0)
            # Append token-concentration insight.
            insights.append(
                f"{top['model'] or 'Unknown model'} accounts for {100 * (top['tokens'] or 0) / summary['tokens']:.1f}% of reported tokens. Review unnecessary context and repeated work."
            )
        # Surface a warning whenever one or more model calls failed during the month.
        if summary["failed_calls"]:
            # Append failure-count insight.
            insights.append(
                f"{summary['failed_calls']} model calls failed. Review repeated failures before retrying."
            )
    # Return the complete dashboard payload with currency-converted views and optimisation metrics.
    return {
        "summary": summary,
        "insights": insights,
        "groups": [cost_view(r, conf) for r in groups],
        "models": [cost_view(r, conf) for r in models],
        "platforms": sources,
        "events": [cost_view(r, conf) for r in rows],
        "findings": [finding_view(r, conf) for r in frecs],
        "finding_counts": counts,
        "optimization_performance": {
            "visible": True,
            "opportunities": sum(x["count"] for x in counts),
            "accepted": sum(
                x["count"] for x in counts if x["status"].startswith("accepted_")
            ),
            "estimated_savings": number(
                convert(
                    total_savings,
                    "USD",
                    conf["preferred_currency"],
                    conf["fx"]
                )
            ),

            "available_savings": number(convert(recommendation_summary["available"], "USD", conf["preferred_currency"], conf["fx"])),
            "available_reviews": recommendation_summary["available_reviews"],
            "unpriced_offers": recommendation_summary["unpriced_offers"],
            "priced_reviews": priced_reviews,
            "currency": conf["preferred_currency"],
        },
        "options": opts,
        "confirmed_savings": saved,
        "organisation": u["organisation"],
    }


# Why we need it: Generates daily, weekly, or monthly environmental (energy/CO2) and cost breakdowns within the caller's RBAC scope.
# What it does: Queries scoped inference aggregates by model, UTC day trend, department, and org/personal shares, returning currency-formatted report data.
def carbon_report(period, dept, team, member, u):
    """All inference aggregates within an authorised scope; only history is bounded."""
    # Import SQLAlchemy integer cast types for dialect-portable UTC day bucketing.
    from sqlalchemy import Integer, cast

    # Validate that the requested reporting period is one of the three supported intervals.
    if period not in ("daily", "weekly", "monthly"):
        # Return HTTP 422 Unprocessable Entity for unsupported periods.
        raise HTTPException(422, "Invalid reporting period")
    # Anchor the upper time bound to the current UTC epoch timestamp.
    end = ts()
    # Compute the interval start timestamp: month start for monthly, or rolling 1-day / 7-day window.
    start = (
        month_start()
        if period == "monthly"
        else end - 86400 * (1 if period == "daily" else 7)
    )
    # Build the base RBAC-scoped inference filter over `[start, end]`.
    base = and_(
        scope_clause(events, u),
        events.c.kind == "inference",
        events.c.at >= start,
        events.c.at <= end,
    )
    # Copy base conditions and append any requested department, team, or member drill-down filters.
    conditions = [base]
    # Add optional `dept`, `team`, and `user_id` filters when provided.
    for key, val in [("dept", dept), ("team", team), ("user_id", member)]:
        # Include non-empty filter criteria.
        if val:
            # Constrain query to the specified slice.
            conditions.append(events.c[key] == val)
    # Combine base RBAC conditions and optional slice filters into one SQL predicate.
    scoped = and_(*conditions)

    # Why we need it: Reuses the exact same SQL aggregation column list across overall summary, model, daily trend, and department queries.
    # What it does: Returns a fresh list of SQLAlchemy column expressions for calls, coverage, CO2, energy, USD spend, and token sums.
    def metrics():
        # Build aggregate expressions fresh per query so SQLAlchemy labels don't collide across statements.
        return [
            func.count().label("calls"),
            func.count(events.c.co2_g).label("carbon_coverage"),
            func.count(events.c.energy_kwh).label("energy_coverage"),
            func.count(events.c.estimated_usd).label("priced_calls"),
            func.sum(events.c.co2_g).label("co2_g"),
            func.sum(events.c.energy_kwh).label("energy_kwh"),
            func.sum(events.c.estimated_usd).label("estimated_usd"),
            func.coalesce(
                func.sum(
                    func.coalesce(events.c.input_tokens, 0)
                    + func.coalesce(events.c.output_tokens, 0)
                ),
                0,
            ).label("tokens"),
            func.sum(events.c.input_tokens).label("input_tokens"),
            func.sum(events.c.output_tokens).label("output_tokens"),
            func.sum(events.c.cached_tokens).label("cached_tokens"),
            func.count(events.c.input_tokens).label("input_coverage"),
            func.count(events.c.output_tokens).label("output_coverage"),
            func.count(events.c.cached_tokens).label("cached_coverage"),
        ]

    # Positive Unix seconds. Integer division yields UTC day buckets on PostgreSQL and SQLite.
    day = cast(func.floor(events.c.at / 86400), Integer).label("day")
    # Execute all carbon report queries in one read-only connection.
    with engine.connect() as c:
        # Load org currency and FX preferences for formatting monetary fields.
        conf = settings(c, u)
        # Compute overall environmental and token totals for the filtered slice.
        summary = dict(c.execute(select(*metrics()).where(scoped)).mappings().one())
        # Aggregate environmental and cost metrics grouped alphabetically by model.
        by_model = [
            dict(r)
            for r in c.execute(
                select(events.c.model, *metrics())
                .where(scoped)
                .group_by(events.c.model)
                .order_by(events.c.model)
            ).mappings()
        ]
        # Aggregate daily environmental and cost metrics ordered chronologically by UTC day bucket.
        trend = [
            dict(r)
            for r in c.execute(
                select(day, *metrics()).where(scoped).group_by(day).order_by(day)
            ).mappings()
        ]
        # Aggregate environmental and cost metrics grouped alphabetically by department.
        departments = [
            dict(r)
            for r in c.execute(
                select(events.c.dept, *metrics())
                .where(scoped)
                .group_by(events.c.dept)
                .order_by(events.c.dept)
            ).mappings()
        ]
        # Collect sorted unique department names from both visible users and recorded events.
        department_options = sorted(
            set(c.execute(select(users.c.department).where(user_filter(u))).scalars())
            | set(c.execute(select(events.c.dept).where(base).distinct()).scalars())
        )
        # Select only non-sensitive inference columns for the bounded 200-row history table.
        fields = [
            events.c.id,
            events.c.at,
            events.c.member,
            events.c.model,
            events.c.source,
            events.c.input_tokens,
            events.c.output_tokens,
            events.c.cached_tokens,
            events.c.energy_kwh,
            events.c.co2_g,
            events.c.estimated_usd,
        ]
        # Fetch the 200 most recent inference events in the filtered period.
        history = [
            dict(r)
            for r in c.execute(
                select(*fields).where(scoped).order_by(events.c.at.desc()).limit(200)
            ).mappings()
        ]
        # Organisation-wide aggregates are visible only to roles with that existing permission.
        # Initialize org and personal CO2 percentage shares as `None` unless permitted and fully covered.
        org_share = None
        # Hold the caller's personal share of total organisation CO2 emissions.
        personal_share = None
        # Compute org-wide percentage shares only when the caller holds `organisation` scope.
        if scope(u) == "organisation":
            # Query unfiltered organisation-wide carbon totals for the period.
            org = dict(c.execute(select(*metrics()).where(base)).mappings().one())
            # Query the caller's own carbon totals for the same period.
            personal = dict(
                c.execute(select(*metrics()).where(base, events.c.user_id == u["id"]))
                .mappings()
                .one()
            )
            # Only compute percentage shares when every org call has non-zero carbon coverage so shares aren't misleading.
            if (
                org["co2_g"] is not None
                and org["co2_g"] > 0
                and org["carbon_coverage"] == org["calls"]
            ):
                # Compute filtered slice's percentage share of total org CO2 when slice coverage is complete.
                if (
                    summary["carbon_coverage"] == summary["calls"]
                    and summary["co2_g"] is not None
                ):
                    # Express filtered slice emissions as a percentage of org total.
                    org_share = 100 * summary["co2_g"] / org["co2_g"]
                # Compute caller's personal percentage share of total org CO2 when personal coverage is complete.
                if (
                    personal["carbon_coverage"] == personal["calls"]
                    and personal["co2_g"] is not None
                ):
                    # Express caller's personal emissions as a percentage of org total.
                    personal_share = 100 * personal["co2_g"] / org["co2_g"]
    # Format each history row's epoch timestamp into an ISO-8601 UTC string.
    for r in history:
        # Convert Unix seconds to UTC ISO timestamp.
        r["at"] = datetime.fromtimestamp(r["at"], timezone.utc).isoformat()
    # Convert integer UTC day bucket numbers into `YYYY-MM-DD` date strings for trend charts.
    for r in trend:
        # Pop the raw integer `day` key and emit an ISO calendar date string.
        r["date"] = (
            datetime.fromtimestamp(r.pop("day") * 86400, timezone.utc)
            .date()
            .isoformat()
        )
    # Return the structured carbon report with currency-formatted cost fields and methodology metadata.
    return {
        "period": period,
        "start": datetime.fromtimestamp(start, timezone.utc).isoformat(),
        "end": datetime.fromtimestamp(end, timezone.utc).isoformat(),
        "summary": cost_view(summary, conf),
        "models": [cost_view(r, conf) for r in by_model],
        "trend": [cost_view(r, conf) for r in trend],
        "departments": [cost_view(r, conf) for r in departments],
        "department_options": department_options,
        "history": [cost_view(r, conf) for r in history],
        "history_limit": 200,
        "organisation_share_percent": org_share,
        "personal_share_percent": personal_share,
        "carbon_basis": BASIS,
        "currency": conf["preferred_currency"],
        "fx": conf["fx"],
        "confirmed_carbon_savings": None,
    }


# Why we need it: Exposes a liveness/readiness health-check payload verifying DB connectivity and ML/FX/matching subsystem state.
# What it does: Runs `SELECT 1` against the database and reports status flags for dialect, FX, routing, compression, and prompt matching.
def health():
    # Execute a lightweight DB ping to confirm database connectivity.
    with engine.connect() as c:
        # Run a trivial `SELECT 1` probe.
        c.execute(text("SELECT 1"))
    # Return component readiness statuses without exposing secrets or sensitive configuration values.
    return {
        "status": "ok",
        "database": engine.dialect.name,
        "reference_fx_ready": get_fx() is not None,
        "routing_policy_enabled": central_policy()["routing_enabled"],
        "router": {"ready": router.model is not None, "revision": router.revision},
        "compression": compressor.status(),
        "matching": {
            "key_ready": safe_match_digest("health", "probe") is not None,
            "semantic_ready": semantic_encoder.model is not None,
            "revision": semantic_encoder.revision,
            "review_threshold": similarity_threshold(),
        },
    }
