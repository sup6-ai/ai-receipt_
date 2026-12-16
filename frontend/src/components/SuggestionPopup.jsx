/*
 * ============================================================================
 * File: frontend/src/components/SuggestionPopup.jsx
 * Purpose in our project:
 *   Displays the "Live optimisation findings" view in the frontend dashboard,
 *   summarizing non-inference optimization telemetry (cache reuses, repeated
 *   prompts, loop warnings, and estimated token savings) plus detailed event cards.
 * Responsibilities:
 *   - Extracts summary counters and filters out raw "inference" events.
 *   - Renders a 4-card MetricGrid summarizing optimization opportunities.
 *   - Lists each finding with timestamp, team member, model/tool, and metadata.
 *   - Falls back to the Empty placeholder component when no findings exist yet.
 * ============================================================================
 */

// Import React so JSX syntax compiles cleanly for this component.
import React from 'react';
// Import the reusable MetricGrid KPI card layout and Empty state component from Dashboard.
import { MetricGrid, Empty } from './Dashboard';
// Import our numeric formatting helper so large counts render with readable thousands separators.
import { formatNumber } from '../api';

// Export the SuggestionPopup component, receiving the live dashboard payload via the `data` prop.
export default function SuggestionPopup({ data }) {
  // Safely access the summary object from `data`, defaulting to an empty object while loading.
  const summary = data?.summary || {};
  // Filter telemetry events to exclude standard "inference" records, leaving only optimization findings.
  const findings = data?.events?.filter((event) => event.kind !== 'inference') || [];

  // Build the four summary KPI tuples [label, formatted value, helper subtitle] for MetricGrid.
  const items = [
    // Count of exact or semantically similar prompt reuses that avoided a new Copilot call.
    ['Exact/similar reuses', formatNumber(summary.cache_reuses), 'New Copilot call avoided'],
    // Count of identical prompt fingerprints detected across requests.
    ['Repeated prompts', formatNumber(summary.repeat_prompts), 'Identical prompt fingerprints'],
    // Count of repeated tool results or call sequences flagged as potential agent loops.
    ['Potential loop signals', formatNumber(summary.loop_warnings), 'Same result / sequence detected'],
    // Estimated input tokens saved based on tokenizer comparison (explicitly labeled as an estimate).
    ['Input tokens avoided (estimate)', formatNumber(summary.compression_estimate), 'Tokenizer comparison, not billed savings'],
  ];

  // Return a React Fragment containing the summary KPI grid followed by the detailed findings list.
  return (
    <>
      {/* Render the 4 summary metric cards at the top of the view. */}
      <MetricGrid items={items} />
      {/* Main panel container holding the live optimization findings feed. */}
      <section className="panel">
        {/* Section heading introducing the findings list. */}
        <h2>Live optimisation findings</h2>
        {/* Explanatory note clarifying that hooks only observe passively unless active optimization is invoked. */}
        <p>Native hooks analyse prompts and tool operations without rewriting them. Use the extension command for active optimisation.</p>
        {/* Conditionally render each finding card if any exist, otherwise show the shared Empty state. */}
        {findings.length ? (
          // Map over each filtered finding event to render a structured card.
          findings.map((event) => (
            // Unique finding row keyed by the event's unique ID for efficient React reconciliation.
            <div className="finding" key={event.id}>
              {/* Header block showing the finding category, optional loop badge, timestamp, member, and model/tool. */}
              <div>
                {/* Bold title converting snake_case event kinds to spaces and appending a loop notice if flagged. */}
                <b>
                  {event.kind.replaceAll('_', ' ')} {event.details.warning ? '· Possible loop' : ''}
                </b>
                {/* Secondary metadata line with localized timestamp, member name, and model or tool fallback. */}
                <small>
                  {new Date(event.at).toLocaleString()} · {event.member} · {event.model || event.details.tool || 'Copilot'}
                </small>
              </div>
              {/* Detail line displaying whichever diagnostic metrics are present on this particular finding. */}
              <div className="details">
                {/* Show complexity score and tier when prompt complexity analysis ran. */}
                {event.details.tier && `Complexity ${event.details.score}/100 · ${event.details.tier} `}
                {/* Show repetition count only when the prompt or operation repeated more than once. */}
                {event.details.repeat_count > 1 && `Repeated ${event.details.repeat_count} times. `}
                {/* Show character reduction when prompt compression would make the prompt shorter. */}
                {event.details.compressed_chars < event.details.original_chars &&
                  `Possible compression: ${event.details.original_chars} → ${event.details.compressed_chars} chars. `}
                {/* Show the recommended or taken optimization action if provided. */}
                {event.details.action && `Action: ${event.details.action}. `}
                {/* Show tokenizer input count when available (using != null so 0 is still displayed). */}
                {event.details.input_tokenizer_count != null && `Input tokenizer count: ${event.details.input_tokenizer_count}. `}
                {/* Show user acceptance feedback status when recorded (yes vs. not confirmed). */}
                {event.details.accepted != null && `Useful: ${event.details.accepted ? 'yes' : 'not confirmed'}. `}
              </div>
            </div>
          ))
        ) : (
          // Render the reusable empty-state graphic/message when no optimization findings are present.
          <Empty />
        )}
      </section>
    </>
  );
}
