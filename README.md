# AI Receipt

**AI Receipt** is a privacy-first AI usage telemetry, cost & carbon accounting, and prompt-optimisation platform for developer teams. It captures native OpenTelemetry (OTLP) and local agent telemetry from AI coding tools **without proxying model API requests** and **without retaining plaintext prompt content** on the server.

> **Start here for existing guides:** [MANUAL-REVIEW.md](MANUAL-REVIEW.md) (Overview, usage balance & manual review), [START-HERE.md](START-HERE.md) (code walkthrough), [RBAC.md](RBAC.md) (roles, migration & installer builds), and [OPERATIONS.md](OPERATIONS.md) (shared deployment, model provisioning & validation).

---

## Key Capabilities

- **Native Telemetry & Loopback OTLP Relay**: Captures usage from VS Code Copilot, Copilot CLI, Claude Code, Codex CLI, Gemini CLI, and Cursor via a loopback-only (`127.0.0.1`) relay ([integration/telemetry_relay.py](integration/telemetry_relay.py)) and strict allowlist sanitizer ([integration/trace_privacy.py](integration/trace_privacy.py)).
- **Cost, Currency & Carbon Accounting**: Estimates token costs from platform-configured rates first and public reference snapshots second ([backend/price.py](backend/price.py)), converts display views between **USD** and **INR** ([backend/currency.py](backend/currency.py)), and calculates illustrative energy (kWh) and $\text{CO}_2\text{e}$ footprints ([backend/environment.py](backend/environment.py)).
- **Privacy-Preserving Caching & Reuse**:
  - **Local encrypted cache** on Windows using DPAPI + SQLite (`answers-encrypted.sqlite3`) via [integration/local_cache.py](integration/local_cache.py) and [integration/auto_cache.py](integration/auto_cache.py).
  - **Team & private exact/semantic reuse** with explicit human review before reuse ([backend/execution.py](backend/execution.py), [backend/semantic_reuse.py](backend/semantic_reuse.py)).
- **Consent-Gated Prompt Optimisation**:
  - **Lossless prompt compression** via the pinned Caveman CLI binary + local verification ([backend/hybrid_compression.py](backend/hybrid_compression.py)).
  - **Offline RouteLLM model routing** with policy-calibrated tier selection ([backend/model_router.py](backend/model_router.py), [backend/model_selection.py](backend/model_selection.py)).
  - **Git-aware local repo indexing** generating compact navigation hints without uploading source files ([integration/repo_indexer/](integration/repo_indexer/)).
- **Multi-Tenant RBAC & Scoped Budgets**: Supports `owner`, `admin`, `department_head`, `team_lead`, `sustainability_officer`, and `member` roles with organisation, department, team, and personal budget/token allowances ([backend/rbac.py](backend/rbac.py), [backend/function.py](backend/function.py)).

---

## Architecture Overview

```
IDE / CLI Tools (VS Code Copilot, Claude, Gemini, Codex, Cursor)
   ├── Hooks (stdin/stdout) ──▶ integration/hook.py & native_advice.py
   │                             ├── Local DPAPI Cache (local_cache.py)
   │                             └── Pre-flight Review (/api/analyse, /api/hooks/*)
   └── OTLP Spans (127.0.0.1) ─▶ integration/telemetry_relay.py + trace_privacy.py
                                 └── POST /v1/traces
                                        │
                                        ▼
                      FastAPI Backend (backend/main.py + function.py)
                       ├── SQLAlchemy Core (backend/store.py -> SQLite / Postgres + pgvector)
                       ├── Redis Cache (optional prompt-match acceleration)
                       ├── RouteLLM + MiniLM + Caveman (offline CPU inference)
                       └── React 19 + Vite UI (frontend/src/*)
```

---

## Project Structure

| Folder / File | Purpose |
| :--- | :--- |
| [backend/](backend/) | FastAPI server (`main.py`, `function.py`), SQLAlchemy schema (`store.py`), RBAC (`rbac.py`), pricing (`price.py`), carbon (`environment.py`), routing (`model_router.py`, `model_selection.py`), semantic reuse (`semantic_reuse.py`), and Caveman compression (`hybrid_compression.py`). |
| [frontend/](frontend/) | React 19 + Vite dashboard (`src/pages/`, `src/components/`, `src/index.css`) with Overview, Carbon Footprint, Receipts, Findings, Team, Configuration, and Devices views. |
| [integration/](integration/) | Local IDE/CLI hooks (`hook.py`), loopback OTLP relay (`telemetry_relay.py`), privacy sanitizer (`trace_privacy.py`), DPAPI encrypted local cache (`local_cache.py`), desktop/portable setup wizards, SDK (`sdk.py`), and Git repo indexer (`repo_indexer/`). |
| [vscode-extension/](vscode-extension/) | `AI Receipt Connect` VS Code extension host (`extension.js`), `.vsix` packager (`package_vsix.py`), and bundled `runtime/` mirror of `integration/`. |
| [installer/](installer/) | PyInstaller spec (`AIReceipt-Setup.spec`) and PowerShell build script (`Build-Windows-Installer.ps1`) for packaging `AIReceipt-Setup.exe`. |
| [tests/](tests/) | Unit, integration, release, and browser smoke tests covering auth, RBAC, caching, telemetry, pricing, currency, compression, routing, and desktop setup. |
| Root launchers & Docker | `Run-Local.cmd` (local SQLite), `Start-Server.bat` (Docker), `Start-AI-Receipt.cmd` (desktop wizard), `Update-AI-Receipt.cmd`, `Dockerfile`, `compose.yaml`, `compose.host.yaml`, `Caddyfile`. |

---

## Quick Start

### Option 1: Local Windows Edition (SQLite, No Docker Required)

Requires **Python 3.12** and the Windows `py` launcher.

1. Double-click or run **`Run-Local.cmd`** from the repository root (first run creates `backend/.venv`, installs `backend/requirements-local.txt`, and configures `DATABASE_URL=sqlite:///./receipt.db`).
2. Keep the terminal window open and open:
   - **Dashboard**: http://127.0.0.1:8000/
   - **Swagger API Docs**: http://127.0.0.1:8000/docs
3. Stop the server anytime with `Ctrl+C`.

> **Note:** Local SQLite mode does not provision Redis, PostgreSQL `pgvector` search, RouteLLM/MiniLM weights, or live Copilot access.

### Option 2: Full Docker Stack (PostgreSQL + pgvector + Redis + ML Models)

1. Create `.env` at the project root with a strong `POSTGRES_PASSWORD`.
2. Run **`Start-Server.bat`** (or `docker compose up -d --build`) to start PostgreSQL (`db`), `redis`, one-shot weight provisioners (`router-init`, `embedding-init`, `compression-init`), and the `app` container on port `8000`.
3. For hosted HTTPS deployments with Caddy, layer `compose.host.yaml`:
   ```powershell
   docker compose -f compose.yaml -f compose.host.yaml up -d --build
   ```

---

## First Session & Pairing Workflow

1. **Register an Organisation**: Open the dashboard and register the initial account (becomes `owner`). Generate single-use invitations under **Team** for other members.
2. **Pair One Integration Per Machine**: Use **Devices** in the dashboard or run **`Start-AI-Receipt.cmd`** (`integration/desktop_setup.py`) after the server is running. Choose **either** the VS Code extension **or** workspace/desktop hooks per workspace—never both at once.
3. **API Testing in Swagger**: Call `POST /api/login` in `/docs` and pass the returned token in **Authorize**. Note that browser endpoints accept web sessions, while hook/OTLP ingestion endpoints require a device token.
4. **Upgrading Existing Installations**: Back up your database, keep your original `.env` (`POSTGRES_PASSWORD`) and `.match-key`, and never delete Docker volumes. Use **`Update-AI-Receipt.cmd`** for non-destructive updates.

---

## Frontend Development

Requires Node.js (v22 recommended in [START-HERE.md](START-HERE.md)):

```powershell
cd frontend
npm ci
npm run dev
```

Vite serves the UI at `http://127.0.0.1:5173` and proxies `/api` requests to `http://127.0.0.1:8000`. To update the bundled static frontend served by FastAPI, run `npm run build` and copy `frontend/dist/*` into `backend/static/`.

---

## Running Tests

### Python Unit & Integration Tests
```powershell
.\backend\.venv\Scripts\python.exe -m pip install -r backend/requirements-test.txt
.\backend\.venv\Scripts\python.exe -m unittest discover -s tests
```

### Frontend Unit Tests
```powershell
node --test frontend/tests/currency.test.js frontend/tests/mentor-ui.test.js frontend/tests/reporting.test.js
```

> Local test suites use temporary accounts, in-memory/temp SQLite databases, and mock fixtures. Real provider costs, Windows installer packaging, and hosted PostgreSQL environments require environment-specific verification before rollout.
