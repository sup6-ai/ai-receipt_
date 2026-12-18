import React, { useState } from "react";
import { post } from "../shared";
import { formatMoney as money, formatQuantity } from "../currency";
import { formatNumber as num } from "../api";

function CompareReceipts({ rows }) {
  const [result, setResult] = useState(null),
    [error, setError] = useState("");
  async function compare(e) {
    e.preventDefault();
    const input = Object.fromEntries(new FormData(e.currentTarget));
    setError("");
    setResult(null);
    try {
      setResult(
        await post("/api/review/receipts", { ...input, same_task: true }),
      );
    } catch (e) {
      setError(e.message);
    }
  }
  return (
    <section className="panel review-box">
      <h2>Compare recorded calls</h2>
      <p>
        Choose two of your recent calls for the same task, for example before
        and after adding repository hints. Positive differences indicate a
        reduction. Comparisons stay separate from billing totals.
      </p>
      {rows.length < 2 ? (
        <small>
          Two completed personal calls are needed. Adjust the filters or check
          your receipts.
        </small>
      ) : (
        <form onSubmit={compare} onChange={() => setResult(null)}>
          {["before", "after"].map((k) => (
            <label key={k}>
              {k === "before" ? "Before" : "After"}
              <select name={k} required defaultValue="">
                <option value="" disabled>
                  Select a receipt
                </option>
                {rows.map((r) => (
                  <option key={r.id} value={r.id}>
                    {new Date(r.at).toLocaleString()} · {r.model || "Unknown"} ·{" "}
                    {r.id.slice(-8)}
                  </option>
                ))}
              </select>
            </label>
          ))}
          <label className="check">
            <input type="checkbox" required />I checked that both calls
            completed the same task to comparable quality.
          </label>
          <button className="primary">Compare receipts</button>
        </form>
      )}
      {error && <p role="alert">{error}</p>}
      {result && (
        <div className="review-table">
          <table>
            <thead>
              <tr>
                <th>Metric</th>
                <th>Before</th>
                <th>After</th>
                <th>Difference</th>
              </tr>
            </thead>
            <tbody>
              {Object.entries({
                input_tokens: "Input tokens",
                output_tokens: "Output tokens",
                tokens: "Total tokens",
                cost: "Estimated cost",
                co2_g: "Estimated CO₂e (g)",
                tool_events: "Recorded tools per trace",
              }).map(([k, name]) => (
                <tr key={k}>
                  <td>{name}</td>
                  {["before", "after", "difference"].map((field) => {
                    const v = result[field][k];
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
          <small>
            A dash means the records lack comparable data. Tool counts cover
            recorded events in separate traces.
          </small>
        </div>
      )}
    </section>
  );
}

export default function ManualReview({ data, user, onReview }) {
  const [result, setResult] = useState(null),
    [message, setMessage] = useState(""),
    [busy, setBusy] = useState(false);
  const rows = (data?.events || []).filter(
    (r) => r.kind === "inference" && !r.failed && r.user_id === user.id,
  );
  async function review(e) {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    const payload = Object.fromEntries(form);
    for (const k of ["matching", "compression", "routing", "consent"])
      payload[k] = form.has(k);
    setBusy(true);
    setMessage("");
    setResult(null);
    try {
      setResult({
        ...(await post("/api/review", payload)),
        matchingRequested: payload.matching,
        contextRequested: payload.matching && !!payload.context,
        routingRequested: payload.routing,
      });
      await onReview?.();
    } catch (e) {
      setMessage(e.message);
    } finally {
      setBusy(false);
    }
  }
  async function copy(value) {
    try {
      await navigator.clipboard.writeText(value);
      setMessage("Copied. Paste it into your AI tool when ready.");
    } catch {
      setMessage("Select the text and copy it manually.");
    }
  }
  return (
    <>
      <section className="panel review-box">
        <h2>Review a prompt</h2>
        <p>
          Compare an edit or a second model before using your AI tool. This
          review makes no provider call.
        </p>
        <form
          onSubmit={review}
          onChange={() => {
            setResult(null);
            setMessage("");
          }}
        >
          <fieldset disabled={busy}>
            <div className="review-fields">
              <label>
                Platform
                <input
                  name="platform"
                  required
                  defaultValue="copilot"
                  maxLength={60}
                />
              </label>
              <label>
                Current model ID
                <input
                  required
                  name="model"
                  list="seen-models"
                  maxLength={180}
                />
              </label>
              <label>
                Alternative model ID
                <input
                  name="alternative"
                  list="seen-models"
                  maxLength={180}
                  placeholder="Optional"
                />
              </label>
              <datalist id="seen-models">
                {(data?.models || [])
                  .filter((m) => m.model)
                  .map((m) => (
                    <option key={m.model} value={m.model} />
                  ))}
              </datalist>
            </div>
            <label>
              Standalone prompt
              <textarea rows={3} name="prompt" maxLength={12000} required />
            </label>
            <label>
              Your edited version
              <textarea
                rows={2}
                name="revision"
                maxLength={12000}
                placeholder="Optional. An edit takes priority over Caveman."
              />
            </label>
            <label className="check">
              <input type="checkbox" name="compression" />
              Check for a safe Caveman reduction
            </label>
            <label className="check">
              <input type="checkbox" name="routing" />
              Ask RouteLLM to compare these models if calibrated
            </label>
            <label className="check">
              <input type="checkbox" name="matching" />
              Allow shared matching where enabled and look up approved team
              answers
            </label>
            <label>
              Team answer context
              <input
                name="context"
                placeholder="Optional, e.g. handbook/v2"
                maxLength={120}
              />
            </label>
            <label className="check">
              <input type="checkbox" name="consent" required />
              Send this non-sensitive text to AI Receipt for analysis. Usage
              metadata, fingerprints and eligible embeddings may be retained.
            </label>
            <button className="primary">
              {busy ? "Reviewing…" : "Review prompt"}
            </button>
          </fieldset>
        </form>
        {result && (
          <div className="review-result">
            <h3>
              {num(result.original)} → {num(result.revised)} estimated input
              tokens
            </h3>
            <p>
              Approximate token counts based on UTF-8 length. Compression status
              · {result.compression.replaceAll("_", " ")}
            </p>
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
            <p>
              {result.report.exact
                ? "A repeated question was found."
                : "No prior match."}{" "}
              {result.report.similarity != null &&
                "Semantic match for review · " +
                  result.report.similarity.toFixed(3)}
            </p>
            {result.routingRequested && (
              <p>
                {result.policy_ready
                  ? "RouteLLM · " +
                    result.report.routing.status.replaceAll("_", " ")
                  : "RouteLLM unavailable or uncalibrated. Compare the input prices manually."}
              </p>
            )}
            {result.matchingRequested && !result.semantic_ready && (
              <p>
                Semantic recommendations need a provisioned encoder and a
                calibrated threshold.
              </p>
            )}
            {result.contextRequested && !result.answer && (
              <p>
                No approved answer available for this team, prompt and context.
              </p>
            )}
            {[
              [result.proposal, "Revised prompt"],
              [result.answer, "Approved team answer"],
            ].map(
              ([value, title]) =>
                value && (
                  <div key={title}>
                    <h3>{title}</h3>
                    <pre>{value}</pre>
                    <button className="secondary" onClick={() => copy(value)}>
                      Copy {title.toLowerCase()}
                    </button>
                  </div>
                ),
            )}
            {result.report.findings.map((f) => (
              <p key={f.id}>{f.reason}</p>
            ))}
          </div>
        )}
        {message && <p role="status">{message}</p>}
      </section>
      <CompareReceipts rows={rows} />
    </>
  );
}
export function DecisionButtons({ finding, onDecision }) {
  const [notice, setNotice] = useState(""), [busy,setBusy] = useState(false);
  async function decide(decision) {
    setBusy(true); setNotice("");
    try {
      const r = await post("/api/review/decision", {
        ids: [finding.id],
        decision,
      });
      setNotice(r.updated ? "Decision recorded." : "Already reviewed.");
      await onDecision?.();
    } catch (e) {
      setNotice(e.message);
    } finally { setBusy(false); }
  }
  if (finding.status !== "offered") return null;
  return (
    <div className="review-actions">
      <button className="primary" disabled={busy} onClick={() => decide("accepted_manual")}>
        Accept
      </button>
      <button className="secondary" disabled={busy} onClick={() => decide("rejected")}>
        Dismiss
      </button>
      {notice && <small role="status">{notice}</small>}
    </div>
  );
}
