# AI Receipt website

Extract the ZIP to a writable folder. On Windows with Python 3.12 and the Python launcher, double-click **Open-Website.pyw**. The first launch downloads the server dependencies into backend/.venv. It may take a few minutes. Your browser then opens [AI Receipt](http://127.0.0.1:8000). If Windows asks which program to use, select Python Launcher. Startup errors are recorded in backend/website.log.

Sign up or sign in. Manage your organisation, invitations, budgets and receipts from the website. Open Optimisation → Review a prompt or compare receipts for manual reviews. In Settings → Devices, Connect generates a five-minute code for compatible integrations and Disconnect revokes device access. A browser cannot collect another program's local AI activity by itself. The optional adapter sources are included for integrations.

This edition runs locally. Closing the browser leaves the server running. Reopen the same URL or double-click the launcher again. The local database and matching key stay in backend. A fresh extraction starts with an empty database unless an existing server is already running at that address. Keep existing data backed up. For a shared organisation URL, deploy the backend and built website together as described in OPERATIONS.md.

## What to read

- [START-HERE.md](START-HERE.md) follows the AdvanceBF structure and includes manual setup and frontend development.
- [RBAC.md](RBAC.md) describes roles, ownership transfer, migration and installer building.
- [OPERATIONS.md](OPERATIONS.md) covers shared deployment, model provisioning, team reuse, execution, billing and validation.
- backend/main.py holds the routes. backend/function.py handles business logic. backend/rbac.py defines scopes. backend/execution.py handles SDK receipts and team answers. backend/store.py defines the database.
- frontend/src/pages and frontend/src/components contain the dashboard. integration/sdk.py and provider_adapter.py provide the explicit execution path.

## Existing installations

Back up your database and keep the original private environment and matching key. For a Docker deployment use the existing database volume and password. Run-Local.cmd always uses local SQLite and will not display your Docker data. Avoid running old and new services against the same database simultaneously. Never delete volumes to upgrade.

## Tests

From the extracted folder in PowerShell after running local setup, use a clean environment with no production secrets.

```powershell
.\backend\.venv\Scripts\python.exe -m pip install -r backend/requirements-test.txt
.\backend\.venv\Scripts\python.exe -m unittest discover -s tests
cd frontend
npm ci
npm run build
node --test tests/currency.test.js tests/reporting.test.js
```

The local tests use temporary accounts and fixtures. Real user acceptance, model quality, actual provider costs, Windows clients and PostgreSQL deployment need environment-specific testing before rollout.
