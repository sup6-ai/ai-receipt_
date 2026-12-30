# AI Receipt

**Understand what AI-assisted development is costing your team — in usage, money, and estimated environmental impact.**

AI Receipt is a developer-team platform for collecting AI tool usage telemetry, producing model-level usage receipts, estimating cost and carbon impact, and applying consent-based optimisation workflows. It combines a FastAPI service, a React dashboard, local developer-tool integrations, and a VS Code extension.

> **Project status:** Actively developed. Telemetry coverage, model pricing, and optimisation capabilities depend on the connected tool, its version, and deployment configuration. Cost and environmental figures are estimates, not provider invoices or audited emissions data.

## What it does

| Capability | Description |
| --- | --- |
| **Usage observability** | Ingests supported OpenTelemetry and local integration events, then groups usage by model, platform, organisation, department, team, member, and project. |
| **Cost visibility** | Resolves model rates from the platform catalogue first and reference snapshots where available; supports USD and INR display views. |
| **Environmental estimates** | Converts reported token usage into illustrative energy and CO₂e estimates using configured assumptions. |
| **Budgets and access control** | Provides scoped budgets and role-based access for owners, admins, department heads, team leads, sustainability officers, and members. |
| **Developer integrations** | Connects supported AI coding tools through local hooks, an OTLP relay, and the AI Receipt Connect VS Code extension. |
| **Consent-based optimisation** | Includes local caching, reviewed answer reuse, prompt analysis/compression, and optional local model-routing workflows. These features are policy- and configuration-dependent. |

## Architecture

~~~mermaid
flowchart LR
    A["AI coding tools<br/>IDE and CLI"] --> B["Local integrations<br/>hooks and VS Code extension"]
    B --> C["Loopback OTLP relay<br/>127.0.0.1"]
    C -->|usage telemetry| D["FastAPI backend"]
    D --> E["Telemetry normalisation"]
    E --> F[("SQLite or PostgreSQL<br/>+ pgvector")]
    D <--> G[("Redis<br/>optional cache")]
    D <--> H["Pricing, budgets<br/>and estimates"]
    D <--> I["React dashboard"]
    D --> J["Local optimisation services<br/>consent-gated"]
~~~

For component boundaries, data flow, and privacy notes, see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Supported integrations

The repository includes integration paths for **VS Code Copilot, Copilot CLI, Claude Code, Codex CLI, Gemini CLI, and Cursor**. The telemetry available from each source depends on its version, exporter behaviour, and local setup; unsupported or missing token attributes can result in partial usage records.

## Technology stack

| Layer | Technologies |
| --- | --- |
| Backend/API | Python 3.12, FastAPI, Uvicorn, Pydantic, SQLAlchemy 2 |
| Data | PostgreSQL 16, pgvector, SQLite for lightweight local mode, Redis |
| Frontend | React 19, JavaScript, Vite 6 |
| Telemetry | OpenTelemetry Protocol (OTLP), protobuf |
| Developer tooling | VS Code Extension API, Python integration hooks, local runtime utilities |
| Optimisation components | Local RouteLLM classifier, sentence embeddings, optional compression tooling |
| Deployment | Docker, Docker Compose, multi-stage Dockerfile, Caddy reverse proxy |

## Repository structure

The folders below describe the current source layout. Some distributable runtime files are generated from the canonical integration source; see [docs/REPOSITORY-STRUCTURE.md](docs/REPOSITORY-STRUCTURE.md) before editing or moving files.

~~~text
.
├── backend/                  # FastAPI app, data access, auth/RBAC, telemetry and pricing
│   ├── main.py               # Application entry point and lifecycle
│   ├── function.py           # Shared schemas and core API handlers
│   ├── store.py              # SQLAlchemy schema, engine and migrations
│   ├── telemetry*.py         # OTLP parsing and telemetry normalisation
│   ├── price.py              # Model-rate resolution
│   ├── environment.py        # Energy and CO₂e estimation
│   └── downloads/            # Client distribution assets
├── frontend/                  # React dashboard and Vite build
│   └── src/
│       ├── components/        # Reusable UI components
│       └── pages/             # Dashboard and account views
├── integration/               # Canonical local hooks, relay, cache and setup runtime
│   └── repo_indexer/          # Local repository indexing helpers
├── vscode-extension/          # AI Receipt Connect extension
│   └── runtime/               # Generated mirror of integration/ runtime modules
├── installer/                 # Windows installer build scripts
├── tests/                     # Python unit, integration and browser smoke tests
├── docs/                      # Architecture, development and repository guides
├── Dockerfile                 # Multi-stage UI + API image
├── compose.yaml               # Local/full-stack services
├── compose.host.yaml          # Hosted deployment override
├── Caddyfile                  # HTTPS reverse-proxy configuration
├── build_clients.py           # Synchronises and packages client runtimes
├── Run-Local.cmd              # Windows + SQLite development launcher
└── Start-Server.bat           # Docker Compose launcher for Windows
~~~

## Getting started

### Full stack with Docker

**Prerequisites:** Docker Engine or Docker Desktop with the Compose plugin.

1. Create your environment file:

   **PowerShell**
   ~~~powershell
   Copy-Item .env.example .env
   ~~~

   **macOS / Linux**
   ~~~bash
   cp .env.example .env
   ~~~

2. Replace the placeholder POSTGRES_PASSWORD in .env with a strong, unique value.
3. Build and start the stack:

   ~~~bash
   docker compose up -d --build
   ~~~

4. Open the dashboard and API documentation:

   - Dashboard: [http://127.0.0.1:8000/](http://127.0.0.1:8000/)
   - OpenAPI / Swagger: [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)

The Compose stack includes PostgreSQL with pgvector, Redis, model/asset provisioning services, and the FastAPI application. Persistent Docker volumes hold application data and provisioned assets. **Do not delete volumes when upgrading unless you intend to remove that data.**

For a public HTTPS deployment, configure DOMAIN in .env and use the [hosted Compose guide](docs/DEVELOPMENT.md#hosted-deployment).

### Lightweight local mode on Windows

**Prerequisites:** Python 3.12 and the Windows py launcher.

Run Run-Local.cmd from the repository root. It creates backend/.venv, installs the lightweight backend dependencies, selects local SQLite, and starts the API on 127.0.0.1:8000.

Local mode is intended for development and does not provision the full PostgreSQL/pgvector, Redis, or offline model stack.

### Frontend development

Start the backend first, then run the frontend development server:

~~~bash
cd frontend
npm ci
npm run dev
~~~

Vite serves the UI at [http://127.0.0.1:5173](http://127.0.0.1:5173) and proxies /api requests to the local backend on port 8000. To produce the production bundle, run npm run build.

## Tests and client packaging

Install the Python test dependencies and run the backend suite from the repository root:

~~~bash
python -m pip install -r backend/requirements-test.txt
python -m unittest discover -s tests
~~~

Run the frontend test files and production build:

~~~bash
node --test frontend/tests/*.test.js
cd frontend
npm ci
npm run build
~~~

To rebuild the portable setup package and VS Code extension from the canonical integration sources:

~~~bash
python build_clients.py
~~~

This command updates the generated vscode-extension/runtime/ mirror and builds client distribution assets under backend/downloads/. Do not edit the generated runtime copy by hand.

More detailed commands are in [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md).

## Documentation

| Document | What it covers |
| --- | --- |
| [Architecture](docs/ARCHITECTURE.md) | Components, event flow, storage boundaries, and privacy considerations |
| [Development guide](docs/DEVELOPMENT.md) | Local setup, Docker, tests, packaging, and hosted deployment |
| [Repository structure](docs/REPOSITORY-STRUCTURE.md) | Source-of-truth folders, generated assets, and maintenance-only files |
| [Start here](START-HERE.md) | Guided code walkthrough |
| [Operations](OPERATIONS.md) | Shared deployment, model provisioning, and validation |
| [RBAC](RBAC.md) | Roles, permissions, migrations, and installer builds |
| [Manual review](MANUAL-REVIEW.md) | Usage balance and manual-review workflow |
| [Hook replacement](README-HOOK-REPLACEMENT.md) | Hook migration and replacement notes |
| [Test results](TEST-RESULTS.md) | Recorded project test results |

## Contribution areas

Contributions are organised around the project boundaries:

| Area | Primary location |
| --- | --- |
| API, persistence, pricing, RBAC, and reporting | backend/ |
| Local telemetry, hooks, caching, and desktop setup | integration/ |
| Dashboard and frontend tests | frontend/ |
| VS Code extension and client packaging | vscode-extension/, build_clients.py |
| Automated tests | tests/, frontend/tests/ |
| Architecture and developer documentation | docs/ |

See [CONTRIBUTING.md](CONTRIBUTING.md) for the workflow and review checklist. Individual contributor attribution is available from the [GitHub contributors graph](https://github.com/sup6-ai/ai-receipt_/graphs/contributors).

## Security and data handling

- Keep .env, database files, private keys, pairing tokens, and local cache files out of Git.
- The local trace relay binds to loopback. The optional allow-list sanitizer removes prompt text and unknown OTLP fields when enabled; review the active client configuration rather than assuming every integration path uses identical filtering.
- Native telemetry accounting is metadata-oriented. Separate prompt-analysis and answer-reuse features have their own consent and retention behaviour; consult [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) before enabling them in a team deployment.
- Cost and carbon figures are modelled estimates. Validate provider rates, token coverage, and environmental assumptions before using the figures for financial or sustainability reporting.
- Report suspected vulnerabilities privately. See [SECURITY.md](SECURITY.md).

## License

A repository-wide open-source license has not been specified. The VS Code extension package currently declares UNLICENSED; do not assume that the source is available for unrestricted reuse or redistribution until the maintainers publish an explicit license.
