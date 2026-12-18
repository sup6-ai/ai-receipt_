/**
 * File: frontend/src/components/Dashboard.jsx
 * Purpose in project: Provides the core Overview dashboard view and shared UI primitives
 *   (`MetricGrid`, `Empty`, `Table`) reused across multiple tabs in the AI Receipt frontend.
 * Responsibilities:
 *   - Displays high-level AI usage KPIs (tool calls, model calls, tokens, bill, CO2e, cache reuses, loop warnings).
 *   - Renders the monthly budget outlook and run-rate forecast comparison.
 *   - Exports reusable `MetricGrid`, `Empty`, and `Table` components with automatic unit/currency/date formatting.
 */

// Import React for JSX rendering.
import React from 'react';
// Import number and USD currency formatters from the shared API helper module.
import { formatNumber, formatUsd } from '../api';
// Import multi-currency and physical quantity/unit formatting utilities.
import { formatMoney, formatQuantity } from '../currency';
// Import the decorative SVG wave overlay rendered behind metric KPI cards.
import { CardWave } from './OverviewVisuals';

// Helper function that formats a CO2 mass in grams using consistent precision and the 'g' unit suffix.
function formatCarbon(grams) {
  // Delegate formatting to `formatQuantity` so null/undefined and decimal places match the rest of the app.
  return formatQuantity(grams, 'g');
}

// Main Dashboard component that visualizes the overview payload `data` passed from App.
export default function Dashboard({ data }) {
  // Safely fall back to an empty summary object while `data` is loading or absent.
  const summary = data?.summary || {};

  // Build the ordered list of [title, formattedValue, subtitleNote] tuples for the top KPI metric grid.
  const items = [
    // Count of reported AI agent tool invocations.
    ['AI agent tool calls', formatNumber(summary.telemetry_tool_calls), 'Reported agent tool actions'],
    // Count of captured LLM inference/usage records.
    ['Model calls', formatNumber(summary.calls), 'Reported inference / usage records'],
    // Total reported tokens together with how many calls included complete token counts.
    ['Reported tokens', formatNumber(summary.tokens), `${formatNumber(summary.token_coverage)} calls with complete counts`],
    // Total estimated USD bill alongside how many calls had known pricing.
    ['total bill', formatUsd(summary.estimated_usd), `${formatNumber(summary.priced_calls)} / ${formatNumber(summary.calls)} priced calls`],
    // Convert CO2 kilograms to grams for readable display, or show an em-dash if unavailable.
    ['CO₂e estimate', summary.co2_kg == null ? '—' : `${formatCarbon(summary.co2_kg * 1000)}`, `${formatNumber(summary.carbon_coverage)} / ${formatNumber(summary.calls)} calls estimated`],
    // Count of detected cache reuse events (explicitly labelled as unverified).
    ['Cache reuses', formatNumber(summary.cache_reuses), 'Unverified reuse events'],
    // Count of repeated-operation warnings (explicitly noted as not proof of waste).
    ['Loop warnings', formatNumber(summary.loop_warnings), 'Repeated operations, not proof of waste'],
  ];

  // Return the KPI grid, budget outlook panel, platform breakdown table, and model breakdown table.
  return (
    <>
      {/* Render the top KPI summary cards */}
      <MetricGrid items={items} />

      {/* Budget outlook section comparing configured monthly budget against daily run-rate forecast */}
      <section className="panel">
        {/* Panel heading */}
        <h2>Budget outlook</h2>
        {/* Methodology note clarifying that the forecast is a run-rate estimate requiring full pricing coverage */}
        <p>
          Configured monthly consumption budget, not an invoice or fixed subscription charge.
          Forecast is a daily run-rate estimate and requires full pricing coverage.
        </p>
        {/* Three-column summary displaying Budget, Month-end forecast, and Estimated energy */}
        <div className="budget">
          {/* Configured monthly consumption budget */}
          <div>
            <small>Budget</small>
            <h3>{formatUsd(summary.budget)}</h3>
          </div>
          {/* Projected month-end spend based on current daily run-rate */}
          <div>
            <small>Month-end forecast</small>
            <h3>{formatUsd(summary.forecast)}</h3>
          </div>
          {/* Total estimated electricity consumption in kWh, or em-dash when unavailable */}
          <div>
            <small>Estimated energy</small>
            <h3>{summary.energy_kwh == null ? '—' : `${formatNumber(summary.energy_kwh)} kWh`}</h3>
          </div>
        </div>
        {/* Only show the budget status banner when both budget and forecast values exist */}
        {summary.budget != null && summary.forecast != null && (
          // Switch between alert (over budget) and success (within budget) styling based on forecast vs budget
          <div className={summary.forecast > summary.budget ? 'alert' : 'success'}>
            {/* Display exact projected overage amount or a confirmation that forecast stays within budget */}
            {summary.forecast > summary.budget
              ? `Forecast exceeds budget by ${formatUsd(summary.forecast - summary.budget)}`
              : 'Forecast within budget.'}
          </div>
        )}
      </section>

      {/* Platform/source breakdown table showing model calls and tool calls per AI integration */}
      <section className="panel">
        <h2>Activity by platform and source</h2>
        <Table rows={data?.platforms} cols={['source', 'model_calls', 'tool_calls']} />
      </section>
      {/* Model consumption breakdown table showing calls, tokens, cost, and failed counts per model */}
      <section className="panel">
        <h2>Model consumption</h2>
        <Table rows={data?.models} cols={['model', 'calls', 'tokens', 'estimated_usd', 'failed']} />
      </section>
    </>
  );
}

// Reusable responsive KPI card grid exported for Dashboard and Overview views.
export function MetricGrid({ items }) {
  // Map each [title, value, note] item into a styled frosted glass metric card.
  return (
    <div className="kpi-grid-6">
      {/* Iterate through each KPI tuple using the metric title as a stable React key */}
      {items.map(([title, value, note]) => (
        <article className="frost-card themed-metric" key={title}>
          {/* Choose a carbon-themed wave if the title mentions CO2/carbon/emission, otherwise use the cost wave */}
          <CardWave kind={/CO₂|carbon|emission/i.test(title)?'carbon':'cost'}/>
          {/* Card title */}
          <div className="kpi-label">{title}</div>
          {/* Primary formatted metric value */}
          <div className="kpi-value">{value}</div>
          {/* Supporting explanation or coverage note */}
          <div className="kpi-sub">{note}</div>
        </article>
      ))}
    </div>
  );
}

// Reusable empty-state box displayed when a table or chart has no records to show.
export function Empty({ message }) {
  // Show the caller's custom message or fall back to onboarding guidance for capturing first live activity.
  return (
    <div className="empty">
      {message || 'No live activity yet. Open Copilot Chat in VS Code in your current workspace and submit your own prompt.'}
    </div>
  );
}

// Reusable data table component with column-aware formatting for carbon, costs, timestamps, booleans, and numbers.
export function Table({ rows, cols, emptyMessage }) {
  // Short-circuit to the Empty state component if `rows` is null, undefined, or empty.
  if (!rows?.length) return <Empty message={emptyMessage} />;

  // Render a horizontally scrollable wrapper around the semantic HTML table.
  return (
    <div className="tablewrap">
      <table>
        {/* Table header row generated by turning snake_case column keys into readable space-separated labels */}
        <thead>
          <tr>
            {cols.map((col) => (
              <th key={col}>{col.replaceAll('_', ' ')}</th>
            ))}
          </tr>
        </thead>
        {/* Table body rendering one row per record */}
        <tbody>
          {rows.map((row, index) => (
            // Prefer the record's unique `id` as the React key, falling back to array index for aggregated rows.
            <tr key={row.id || index}>
              {cols.map((col) => (
                // Format each cell according to its column name or JavaScript value type.
                <td key={col}>
                  {/* Format CO2 grams, multi-currency cost, USD cost, timestamps, booleans, physical quantities/numbers, or fallback dash */}
                  {col === 'co2_g' ? formatCarbon(row[col]) : col === 'estimated_cost'
                    ? formatMoney(row[col],row.currency)
                    : col === 'estimated_usd'
                    ? formatUsd(row[col])
                    : col === 'at'
                      ? new Date(row[col]).toLocaleString()
                      : typeof row[col] === 'boolean'
                        ? row[col]
                          ? 'Yes'
                          : 'No'
                        : typeof row[col] === 'number'
                          ? (['energy_kwh','co2_g'].includes(col)?formatQuantity(row[col], col === 'energy_kwh' ? 'kWh' : 'g'):formatNumber(row[col]))
                          : row[col] ?? '—'}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
