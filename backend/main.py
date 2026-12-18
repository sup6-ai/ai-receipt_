"""AI Receipt server. Native telemetry only; no model requests are proxied."""

import os
import threading
from contextlib import asynccontextmanager
from pathlib import Path

import function
from connection_flow import install as install_connections
from desktop_connection import install as install_desktop_connections
from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from function import manager, budget_manager, auth, device, issue, throttle, web_user
from maintenance import worker as retention_worker
from model_router import router, semantic_encoder
from reference_data import worker as fx_worker
from store import init


@asynccontextmanager
async def lifespan(app):
    init()
    router.load()
    semantic_encoder.load()
    stop = threading.Event()
    maintenance = threading.Thread(target=retention_worker, args=(stop,), daemon=True)
    maintenance.start()
    thread = None
    if os.getenv("REFERENCE_REFRESH") == "1":
        thread = threading.Thread(target=fx_worker, args=(stop,), daemon=True)
        thread.start()
    try:
        yield
    finally:
        stop.set()
        if thread:
            thread.join(timeout=10)
        maintenance.join(timeout=3)


app = FastAPI(title="AI Receipt", version="4.0.0", lifespan=lifespan, docs_url=None)

# Local Swagger assets and a separate initializer work with script-src 'self'.
swagger_dir = Path(__file__).with_name("swagger")
app.mount("/docs-assets", StaticFiles(directory=swagger_dir), name="swagger-assets")


@app.get("/docs", include_in_schema=False)
def swagger_docs():
    return FileResponse(swagger_dir / "index.html", media_type="text/html")


@app.exception_handler(RequestValidationError)
async def validation_error(req, exc):
    # Never echo submitted prompt text or credentials in validation responses.
    return JSONResponse(status_code=422, content={"detail": "Invalid request fields"})


# Browser requests use same origin. Bearer tokens are never cookies.
@app.middleware("http")
async def response_headers(req, call_next):
    origin = req.headers.get("origin")
    if origin and req.method not in ("GET", "HEAD", "OPTIONS"):
        host = req.headers.get("host", "")
        allowed = {f"http://{host}", f"https://{host}"}
        if origin not in allowed:
            return Response(status_code=403)
    res = await call_next(req)
    res.headers["X-Content-Type-Options"] = "nosniff"
    res.headers["X-Frame-Options"] = "DENY"
    res.headers["Referrer-Policy"] = "no-referrer"
    res.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    )
    if req.url.path.startswith(("/api/", "/otel/")):
        res.headers["Cache-Control"] = "no-store"
    return res


# Accounts
@app.post("/api/register")
def register(d: function.Register, req: Request):
    return function.register(d, req)


@app.post("/api/login")
def login(d: function.Login, req: Request):
    return function.login(d, req)


@app.get("/api/me")
def me(u=Depends(auth)):
    return function.me(u)


@app.post("/api/logout")
def logout(u=Depends(auth)):
    return function.logout(u)


# Organisation members
@app.post("/api/invitations")
def invite(d: function.Invite, u=Depends(manager)):
    return function.invite(d, u)


@app.get("/api/members")
def members(u=Depends(manager)):
    return function.members(u)


@app.patch("/api/members/{member_id}")
def change_member(member_id: str, d: function.MemberChange, u=Depends(manager)):
    return function.change_member(member_id, d, u)


# Devices
@app.post("/api/ownership/{member_id}")
def transfer(member_id: str, d: function.Transfer, req: Request, u=Depends(web_user)):
    return function.transfer(member_id, d, u, req)


@app.get("/api/devices")
def devices(u=Depends(web_user)):
    return function.devices(u)


@app.delete("/api/devices/{device_id}")
def revoke(device_id: str, u=Depends(web_user)):
    return function.revoke(device_id, u)


@app.post("/api/devices/pair-code")
def pair_code(u=Depends(web_user)):
    return function.pair_code(u)


@app.post("/api/devices/pair")
def pair(d: function.PairCode, req: Request):
    return function.pair(d, req)


# Configuration
@app.get("/api/settings")
def get_settings(u=Depends(budget_manager)):
    return function.get_settings(u)


@app.put("/api/settings")
def put_settings(d: function.OrganisationSettings, u=Depends(budget_manager)):
    return function.put_settings(d, u)


@app.get("/api/settings/scoped-budgets")
def get_scoped_budgets(u=Depends(budget_manager)):
    return function.get_scoped_budgets(u)


@app.put("/api/settings/scoped-budgets")
def put_scoped_budget(d: function.ScopedBudget, u=Depends(budget_manager)):
    return function.put_scoped_budget(d, u)


@app.get("/api/reference")
def reference(u=Depends(web_user)):
    return function.reference(u)


# Usage and optimisation
@app.post("/otel/v1/traces")
@app.post("/v1/traces")
async def ingest(req: Request, u=Depends(device)):
    return await function.ingest(req, u)


@app.post("/api/compress")
def compress_prompt(d: function.CompressionRequest, u=Depends(device)):
    return function.compress_prompt(d, u)


@app.delete("/api/matching/history")
def delete_matching_history(u=Depends(device)):
    return function.delete_matching_history(u)


@app.post("/api/analyse")
def analyse(d: function.Analyse, u=Depends(device)):
    return function.analyse(d, u)


@app.post("/api/hooks/local-decision")
def local_decision(d: function.LocalDecision, u=Depends(device)):
    return function.local_decision(d, u)


@app.post("/api/decision")
def decide(d: function.Decision, u=Depends(device)):
    return function.decide(d, u)


@app.post("/api/tool")
def tool_event(d: function.ToolEvent, u=Depends(device)):
    return function.tool_event(d, u)


# Reports
@app.get("/api/dashboard")
def dashboard(dept: str = "", team: str = "", member: str = "", u=Depends(web_user)):
    return function.dashboard(dept, team, member, u)


@app.get("/api/carbon")
def carbon_report(
    period: str = "monthly",
    dept: str = "",
    team: str = "",
    member: str = "",
    u=Depends(web_user),
):
    """All inference aggregates within an authorised scope; only history is bounded."""
    return function.carbon_report(period, dept, team, member, u)


@app.get("/api/health")
def health():
    return function.health()


install_connections(app, web_user, device, issue, throttle)
install_desktop_connections(app, web_user, issue, throttle)
static = Path(__file__).with_name("static")
if static.exists():
    if (static / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=static / "assets"), name="assets")

    @app.get("/")
    def index():
        return FileResponse(static / "index.html")


from execution import install as install_execution

install_execution(app)

from manual import install as install_manual
install_manual(app)

from applied_savings import install as install_applied_savings
install_applied_savings(app)
