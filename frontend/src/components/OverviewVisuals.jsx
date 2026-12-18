/*
 * File: frontend/src/components/OverviewVisuals.jsx
 * Role in our project: Provides all custom SVG data visualisations and summary cards used on the Overview dashboard.
 * Responsibilities:
 *   1. Renders reusable card headers (`CardHeading`) and decorative light/dark theme wave backgrounds (`CardWave`).
 *   2. Renders the animated circular `LiquidMeter` gauge for remaining budget/quota percentage.
 *   3. Groups model metrics (`modelGroups`) into top-4 + "Other models" for `TokenBars` and `ModelRing`.
 *   4. Renders `CarbonCard` (estimated CO2e and energy), `SavingsCard` (verified vs. estimated optimisation savings),
 *      and `OverviewVisuals` (side-by-side token breakdown and model-consumption donut chart).
 */

// Import React and `useId` so each SVG generates unique gradient/clipPath IDs that never collide across cards.
import React, { useId } from 'react';
// Import `formatNumber` to render human-readable integers (tokens, call counts) with locale separators.
import { formatNumber } from '../api';
// Import currency and unit formatters so monetary savings and physical quantities (g, kWh) follow app conventions.
import { formatMoney, formatQuantity } from '../currency';

// Fixed 5-colour palette shared between TokenBars, ModelRing, and its legend (top 4 models + "Other models").
const COLORS = ['#6084df', '#9280d4', '#55a995', '#d2a45f', '#94a3b8'];
// Type guard checking whether a metric is a valid non-negative finite number (so null/NaN/-1 show "Unknown").
const known = v => typeof v === 'number' && Number.isFinite(v) && v >= 0;
// Format a known numeric metric for display, falling back to "Unknown" when data is missing or invalid.
const display = v => known(v) ? formatNumber(v) : 'Unknown';

// Only visual state is calculated here; the backend owns the balance.
// SVG path definitions for each bento card icon so CardHeading stays lightweight without an icon library dependency.
const cardPaths = {
  // Stacked layers icon representing general usage metrics.
  usage: 'M12 3 3 8l9 5 9-5-9-5Z M3 12l9 5 9-5 M3 16l9 5 9-5',
  // Wallet icon representing financial cost.
  cost: 'M20 8V6a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h15V8H5 M20 11h-5v5h5',
  // Leaf icon representing estimated carbon footprint.
  carbon: 'M20 4C7 3 3 10 7 17c7 5 15-1 13-13Z M4 21l11-11',
  // Sparkle/star icon representing optimisation savings.
  savings: 'M12 2l2.5 7.5L22 12l-7.5 2.5L12 22l-2.5-7.5L2 12l7.5-2.5Z',
  // Clock icon representing recent activity/timeline.
  activity: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18Z M12 7v5l4 2',
  // Bar-chart icon representing token distribution by model.
  tokens: 'M4 19V13 M9 19V8 M14 19V11 M19 19V4'
};
// Shared header row for bento cards, pairing an SVG icon badge with a title and optional subtitle.
export function CardHeading({ icon, title, subtitle }) {
  // Return the heading wrapper containing the decorative icon and text stack.
  return <div className="bento-heading">{/* Decorative icon container hidden from screen readers */}<span className="bento-icon" aria-hidden="true">{/* Inline SVG drawing the requested icon path (or default usage icon) */}<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round"><path d={cardPaths[icon] || cardPaths.usage}/></svg></span>{/* Title and optional muted subtitle */}<div><h2>{title}</h2>{subtitle && <small>{subtitle}</small>}</div></div>;
}

// Decorative SVG wave backdrop rendered behind bento cards, adapting its curve shape and theme gradients by `kind`.
export function CardWave({ kind='cost' }) {
  // Generate a DOM-safe unique ID prefix so light and dark mode `<linearGradient>` IDs never clash between cards.
  const id='wave-'+useId().replace(/[^a-zA-Z0-9_-]/g,'');
  // Choose the wider undulating wave curve for usage and carbon cards, and a rising corner curve for cost/savings.
  const wide=kind==='usage'||kind==='carbon';
  // Light-mode wave silhouette path string.
  const d=wide ? 'M0 82 C85 109 132 104 215 70 S340 48 440 72 S530 100 600 35 V125 H0Z' : 'M0 125 C260 125 350 128 420 74 S530 5 600 0 V125 H0Z';
  // Dark-mode glowing top edge curve tailored per card kind.
  const edge=kind==='carbon'?'M0 125 C140 125 235 125 320 78 S490 42 600 70':kind==='usage'?'M0 124 C170 125 220 125 295 121 S425 125 600 124':'M0 125 C260 125 355 131 430 78 S540 12 600 3';
  // Close the dark-mode edge path along the bottom of the SVG viewBox so it can be filled with a gradient.
  const area=edge+' V125 H0Z';
  // Return a non-interactive background SVG stretched to fill the card container.
  return <svg className={`card-wave wave-${kind}`} viewBox="0 0 600 125" preserveAspectRatio="none" aria-hidden="true">
    {/* Gradient definitions for both light-theme and night-theme wave layers */}
    <defs>
      {/* Light-mode diagonal gradient fading from top-left highlight to bottom-right */}
      <linearGradient id={id} x1="15%" y1="0%" x2="85%" y2="100%"><stop stopColor="var(--wave-hi)" stopOpacity=".85"/><stop offset="100%" stopColor="var(--wave-lo)" stopOpacity=".1"/></linearGradient>
      {/* Dark-mode vertical glow gradient used under the luminous wave edge */}
      <linearGradient id={`${id}-night`} x1="0%" y1="0%" x2="10%" y2="100%"><stop stopColor="var(--wave-hi)" stopOpacity=".76"/><stop offset="65%" stopColor="var(--wave-lo)" stopOpacity=".55"/><stop offset="100%" stopColor="var(--wave-lo)" stopOpacity=".05"/></linearGradient>
    </defs>
    {/* Light-theme wave layer (styled/toggled via CSS) with a secondary offset shadow wave */}
    <g className="wave-light"><path d={d} fill={`url(#${id})`} stroke="var(--wave-line)" strokeWidth="1.2"/><path d={d} transform="translate(0 21)" fill="var(--wave-lo)" opacity=".25" stroke="var(--wave-line)" strokeWidth=".7"/></g>
    {/* Dark-theme wave layer with soft bloom stroke and crisp outer edge line */}
    <g className="wave-dark"><path d={area} fill={`url(#${id}-night)`}/><path className="wave-soft" d={edge} stroke="var(--wave-hi)" fill="none" strokeWidth="17" opacity=".65"/><path className="wave-edge" d={edge} stroke="var(--wave-line)" strokeWidth="1.8" fill="none" opacity=".92"/></g>
  </svg>;
}

// Circular "liquid tank" gauge showing the remaining percentage of a budget/credit limit.
export function LiquidMeter({percent,partial=false,usageOnly=false}) {
  // Unique ID prefix for this meter's clipPath and 5 gradients so multiple meters can coexist on screen.
  const id='liquid-'+useId().replace(/[^a-zA-Z0-9_-]/g,'');
  // Gauge is only filled when `percent` is a valid non-negative number and the workspace isn't in usage-only mode.
  const available=known(percent)&&!usageOnly;
  // Clamp fill percentage at 100% so an over-100 value never overflows the SVG circle.
  const fill=available?Math.min(100,percent):0;
  // Compute vertical `translateY` offset inside the 180px coordinate box (circle spans y=18..162, height=144px).
  const level=162-144*fill/100;
  // Pick semantic colour tone based on remaining thresholds: critical (<=10%), warning (<=25%), or normal.
  const tone=!available?'neutral':fill<=10?'critical':fill<=25?'warning':'normal';
  // Choose human-readable status caption explaining what the percentage represents.
  const label=usageOnly?'No limit set':!available?'No balance data':partial?'At most left':'Remaining';
  // Format percentage to at most 1 decimal place, or show an em-dash when balance data is unavailable.
  const value=available?`${Number(fill.toFixed(1))}%`:'—';
  // Render accessible SVG gauge (`role="img"` + `aria-label`) with glass rim, clipped liquid waves, and center text.
  return <svg viewBox="9 9 162 162" role="img" aria-label={`${value}: ${label}`} className={`liquid-meter liquid-${tone}`}>
    {/* Clip path and lighting gradients simulating liquid inside a circular glass sphere */}
    <defs>
      {/* Circular mask matching the inner radius (r=72) so wave paths stay inside the gauge */}
      <clipPath id={`${id}-clip`}><circle cx="90" cy="90" r="72"/></clipPath>
      {/* Primary liquid body gradient controlled by theme CSS variables */}
      <linearGradient id={`${id}-water`} gradientUnits="userSpaceOnUse" x1="0" y1="0" x2="155" y2="80"><stop stopColor="var(--liquid-top)"/><stop offset="35%" stopColor="var(--liquid-mid)"/><stop offset="100%" stopColor="var(--liquid-bottom)"/></linearGradient>
      {/* Night-mode specular highlight gradient over the liquid surface */}
      <radialGradient id={`${id}-water-shine`} cx="20%" cy="0%" r="90%"><stop stopColor="#83e9ff" stopOpacity=".8"/><stop offset="34%" stopColor="#3d91ff" stopOpacity=".26"/><stop offset="75%" stopColor="#081858" stopOpacity=".1"/><stop offset="100%" stopColor="#080e33" stopOpacity=".4"/></radialGradient>
      {/* Radial highlight gradient for decorative night-mode bubbles */}
      <radialGradient id={`${id}-bubble`} cx="28%" cy="22%" r="75%"><stop stopColor="#b8eaff" stopOpacity=".7"/><stop offset="40%" stopColor="#68b1ff" stopOpacity=".12"/><stop offset="100%" stopColor="#8198ff" stopOpacity=".35"/></radialGradient>
      {/* Empty glass backdrop gradient visible above the liquid line */}
      <radialGradient id={`${id}-glass`} cx="42%" cy="28%" r="78%"><stop stopColor="var(--liquid-empty)"/><stop offset="100%" stopColor="var(--liquid-glass-edge)"/></radialGradient>
      {/* Metallic/glass outer bezel gradient */}
      <linearGradient id={`${id}-rim`} x1="0%" y1="0%" x2="90%" y2="100%"><stop stopColor="var(--liquid-rim)"/><stop offset="35%" stopColor="var(--liquid-rim-hi)"/><stop offset="72%" stopColor="var(--liquid-rim)"/><stop offset="100%" stopColor="var(--liquid-rim-hi)"/></linearGradient>
    </defs>
    {/* Subtle outer halo ring framing the gauge */}
    <circle cx="90" cy="90" r="77" fill="none" stroke="var(--liquid-rim)" opacity=".15" strokeWidth="5"/>
    {/* Inner glass sphere background */}
    <circle cx="90" cy="90" r="72" fill={`url(#${id}-glass)`}/>
    {/* Clipped liquid layer: solid fill at 100%, animated double wave when 0 < fill < 100 */}
    <g clipPath={`url(#${id}-clip)`}>
      {fill===100?<rect width="180" height="180" fill={`url(#${id}-water)`}/>:fill>0&&<g className="liquid-level" style={{transform:`translateY(${level}px)`}}>
        {/* Back wave layer offset in phase for depth */}
        <path className="liquid-wave liquid-wave-back" d="M0 0 Q20 -9 40 0 T80 0 T120 0 T160 0 T200 0 T240 0 T280 0 V180 H0Z" fill="var(--liquid-top)" opacity=".65"/>
        {/* Front liquid surface wave with rim highlight */}
        <path className="liquid-wave" d="M0 0 Q20 8 40 0 T80 0 T120 0 T160 0 T200 0 T240 0 T280 0 V180 H0Z" fill={`url(#${id}-water)`} stroke="var(--liquid-rim-hi)" strokeWidth=".85"/>
        {/* Night-mode extra shine overlay matching the front wave curve */}
        <path className="liquid-wave liquid-night-detail" d="M0 0 Q20 8 40 0 T80 0 T120 0 T160 0 T200 0 T240 0 T280 0 V180 H0Z" fill={`url(#${id}-water-shine)`}/>
        {/* Decorative rising bubbles rendered only in dark mode */}
        <g className="liquid-night-detail" aria-hidden="true">{[[50,31,3.5],[77,43,2.1],[102,33,4],[129,23,2.4],[116,54,2.6]].map(([cx,cy,r],i)=><circle key={i} cx={cx} cy={cy} r={r} fill={`url(#${id}-bubble)`} stroke="#9ec6ff" strokeOpacity=".32" strokeWidth=".65"/>)}</g>
      </g>}
    </g>
    {/* Crisp outer bezel stroke */}
    <circle cx="90" cy="90" r="72" fill="none" stroke={`url(#${id}-rim)`} strokeWidth="2.5"/>
    {/* Thin inner reflection ring */}
    <circle cx="90" cy="90" r="68.5" fill="none" stroke="var(--liquid-rim-hi)" opacity=".22" strokeWidth=".8"/>
    {/* Top and bottom glass specular glints for dark-theme depth */}
    <g className="liquid-night-detail liquid-glass-shine" aria-hidden="true"><path d="M43 36 Q65 16 90 18 Q111 18 131 31" fill="none" stroke="#8fdcff" strokeWidth="2.4" strokeLinecap="round" opacity=".75"/><ellipse cx="90" cy="18" rx="8" ry="1.8" fill="#e6faff"/><path d="M42 144 Q90 181 138 144" fill="none" stroke="#79c9ff" strokeWidth="1.6" opacity=".55"/></g>
    {/* Primary centered percentage readout */}
    <text x="90" y="87" textAnchor="middle" fontSize="29" fontWeight="750" className="liquid-number">{value}</text>
    {/* Secondary status caption below the percentage */}
    <text x="90" y="109" textAnchor="middle" fontSize="10" className="liquid-caption">{label}</text>
  </svg>;
}

// Aggregate model rows by a metric (`tokens` or `calls`), keeping top 4 models and rolling the rest into "Other models".
function modelGroups(rows, key) {
  // Keep only positive finite rows, normalise missing names, and sort descending so top models come first.
  const values = (rows || []).filter(r => known(r[key]) && r[key] > 0)
    .map(r => ({name:r.model || 'Unknown model', value:r[key]})).sort((a,b)=>b.value-a.value);
  // Take the 4 highest-volume models so charts stay readable and match the 5-colour palette.
  const groups = values.slice(0,4);
  // If more than 4 models exist, sum the remaining tail into a single 5th "Other models" bucket.
  if (values.length > 4) groups.push({name:'Other models', value:values.slice(4).reduce((sum,r)=>sum+r.value,0)});
  // Return the grouped array ready for TokenBars or ModelRing.
  return groups;
}

// Horizontal bar breakdown comparing total reported tokens across the top models.
function TokenBars({ models }) {
  // Group model usage by `tokens` (top 4 + Other).
  const rows = modelGroups(models, 'tokens');
  // Find the largest token count (minimum 1 to prevent division by zero) to scale bar widths.
  const max = Math.max(1, ...rows.map(r=>r.value));
  // Show an informative message if no calls in the current filter reported positive token counts.
  if (!rows.length) return <p>No positive reported token counts for this scope.</p>;
  // Render one bar row per model group with colour coding matching the ModelRing palette.
  return <div className="visual-token-bars" aria-label="Reported tokens by model">
    {/* Map each model bucket to its label, formatted token count, and proportional bar */}
    {rows.map((r,i)=><div key={i} className="visual-token-row">
      {/* Row header showing model name on the left and formatted count on the right */}
      <div><span>{r.name}</span><b>{display(r.value)}</b></div>
      {/* Proportional coloured bar inside a full-width track */}
      <div className="visual-bar-track"><div style={{width:`${100*r.value/max}%`,background:COLORS[i]}}/></div>
    </div>)}
  </div>;
}

// SVG donut ring chart showing each model's percentage share of recorded inference calls.
function ModelRing({ models }) {
  // Group model usage by `calls` (top 4 + Other).
  const rows = modelGroups(models,'calls');
  // Compute total calls across all grouped buckets to turn counts into percentages.
  const total = rows.reduce((sum,r)=>sum+r.value,0);
  // Show a fallback message when no calls exist in the active scope.
  if (!total) return <p>No recorded model calls for this scope.</p>;
  // Running cumulative percentage offset around the circle circumference (from 0 to 100).
  let offset=0;
  // Render the donut SVG alongside its colour-coded percentage legend.
  return <div className="visual-model-ring">
    {/* Donut SVG using `pathLength="100"` so stroke-dasharray percentages map directly to arc lengths */}
    <svg viewBox="0 0 160 160" role="img" aria-label={`${total} recorded model calls, split by model`}>
      {/* Subtle neutral ring track behind the coloured segments */}
      <circle cx="80" cy="80" r="58" fill="none" stroke="var(--card-border)" strokeWidth="17"/>
      {/* Render one stroked circle arc per model bucket, rotated -90deg so segments start at 12 o'clock */}
      {rows.map((r,i)=>{
        // Capture where this segment begins along the 0..100 circumference.
        const start=offset;
        // Convert this model's call share into a percentage of 100.
        const portion=r.value/total*100;
        // Advance cumulative offset for the next segment.
        offset+=portion;
        // Return the SVG arc segment with a hover `<title>` tooltip.
        return <circle key={i} cx="80" cy="80" r="58" fill="none" stroke={COLORS[i]} strokeWidth="17" pathLength="100" strokeDasharray={`${portion} ${100-portion}`} strokeDashoffset={-start} transform="rotate(-90 80 80)"><title>{r.name}: {r.value} calls</title></circle>})}
      {/* Large centered total call count */}
      <text x="80" y="78" textAnchor="middle" fill="currentColor" fontSize="19" fontWeight="700">{display(total)}</text>
      {/* Muted caption beneath the total count */}
      <text x="80" y="95" textAnchor="middle" fill="var(--text-secondary)" fontSize="10">Model calls</text>
    </svg>
    {/* Legend listing each model's colour swatch, name, and percentage share */}
    <div className="visual-ring-legend">{rows.map((r,i)=><div key={i}><i style={{background:COLORS[i]}}/><span>{r.name}</span><b>{(100*r.value/total).toFixed(1)}%</b></div>)}</div>
  </div>;
}

// Bento card displaying estimated CO2e emissions, energy consumption, and leaf illustration.
export function CarbonCard({ data }) {
  // Read aggregated summary metrics from the dashboard payload.
  const s=data?.summary || {};
  // Generate a unique gradient ID for the decorative two-leaf SVG illustration.
  const id='leaf-'+useId().replace(/[^a-zA-Z0-9_-]/g,'');
  // Render the carbon card with wave background, headline value, coverage line, and leaf graphic.
  return <section className="panel visual-card visual-carbon bento-carbon">
    {/* Wave backdrop and icon header for the carbon metric */}
    <CardWave kind="carbon"/><CardHeading icon="carbon" title="Carbon Footprint" subtitle="Estimated CO₂e"/>
    {/* Two-column layout: numerical readout on the left, decorative leaf vector on the right */}
    <div className="carbon-card-body">
      {/* Left column: primary CO2e readout, estimation coverage, and energy estimate */}
      <div>{/* Format estimated grams of CO2e or fall back to "Unknown" */}<div className="visual-value">{known(s.co2_g)?formatQuantity(s.co2_g,'g'):'Unknown'}</div>
      {/* Show how many recorded calls had enough data to estimate carbon emissions */}
      <small>{display(s.carbon_coverage)} / {display(s.calls)} calls estimated</small>
      {/* Display estimated electrical energy in kWh when available */}
      <small>Energy: {known(s.energy_kwh)?formatQuantity(s.energy_kwh, "kWh"):'Unknown'}</small></div>
      {/* Right column: decorative botanical leaf illustration hidden from assistive tech */}
      <svg viewBox="0 0 160 150" className="visual-leaf" aria-hidden="true">
        {/* Leaf surface gradient transitioning from deep green base to light tip */}
        <defs><linearGradient id={id} x1="0%" y1="100%" x2="95%" y2="0%"><stop stopColor="var(--leaf-deep)"/><stop offset="60%" stopColor="var(--leaf-mid)"/><stop offset="100%" stopColor="var(--leaf-light)"/></linearGradient></defs>
        {/* Main stem curving upward */}
        <path d="M78 141 Q79 99 98 68" stroke="var(--leaf-light)" strokeWidth="2.8" fill="none" strokeLinecap="round"/>
        {/* Smaller left leaf blade */}
        <path d="M84 113 C47 110 29 88 31 55 C66 60 89 83 84 113Z" fill={`url(#${id})`} stroke="var(--leaf-vein)" strokeOpacity=".45"/>
        {/* Larger right leaf blade */}
        <path d="M90 99 C76 56 102 25 148 12 C151 56 134 86 90 99Z" fill={`url(#${id})`} stroke="var(--leaf-vein)" strokeOpacity=".5"/>
        {/* Fine leaf veins etched across both blades */}
        <path d="M79 127 Q63 89 42 66 M85 116 Q111 65 139 24 M105 76 L101 52 M115 61 L134 56 M64 90 L48 89" fill="none" stroke="var(--leaf-vein)" strokeWidth="1.05" strokeLinecap="round" opacity=".65"/>
      </svg>
    </div>
  </section>;
}

// Bento card displaying optimisation savings, prioritising verified billing savings over estimates.
export function SavingsCard({ data }) {
  // Read confirmed/execution-backed savings computed from reviewed receipts.
  const saved = data?.confirmed_savings;
  // Read projected optimisation opportunities and accepted-review estimates.
  const perf = data?.optimization_performance;

  // Check if savings are backed by verified billing comparisons.
  const verified =
    saved?.status === "verified" &&
    Number.isFinite(saved?.amount);

  // Check if savings come from an execution-backed (same-task before/after) estimate.
  const executed =
    saved?.status === "execution_backed_estimate" &&
    Number.isFinite(saved?.amount);

  // Check whether accepted review estimates or available opportunity estimates exist as fallbacks.
  const estimated = Number.isFinite(perf?.estimated_savings);
  // Check whether any potential unaccepted optimisation savings are available.
  const available = Number.isFinite(perf?.available_savings);

  // Pick the highest-confidence monetary figure in priority order: verified/executed > accepted estimate > available.
  const savings =
    verified || executed
      ? saved.amount
      : estimated
      ? perf.estimated_savings
      : available ? perf.available_savings : null;

  // Match the currency code to whichever object provided the displayed `savings` figure.
  const currency =
    verified || executed
      ? saved.currency
      : perf?.currency;

  // Count total flagged optimisation opportunities and how many were accepted by the user.
  const opportunities = perf?.opportunities ?? 0;
  // Default accepted count to 0 when `optimization_performance` is absent.
  const accepted = perf?.accepted ?? 0;

  // Choose an honest subtitle clarifying the provenance/confidence tier of the displayed figure.
  const subtitle = verified
    ? "Reviewed billing savings"
    : executed
    ? "Execution-backed estimate"
    : estimated ? "Accepted estimated savings" : "Available estimated savings";

  // Render the savings bento card with provenance subtitle, primary figure, and supporting breakdowns.
  return (
    <section className="panel visual-card bento-savings">
      {/* Decorative savings wave backdrop */}
      <CardWave kind="savings" />

      {/* Card title paired with the confidence-tier subtitle computed above */}
      <CardHeading
        icon="savings"
        title="Optimisation Savings"
        subtitle={subtitle}
      />

      {/* Primary monetary headline (or "No data" if neither confirmed nor estimated savings exist) */}
      <div className="visual-value">
        {savings !== null
          ? formatMoney(savings, currency)
          : "No data"}
      </div>

      {/* When showing verified/executed/accepted savings, still surface remaining available savings if present */}
      {available && (verified || executed || estimated) && <small>Available: {formatMoney(perf.available_savings, perf.currency)}</small>}
      {/* Show opportunity vs. acceptance counts when the backend flags performance stats as visible */}
      {perf?.visible && (
        <small>
          {opportunities} opportunities · {accepted} accepted
        </small>
      )}

      {/* When headline is verified/executed, show accepted estimated savings underneath for transparency */}
      {(verified || executed) && estimated && <small>Accepted estimates: {formatMoney(perf.estimated_savings, perf.currency)}</small>}

      {/* When headline is an accepted estimate, show how many priced reviews contributed to it */}
      {!verified && !executed && estimated && (
        <small>
          {perf.priced_reviews} priced reviews
        </small>
      )}

      {/* Show net tokens saved when confirmed receipt comparisons recorded token deltas */}
      {saved?.tokens != null && (
        <small>
          Tokens saved: {display(saved.tokens)}
        </small>
      )}

      {/* Show net CO2e difference in grams when confirmed receipt comparisons recorded emissions deltas */}
      {saved?.co2_g != null && (
        <small>
          CO₂e difference:{" "}
          {formatQuantity(saved.co2_g,"g")}
        </small>
      )}
    </section>
  );
}

// Two-panel overview grid pairing total tokens by model (bars) with call share by model (donut ring).
export function OverviewVisuals({ data }) {
  // Read aggregated summary metrics from the dashboard payload.
  const s=data?.summary || {};
  // Render the two visual cards side by side inside `.overview-visual-grid`.
  return <div className="overview-visual-grid">
    {/* Left card: total tokens headline, horizontal TokenBars chart, and token coverage footer */}
    <section className="panel visual-card">
      {/* Card heading with bar-chart icon */}
      <CardHeading icon="tokens" title="Tokens by model"/>
      {/* Headline showing total reported tokens across the filtered scope */}
      <div className="visual-value">{display(s.tokens)}</div>
      {/* Horizontal bars per model plus a note showing how many calls had complete token counts */}
      <TokenBars models={data?.models}/><small>{display(s.token_coverage)} / {display(s.calls)} calls with complete token counts</small>
    </section>
    {/* Right card: donut chart breaking down share of model calls */}
    <section className="panel visual-card">
      {/* Card heading with layers icon */}
      <CardHeading icon="usage" title="Model consumption" subtitle="Share of model calls"/>
      {/* Donut ring chart and legend */}
      <ModelRing models={data?.models}/>
    </section>
  </div>;
}
