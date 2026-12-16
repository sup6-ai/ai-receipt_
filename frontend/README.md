# AI Receipt V4 — React frontend

The existing React application is the maintained UI. Docker builds it and serves it at http://localhost:8000. It uses the existing same-origin API and bearer authentication; no demo data or additional UI dependencies are used.

## Run with existing backend
From the project root, retain your private existing `.env` and database volumes. Run `docker compose up -d --build`. For a fresh environment, configure `.env` from `.env.example` first. Do not delete existing volumes.

For frontend development, keep backend running at http://127.0.0.1:8000, then from `frontend/` run `npm ci` and `npm run dev`, open http://127.0.0.1:5173. The Vite proxy forwards `/api` to the backend. Use the same Vite origin for login; desktop setup approval URLs should target the hosted app on port 8000.

The pre-existing `backend/static` fallback is retained for old local workflows/tests; it is NOT the redesigned UI. Docker uses the React build. To use the redesigned UI with a directly started Python backend instead, run `npm ci` and `npm run build` in `frontend/`, then copy the generated `dist/index.html` and `dist/assets/` to `backend/static/` and restart the backend. Back up the fallback first.

## Reporting
- Admin and finance: whole organisation or one department; ordinary members: own data only.
- Full period totals, UTC calendar month or rolling 24 hours / 7 days, calculated from all authorised inference events via `/api/carbon` (not bounded history). CSV in USD, preview in INR when exchange rate is available. Browser print dialog provides Save as PDF.
- Original per-call PNG receipts, recent CSV and trace timeline remain. Separate optimisation comparisons remain; verified savings are not assumed or summed.
- Existing dedicated carbon dashboard remains, alongside overview and analytics CO2e and energy tracking.

## Checks
`node --test tests/reporting.test.js` (from frontend) — 3 tests passed in preparation environment. Hosted backend tests — 18 passed, including a scoped receipt test. JSX syntax parsed successfully; npm installation timed out, so production React build and live browser testing were not verified in this environment.
