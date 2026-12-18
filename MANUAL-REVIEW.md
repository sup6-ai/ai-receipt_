# Manual optimisation guide

## Review before using your AI tool

1. Start the service with Run-Local.cmd or use your existing Docker installation. Sign in and open Optimisation. No AI provider key or device pairing is required for the dashboard review.
2. Enter the platform, the exact current model ID and optionally a second accessible model. Paste a non-sensitive standalone prompt. Add your own shorter version or opt into Caveman. Compare the proposed input token counts and prices. These use approximate UTF-8 lengths and available reference rates. Unknown prices stay unknown.
3. Select Review prompt. The browser sends the text to your AI Receipt backend. It does not send a generation request. Review the result, copy text and change the model yourself in the original tool. Accept and Decline record a decision in your personal history. Acceptance alone never adds savings. The history refreshes every few seconds.
4. For repository work, run the following from the project root with a paired account. Select a trusted Git folder. The script reads eligible tracked files locally and prints navigation hints. Review the added context before pasting. It reports added context size without claiming that hints saved tokens.

```powershell
.\backend\.venv\Scripts\python.exe integration/review_repo.py "C:\path\to\your\repository"
```

5. Compare recorded calls with two completed personal receipts in the current dashboard filters. Use equivalent tasks with comparable outcomes. The table subtracts the later call from the earlier call. Positive values mean less usage. Missing data stays blank. Tool counts refer to distinct traces and do not prove which files were avoided. CO₂e and costs here are estimates. These exploratory comparisons are separate from billing reconciliation.

## Usage and access

Owner, Admin and Finance Manager can enter a monthly token allocation under Configuration. Clear the allocation to return to monetary tracking. An allocation takes priority while the budget remains visible. Unfiltered organisation viewers including Finance see the balance. Narrower views show recorded usage. Partial coverage is labelled. Renewal is the first day of the next UTC month. No enforcement or subscription quota lookup occurs.

Owner and Admin can enable shared matching and publish a reviewed, non-confidential team answer with an expiry and versioned context. Members can opt into matching and enter the same context when reviewing the exact prompt. Review and copy the returned text yourself. A similar fingerprint never authorises a private answer. Redis is optional. Only a repeated lookup promotes an approved answer to Redis. The backend checks membership, publication and expiry in the database first. Redis failures fall back to the database. Disabling shared matching removes publications.

## Deployment and evidence

Caveman, calibrated routing and semantic recommendations require the setup jobs in OPERATIONS.md. The manual edit and model price comparison work without these jobs. Model pricing depends on provider, date and available rates. Do not enable a routing policy until representative coding tasks and held-out results justify the thresholds.

The SDK example asks for confirmation before reusing a returned answer and before sending a paid request. Programmatic callers must supply review_answer for reuse. The desktop setup defaults to observe mode. Existing installations retain their selected hooks until reconfigured. Use the dashboard alone for manual review without native interventions.

The optional reviewed billing CSV in OPERATIONS.md supports three extra columns at the end, baseline_tokens, baseline_co2_g and actual_co2_g. Supply comparable independently reviewed totals. Both carbon fields must be present together. Token differences use the reported execution total. Each metric sums only rows that include that evidence. An operator's CSV attestation is not independent provider verification. Without matching evidence, those fields stay unavailable. Never infer measured emissions from token counts.
