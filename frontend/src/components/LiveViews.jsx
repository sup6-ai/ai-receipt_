/**
 * LiveViews.jsx
 *
 * What this file does in our project:
 *   Provides the live, API-backed analytics, balance/budget, team activity,
 *   and printable/exportable receipt views rendered across the dashboard tabs.
 *
 * What it is responsible for:
 *   - Rendering reusable SVG navigation icons (`NavIcon`).
 *   - Fetching and auto-refreshing scoped `/api/carbon` report data (`useReport`).
 *   - Displaying monthly budget / token-allocation / usage-only balance (`BudgetGauge`).
 *   - Plotting SVG line and bar charts for token and CO2e trends (`Chart`, `TokenTrendBars`, `UsageTrend`).
 *   - Comparing per-model costs (`ModelBars`) and full period analytics (`UsageAnalytics`).
 *   - Summarizing department/team/member activity (`TeamActivity`).
 *   - Generating scoped, printable, and CSV-exportable usage receipts (`ScopeReceipt`).
 */

// Import React core and hooks for side effects, component state, unique SVG IDs, and DOM refs.
import React, { useEffect, useState, useId, useRef } from "react";
// Import the backend HTTP helper (`api`) and integer/number formatter (`num`) so views can load and format data consistently.
import { api, formatNumber as num } from "../api";
// Import shared UI primitives (`Table`, `Empty`, `MetricGrid`) to keep tables, empty states, and KPI grids uniform.
import { Table, Empty, MetricGrid } from "./Dashboard";
// Import CSV builder (`receiptCSV`) and canonical receipt field definitions (`reportFields`) for period receipts.
import { receiptCSV, reportFields } from "../reporting";
// Import decorative and gauge visual components used inside bento cards and balance panels.
import { LiquidMeter, CardHeading, CardWave } from "./OverviewVisuals";

// Create a short alias `fmt` for `formatQuantity` (valid here because ES module imports are hoisted) to format token/CO2e quantities concisely.
const fmt = formatQuantity;
// Import currency formatting (`cash`) and quantity formatting (`formatQuantity`) from our currency helper module.
import { formatMoney as cash, formatQuantity } from "../currency";

// Map navigation/section identifiers to SVG path `d` strings so all sidebar and card icons stay crisp and self-contained without external icon libraries.
const paths = {
  // House silhouette path for the Overview tab icon.
  overview: "M3 10l9-7 9 7 M5 9v12h5v-7h4v7h5V9",
  // Axes and upward trend line path for the Analytics tab icon.
  analytics: "M3 3v18h18 M6 15l5-5 4 3 6-8",
  // Leaf with stem path for the Carbon footprint icon.
  carbon: "M20 4C7 3 3 10 7 17c7 5 15-1 13-13Z M4 21l11-11",
  // Notched receipt sheet with horizontal text lines for the Receipts icon.
  receipts: "M5 3h14v18l-3-2-4 2-4-2-3 2z M8 8h8 M8 12h8",
  // Lightning bolt path representing energy/cost optimisation.
  optimisation: "M13 2 4 14h7l-1 8 10-12h-8z",
  // Twin office buildings path representing the Organisation view.
  organisation:
    "M3 21V7h9v14 M12 21V3h9v18 M1 21h22 M6 10h3 M6 14h3 M15 7h3 M15 11h3",
  // Pulse/heartbeat waveform path representing live Activity.
  activity: "M2 12h4l3-7 5 14 3-7h5",
  // Two-person silhouette path representing Members / Team views.
  members:
    "M16 21v-3a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v3 M10 10a4 4 0 1 0 0-8 4 4 0 0 0 0 8 M20 21v-3a4 4 0 0 0-3-4",
  // Desktop monitor path representing tracked Devices.
  devices: "M3 3h18v13H3z M8 21h8 M12 16v5",
  // Slider controls path representing Configuration settings.
  configuration: "M4 6h16 M4 12h16 M4 18h16 M8 3v6 M16 9v6 M10 15v6",
};

// Reusable icon component that renders a 19x19 stroke-based SVG icon for a given `id`, hiding it from screen readers with `aria-hidden="true"` since adjacent labels describe the item.
export function NavIcon({ id }) {
  // Return an inline SVG configured on a 24x24 grid using `currentColor` so it inherits button/text colors automatically.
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
      {/* Look up the SVG path string by `id`, falling back to `paths.overview` if an unknown id is passed. */}
      <path d={paths[id] || paths.overview} />
    </svg>
  );
}

// Custom React hook that fetches scoped `/api/carbon` report data, tracks loading/error state, optionally auto-refreshes every 15 seconds, and exposes a manual `reload` callback.
function useReport(params, enabled = true, refresh = false) {
  // Serialize query parameters into a stable URL query string used both for the API call and to detect stale responses.
  const key = new URLSearchParams(params).toString();
  // Store the fetched payload, error string, loading flag, and the query `key` they belong to.
  const [state, setState] = useState({
    key: "",
    data: null,
    error: "",
    loading: false,
  });
  // Counter incremented by `reload()` so callers can force a fresh fetch even when `params` have not changed.
  const [version, setVersion] = useState(0);
  // Effect that runs the API fetch (and optional polling timer) whenever the query key, enabled flag, manual reload version, or refresh flag changes.
  useEffect(() => {
    // Do not send a request until prerequisites are met (for example, before a department is chosen in ScopeReceipt).
    if (!enabled) return;
    // Track whether this effect invocation is still mounted/current so stale async responses do not overwrite newer state.
    let active = true;
    // Reset data/error and enter loading state for the current `key`.
    setState({ key, data: null, error: "", loading: true });
    // Inner async function to fetch the report from `/api/carbon`.
    async function load() {
      // Wrap the network call so backend/HTTP failures are captured cleanly in component state.
      try {
        // Fetch the report JSON for the serialized query parameters.
        const data = await api("/api/carbon?" + key);
        // Save the fetched data only if this effect run has not been superseded or unmounted.
        if (active) setState({ key, data, error: "", loading: false });
      } catch (e) {
        // On error, record the error message for display if this effect run is still active.
        if (active)
          setState({ key, data: null, error: e.message, loading: false });
      }
    }
    // Trigger the initial fetch right away.
    load();
    // If live auto-refresh is requested, poll `/api/carbon` every 15,000 ms (15 seconds); otherwise hold null.
    const timer = refresh ? setInterval(load, 15000) : null;
    // Return a cleanup function to cancel in-flight updates and clear the polling timer on unmount or dependency change.
    return () => {
      // Mark this effect run inactive so late responses are ignored.
      active = false;
      // Clear the polling interval if one was started.
      if (timer) clearInterval(timer);
    };
  }, [key, enabled, version, refresh]);
  // Return the state only when `enabled` is true and `state.key` matches the current `key` (preventing flicker of stale data), plus a `reload` helper.
  return {
    ...(enabled && state.key === key
      ? state
      : { data: null, error: "", loading: enabled }),
    reload: () => setVersion((v) => v + 1),
  };
}
// Component that displays the current month's usage balance card in one of three modes:
// monetary budget remaining, allocated token balance, or untracked/usage-only token counter.
export function BudgetGauge({ summary: s }) {
  // Read optional structured balance metadata returned by the backend summary; default to an empty object so property checks stay safe.
  const balance = s.usage_balance || {};
  // Determine which display mode to use: explicit backend `mode`, or fall back to 'budget' vs 'usage_only' based on whether a budget is configured.
  const mode = balance.mode || (s.budget_configured ? 'budget' : 'usage_only');
  // True when tracking against a currency spending limit.
  const budget = mode === 'budget';
  // True when tracking against a fixed token quota instead of currency.
  const allocation = mode === 'token_allocation';
  // True when neither a currency budget nor a token allocation is configured.
  const usageOnly = !budget && !allocation;
  // Compute the remaining percentage (0–100) for the liquid gauge: prefer backend `remaining_percentage`, otherwise invert spent `budget_percentage` clamped to [0, 100].
  const percent = Object.hasOwn(balance,'remaining_percentage') ? balance.remaining_percentage : (budget && Number.isFinite(s.budget_percentage) ? Math.max(0, Math.min(100,100-s.budget_percentage)) : null);
  // Flag whether the balance is partial (for instance, when some inference calls lack model pricing data).
  const partial = balance.partial ?? (budget && s.pricing_complete === false);
  // Read the raw remaining currency budget amount from the summary.
  const remaining = s.remaining_budget;
  // Render the balance hero panel with decorative wave, mode-specific copy on the left, and the liquid fill gauge on the right.
  return <section className="panel budget-hero bento-usage" title="Tracked monthly balance, not a provider quota">
    {/* Decorative background wave animation matching the usage card theme. */}
    <CardWave kind="usage"/>
    {/* Card header showing a mode-appropriate title ("Budget left", "Tokens left", or "AI usage") and scope/month subtitle. */}
    <CardHeading icon="usage" title={budget ? "Budget left" : allocation ? "Tokens left" : "AI usage"} subtitle={s.budget_scope ? `${s.budget_scope} · Current month` : "Current month"}/>
    {/* Flex body container holding the textual balance summary beside the visual liquid gauge. */}
    <div className="balance-card-body">
      {/* Left column containing primary balance figure, limit context, warnings, and renewal info. */}
      <div className="balance-copy">
        {/* Branch between currency budget mode, token allocation mode, and usage-only mode. */}
        {budget ? <>
          {/* Show remaining currency balance clamped at 0 so negative overspend does not appear as a negative "left" figure. */}
          <div className="hero-value">{cash(remaining==null?null:Math.max(0,remaining),s.currency)}</div>
          {/* Label whether the remaining figure is an upper bound (partial pricing) and show the configured total budget. */}
          <small>{partial?'Up to remaining':'Budget remaining'} · {cash(s.display_budget,s.currency)} budget</small>
          {/* If spending has exceeded the budget (`remaining < 0`), display an explicit warning with the overspend amount. */}
          {remaining<0 && <small className="budget-warning">{cash(-remaining,s.currency)} {partial?'or more ':''}over budget</small>}
          {/* When the backend estimates remaining tokens from the budget, show that estimate alongside an analytics icon. */}
          {balance.tokens_remaining!=null && <small className="balance-line"><NavIcon id="analytics"/>Est. tokens left: {num(balance.tokens_remaining)}</small>}
        </> : allocation ? <>
          {/* Label indicating whether the remaining token count is exact or an upper bound. */}
          <small>{partial?'Tokens left (up to)':'Tokens remaining'}</small>
          {/* Display remaining allocated tokens or "Unavailable" when the count cannot be computed. */}
          <div className="hero-value">{balance.tokens_remaining==null?'Unavailable':num(balance.tokens_remaining)}</div>
          {/* Show the total monthly token allocation for reference. */}
          <small>Of {num(balance.token_limit)} allocated</small>
          {/* Warn the user if token consumption has exceeded the configured allocation. */}
          {balance.over_limit && <small className="budget-warning">Allocation exceeded</small>}
        </> : <>
          {/* In usage-only mode, show loading state, unavailable state (if calls exist without token data), or total tokens consumed. */}
          <div className="hero-value no-limit">{s.calls==null?'Loading…':s.calls&&!s.token_coverage&&!s.tokens?'Unavailable':num(s.tokens)}</div>
          {/* Clarify that tokens are tracked without a configured cap. */}
          <small>Tokens used · no limit shown</small>
        </>}
        {/* In budget mode with incomplete pricing, show how many calls were priced so the user knows the balance is partial. */}
        {budget && partial && <small className="balance-line" title="Unpriced usage may reduce the balance further"><NavIcon id="receipts"/>{num(s.priced_calls)}/{num(s.calls)} priced · partial</small>}
        {/* In token allocation mode with incomplete token reporting, display a partial-reporting note. */}
        {allocation && partial && <small>Partial token reporting</small>}
        
        {/* Whenever a limit exists (not usage-only), show total tokens used or note if token reporting is unavailable. */}
        {!usageOnly&&<small>{s.calls&&!s.token_coverage&&!s.tokens?"Tokens unavailable":num(s.tokens)+" tokens used"}</small>}
        {/* In token-allocation mode, if a currency budget is also configured, display that secondary currency budget status. */}
        {allocation&&s.budget_configured&&<small>Budget {cash(s.display_budget,s.currency)} · {s.pricing_complete?"":"up to "}{cash(remaining,s.currency)} left</small>}
        {/* If a renewal timestamp is provided, format and display the UTC renewal date in Indian short date style (day + short month). */}
        {balance.renews_at && <small>Renews: {new Date(balance.renews_at).toLocaleDateString('en-IN',{day:'numeric',month:'short',timeZone:'UTC'})} (UTC)</small>}
      </div>
      {/* Right column rendering the animated liquid-fill percentage meter. */}
      <div className="budget-gauge"><LiquidMeter percent={percent} partial={partial} usageOnly={usageOnly}/></div>
    </div>
    
    
    
  </section>;
}

// Reusable responsive SVG multi-series line chart component used for daily token and CO2e trends.
function Chart({ rows, fields }) {
  // Ref attached to the `.live-chart` wrapper so we can measure the SVG's actual rendered pixel size.
  const plotRef = useRef(null);
  // Track measured chart dimensions so the SVG `viewBox` adapts crisply without distorting text or strokes.
  const [size, setSize] = useState({width:680,height:220});
  // Determine whether at least one row contains a non-null value for any requested field so we only observe resizing when the chart renders.
  const hasData = Boolean(rows?.length && rows.some(r=>fields.some(f=>r[f.key]!=null)));
  // Measure the rendered SVG container on mount and whenever the container resizes.
  useEffect(() => {
    // Get the DOM container element from the ref.
    const el = plotRef.current;
    // Skip measurement if the chart is not currently mounted (for example, when showing the Empty state).
    if (!el) return;
    // Helper function that reads the SVG's bounding box and updates `size` only when rounded dimensions actually change.
    const measure = () => {
      // Find the child `<svg>` element inside the plot container.
      const svg = el.querySelector('svg');
      // Abort if the SVG is not in the DOM yet.
      if (!svg) return;
      // Read the rendered CSS width and height in pixels.
      const {width,height}=svg.getBoundingClientRect();
      // Ignore zero-sized hidden layouts and avoid redundant state updates if dimensions have not changed.
      if(width>0 && height>0) setSize(prev=>{
        // Round dimensions to whole pixels for clean SVG coordinate math.
        const next={width:Math.round(width),height:Math.round(height)};
        // Return the previous state object reference if unchanged to prevent unnecessary re-renders.
        return prev.width===next.width && prev.height===next.height ? prev : next;
      });
    };
    // Perform an initial measurement right after mount/data arrival.
    measure();
    // Fall back to `window` resize events in older environments without `ResizeObserver`.
    if(typeof ResizeObserver==='undefined') {
      // Listen for viewport resize events.
      window.addEventListener('resize',measure);
      // Remove the window resize listener on cleanup.
      return ()=>window.removeEventListener('resize',measure);
    }
    // Use `ResizeObserver` to detect container width changes (such as sidebar toggles or responsive grid shifts).
    const observer=new ResizeObserver(measure);
    // Start observing the chart wrapper element.
    observer.observe(el);
    // Disconnect the observer when the component unmounts or `hasData` flips.
    return ()=>observer.disconnect();
  },[hasData]);
  // If there are no rows or every requested series value is null/undefined, render the standard empty state instead of an empty axis box.
  if (!rows?.length || !rows.some((r) => fields.some((f) => r[f.key] != null)))
    return <Empty message="No reported values for this period." />;
  // Compute safe minimum SVG dimensions (`w`, `h`) and inner padding (`left`, `right`, `top`, `bottom`) for axis labels.
  const w = Math.max(240,size.width),
    h = Math.max(150,size.height),
    left = 46,
    right = 16,
    top = 16,
    bottom = 35;
  // Find the maximum value across all rows and fields (with a floor of 1 to avoid division by zero when all values are 0).
  const max = Math.max(
    1,
    ...rows.flatMap((r) => fields.map((f) => r[f.key] ?? 0)),
  );
  // Parse the first and last row timestamps so points are positioned proportionally along the time axis.
  const first = Date.parse(rows[0].date),
    last = Date.parse(rows[rows.length - 1].date);
  // Map row index `i` to horizontal SVG x-coordinate; center horizontally when all data falls on a single date (`last === first`).
  const x = (i) =>
    left +
    (last === first
      ? (w - left - right) / 2
      : ((Date.parse(rows[i].date) - first) / (last - first)) *
        (w - left - right));
  // Map numeric value `v` to vertical SVG y-coordinate (inverted because SVG y=0 is at the top).
  const y = (v) => h - bottom - (v / max) * (h - top - bottom);
  // Render the SVG plot and its color legend below.
  return (
    <>
      {/* Scrollable/responsive wrapper holding the SVG trend chart. */}
      <div className="live-chart" ref={plotRef}>
        {/* Accessible SVG canvas using the measured `viewBox` dimensions. */}
        <svg
          viewBox={`0 0 ${w} ${h}`}
          role="img"
          aria-label="Daily reported usage trend"
        >
          {/* Draw 5 horizontal gridlines and compact Y-axis tick labels at 0%, 25%, 50%, 75%, and 100% of `max`. */}
          {[0, 0.25, 0.5, 0.75, 1].map((v) => (
            // Group each gridline with its matching right-aligned Y-axis label.
            <g key={v}>
              {/* Horizontal gridline spanning the plot area. */}
              <line
                x1={left}
                x2={w - right}
                y1={y(max * v)}
                y2={y(max * v)}
                stroke="var(--card-border)"
              />
              {/* Compact-formatted Y-axis tick label positioned just to the left of the plot area. */}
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
          {/* Render a connecting polyline (segment by segment) and data point circles for each series in `fields`. */}
          {fields.map((f) => (
            // SVG group containing one data series' segments and point markers.
            <g key={f.key}>
              {/* Connect consecutive non-null points with line segments so gaps in reporting remain visible instead of interpolating across missing days. */}
              {rows.map((r, i) =>
                i > 0 && r[f.key] != null && rows[i - 1][f.key] != null ? (
                  // Line segment from the previous day's point to the current day's point.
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
              {/* Plot a circular marker at every non-null data point with a native SVG `<title>` tooltip on hover. */}
              {rows.map((r, i) =>
                r[f.key] != null ? (
                  // Data point circle positioned at (x(i), y(value)).
                  <circle
                    key={i}
                    cx={x(i)}
                    cy={y(r[f.key])}
                    r="3"
                    fill={f.color}
                  >
                    {/* Browser tooltip showing exact date, formatted value, and series label. */}
                    <title>
                      {r.date}: {fmt(r[f.key])} {f.label}
                    </title>
                  </circle>
                ) : null,
              )}
            </g>
          ))}
          {/* Render evenly thinned X-axis date labels (MM-DD via `slice(5)`), always including the first and last dates without overlapping. */}
          {rows.map((r, i) =>
            i === 0 ||
            i === rows.length - 1 ||
            i % Math.max(1, Math.ceil(rows.length / Math.max(2,Math.floor((w-left-right)/85)))) === 0 ? (
              // Centered X-axis date tick label near the bottom of the SVG.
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
      {/* Color swatch legend below the chart identifying each plotted series. */}
      <div className="chart-legend">
        {/* Map each field descriptor into a color dot + label item. */}
        {fields.map((f) => (
          // Legend entry for one series.
          <span key={f.key}>
            {/* Colored swatch matching the series stroke color. */}
            <i style={{ background: f.color }} />
            {f.label}
          </span>
        ))}
      </div>
    </>
  );
}
// Series configuration passed to `Chart` when plotting daily input vs. output token consumption.
const tokenFields = [
  // Blue series for prompt/input tokens.
  { key: "input_tokens", label: "Input tokens", color: "#609bff" },
  // Teal series for completion/output tokens.
  { key: "output_tokens", label: "Output tokens", color: "#26d0b5" },
];
// Overview bar chart uses the same real daily reporting endpoint as before.
// Compact SVG bar chart component rendered inside the Overview bento card for daily token totals, input tokens, or output tokens.
function TokenTrendBars({ rows, mode }) {
  // Ref attached to the `.bento-trend-plot` container so we can measure available width/height for the SVG.
  const plotRef = useRef(null);
  // Store the current measured pixel dimensions of the bar plot container.
  const [size, setSize] = useState({width:680,height:116});
  // Observe container resizes whenever `rows` updates so bar widths and label spacing stay proportional.
  useEffect(() => {
    // Get the DOM container element.
    const el = plotRef.current;
    // Skip observation if the element is not mounted.
    if (!el) return;
    // Helper that reads the container's bounding box and updates `size` when positive dimensions are available.
    const measure = () => {
      // Read rendered width and height from the DOM.
      const {width, height} = el.getBoundingClientRect();
      // Only update state when the container is visible (non-zero dimensions).
      if (width > 0 && height > 0) setSize({width:Math.round(width),height:Math.round(height)});
    };
    // Run an initial measurement immediately.
    measure();
    // Watch the container with `ResizeObserver` so responsive layout changes resize the SVG automatically.
    const observer = new ResizeObserver(measure);
    // Attach the observer to the plot container.
    observer.observe(el);
    // Clean up the observer when `rows` changes or the component unmounts.
    return () => observer.disconnect();
  }, [rows]);
  // Generate a DOM-safe unique ID prefix for SVG `<linearGradient>` definitions so multiple charts on the page never collide.
  const id='trend-'+useId().replace(/[^a-zA-Z0-9_-]/g,'');
  // Normalize each daily row into a single plotted `value` based on the active `mode` ('input', 'output', or combined 'total').
  const values=(rows||[]).map(r=>{
    // Extract finite input token count or null when missing.
    const input=Number.isFinite(r.input_tokens)?r.input_tokens:null;
    // Extract finite output token count or null when missing.
    const output=Number.isFinite(r.output_tokens)?r.output_tokens:null;
    // Return the row augmented with the selected series value (preserving null when both input and output are missing in 'total' mode).
    return {...r,value:mode==='input'?input:mode==='output'?output:input==null&&output==null?null:(input??0)+(output??0)};
  });
  // Render the empty placeholder if no day has a reported token count for the selected mode.
  if (!values.some(r=>r.value!=null)) return <Empty message="No reported tokens for this period."/>;
  // Compute Y-axis ceiling (minimum 1 to prevent division by zero).
  const max=Math.max(1,...values.map(r=>r.value??0));
  // Derive safe SVG dimensions and inner plot margins for Y-axis ticks (left) and date labels (bottom).
  const w=Math.max(220,size.width),h=Math.max(95,size.height),left=45,right=12,top=10,bottom=24,plot=h-top-bottom;
  // Calculate horizontal width allocated to each day slot.
  const slot=(w-left-right)/values.length;
  // Cap individual bar width at 32px or 72% of its slot so bars look balanced on both sparse and dense ranges.
  const barWidth=Math.min(32,slot*.72);
  // Compact formatter (e.g. 1.2K, 3.4M) for Y-axis tick labels.
  const compact=v=>Intl.NumberFormat('en',{notation:'compact',maximumFractionDigits:1}).format(v);
  // Render the responsive SVG bar chart with gradient fills, gridlines, bars, and thinned X-axis date ticks.
  return <div className="bento-trend-plot" ref={plotRef}><svg className="bento-trend-svg" viewBox={`0 0 ${w} ${h}`} role="img" aria-label={`Daily reported ${mode} tokens`}>
    {/* Define vertical blue and violet gradients for the bar fills using CSS theme variables. */}
    <defs>{['blue','violet'].map(t=><linearGradient key={t} id={`${id}-${t}`} x1="0%" x2="0%" y1="0%" y2="100%"><stop offset="0%" stopColor={`var(--chart-${t}-top)`}/><stop offset="100%" stopColor={`var(--chart-${t}-bottom)`}/></linearGradient>)}</defs>
    {/* Draw 5 horizontal reference lines and compact Y-axis labels from 0% to 100% of `max`. */}
    {[0,.25,.5,.75,1].map(t=><g key={t}><line x1={left} x2={w-right} y1={top+plot*(1-t)} y2={top+plot*(1-t)} stroke="var(--card-border)"/><text x={left-6} y={top+plot*(1-t)+4} fill="var(--text-secondary)" textAnchor="end" fontSize="11">{compact(max*t)}</text></g>)}
    {/* Render each day's bar (colored blue for the first 60% of the range and violet for recent days) plus sparse X-axis date labels. */}
    {values.map((r,i)=>{
      // Center x-coordinate for day slot `i`.
      const x=left+slot*(i+.5);
      // Pixel height of the bar proportional to `max` (0 when value is null).
      const bh=r.value==null?0:plot*r.value/max;
      // Return a group containing the optional bar `<rect>` and optional bottom date `<text>`.
      return <g key={r.date||i}>{r.value!=null && <rect x={x-barWidth/2} y={top+plot-bh} width={barWidth} height={bh} rx="3" className="bento-chart-bar" fill={`url(#${id}-${i/Math.max(1,values.length-1)<.6?'blue':'violet'})`}><title>{r.date}: {num(r.value)} reported tokens</title></rect>}{(i===0||i===values.length-1||i%Math.max(1,Math.ceil(values.length/5))===0)&&<text x={x} y={h-5} textAnchor="middle" fill="var(--text-secondary)" fontSize="10">{r.date?.slice(5)}</text>}</g>;
    })}
  </svg></div>;
}

// Component displaying the monthly token consumption trend either as a full multi-series line chart or as the Overview bento bar card.
export function UsageTrend({ filter, overview=false, summary }) {
  // Fetch the current month's report matching `filter` and auto-refresh every 15 seconds.
  const { data, error, loading } = useReport({ period: 'monthly', ...filter }, true, true);
  // Track which token series ('total', 'input', or 'output') is selected in Overview bento mode.
  const [mode,setMode]=useState('total');
  // In standard (non-overview) view, render a full panel with the two-line `Chart` comparing input and output tokens.
  if (!overview) return <section className="panel">
    {/* Heading and subtitle clarifying UTC daily reporting for the current month. */}
    <h2>AI consumption trend</h2>
    <p>Reported daily input and output tokens · UTC · current month</p>
    {/* Show error alert, loading indicator, or the daily line chart once data arrives. */}
    {error?<div className="alert">{error}</div>:loading?<p>Loading usage trend…</p>:<Chart rows={data?.trend} fields={tokenFields}/>}
  </section>;
  // In Overview bento mode, render the compact card with a Total/Input/Output segmented toggle, headline figure, and `TokenTrendBars`.
  return <section className="panel bento-trend">
    {/* Header row with card title on the left and segmented series-switch buttons on the right. */}
    <div className="bento-trend-header">
      <CardHeading icon="tokens" title="Token Consumption" subtitle="Reported daily usage · UTC"/>
      {/* Accessible button group letting the user switch between Total, Input, and Output token bars. */}
      <div className="bento-segments" role="group" aria-label="Token series">{['total','input','output'].map(t=><button key={t} type="button" aria-pressed={mode===t} className={mode===t?'selected':''} onClick={()=>setMode(t)}>{t[0].toUpperCase()+t.slice(1)}</button>)}</div>
    </div>
    {/* Big compact headline count matching the active mode ('total' from `summary.tokens`, or input/output from `data.summary`). */}
    <div className="visual-value">{(()=>{
      // Pick the total tokens from the parent summary or the specific input/output subtotal from the monthly report.
      const v=mode==='total'?summary?.tokens:data?.summary?.[mode+'_tokens'];
      // Format finite numbers in compact notation (e.g. 1.25M), or fall back to an em dash while loading/unavailable.
      return Number.isFinite(v)?Intl.NumberFormat('en',{notation:'compact',maximumFractionDigits:2}).format(v):'—';
    })()} <small>{mode} tokens reported</small></div>
    {/* Show error alert, loading text, or the gradient bar chart for the selected token mode. */}
    {error?<div className="alert">{error}</div>:loading?<p>Loading usage trend…</p>:<TokenTrendBars rows={data?.trend} mode={mode}/>}
  </section>;
}

// Horizontal progress-bar breakdown comparing estimated cost across models, sorted highest-cost first.
function ModelBars({ rows }) {
  // Find the highest `estimated_cost` among rows so each bar's width scales relative to the top-spending model.
  const max = Math.max(0, ...(rows || []).map((r) => r.estimated_cost ?? 0));
  // Render sorted bar rows if model records exist; otherwise display the empty state message.
  return rows?.length ? (
    <div>
      {/* Clone and sort rows descending by `estimated_cost` (putting unpriced/null costs last) without mutating props. */}
      {[...rows]
        .sort((a, b) => (b.estimated_cost ?? -1) - (a.estimated_cost ?? -1))
        .map((r, i) => (
          // One horizontal comparison row showing model name, formatted cost, and proportional fill bar.
          <div className="model-bar-row" key={i}>
            {/* Top label row with model identifier on the left and formatted cost on the right. */}
            <div className="comparehead">
              <span>{r.model || "Unknown model"}</span>
              <b>{cash(r.estimated_cost, r.currency)}</b>
            </div>
            {/* Background bar track. */}
            <div className="carbon-bar-track">
              {/* Filled bar scaled to the ratio of this model's cost against `max` (0% if unpriced or max is 0). */}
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

// Full Analytics tab view showing period-selectable KPI totals, token/carbon trend charts, model cost bars, model breakdown table, and agent platform activity.
export function UsageAnalytics({ filter, data }) {
  // Store the selected reporting window ('daily', 'weekly', or 'monthly').
  const [period, setPeriod] = useState("monthly");
  // Fetch live auto-refreshing aggregates for the selected `period` and active `filter`.
  const report = useReport({ period, ...filter }, true, true);
  // Extract the report payload (`d`) and its summary object (`s`, defaulting to `{}` before load).
  const d = report.data,
    s = d?.summary || {};
  // Render the period selector header, KPI metric cards, charts, and breakdown tables.
  return (
    <>
      {/* Top control panel with section title, explanatory note, and reporting period dropdown. */}
      <section className="panel">
        <div className="comparehead">
          <div>
            <CardHeading icon="usage" title="Usage by period"/>
            <p>Complete inference aggregates, not just recent rows.</p>
          </div>
          {/* Controlled select input allowing the user to switch between 24-hour, 7-day, and current-month aggregations. */}
          <label>
            Reporting period
            <select value={period} onChange={(e) => setPeriod(e.target.value)}>
              <option value="daily">Last 24 hours</option>
              <option value="weekly">Last 7 days</option>
              <option value="monthly">Current month</option>
            </select>
          </label>
        </div>
        {/* Display an error banner if the analytics report request fails. */}
        {report.error && <div className="alert">{report.error}</div>}
      </section>
      {/* Four-card KPI summary grid for input tokens, output tokens, estimated cost, and estimated CO2e with call coverage subtitles. */}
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
      {/* Full-width daily input/output token line chart for the chosen period. */}
      <section className="panel">
        <CardHeading icon="tokens" title="Token consumption trend"/>
        <Chart rows={d?.trend} fields={tokenFields} />
      </section>
      {/* Two-column row comparing per-model cost bars on the left and daily CO2e emissions trend on the right. */}
      <div className="analytics-columns">
        {/* Per-model cost comparison panel. */}
        <section className="panel">
          <CardHeading icon="cost" title="Estimated cost by model"/>
          <ModelBars rows={d?.models} />
        </section>
        {/* Daily estimated CO2e grams line chart panel. */}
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
      {/* Detailed tabular breakdown of calls, tokens, cached tokens, priced calls, cost, and CO2e per model. */}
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
      {/* Table showing current-month model and tool call counts grouped by AI client/platform source. */}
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
// Team/Organisation activity view showing active member count, summary KPIs, per-member consumption, and recent inference events.
export function TeamActivity({ data }) {
  // Render top-level team KPIs followed by member-level totals and recent raw inference rows.
  return (
    <>
      {/* Four-card summary grid derived from the scoped dashboard payload passed from the parent view. */}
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
      {/* Table aggregating calls, tokens, cost, and CO2e per member across departments and teams. */}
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
      {/* Table of the latest captured inference events (filtering out non-inference tool events) in this scope. */}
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

// Client-side file download helper used to save generated receipt CSV strings directly from the browser without a server round-trip.
function download(name, content) {
  // Create a temporary object URL pointing to an in-memory UTF-8 CSV Blob.
  const url = URL.createObjectURL(
    new Blob([content], { type: "text/csv;charset=utf-8" }),
  );
  // Create a detached anchor element to trigger a file save dialog with the requested filename.
  const a = document.createElement("a");
  // Point the link at the temporary Blob URL.
  a.href = url;
  // Set the suggested download filename.
  a.download = name;
  // Programmatically click the anchor to initiate the download.
  a.click();
  // Release the Blob URL after 1 second so the browser has time to read it without leaking memory.
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

// Scoped period receipt generator allowing users (based on their role scope) to inspect, print/PDF, and export CSV usage receipts.
export function ScopeReceipt({ user }) {
  // Admins with organisation-wide scope can choose organisation, department, or personal receipts; narrower roles get group/personal options.
  const wide = user.scope==="organisation";
  // Track selected receipt scope, selected department (when `scope === "department"`), and reporting period ('monthly', 'weekly', or 'daily').
  const [scope, setScope] = useState(wide ? "organisation" : "personal"),
    [dept, setDept] = useState(""),
    [period, setPeriod] = useState("monthly");
  // When an org admin selects "By department", fetch the report endpoint for the period to populate the available department dropdown options.
  const options = useReport({ period }, wide && scope === "department");
  // Prevent fetching the receipt itself until a department has been selected when `scope === "department"`.
  const ready = scope !== "department" || !!dept;
  // Fetch the scoped receipt report using query parameters matching the chosen scope (`dept`, `member`, or org/group default).
  const report = useReport(
    {
      period,
      ...(scope === "department" ? { dept } : {}),
      ...(scope === "personal" ? { member: user.id } : {}),
    },
    ready,
  );
  // Extract the fetched receipt payload (`d`) and its summary totals (`s`).
  const d = report.data,
    s = d?.summary;
  // Resolve the human-readable entity name printed on the receipt header and inside the exported CSV.
  const name =
    scope === "organisation"
      ? user.organisation
      : scope === "department"
        ? dept
        : scope==="group" ? user[user.scope] : user.name;
  // Sanitize the entity name for use in the downloaded CSV filename by replacing unsafe characters with hyphens.
  const safeName = String(name || "receipt").replace(/[^a-z0-9_-]/gi, "-");
  // Render the receipt scope selector, filter controls, printable receipt body, and CSV/Print action buttons.
  return (
    <section className="panel scoped-receipt">
      {/* Header introducing the Period Reports feature and clarifying that totals are estimates, not provider invoices. */}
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
      {/* Clickable scope cards tailored to the user's authorisation level (`wide` org admins vs. department/team/personal users). */}
      <div className="scope-cards">
        {(wide
          ? [
              ["organisation", "Whole organisation", "All departments"],["personal","Your receipt","Your usage"],
              ["department", "By department", "Select one department"],
            ]
          : [...(["department","team"].includes(user.scope)?[["group","Your "+user.scope,user[user.scope]]]:[]),["personal", "Your receipt", "Your authorised usage"]]
        ).map(([id, title, desc]) => (
          // Accessible toggle button card for each available receipt scope.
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
      {/* Controls row for department selection (if applicable), UTC period selection, and manual refresh. */}
      <div className="formrow report-controls">
        {/* Show the department dropdown only when the "By department" scope card is active. */}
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
        {/* Period selector determining whether the receipt covers the current UTC month, last 7 days, or last 24 hours. */}
        <label>
          Receipt period
          <select value={period} onChange={(e) => setPeriod(e.target.value)}>
            <option value="monthly">Current month (UTC)</option>
            <option value="weekly">Last 7 days</option>
            <option value="daily">Last 24 hours</option>
          </select>
        </label>
        {/* Manual refresh button disabled until prerequisites are satisfied and no request is currently in flight. */}
        <button
          className="secondary"
          disabled={!ready || report.loading}
          onClick={report.reload}
        >
          Refresh report
        </button>
      </div>
      {/* Show department-options fetch errors only while department scope is active. */}
      {options.error && scope === "department" && (
        <div className="alert">{options.error}</div>
      )}
      {/* Show any API error from loading the receipt report itself. */}
      {report.error && <div className="alert">{report.error}</div>}
      {/* Prompt for department selection, show loading indicator, or render the completed printable receipt once summary `s` arrives. */}
      {!ready ? (
        <p>Choose a department to generate its receipt.</p>
      ) : report.loading ? (
        <p>Generating report…</p>
      ) : (
        s && (
          <>
            {/* Printable receipt section styled via `.report-print` for clean screen display and browser PDF/print output. */}
            <div className="report-print">
              {/* Receipt heading displaying the resolved entity name and scope type. */}
              <h3>
                {name} ·{" "}
                {scope === "department"
                  ? "Department"
                  : scope === "personal"
                    ? "Personal"
                    : scope==="group" ? user.scope : "Organisation"}{" "}
                receipt
              </h3>
              {/* Exact UTC-calculated start and end timestamps formatted in the user's locale. */}
              <small>
                {new Date(d.start).toLocaleString()} –{" "}
                {new Date(d.end).toLocaleString()} · period calculated in UTC
              </small>
              {/* Grid of canonical receipt summary metrics defined in `reportFields` with per-metric call coverage counts. */}
              <div className="receipt-totals">
                {reportFields.map(([key, label, coverage]) => (
                  // Individual metric cell formatting currency with `cash` and token/carbon/energy quantities with `fmt`.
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
              {/* Include a per-department breakdown table only on full organisation receipts. */}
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
              {/* Methodology footnote explaining carbon basis, partial estimates, separate cached token accounting, and optimisation disclaimer. */}
              <p className="report-note">
                {d.carbon_basis} Missing estimates are unknown, and available
                totals may be partial. Cached input is reported separately (not
                added to total tokens). Confirmed optimisation savings are not
                verified; see Optimisation for individual potential comparisons.
              </p>
              {/* Currency and USD/INR exchange-rate footnote documenting how converted monetary totals were calculated. */}
              <p className="report-note">
                {`Receipt currency: ${d.currency}. `}
                {d.fx
                  ? `USD/INR reference: ${d.fx.rate} (${d.fx.date}).`
                  : "Exchange rate unavailable; converted amounts may be unknown."}
              </p>
            </div>
            {/* Export and print action bar hidden during printing via `.no-print`. */}
            <div className="formrow no-print">
              {/* Generate the CSV string via `receiptCSV` and trigger a client-side file download. */}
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
              {/* Trigger the browser's native print / Save as PDF dialog. */}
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
