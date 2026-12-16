import React from 'react';
import { formatNumber, formatUsd } from '../api';
import { formatMoney } from '../currency';
import { CardWave } from './OverviewVisuals';

function formatCarbon(grams) {
  if (grams == null) return '—';
  if (grams === 0) return '0 g';
  if (grams < 0.01) return `${Number((grams * 1000).toPrecision(3))} mg`;
  return `${Number(grams.toPrecision(4))} g`;
}

export default function Dashboard({ data }) {
  const summary = data?.summary || {};

  const items = [
    ['AI agent tool calls', formatNumber(summary.telemetry_tool_calls), 'Reported agent tool actions'],
    ['Model calls', formatNumber(summary.calls), 'Reported inference / usage records'],
    ['Reported tokens', formatNumber(summary.tokens), `${formatNumber(summary.token_coverage)} calls with complete counts`],
    ['total bill', formatUsd(summary.estimated_usd), `${formatNumber(summary.priced_calls)} / ${formatNumber(summary.calls)} priced calls`],
    ['CO₂e estimate', summary.co2_kg == null ? '—' : `${formatCarbon(summary.co2_kg * 1000)}`, `${formatNumber(summary.carbon_coverage)} / ${formatNumber(summary.calls)} calls estimated`],
    ['Cache reuses', formatNumber(summary.cache_reuses), 'Unverified reuse events'],
    ['Loop warnings', formatNumber(summary.loop_warnings), 'Repeated operations, not proof of waste'],
  ];

  return (
    <>
      <MetricGrid items={items} />

      <section className="panel">
        <h2>Budget outlook</h2>
        <p>
          Configured monthly consumption budget, not an invoice or fixed subscription charge.
          Forecast is a daily run-rate estimate and requires full pricing coverage.
        </p>
        <div className="budget">
          <div>
            <small>Budget</small>
            <h3>{formatUsd(summary.budget)}</h3>
          </div>
          <div>
            <small>Month-end forecast</small>
            <h3>{formatUsd(summary.forecast)}</h3>
          </div>
          <div>
            <small>Estimated energy</small>
            <h3>{summary.energy_kwh == null ? '—' : `${formatNumber(summary.energy_kwh)} kWh`}</h3>
          </div>
        </div>
        {summary.budget != null && summary.forecast != null && (
          <div className={summary.forecast > summary.budget ? 'alert' : 'success'}>
            {summary.forecast > summary.budget
              ? `Forecast exceeds budget by ${formatUsd(summary.forecast - summary.budget)}`
              : 'Forecast within budget.'}
          </div>
        )}
      </section>

      <section className="panel">
        <h2>Activity by platform and source</h2>
        <Table rows={data?.platforms} cols={['source', 'model_calls', 'tool_calls']} />
      </section>
      <section className="panel">
        <h2>Model consumption</h2>
        <Table rows={data?.models} cols={['model', 'calls', 'tokens', 'estimated_usd', 'failed']} />
      </section>
    </>
  );
}

export function MetricGrid({ items }) {
  return (
    <div className="kpi-grid-6">
      {items.map(([title, value, note]) => (
        <article className="frost-card themed-metric" key={title}>
          <CardWave kind={/CO₂|carbon|emission/i.test(title)?'carbon':'cost'}/>
          <div className="kpi-label">{title}</div>
          <div className="kpi-value">{value}</div>
          <div className="kpi-sub">{note}</div>
        </article>
      ))}
    </div>
  );
}

export function Empty({ message }) {
  return (
    <div className="empty">
      {message || 'No live activity yet. Open Copilot Chat in VS Code in your current workspace and submit your own prompt.'}
    </div>
  );
}

export function Table({ rows, cols, emptyMessage }) {
  if (!rows?.length) return <Empty message={emptyMessage} />;

  return (
    <div className="tablewrap">
      <table>
        <thead>
          <tr>
            {cols.map((col) => (
              <th key={col}>{col.replaceAll('_', ' ')}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, index) => (
            <tr key={row.id || index}>
              {cols.map((col) => (
                <td key={col}>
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
                          ? (['energy_kwh','co2_g'].includes(col)?Number(row[col].toPrecision(6)).toLocaleString('en-IN',{maximumFractionDigits:12}):formatNumber(row[col]))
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
