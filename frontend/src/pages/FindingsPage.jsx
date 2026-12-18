/*
 * FindingsPage.jsx
 *
 * What this file does in our project:
 *   This file implements the Findings / Savings Opportunities page in the AI Receipt
 *   dashboard. It displays optimisation recommendations generated from recorded AI usage
 *   (such as repeated prompts, semantic matches, prompt compression, or cheaper model
 *   suggestions), lets the owning user accept or reject open recommendations, shows past
 *   decisions, and provides a manual prompt/receipt review tool.
 *
 * What it is responsible for:
 *   1. Mapping internal optimisation finding kinds to human-friendly titles and guidance
 *      descriptions.
 *   2. Rendering individual Finding cards with estimated cost/token/CO2e before-and-after
 *      comparison tables and decision buttons when applicable.
 *   3. Partitioning findings into Recommended Actions, Manual Review Candidates, and
 *      Decision History, alongside aggregate estimated savings totals.
 */

// Import React so JSX elements compile and render properly.
import React from "react";
// Import ManualReview (for ad-hoc prompt/receipt checks) and DecisionButtons (Accept/Reject actions).
import ManualReview, { DecisionButtons } from "../components/ManualReview";
// Import reusable Table and Empty state display components from the Dashboard module.
import { Table, Empty } from "../components/Dashboard";
// Import currency formatting (aliased as money) and unit/token quantity formatting helpers.
import { formatMoney as money, formatQuantity } from "../currency";
// Import CardHeading to render the titled icon header on the top summary panel.
import { CardHeading } from "../components/OverviewVisuals";
// Import pretty() to convert snake_case codes into readable fallback labels.
import { pretty } from "../shared";
// Import isManualMatch() to distinguish uncertain text/semantic candidates from direct recommendations.
import { isManualMatch } from "../insights";

// Lookup table translating backend finding kind identifiers into concise card titles.
const labels={
  // Exact duplicate prompt asked again.
  exact_repetition:"Repeated question",
  // Exact match where a cached response is available.
  exact_response_cache:"Reuse a previous answer",
  // Semantically similar prompt candidate requiring review.
  semantic_candidate:"Similar question",
  // Semantic similarity match detected across prompts.
  semantic_similarity:"Similar question",
  // Cached answer matched via semantic similarity.
  semantic_response_cache:"Review a similar answer",
  // Lexical/keyword overlap candidate that needs human verification.
  lexical_candidate:"Possible text match",
  // Lexical similarity match detected across prompts.
  lexical_similarity:"Possible text match",
  // Opportunity to shorten an unnecessarily verbose prompt.
  prompt_compression:"Shorten prompt",
  // Opportunity to switch to a lower-cost model suitable for the task.
  model_switch:"Review model choice",
  // Opportunity to trim bloated context attached to the prompt.
  context_optimisation:"Review prompt context",
  // Opportunity to drop unnecessary file or image attachments.
  attachment_optimisation:"Review attachments",
  // Opportunity to constrain verbose output token generation.
  output_optimisation:"Review output length",
  // Budget-related usage optimisation flag.
  budget_optimisation:"Review budget",
  // Privacy/security alert for potentially sensitive data in a prompt.
  redaction:"Review sensitive content",
  // Alert for an agent making repeated or looping tool calls.
  agent_loop:"Review repeated tool calls",
};

// Lookup table providing short actionable guidance sentences for each finding kind.
const descriptions={
  // Guidance for exact prompt repetition.
  exact_repetition:"Check whether the earlier answer is reusable.",
  // Guidance for reusing an exact cached answer.
  exact_response_cache:"Review a stored answer in your AI tool.",
  // Guidance for checking whether a semantic candidate truly matches intent.
  semantic_candidate:"Check whether the earlier question means the same thing.",
  // Guidance for verifying semantic similarity in context.
  semantic_similarity:"Check meaning and context before reuse.",
  // Guidance for validating a semantically matched cached answer.
  semantic_response_cache:"Review relevance before reuse.",
  // Warning that surface text overlap does not prove semantic equivalence.
  lexical_candidate:"Text overlap does not establish equivalent meaning.",
  // Guidance for manually checking a lexical similarity match.
  lexical_similarity:"Check meaning before reuse.",
  // Guidance for reviewing a compressed prompt alternative.
  prompt_compression:"Review the shorter prompt.",
  // Guidance for evaluating a cheaper alternative model.
  model_switch:"Consider a suitable lower-cost model.",
  // Guidance for trimming redundant context without losing needed details.
  context_optimisation:"Remove only unnecessary context.",
  // Guidance for pruning unnecessary attachments.
  attachment_optimisation:"Keep only relevant attachments.",
  // Guidance for setting appropriate output length expectations.
  output_optimisation:"Request an appropriate answer length.",
  // Guidance for reviewing avoidable spending.
  budget_optimisation:"Review avoidable usage.",
  // Guidance for inspecting prompts flagged for sensitive data.
  redaction:"Check for sensitive information.",
};

// Child component that renders a single optimisation finding card with savings, status, and details.
function Finding({f,user,currency,onDecision}) {
  // Extract the optional before/after comparison object and its estimated cost savings value.
  const c=f.comparison, v=c?.potential_cost_saved;
  // Return an article card displaying the finding summary, decision controls, and expandable breakdown.
  return (
    <article className="compare">
      {/* Header row showing finding title/timestamp on the left and estimated cost saving on the right */}
      <div className="comparehead">
        <div>
          {/* Use mapped title if known, otherwise fall back to formatting the raw kind string */}
          <h3>{labels[f.kind]||pretty(f.kind)}</h3>
          {/* Show which team member triggered the finding and when it occurred in local time */}
          <small>{f.member} · {new Date(f.at).toLocaleString()}</small>
        </div>
        <div>
          {/* Display formatted cost savings, extra cost if negative, or "Not estimable" when null */}
          <strong>{v==null?'Not estimable':v<0?`${money(-v,currency)} extra`:money(v,currency)}</strong>
          <br/>
          {/* Subtitle clarifying either token-only savings, missing baseline, or estimated input saving */}
          <small>{v==null?(Number.isFinite(c?.potential_input_tokens_saved)?`${formatQuantity(c.potential_input_tokens_saved)} input tokens · cost unavailable`:'No comparable usage or price'): 'Estimated input saving'}</small>
        </div>
      </div>
      {/* Short action description tailored to this finding kind, with a generic fallback */}
      <p>{descriptions[f.kind]||'Review this opportunity.'}</p>
      {/* Only the finding's owner can accept/reject an "offered" finding; others see its status label */}
      {f.status==='offered' && f.user_id===user.id ? (
        <DecisionButtons finding={f} onDecision={onDecision}/>
      ) : (
        <small className="status">{f.status==='offered'?'Member review required':pretty(f.status)}</small>
      )}
      {/* Expandable section revealing the explanation reason and before/after metric comparison table */}
      <details>
        <summary>Details</summary>
        {/* Human-readable explanation of why this finding was generated */}
        <p>{f.reason}</p>
        {/* Only render the comparison table when before/after comparison metrics exist */}
        {c && (
          <>
            <div className="tablewrap">
              <table>
                <thead>
                  <tr>
                    <th>Metric</th>
                    <th>Original</th>
                    <th>Proposed</th>
                    <th>Difference</th>
                  </tr>
                </thead>
                <tbody>
                  {/* Build rows comparing model, input tokens, input cost, and input CO2e */}
                  {[
                    ["Model",c.before?.model,c.after?.model,"—"],
                    ["Input tokens",formatQuantity(c.before?.input),formatQuantity(c.after?.input),formatQuantity(c.potential_input_tokens_saved)],
                    ["Input cost",money(c.before?.amount,currency),money(c.after?.amount,currency),money(v,currency)],
                    ["Input CO₂e",formatQuantity(c.before?.co2_g,'g'),formatQuantity(c.after?.co2_g,'g'),formatQuantity(c.potential_co2_g_saved,'g')],
                  ].map((row,i)=>(
                    // Render each comparison row; replace missing/null metric cells with "Unknown"
                    <tr key={i}>{row.map((x,j)=><td key={j}>{x??'Unknown'}</td>)}</tr>
                  ))}
                </tbody>
              </table>
            </div>
            {/* Footnote explaining the calculation basis used for the comparison */}
            <small>{c.basis}</small>
          </>
        )}
      </details>
    </article>
  );
}

// Export the Findings page component; receives dashboard payload, current user, and decision callback.
export default function Findings({ data, user, onDecision }) {
  // Safely read display currency, aggregate optimization performance stats, and the findings list.
  const currency=data?.summary?.currency, perf=data?.optimization_performance||{}, rows=data?.findings||[];
  // Filter findings awaiting a user decision ("offered") versus already resolved findings.
  const pending=rows.filter(f=>f.status==='offered'),
    // Pending findings that require careful manual verification (e.g., lexical or semantic matches).
    review=pending.filter(f=>isManualMatch(f.kind)),
    // Pending findings that are direct, actionable optimisation recommendations.
    recommended=pending.filter(f=>!isManualMatch(f.kind)),
    // Historical findings that have already been accepted, rejected, or expired.
    history=rows.filter(f=>f.status!=='offered');
  // Helper callback to render a Finding card with consistent props and React list key.
  const render=f=><Finding key={f.id} f={f} user={user} currency={currency} onDecision={onDecision}/>;

  // Render the savings overview, recommended actions, manual review candidates, history, and manual check tool.
  return (
    <>
      {/* Top summary panel highlighting available and accepted estimated savings */}
      <section className="panel">
        <CardHeading icon="savings" title="Savings opportunities" subtitle="Your recommendations"/>
        <div className="budget">
          <div>
            <small>Available estimated savings</small>
            <h3>{money(perf.available_savings,currency)}</h3>
          </div>
          <div>
            <small>Accepted estimated savings</small>
            <h3>{money(perf.estimated_savings,currency)}</h3>
          </div>
        </div>
        {/* Warn if INR is selected without an FX rate; otherwise show how many open offers lack pricing */}
        {currency==='INR'&&!data?.summary?.fx ? (
          <small>Exchange rate unavailable.</small>
        ) : (
          <small>{perf.unpriced_offers||0} open recommendations without a cost estimate.</small>
        )}
        {/* Collapsible methodology disclaimer explaining how savings totals are computed */}
        <details>
          <summary>How estimates work</summary>
          <p>Estimates use available input-token comparisons and reference prices. Totals take the largest priced alternative per review or session and exclude pending manual matches. Accept records a choice, not a provider saving. Apply changes in your AI tool; verified billing remains separate.</p>
        </details>
      </section>
      {/* Primary list of direct recommended optimisation actions */}
      <section className="panel">
        <h2>Recommended actions</h2>
        {recommended.length?recommended.map(render):<Empty message="No open recommendations."/>}
      </section>
      {/* Collapsible list of uncertain similarity/text-match candidates for manual inspection */}
      <details className="panel">
        <summary>Possible, review manually ({review.length})</summary>
        {review.length?review.map(render):<Empty message="No candidates."/>}
      </details>
      {/* Collapsible history of past finding decisions plus an aggregated count summary table */}
      <details className="panel">
        <summary>Decision history ({history.length} recent)</summary>
        {history.map(render)}
        <Table rows={data?.finding_counts} cols={["kind","status","count"]}/>
      </details>
      {/* Collapsible interactive tool for reviewing a prompt or comparing receipts manually */}
      <details className="panel">
        <summary>Review a prompt or compare receipts</summary>
        <ManualReview data={data} user={user}/>
      </details>
    </>
  );
}
