# AI Receipt operations

## One server for the team

Each Run-Local.cmd installation has its own database. For a common workspace deploy a single server. Copy .env.example to .env for a new deployment only. Set a private POSTGRES_PASSWORD and DOMAIN. Keep an existing deployment's credentials and volumes. PostgreSQL, pgvector, Redis, API and dashboard run under Compose. A Docker image alone never shares the database.

```powershell
docker compose up -d --build
docker compose --profile setup run --rm provision-router
docker compose --profile setup run --rm provision-matching
docker compose --profile setup run --rm provision-compression
docker compose restart app
Invoke-RestMethod http://127.0.0.1:8000/api/health
```

The three setup jobs are optional, require network access, and populate central volumes. Check the health response for readiness. Keep the app offline for model loading. For HTTPS point DNS to the host and run docker compose -f compose.yaml -f compose.host.yaml up -d --build with ports 80 and 443 available. Build the Windows installer for this origin following RBAC.md. Back up PostgreSQL and the matching key before changes. Test restoration separately. No cloud resources are created by this archive.

## Calibrate routing for coding tasks

The bundled routing policy is disabled. Do not invent thresholds or mark an untested model as evaluated. The generator supports one platform and three versioned token-priced models per run. Use representative, non-sensitive software tasks and independently assess all three models on the same tasks.

Create an evaluation folder outside the image. catalogue.json needs a platform string and a models object keyed by actual provider model IDs. Each entry requires tier (small, moderate or strong), billing (token), integer context_limit and a capabilities array. tasks.jsonl needs one JSON object per line containing platform, prompt, split (calibration or test), and passed (a dictionary keyed by those same three IDs with boolean outcomes). Use at least 30 unique tasks per split, with unrelated held-out tasks. Increase coverage for deployment decisions. Set QUALITY_TARGET to an agreed accuracy fraction before running.

```powershell
docker compose run --rm -v "${PWD}/evaluation:/evaluation" app python calibrate_policy.py /evaluation/tasks.jsonl /evaluation/catalogue.json --quality-target $env:QUALITY_TARGET --candidate /evaluation/candidate.json
```

Review the reported accuracy and tier coverage. Only after review, replace backend/routing_policy.json with the accepted candidate and rebuild the app. Merge platform-specific model_catalogue and routing_policies entries when using multiple platforms. Confirm router revision, actual model availability and price coverage. No policy or insufficient evidence keeps the current model. The semantic similarity threshold is separate and advisory. Rebuild clients with python build_clients.py after editing integration sources.

## Provider execution and reuse

Native telemetry records activity. It cannot guarantee that an external chat application changes models or cancels a call. For an application controlling the request, use integration/sdk.py. Its execute function calls a provider callback once on a miss. An exact hit returns before the callback only when review_answer explicitly approves it. Only one proposed change can be approved per request. A returned model ID different from the requested one is recorded without claiming a switch. Do not export duplicate native telemetry for the same SDK call.

The optional run_sdk.py example uses non-streaming Chat Completions-compatible HTTPS. Pair the device first. Configure AI_PROVIDER_ENDPOINT with the full trusted endpoint, AI_PROVIDER_KEY privately, and set AI_PLATFORM, CURRENT_MODEL and OTHER_MODEL to your provider and accessible model IDs. Never put credentials into the ZIP. A live request can cost money. The example asks before reuse and before sending. Do not use sensitive prompts.

```powershell
.\backend\.venv\Scripts\python.exe integration/run_sdk.py --platform $env:AI_PLATFORM --model $env:CURRENT_MODEL --available $env:OTHER_MODEL --reuse-context handbook/v2
```

Enable the required voluntary device consents and save organisation matching under Configuration. An Owner or Admin may publish a reviewed answer there for an exact question, context version, department, team and expiry. The browser hashes the question. The answer is stored in readable form in the application database, so publish non-confidential content only. All members of that team can receive the approved answer with opt-in. The same prompt in another context or team misses. Revoking the publication or disabling matching removes access. Private local answers are never promoted. Similarity alone is insufficient for automatic substitution. Matching and routing consent may transmit eligible text transiently to your server. Treat all retrieved text as untrusted content.

## Savings evidence

An SDK receipt contains provider request ID, model and token counts. The server stores a scoped digest of the request ID. A provider retry with the same ID is deduplicated. If recording fails, retry the receipt payload only. Acceptance by itself carries no monetary value. A model-price estimate compares the same observed token counts at the two rates. Compression alone has no assumed dollar benefit.

An authorised database operator can reconcile executed changes with separately reviewed comparable billing evidence. This import does not independently authenticate a provider invoice. Use one row per executed event with the following CSV header.

```text
platform,request_id,model,baseline_model,baseline_usd,charged_usd,currency,reviewed,evidence_ref
```

Use the same actual request ID and model as the receipt. Require a documented comparable baseline, USD, reviewed set to yes, and a unique evidence reference. The importer rejects mismatches and duplicate evidence. Run from backend against the intended database with python reconcile.py path-to-reviewed.csv --org ORGANISATION_ID --reviewer REVIEWER_NAME. Review the file before import. Corrections require operator intervention. The card reports the sum of reviewed differences if available, otherwise separate model price estimates. Never add the two. Negative differences indicate extra spend.

## Device changes and acceptance checks

Revoke in Devices. While running online, the desktop helper checks between scans, desktop setup checks periodically and the VS Code extension polls every 20 seconds. An expired session stops collection when detected. Offline machines cannot receive immediate remote cleanup. Reopen setup to finish recovery. Manually edited settings and local backups are preserved. Private caches remain scoped and expire separately. Restart affected tools to pick up restored settings.

Before rollout have actual teammates sign in on separate machines against the same server. Test all seven roles, revoked tokens, switching A to B on one Windows profile, cross-team filtering, one real provider receipt, a reviewed SDK answer with zero provider calls, a miss with one call and a matched billing comparison. Verify provider logs and the dashboard together. Check database backups, audit logging, retention, TLS and recovery with your operator.
