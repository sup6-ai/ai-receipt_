import React from "react";
import { usageHeadline } from "../insights";
import { formatNumber as num } from "../api";
import { Table, Empty, MetricGrid } from "../components/Dashboard";
import { BudgetGauge, UsageTrend, NavIcon } from "../components/LiveViews";
import {
  OverviewVisuals,
  CarbonCard,
  SavingsCard,
  CardHeading,
  CardWave,
} from "../components/OverviewVisuals";
import { formatMoney as money } from "../currency";

function RecentActivity({ data, onViewReceipts }) {
  const rows = (data?.events || [])
    .filter((r) => r.kind === "inference")
    .slice(0, 15);
  return (
    <section className="panel bento-recent">
      <div className="bento-recent-heading">
        <CardHeading
          icon="activity"
          title="Latest itemised receipt"
        />
        <button type="button" className="secondary" disabled={!rows.length} onClick={() => onViewReceipts(rows[0]?.id)}>
          View receipt →
        </button>
      </div>
      {rows.length ? (
        <div className="receipt-feed">
          {rows.slice(0, 1).map((r, i) => {
            const count =
              Number.isFinite(r.input_tokens) &&
              Number.isFinite(r.output_tokens)
                ? r.input_tokens + r.output_tokens
                : null;
            return (
              <div className="receipt-feed-row" key={r.id || i}>
                <span className="receipt-feed-icon">
                  <NavIcon id="receipts" />
                </span>
                <div className="receipt-feed-model">
                  <b>{r.model || "Unknown model"}</b>
                  <small>{r.member || "Inference"} · In {num(r.input_tokens)} / Out {num(r.output_tokens)}</small>
                </div>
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
                <span className="receipt-feed-source">
                  {r.source || "Unknown source"}
                </span>
                <span className="receipt-feed-tokens">
                  {count == null ? "—" : num(count)}
                  <small>tokens</small>
                </span>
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
        <Empty message="No recorded inference yet." />
      )}
      {rows.length > 0 && (
        <details className="receipt-feed-details">
          <summary>Detailed activity</summary>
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
export default function Overview({ data, filter, onViewReceipts }) {
  const s = data?.summary || {},
    currency = s.currency;
  return (
    <div className="bento-overview">
      <section className="panel usage-headline"><strong>{data ? usageHeadline(data) : "Loading usage…"}</strong></section>
      <div className="bento-top">
        <BudgetGauge summary={s} />
        <section className="panel bento-cost">
          <CardWave kind="cost" />
          <CardHeading
            icon="cost"
            title="Estimated Cost"
            subtitle="Current month"
          />
          <div className="hero-value">{money(s.estimated_cost, currency)}</div>
          <small>
            {num(s.priced_calls)} / {num(s.calls)} calls priced
          </small>
          {s.pricing_complete === false && <small>Partial · pricing or tokens missing</small>}
        </section>
        <CarbonCard data={data} />
      </div>
      <div className="bento-middle">
        <SavingsCard data={data} />
        <UsageTrend filter={filter} overview summary={s} />
      </div>
      <RecentActivity data={data} onViewReceipts={onViewReceipts} />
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
      <OverviewVisuals data={data} />
      <div className="bento-details" style={{gridTemplateColumns:"minmax(0,1fr)"}}>
        <section className="panel">
          <h2>Spending forecast</h2>
          <div className="budget">
            {s.budget_configured && (
              <div>
                <small>Configured budget</small>
                <h3>{money(s.display_budget, currency)}</h3>
              </div>
            )}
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
          <small>
            {s.forecast_status === "partial"
              ? "Partial forecast · known priced calls only."
              : "Month-end estimate."}
          </small>
        </section>
      </div>
      <section className="panel">
        <h2>Platform activity</h2>
        <Table
          rows={data?.platforms}
          cols={["source", "model_calls", "tool_calls"]}
        />
      </section>
      <section className="panel">
        <h2>Model usage</h2>
        <Table
          rows={data?.models}
          cols={["model", "calls", "tokens", "estimated_cost"]}
        />
      </section>
      <section className="panel bento-method">
        <details>
          <summary>About estimates</summary>
          <p>
            {s.carbon_basis} Older receipts may retain previous estimation
            methods.
          </p>
          <small>
            {currency === "INR"
              ? s.fx
                ? `Exchange rate: ₹${s.fx.rate}/USD · ${s.fx.date}`
                : "Exchange rate unavailable. "
              : ""}{" "}
            Usage cost is not a provider invoice. Older records may use current
            public reference rates where historical rates are unavailable.
            Where cache usage counts are missing, the estimate uses a
            conservative upper rate.
          </small>
        </details>
      </section>
    </div>
  );
}
