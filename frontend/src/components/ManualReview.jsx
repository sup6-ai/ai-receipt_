/*
 * File: frontend/src/components/ManualReview.jsx
 * Role in our project: Provides the interactive Manual Review & Receipt Comparison tab in the frontend.
 * Responsibilities:
 *   1. `CompareReceipts`: Lets a user pick two of their own completed inference receipts ("Before" and "After"
 *      for the same task) and submits them to `/api/review/receipts` to compute token, cost, CO2e, and tool deltas.
 *   2. `ManualReview`: Lets a user test a prompt edit, Caveman compression, RouteLLM routing comparison, or
 *      shared team answer lookup via `/api/review` without making any live AI provider call.
 *   3. `DecisionButtons`: Renders Accept/Dismiss controls on offered optimisation findings and posts the
 *      user's decision to `/api/review/decision`.
 */

// Import React and `useState` to manage form results, loading spinners, and status/error messages.
import React, { useState } from "react";
// Import the shared authenticated POST helper so review requests include CSRF/session handling automatically.
import { post } from "../shared";
// Import currency and unit formatting helpers for estimated costs and CO2e grams.
import { formatMoney as money, formatQuantity } from "../currency";
// Import `formatNumber` (aliased as `num`) for formatting token and tool counts cleanly.
import { formatNumber as num } from "../api";

// Sub-component allowing a user to compare two recorded personal inference receipts for the same task.
function CompareReceipts({ rows }) {
  // Hold the server comparison table payload (`before`, `after`, `difference`, `currency`) once submitted.
  const [result, setResult] = useState(null),
    // Hold any validation or API error message returned when comparing receipts.
    [error, setError] = useState("");
  // Handle form submission by sending the chosen "before" and "after" receipt IDs to the backend.
  async function compare(e) {
    // Prevent a full browser page reload on form submit.
    e.preventDefault();
    // Read selected `before` and `after` receipt IDs from the form fields.
    const input = Object.fromEntries(new FormData(e.currentTarget));
    // Clear any stale error and previous comparison table before starting the new request.
    setError("");
    // Reset prior comparison results while awaiting the new response.
    setResult(null);
    // Post the comparison payload with `same_task: true` (confirmed via the required checkbox).
    try {
      // Store the backend comparison result in component state.
      setResult(
        await post("/api/review/receipts", { ...input, same_task: true }),
      );
    } catch (e) {
      // Surface the backend or network error message to the user.
      setError(e.message);
    }
  }
  // Render the receipt comparison panel.
  return (
    <section className="panel review-box">
      {/* Section heading for the before/after receipt comparison tool */}
      <h2>Compare recorded calls</h2>
      {/* Guidance explaining how positive deltas mean reductions and that comparisons do not alter billing totals */}
      <p>
        Choose two of your recent calls for the same task, for example before
        and after adding repository hints. Positive differences indicate a
        reduction. Comparisons stay separate from billing totals.
      </p>
      {/* Require at least two completed personal inference calls before showing the comparison form */}
      {rows.length < 2 ? (
        // Helpful message shown when fewer than 2 eligible personal receipts exist under current filters
        <small>
          Two completed personal calls are needed. Adjust the filters or check
          your receipts.
        </small>
      ) : (
        // Comparison form; changing either dropdown clears stale results so numbers stay matched to the selection
        <form onSubmit={compare} onChange={() => setResult(null)}>
          {/* Render both the "before" and "after" receipt dropdowns using the same template */}
          {["before", "after"].map((k) => (
            // Label and dropdown for either the baseline ("Before") or revised ("After") receipt
            <label key={k}>
              {k === "before" ? "Before" : "After"}
              {/* Select box populated with the user's completed personal calls */}
              <select name={k} required defaultValue="">
                {/* Placeholder option forcing an explicit user choice */}
                <option value="" disabled>
                  Select a receipt
                </option>
                {/* List each eligible receipt with timestamp, model name, and trailing 8 characters of its ID */}
                {rows.map((r) => (
                  // Individual receipt option identified by its unique receipt `id`
                  <option key={r.id} value={r.id}>
                    {new Date(r.at).toLocaleString()} · {r.model || "Unknown"} ·{" "}
                    {r.id.slice(-8)}
                  </option>
                ))}
              </select>
            </label>
          ))}
          {/* Mandatory attestation confirming both calls solved the same task at comparable quality */}
          <label className="check">
            <input type="checkbox" required />I checked that both calls
            completed the same task to comparable quality.
          </label>
          {/* Submit button triggering `/api/review/receipts` */}
          <button className="primary">Compare receipts</button>
        </form>
      )}
      {/* Accessible alert banner if the comparison request fails */}
      {error && <p role="alert">{error}</p>}
      {/* Render the side-by-side Before / After / Difference table once results arrive */}
      {result && (
        <div className="review-table">
          {/* Metrics comparison table */}
          <table>
            {/* Table column headers */}
            <thead>
              <tr>
                <th>Metric</th>
                <th>Before</th>
                <th>After</th>
                <th>Difference</th>
              </tr>
            </thead>
            {/* Table rows covering tokens, cost, carbon emissions, and recorded tool events */}
            <tbody>
              {Object.entries({
                input_tokens: "Input tokens",
                output_tokens: "Output tokens",
                tokens: "Total tokens",
                cost: "Estimated cost",
                co2_g: "Estimated CO₂e (g)",
                tool_events: "Recorded tools per trace",
              }).map(([k, name]) => (
                // Row for metric `k` displaying its human-readable label and formatted Before/After/Difference values
                <tr key={k}>
                  {/* Metric display label */}
                  <td>{name}</td>
                  {/* Format each of the three columns using money, quantity (g), or integer formatting */}
                  {["before", "after", "difference"].map((field) => {
                    // Extract the numeric metric value (or null/undefined if unavailable in the receipt).
                    const v = result[field][k];
                    // Render em-dash when missing, currency for cost, grams for CO2e, or plain number otherwise.
                    return (
                      <td key={field}>
                        {v == null
                          ? "—"
                          : k === "cost"
                            ? money(v, result.currency)
                            : k === "co2_g"
                              ? formatQuantity(v)
                              : num(v)}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
          {/* Footnote explaining why missing metrics show a dash and how tool counts are scoped */}
          <small>
            A dash means the records lack comparable data. Tool counts cover
            recorded events in separate traces.
          </small>
        </div>
      )}
    </section>
  );
}

// Main ManualReview tab component: provides pre-call prompt analysis and renders CompareReceipts below it.
export default function ManualReview({ data, user }) {
  // Store the analysis returned by `/api/review` (token estimates, pricing table, compression, routing, matches).
  const [result, setResult] = useState(null),
    // Store status/feedback text (errors or clipboard copy confirmations).
    [message, setMessage] = useState(""),
    // Track in-flight review requests so the form fieldset disables and avoids duplicate submissions.
    [busy, setBusy] = useState(false);
  // Filter dashboard events down to successful personal inference receipts belonging to the signed-in user.
  const rows = (data?.events || []).filter(
    (r) => r.kind === "inference" && !r.failed && r.user_id === user.id,
  );
  // Submit the prompt review form to `/api/review` for offline cost/compression/routing/team-answer analysis.
  async function review(e) {
    // Prevent default browser form navigation.
    e.preventDefault();
    // Collect all inputs from the submitted form element.
    const form = new FormData(e.currentTarget);
    // Convert FormData entries into a plain JSON-serialisable object.
    const payload = Object.fromEntries(form);
    // Normalise checkbox fields to explicit booleans (FormData omits unchecked boxes and uses "on" when checked).
    for (const k of ["matching", "compression", "routing", "consent"])
      payload[k] = form.has(k);
    // Lock the form and clear previous messages/results while the request runs.
    setBusy(true);
    // Clear any prior status or error notice.
    setMessage("");
    // Clear any stale review output.
    setResult(null);
    // Send the review request and remember which optional checks the user requested so the UI can explain missing features.
    try {
      // Save the API response augmented with client-side flags tracking requested options.
      setResult({
        ...(await post("/api/review", payload)),
        matchingRequested: payload.matching,
        contextRequested: payload.matching && !!payload.context,
        routingRequested: payload.routing,
      });
    } catch (e) {
      // Display any validation or server error message in the status banner.
      setMessage(e.message);
    } finally {
      // Always re-enable the form controls once the request finishes or fails.
      setBusy(false);
    }
  }
  // Copy a revised prompt or approved team answer to the user's clipboard with graceful fallback feedback.
  async function copy(value) {
    // Attempt modern async Clipboard API write.
    try {
      // Write the text snippet to the OS clipboard.
      await navigator.clipboard.writeText(value);
      // Confirm to the user that they can paste the copied text into their AI tool.
      setMessage("Copied. Paste it into your AI tool when ready.");
    } catch {
      // Instruct the user to copy manually if clipboard permissions are blocked.
      setMessage("Select the text and copy it manually.");
    }
  }
  // Render both the "Review a prompt" form/results panel and the "Compare recorded calls" panel.
  return (
    <>
      {/* Top panel: offline prompt review & what-if model/edit estimator */}
      <section className="panel review-box">
        {/* Panel title */}
        <h2>Review a prompt</h2>
        {/* Reassuring note that manual review runs locally on AI Receipt without calling an external LLM provider */}
        <p>
          Compare an edit or a second model before using your AI tool. This
          review makes no provider call.
        </p>
        {/* Review form; any input change clears old analysis and status messages to prevent mismatch */}
        <form
          onSubmit={review}
          onChange={() => {
            setResult(null);
            setMessage("");
          }}
        >
          {/* Disable all form inputs while a review request is in flight */}
          <fieldset disabled={busy}>
            {/* Three-column metadata row: platform, primary model, and optional comparison model */}
            <div className="review-fields">
              {/* Target AI tool/platform name (defaults to "copilot") */}
              <label>
                Platform
                <input
                  name="platform"
                  required
                  defaultValue="copilot"
                  maxLength={60}
                />
              </label>
              {/* Primary model ID with autocomplete suggestions from previously seen models */}
              <label>
                Current model ID
                <input
                  required
                  name="model"
                  list="seen-models"
                  maxLength={180}
                />
              </label>
              {/* Optional second model ID for side-by-side input cost and RouteLLM comparison */}
              <label>
                Alternative model ID
                <input
                  name="alternative"
                  list="seen-models"
                  maxLength={180}
                  placeholder="Optional"
                />
              </label>
              {/* Shared HTML datalist populating model autocomplete options from dashboard telemetry */}
              <datalist id="seen-models">
                {(data?.models || [])
                  .filter((m) => m.model)
                  .map((m) => (
                    // Autocomplete option for a previously observed model ID
                    <option key={m.model} value={m.model} />
                  ))}
              </datalist>
            </div>
            {/* Required original prompt text to be analysed */}
            <label>
              Standalone prompt
              <textarea rows={3} name="prompt" maxLength={12000} required />
            </label>
            {/* Optional manual edit that overrides automated Caveman compression if provided */}
            <label>
              Your edited version
              <textarea
                rows={2}
                name="revision"
                maxLength={12000}
                placeholder="Optional. An edit takes priority over Caveman."
              />
            </label>
            {/* Toggle automated safe Caveman prompt compression */}
            <label className="check">
              <input type="checkbox" name="compression" />
              Check for a safe Caveman reduction
            </label>
            {/* Toggle calibrated RouteLLM model-routing comparison */}
            <label className="check">
              <input type="checkbox" name="routing" />
              Ask RouteLLM to compare these models if calibrated
            </label>
            {/* Toggle exact/semantic matching and approved team answer lookup */}
            <label className="check">
              <input type="checkbox" name="matching" />
              Allow shared matching where enabled and look up approved team
              answers
            </label>
            {/* Optional team knowledge context key (e.g., handbook/v2) used for approved answer lookup */}
            <label>
              Team answer context
              <input
                name="context"
                placeholder="Optional, e.g. handbook/v2"
                maxLength={120}
              />
            </label>
            {/* Mandatory consent checkbox before submitting prompt text for analysis */}
            <label className="check">
              <input type="checkbox" name="consent" required />
              Send this non-sensitive text to AI Receipt for analysis. Usage
              metadata, fingerprints and eligible embeddings may be retained.
            </label>
            {/* Submit button reflecting loading state */}
            <button className="primary">
              {busy ? "Reviewing…" : "Review prompt"}
            </button>
          </fieldset>
        </form>
        {/* Display review findings, token savings, pricing table, and copyable outputs once available */}
        {result && (
          <div className="review-result">
            {/* Headline comparing original vs. revised estimated input tokens */}
            <h3>
              {num(result.original)} → {num(result.revised)} estimated input
              tokens
            </h3>
            {/* Clarify UTF-8 estimation method and show humanised compression status */}
            <p>
              Approximate token counts based on UTF-8 length. Compression status
              · {result.compression.replaceAll("_", " ")}
            </p>
            {/* Pricing comparison table across the primary and optional alternative model */}
            <div className="review-table">
              <table>
                <thead>
                  <tr>
                    <th>Model</th>
                    <th>Original input</th>
                    <th>Revised input</th>
                    <th>Difference from original model and prompt</th>
                  </tr>
                </thead>
                <tbody>
                  {result.prices.map((p) => (
                    // Row showing original cost, revised cost, and savings relative to baseline model+prompt
                    <tr key={p.model}>
                      <td>{p.model}</td>
                      <td>{money(p.original, result.report.currency)}</td>
                      <td>{money(p.revised, result.report.currency)}</td>
                      <td>
                        {p.revised == null || result.prices[0].original == null
                          ? "—"
                          : money(
                              result.prices[0].original - p.revised,
                              result.report.currency,
                            )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {/* Report whether an exact repeated question or semantic similarity match was found */}
            <p>
              {result.report.exact
                ? "A repeated question was found."
                : "No prior match."}{" "}
              {result.report.similarity != null &&
                "Semantic match for review · " +
                  result.report.similarity.toFixed(3)}
            </p>
            {/* If routing comparison was requested, show RouteLLM status or uncalibrated fallback message */}
            {result.routingRequested && (
              <p>
                {result.policy_ready
                  ? "RouteLLM · " +
                    result.report.routing.status.replaceAll("_", " ")
                  : "RouteLLM unavailable or uncalibrated. Compare the input prices manually."}
              </p>
            )}
            {/* Explain if semantic matching was requested but encoder/threshold calibration is missing */}
            {result.matchingRequested && !result.semantic_ready && (
              <p>
                Semantic recommendations need a provisioned encoder and a
                calibrated threshold.
              </p>
            )}
            {/* Explain if a team context was supplied but no approved answer matched */}
            {result.contextRequested && !result.answer && (
              <p>
                No approved answer available for this team, prompt and context.
              </p>
            )}
            {/* Render copyable blocks for the revised prompt and/or approved team answer if present */}
            {[
              [result.proposal, "Revised prompt"],
              [result.answer, "Approved team answer"],
            ].map(
              ([value, title]) =>
                // Only render a block when `value` is non-empty
                value && (
                  <div key={title}>
                    {/* Block heading ("Revised prompt" or "Approved team answer") */}
                    <h3>{title}</h3>
                    {/* Preformatted text preserving whitespace and line breaks */}
                    <pre>{value}</pre>
                    {/* Copy button triggering clipboard write with feedback */}
                    <button className="secondary" onClick={() => copy(value)}>
                      Copy {title.toLowerCase()}
                    </button>
                  </div>
                ),
            )}
            {/* Render any additional human-readable finding explanations returned by the backend */}
            {result.report.findings.map((f) => (
              // Finding summary paragraph keyed by finding ID
              <p key={f.id}>{f.reason}</p>
            ))}
          </div>
        )}
        {/* Live status region announcing errors or clipboard copy outcomes */}
        {message && <p role="status">{message}</p>}
      </section>
      {/* Bottom panel: compare two completed personal receipts side-by-side */}
      <CompareReceipts rows={rows} />
    </>
  );
}
// Exported helper component rendered alongside findings so users can Accept or Dismiss offered recommendations.
export function DecisionButtons({ finding, onDecision }) {
  // Store feedback notice ("Decision recorded.", "Already reviewed.", or error text) and request busy flag.
  const [notice, setNotice] = useState(""), [busy,setBusy] = useState(false);
  // Submit the user's accept/reject decision for this finding ID and notify the parent to refresh data.
  async function decide(decision) {
    // Lock buttons and clear any previous notice while posting.
    setBusy(true); setNotice("");
    // Post decision to `/api/review/decision` and invoke optional `onDecision` callback.
    try {
      // Send finding ID and chosen decision string (`accepted_manual` or `rejected`).
      const r = await post("/api/review/decision", {
        ids: [finding.id],
        decision,
      });
      // Inform the user whether this decision newly updated the record or was already saved.
      setNotice(r.updated ? "Decision recorded." : "Already reviewed.");
      // Trigger parent dashboard refresh if an `onDecision` callback was supplied.
      await onDecision?.();
    } catch (e) {
      // Display error text inline if recording the decision fails.
      setNotice(e.message);
    } finally { setBusy(false); }
  }
  // Only show Accept/Dismiss action buttons when the finding is currently in the "offered" state.
  if (finding.status !== "offered") return null;
  // Render Accept and Dismiss action buttons plus an accessible status message.
  return (
    <div className="review-actions">
      {/* Record manual acceptance of this optimisation finding */}
      <button className="primary" disabled={busy} onClick={() => decide("accepted_manual")}>
        Accept
      </button>
      {/* Record dismissal/rejection of this optimisation finding */}
      <button className="secondary" disabled={busy} onClick={() => decide("rejected")}>
        Dismiss
      </button>
      {/* Inline status feedback announced to screen readers */}
      {notice && <small role="status">{notice}</small>}
    </div>
  );
}
