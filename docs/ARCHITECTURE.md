# Architecture

This document describes the current repository implementation and the important boundaries between source code, generated clients, telemetry, and storage.

## System components

| Component | Main path | Responsibility |
| --- | --- | --- |
| FastAPI application | backend/main.py | Application lifecycle, route installation, error handling, and static dashboard serving |
| API/business handlers | backend/function.py | Shared request schemas, dependencies, authentication helpers, and core API operations |
| Persistence | backend/store.py | SQLAlchemy engine, schema metadata, and startup migrations |
| Telemetry normalisation | backend/telemetry.py, backend/telemetry_adapter.py | Extracts supported model, platform, operation, timestamp, and token attributes from OTLP spans |
| Pricing and impact | backend/price.py, backend/model_prices.json, backend/environment.py, backend/currency.py | Resolves model rates and derives display cost, currency, energy, and CO₂e estimates |
| Access control | backend/rbac.py, backend/security.py | Role/capability checks, password hashing, token digests, and security primitives |
| Web client | frontend/src/ | React dashboard, login, account flows, reporting, and views |
| Local developer integrations | integration/ | Hooks, loopback relay, local cache, setup flows, and repository indexing |
| VS Code extension | vscode-extension/extension.js | Extension activation, commands, pairing, and lifecycle management |
| Runtime packaging | build_clients.py, vscode-extension/package_vsix.py | Copies canonical integration modules into distributable client packages |

## Telemetry flow

1. A supported IDE or CLI integration emits usage telemetry or local hook events.
2. The local client/extension manages the connection and, where configured, forwards OTLP traces through the loopback relay in integration/telemetry_relay.py.
3. The relay binds to 127.0.0.1, uses a local capability path, applies request bounds, and forwards to the configured backend. The relay supports optional allow-list sanitisation through integration/trace_privacy.py; confirm the active configuration for the integration being deployed.
4. The backend parses native inference spans and normalises supported attributes into usage events. Prompt text is not part of the normalised usage record.
5. Pricing resolution uses the platform catalogue in backend/model_prices.json and reference snapshots where available. The backend derives cost and environmental estimates from the reported usage and configured assumptions.
6. The React dashboard requests organisation-scoped views and reports through the API.

The exact attributes available depend on the exporter and AI tool version. Missing token counts or unknown model identifiers can limit the accuracy of a receipt.

## Storage and deployment modes

### Full Compose stack

- **PostgreSQL 16 + pgvector:** durable application records and vector-backed matching features.
- **Redis:** optional acceleration/state for selected matching and tool-loop workflows.
- **FastAPI container:** API and built React dashboard.
- **Provisioning services/volumes:** local model and asset provisioning used by optional routing, embedding, and compression features.
- **Caddy (hosted override):** public HTTPS termination when compose.host.yaml is layered over the base Compose file.

### Lightweight local mode

Run-Local.cmd starts the API with SQLite and the lightweight dependency set. It is useful for basic local development, but it is not equivalent to the full PostgreSQL/pgvector, Redis, or provisioned-model deployment.

## Privacy and data boundaries

AI Receipt has multiple data paths; they should not be described as one identical privacy mechanism.

- **Native usage telemetry:** backend/telemetry.py extracts usage and operational metadata into normalised records. The local allow-list sanitizer in integration/trace_privacy.py is designed to drop prompt text, arbitrary fields, span events, and links when enabled.
- **Relay configuration:** the relay accepts a sanitize setting. Sanitisation is optional at the relay layer, so deployment owners must verify how each client starts the relay rather than assuming the option is always enabled.
- **Prompt analysis and semantic reuse:** separate endpoints may receive prompt text for consent-gated analysis or embedding. The semantic reuse implementation documents transient prompt encoding and retention of embeddings/revision/answer references. Review the feature's consent, visibility, and expiry checks before enabling it for a team.
- **Private local answer cache:** integration/local_cache.py is designed for Windows DPAPI protection and refuses a plaintext fallback when the supported OS vault is unavailable.
- **Credentials and keys:** backend/security.py hashes passwords/tokens and loads a persistent server-side prompt-matching key. Keep deployment secrets and key files outside source control.

Do not send real prompts, access tokens, passwords, or private telemetry to public issue trackers when reporting a problem.

## Estimates and reporting

Displayed costs depend on the model identifier, effective date, rate catalogue, and token data supplied by the integration. Environmental calculations depend on configured energy and emissions assumptions. They are useful for internal visibility and comparison, but they are not a replacement for a provider invoice, a verified energy meter, or audited carbon accounting.
