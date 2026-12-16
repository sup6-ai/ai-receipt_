AI Receipt — Mentor feedback patch (base: aiopt(1).zip)

Installation (Windows PowerShell)
1. Extract all patch files into your existing aiopt project root, next to compose.yaml.
2. Run: py -3.12 .\Apply-Mentor-Feedback.py --check
3. If preflight passes, run: py -3.12 .\Apply-Mentor-Feedback.py
4. Run: docker compose up -d --build --no-deps app
5. Open http://localhost:8000 and refresh (Ctrl+F5).
If preflight reports a local edit, stop rather than overwriting your newer files.
The installer backs up existing affected files and does not copy .env, hooks, extension runtime, integration or database files.

Scope
- Existing theme, card artwork, carbon leaf and liquid meter are retained.
- Overview: live cost/model headline first, Budget left for budget mode, latest itemised receipt link, shorter coverage/estimate labels.
- Optimisation: open actions before manual review, separate uncalibrated semantic candidates, comparison-based amounts, deduplicated available and accepted estimates, accept/dismiss via existing API with immediate dashboard refresh. Costs without defensible baseline or price remain unavailable. The existing scoped recommendation access is retained. A dashboard acceptance records a choice; it does not prove provider execution.
- Carbon: highest estimated day and largest model share calculated from scoped records, not fixed dates or model names. Cause is not invented.
- Navigation: five main groups with existing pages under Analytics/Settings; finance lands on receipts, personal members on optimisation, admins on Overview. RBAC unchanged. No new roles introduced.
- Configuration: concise storage information and refresh after saving. Devices and the test-request feature are intentionally untouched.
- Presentation: money to two decimal places, nonzero amounts below one cent/paise shown as <0.01, carbon/energy use readable units. Stored data and CSV precision unchanged.

Verification performed
- 26 hosted backend tests, 11 native hook tests, 8 account reuse tests, 4 mentor dashboard tests, 3 currency backend tests, 9 budget tests and 10 frontend utility tests passed (71 checks total).
- Mentor dashboard tests use 50 synthetic users, 3 departments, 30 days and 1,500 usage records in isolated SQLite; include RBAC, partial pricing, accepted/dismissed totals, currency and empty results.
- All 28 JavaScript/JSX source files parsed successfully; changed Python files compiled.
- Full Vite build and live visual browser testing were not performed: the supplied ZIP did not contain the installed JS packages and package installation was unavailable in the test environment. Rebuild through Docker to test the rendered UI.
- Native Copilot execution was not retested in a live Windows installation; the patch does not change native hooks, response capture, exact matching, semantic matching, model routing, compression or repository algorithms.
