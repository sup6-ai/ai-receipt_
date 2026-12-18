"""AI Receipt server. Native telemetry only; no model requests are proxied."""

import calendar
import gzip
import io
import json
import math
import os
import re
import threading
from collections import deque
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Literal

from currency import budget_view, convert, cost_view, finding_view, number
from environment import BASIS, ENERGY_SOURCE, GRID_SOURCE, METHOD_SOURCE, proxy
from fastapi import Depends, HTTPException, Request
from fastapi.responses import Response
from google.protobuf.json_format import MessageToDict
from hybrid_compression import compressor
from model_router import router, semantic_encoder
from model_selection import select_model
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
    ExportTraceServiceResponse,
)
from optimisation import cosine, recommendations
from price import current_rates, estimate_usage_cost, get_model_price
from pydantic import BaseModel, ConfigDict, Field, field_validator
from reference_data import MODEL_URL, get_fx, get_model_prices
from security import digest, password_hash, prompt_match_digest, token, verify_password
from sqlalchemy import and_, delete, func, insert, select, text, update
from sqlalchemy.exc import IntegrityError
from store import (
    engine,
    enrolments,
    events,
    findings,
    invites,
    match_history_seconds,
    orgs,
    prompts,
    sessions,
    ts,
    uid,
    users,
)
from telemetry import parse_spans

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

try:
    import redis

    redis_client = (
        redis.Redis.from_url(
            os.environ["REDIS_URL"], decode_responses=True, socket_timeout=1
        )
        if os.getenv("REDIS_URL")
        else None
    )
except ImportError:
    redis_client = None


def cache_get(k):
    if redis_client:
        try:
            return redis_client.get(k)
        except Exception:
            pass


def cache_put(k):
    if redis_client:
        try:
            redis_client.setex(k, match_history_seconds(), "1")
        except Exception:
            pass


class Strict(BaseModel):
    model_config = ConfigDict(
        extra="forbid", str_strip_whitespace=False, allow_inf_nan=False
    )


class Login(Strict):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=256)
    kind: str = Field(default="web", pattern="^(web|device)$")
    label: str = Field(default="Browser", max_length=120)

    @field_validator("email")
    @classmethod
    def email_format(cls, v):
        v = v.strip().lower()
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", v):
            raise ValueError("Enter a valid email address")
        return v


class Register(Login):
    password: str = Field(min_length=12, max_length=256)
    name: str = Field(min_length=1, max_length=120)
    organisation: str | None = Field(default=None, min_length=1, max_length=120)
    invite: str | None = Field(default=None, max_length=100)


class Invite(Strict):
    email: str = Field(min_length=3, max_length=254)
    department: str = Field(min_length=1, max_length=120)
    team: str = Field(min_length=1, max_length=120)

    @field_validator("email")
    @classmethod
    def email_format(cls, v):
        return Login.email_format(v)


class MemberChange(Strict):
    department: str = Field(min_length=1, max_length=120)
    team: str = Field(min_length=1, max_length=120)
    active: bool = True
    role: str | None = Field(
        default=None,
        pattern="^(member|finance|finance_manager|department_head|team_lead|admin)$",
    )
    extra_roles: list[str] | None = None


# Lightweight per-IP rate limiting. Shared Redis counters when available; otherwise per process.
_attempts = {}
_lock = threading.Lock()


def throttle(req):
    ip = req.client.host if req.client else "unknown"
    key = "ar:auth:" + digest(ip) + ":" + str(int(ts() / 60))
    if redis_client:
        try:
            with redis_client.pipeline() as p:
                p.incr(key)
                p.expire(key, 120)
                n = p.execute()[0]
            if n > 20:
                raise HTTPException(
                    429, "Too many authentication attempts; try again in a minute"
                )
            return
        except HTTPException:
            raise
        except Exception:
            pass
    with _lock:
        now = ts()
        q = _attempts.setdefault(ip, deque())
        while q and q[0] < now - 60:
            q.popleft()
        if len(q) >= 20:
            raise HTTPException(
                429, "Too many authentication attempts; try again in a minute"
            )
        q.append(now)
        if len(_attempts) > 5000:
            for k in list(_attempts):
                if not _attempts[k] or _attempts[k][-1] < now - 60:
                    _attempts.pop(k, None)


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


def public_user(u):
    return {k: u[k] for k in PUBLIC_FIELDS} | dict(
        extra_roles=u.get("extra_roles") or [],
        permissions=sorted(permissions(u)),
        scope=scope(u),
        member_scope=scope(u, "members"),
    )


def issue(c, u, kind, label):
    raw = token()
    now = ts()
    expires = now + (30 * 86400 if kind == "device" else 12 * 3600)
    c.execute(delete(sessions).where(sessions.c.expires < now))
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
    org = c.execute(select(orgs.c.name).where(orgs.c.id == u["org_id"])).scalar_one()
    return {
        "token": raw,
        "expires": expires,
        "user": public_user(u) | {"organisation": org},
    }


from fastapi.security import HTTPBearer


def auth(req: Request, _bearer=Depends(HTTPBearer(auto_error=False))):
    raw = req.headers.get("authorization", "")
    if not raw.startswith("Bearer ") or len(raw) > 200:
        raise HTTPException(401, "Sign in required")
    h = digest(raw[7:])
    now = ts()
    with engine.connect() as c:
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
    if not row:
        raise HTTPException(401, "Session expired or revoked")
    return dict(row)


def web_user(u=Depends(auth)):
    if u["session_kind"] != "web":
        raise HTTPException(403, "Browser session required")
    return u


def manager(u=Depends(web_user)):
    if scope(u, "members") == "personal":
        raise HTTPException(403, "Member management permission required")
    return u


def budget_manager(u=Depends(web_user)):
    require(u, "budget.manage")
    return u


def device(u=Depends(auth)):
    if u["session_kind"] != "device":
        raise HTTPException(403, "Device session required")
    return u


def register(d, req):
    throttle(req)
    if not d.name.strip() or (
        d.organisation is not None and not d.organisation.strip()
    ):
        raise HTTPException(400, "Name cannot be blank")
    if bool(d.invite) == bool(d.organisation):
        raise HTTPException(400, "Use either an invitation or a new organisation name")
    try:
        with engine.begin() as c:
            if d.invite:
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
                if not inv:
                    raise HTTPException(400, "Invalid or expired invitation")
                result = c.execute(delete(invites).where(invites.c.hash == inv["hash"]))
                if result.rowcount != 1:
                    raise HTTPException(409, "Invitation already used")
                oid, dep, team, role = (
                    inv["org_id"],
                    inv["department"],
                    inv["team"],
                    "member",
                )
            else:
                oid, dep, team, role = (
                    uid(),
                    "Administration",
                    "Administrators",
                    "owner",
                )
                c.execute(
                    insert(orgs).values(id=oid, name=d.organisation.strip(), config={})
                )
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
            c.execute(insert(users).values(**u))
            return issue(c, u, d.kind, d.label)
    except IntegrityError:
        raise HTTPException(409, "Account already exists or invitation cannot be used")


def login(d, req):
    throttle(req)
    with engine.begin() as c:
        u = c.execute(select(users).where(users.c.email == d.email)).mappings().first()
        if not u or not verify_password(d.password, u["password"]) or not u["active"]:
            raise HTTPException(401, "Invalid credentials")
        return issue(c, u, d.kind, d.label)


def me(u):
    return public_user(u) | {
        "organisation": u["organisation"],
        "session_kind": u["session_kind"],
    }


def logout(u):
    with engine.begin() as c:
        c.execute(delete(sessions).where(sessions.c.token_hash == u["token_hash"]))
    return {"ok": True}


def invite(d, u):
    check_destination(u, d)
    raw = token()
    with engine.begin() as c:
        if c.execute(select(users.c.id).where(users.c.email == d.email)).first():
            raise HTTPException(409, "Email already registered")
        c.execute(
            delete(invites).where(
                invites.c.org_id == u["org_id"], invites.c.email == d.email
            )
        )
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
    return {"invite": raw, "expires_in_days": 7, "email": d.email}


def members(u):
    with engine.connect() as c:
        return [
            public_user(x)
            for x in c.execute(
                select(users)
                .where(user_filter(u, "members"))
                .order_by(users.c.department, users.c.team, users.c.name)
            ).mappings()
        ]


def locked_accounts(c, u, member_id):
    # Serialize edits and recheck permissions after acquiring the organisation lock.
    c.execute(select(orgs.c.id).where(orgs.c.id == u["org_id"]).with_for_update())
    actor = c.execute(select(users).where(users.c.id == u["id"])).mappings().one()
    if (
        not actor["active"]
        or roles(actor) != roles(u)
        or actor["team"] != u["team"]
        or actor["department"] != u["department"]
    ):
        raise HTTPException(403, "Sign in again")
    row = (
        c.execute(
            select(users)
            .where(user_filter(actor, "members"), users.c.id == member_id)
            .with_for_update()
        )
        .mappings()
        .first()
    )
    if not row:
        raise HTTPException(404, "Member not found")
    if member_id == u["id"] or row["role"] == "owner":
        raise HTTPException(403, "Protected account")
    return row


def revoke_access(c, ids):
    c.execute(delete(sessions).where(sessions.c.user_id.in_(ids)))
    c.execute(delete(enrolments).where(enrolments.c.user_id.in_(ids)))


def change_member(member_id, d, u):
    with engine.begin() as c:
        row = locked_accounts(c, u, member_id)
        check_destination(u, d)
        primary = d.role or row["role"]
        extra = set(
            d.extra_roles if d.extra_roles is not None else row["extra_roles"] or []
        )
        if extra - (set(GRANTS) - {"owner", "member"}) or primary in extra:
            raise HTTPException(422, "Invalid additional roles")
        if "admin" in (roles(row) | {primary} | extra):
            require(u, "admins.manage")
        active = d.active if "active" in d.model_fields_set else row["active"]
        if scope(u, "members") != "organisation":
            require(u, "members.department")
            if (
                roles(row) != {"member"}
                or primary != "member"
                or extra
                or active != row["active"]
            ):
                raise HTTPException(
                    403, "Only team reassignment of ordinary members is allowed"
                )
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
        revoke_access(c, [member_id])
    return {"ok": True}


class Transfer(Strict):
    password: str = Field(min_length=1, max_length=256)


def transfer(member_id, d, u, req):
    require(u, "ownership.transfer")
    throttle(req)
    with engine.begin() as c:
        row = locked_accounts(c, u, member_id)
        password = c.execute(
            select(users.c.password).where(users.c.id == u["id"])
        ).scalar_one()
        if not verify_password(d.password, password):
            raise HTTPException(403, "Incorrect password")
        if not row["active"] or "admin" not in roles(row):
            raise HTTPException(400, "Choose an active administrator")
        c.execute(
            update(users)
            .where(users.c.id == u["id"])
            .values(role="admin", extra_roles=[])
        )
        c.execute(
            update(users)
            .where(users.c.id == member_id)
            .values(role="owner", extra_roles=[])
        )
        revoke_access(c, [u["id"], member_id])
    return {"ok": True}


def devices(u):
    with engine.connect() as c:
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
        return [
            {
                "id": x["token_hash"],
                "label": x["label"],
                "created": x["created"],
                "expires": x["expires"],
            }
            for x in c.execute(q).mappings()
        ]


def revoke(device_id, u):
    with engine.begin() as c:
        c.execute(
            delete(sessions).where(
                sessions.c.user_id == u["id"],
                sessions.c.kind == "device",
                sessions.c.token_hash == device_id,
            )
        )
    return {"ok": True}


class PairCode(Strict):
    code: str = Field(min_length=32, max_length=100)
    label: str = Field(default="Integration", max_length=120)


def pair_code(u):
    raw = token()
    with engine.begin() as c:
        c.execute(delete(enrolments).where(enrolments.c.expires < ts()))
        c.execute(
            insert(enrolments).values(
                hash=digest(raw), user_id=u["id"], expires=ts() + 300
            )
        )
    return {"code": raw, "expires_in_seconds": 300}


def pair(d, req):
    throttle(req)
    with engine.begin() as c:
        row = (
            c.execute(
                select(enrolments).where(
                    enrolments.c.hash == digest(d.code), enrolments.c.expires > ts()
                )
            )
            .mappings()
            .first()
        )
        if not row:
            raise HTTPException(400, "Invalid or expired pairing code")
        used = c.execute(delete(enrolments).where(enrolments.c.hash == row["hash"]))
        if used.rowcount != 1:
            raise HTTPException(409, "Code already used")
        u = (
            c.execute(
                select(users).where(
                    users.c.id == row["user_id"], users.c.active == True
                )
            )
            .mappings()
            .first()
        )
        if not u:
            raise HTTPException(403, "Account unavailable")
        return issue(c, u, "device", d.label)


class ModelSpec(Strict):
    tier: str = Field(pattern="^(small|moderate|strong)$")
    billing: str = Field(pattern="^(token|credit|subscription|unknown)$")
    context_limit: int = Field(gt=0, le=100000000)
    capabilities: list[str] = Field(default_factory=list, max_length=40)
    evaluation_id: str = Field(min_length=1, max_length=120)


class RoutingPolicy(Strict):
    small_max: float = Field(gt=0, lt=1)
    moderate_max: float = Field(gt=0, lt=1)
    evaluation_id: str = Field(min_length=1, max_length=120)
    router_revision: str = Field(pattern=r"^[0-9a-f]{40}$")

    @field_validator("moderate_max")
    @classmethod
    def ordered(cls, v, info):
        if v <= info.data.get("small_max", 1):
            raise ValueError("Cutoffs must be ordered")
        return v


class Price(Strict):
    input: float = Field(ge=0, le=1e6)
    output: float = Field(ge=0, le=1e6)
    cached: float | None = Field(default=None, ge=0, le=1e6)
    write: float | None = Field(default=None, ge=0, le=1e6)


class Settings(Strict):
    rates: dict[str, Price] = Field(default_factory=dict, max_length=200)
    budget_usd: float | None = Field(default=None, gt=0, le=1e9)
    kwh_per_million_tokens: float | None = Field(default=None, ge=0, le=1e6)
    kg_co2_per_kwh: float | None = Field(default=None, ge=0, le=1000)
    usd_to_inr: float | None = Field(default=None, gt=0, le=1000)
    available_models: list[str] = Field(default_factory=list, max_length=200)
    cross_user_repetition: bool = False
    routing_enabled: bool = False
    model_catalogue: dict[str, dict[str, ModelSpec]] = Field(
        default_factory=dict, max_length=40
    )
    routing_policies: dict[str, RoutingPolicy] = Field(
        default_factory=dict, max_length=40
    )


class OrganisationSettings(Strict):
    monthly_token_allowance: int | None = Field(
        default=None, gt=0, le=10**15, strict=True
    )
    preferred_currency: Literal["USD", "INR"] = "USD"
    budget_currency: Literal["USD", "INR"] = "USD"
    monthly_budget: Decimal | None = Field(default=None, gt=0, le=1e9)
    cross_user_repetition: bool = False
    # Backward compatibility for older clients.
    budget_usd: float | None = Field(default=None, gt=0, le=1e9)


def read_preferences(saved):
    saved = dict(saved or {})
    if "monthly_budget" not in saved:
        saved["monthly_budget"] = saved.get("budget_usd")
        saved["budget_currency"] = "USD"
    saved.pop("budget_usd", None)
    return OrganisationSettings.model_validate(
        {k: v for k, v in saved.items() if k in OrganisationSettings.model_fields}
    ).model_dump(mode="json", exclude={"budget_usd"})


POLICY_FILE = Path(__file__).with_name("routing_policy.json")


def central_policy():
    try:
        value = json.loads(POLICY_FILE.read_text(encoding="utf-8"))
        return Settings.model_validate(
            {
                k: v
                for k, v in value.items()
                if k in ("routing_enabled", "model_catalogue", "routing_policies")
            }
        ).model_dump(include={"routing_enabled", "model_catalogue", "routing_policies"})
    except (OSError, ValueError):
        return {"routing_enabled": False, "model_catalogue": {}, "routing_policies": {}}


def settings(c, u, platform="copilot", input_tokens=None):
    saved = c.execute(
        select(orgs.c.config).where(orgs.c.id == u["org_id"])
    ).scalar_one()
    conf = read_preferences(saved)
    fx = get_fx()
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


def get_settings(u):
    with engine.connect() as c:
        conf = settings(c, u)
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


def put_settings(d, u):
    incoming = d.model_dump(mode="json", exclude_unset=True)
    if "cross_user_repetition" in incoming:
        require(u, "policy.manage")
    if "budget_usd" in incoming:
        if "monthly_budget" in incoming or "budget_currency" in incoming:
            raise HTTPException(
                422, "Use either legacy USD budget or amount and currency"
            )
        incoming["monthly_budget"] = incoming.pop("budget_usd")
        incoming["budget_currency"] = "USD"
    with engine.begin() as c:
        saved = c.execute(
            select(orgs.c.config).where(orgs.c.id == u["org_id"]).with_for_update()
        ).scalar_one()
        old = read_preferences(saved)
        if (
            incoming.get("budget_currency", old["budget_currency"])
            != old["budget_currency"]
            and "monthly_budget" not in incoming
        ):
            raise HTTPException(
                422, "Provide the budget amount when changing its currency"
            )
        value = read_preferences(old | incoming)
        if not value["cross_user_repetition"]:
            from execution import clear_publications

            clear_publications(c, u["org_id"])
        c.execute(update(orgs).where(orgs.c.id == u["org_id"]).values(config=value))
    if "policy.manage" not in permissions(u):
        value.pop("cross_user_repetition", None)
    return value | {
        "budget_usd": number(
            convert(value["monthly_budget"], value["budget_currency"], "USD", get_fx())
        )
    }


def reference(u):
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


def month_start():
    return (
        datetime.now(timezone.utc)
        .replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        .timestamp()
    )


def label(v, default=None):
    # Do not retain paths, command arguments, or arbitrary content in label attributes.
    return (
        v[:180]
        if isinstance(v, str) and re.fullmatch(r"[A-Za-z0-9_.:@/+-]{1,180}", v)
        else default
    )


def add_event(c, u, **kw):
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
    c.execute(insert(events).values(**vals))


async def ingest(req, u):
    raw = bytearray()
    async for chunk in req.stream():
        raw.extend(chunk)
        if len(raw) > 16_000_000:
            raise HTTPException(413, "Trace batch too large")
    try:
        if req.headers.get("content-encoding") == "gzip":
            with gzip.GzipFile(fileobj=io.BytesIO(raw)) as f:
                raw = f.read(16_000_001)
        if len(raw) > 16_000_000:
            raise HTTPException(413, "Trace batch too large")
        isjson = "json" in req.headers.get("content-type", "")
        if isjson:
            doc = json.loads(raw)
        else:
            msg = ExportTraceServiceRequest()
            msg.ParseFromString(bytes(raw))
            doc = MessageToDict(msg)
        rows = list(parse_spans(doc))
        if len(rows) > 5000:
            raise HTTPException(413, "Too many spans")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(400, "Invalid OTLP trace payload")
    with engine.begin() as c:
        conf = settings(c, u)
        for row in rows:
            # Identity is derived from login, never from telemetry attributes.
            eid = u["id"] + ":" + row["id"]
            model = label(row["model"], "Unknown") if row["model"] else None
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
            if "tool" in row["details"]:
                clean["details"]["tool"] = label(row["details"]["tool"], "Unknown")
            if row["kind"] == "inference":
                clean["estimated_usd"] = estimate_usage_cost(clean)
                energy, carbon = proxy(clean)
                clean["details"]["environment_basis"] = BASIS

                clean["energy_kwh"] = energy
                clean["co2_g"] = carbon * 1000 if carbon is not None else None
            old = (
                c.execute(
                    select(events.c.id, events.c.output_tokens, events.c.source).where(
                        events.c.id == eid
                    )
                )
                .mappings()
                .first()
            )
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
            else:
                try:
                    with c.begin_nested():
                        add_event(c, u, **clean)
                except IntegrityError:
                    pass  # concurrent exporter retry
    return (
        {}
        if isjson
        else Response(
            ExportTraceServiceResponse().SerializeToString(),
            media_type="application/x-protobuf",
        )
    )


class CompressionRequest(Strict):
    prompt: str = Field(min_length=1, max_length=compressor.max_chars)
    consent: Literal[True]


def compress_prompt(d, u):
    # No prompt text is written to the application database or logged by this endpoint.
    return compressor.compress(d.prompt)


class Analyse(Strict):
    hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    embedding_kind: str = Field(pattern="^(minilm-v2|lexical-v1|none)$")
    embedding: list[float] = Field(max_length=384)
    tokens: int = Field(ge=0, le=2_000_000)
    compressed_tokens: int = Field(ge=0, le=2_000_000)
    tier: str = Field(
        default="unknown",
        pattern="^(unknown|small|simple|moderate|complex|advanced|strong)$",
    )  # legacy metadata ignored for routing
    platform: str = Field(default="unknown", pattern=r"^[a-z0-9_-]{1,60}$")
    routing_text: str | None = Field(default=None, max_length=12000)
    routing_context_complete: bool = False
    routing_consent: bool = False
    available_model_ids: list[str] = Field(default_factory=list, max_length=100)
    model: str | None = Field(default=None, max_length=180)
    cache_eligible: bool = False
    cache_hit: bool = False
    semantic_cache_score: float | None = Field(default=None, ge=0, le=1)
    matching_consent: bool = False
    semantic_text: str | None = Field(default=None, max_length=100000)
    sensitive: bool = False
    context_heavy: bool = False
    attachment_hint: bool = False
    output_hint: bool = False
    session: str = Field(pattern=r"^[0-9a-f]{64}$")

    @field_validator("embedding")
    @classmethod
    def finite_vec(cls, v):
        if any(not math.isfinite(x) or abs(x) > 1.01 for x in v):
            raise ValueError("Invalid embedding component")
        return v


def safe_match_digest(scope, value):
    try:
        return prompt_match_digest(scope, value)
    except (OSError, RuntimeError, ValueError):
        return None


def similarity_threshold():
    # No invented universal threshold. An operator may supply a calibrated
    # threshold after evaluating the pinned encoder on representative prompts.
    try:
        value = float(os.environ["MATCH_SIMILARITY_THRESHOLD"])
        return value if math.isfinite(value) and 0 <= value <= 1 else None
    except (ValueError, KeyError):
        return None


def delete_matching_history(u):
    with engine.begin() as c:
        count = c.execute(
            delete(prompts).where(
                prompts.c.org_id == u["org_id"], prompts.c.user_id == u["id"]
            )
        ).rowcount
    return {"deleted": count}

def create_findings(c, u, items, session):
    result = []
    review_id = uid()

    for item in items:
        if item.get("comparison"):
            item["comparison"]["review_id"] = review_id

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
        c.execute(insert(findings).values(**row))
        result.append(item | {"id": row["id"]})
    return result


def analyse(d, u):
    sizes = {"minilm-v2": 384, "lexical-v1": 256, "none": 0}
    if (
        len(d.embedding) != sizes[d.embedding_kind]
        or d.compressed_tokens > d.tokens
        or (d.sensitive and d.embedding_kind != "none")
    ):
        raise HTTPException(400, "Invalid feature dimensions or count")
    meta = d.model_dump(exclude={"routing_text", "semantic_text"})
    meta["model"] = label(d.model)
    meta["tier"] = "unknown"
    # Read policy before inference; do not hold a DB transaction during ML work.
    # Matching consent controls sharing and server-side semantic processing.
    # Member identity is not part of an organisation-wide lookup key.
    import hashlib

    from privacy import safe_routing_text

    if d.semantic_text is not None:
        if (
            not d.matching_consent
            or d.sensitive
            or not safe_routing_text(d.semantic_text)
        ):
            raise HTTPException(
                422, "Semantic text requires non-sensitive matching consent"
            )
        submitted = hashlib.sha256(
            json.dumps(
                d.semantic_text,
                sort_keys=True,
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        if submitted != d.hash:
            raise HTTPException(422, "Semantic text and fingerprint do not match")
    with engine.connect() as c:
        routing_conf = settings(c, u, d.platform, d.tokens)
        shared = bool(d.matching_consent and routing_conf.get("cross_user_repetition"))
        scope = (
            "org:" + u["org_id"] if shared else "member:" + u["org_id"] + ":" + u["id"]
        )
        match_hash = safe_match_digest(scope, d.hash) if not d.sensitive else None
        match_filter = and_(prompts.c.org_id == u["org_id"], prompts.c.shared == shared)
        if not shared:
            match_filter = and_(match_filter, prompts.c.user_id == u["id"])
        cutoff = ts() - match_history_seconds()
        exact_query = (
            select(prompts.c.id)
            .where(match_filter, prompts.c.hash == match_hash, prompts.c.at >= cutoff)
            .limit(1)
        )
        known = bool(match_hash and c.execute(exact_query).first())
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
    kind = d.embedding_kind
    embedding = d.embedding
    if d.matching_consent:
        kind = "none"
        embedding = []
        if match_hash and not has_semantic and d.semantic_text and not d.sensitive:
            encoded = semantic_encoder.encode(d.semantic_text)
            if encoded is not None:
                kind = "minilm-v2"
                embedding = encoded
    if d.sensitive:
        kind = "none"
        embedding = []
    meta["embedding_kind"] = kind
    score = None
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
        from privacy import safe_routing_text

        if safe_routing_text(d.routing_text):
            score = router.score(d.routing_text)
            for candidate in set(d.available_model_ids) & set(
                routing_conf["model_catalogue"].get(d.platform, {})
            ):
                if candidate not in routing_conf["rates"]:
                    rate = get_model_price(d.platform, candidate, ts(), d.tokens)
                    if rate:
                        routing_conf["rates"][candidate] = rate
    routed = select_model(meta, routing_conf, score, router.revision)
    if routed:
        meta["tier"] = routed["tier"]
        meta["route_recommendation"] = routed
    with engine.begin() as c:
        conf = settings(c, u, d.platform, d.tokens)
        cutoff = ts() - match_history_seconds()
        if (
            meta.get("model")
            and (rate := get_model_price(d.platform, meta["model"], ts(), d.tokens))
            is not None
        ):
            conf["rates"][meta["model"]] = rate
        # Recheck the setting in the write transaction. A concurrent opt-out
        # must not turn a private submission into shared metadata.
        if shared and not conf.get("cross_user_repetition"):
            shared = False
            scope = "member:" + u["org_id"] + ":" + u["id"]
            match_hash = safe_match_digest(scope, d.hash) if not d.sensitive else None
            match_filter = and_(
                prompts.c.org_id == u["org_id"],
                prompts.c.shared == False,
                prompts.c.user_id == u["id"],
            )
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
        key = "ar:match:v1:" + scope + ":" + (match_hash or "")
        # Redis is a bounded presence hint, never authoritative for shared
        # history: deletion/revocation must not leave a false positive.
        if match_hash and cache_get(key) and not exact:
            try:
                if redis_client:
                    redis_client.delete(key)
            except Exception:
                pass
        nearest = None
        if not exact and embedding and match_hash:
            if engine.dialect.name == "postgresql" and kind == "minilm-v2":
                vec = "[" + ",".join(str(x) for x in embedding) + "]"
                query = text(
                    "SELECT 1-(semantic_vec <=> CAST(:vec AS vector)) AS score FROM ar_prompts WHERE org_id=:org_id AND shared=:shared AND embedding_kind=:kind AND at>=:cutoff AND semantic_vec IS NOT NULL AND hash<>:hash"
                    + ("" if shared else " AND user_id=:user_id")
                    + " ORDER BY semantic_vec <=> CAST(:vec AS vector) LIMIT 1"
                )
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
                if result is not None and math.isfinite(float(result)):
                    nearest = max(-1.0, min(1.0, float(result)))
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
                nearest = max(
                    (cosine(embedding, v) for v in rows if len(v) == len(embedding)),
                    default=None,
                )
        threshold = similarity_threshold()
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
            old = c.execute(
                select(prompts.c.id).where(
                    prompts.c.user_id == u["id"],
                    prompts.c.hash == match_hash,
                    prompts.c.embedding_kind == kind,
                )
            ).scalar_one_or_none()
            if old:
                c.execute(update(prompts).where(prompts.c.id == old).values(at=ts()))
            else:
                pid = uid()
                try:
                    with c.begin_nested():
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
                        if engine.dialect.name == "postgresql" and kind == "minilm-v2":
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
                except IntegrityError:
                    pass
            # Keep the previous semantic vector available on subsequent exact matches.
            if exact:
                c.execute(
                    update(prompts)
                    .where(
                        match_filter,
                        prompts.c.user_id == u["id"],
                        prompts.c.hash == match_hash,
                    )
                    .values(at=ts())
                )
        c.execute(
            delete(prompts).where(prompts.c.user_id == u["id"], prompts.c.at < cutoff)
        )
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
        budget = conf["monthly_budget"]
        spend_in_budget_currency = convert(
            spent, "USD", conf["budget_currency"], conf["fx"]
        )
        exceeded = (
            budget is not None
            and spend_in_budget_currency is not None
            and spend_in_budget_currency >= Decimal(str(budget))
        )
        if routed:
            conf["rates"].update(routing_conf["rates"])
        items = recommendations(meta, exact, sim, conf, exceeded)
        if exact and shared:
            for item in items:
                if item["kind"] == "exact_repetition":
                    item["reason"] = (
                        "An identical prompt fingerprint was found in the opted-in organisation history. No other member’s content is disclosed."
                    )
        if nearest is not None and sim is None and kind == "minilm-v2":
            items.append(
                {
                    "kind": "semantic_candidate"
                    if kind == "minilm-v2"
                    else "lexical_candidate",
                    "reason": f"Nearest {kind} candidate cosine: {nearest:.3f}. Advisory only; not an equivalent answer or a reuse recommendation.",
                    "mode": "advisory",
                }
            )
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
        for item in items:
            if item.get("comparison"):
                item["comparison"]["platform"] = d.platform
        result = create_findings(c, u, items, d.session)
    if match_hash and exact:
        cache_put(key)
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


class Decision(Strict):
    ids: list[str] = Field(min_length=1, max_length=30)
    decision: str = Field(
        pattern="^(accepted_manual|rejected|expired|accepted_block_requested|accepted_transform_requested|accepted_local_reuse)$"
    )


def decide(d, u):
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
    return {"updated": r.rowcount}


class ToolEvent(Strict):
    kind: str = Field(pattern="^(tool_pre|tool_post|tool_failure|stop|precompact)$")
    session: str = Field(pattern=r"^[0-9a-f]{64}$")
    hash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    result_hash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    tool: str | None = Field(default=None, max_length=180)


def tool_loop_policy():
    """Operational controls, not semantic matching rules. Defaults preserve V0.2.4."""
    def positive(name, default):
        try:
            value = int(os.environ.get(name, str(default)))
            return value if value > 0 else default
        except (ValueError, TypeError):
            return default
    return dict(window=positive("TOOL_LOOP_WINDOW_SECONDS", 1800),
                history=positive("TOOL_LOOP_HISTORY_LIMIT", 12),
                review=positive("TOOL_REPEAT_REVIEW_COUNT", 3),
                loop=positive("TOOL_LOOP_REPEAT_COUNT", 2),
                failure=positive("TOOL_FAILURE_REPEAT_COUNT", 2))


def tool_event(d, u):
    policy = tool_loop_policy()
    with engine.begin() as c:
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
        repeat = (
            sum(
                x["details"].get("hash") == d.hash
                and x["details"].get("result_hash") == d.result_hash
                for x in previous
            )
            if d.hash and d.result_hash
            else 0
        )
        same_tool = (
            sum(x["details"].get("hash") == d.hash for x in previous) if d.hash else 0
        )
        details = {
            "hash": d.hash,
            "result_hash": d.result_hash,
            "tool": label(d.tool),
            "repeat_count": repeat + 1,
        }
        add_event(
            c,
            u,
            kind=d.kind,
            session=d.session,
            details=details,
            failed=d.kind == "tool_failure",
        )
        items = []
        if d.kind == "tool_pre" and same_tool >= policy["review"]:
            items.append(
                {
                    "kind": "redundant_tool",
                    "reason": "This tool with identical arguments has run several times. Check whether the state has changed before repeating.",
                    "mode": "manual_tool_deny",
                }
            )
        if d.kind in ("tool_post", "tool_failure") and repeat >= policy["loop"]:
            items.append(
                {
                    "kind": "agent_loop",
                    "reason": "Repeated tool arguments and result detected; review whether the agent is making progress.",
                    "mode": "advisory",
                }
            )
        if d.kind == "tool_failure" and same_tool >= policy["failure"]:
            items.append(
                {
                    "kind": "retry_optimisation",
                    "reason": "Repeated failure/retry detected. Inspect the underlying error rather than retrying indefinitely.",
                    "mode": "advisory",
                }
            )
        if d.kind == "precompact":
            items.append(
                {
                    "kind": "context_summarisation",
                    "reason": "The platform is compacting context. Review retained instructions and necessary history.",
                    "mode": "advisory",
                }
            )
        return {"findings": create_findings(c, u, items, d.session)}


def dashboard(dept, team, member, u):
    with engine.connect() as c:
        conf = settings(c, u)
        condition = [scope_clause(events, u), events.c.at >= month_start()]
        for key, val in [("dept", dept), ("team", team), ("user_id", member)]:
            if val:
                condition.append(events.c[key] == val)
        # Bounded display only; aggregates computed from all month rows in SQL.
        filt = and_(*condition)
        native = and_(filt, events.c.kind == "inference")
        from execution import savings

        saved = savings(c, native, conf)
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
        from sqlalchemy import case

        coverage = c.execute(
            select(func.count()).where(
                native,
                events.c.input_tokens.is_not(None),
                events.c.output_tokens.is_not(None),
            )
        ).scalar_one()
        group_cols = [events.c.dept, events.c.team, events.c.member, events.c.user_id]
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
                )
                .where(native)
                .group_by(events.c.model)
            ).mappings()
        ]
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
        rows = [
            dict(x)
            for x in c.execute(
                select(events).where(filt).order_by(events.c.at.desc()).limit(200)
            ).mappings()
        ]
        fcond = [scope_clause(findings, u), findings.c.at >= month_start()]
        if member:
            fcond.append(findings.c.user_id == member)
        if dept or team:
            uq = select(users.c.id).where(users.c.org_id == u["org_id"])
            if dept:
                uq = uq.where(users.c.department == dept)
            if team:
                uq = uq.where(users.c.team == team)
            fcond.append(findings.c.user_id.in_(uq))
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
        
        # Calculate estimated savings from accepted optimisations
        potential = findings.c.comparison[
            "potential_usd_saved"
        ].as_float()

        review = func.coalesce(
            findings.c.comparison["review_id"].as_string(),
            findings.c.session,
            findings.c.id
        )

        per_review = (
            select(
                func.max(potential).label("saving")
            )
            .where(
                *fcond,
                findings.c.status.startswith(
                    "accepted_", autoescape=True
                ),
                potential.is_not(None)
            )
            .group_by(
                findings.c.user_id,
                review
            )
            .subquery()
        )

        total_savings, priced_reviews = c.execute(
            select(
                func.sum(per_review.c.saving),
                func.count()
            ).select_from(per_review)
        ).one()
        counts = [
            dict(x)
            for x in c.execute(
                select(findings.c.kind, findings.c.status, func.count().label("count"))
                .where(*fcond)
                .group_by(findings.c.kind, findings.c.status)
            ).mappings()
        ]
        opts = [
            dict(x)
            for x in c.execute(
                select(
                    users.c.id, users.c.name, users.c.department, users.c.team
                ).where(user_filter(u))
            ).mappings()
        ]
        tool_count = c.execute(
            select(func.count()).where(filt, events.c.kind == "telemetry_tool")
        ).scalar_one()
        trace_count = c.execute(
            select(func.count(func.distinct(events.c.trace))).where(
                filt, events.c.trace.is_not(None)
            )
        ).scalar_one()
        failed = c.execute(
            select(func.count()).where(native, events.c.failed == True)
        ).scalar_one()
    summary = dict(totals) | {
        "token_coverage": coverage,
        "telemetry_tool_calls": tool_count,
        "failed_calls": failed,
        "trace_groups": trace_count,
        "budget": conf.get("budget_usd")
        if scope(u) == "organisation" and not any((dept, team, member))
        else None,
        "forecast": None,
        "co2_kg": totals["co2_g"] / 1000 if totals["co2_g"] is not None else None,
        "currency_inr": conf.get("usd_to_inr"),
        "fx": conf.get("fx"),
        "carbon_basis": BASIS,
    }
    now = datetime.now(timezone.utc)
    elapsed = (ts() - month_start()) / 86400
    summary["forecast_status"] = (
        "no_priced_usage" if not summary["priced_calls"] else "insufficient_history"
    )
    if (
        summary["priced_calls"]
        and summary["estimated_usd"] is not None
        and elapsed >= 1
    ):
        summary["forecast"] = (
            summary["estimated_usd"]
            / elapsed
            * calendar.monthrange(now.year, now.month)[1]
        )
        summary["forecast_status"] = (
            "partial" if summary["priced_calls"] < summary["calls"] else "estimated"
        )
    if roles(u) & {"finance", "finance_manager"} and "policy.manage" not in permissions(
        u
    ):
        rows = [r for r in rows if r["kind"] == "inference" or r["user_id"] == u["id"]]
    for row in rows:
        row["at"] = datetime.fromtimestamp(row["at"], timezone.utc).isoformat()
        row.pop("org_id", None)
        if row["user_id"] != u["id"]:
            row["details"] = {}
            row["session"] = None
            row["trace"] = None
        row["org"] = u["organisation"]
        row["details"] = {
            k: v for k, v in row["details"].items() if k not in ("hash", "result_hash")
        }
    for row in frecs:
        row["at"] = datetime.fromtimestamp(row["at"], timezone.utc).isoformat()
        row.pop("org_id", None)
        if row["user_id"] != u["id"]:
            row["details"] = {}
            row["session"] = None
            row["trace"] = None
    for g in groups:
        g["org"] = u["organisation"]
    # No accepted recommendation is a verified avoided provider call. Potential rows are not summed (overlap).
    from currency import usage_balance

    allowed = scope(u) == "organisation" and not any((dept, team, member))
    summary = budget_view(summary, conf, allowed)
    renewal = now.replace(
        year=now.year + (now.month == 12),
        month=now.month % 12 + 1,
        day=1,
        hour=0,
        minute=0,
        second=0,
        microsecond=0,
    )
    summary["usage_balance"] = usage_balance(
        summary, conf, allowed, renewal.isoformat()
    )
    summary["currency_inr"] = (
        conf.get("usd_to_inr") if conf["preferred_currency"] == "INR" else None
    )
    insights = []
    if summary["calls"]:
        if summary["priced_calls"] < summary["calls"]:
            insights.append(
                f"Pricing covers {summary['priced_calls']} of {summary['calls']} model calls; expenditure is incomplete."
            )
        priced = [m for m in models if m["estimated_usd"] is not None]
        if priced and summary.get("estimated_usd") and summary["estimated_usd"] > 0:
            top = max(priced, key=lambda m: m["estimated_usd"])
            insights.append(
                f"{top['model'] or 'Unknown model'} accounts for {100 * top['estimated_usd'] / summary['estimated_usd']:.1f}% of known estimated cost. Review its workload and suitable lower-cost alternatives."
            )
        if summary["tokens"] and models:
            top = max(models, key=lambda m: m["tokens"] or 0)
            insights.append(
                f"{top['model'] or 'Unknown model'} accounts for {100 * (top['tokens'] or 0) / summary['tokens']:.1f}% of reported tokens. Review unnecessary context and repeated work."
            )
        if summary["failed_calls"]:
            insights.append(
                f"{summary['failed_calls']} model calls failed. Review repeated failures before retrying."
            )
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

            "priced_reviews": priced_reviews,
            "currency": conf["preferred_currency"],
        },
        "options": opts,
        "confirmed_savings": saved,
        "organisation": u["organisation"],
    }


def carbon_report(period, dept, team, member, u):
    """All inference aggregates within an authorised scope; only history is bounded."""
    from sqlalchemy import Integer, cast

    if period not in ("daily", "weekly", "monthly"):
        raise HTTPException(422, "Invalid reporting period")
    end = ts()
    start = (
        month_start()
        if period == "monthly"
        else end - 86400 * (1 if period == "daily" else 7)
    )
    base = and_(
        scope_clause(events, u),
        events.c.kind == "inference",
        events.c.at >= start,
        events.c.at <= end,
    )
    conditions = [base]
    for key, val in [("dept", dept), ("team", team), ("user_id", member)]:
        if val:
            conditions.append(events.c[key] == val)
    scoped = and_(*conditions)

    def metrics():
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
    with engine.connect() as c:
        conf = settings(c, u)
        summary = dict(c.execute(select(*metrics()).where(scoped)).mappings().one())
        by_model = [
            dict(r)
            for r in c.execute(
                select(events.c.model, *metrics())
                .where(scoped)
                .group_by(events.c.model)
                .order_by(events.c.model)
            ).mappings()
        ]
        trend = [
            dict(r)
            for r in c.execute(
                select(day, *metrics()).where(scoped).group_by(day).order_by(day)
            ).mappings()
        ]
        departments = [
            dict(r)
            for r in c.execute(
                select(events.c.dept, *metrics())
                .where(scoped)
                .group_by(events.c.dept)
                .order_by(events.c.dept)
            ).mappings()
        ]
        department_options = sorted(
            set(c.execute(select(users.c.department).where(user_filter(u))).scalars())
            | set(c.execute(select(events.c.dept).where(base).distinct()).scalars())
        )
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
        history = [
            dict(r)
            for r in c.execute(
                select(*fields).where(scoped).order_by(events.c.at.desc()).limit(200)
            ).mappings()
        ]
        # Organisation-wide aggregates are visible only to roles with that existing permission.
        org_share = None
        personal_share = None
        if scope(u) == "organisation":
            org = dict(c.execute(select(*metrics()).where(base)).mappings().one())
            personal = dict(
                c.execute(select(*metrics()).where(base, events.c.user_id == u["id"]))
                .mappings()
                .one()
            )
            if (
                org["co2_g"] is not None
                and org["co2_g"] > 0
                and org["carbon_coverage"] == org["calls"]
            ):
                if (
                    summary["carbon_coverage"] == summary["calls"]
                    and summary["co2_g"] is not None
                ):
                    org_share = 100 * summary["co2_g"] / org["co2_g"]
                if (
                    personal["carbon_coverage"] == personal["calls"]
                    and personal["co2_g"] is not None
                ):
                    personal_share = 100 * personal["co2_g"] / org["co2_g"]
    for r in history:
        r["at"] = datetime.fromtimestamp(r["at"], timezone.utc).isoformat()
    for r in trend:
        r["date"] = (
            datetime.fromtimestamp(r.pop("day") * 86400, timezone.utc)
            .date()
            .isoformat()
        )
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


def health():
    with engine.connect() as c:
        c.execute(text("SELECT 1"))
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
