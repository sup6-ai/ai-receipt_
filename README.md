# AI Receipt

**AI usage observability, cost tracking, and optimisation for engineering teams.**

AI Receipt collects usage telemetry from supported AI coding tools and turns it into receipts that help teams understand model usage, estimated costs, and environmental impact.

## Features

- **Usage tracking:** Collects supported OpenTelemetry (OTLP) and local integration events.
- **Cost estimates:** Calculates model-level usage costs and supports USD/INR display.
- **Environmental estimates:** Shows illustrative energy and CO₂e impact based on configured assumptions.
- **Team analytics:** Organises usage across organisations, departments, teams, members, and projects.
- **Budgets and access control:** Provides scoped budgets and role-based permissions.
- **Optimisation tools:** Includes local caching, reviewed answer reuse, prompt analysis/compression, and optional model-routing workflows.

## Supported integrations

The repository includes integration paths for VS Code Copilot, Copilot CLI, Claude Code, Codex CLI, Gemini CLI, and Cursor. Available telemetry depends on each tool's version and exporter configuration.

## Architecture

~~~mermaid
flowchart LR
    A["AI coding tools<br/>IDE and CLI"] --> B["Local integrations<br/>hooks and VS Code extension"]
    B --> C["Local OTLP relay"]
    C --> D["FastAPI backend"]
    D --> E["Telemetry and cost processing"]
    E --> F[("PostgreSQL / SQLite<br/>+ pgvector")]
    D <--> G[("Redis")]
    D <--> H["React dashboard"]
~~~

## Tech stack

| Area | Technologies |
| --- | --- |
| Backend | Python 3.12, FastAPI, SQLAlchemy, Uvicorn |
| Frontend | React 19, JavaScript, Vite 6 |
| Data | PostgreSQL 16, pgvector, SQLite, Redis |
| Telemetry | OpenTelemetry Protocol, protobuf |
| Integrations | VS Code Extension API, Python hooks |
| Deployment | Docker, Docker Compose, Caddy |

## Project structure

~~~text
.
├── backend/            # API, database, telemetry, pricing and access control
├── frontend/           # React dashboard
├── integration/        # Local hooks, relay, cache and setup tools
├── vscode-extension/   # VS Code extension
├── installer/          # Windows installer scripts
├── tests/              # Backend tests
├── docs/               # Architecture and developer guides
├── Dockerfile
├── compose.yaml
└── build_clients.py
~~~

**Runtime note:** `integration/` is the source of truth for client runtime code. `vscode-extension/runtime/` is generated from it by `build_clients.py`.

## Run locally

### Full stack with Docker

**Requirements:** Docker Engine/Desktop and Docker Compose.

1. Copy `.env.example` to `.env`.
2. Set a strong `POSTGRES_PASSWORD` in `.env`.
3. Start the application:

   ```bash
   docker compose up -d --build
   ```

Open the dashboard at **http://127.0.0.1:8000/** and API docs at **http://127.0.0.1:8000/docs**.

Do not remove Docker volumes during routine upgrades; they contain persistent application data.

### Lightweight Windows mode

**Requirements:** Python 3.12 and the Windows `py` launcher.

Run `Run-Local.cmd` from the repository root. This starts the backend with SQLite at **http://127.0.0.1:8000/**. It does not include the full PostgreSQL/pgvector, Redis, or offline model stack.

### Frontend development

With the backend running:

```bash
cd frontend
npm ci
npm run dev
```

Vite starts at **http://127.0.0.1:5173/** and proxies API requests to the backend.

## Tests

From the repository root:

```bash
python -m pip install -r backend/requirements-test.txt
python -m unittest discover -s tests
node --test frontend/tests/*.test.js
```

Build the frontend with `cd frontend && npm ci && npm run build`. After changing files in `integration/`, run `python build_clients.py` to regenerate the client packages.

## Further documentation

- [Architecture](docs/ARCHITECTURE.md)
- [Development and deployment](docs/DEVELOPMENT.md)
- [Operations](OPERATIONS.md)
- [Roles and permissions](RBAC.md)

## License

A project-wide license has not been specified. Third-party attribution and license notices are kept in the separate `NOTICE.md`, `ROUTELLM_LICENSE.txt`, and `TRACE_ROOST_LICENSE.txt` files.
