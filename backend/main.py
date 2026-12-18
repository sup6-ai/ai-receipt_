# Entry point for the AI Receipt FastAPI backend; configures app lifecycle, security headers, API routes, static UI serving, and sub-module route installers.
"""AI Receipt server. Native telemetry only; no model requests are proxied."""

# Import os to inspect environment variables such as REFERENCE_REFRESH during startup.
import os
# Import threading to run and gracefully stop background maintenance and reference-data workers.
import threading
# Import asynccontextmanager to define FastAPI's startup/shutdown lifespan context manager.
from contextlib import asynccontextmanager
# Import Path to resolve local asset directories (Swagger UI and built frontend static files) relative to this file.
from pathlib import Path

# Import the function module containing Pydantic request schemas and core route handler implementations.
import function
# Import the browser-initiated device connection route installer.
from connection_flow import install as install_connections
# Import the desktop-initiated device connection route installer.
from desktop_connection import install as install_desktop_connections
# Import FastAPI core types and dependency-injection helpers for defining routes and reading requests.
from fastapi import Depends, FastAPI, Request
# Import RequestValidationError so validation failures can be sanitized before returning responses.
from fastapi.exceptions import RequestValidationError
# Import FastAPI response classes for serving HTML files, JSON errors, and raw HTTP responses.
from fastapi.responses import FileResponse, JSONResponse, Response
# Import StaticFiles to mount local Swagger and frontend asset directories.
from fastapi.staticfiles import StaticFiles
# Import FastAPI dependency callables and rate-limit/token helpers used by routes and connection installers.
from function import manager, budget_manager, auth, device, issue, throttle, web_user
# Import the retention background worker that cleans up expired telemetry/session data.
from maintenance import worker as retention_worker
# Import the local model router and semantic encoder singletons loaded during app startup.
from model_router import router, semantic_encoder
# Import the optional reference-data background worker that refreshes currency exchange rates.
from reference_data import worker as fx_worker
# Import database schema/engine initialization function called on server startup.
from store import init


# Why we need it: Database tables, ML/routing artifacts, and background maintenance threads must initialize before serving requests and shut down cleanly on exit.
# What it does: Initializes the store, router, and semantic encoder, starts background workers, yields control to FastAPI, and signals workers to stop on shutdown.
@asynccontextmanager
async def lifespan(app):
    # Initialize the database engine and ensure required tables exist before handling any requests.
    init()
    # Load local model routing tables/weights into memory at startup.
    router.load()
    # Load the local semantic encoder model into memory for prompt matching and analysis.
    semantic_encoder.load()
    # Create a shared threading Event used to signal background daemon threads to exit cleanly on shutdown.
    stop = threading.Event()
    # Create the background daemon thread that runs periodic data-retention cleanup tasks.
    maintenance = threading.Thread(target=retention_worker, args=(stop,), daemon=True)
    # Start the retention background worker thread.
    maintenance.start()
    # Track the optional reference-data refresh thread so shutdown only joins it if it was started.
    thread = None
    # Start the FX/reference-data refresh worker only when explicitly enabled via REFERENCE_REFRESH=1.
    if os.getenv("REFERENCE_REFRESH") == "1":
        # Create the background daemon thread that periodically refreshes reference/FX data.
        thread = threading.Thread(target=fx_worker, args=(stop,), daemon=True)
        # Start the reference-data refresh worker thread.
        thread.start()
    # Yield control back to FastAPI while guaranteeing background workers are stopped on exit.
    try:
        # Pause lifespan execution here while the FastAPI application serves incoming HTTP requests.
        yield
    # Always run cleanup when the server shuts down or startup fails after thread launch.
    finally:
        # Signal both background workers to exit their polling loops.
        stop.set()
        # Wait up to 10 seconds for the reference-data worker to finish if it was started.
        if thread:
            # Join the reference-data thread with a bounded timeout so shutdown cannot hang indefinitely.
            thread.join(timeout=10)
        # Wait up to 3 seconds for the retention maintenance thread to finish cleanly.
        maintenance.join(timeout=3)


# Create the FastAPI application instance with the custom lifespan manager and disable the default CDN-backed /docs route.
app = FastAPI(title="AI Receipt", version="4.0.0", lifespan=lifespan, docs_url=None)

# Local Swagger assets and a separate initializer work with script-src 'self'.
# Resolve the local `swagger/` directory next to main.py so API docs work offline and satisfy strict CSP.
swagger_dir = Path(__file__).with_name("swagger")
# Serve local Swagger UI JS/CSS assets under `/docs-assets` without external CDN dependencies.
app.mount("/docs-assets", StaticFiles(directory=swagger_dir), name="swagger-assets")


# Why we need it: The default FastAPI Swagger page loads scripts from external CDNs, which violates the app's strict `script-src 'self'` CSP.
# What it does: Serves the local `swagger/index.html` file at `/docs`, hidden from the OpenAPI schema.
@app.get("/docs", include_in_schema=False)
def swagger_docs():
    # Return the local Swagger HTML entrypoint using the `text/html` media type.
    return FileResponse(swagger_dir / "index.html", media_type="text/html")


# Why we need it: Default FastAPI 422 validation errors echo rejected input values, which could leak submitted prompts or passwords back to callers or logs.
# What it does: Intercepts `RequestValidationError` and returns a generic 422 JSON error without echoing request payloads.
@app.exception_handler(RequestValidationError)
async def validation_error(req, exc):
    # Never echo submitted prompt text or credentials in validation responses.
    # Return HTTP 422 with a fixed detail message so sensitive fields are never reflected.
    return JSONResponse(status_code=422, content={"detail": "Invalid request fields"})


# Browser requests use same origin. Bearer tokens are never cookies.
# Why we need it: Enforces browser CSRF/origin isolation on state-changing requests and attaches hardening headers (CSP, frame-ancestors, no-store) to every HTTP response.
# What it does: Rejects cross-origin non-safe browser requests with 403, delegates to the next handler, and sets security and cache-control headers on the response.
@app.middleware("http")
async def response_headers(req, call_next):
    # Read the Origin header sent by browsers on fetch/XHR or form requests.
    origin = req.headers.get("origin")
    # Enforce same-origin checks when a browser includes an Origin header on state-changing HTTP methods.
    if origin and req.method not in ("GET", "HEAD", "OPTIONS"):
        # Read the Host header to build the expected HTTP and HTTPS same-origin strings.
        host = req.headers.get("host", "")
        # Compute the set of allowed same-origin URLs matching the request Host.
        allowed = {f"http://{host}", f"https://{host}"}
        # Block any cross-origin state-changing request that does not match the current Host origin.
        if origin not in allowed:
            # Return HTTP 403 Forbidden immediately without invoking the route handler.
            return Response(status_code=403)
    # Forward the validated request to the downstream route or middleware and await its response.
    res = await call_next(req)
    # Prevent browsers from MIME-sniffing response bodies away from their declared Content-Type.
    res.headers["X-Content-Type-Options"] = "nosniff"
    # Disallow rendering any response inside legacy `<frame>` or `<iframe>` elements.
    res.headers["X-Frame-Options"] = "DENY"
    # Strip the `Referer` header on outbound navigation or subresource requests so tokens/paths never leak.
    res.headers["Referrer-Policy"] = "no-referrer"
    # Apply a strict Content-Security-Policy restricting scripts, connections, framing, and form targets to `'self'`/`'none'`.
    res.headers["Content-Security-Policy"] = (
        # Allow same-origin assets/API calls and inline styles for the UI while blocking external scripts, frames, and base overrides.
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    )
    # Disable browser and intermediary caching for sensitive API and OpenTelemetry endpoints.
    if req.url.path.startswith(("/api/", "/otel/")):
        # Instruct caches never to store responses from API or telemetry paths.
        res.headers["Cache-Control"] = "no-store"
    # Return the hardened HTTP response to the client.
    return res


# Accounts
# Why we need it: New users/organisations need a public HTTP endpoint to create an account and receive an initial session.
# What it does: Accepts registration details and the incoming request context, delegating account creation to `function.register`.
@app.post("/api/register")
def register(d: function.Register, req: Request):
    # Delegate registration validation, hashing, and DB persistence to `function.register`.
    return function.register(d, req)


# Why we need it: Existing users need an HTTP endpoint to authenticate with credentials and obtain a bearer session token.
# What it does: Accepts login credentials and request metadata, delegating authentication and throttling to `function.login`.
@app.post("/api/login")
def login(d: function.Login, req: Request):
    # Delegate credential verification and session issuance to `function.login`.
    return function.login(d, req)


# Why we need it: Authenticated clients need to inspect the currently signed-in user profile, role, and organisation details.
# What it does: Resolves the authenticated caller via `auth` and returns their profile summary from `function.me`.
@app.get("/api/me")
def me(u=Depends(auth)):
    # Return the current authenticated user's profile and organisation metadata.
    return function.me(u)


# Why we need it: Users need an explicit endpoint to revoke their active session token on sign-out.
# What it does: Authenticates the caller via `auth` and invalidates their current session via `function.logout`.
@app.post("/api/logout")
def logout(u=Depends(auth)):
    # Revoke the caller's active session token in the database.
    return function.logout(u)


# Organisation members
# Why we need it: Managers need an endpoint to invite additional members into their organisation with assigned roles/scopes.
# What it does: Requires manager privileges via `manager` and delegates invitation creation to `function.invite`.
@app.post("/api/invitations")
def invite(d: function.Invite, u=Depends(manager)):
    # Create an organisation invitation on behalf of the authenticated manager.
    return function.invite(d, u)


# Why we need it: Managers need to list all members and pending invitations within their organisation.
# What it does: Requires manager privileges via `manager` and returns the member roster from `function.members`.
@app.get("/api/members")
def members(u=Depends(manager)):
    # Fetch and return the organisation's member list for the authorized manager.
    return function.members(u)


# Why we need it: Managers need to update a member's role, status, or department/team assignment.
# What it does: Requires manager privileges via `manager` and applies changes to `member_id` via `function.change_member`.
@app.patch("/api/members/{member_id}")
def change_member(member_id: str, d: function.MemberChange, u=Depends(manager)):
    # Validate and persist the requested member updates for `member_id`.
    return function.change_member(member_id, d, u)


# Devices
# Why we need it: Organisation owners need an endpoint to transfer organisation ownership to another member.
# What it does: Authenticates a web session via `web_user` and delegates ownership transfer for `member_id` to `function.transfer`.
@app.post("/api/ownership/{member_id}")
def transfer(member_id: str, d: function.Transfer, req: Request, u=Depends(web_user)):
    # Verify password/confirmation and transfer organisation ownership to `member_id`.
    return function.transfer(member_id, d, u, req)


# Why we need it: Users and managers need visibility into registered client devices and their connection status.
# What it does: Authenticates a web session via `web_user` and returns visible devices from `function.devices`.
@app.get("/api/devices")
def devices(u=Depends(web_user)):
    # Fetch and return registered device records authorized for the web caller.
    return function.devices(u)


# Why we need it: Lost or compromised client devices must be revocable so their bearer tokens stop working immediately.
# What it does: Authenticates a web session via `web_user` and revokes `device_id` via `function.revoke`.
@app.delete("/api/devices/{device_id}")
def revoke(device_id: str, u=Depends(web_user)):
    # Revoke the target device and invalidate its active tokens.
    return function.revoke(device_id, u)


# Why we need it: Users pairing a CLI or local client need a short-lived pairing code generated from their authenticated browser session.
# What it does: Authenticates a web session via `web_user` and issues a one-time pair code via `function.pair_code`.
@app.post("/api/devices/pair-code")
def pair_code(u=Depends(web_user)):
    # Generate and store a short-lived device pairing code for the authenticated user.
    return function.pair_code(u)


# Why we need it: Unauthenticated client devices need to exchange a valid pairing code for a device bearer token.
# What it does: Accepts pairing payload `d` and request metadata, delegating verification and token issuance to `function.pair`.
@app.post("/api/devices/pair")
def pair(d: function.PairCode, req: Request):
    # Validate the pair code with rate-limiting and issue a new device credential.
    return function.pair(d, req)


# Configuration
# Why we need it: Budget managers need to read current organisation-wide model, budget, and policy settings.
# What it does: Requires budget-management permissions via `budget_manager` and returns settings from `function.get_settings`.
@app.get("/api/settings")
def get_settings(u=Depends(budget_manager)):
    # Fetch and return the organisation's configuration settings.
    return function.get_settings(u)


# Why we need it: Budget managers need to update organisation-wide budgets, currency, retention, and routing thresholds.
# What it does: Requires budget-management permissions via `budget_manager` and persists updates via `function.put_settings`.
@app.put("/api/settings")
def put_settings(d: function.OrganisationSettings, u=Depends(budget_manager)):
    # Validate and store the updated organisation settings.
    return function.put_settings(d, u)


# Why we need it: Budget managers need to inspect per-department or per-team budget overrides.
# What it does: Requires budget-management permissions via `budget_manager` and returns scoped budgets via `function.get_scoped_budgets`.
@app.get("/api/settings/scoped-budgets")
def get_scoped_budgets(u=Depends(budget_manager)):
    # Fetch and return all department/team scoped budget rules for the organisation.
    return function.get_scoped_budgets(u)


# Why we need it: Budget managers need to create or update budget limits for specific departments or teams.
# What it does: Requires budget-management permissions via `budget_manager` and saves the scoped budget via `function.put_scoped_budget`.
@app.put("/api/settings/scoped-budgets")
def put_scoped_budget(d: function.ScopedBudget, u=Depends(budget_manager)):
    # Validate and persist the scoped budget configuration.
    return function.put_scoped_budget(d, u)


# Why we need it: The web UI needs reference metadata (models, pricing, FX rates, currencies) to render controls and conversions.
# What it does: Authenticates a web session via `web_user` and returns reference tables from `function.reference`.
@app.get("/api/reference")
def reference(u=Depends(web_user)):
    # Return reference pricing, model catalog, and currency exchange-rate data.
    return function.reference(u)


# Usage and optimisation
# Why we need it: Local AI clients and OpenTelemetry exporters send native trace spans to either `/otel/v1/traces` or `/v1/traces`.
# What it does: Authenticates a paired device via `device` and asynchronously ingests OTLP trace payloads via `function.ingest`.
@app.post("/otel/v1/traces")
@app.post("/v1/traces")
async def ingest(req: Request, u=Depends(device)):
    # Asynchronously parse, meter, and record incoming OpenTelemetry trace spans for the device.
    return await function.ingest(req, u)


# Why we need it: Client devices can request deterministic prompt-compression proposals before sending prompts to a model provider.
# What it does: Authenticates a device via `device` and delegates compression analysis to `function.compress_prompt`.
@app.post("/api/compress")
def compress_prompt(d: function.CompressionRequest, u=Depends(device)):
    # Run prompt-compression rules and return compression stats/proposals without proxying inference.
    return function.compress_prompt(d, u)


# Why we need it: Users or devices need a way to clear their stored prompt-matching history for privacy or reset purposes.
# What it does: Authenticates a device via `device` and deletes matching history via `function.delete_matching_history`.
@app.delete("/api/matching/history")
def delete_matching_history(u=Depends(device)):
    # Purge stored prompt-matching digest history scoped to the caller.
    return function.delete_matching_history(u)


# Why we need it: Client integrations evaluate prompt routing, cache eligibility, and cost estimates prior to inference.
# What it does: Authenticates a device via `device` and delegates pre-inference analysis to `function.analyse`.
@app.post("/api/analyse")
def analyse(d: function.Analyse, u=Depends(device)):
    # Analyse the request metadata/signals and return routing/optimisation recommendations.
    return function.analyse(d, u)


# Why we need it: Clients report which routing or optimisation decision the user/client ultimately chose so outcomes and savings are tracked.
# What it does: Authenticates a device via `device` and records the decision via `function.decide`.
@app.post("/api/decision")
def decide(d: function.Decision, u=Depends(device)):
    # Persist the client's final routing/optimisation decision event.
    return function.decide(d, u)


# Why we need it: Clients emit tool-execution telemetry events separately from model spans to track agent tool usage.
# What it does: Authenticates a device via `device` and records the tool event via `function.tool_event`.
@app.post("/api/tool")
def tool_event(d: function.ToolEvent, u=Depends(device)):
    # Validate and store the reported tool invocation telemetry event.
    return function.tool_event(d, u)


# Reports
# Why we need it: The web dashboard needs aggregated spend, usage, savings, and budget telemetry filtered by scope.
# What it does: Authenticates a web session via `web_user` and returns dashboard aggregates from `function.dashboard`.
@app.get("/api/dashboard")
def dashboard(dept: str = "", team: str = "", member: str = "", u=Depends(web_user)):
    # Query and return aggregated telemetry metrics within the caller's authorized scope.
    return function.dashboard(dept, team, member, u)


# Why we need it: Sustainability reporting requires period-filtered energy and carbon emissions aggregates across authorized scopes.
# What it does: Authenticates a web session via `web_user` and returns carbon report data from `function.carbon_report`.
@app.get("/api/carbon")
def carbon_report(
    period: str = "monthly",
    dept: str = "",
    team: str = "",
    member: str = "",
    u=Depends(web_user),
):
    """All inference aggregates within an authorised scope; only history is bounded."""
    # Compute and return carbon/energy report aggregates for the requested period and scope filters.
    return function.carbon_report(period, dept, team, member, u)


# Why we need it: Load balancers, containers, and local launchers need an unauthenticated liveness/readiness endpoint.
# What it does: Exposes `GET /api/health` and delegates the health check to `function.health`.
@app.get("/api/health")
def health():
    # Return server and database health status.
    return function.health()


# Register browser-initiated device connection routes onto `app` with shared auth and rate-limiting dependencies.
install_connections(app, web_user, device, issue, throttle)
# Register desktop-initiated device connection routes onto `app` with shared web auth, token issuer, and throttling.
install_desktop_connections(app, web_user, issue, throttle)
# Locate the optional built frontend `static/` directory next to main.py.
static = Path(__file__).with_name("static")
# Mount frontend assets and the root SPA entrypoint only when a built `static/` bundle is present.
if static.exists():
    # Mount the compiled JS/CSS bundle directory at `/assets` if present inside `static/`.
    if (static / "assets").is_dir():
        # Serve static frontend asset files under `/assets`.
        app.mount("/assets", StaticFiles(directory=static / "assets"), name="assets")

    # Why we need it: Serving `index.html` at `/` lets the backend host the single-page web dashboard directly in production/Docker builds.
    # What it does: Returns `static/index.html` for `GET /` requests when the built frontend exists.
    @app.get("/")
    def index():
        # Serve the compiled frontend HTML entrypoint.
        return FileResponse(static / "index.html")


# Import the team publication, receipt, and billing reconciliation route installer.
from execution import install as install_execution

# Register execution/publication and billing reconciliation routes onto `app`.
install_execution(app)

# Import the user-initiated manual comparison and review route installer.
from manual import install as install_manual
# Register manual comparison/review routes onto `app`.
install_manual(app)
