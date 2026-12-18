# Dashboard and optimisation history update (Docker)

Apply this source update to the AI-Receipt-Website base, or use the full archive. Preserve the existing `.env` and Docker project name `ai-receipt-v3`. No database migration or deletion is required. Stop and back up existing installations as appropriate; never run `docker compose down -v` for an update.

The original dashboard CSS, card layout, liquid meter and carbon leaf are retained. The Optimisation page intentionally becomes read-only decision history; approval remains in provider/client workflows. Available and accepted estimates are shown separately; the latest 200 decision records in the selected monthly scope are retrieved independently of pending recommendations. Unknown model costs are not invented. Input token estimates are displayed if available. Repository hints alone do not establish avoided usage; estimates previously reported from comparing the prompt with a hint are excluded. Actual execution-backed and reviewed billing totals remain separate. Historical decisions that were never recorded cannot be reconstructed. No per-decision billing claim is made without a reliable link to execution evidence. Advisory findings without a comparable request or model rate remain unpriced. Older findings without a review identifier may be conservatively grouped by session.

Run from the existing project directory:

    docker compose up -d --build
    docker compose exec app python backfill_prices.py
    docker compose ps -a

Open http://localhost:8000 and refresh. Keep your original password. New installations may copy `.env.example` to `.env` and set a unique password before building. The Dockerfile builds the frontend from source; the packaged legacy static frontend is not rebuilt. Use Docker, not the Python launcher, for this release.

The updated client packages are rebuilt with extension version 0.2.7. Existing installed clients must be updated/reconnected using the website connection flow or install the included VSIX and configure their workspace to receive the new local-decline history reporting. Existing exact matching and provider execution rules remain intact. Client-side delivery is best effort and not an offline durable queue.

Validation: 41 selected Python tests passed (3 subtests), 13 JavaScript tests passed, modified JSX parsed successfully, VSIX archive verified. Tests used SQLite, not a live PostgreSQL/Redis deployment; no full Vite build or real provider / Windows end-to-end execution performed here. No production-readiness claim.
