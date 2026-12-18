# AI_8 permanent optimisation estimate reporting update

Base: initial AI_8.zip uploaded in this conversation. Overlay these files at the project root. Retain .env and existing Docker volumes. No extension/installer or local integration changes.

## Deploy

In PowerShell in AI_8:

    docker compose up -d --build
    docker compose ps -a

The server prices supported comparisons when recorded, when approved, when matching telemetry arrives and during the existing background reference-data sweep. The compose configuration enables the reference-estimate option by default. There is no recurring manual backfill. A one-time optional immediate recovery is `docker compose exec app python backfill_prices.py --reviews-only`. Use `docker compose exec app python backfill_prices.py --list-unpriced` to inspect unresolved approvals; that command does not reveal prompt text. The background worker processes bounded batches every 60 seconds after its reference-data refresh, so old records may appear progressively. Refresh the dashboard. Historical and new decisions remain unchanged.

## Estimate semantics

* For known models, use applicable central platform or API reference rates at the review date. Record the source/snapshot and rates used where recovered. These are token-based estimates, not invoices. Cached-answer output length is included if available; otherwise only measurable input savings are counted.
* Same-member, same-organisation session evidence may recover missing platform and model. It cannot prove a blocked request's model choice. No cross-tenant inference.
* If the actual model/rate is unknown but the platform and token reduction are known, `SAVINGS_REFERENCE_ESTIMATES=1` permits a clearly labelled reference-model scenario. An operator can set `SAVINGS_REFERENCE_MODELS` in .env to a JSON object mapping platform keys to known reference model IDs, e.g. a chosen model for copilot; the central catalogue must contain an applicable rate. Otherwise the code chooses the smallest nonnegative scenario among applicable platform catalogue entries, then historically observed priced models for that same member/platform if no platform entry qualifies. No claim that this is the actual cost or a guaranteed lower bound. No substitution into the usage billing records. Set `SAVINGS_REFERENCE_ESTIMATES=0` to disable new benchmark estimates (existing historical reference estimates are retained and can be upgraded).
* Model comparisons need both model identities and applicable rates. Advisory-only actions and old rows without sufficient evidence remain unpriced. Missing FX can prevent INR display; USD is retained. Reference rows show ≈ and the accepted summary identifies reference estimate coverage. Accepted is not applied; no new execution proof is fabricated. Fixed subscriptions may yield no reduction in actual cash cost.
* The existing refresh worker retrieves public pricing/FX data, not prompts. No additional AI calls or database schema changes.

## Verification

36 targeted Python tests in isolated test batches (real FastAPI/SQLite with test pricing/telemetry fixtures) and 13 JavaScript tests passed. PostgreSQL/Docker, live Windows integration, actual invoice reconciliation, and full Vite build were not executed here. Pricing catalogue contents have not been independently verified in this update. Do not use this as proof of production readiness or claim every approved option has a measurable monetary benefit.
