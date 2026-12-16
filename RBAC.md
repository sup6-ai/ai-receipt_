# Organisation access

Start with START-HERE.md. For a new organisation, register its owner. In Members, invite someone to a department and team. They join as a member. Choose a primary role and any additional roles, then save. Changes invalidate that person's web sessions, device tokens and pending pairing codes. They must sign in again and reconnect devices. Server revocation cannot erase local files.

| Role | Usage and receipt scope | Management |
| --- | --- | --- |
| Member | Own | Own devices and personal optimisation |
| Team Lead | Department and team must both match | List and invite within that team |
| Department Head | Department | List, invite and reassign ordinary members between teams in the department |
| Finance | Organisation | Read financial reports |
| Finance Manager | Organisation | Set or remove the budget and change currency |
| Admin | Organisation | Manage non-admin accounts, invitations, budget, currency and shared matching |
| Owner | Organisation | Admin powers, appoint or remove admins and transfer ownership |

All roles include personal access. Finance alone has no configuration or member administration. Roles add permissions. Combining Finance and Team Lead gives organisation reporting and only team membership access. The system uses one home department and team per person. It does not assign unrelated teams separately. Scope names are exact, case-sensitive strings. Avoid recycling team or department names because historical events retain those labels. Findings stay personal. Organisation reports include named usage and cost records.

To transfer ownership, first assign Admin to the intended successor and save. Choose Transfer ownership, verify their email, enter your current password and confirm. Both accounts are signed out. The outgoing owner becomes Admin. The new owner has the Owner role. This replaces previous secondary roles on both accounts.

## Upgrade

Back up the original database and keep your private .env. Stop the old app before starting this version. Keep the same database connection or copy the stopped SQLite database and any companion journal files to the corresponding location. The first startup adds extra_roles and enforces one owner per organisation. A single active legacy admin with no other admin or owner becomes owner. If there are multiple admins or no active administrator, have the database operator resolve ownership explicitly before enabling the service. Roll back using your backup and old application together.

The Windows installer from the original archive predates Finance device access. This package omits that executable. For local Windows use, install the backend dependencies as described in START-HERE.md and run Start-AI-Receipt.cmd on the client. For hosted installation, run the following on a Windows build machine with Python 3.12, replacing the example origin with the dashboard address.

```powershell
.\installer\Build-Windows-Installer.ps1 -Server https://receipt.example.com
```

Test the installer and rebuild the server image to publish it. Production rollout still needs PostgreSQL migration testing, Windows pairing tests, a reviewed ownership recovery procedure and administrative audit logging.

## Code map

- backend/rbac.py defines grants, reporting filters and member scopes.
- backend/main.py attaches permission checks to the endpoints.
- backend/function.py implements role changes, ownership transfer, session invalidation and reporting.
- backend/store.py upgrades the user table.
- frontend/src/pages contains Members, Configuration and workspace navigation.
- tests/test_hosted_app.py includes RoleTests with overlapping roles and cross-department cases.

For local tests use a separate Python environment. Install backend/requirements-local.txt and httpx. Run python -m unittest discover -s tests from the project root. For frontend tests run node --test tests/*.test.js from frontend, adjusting the glob to the filenames in tests.
