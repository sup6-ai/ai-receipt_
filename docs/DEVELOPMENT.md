# Development guide

## Prerequisites

| Workflow | Requirements |
| --- | --- |
| Backend local mode (Windows) | Python 3.12 and the Windows py launcher |
| Frontend development | Node.js 22 and npm |
| Full stack | Docker Engine/Desktop and Docker Compose |
| Hosted HTTPS | A DNS name pointing to the host, plus ports 80 and 443 available |

## 1. Run the lightweight backend locally

From the repository root on Windows:

~~~bat
Run-Local.cmd
~~~

The script creates backend/.venv, installs backend/requirements-local.txt, selects a local SQLite database, and starts Uvicorn on 127.0.0.1:8000.

Open:

- Dashboard: http://127.0.0.1:8000/
- API docs: http://127.0.0.1:8000/docs

This mode does not provision Redis, PostgreSQL/pgvector, or the optional offline ML assets.

## 2. Run the full stack with Docker

1. Copy .env.example to .env.
2. Set a strong unique POSTGRES_PASSWORD.
3. Start the stack:

   ~~~bash
   docker compose up -d --build
   ~~~

4. Inspect service state and logs:

   ~~~bash
   docker compose ps
   docker compose logs -f app
   ~~~

5. Stop containers without deleting persisted data:

   ~~~bash
   docker compose down
   ~~~

Do not use docker compose down -v for routine shutdown or upgrades. The -v option removes named volumes and can delete database and provisioned model data.

## 3. Develop the frontend

Start a backend on port 8000, then open a second terminal:

~~~bash
cd frontend
npm ci
npm run dev
~~~

Vite serves the app on 127.0.0.1:5173 and proxies /api to 127.0.0.1:8000. Build the production bundle with:

~~~bash
npm run build
~~~

The Dockerfile performs its own frontend build and copies the generated bundle into the backend image.

## 4. Run tests

From the repository root:

~~~bash
python -m pip install -r backend/requirements-test.txt
python -m unittest discover -s tests
node --test frontend/tests/*.test.js
~~~

For a frontend production-build check:

~~~bash
cd frontend
npm ci
npm run build
~~~

Some integrations depend on platform capabilities, provisioned model files, external tool telemetry, or optional services. A passing local test suite does not by itself validate a hosted PostgreSQL deployment, Windows installer, or every supported AI-tool version.

## 5. Rebuild developer clients

The canonical Python client source lives in integration/. Rebuild distributable clients after changing those modules:

~~~bash
python build_clients.py
~~~

The script:

1. Copies eligible modules from integration/ into vscode-extension/runtime/.
2. Refreshes the runtime portion of the portable setup archive.
3. Invokes vscode-extension/package_vsix.py to rebuild the VS Code package.
4. Writes distributable files under backend/downloads/.

Review generated diffs before committing. Do not hand-edit files under vscode-extension/runtime/.

## Hosted deployment

For the Caddy HTTPS reverse proxy, add a valid DNS name to DOMAIN in .env, set a strong POSTGRES_PASSWORD, then run:

~~~bash
docker compose -f compose.yaml -f compose.host.yaml up -d --build
~~~

The host must allow inbound HTTP and HTTPS traffic. The Caddy service persists certificate and proxy state in named volumes. Review [OPERATIONS.md](../OPERATIONS.md) for model provisioning, deployment validation, and operational procedures.

## Configuration and data safety

- Never commit a populated .env file, server key, database, token, or local cache.
- Back up the database and persistent key material before upgrades or migrations.
- Do not remove Docker volumes as part of routine cleanup.
- Validate model rate snapshots and environmental assumptions before using estimates in reports.
