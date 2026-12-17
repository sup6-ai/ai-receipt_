# AI Receipt

<p align="center">
  <strong>Make AI usage visible. Make its cost understandable. Make optimisation accountable.</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white" alt="Python 3.12" />
  <img src="https://img.shields.io/badge/FastAPI-API-009688?logo=fastapi&logoColor=white" alt="FastAPI" />
  <img src="https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black" alt="React 19" />
  <img src="https://img.shields.io/badge/Vite-6-646CFF?logo=vite&logoColor=white" alt="Vite" />
  <img src="https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white" alt="Docker Compose" />
  <img src="https://img.shields.io/badge/OpenTelemetry-OTLP-7B42BC?logo=opentelemetry&logoColor=white" alt="OpenTelemetry" />
</p>

AI Receipt is a privacy-aware AI observability and optimisation platform for developer teams. It brings AI activity, estimated model expenditure, token usage, environmental estimates, and reviewed optimisation opportunities into one dashboard.

It is designed to work alongside existing AI coding tools. AI Receipt does **not** act as a model gateway: provider inference requests are not routed through the AI Receipt server. Local integrations collect supported telemetry and, where explicitly enabled, offer reviewable optimisation workflows.

> **Branch note:** This README is being maintained on **main**. The application source currently lives on the [development branch](https://github.com/sup6-ai/ai-receipt_/tree/development). The main branch is documentation-only at the moment. To run the project, clone the repository and switch to development.

**[Browse the source code on development](https://github.com/sup6-ai/ai-receipt_/tree/development)** · **[Backend](https://github.com/sup6-ai/ai-receipt_/tree/development/backend)** · **[Frontend](https://github.com/sup6-ai/ai-receipt_/tree/development/frontend)** · **[Integrations](https://github.com/sup6-ai/ai-receipt_/tree/development/integration)** · **[VS Code extension](https://github.com/sup6-ai/ai-receipt_/tree/development/vscode-extension)**

---

## Table of contents

- [The problem](#the-problem)
- [What AI Receipt does](#what-ai-receipt-does)
- [Architecture](#architecture)
- [Technology stack](#technology-stack)
- [Project structure](#project-structure)
- [Getting started](#getting-started)
- [Privacy and security](#privacy-and-security)
- [Cost and carbon methodology](#cost-and-carbon-methodology)
- [Testing and verification](#testing-and-verification)
- [Current limitations](#current-limitations)
- [Team contributions](#team-contributions)
- [Documentation and notices](#documentation-and-notices)

## The problem

AI coding assistants can make development faster, but teams often have limited visibility into how much AI activity is taking place and what it may cost. Usage can be spread across different tools, models, users, teams, and projects.

Teams need to answer practical questions:

- Which tools and models are being used?
- How many calls and tokens are being reported?
- What is the estimated cost of that usage?
- Where is usage concentrated across people, teams, and projects?
- Which repeated operations may be worth reviewing?
- What is the estimated environmental footprint, and how reliable is that estimate?

AI Receipt brings these questions into a single usage and review workflow.

## What AI Receipt does

| Area | What is implemented |
|---|---|
| **AI usage observability** | Ingests supported OpenTelemetry traces and local integration events; normalises model, platform, token, timing, trace, and tool metadata. |
| **Cost and currency reporting** | Estimates call and aggregate costs using configured model rates and public reference pricing where available; supports USD and INR display. |
| **Carbon reporting** | Calculates illustrative energy and CO₂e estimates and displays the assumptions behind them. |
| **Receipts and traces** | Provides event-level receipts and trace views that group related model and tool activity. |
| **Organisation views** | Supports organisation, department, team, and personal usage scopes, with role-based access control. |
| **Budgets and allowances** | Tracks monetary budgets and token allocations at supported organisation, department, and team scopes. These are reporting controls, not provider-side spend enforcement. |
| **Optimisation review** | Presents prompt-compression, model-price, repetition, cache, and similarity opportunities for a person to review. |
| **Private answer reuse** | Supports a local encrypted cache and optional team answer reuse. Candidate answers require user review before reuse. |
| **Developer integrations** | Includes local hooks, an authenticated OTLP relay, a Python SDK, repository indexing helpers, and the AI Receipt Connect VS Code extension. |

### Dashboard areas

The React workspace includes the following views, shown according to the signed-in user's permissions:

- **Overview and analytics** — usage summaries, trends, model/platform breakdowns, and budget information.
- **Carbon** — energy and CO₂e estimates with methodology notes.
- **Receipts** — recent inference events, trace timelines, receipt previews, and CSV export.
- **Findings / optimisation** — proposed opportunities, comparisons, and accept/reject history.
- **Team and organisation** — member management, roles, and scoped reporting.
- **Devices** — connect, inspect, and revoke paired integrations.
- **Configuration** — currency, budgets, token allowances, matching preferences, and team-answer settings.

## Architecture

AI Receipt separates local collection, backend processing, storage, and dashboard presentation.

~~~mermaid
flowchart TB
    subgraph LOCAL["Developer workstation"]
        IDE["AI coding tools / IDEs / CLIs"]
        HOOK["Local hooks and AI Receipt Connect"]
        CACHE["Private encrypted cache"]
        RELAY["Loopback OTLP relay"]
        SAN["Allow-list trace filtering"]
        IDE --> HOOK
        HOOK <--> CACHE
        IDE --> RELAY --> SAN
    end

    SAN -->|"Authenticated metadata telemetry"| API["FastAPI backend"]
    HOOK -->|"Consent-gated review / device requests"| API

    subgraph SERVER["AI Receipt service"]
        API --> NORMAL["Telemetry normalisation"]
        API --> AUTH["Authentication, RBAC and budgets"]
        NORMAL --> RECEIPT["Receipt and usage accounting"]
        RECEIPT --> PRICE["Cost and currency estimates"]
        RECEIPT --> CARBON["Energy and CO2e estimates"]
        API --> OPT["Optimisation and answer-review services"]
        NORMAL --> DB[("SQLite or PostgreSQL + pgvector")]
        AUTH --> DB
        RECEIPT --> DB
        OPT --> DB
        OPT <--> REDIS[("Optional Redis cache")]
        API --> UI["React dashboard"]
    end
~~~

### Request and receipt lifecycle

1. **Connect a tool.** A user pairs a workstation or VS Code integration with an AI Receipt account.
2. **Collect locally.** Supported hooks and exporters observe eligible activity. The local relay accepts OTLP on loopback and forwards authenticated telemetry.
3. **Filter and normalise.** Telemetry adapters recognise supported operation and platform metadata, validate identifiers and numeric counts, and ignore unknown or unsupported spans.
4. **Record usage.** The backend stores normalised events and links related spans using trace identifiers. Missing token counts remain unknown rather than being silently fabricated.
5. **Estimate cost and impact.** Pricing, currency, and environmental modules calculate estimates from the available usage data and configured/reference factors.
6. **Review opportunities.** Optional optimisation services can prepare compression, model, cache, repeated-tool, or answer-reuse candidates. The user remains in control of accepted changes.
7. **Explore the dashboard.** Role-scoped API responses feed the React workspace and its reports.

### Main API areas

The FastAPI application exposes endpoints for registration and login, member invitations and role management, device pairing, settings and scoped budgets, dashboards and carbon reports, telemetry ingestion, prompt analysis, compression, tool events, decisions, and SDK/hook receipts.

Useful endpoints during development include:

| Endpoint | Purpose |
|---|---|
| <code>POST /api/register</code>, <code>POST /api/login</code> | Create an organisation or sign in. |
| <code>GET /api/dashboard</code> | Retrieve role- and filter-scoped dashboard data. |
| <code>GET /api/carbon</code> | Retrieve the carbon report. |
| <code>POST /v1/traces</code>, <code>POST /otel/v1/traces</code> | Receive device-authenticated OTLP trace data. |
| <code>POST /api/analyse</code>, <code>POST /api/compress</code> | Request an optimisation analysis or compression proposal. |
| <code>POST /api/decision</code> | Record a user's decision on a finding. |
| <code>GET /api/health</code> | Check backend health. |

The interactive API documentation is served at <code>/docs</code>.

## Technology stack

| Layer | Technologies | Purpose |
|---|---|---|
| Backend language | **Python 3.12** | API, business logic, telemetry processing, optimisation, and integrations. |
| API framework | **FastAPI**, **Uvicorn**, **Pydantic** | REST endpoints, validation, and ASGI serving. |
| Data access | **SQLAlchemy 2** | Database schema, queries, and migrations. |
| Local database | **SQLite** | Lightweight local Windows mode. |
| Team database | **PostgreSQL 16**, **pgvector**, **Psycopg 3** | Persistent multi-user storage and vector-backed matching. |
| Cache | **Redis 7** | Optional acceleration and short-lived matching/loop state. |
| Telemetry | **OpenTelemetry OTLP**, <code>opentelemetry-proto</code> | Trace ingestion and metadata normalisation. |
| Frontend | **React 19**, **React DOM 19** | Interactive dashboard. |
| Frontend tooling | **Vite 6**, **Node.js 22** | Development server and production asset build. |
| Local model support | **PyTorch CPU**, **Hugging Face Transformers**, **Hugging Face Hub**, **Safetensors** | Optional offline routing and embedding model loading. |
| Routing and similarity | **RouteLLM BERTRouter**, **MiniLM** | Optional model-difficulty scoring and semantic matching. |
| Compression | **Caveman CLI** | Local structured/repetition compression proposals with a verification step. |
| Desktop integration | **VS Code Extension API**, **JavaScript**, **Tkinter**, **Windows DPAPI** | Editor commands, desktop setup, local approval UI, and protected local credentials/cache. |
| Packaging | **PyInstaller**, **PowerShell** | Build the standalone Windows setup application. |
| Deployment | **Docker**, **Docker Compose**, **Caddy** | Multi-service deployment and optional HTTPS reverse proxy. |
| Tests | **Python unittest / pytest**, **httpx**, **Node.js test runner** | Backend, integration, and frontend regression checks. |

## Project structure

The following is the main runtime and developer-facing layout from the development branch. Generated bundles, vendored Swagger assets, patch payloads, and dated backup snapshots are not expanded here.

~~~text
ai-receipt_/
├── backend/
│   ├── main.py                  # FastAPI application, lifecycle, routes and static UI
│   ├── function.py              # Core schemas, auth, settings, analysis and dashboard logic
│   ├── store.py                 # SQLAlchemy schema, database engine and migrations
│   ├── telemetry.py             # OTLP span parsing and event normalisation
│   ├── telemetry_adapter.py     # Platform and token attribute adapters
│   ├── price.py                 # Model-rate lookup and usage-cost calculation
│   ├── currency.py              # USD/INR conversion and budget views
│   ├── environment.py           # Illustrative energy and carbon estimates
│   ├── reference_data.py        # Public model-price and FX reference snapshots
│   ├── rbac.py                  # Permissions and data-scope filtering
│   ├── security.py              # Password, token and HMAC primitives
│   ├── execution.py             # SDK receipts and private/team answer reuse
│   ├── semantic_reuse.py        # Embedding-based candidate lookup and review
│   ├── model_router.py          # Optional local routing and semantic encoder
│   ├── model_selection.py       # Policy-based model-tier selection
│   ├── optimisation.py          # Recommendation and comparison logic
│   ├── hybrid_compression.py    # Verified local compression adapter
│   ├── connection_flow.py       # Browser-approved device enrolment
│   ├── desktop_connection.py    # Desktop device approval workflow
│   ├── requirements*.txt        # Runtime, local, model and test dependencies
│   └── static/                  # Built dashboard assets served by FastAPI
│
├── frontend/
│   ├── src/
│   │   ├── App.jsx, api.js      # Authentication shell and API client
│   │   ├── pages/               # Login, overview, receipts, findings, team, settings
│   │   ├── components/          # Dashboard, carbon, receipt, device and review UI
│   │   ├── shared.jsx           # Shared UI/API helpers
│   │   └── index.css            # Application styles and themes
│   ├── tests/                   # Frontend regression tests
│   ├── package.json
│   └── vite.config.js
│
├── integration/
│   ├── hook.py                  # Local AI tool lifecycle hook
│   ├── telemetry_relay.py       # Authenticated loopback OTLP relay
│   ├── trace_privacy.py         # Local allow-list trace filtering
│   ├── auto_cache.py            # Eligible completed-answer capture/reuse
│   ├── local_cache.py           # Windows DPAPI-protected SQLite cache
│   ├── desktop_setup.py         # Desktop setup wizard and runtime dispatcher
│   ├── extension_bridge.py      # VS Code-to-local-runtime bridge
│   ├── sdk.py                   # Provider-neutral Python SDK
│   ├── provider_adapter.py      # Optional client-side provider adapter
│   └── repo_indexer/            # Local code indexing and context hints
│
├── vscode-extension/
│   ├── extension.js             # AI Receipt Connect extension host
│   └── runtime/                 # Bundled integration runtime for VS Code
│
├── installer/
│   └── Build-Windows-Installer.ps1
├── tests/                       # Backend and integration test suites
├── mentor-feedback-patch/       # Reviewable mentor-feedback patch payload
├── optimisation-patch/          # Reviewable optimisation patch payload
├── compose.yaml                 # Local multi-container stack
├── compose.host.yaml            # Hosted deployment override
├── Dockerfile                   # Frontend build + Python runtime image
├── Caddyfile                    # HTTPS reverse-proxy configuration
├── Run-Local.cmd                # Local SQLite launcher for Windows
├── Start-Server.bat             # Docker Compose launcher for Windows
├── Start-AI-Receipt.cmd         # Desktop integration setup launcher
├── Update-AI-Receipt.cmd        # Non-destructive update helper
├── MANUAL-REVIEW.md
├── OPERATIONS.md
├── RBAC.md
├── START-HERE.md
└── TEST-RESULTS.md
~~~

### Important modules at a glance

**Backend and data**
- <code>main.py</code> assembles the FastAPI application and starts database/model/maintenance workers.
- <code>function.py</code> contains the central Pydantic schemas, authentication and session handling, invitations, member changes, budget/settings operations, telemetry ingestion, analysis, and dashboard/report logic.
- <code>store.py</code> defines the SQLAlchemy tables and additive startup migrations.
- <code>telemetry.py</code> and <code>telemetry_adapter.py</code> parse OTLP spans, identify supported operations/platforms, and normalise token and timing fields.
- <code>price.py</code>, <code>reference_data.py</code>, <code>currency.py</code>, and <code>environment.py</code> handle rate lookup, reference snapshots, currency display, and impact estimates.
- <code>rbac.py</code> and <code>security.py</code> centralise permission checks, data scoping, password hashing, token generation, and prompt-match HMACs.

**Optimisation and integrations**
- <code>execution.py</code> records SDK receipts and implements approved private/team answer reuse.
- <code>semantic_reuse.py</code> ranks possible semantic matches; a candidate is not treated as proof of equivalence and must be reviewed.
- <code>model_router.py</code> and <code>model_selection.py</code> support local model scoring and policy-driven recommendations. Routing requires a calibrated policy; the bundled policy is disabled by default.
- <code>hybrid_compression.py</code> wraps a local Caveman binary and returns a candidate only when the local verification checks pass.
- <code>integration/hook.py</code>, <code>auto_cache.py</code>, and <code>local_cache.py</code> implement local hook and cache workflows.
- <code>integration/repo_indexer/</code> builds a local repository index and compact code-navigation hints.
- <code>vscode-extension/</code> provides the editor-side connect, configure, health-check, preferences, and disconnect commands.

## Getting started

> Run commands from a Windows machine for the supplied .cmd and .bat launchers. The repository's current runnable code is on development.

### 1. Clone the source branch

~~~powershell
git clone https://github.com/sup6-ai/ai-receipt_.git
cd ai-receipt_
git switch development
~~~

### 2. Option A — lightweight local mode (SQLite)

Requirements: **Python 3.12** and the Windows <code>py</code> launcher.

Run the launcher from the repository root:

~~~powershell
.\Run-Local.cmd
~~~

On first run it creates <code>backend/.venv</code>, installs <code>backend/requirements-local.txt</code>, selects a local SQLite database, and starts the API server.

- Dashboard: <code>http://127.0.0.1:8000/</code>
- API documentation: <code>http://127.0.0.1:8000/docs</code>
- Health check: <code>http://127.0.0.1:8000/api/health</code>

You can also follow the manual steps in [START-HERE.md](https://github.com/sup6-ai/ai-receipt_/blob/development/START-HERE.md).

**Local-mode note:** this is a lightweight development path. It does not provision the full PostgreSQL/pgvector and Redis stack or the optional routing/embedding/compression model assets.

### 3. Option B — full Docker Compose stack

Requirements: Docker Desktop with Docker Compose.

Create a <code>.env</code> file in the repository root. At minimum, set a strong private database password:

~~~dotenv
POSTGRES_PASSWORD=replace-with-a-strong-unique-password
~~~

Do not commit <code>.env</code> or paste real secrets into issues or screenshots. Start the stack:

~~~powershell
docker compose up -d --build
~~~

The Compose stack includes:
- PostgreSQL 16 with pgvector for persistent team data.
- Redis 7 for optional cache and matching acceleration.
- The FastAPI application and compiled React dashboard.
- Optional setup-profile jobs for the local routing, matching/embedding, and compression assets.

Check service health:

~~~powershell
Invoke-RestMethod http://127.0.0.1:8000/api/health
~~~

The model setup jobs are optional and require network access when downloading their pinned assets:

~~~powershell
docker compose --profile setup run --rm provision-router
docker compose --profile setup run --rm provision-matching
docker compose --profile setup run --rm provision-compression
docker compose restart app
~~~

For a hosted HTTPS deployment, configure <code>POSTGRES_PASSWORD</code> and <code>DOMAIN</code> in <code>.env</code>, point DNS at the host, and use the Caddy override:

~~~powershell
docker compose -f compose.yaml -f compose.host.yaml up -d --build
~~~

Read [OPERATIONS.md](https://github.com/sup6-ai/ai-receipt_/blob/development/OPERATIONS.md) before deploying a shared server or changing existing volumes and secrets.

### 4. Frontend development

Requirements: **Node.js 22** is recommended.

~~~powershell
cd frontend
npm ci
npm run dev
~~~

Vite starts the dashboard development server at <code>http://127.0.0.1:5173</code>. Keep the backend running on port <code>8000</code> so the frontend can call the API through the development proxy.

Create the production frontend bundle with:

~~~powershell
npm run build
~~~

The Dockerfile performs this frontend build as its first stage and copies the generated assets into the FastAPI image.

### 5. Connect a developer tool

1. Start the AI Receipt server and sign in or register an organisation.
2. Open **Devices** in the dashboard.
3. Start the VS Code connection flow or run <code>Start-AI-Receipt.cmd</code> for the desktop setup wizard.
4. Review the requested connection and integration preferences before approving.
5. Install/enable the selected integration and confirm its connection status.
6. Generate supported AI activity and check that receipts appear in the dashboard.

The VS Code extension is named **AI Receipt Connect**. Its commands include connecting, configuring the current workspace, editing optimisation preferences, checking connection health, and disconnecting the device. See the [extension guide](https://github.com/sup6-ai/ai-receipt_/blob/development/vscode-extension/README.md).

## Privacy and security

Privacy is a design constraint, but different workflows handle different data. Review the details before enabling features for confidential work.

- **Telemetry filtering:** the standalone local relay includes an allow-list sanitizer that drops prompt text and unsupported span fields before forwarding eligible OTLP traces. The backend normalises supported metadata and does not need raw prompts to create usage receipts.
- **Local credentials:** device credentials are protected through the Windows DPAPI vault in the supported Windows desktop workflow. Server-side passwords and bearer tokens are stored as derived hashes, not plaintext values.
- **Local answer cache:** the Windows private cache uses encrypted SQLite storage and does not fall back to a plaintext cache when secure local storage is unavailable.
- **Prompt review and matching:** manual prompt review, semantic processing, and some optimisation workflows can transmit eligible text transiently to the configured AI Receipt server when the relevant feature is enabled. These are separate from metadata-only OTLP receipt collection.
- **Shared team answers:** an explicitly published answer is stored in readable form in the application database so authorised team members can retrieve it. Publish non-confidential content only.
- **Human approval:** exact/semantic reuse and optimisation suggestions are review workflows. Similarity does not prove that two prompts are equivalent; inspect the returned answer before accepting reuse.
- **Device access:** device tokens can be revoked from the dashboard. Revocation cannot instantly erase files on an offline workstation.

The VS Code integration documentation also notes that managed editor settings can override telemetry exporter defaults. Verify the effective exporter configuration before enabling telemetry collection.

## Cost and carbon methodology

### Estimated cost

Cost reporting uses the best available model rate for the event:
1. Platform-configured rates take priority.
2. Public model-price reference data can be used as a fallback when a matching rate is available.
3. Input, output, and reported cache-token counts are handled separately where the provider reports them.
4. Missing rates or usage values remain unavailable rather than being presented as exact billing data.

Currency views support USD and INR using reference exchange-rate data. These values are **estimates**, not a substitute for provider invoices or billing exports.

### Estimated environmental impact

The current environmental module uses an illustrative workload proxy and a global electricity-grid intensity factor. Its documented basis is an estimated GPT-4o workload energy figure normalised per token and a 2025 global grid intensity value.

The general relationship is:

~~~text
Estimated CO2e (kg)
    = Estimated energy (kWh) × grid carbon intensity (kg CO2e/kWh)
~~~

**Important:** these are scenario estimates, not direct measurements of provider data-centre electricity or emissions. The current proxy is not model-specific and does not fully represent regional electricity mix, hardware, utilisation, PUE, embodied emissions, or cache effects. The dashboard exposes the estimation basis so results can be interpreted appropriately.

### Savings evidence

A recommendation being accepted does not by itself establish a financial saving. Provider cost estimates, model-price comparisons, and independently reviewed billing evidence are different measures. The reconciliation workflow described in <code>OPERATIONS.md</code> requires reviewed comparable evidence before reporting reconciled differences.

## Testing and verification

The repository contains Python unit/integration suites and frontend Node.js tests.

### Backend and integration tests

~~~powershell
py -3.12 -m pip install -r backend/requirements-test.txt
py -3.12 -m unittest discover -s tests
~~~

### Frontend tests

~~~powershell
cd frontend
node --test tests/*.test.js
~~~

The checked-in [TEST-RESULTS.md](https://github.com/sup6-ai/ai-receipt_/blob/development/TEST-RESULTS.md) records **130 selected checks** from a documented verification run. It also lists environment-specific checks that were not established by those suites, including live Windows/VS Code behaviour, real provider behaviour, Docker builds, and hosted PostgreSQL/Redis rollout. Treat that report as recorded test evidence, not a claim that every environment or optional feature has been verified.

## Current limitations

- Supported tools and exporters expose different metadata. Token coverage depends on what the source actually reports.
- Estimated prices depend on model IDs, pricing snapshots, and available provider metadata.
- Environmental values are illustrative estimates, not measured emissions.
- The local SQLite mode is not equivalent to the full PostgreSQL/pgvector/Redis deployment.
- RouteLLM routing must remain disabled until a representative policy has been calibrated and reviewed. A local routing score does not guarantee that an external native AI tool will switch models.
- Semantic matching is advisory. It must not be treated as proof that a stored answer fits a new task.
- Native hooks cannot guarantee that every external client will honour a cancellation or transformation decision.
- Budget settings provide reporting and allowance visibility; they do not enforce provider-side spending limits.
- A live rollout still needs environment-specific validation, security review, backups, and restore testing.

## Team contributions

AI Receipt covers several engineering workstreams. The table below documents the areas of contribution represented in the codebase; it deliberately does not assign individual names to modules without reliable attribution.

| Workstream | Contribution represented in the project | Evidence in the repository |
|---|---|---|
| **Product and architecture** | Problem definition, system boundaries, telemetry-to-receipt workflow, privacy requirements, and optimisation review model. | <code>README.md</code>, <code>START-HERE.md</code>, <code>MANUAL-REVIEW.md</code>, architecture and operations notes. |
| **Backend and data** | FastAPI endpoints, validation, authentication, database schema, migrations, tenant scoping, RBAC, usage aggregation, and health checks. | <code>backend/main.py</code>, <code>function.py</code>, <code>store.py</code>, <code>rbac.py</code>, <code>security.py</code>. |
| **Telemetry and accounting** | OTLP parsing, platform adapters, token normalisation, model pricing, currency conversion, and environmental estimates. | <code>backend/telemetry.py</code>, <code>telemetry_adapter.py</code>, <code>price.py</code>, <code>currency.py</code>, <code>environment.py</code>, <code>reference_data.py</code>. |
| **Optimisation and reuse** | Prompt analysis, compression proposals, model selection, local/private caching, semantic candidate review, and team answer publication. | <code>backend/optimisation.py</code>, <code>model_router.py</code>, <code>model_selection.py</code>, <code>hybrid_compression.py</code>, <code>semantic_reuse.py</code>, <code>execution.py</code>, <code>integration/</code>. |
| **Frontend and UX** | Authentication flow, dashboard navigation, overview, receipts, carbon, findings, team/member controls, devices, configuration, and themes. | <code>frontend/src/App.jsx</code>, <code>pages/</code>, <code>components/</code>, <code>api.js</code>, <code>index.css</code>. |
| **Developer tooling and deployment** | VS Code extension, desktop pairing wizard, Windows installer build, Docker services, hosted HTTPS configuration, and update scripts. | <code>vscode-extension/</code>, <code>integration/desktop_setup.py</code>, <code>installer/</code>, <code>Dockerfile</code>, <code>compose*.yaml</code>, <code>Caddyfile</code>. |
| **Quality and verification** | Regression tests for API, telemetry, permissions, caching, pricing, routing, UI behaviour, and desktop setup. | <code>tests/</code>, <code>frontend/tests/</code>, <code>TEST-RESULTS.md</code>. |

### Individual attribution

The current development branch history is too limited to verify who owned each workstream: the initial project commit contains placeholder author metadata, and no pull requests are recorded in this repository's history. Add the confirmed names and GitHub handles of the team members below, based on your team's actual task allocation and review records.

| Team member | GitHub handle | Confirmed contribution |
|---|---|---|
| Add team member name | <code>@github-handle</code> | Add the modules/features they implemented or tested. |
| Add team member name | <code>@github-handle</code> | Add the modules/features they implemented or tested. |
| Add team member name | <code>@github-handle</code> | Add the modules/features they implemented or tested. |

## Documentation and notices

For deeper project walkthroughs, use these guides on the development branch:

- [START-HERE.md](https://github.com/sup6-ai/ai-receipt_/blob/development/START-HERE.md) — beginner-friendly code and request walkthrough.
- [MANUAL-REVIEW.md](https://github.com/sup6-ai/ai-receipt_/blob/development/MANUAL-REVIEW.md) — how prompt and receipt review workflows behave.
- [RBAC.md](https://github.com/sup6-ai/ai-receipt_/blob/development/RBAC.md) — roles, scopes, ownership transfer, and upgrades.
- [OPERATIONS.md](https://github.com/sup6-ai/ai-receipt_/blob/development/OPERATIONS.md) — shared deployment, model provisioning, routing calibration, and operational checks.
- [TEST-RESULTS.md](https://github.com/sup6-ai/ai-receipt_/blob/development/TEST-RESULTS.md) — documented verification results and limitations.
- [NOTICE.md](https://github.com/sup6-ai/ai-receipt_/blob/development/NOTICE.md) and the bundled third-party notices — attribution and licence information for adapted components.

The repository does not currently provide one project-wide root <code>LICENSE</code> file. Third-party notices such as the RouteLLM Apache-2.0 notice and TraceRoost MIT notice apply to their respective components; they should not be interpreted as a licence for the entire AI Receipt project.

---

<p align="center">
  <strong>AI Receipt — accountable AI usage, from the first call to the final receipt.</strong>
</p>
