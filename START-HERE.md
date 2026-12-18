# AI Receipt website

Extract the ZIP to a writable folder. On Windows with Python 3.12 and the Python launcher, double-click **Open-Website.pyw**. The first launch downloads the server dependencies into backend/.venv. It may take a few minutes. Your browser then opens [AI Receipt](http://127.0.0.1:8000). If Windows asks which program to use, select Python Launcher. Startup errors are recorded in backend/website.log.

Sign up or sign in. Manage your organisation, invitations, budgets and receipts from the website. Open Optimisation → Review a prompt or compare receipts for manual reviews. In Settings → Devices, Connect generates a five-minute code for compatible integrations and Disconnect revokes device access. A browser cannot collect another program's local AI activity by itself. The optional adapter sources are included for integrations.

This edition runs locally. Closing the browser leaves the server running. Reopen the same URL or double-click the launcher again. The local database and matching key stay in backend. A fresh extraction starts with an empty database unless an existing server is already running at that address. Keep existing data backed up. For a shared organisation URL, deploy the backend and built website together as described in OPERATIONS.md.

## Developer instructions

Read [RBAC.md](RBAC.md) before upgrading an existing organisation or building a Windows installer.

# AI Receipt • AdvanceBF walkthrough

## Run locally on Windows

Open PowerShell in the extracted AI-Receipt folder. Use Python 3.12.

```powershell
cd backend
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-local.txt
.\.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000 and register an organisation. The bundled React build works without Node. For this local exercise leave DATABASE_URL and POSTGRES_PASSWORD unset. SQLite creates receipt.db in backend. New accounts start without AI activity. Connecting an AI tool and using it supplies usage data.

Open a second terminal in AI-Receipt to try the requests example.

```powershell
cd backend
.\.venv\Scripts\python.exe client.py
```

Use the account you created. This reads the model call count and signs out only the script's session. Explore the API at http://127.0.0.1:8000/docs.

## Follow one request

1. In frontend/src/pages/LoginPage.jsx, find the email and password fields. React stores their values in state.
2. Follow post in shared.jsx and fetch in api.js. The browser sends JSON to /api/login.
3. In backend/main.py, find the login route. FastAPI checks the input against Login in function.py.
4. In backend/function.py, login looks up the account and checks the password. issue creates a session. The project uses a random session token with a stored hash. The warehouse example uses JWT.
5. In frontend/src/pages/WorkspacePage.jsx, find /api/dashboard. The request includes the session token. Depends(web_user) checks the session before the dashboard function reads usage.
6. Find the same summary field in OverviewPage.jsx and client.py. Both show the number of model calls.

## Where to study next

| AdvanceBF topic | AI Receipt example |
| --- | --- |
| FastAPI GET and POST | main.py • me and login |
| PATCH and DELETE | main.py • change_member and revoke |
| Pydantic validation | function.py • Register and MemberChange |
| SQLAlchemy tables | store.py • users, sessions and events |
| React forms | pages/ConfigurationPage.jsx and TeamPage.jsx |
| Lists and filtering | pages/ReceiptsPage.jsx |
| Navigation | App.jsx and pages/WorkspacePage.jsx use the original tab state |

## Advanced features

Start with the functions above. For telemetry follow ingest into telemetry.py. For optimisation follow analyse into optimisation.py and model_selection.py. The integration folder contains the device code, local cache and repository indexing. The original policies still control which features run. Local SQLite mode does not provision Redis, PostgreSQL vector search, model weights or live Copilot access.

For frontend development use Node 22, then run npm ci and npm run dev in frontend. Open http://127.0.0.1:5173 with the backend running. Vite forwards /api to port 8000. After edits, run npm run build and copy the contents of frontend/dist into backend/static to update the bundled view.

For Docker follow OPERATIONS.md. For a new installation copy .env.example to .env and replace the password placeholder. Keep the original private password for an existing database volume.
