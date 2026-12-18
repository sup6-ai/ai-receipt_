# AI Receipt 0.2.4 — complete source and native hook repair

This is the complete application from the supplied `aiopt.zip`, not a patch containing only a few Python files. The existing frontend, server, other optimisation algorithms, Docker project name, database schema and device pairing flow are retained. The old machine-specific hook file, local database, encryption key, `.env`, virtual environment, logs and obsolete VSIX packages are excluded. Keep your own `.env`, database volumes and paired-device state.

## Existing installation: one-time update

1. Back up the project and close every VS Code window. Start Docker Desktop.
2. Extract the archive into your existing AI Receipt project folder, selecting Replace files in destination. Keep the existing `.env` and `.github/hooks/ai-receipt.json` until the repair script runs. Do not delete Docker volumes.
3. Open PowerShell in the project root and run:

```powershell
.\Update-AI-Receipt.cmd
```

This one-time command repairs the existing dedicated AI Receipt workspace hook file using the current Python path and project location, makes a backup, rebuilds Docker and installs the matching VSIX. It preserves the existing hook harness mode. It does not overwrite other hook files or remove your device pairing. If your actual Copilot workspace is a different folder, run the command with its path:

```powershell
.\Update-AI-Receipt.cmd "C:\path\to\your\workspace"
```

A valid existing paired account does not need re-pairing. Reopen the repaired workspace in VS Code and use normal Copilot Chat. If the workspace did not have hooks before, use the existing extension setup flow once; a new workspace is not silently trusted or configured. The extension also upgrades its own unchanged, recorded hook configurations and refreshes older managed runtimes. Manually edited configurations require explicit repair.

The individual commands, if troubleshooting the updater, are:

```powershell
py -3.12 integration/repair_workspace.py .
docker compose up -d --build
code --install-extension .\ai-receipt-connect-0.2.4.vsix --force
```

To intentionally configure a workspace with a different harness, use `py -3.12 integration/repair_workspace.py . --mode legacy` only if your actual VS Code session is using the original Local harness. For a Copilot harness with transformation enabled use `--mode transform`; for observation-only use `--mode observe`. The script preserves existing harness selection by default. Do not switch modes just because one name sounds preferable.

## Fresh installation

For an entirely new database, copy `.env.example` to `.env` and replace the placeholder with a strong unique password. For an existing database, reuse its original password and `.env`; changing the password variable does not change a password already stored in the database volume. Start Docker with `docker compose up -d --build`, open http://localhost:8000 and use the dashboard's existing VS Code connection flow. The extension is included in the ZIP and the server's downloadable extension is byte-identical. Python 3.12 and local Windows VS Code are required by this integration. No Copilot SDK is needed for the native hook path. The other optional optimisations retain their existing model-provisioning and configuration requirements; see `OPERATIONS.md`.

## Exact-response flow

- Private automatic caching is enabled by default for paired accounts, independent of organisation sharing approval. No per-answer publication popup. Existing explicit private-cache opt-outs are respected. Other members cannot access private answers. Team sharing remains a separate, authorised policy.
- The exact fingerprint is computed dynamically from the prompt, including case and whitespace. There are no hardcoded topics or example-answer mappings and no similarity threshold for exact reuse. A completed text turn is associated with the submitting device/account, not with a new-chat requirement. Same-chat and different-chat lookup use the same private key.
- Capture reads the validated JSONL transcript incrementally and retains the latest user turn for private reuse; long prior history no longer triggers a fixed total-file-size exclusion. Multiple top-level text response messages in that turn are assembled. The per-event/per-turn resource budget is configurable via `AI_RECEIPT_TRANSCRIPT_TURN_BYTES` (default 4000000) in the hook process environment. Unsupported schema, incomplete/interrupted turns, secret matches, tool-dependent responses, attachments, oversized answer/turn data and mismatched account/session remain excluded; these restrictions are deliberate and are not topic matching rules. Private answer maximum remains 100000 characters. Existing team restrictions and expiry remain unchanged.
- Redis lookup precedes SQL answer retrieval. SQL validates the current authenticated scope and expiry even on a Redis hit. Repeated previews promote eligible answers to Redis. If Redis fails the SQL path still works. The optional encrypted local cache is a fallback, subject to current identity validation.
- The actual full answer is shown in the existing popup before other prompt optimisations. Accept & reuse revalidates access, copies the answer and returns `continue: false`, `decision: block` and the cancellation reason. Reject returns `{}` and prevents the transform hook from rewriting that request. No fingerprint-only acknowledgement is used as successful exact reuse.
- The new hook logs `HOOK exact-reuse-r2` and its executing file path. Capture logs schema-only information, not the raw prompt or answer. Look for `Private answer automatically published: True` to confirm server storage.
- Existing vector similarity, Caveman compression, local repository indexing, RouteLLM and repeated-tool detection are retained. Their live execution and actual token/cost savings are not established by the exact-reuse tests. Native model selection remains advisory/manual; shared semantic answer reuse is not complete.

## Live verification (normal Copilot Chat)

Use the same harness that previously passed your prompt-cancellation test. Start with an uncached standalone question, such as `Hi`, or an arbitrary unique question. Wait for its response. There should be no individual sharing popup. Repeat exactly in the same chat. The complete saved answer should appear with Accept & reuse and Reject. On Accept the host must cancel before new inference; on Reject it must proceed unchanged. Repeat in a second chat to check the cross-chat case. An existing stored answer may cause a popup on the first test prompt; choose a different unique prompt if needed.

```powershell
Get-Content "$env:LOCALAPPDATA\AIReceipt\cache_debug.log" -Tail 40
```

Check `HOOK exact-reuse-r2`, `Private answer automatically published: True`, and `exact answer accepted; blocking decision returned`. The last message proves that the hook returned its decision, not that the Copilot runtime enforced it. Also verify the host shows cancellation and no new model inference in provider diagnostics/telemetry.

## Verification and limitations

See `TEST-RESULTS.md` for the checks actually run on this package. The included VSIX is an unsigned development extension. Tests use Linux Python, temporary SQL (SQLite), simulated Redis, transcript fixtures and a graphical Tkinter test. Docker/real PostgreSQL/real Redis, Windows installation/DPAPI and live Copilot inference were not exercised in the preparation environment. The hook can only return a blocking decision; the host must support it. The modern Copilot command-hook reference documents that `userPromptSubmitted` outputs can be discarded; the original Local harness supports cancellation but is deprecated. A host-enforced hook timeout may also let the original prompt proceed. These cannot be guaranteed by changing Python alone. See Microsoft's [hook migration documentation](https://code.visualstudio.com/docs/agent-customization/migrate-customizations) and GitHub's [hook reference](https://docs.github.com/en/copilot/reference/hooks-reference).
