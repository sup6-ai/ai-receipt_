/*
 * OverviewPage.jsx
 *
 * What this file does in our project:
 *   This file implements the main "Overview" dashboard page of the AI usage,
 *   cost, and sustainability tracker frontend.
 *
 * What it is responsible for:
 *   1. Rendering the high-level natural-language usage headline.
 *   2. Displaying top-level KPI bento cards: budget gauge, estimated monthly cost,
 *      carbon footprint, potential savings, and usage trends over time.
 *   3. Showing the latest itemised inference receipt and an expandable table of
 *      recent inference activity (via the RecentActivity subcomponent).
 *   4. Presenting aggregate call metrics, visual charts, month-end spending
 *      forecasts, per-platform and per-model breakdowns, and estimation methodology notes.
 */

// Import React so JSX syntax compiles and renders properly.
import React from "react";
// Import usageHeadline helper to generate a plain-English summary sentence from usage data.
import { usageHeadline } from "../insights";
// Import formatNumber (aliased as num) to format token and call counts cleanly for display.
import { formatNumber as num } from "../api";
// Import reusable dashboard UI primitives: Table for tabular breakdowns, Empty for empty states, and MetricGrid for KPI tiles.
import { Table, Empty, MetricGrid } from "../components/Dashboard";
// Import live visualization widgets and icons: BudgetGauge, UsageTrend, and NavIcon.
import { BudgetGauge, UsageTrend, NavIcon } from "../components/LiveViews";
// Import overview-specific visual cards and decorative heading/wave components.
import {
  OverviewVisuals,
  CarbonCard,
  SavingsCard,
  CardHeading,
  CardWave,
} from "../components/OverviewVisuals";
// Import formatMoney (aliased as money) to format monetary values in the active currency (e.g., USD or INR).
import { formatMoney as money } from "../currency";

// RecentActivity renders the "Latest itemised receipt" bento card and an expandable
// table of up to 15 recent inference events, letting the user jump straight to ReceiptsPage.
function RecentActivity({ data, onViewReceipts }) {
  // Filter all reported events down to "inference" calls only, and keep the 15 most recent items.
  const rows = (data?.events || [])
    .filter((r) => r.kind === "inference")
    .slice(0, 15);
  // Render the recent activity panel section.
  return (
    <section className="panel bento-recent">
      {/* Header row with the card title on the left and a navigation button on the right */}
      <div className="bento-recent-heading">
        {/* Display icon and section heading for the latest itemised receipt */}
        <CardHeading
          icon="activity"
          title="Latest itemised receipt"
        />
        {/* Button that navigates to the Receipts page pre-selecting the newest inference receipt; disabled when there are no rows */}
        <button type="button" className="secondary" disabled={!rows.length} onClick={() => onViewReceipts(rows[0]?.id)}>
          View receipt →
        </button>
      </div>
      {/* Show the newest inference receipt preview if at least one inference exists; otherwise show an empty-state message */}
      {rows.length ? (
        <div className="receipt-feed">
          {/* Take only the very first (most recent) inference event to render as the compact feed highlight */}
          {rows.slice(0, 1).map((r, i) => {
            // Compute total tokens (input + output) only when both token fields are valid finite numbers; otherwise fall back to null.
            const count =
              Number.isFinite(r.input_tokens) &&
              Number.isFinite(r.output_tokens)
                ? r.input_tokens + r.output_tokens
                : null;
            // Return the single compact receipt feed row JSX element.
            return (
              <div className="receipt-feed-row" key={r.id || i}>
                {/* Decorative receipt icon on the left side of the feed row */}
                <span className="receipt-feed-icon">
                  <NavIcon id="receipts" />
                </span>
                {/* Model name plus member name and formatted input/output token counts */}
                <div className="receipt-feed-model">
                  <b>{r.model || "Unknown model"}</b>
                  <small>{r.member || "Inference"} · In {num(r.input_tokens)} / Out {num(r.output_tokens)}</small>
                </div>
                {/* Event timestamp formatted in Indian English locale (month, day, hour, minute) or an em-dash if missing */}
                <time dateTime={r.at}>
                  {r.at
                    ? new Date(r.at).toLocaleString("en-IN", {
                        month: "short",
                        day: "numeric",
                        hour: "2-digit",
                        minute: "2-digit",
                      })
                    : "—"}
                </time>
                {/* Origin platform/client source (e.g., IDE or API wrapper), with a fallback label */}
                <span className="receipt-feed-source">
                  {r.source || "Unknown source"}
                </span>
                {/* Total token count badge with a "tokens" sub-label */}
                <span className="receipt-feed-tokens">
                  {count == null ? "—" : num(count)}
                  <small>tokens</small>
                </span>
                {/* Estimated monetary cost of this call, using the event currency or falling back to summary currency */}
                <strong>
                  {money(
                    r.estimated_cost,
                    r.currency || data?.summary?.currency,
                  )}
                </strong>
              </div>
            );
          })}
        </div>
      ) : (
        /* Empty-state placeholder shown when no inference events have been recorded yet */
        <Empty message="No recorded inference yet." />
      )}
      {/* When inference rows exist, provide an expandable <details> drawer with the full 15-row activity table */}
      {rows.length > 0 && (
        <details className="receipt-feed-details">
          {/* Clickable toggle label to expand or collapse the detailed table */}
          <summary>Detailed activity</summary>
          {/* Tabular breakdown of timestamp, model, token counts, energy, CO2 emissions, and estimated cost */}
          <Table
            rows={rows}
            cols={[
              "at",
              "model",
              "input_tokens",
              "output_tokens",
              "energy_kwh",
              "co2_g",
              "estimated_cost",
            ]}
          />
        </details>
      )}
    </section>
  );
}

// Overview is the default exported page component that renders the full dashboard overview
// from aggregated `data`, active `filter` settings, and the `onViewReceipts` callback.
export default function Overview({ data, filter, onViewReceipts }) {
  // Safely extract the summary object (defaulting to empty object while loading) and the active currency code.
  const s = data?.summary || {},
    currency = s.currency;
  // Render the main bento-grid overview layout.
  return (
    <div className="bento-overview">
      {/* Top banner showing a dynamic plain-language usage headline once data arrives, or a loading placeholder */}
      <section className="panel usage-headline"><strong>{data ? usageHeadline(data) : "Loading usage…"}</strong></section>
      {/* Top bento row: budget gauge, current month's estimated cost card, and carbon impact card */}
      <div className="bento-top">
        {/* Visual gauge comparing current spend against any configured monthly budget */}
        <BudgetGauge summary={s} />
        {/* Estimated Cost hero card */}
        <section className="panel bento-cost">
          {/* Decorative animated background wave styled for cost */}
          <CardWave kind="cost" />
          {/* Card title and subtitle ("Current month") */}
          <CardHeading
            icon="cost"
            title="Estimated Cost"
            subtitle="Current month"
          />
          {/* Prominent formatted cost figure */}
          <div className="hero-value">{money(s.estimated_cost, currency)}</div>
          {/* Subtext showing how many recorded calls have known pricing out of total calls */}
          <small>
            {num(s.priced_calls)} / {num(s.calls)} calls priced
          </small>
          {/* Warning note displayed whenever some calls lack pricing rules or token counts */}
          {s.pricing_complete === false && <small>Partial · pricing or tokens missing</small>}
        </section>
        {/* Carbon footprint summary card */}
        <CarbonCard data={data} />
      </div>
      {/* Middle bento row: potential cost/energy savings card alongside the time-series usage trend chart */}
      <div className="bento-middle">
        {/* Card highlighting optimization/savings insights derived from usage data */}
        <SavingsCard data={data} />
        {/* Interactive trend chart respecting the current dashboard filter and summary */}
        <UsageTrend filter={filter} overview summary={s} />
      </div>
      {/* Recent inference receipt highlight and expandable activity table */}
      <RecentActivity data={data} onViewReceipts={onViewReceipts} />
      {/* Three-column KPI grid summarizing total model calls, agent tool calls, and failed calls */}
      <MetricGrid
        items={[
          ["Model calls", num(s.calls), "Reported usage records"],
          [
            "Agent tool calls",
            num(s.telemetry_tool_calls),
            "Reported tool actions",
          ],
          ["Failed model calls", num(s.failed_calls), "Reported failures"],
        ]}
      />
      {/* Additional visual charts (e.g., cost/model/member distributions) */}
      <OverviewVisuals data={data} />
      {/* Single-column details container holding the month-end spending forecast card */}
      <div className="bento-details" style={{gridTemplateColumns:"minmax(0,1fr)"}}>
        <section className="panel">
          {/* Card heading */}
          <h2>Spending forecast</h2>
          {/* Side-by-side layout for configured budget (if set) and projected month-end cost */}
          <div className="budget">
            {/* Only render the configured budget block when a budget has been set */}
            {s.budget_configured && (
              <div>
                <small>Configured budget</small>
                <h3>{money(s.display_budget, currency)}</h3>
              </div>
            )}
            {/* Projected month-end cost, or an explanatory status message if forecasting isn't possible */}
            <div>
              <small>Month-end estimate</small>
              <h3>
                {s.forecast_cost == null
                  ? s.forecast_status === "insufficient_history"
                    ? "Insufficient history"
                    : s.forecast_status === "no_priced_usage"
                      ? "No priced usage"
                      : "Unavailable"
                  : money(s.forecast_cost, currency)}
              </h3>
            </div>
          </div>
          {/* Clarify whether the forecast only covers partial priced calls or is a standard month-end estimate */}
          <small>
            {s.forecast_status === "partial"
              ? "Partial forecast · known priced calls only."
              : "Month-end estimate."}
          </small>
        </section>
      </div>
      {/* Table breaking down model calls and tool calls grouped by client/platform source */}
      <section className="panel">
        <h2>Platform activity</h2>
        <Table
          rows={data?.platforms}
          cols={["source", "model_calls", "tool_calls"]}
        />
      </section>
      {/* Table breaking down call count, token volume, and estimated cost grouped by AI model */}
      <section className="panel">
        <h2>Model usage</h2>
        <Table
          rows={data?.models}
          cols={["model", "calls", "tokens", "estimated_cost"]}
        />
      </section>
      {/* Collapsible methodology & disclaimer footer explaining carbon/currency estimation limits */}
      <section className="panel bento-method">
        <details>
          {/* Toggle label for the methodology disclosure */}
          <summary>About estimates</summary>
          {/* Carbon estimation basis text supplied by the backend plus note about historical receipts */}
          <p>
            {s.carbon_basis} Older receipts may retain previous estimation
            methods.
          </p>
          {/* When currency is INR, show the USD-to-INR exchange rate and date if available; always remind user this is not a provider invoice */}
          <small>
            {currency === "INR"
              ? s.fx
                ? `Exchange rate: ₹${s.fx.rate}/USD · ${s.fx.date}`
                : "Exchange rate unavailable. "
              : ""}{" "}
            Usage cost is not a provider invoice.
          </small>
        </details>
      </section>
    </div>
  );
}
