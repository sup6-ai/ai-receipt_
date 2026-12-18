# AI Receipt 0.2.4 — verification report

Source: the user's uploaded `aiopt.zip`, with the new source hook retained and the stale runtime/installer copies rebuilt. Tests run in Linux with Python 3.13.5. Windows installation continues to target Python 3.12.

## Executed suites

| Suite | Passed | What was exercised |
|---|---:|---|
| `test_auto_cache.py` | 16 | Transcript extraction, latest turn, long histories, multiple top-level text responses, encrypted local fallback, authenticated exact reuse, account switch |
| `test_account_auto_reuse.py` | 8 | FastAPI endpoints, authenticated temporary SQLite data, simulated Redis, automatic private capture, same-chat and cross-chat Hi, accept/reject, revocation |
| `test_native_shared_reuse.py` | 11 | Native hook reuse decisions and authorised sharing |
| `test_dynamic_matching.py` | 2 | Arbitrary prompt content and dynamic fingerprints |
| `test_account_preferences.py` | 5 | Default private caching and account-scoped permission changes |
| `test_hybrid_compression.py` | 11 | Compression behaviour and failure handling |
| `test_model_selection.py` | 4 | Model selection policies and evaluation fixtures |
| `test_v4.py` | 7 | Pricing, carbon estimates, repository indexing, transformation, existing adapter regressions |
| `test_hook_install_upgrade.py` | 4 | Workspace path repair, backups, harness preservation and byte-identical source/runtime/VSIX/portable copies |
| `test_local_agents.py` | 6 | Local agent telemetry and discovery fixtures |
| `test_execution_choices.py` | 1 | Explicit execution choice behaviour |
| `test_cache_popup_ui.py` | 1 | Real Tkinter window under Xvfb; complete multi-line answer, Accept & reuse, Reject and window close |
| `test_telemetry.py` | 6 | Telemetry parsing and accounting |
| `test_usage_balance.py` | 9 | Budget and usage calculations |
| `test_currency_views.py` | 3 | Currency conversions and budget preservation |
| `test_desktop_setup.py` | 6 | Existing desktop setup and configuration behaviour |
| `test_connect_relay.py` | 4 | Local HTTP relay, account changes and configuration |
| `test_hosted_app.py` | 26 | Backend registration, RBAC, matching, review, telemetry, configuration, connection and downloads |
| **Total** | **130** | Selected regression suites, not every optional test in the project |

The previously failing local-cache test had an incomplete authentication mock. The fixture now patches the imported device loader and permits the same `/api/me` verification used by the real hook; the actual security check was not removed. The popup test now verifies its current button labels and reads the entire text widget. A stale connection test was updated to verify the intended default private-cache setting separately from team-sharing permission. A broader hosted-app test exposed a real missing Redis promotion on manual answer review; `backend/manual.py` now records the preview, and the test verifies the current pointer format and revocation of a genuinely cached response. The hosted suite was rerun successfully after that fix.

Python compilation and JavaScript syntax validation passed. The rebuilt VSIX was validated as a ZIP, with all runtime Python files checked against their original integration source. The root VSIX and the backend-download VSIX are byte-identical. The 35 frontend source/configuration/test files in the uploaded archive remain byte-identical.

## Reproduce selected core checks

Install the existing test requirements in a test environment (`python -m pip install -r backend/requirements-test.txt`). Run suites as separate processes to avoid colliding backend/integration module names. Tests create their own fixture state; for a comprehensive local run use a disposable database/key directory, never production credentials.

```powershell
py -3.12 -m unittest discover -s tests -p test_auto_cache.py
py -3.12 -m unittest discover -s tests -p test_account_auto_reuse.py
py -3.12 -m unittest discover -s tests -p test_native_shared_reuse.py
py -3.12 -m unittest discover -s tests -p test_hook_install_upgrade.py
py -3.12 -m unittest discover -s tests -p test_cache_popup_ui.py
```

## Not established by these tests

- Live Windows VS Code extension activation, DPAPI, Docker build or live PostgreSQL/Redis.
- Arbitrary unknown Copilot transcript formats, or response capture when the existing safeguards exclude a turn.
- Whether the installed Copilot harness consumes the returned cancellation JSON. These tests prove the local decision contract, not actual provider inference cancellation.
- Actual savings, automatic native model switching, or complete organisation-wide semantic answer retrieval.

The existing native hook architecture is retained. No SDK is required to run it. Do not treat an offline passing test or a blocking-decision log as a verified provider saving.
