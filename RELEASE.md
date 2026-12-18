# AI Receipt website

Extract the ZIP to a writable folder. On Windows with Python 3.12 and the Python launcher, double-click **Open-Website.pyw**. The first launch downloads the server dependencies into backend/.venv. It may take a few minutes. Your browser then opens [AI Receipt](http://127.0.0.1:8000). If Windows asks which program to use, select Python Launcher. Startup errors are recorded in backend/website.log.

Sign up or sign in. Manage your organisation, invitations, budgets and receipts from the website. Open Optimisation → Review a prompt or compare receipts for manual reviews. In Settings → Devices, Connect generates a five-minute code for compatible integrations and Disconnect revokes device access. A browser cannot collect another program's local AI activity by itself. The optional adapter sources are included for integrations.

This edition runs locally. Closing the browser leaves the server running. Reopen the same URL or double-click the launcher again. The local database and matching key stay in backend. A fresh extraction starts with an empty database unless an existing server is already running at that address. Keep existing data backed up. For a shared organisation URL, deploy the backend and built website together as described in OPERATIONS.md.

## Upgrading

Back up your database, matching key, configuration and volume data first. Keep the existing database connection, matching key, Compose project name and password for existing installations. The archive contains no credentials or accounts. A fresh SQLite database starts empty. Do not run a second server on the same port. Upgrade the server before the clients. Startup adds indexes on the events table. Schedule that work during a maintenance window for large PostgreSQL installations.

When reference refresh runs, it revisits unpriced comparisons in bounded batches. For a manual sweep in Docker, run `docker compose exec app python backfill_prices.py`. This also updates eligible unpriced usage receipts. Old events with no saved decision, missing model or insufficient price evidence stay unavailable.

## Shared server

For a fresh Docker Desktop deployment, open PowerShell at the extracted root. The password command below creates a new file only when one does not exist.

```powershell
if (!(Test-Path .env)) {
    $password = py -3.12 -c "import secrets; print(secrets.token_hex(32))"
    if ($LASTEXITCODE -ne 0 -or !$password) { throw "Python 3.12 required" }
    Set-Content -Encoding ascii .env "POSTGRES_PASSWORD=$password"
}
docker compose up -d --build
docker compose ps -a
docker compose logs --tail 80 app
Invoke-RestMethod http://127.0.0.1:8000/api/health
```

The Compose stack uses PostgreSQL with pgvector, Redis, and central model and compression downloads. First startup depends on registry, GitHub and Hugging Face access. The port binds to loopback. See OPERATIONS.md for HTTPS and shared deployment. Point teammates at the shared HTTPS hostname. Keep .env private. Validate the deployed reference sources against your provider contract.

## Verification and scope

The extracted release passed 191 Python tests. One Tkinter test skipped because the runner had no display. Ten Node tests passed. Vite built the dashboard and React server rendering checked empty, partially priced and unpriced states. The bundled VSIX and portable template were rebuilt and compared against the integration sources. The extension is an unsigned development package.

A separate local Uvicorn and SQLite run submitted 50,000 distinct test spans and 5,000 retries through HTTP with four workers across two organisations. The dashboard returned 25,000 calls and 30 million tokens for each organisation. Both had one priced and one unpriced local acceptance. Concurrent retries of the same decision produced a single record. Test inputs were isolated from the shipped data. These measurements do not establish production capacity.

Run from the project root with Python 3.12 and Node 22 to reproduce the automated suites.

```powershell
py -3.12 -m venv .testenv
.\.testenv\Scripts\python.exe -m pip install -r backend/requirements-test.txt
.\.testenv\Scripts\python.exe -m pytest -q -rs tests
cd frontend
npm ci
node --test tests/currency.test.js tests/mentor-ui.test.js tests/reporting.test.js
npm run build
```

The verification runner used available local dependency packages because registry downloads were restricted. Fresh dependency installation, Docker, PostgreSQL, Redis, Windows, browser interaction, external pricing refresh, live AI accounts, model quality and provider-side cancellation remain unverified. Some tests use provider fixtures. No provider credentials are bundled. Validate these paths in staging before commercial rollout.

## Behaviour and limits

- Optimisation decisions remain manual. Device approvals are self-reported. They contribute to potential savings only. The input estimate uses UTF-8 byte length divided by four, rounded up. The displayed currency uses the available exchange rate. Very small nonzero values display below one cent or paisa.
- A missing model or rate can leave an accepted review unpriced. The system does not assign a neighbouring request's model. Estimates count one alternative per review. Savings reporting is personal, while usage reports follow organisation roles. The decision history shows the most recent 200 findings for the period.
- The local reporting hook retries once with the same ID. Outages beyond the retry may leave an approval unrecorded. Check hook logs. Stored answers can contain sensitive content. Review account sharing, retention and storage controls before enabling team reuse.
- The non-vector fallback examines the most recent 1,000 eligible prompt embeddings by default. Set MATCH_SCAN_LIMIT in the server process to tune this bound. An older approximate match can be missed. Exact fingerprint lookup is separate. Semantic answer review requires a configured threshold or explicit rank-only mode. Calibrated switching needs an evaluated policy and catalogue. Manual guidance lists in backend/routing_policy.json are operator configuration and require client-reported availability.
