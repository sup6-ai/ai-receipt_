import React, { useEffect, useState, useId, useRef } from "react";
import { api, formatNumber as num } from "../api";
import { Table, Empty, MetricGrid } from "./Dashboard";
import { receiptCSV, reportFields } from "../reporting";
import { LiquidMeter, CardHeading, CardWave } from "./OverviewVisuals";

const fmt = (v) =>
  v == null
    ? "Unknown"
    : Number(v.toPrecision(7)).toLocaleString("en-IN", {
        maximumFractionDigits: 12,
      });
import { formatMoney as cash } from "../currency";
const paths = {
  overview: "M3 10l9-7 9 7 M5 9v12h5v-7h4v7h5V9",
  analytics: "M3 3v18h18 M6 15l5-5 4 3 6-8",
  carbon: "M20 4C7 3 3 10 7 17c7 5 15-1 13-13Z M4 21l11-11",
  receipts: "M5 3h14v18l-3-2-4 2-4-2-3 2z M8 8h8 M8 12h8",
  optimisation: "M13 2 4 14h7l-1 8 10-12h-8z",
  organisation:
    "M3 21V7h9v14 M12 21V3h9v18 M1 21h22 M6 10h3 M6 14h3 M15 7h3 M15 11h3",
  activity: "M2 12h4l3-7 5 14 3-7h5",
  members:
    "M16 21v-3a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v3 M10 10a4 4 0 1 0 0-8 4 4 0 0 0 0 8 M20 21v-3a4 4 0 0 0-3-4",
  devices: "M3 3h18v13H3z M8 21h8 M12 16v5",
  configuration: "M4 6h16 M4 12h16 M4 18h16 M8 3v6 M16 9v6 M10 15v6",
};
export function NavIcon({ id }) {
  return (
    <svg
      className="nav-icon"
      width="19"
      height="19"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d={paths[id] || paths.overview} />
    </svg>
  );
}
function useReport(params, enabled = true, refresh = false) {
  const key = new URLSearchParams(params).toString();
  const [state, setState] = useState({
    key: "",
    data: null,
    error: "",
    loading: false,
  });
  const [version, setVersion] = useState(0);
  useEffect(() => {
    if (!enabled) return;
    let active = true;
    setState({ key, data: null, error: "", loading: true });
    async function load() {
      try {
        const data = await api("/api/carbon?" + key);
        if (active) setState({ key, data, error: "", loading: false });
      } catch (e) {
        if (active)
          setState({ key, data: null, error: e.message, loading: false });
      }
    }
    load();
    const timer = refresh ? setInterval(load, 15000) : null;
    return () => {
      active = false;
      if (timer) clearInterval(timer);
    };
  }, [key, enabled, version, refresh]);
  return {
    ...(enabled && state.key === key
      ? state
      : { data: null, error: "", loading: enabled }),
    reload: () => setVersion((v) => v + 1),
  };
}
export function BudgetGauge({ summary: s }) {
  const balance = s.usage_balance || {};
  const mode = balance.mode || (s.budget_configured ? 'budget' : 'usage_only');
  const budget = mode === 'budget';
  const allocation = mode === 'token_allocation';
  const usageOnly = !budget && !allocation;
  const percent = Object.hasOwn(balance,'remaining_percentage') ? balance.remaining_percentage : (budget && Number.isFinite(s.budget_percentage) ? Math.max(0, Math.min(100,100-s.budget_percentage)) : null);
  const partial = balance.partial ?? (budget && s.pricing_complete === false);
  const remaining = s.remaining_budget;
  return <section className="panel budget-hero bento-usage" title="Tracked organisation balance, not a provider quota">
    <CardWave kind="usage"/><CardHeading icon="usage" title="AI Usage" subtitle="Your AI resource usage this month"/>
    <div className="balance-card-body">
      <div className="balance-copy">
        {budget ? <>
          <div className="hero-value">{cash(remaining==null?null:Math.max(0,remaining),s.currency)}</div>
          <small>{partial?'Up to remaining':'Budget remaining'} · {cash(s.display_budget,s.currency)} budget</small>
          {remaining<0 && <small className="budget-warning">{cash(-remaining,s.currency)} {partial?'or more ':''}over budget</small>}
          {balance.tokens_remaining!=null && <small className="balance-line"><NavIcon id="analytics"/>Est. tokens left: {num(balance.tokens_remaining)}</small>}
        </> : allocation ? <>
          <small>{partial?'Tokens left (up to)':'Tokens remaining'}</small>
          <div className="hero-value">{balance.tokens_remaining==null?'Unavailable':num(balance.tokens_remaining)}</div>
          <small>Of {num(balance.token_limit)} allocated</small>
          {balance.over_limit && <small className="budget-warning">Allocation exceeded</small>}
        </> : <><div className="hero-value no-limit">{s.calls==null?'Loading…':s.calls&&!s.token_coverage&&!s.tokens?'Unavailable':num(s.tokens)}</div><small>Tokens used · no limit shown</small></>}
        {budget && partial && <small className="balance-line" title="Unpriced usage may reduce the balance further"><NavIcon id="receipts"/>{num(s.priced_calls)}/{num(s.calls)} priced · partial</small>}
        {allocation && partial && <small>Partial token reporting</small>}
        
        {!usageOnly&&<small>{s.calls&&!s.token_coverage&&!s.tokens?"Tokens unavailable":num(s.tokens)+" tokens used"}</small>}
{allocation&&s.budget_configured&&<small>Budget {cash(s.display_budget,s.currency)} · {s.pricing_complete?"":"up to "}{cash(remaining,s.currency)} left</small>}
{balance.renews_at && <small>Renews: {new Date(balance.renews_at).toLocaleDateString('en-IN',{day:'numeric',month:'short',timeZone:'UTC'})} (UTC)</small>}
      </div>
      <div className="budget-gauge"><LiquidMeter percent={percent} partial={partial} usageOnly={usageOnly}/></div>
    </div>
    
    
    
  </section>;
}
function Chart({ rows, fields }) {
  const plotRef = useRef(null);
  const [size, setSize] = useState({width:680,height:220});
  const hasData = Boolean(rows?.length && rows.some(r=>fields.some(f=>r[f.key]!=null)));
  useEffect(() => {
    const el = plotRef.current;
    if (!el) return;
    const measure = () => {
      const svg = el.querySelector('svg');
      if (!svg) return;
      const {width,height}=svg.getBoundingClientRect();
      if(width>0 && height>0) setSize(prev=>{
        const next={width:Math.round(width),height:Math.round(height)};
        return prev.width===next.width && prev.height===next.height ? prev : next;
      });
    };
    measure();
    if(typeof ResizeObserver==='undefined') {
      window.addEventListener('resize',measure);
      return ()=>window.removeEventListener('resize',measure);
    }
    const observer=new ResizeObserver(measure);
    observer.observe(el);
    return ()=>observer.disconnect();
  },[hasData]);
  if (!rows?.length || !rows.some((r) => fields.some((f) => r[f.key] != null)))
    return <Empty message="No reported values for this period." />;
  const w = Math.max(240,size.width),
    h = Math.max(150,size.height),
    left = 46,
    right = 16,
    top = 16,
    bottom = 35;
  const max = Math.max(
    1,
    ...rows.flatMap((r) => fields.map((f) => r[f.key] ?? 0)),
  );
  const first = Date.parse(rows[0].date),
    last = Date.parse(rows[rows.length - 1].date);
  const x = (i) =>
    left +
    (last === first
      ? (w - left - right) / 2
      : ((Date.parse(rows[i].date) - first) / (last - first)) *
        (w - left - right));
  const y = (v) => h - bottom - (v / max) * (h - top - bottom);
  return (
    <>
      <div className="live-chart" ref={plotRef}>
        <svg
          viewBox={`0 0 ${w} ${h}`}
          role="img"
          aria-label="Daily reported usage trend"
        >
          {[0, 0.25, 0.5, 0.75, 1].map((v) => (
            <g key={v}>
              <line
                x1={left}
                x2={w - right}
                y1={y(max * v)}
                y2={y(max * v)}
                stroke="var(--card-border)"
              />
              <text
                x={left - 7}
                y={y(max * v) + 4}
                textAnchor="end"
                fill="var(--text-secondary)"
                fontSize="10"
              >
                {Intl.NumberFormat("en", {
                  notation: "compact",
                  maximumFractionDigits: 2,
                }).format(max * v)}
              </text>
            </g>
          ))}
          {fields.map((f) => (
            <g key={f.key}>
              {rows.map((r, i) =>
                i > 0 && r[f.key] != null && rows[i - 1][f.key] != null ? (
                  <line
                    key={i}
                    x1={x(i - 1)}
                    y1={y(rows[i - 1][f.key])}
                    x2={x(i)}
                    y2={y(r[f.key])}
                    className="chart-series"
                    style={{color:f.color}}
                    stroke={f.color}
                    strokeWidth="2.5"
                    strokeLinecap="round"
                  />
                ) : null,
              )}
              {rows.map((r, i) =>
                r[f.key] != null ? (
                  <circle
                    key={i}
                    cx={x(i)}
                    cy={y(r[f.key])}
                    r="3"
                    fill={f.color}
                  >
                    <title>
                      {r.date}: {fmt(r[f.key])} {f.label}
                    </title>
                  </circle>
                ) : null,
              )}
            </g>
          ))}
          {rows.map((r, i) =>
            i === 0 ||
            i === rows.length - 1 ||
            i % Math.max(1, Math.ceil(rows.length / Math.max(2,Math.floor((w-left-right)/85)))) === 0 ? (
              <text
                key={i}
                x={x(i)}
                y={h - 9}
                textAnchor="middle"
                fontSize="10"
                fill="var(--text-secondary)"
              >
                {r.date.slice(5)}
              </text>
            ) : null,
          )}
        </svg>
      </div>
      <div className="chart-legend">
        {fields.map((f) => (
          <span key={f.key}>
            <i style={{ background: f.color }} />
            {f.label}
          </span>
        ))}
      </div>
    </>
  );
}
const tokenFields = [
  { key: "input_tokens", label: "Input tokens", color: "#609bff" },
  { key: "output_tokens", label: "Output tokens", color: "#26d0b5" },
];
// Overview bar chart uses the same real daily reporting endpoint as before.
function TokenTrendBars({ rows, mode }) {
  const plotRef = useRef(null);
  const [size, setSize] = useState({width:680,height:116});
  useEffect(() => {
    const el = plotRef.current;
    if (!el) return;
    const measure = () => {
      const {width, height} = el.getBoundingClientRect();
      if (width > 0 && height > 0) setSize({width:Math.round(width),height:Math.round(height)});
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, [rows]);
  const id='trend-'+useId().replace(/[^a-zA-Z0-9_-]/g,'');
  const values=(rows||[]).map(r=>{
    const input=Number.isFinite(r.input_tokens)?r.input_tokens:null;
    const output=Number.isFinite(r.output_tokens)?r.output_tokens:null;
    return {...r,value:mode==='input'?input:mode==='output'?output:input==null&&output==null?null:(input??0)+(output??0)};
  });
  if (!values.some(r=>r.value!=null)) return <Empty message="No reported tokens for this period."/>;
  const max=Math.max(1,...values.map(r=>r.value??0));
  const w=Math.max(220,size.width),h=Math.max(95,size.height),left=45,right=12,top=10,bottom=24,plot=h-top-bottom;
  const slot=(w-left-right)/values.length;
  const barWidth=Math.min(32,slot*.72);
  const compact=v=>Intl.NumberFormat('en',{notation:'compact',maximumFractionDigits:1}).format(v);
  return <div className="bento-trend-plot" ref={plotRef}><svg className="bento-trend-svg" viewBox={`0 0 ${w} ${h}`} role="img" aria-label={`Daily reported ${mode} tokens`}>
    <defs>{['blue','violet'].map(t=><linearGradient key={t} id={`${id}-${t}`} x1="0%" x2="0%" y1="0%" y2="100%"><stop offset="0%" stopColor={`var(--chart-${t}-top)`}/><stop offset="100%" stopColor={`var(--chart-${t}-bottom)`}/></linearGradient>)}</defs>
    {[0,.25,.5,.75,1].map(t=><g key={t}><line x1={left} x2={w-right} y1={top+plot*(1-t)} y2={top+plot*(1-t)} stroke="var(--card-border)"/><text x={left-6} y={top+plot*(1-t)+4} fill="var(--text-secondary)" textAnchor="end" fontSize="11">{compact(max*t)}</text></g>)}
    {values.map((r,i)=>{const x=left+slot*(i+.5);const bh=r.value==null?0:plot*r.value/max;return <g key={r.date||i}>{r.value!=null && <rect x={x-barWidth/2} y={top+plot-bh} width={barWidth} height={bh} rx="3" className="bento-chart-bar" fill={`url(#${id}-${i/Math.max(1,values.length-1)<.6?'blue':'violet'})`}><title>{r.date}: {num(r.value)} reported tokens</title></rect>}{(i===0||i===values.length-1||i%Math.max(1,Math.ceil(values.length/5))===0)&&<text x={x} y={h-5} textAnchor="middle" fill="var(--text-secondary)" fontSize="10">{r.date?.slice(5)}</text>}</g>})}
  </svg></div>;
}
export function UsageTrend({ filter, overview=false, summary }) {
  const { data, error, loading } = useReport({ period: 'monthly', ...filter }, true, true);
  const [mode,setMode]=useState('total');
  if (!overview) return <section className="panel"><h2>AI consumption trend</h2><p>Reported daily input and output tokens · UTC · current month</p>{error?<div className="alert">{error}</div>:loading?<p>Loading usage trend…</p>:<Chart rows={data?.trend} fields={tokenFields}/>}</section>;
  return <section className="panel bento-trend">
    <div className="bento-trend-header"><CardHeading icon="tokens" title="Token Consumption" subtitle="Reported daily usage · UTC"/><div className="bento-segments" role="group" aria-label="Token series">{['total','input','output'].map(t=><button key={t} type="button" aria-pressed={mode===t} className={mode===t?'selected':''} onClick={()=>setMode(t)}>{t[0].toUpperCase()+t.slice(1)}</button>)}</div></div>
    <div className="visual-value">{(()=>{const v=mode==='total'?summary?.tokens:data?.summary?.[mode+'_tokens'];return Number.isFinite(v)?Intl.NumberFormat('en',{notation:'compact',maximumFractionDigits:2}).format(v):'—'})()} <small>{mode} tokens reported</small></div>
    {error?<div className="alert">{error}</div>:loading?<p>Loading usage trend…</p>:<TokenTrendBars rows={data?.trend} mode={mode}/>}
  </section>;
}
function ModelBars({ rows }) {
  const max = Math.max(0, ...(rows || []).map((r) => r.estimated_cost ?? 0));
  return rows?.length ? (
    <div>
      {[...rows]
        .sort((a, b) => (b.estimated_cost ?? -1) - (a.estimated_cost ?? -1))
        .map((r, i) => (
          <div className="model-bar-row" key={i}>
            <div className="comparehead">
              <span>{r.model || "Unknown model"}</span>
              <b>{cash(r.estimated_cost, r.currency)}</b>
            </div>
            <div className="carbon-bar-track">
              <div
                className="cost-bar-fill"
                style={{
                  width: `${max && r.estimated_cost != null ? (r.estimated_cost / max) * 100 : 0}%`,
                }}
              />
            </div>
          </div>
        ))}
    </div>
  ) : (
    <Empty message="No model activity in this scope." />
  );
}
export function UsageAnalytics({ filter, data }) {
  const [period, setPeriod] = useState("monthly");
  const report = useReport({ period, ...filter }, true, true);
  const d = report.data,
    s = d?.summary || {};
  return (
    <>
      <section className="panel">
        <div className="comparehead">
          <div>
            <CardHeading icon="usage" title="Usage by period"/>
            <p>Complete inference aggregates, not just recent rows.</p>
          </div>
          <label>
            Reporting period
            <select value={period} onChange={(e) => setPeriod(e.target.value)}>
              <option value="daily">Last 24 hours</option>
              <option value="weekly">Last 7 days</option>
              <option value="monthly">Current month</option>
            </select>
          </label>
        </div>
        {report.error && <div className="alert">{report.error}</div>}
      </section>
      <MetricGrid
        items={[
          [
            "Reported input tokens",
            num(s.input_tokens),
            `${num(s.input_coverage)} calls with reported input`,
          ],
          [
            "Reported output tokens",
            num(s.output_tokens),
            `${num(s.output_coverage)} calls with reported output`,
          ],
          [
            "Estimated cost",
            cash(s.estimated_cost, s.currency),
            `${num(s.priced_calls)} priced calls`,
          ],
          [
            "Estimated CO₂e",
            s.co2_g == null ? "Unknown" : `${fmt(s.co2_g)} g`,
            `${num(s.carbon_coverage)} calls estimated`,
          ],
        ]}
      />
      <section className="panel">
        <CardHeading icon="tokens" title="Token consumption trend"/>
        <Chart rows={d?.trend} fields={tokenFields} />
      </section>
      <div className="analytics-columns">
        <section className="panel">
          <CardHeading icon="cost" title="Estimated cost by model"/>
          <ModelBars rows={d?.models} />
        </section>
        <section className="panel">
          <CardHeading icon="carbon" title="Carbon footprint trend (g CO₂e)"/>
          <Chart
            rows={d?.trend}
            fields={[
              { key: "co2_g", label: "Estimated grams CO₂e", color: "#26d0b5" },
            ]}
          />
        </section>
      </div>
      <section className="panel">
        <CardHeading icon="usage" title="Model details"/>
        <Table
          rows={d?.models}
          cols={[
            "model",
            "calls",
            "input_tokens",
            "output_tokens",
            "cached_tokens",
            "priced_calls",
            "estimated_cost",
            "co2_g",
          ]}
        />
      </section>
      <section className="panel">
        <CardHeading icon="activity" title="Current-month agent activity"/>
        <Table
          rows={data?.platforms}
          cols={["source", "model_calls", "tool_calls"]}
        />
      </section>
    </>
  );
}
export function TeamActivity({ data }) {
  return (
    <>
      <MetricGrid
        items={[
          [
            "Members with recorded inference",
            data
              ? new Set((data.groups || []).map((g) => g.user_id)).size
              : "—",
            "Current scoped month",
          ],
          [
            "Model calls",
            num(data?.summary?.calls),
            "Reported inference calls",
          ],
          [
            "Reported tokens",
            num(data?.summary?.tokens),
            "Available input and output",
          ],
          [
            "Estimated CO₂e",
            data?.summary?.co2_g == null
              ? "Unknown"
              : `${fmt(data.summary.co2_g)} g`,
            "Available environmental estimates",
          ],
        ]}
      />
      <section className="panel">
        <CardHeading icon="usage" title="Member consumption"/>
        <Table
          rows={data?.groups}
          cols={[
            "dept",
            "team",
            "member",
            "calls",
            "tokens",
            "estimated_cost",
            "co2_g",
          ]}
        />
      </section>
      <section className="panel">
        <CardHeading icon="activity" title="Recent inference activity"/>
        <p>
          Latest captured inference records in this scope (up to 200 recent
          events).
        </p>
        <Table
          rows={(data?.events || []).filter((r) => r.kind === "inference")}
          cols={[
            "at",
            "member",
            "dept",
            "team",
            "source",
            "model",
            "input_tokens",
            "output_tokens",
            "estimated_cost",
            "co2_g",
          ]}
        />
      </section>
    </>
  );
}
function download(name, content) {
  const url = URL.createObjectURL(
    new Blob([content], { type: "text/csv;charset=utf-8" }),
  );
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
export function ScopeReceipt({ user }) {
  const wide = user.scope==="organisation";
  const [scope, setScope] = useState(wide ? "organisation" : "personal"),
    [dept, setDept] = useState(""),
    [period, setPeriod] = useState("monthly");
  const options = useReport({ period }, wide && scope === "department");
  const ready = scope !== "department" || !!dept;
  const report = useReport(
    {
      period,
      ...(scope === "department" ? { dept } : {}),
      ...(scope === "personal" ? { member: user.id } : {}),
    },
    ready,
  );
  const d = report.data,
    s = d?.summary;
  const name =
    scope === "organisation"
      ? user.organisation
      : scope === "department"
        ? dept
        : scope==="group" ? user[user.scope] : user.name;
  const safeName = String(name || "receipt").replace(/[^a-z0-9_-]/gi, "-");
  return (
    <section className="panel scoped-receipt">
      <div className="comparehead">
        <div>
          <div className="section-kicker">PERIOD REPORTS</div>
          <CardHeading icon="cost" title="Generate receipt"/>
          <p>
            Complete scoped inference totals. This report uses its own scope and
            period, independent of recent activity filters. These are estimated
            usage receipts, not provider invoices.
          </p>
        </div>
        <NavIcon id="receipts" />
      </div>
      <div className="scope-cards">
        {(wide
          ? [
              ["organisation", "Whole organisation", "All departments"],["personal","Your receipt","Your usage"],
              ["department", "By department", "Select one department"],
            ]
          : [...(["department","team"].includes(user.scope)?[["group","Your "+user.scope,user[user.scope]]]:[]),["personal", "Your receipt", "Your authorised usage"]]
        ).map(([id, title, desc]) => (
          <button
            type="button"
            key={id}
            className={`scope-card ${scope === id ? "selected" : ""}`}
            aria-pressed={scope === id}
            onClick={() => setScope(id)}
          >
            <NavIcon id={id === "organisation" ? "organisation" : "members"} />
            <span>
              <b>{title}</b>
              <small>{desc}</small>
            </span>
          </button>
        ))}
      </div>
      <div className="formrow report-controls">
        {scope === "department" && (
          <label>
            Receipt department
            <select value={dept} onChange={(e) => setDept(e.target.value)}>
              <option value="">Choose department</option>
              {(options.data?.department_options || []).map((v) => (
                <option key={v}>{v}</option>
              ))}
            </select>
          </label>
        )}
        <label>
          Receipt period
          <select value={period} onChange={(e) => setPeriod(e.target.value)}>
            <option value="monthly">Current month (UTC)</option>
            <option value="weekly">Last 7 days</option>
            <option value="daily">Last 24 hours</option>
          </select>
        </label>
        <button
          className="secondary"
          disabled={!ready || report.loading}
          onClick={report.reload}
        >
          Refresh report
        </button>
      </div>
      {options.error && scope === "department" && (
        <div className="alert">{options.error}</div>
      )}
      {report.error && <div className="alert">{report.error}</div>}
      {!ready ? (
        <p>Choose a department to generate its receipt.</p>
      ) : report.loading ? (
        <p>Generating report…</p>
      ) : (
        s && (
          <>
            <div className="report-print">
              <h3>
                {name} ·{" "}
                {scope === "department"
                  ? "Department"
                  : scope === "personal"
                    ? "Personal"
                    : scope==="group" ? user.scope : "Organisation"}{" "}
                receipt
              </h3>
              <small>
                {new Date(d.start).toLocaleString()} –{" "}
                {new Date(d.end).toLocaleString()} · period calculated in UTC
              </small>
              <div className="receipt-totals">
                {reportFields.map(([key, label, coverage]) => (
                  <div key={key}>
                    <small>{label}</small>
                    <b>
                      {key === "estimated_cost"
                        ? cash(s[key], s.currency)
                        : fmt(s[key])}
                    </b>
                    {coverage && (
                      <small>
                        {num(s[coverage])} / {num(s.calls)} calls covered
                      </small>
                    )}
                  </div>
                ))}
              </div>
              {scope === "organisation" && (
                <>
                  <h3>Department breakdown</h3>
                  <Table
                    rows={d.departments}
                    cols={[
                      "dept",
                      "calls",
                      "input_tokens",
                      "output_tokens",
                      "estimated_cost",
                      "co2_g",
                      "energy_kwh",
                    ]}
                  />
                </>
              )}
              <p className="report-note">
                {d.carbon_basis} Missing estimates are unknown, and available
                totals may be partial. Cached input is reported separately (not
                added to total tokens). Confirmed optimisation savings are not
                verified; see Optimisation for individual potential comparisons.
              </p>
              <p className="report-note">
                {`Receipt currency: ${d.currency}. `}
                {d.fx
                  ? `USD/INR reference: ${d.fx.rate} (${d.fx.date}).`
                  : "Exchange rate unavailable; converted amounts may be unknown."}
              </p>
            </div>
            <div className="formrow no-print">
              <button
                className="primary"
                onClick={() =>
                  download(
                    `ai-receipt-${safeName}-${period}.csv`,
                    receiptCSV(d, {
                      scope: scope==="group" ? user.scope : scope,
                      name,
                      organisation: user.organisation,
                    }),
                  )
                }
              >
                Download receipt CSV
              </button>
              <button className="secondary" onClick={() => window.print()}>
                Print / Save PDF
              </button>
            </div>
          </>
        )
      )}
    </section>
  );
}
