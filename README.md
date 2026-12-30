# AI Receipt

**Know what AI-assisted development costs your team — in usage, money, and estimated environmental impact.**

AI Receipt is an AI usage observability and optimisation platform for developer teams. It collects telemetry from supported AI coding tools, turns usage into model-level receipts, estimates cost and carbon impact, and provides team-level visibility through a web dashboard.

## Overview

AI Receipt helps engineering teams answer:

- Which AI models and tools are being used?
- How much usage and estimated cost is associated with each team, project, or developer?
- What is the estimated environmental impact of that usage?
- Where could caching, model selection, or other optimisation workflows reduce unnecessary usage?

## Key features

| Feature | What it provides |
| --- | --- |
| **AI usage tracking** | OpenTelemetry and local integration events from supported AI coding tools. |
| **Cost estimation** | Model-level cost estimates using configured pricing data, with USD and INR display support. |
| **Carbon estimation** | Illustrative energy and CO₂e estimates based on configured assumptions. |
| **Team analytics** | Usage views across organisations, departments, teams, members, and projects. |
| **Budgets and RBAC** | Role-based access and scoped usage/budget controls. |
| **Optimisation** | Local caching, reviewed answer reuse, prompt analysis/compression, and optional model-routing workflows. |

## Architecture

~~~mermaid
flowchart LR
    A["AI coding tools<br/>IDE and CLI"] --> B["Local integrations<br/>hooks and VS Code extension"]
    B --> C["OTLP relay<br/>127.0.0.1"]
    C --> D["FastAPI backend"]
    D --> E["Telemetry processing"]
    E --> F[("PostgreSQL / SQLite<br/>+ pgvector")]
    D <--> G[("Redis")]
    D --> H["Pricing and impact estimates"]
    D <--> I["React dashboard"]
~~~

## Technology stack

| Layer | Technologies |
| --- | --- |
| Backend | Python 3.12, FastAPI, Uvicorn, Pydantic, SQLAlchemy |
| Frontend | React 19, JavaScript, Vite 6 |
| Database and cache | PostgreSQL 16, pgvector, SQLite, Redis |
| Telemetry | OpenTelemetry Protocol (OTLP), protobuf |
| Integrations | VS Code Extension API, Python hooks, local runtime |
| Deployment | Docker, Docker Compose, Caddy |

## Repository structure

```text
.
├── backend/              # FastAPI application, APIs, database, telemetry and pricing
├── frontend/             # React dashboard
├── integration/          # Local hooks, OTLP relay, cache and setup tools
├── vscode-extension/     # AI Receipt Connect extension
│   └── runtime/          # Generated copy of integration runtime modules
├── installer/            # Windows installer build scripts
├── tests/                # Backend tests
├── docs/                 # Architecture and developer documentation
├── Dockerfile
├── compose.yaml
├── compose.host.yaml
├── build_clients.py
└── README.md
```

**Runtime source note:** `integration/` is the canonical source for the Python client runtime. The files under `vscode-extension/runtime/` are generated from it by `build_clients.py`; make runtime changes in `integration/` first.

## Getting started

### Full stack with Docker

**Requirements:** Docker Engine or Docker Desktop with Docker Compose.

1. Copy the example environment file:

   ```bash
   cp .env.example .env
   ```

   On Windows PowerShell, use `Copy-Item .env.example .env`.

2. Set a strong, unique `POSTGRES_PASSWORD` in `.env`.
3. Build and start the application:

   ```bash
   docker compose up -d --build
   ```

4. Open the dashboard:

   - Dashboard: http://127.0.0.1:8000/
   - API documentation: http://127.0.0.1:8000/docs

The full stack uses PostgreSQL with pgvector, Redis, the FastAPI application, and supporting asset/model provisioning services. Docker volumes persist application data; do not remove them during routine upgrades.

For HTTPS deployment with Caddy, configure `DOMAIN` in `.env` and follow [the development guide](docs/DEVELOPMENT.md#hosted-deployment).

### Lightweight local mode on Windows

**Requirements:** Python 3.12 and the Windows `py` launcher.

Run `Run-Local.cmd` from the repository root. It creates a virtual environment, installs the lightweight backend dependencies, selects SQLite, and starts the API at http://127.0.0.1:8000/.

This mode is intended for basic development and does not include the full PostgreSQL/pgvector, Redis, or offline model stack.

### Frontend development

Start the backend, then run:

```bash
cd frontend
npm ci
npm run dev
```

Vite serves the frontend at http://127.0.0.1:5173 and proxies `/api` requests to the backend on port 8000.

## Tests

Run the Python tests from the repository root:

```bash
python -m pip install -r backend/requirements-test.txt
python -m unittest discover -s tests
```

Run the frontend tests:

```bash
node --test frontend/tests/*.test.js
```

Build the frontend:

```bash
cd frontend
npm ci
npm run build
```

Rebuild the portable setup archive and VS Code extension after changing the canonical client runtime:

```bash
python build_clients.py
```

## Documentation

- [Architecture](docs/ARCHITECTURE.md)
- [Development and deployment](docs/DEVELOPMENT.md)
- [Repository structure](docs/REPOSITORY-STRUCTURE.md)
- [Operations guide](OPERATIONS.md)
- [RBAC guide](RBAC.md)

## License and third-party notices

A repository-wide license for AI Receipt has not been specified. The repository contains third-party license and attribution files, including the RouteLLM Apache-2.0 license and TraceRoost MIT license. See `NOTICE.md`, `ROUTELLM_LICENSE.txt`, and `TRACE_ROOST_LICENSE.txt`. The VS Code extension package currently declares `UNLICENSED`.
