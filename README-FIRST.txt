AI Receipt: targeted optimisation patch (base: 0.2.4 + attachment capture fix)

INSTALL (current aiopt project, keep your existing data and .env)
1. Close VS Code. Extract this archive into the existing aiopt folder.
2. From that folder run: py -3.12 .\Apply-Optimisation-Patch.py
3. Run: docker compose up -d --build --no-deps app
4. After /api/health reports ok, reopen VS Code normally. The existing workspace
   hooks already point at aiopt/integration/hook.py. No new pairing or extension
   installation is required. The patch rebuilds client distributions for future
   installs and keeps the active hook registration unchanged.

The patch uses contextual edits and creates a backup; it stops before writing
if a target hunk has an unexpected local version. --check performs a preflight.
The optimisation-patch/payload directory contains complete source files for review.
Do not manually replace your entire codebase with the payload; use the guarded
installer so unrelated local edits (including database settings) are retained.

WHAT CHANGED
- Existing exact lookup and blocking branch, fingerprint, shared_cache.py and
  local_cache.py are unchanged. The previous attachment capture fix is retained.
- The semantic index is populated only after successful existing answer
  publication. PostgreSQL stores the vector in a new additive table linked to the
  existing answer/expiry. No raw prompt text is added to that table. The encoder
  processes eligible prompt text transiently under the existing one-time server
  matching preference. No per-answer sharing approval is added.
- Redis/exact PostgreSQL/private local lookup run first. Semantic candidate lookup
  runs only after all exact paths miss. Private answers remain account-private;
  shared answers use the existing authorised-team scope and policy. Accept
  revalidates access and returns the same block decision as exact reuse. Reject
  preserves the original prompt and skips further transformation.
- Existing dashboard findings record semantic review and requested decisions;
  these are NOT confirmed financial savings.
- Repository retrieval now uses actual index ranking without a prompt keyword or
  length whitelist. Existing tracked-file safety limits remain.
- Agent-loop window/history/repeat counts are deployment-configurable, retaining
  the existing defaults. The existing pre-tool denial path is preserved.
- Existing Caveman, RouteLLM, front end, identity, and telemetry code is retained.

TEST SEMANTIC REUSE
Use a new standalone prompt that is not already in the exact cache, let Copilot
finish once, then send a paraphrase. The log should show 'Semantic answer vectors
indexed: 1' (or 2 for an additional approved team publication), followed by
'semantic answer candidate found'. Select Accept or Reject. Inference cancellation
must be honoured by the installed runtime; the code returns the same output
that the existing exact path returns. Historical fingerprints cannot be reversed:
old saved answers without vectors need one new completed response (reject the
existing exact suggestion once) before they can be found semantically.

MATCHING POLICY (no invented numeric similarity cutoff)
The existing MATCH_SIMILARITY_THRESHOLD setting is optional. If it is empty,
MATCH_SEMANTIC_RANK_ONLY defaults to 1: show the highest ranked authorised answer
for manual review, even if it might be unrelated. This may interrupt other
optimisations. Set MATCH_SEMANTIC_RANK_ONLY=0 to suppress uncalibrated proposals,
or set MATCH_SIMILARITY_THRESHOLD to a value calibrated on your labelled pairs.
backend/calibrate_semantic.py can measure a candidate cutoff on real labelled
calibration/test pairs using the provisioned encoder; no default numeric cutoff
is chosen. These settings do not affect exact matching.

OTHER OPTIMISATIONS / LIMITATIONS
- Caveman remains limited to verified lossless structured-data/repetition
  candidates; it does not guarantee natural-language shortening.
- Repository hints can be applied by userPromptTransformed where the existing
  safe replacement rules permit; actual input token savings remain unverified.
- RouteLLM policy remains disabled until actual evaluated routing policy/catalogue
  and complete model context are available; native automatic model switching is
  not supplied by the command hook. No fake thresholds/model IDs have been added.
- Native redundant-tool denial is supported by pre-tool hooks; not every loop can
  be stopped by a post-tool warning.
- The existing semantic processing preference must be on. Exact caching remains
  independent of it. Shared reuse remains subject to account/organisation policy.
- The prior attachment fix permits private reuse of some context-dependent answers;
  review freshness and context. Actual tool-dependent capture remains restricted.

VERIFICATION
110 selected automated checks passed on a clean copy of the supplied 0.2.4
archive plus the previously delivered attachment fix, AFTER applying this exact
installer. See TEST-RESULTS.txt. Exact branch and exact helper file comparisons
passed. Existing stale attachment test expectation was updated to reflect that
previous fix; actual tool requests and shared attachments remain excluded.
Tests use temporary SQLite, simulated Redis/encoder and mocked popup decisions;
PostgreSQL vector query was compiled but not executed against live pgvector.
No real MiniLM quality measurement, live Caveman binary, live Windows VS Code
or paid provider cancellation was independently tested here.
