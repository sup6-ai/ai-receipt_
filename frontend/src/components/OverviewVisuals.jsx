import React, { useId } from 'react';
import { formatNumber } from '../api';
import { formatMoney, formatQuantity } from '../currency';

const COLORS = ['#6084df', '#9280d4', '#55a995', '#d2a45f', '#94a3b8'];
const known = v => typeof v === 'number' && Number.isFinite(v) && v >= 0;
const display = v => known(v) ? formatNumber(v) : 'Unknown';

// Only visual state is calculated here; the backend owns the balance.
const cardPaths = {
  usage: 'M12 3 3 8l9 5 9-5-9-5Z M3 12l9 5 9-5 M3 16l9 5 9-5',
  cost: 'M20 8V6a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h15V8H5 M20 11h-5v5h5',
  carbon: 'M20 4C7 3 3 10 7 17c7 5 15-1 13-13Z M4 21l11-11',
  savings: 'M12 2l2.5 7.5L22 12l-7.5 2.5L12 22l-2.5-7.5L2 12l7.5-2.5Z',
  activity: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18Z M12 7v5l4 2',
  tokens: 'M4 19V13 M9 19V8 M14 19V11 M19 19V4'
};
export function CardHeading({ icon, title, subtitle }) {
  return <div className="bento-heading"><span className="bento-icon" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round"><path d={cardPaths[icon] || cardPaths.usage}/></svg></span><div><h2>{title}</h2>{subtitle && <small>{subtitle}</small>}</div></div>;
}

export function CardWave({ kind='cost' }) {
  const id='wave-'+useId().replace(/[^a-zA-Z0-9_-]/g,'');
  const wide=kind==='usage'||kind==='carbon';
  const d=wide ? 'M0 82 C85 109 132 104 215 70 S340 48 440 72 S530 100 600 35 V125 H0Z' : 'M0 125 C260 125 350 128 420 74 S530 5 600 0 V125 H0Z';
  const edge=kind==='carbon'?'M0 125 C140 125 235 125 320 78 S490 42 600 70':kind==='usage'?'M0 124 C170 125 220 125 295 121 S425 125 600 124':'M0 125 C260 125 355 131 430 78 S540 12 600 3';
  const area=edge+' V125 H0Z';
  return <svg className={`card-wave wave-${kind}`} viewBox="0 0 600 125" preserveAspectRatio="none" aria-hidden="true">
    <defs>
      <linearGradient id={id} x1="15%" y1="0%" x2="85%" y2="100%"><stop stopColor="var(--wave-hi)" stopOpacity=".85"/><stop offset="100%" stopColor="var(--wave-lo)" stopOpacity=".1"/></linearGradient>
      <linearGradient id={`${id}-night`} x1="0%" y1="0%" x2="10%" y2="100%"><stop stopColor="var(--wave-hi)" stopOpacity=".76"/><stop offset="65%" stopColor="var(--wave-lo)" stopOpacity=".55"/><stop offset="100%" stopColor="var(--wave-lo)" stopOpacity=".05"/></linearGradient>
    </defs>
    <g className="wave-light"><path d={d} fill={`url(#${id})`} stroke="var(--wave-line)" strokeWidth="1.2"/><path d={d} transform="translate(0 21)" fill="var(--wave-lo)" opacity=".25" stroke="var(--wave-line)" strokeWidth=".7"/></g>
    <g className="wave-dark"><path d={area} fill={`url(#${id}-night)`}/><path className="wave-soft" d={edge} stroke="var(--wave-hi)" fill="none" strokeWidth="17" opacity=".65"/><path className="wave-edge" d={edge} stroke="var(--wave-line)" strokeWidth="1.8" fill="none" opacity=".92"/></g>
  </svg>;
}

export function LiquidMeter({percent,partial=false,usageOnly=false}) {
  const id='liquid-'+useId().replace(/[^a-zA-Z0-9_-]/g,'');
  const available=known(percent)&&!usageOnly;
  const fill=available?Math.min(100,percent):0;
  const level=162-144*fill/100;
  const tone=!available?'neutral':fill<=10?'critical':fill<=25?'warning':'normal';
  const label=usageOnly?'No limit set':!available?'No balance data':partial?'At most left':'Remaining';
  const value=available?`${Number(fill.toFixed(1))}%`:'—';
  return <svg viewBox="9 9 162 162" role="img" aria-label={`${value}: ${label}`} className={`liquid-meter liquid-${tone}`}>
    <defs>
      <clipPath id={`${id}-clip`}><circle cx="90" cy="90" r="72"/></clipPath>
      <linearGradient id={`${id}-water`} gradientUnits="userSpaceOnUse" x1="0" y1="0" x2="155" y2="80"><stop stopColor="var(--liquid-top)"/><stop offset="35%" stopColor="var(--liquid-mid)"/><stop offset="100%" stopColor="var(--liquid-bottom)"/></linearGradient>
      <radialGradient id={`${id}-water-shine`} cx="20%" cy="0%" r="90%"><stop stopColor="#83e9ff" stopOpacity=".8"/><stop offset="34%" stopColor="#3d91ff" stopOpacity=".26"/><stop offset="75%" stopColor="#081858" stopOpacity=".1"/><stop offset="100%" stopColor="#080e33" stopOpacity=".4"/></radialGradient>
      <radialGradient id={`${id}-bubble`} cx="28%" cy="22%" r="75%"><stop stopColor="#b8eaff" stopOpacity=".7"/><stop offset="40%" stopColor="#68b1ff" stopOpacity=".12"/><stop offset="100%" stopColor="#8198ff" stopOpacity=".35"/></radialGradient>
      <radialGradient id={`${id}-glass`} cx="42%" cy="28%" r="78%"><stop stopColor="var(--liquid-empty)"/><stop offset="100%" stopColor="var(--liquid-glass-edge)"/></radialGradient>
      <linearGradient id={`${id}-rim`} x1="0%" y1="0%" x2="90%" y2="100%"><stop stopColor="var(--liquid-rim)"/><stop offset="35%" stopColor="var(--liquid-rim-hi)"/><stop offset="72%" stopColor="var(--liquid-rim)"/><stop offset="100%" stopColor="var(--liquid-rim-hi)"/></linearGradient>
    </defs>
    <circle cx="90" cy="90" r="77" fill="none" stroke="var(--liquid-rim)" opacity=".15" strokeWidth="5"/>
    <circle cx="90" cy="90" r="72" fill={`url(#${id}-glass)`}/>
    <g clipPath={`url(#${id}-clip)`}>
      {fill===100?<rect width="180" height="180" fill={`url(#${id}-water)`}/>:fill>0&&<g className="liquid-level" style={{transform:`translateY(${level}px)`}}>
        <path className="liquid-wave liquid-wave-back" d="M0 0 Q20 -9 40 0 T80 0 T120 0 T160 0 T200 0 T240 0 T280 0 V180 H0Z" fill="var(--liquid-top)" opacity=".65"/>
        <path className="liquid-wave" d="M0 0 Q20 8 40 0 T80 0 T120 0 T160 0 T200 0 T240 0 T280 0 V180 H0Z" fill={`url(#${id}-water)`} stroke="var(--liquid-rim-hi)" strokeWidth=".85"/>
        <path className="liquid-wave liquid-night-detail" d="M0 0 Q20 8 40 0 T80 0 T120 0 T160 0 T200 0 T240 0 T280 0 V180 H0Z" fill={`url(#${id}-water-shine)`}/>
        <g className="liquid-night-detail" aria-hidden="true">{[[50,31,3.5],[77,43,2.1],[102,33,4],[129,23,2.4],[116,54,2.6]].map(([cx,cy,r],i)=><circle key={i} cx={cx} cy={cy} r={r} fill={`url(#${id}-bubble)`} stroke="#9ec6ff" strokeOpacity=".32" strokeWidth=".65"/>)}</g>
      </g>}
    </g>
    <circle cx="90" cy="90" r="72" fill="none" stroke={`url(#${id}-rim)`} strokeWidth="2.5"/>
    <circle cx="90" cy="90" r="68.5" fill="none" stroke="var(--liquid-rim-hi)" opacity=".22" strokeWidth=".8"/>
    <g className="liquid-night-detail liquid-glass-shine" aria-hidden="true"><path d="M43 36 Q65 16 90 18 Q111 18 131 31" fill="none" stroke="#8fdcff" strokeWidth="2.4" strokeLinecap="round" opacity=".75"/><ellipse cx="90" cy="18" rx="8" ry="1.8" fill="#e6faff"/><path d="M42 144 Q90 181 138 144" fill="none" stroke="#79c9ff" strokeWidth="1.6" opacity=".55"/></g>
    <text x="90" y="87" textAnchor="middle" fontSize="29" fontWeight="750" className="liquid-number">{value}</text>
    <text x="90" y="109" textAnchor="middle" fontSize="10" className="liquid-caption">{label}</text>
  </svg>;
}

function modelGroups(rows, key) {
  const values = (rows || []).filter(r => known(r[key]) && r[key] > 0)
    .map(r => ({name:r.model || 'Unknown model', value:r[key]})).sort((a,b)=>b.value-a.value);
  const groups = values.slice(0,4);
  if (values.length > 4) groups.push({name:'Other models', value:values.slice(4).reduce((sum,r)=>sum+r.value,0)});
  return groups;
}

function TokenBars({ models }) {
  const rows = modelGroups(models, 'tokens');
  const max = Math.max(1, ...rows.map(r=>r.value));
  if (!rows.length) return <p>No positive reported token counts for this scope.</p>;
  return <div className="visual-token-bars" aria-label="Reported tokens by model">
    {rows.map((r,i)=><div key={i} className="visual-token-row">
      <div><span>{r.name}</span><b>{display(r.value)}</b></div>
      <div className="visual-bar-track"><div style={{width:`${100*r.value/max}%`,background:COLORS[i]}}/></div>
    </div>)}
  </div>;
}

function ModelRing({ models }) {
  const rows = modelGroups(models,'calls');
  const total = rows.reduce((sum,r)=>sum+r.value,0);
  if (!total) return <p>No recorded model calls for this scope.</p>;
  let offset=0;
  return <div className="visual-model-ring">
    <svg viewBox="0 0 160 160" role="img" aria-label={`${total} recorded model calls, split by model`}>
      <circle cx="80" cy="80" r="58" fill="none" stroke="var(--card-border)" strokeWidth="17"/>
      {rows.map((r,i)=>{const start=offset;const portion=r.value/total*100;offset+=portion;return <circle key={i} cx="80" cy="80" r="58" fill="none" stroke={COLORS[i]} strokeWidth="17" pathLength="100" strokeDasharray={`${portion} ${100-portion}`} strokeDashoffset={-start} transform="rotate(-90 80 80)"><title>{r.name}: {r.value} calls</title></circle>})}
      <text x="80" y="78" textAnchor="middle" fill="currentColor" fontSize="19" fontWeight="700">{display(total)}</text>
      <text x="80" y="95" textAnchor="middle" fill="var(--text-secondary)" fontSize="10">Model calls</text>
    </svg>
    <div className="visual-ring-legend">{rows.map((r,i)=><div key={i}><i style={{background:COLORS[i]}}/><span>{r.name}</span><b>{(100*r.value/total).toFixed(1)}%</b></div>)}</div>
  </div>;
}

export function CarbonCard({ data }) {
  const s=data?.summary || {};
  const id='leaf-'+useId().replace(/[^a-zA-Z0-9_-]/g,'');
  return <section className="panel visual-card visual-carbon bento-carbon">
    <CardWave kind="carbon"/><CardHeading icon="carbon" title="Carbon Footprint" subtitle="Estimated CO₂e"/>
    <div className="carbon-card-body">
      <div><div className="visual-value">{known(s.co2_g)?formatQuantity(s.co2_g,'g'):'Unknown'}</div>
      <small>{display(s.carbon_coverage)} / {display(s.calls)} calls estimated</small>
      <small>Energy: {known(s.energy_kwh)?formatQuantity(s.energy_kwh, "kWh"):'Unknown'}</small></div>
      <svg viewBox="0 0 160 150" className="visual-leaf" aria-hidden="true">
        <defs><linearGradient id={id} x1="0%" y1="100%" x2="95%" y2="0%"><stop stopColor="var(--leaf-deep)"/><stop offset="60%" stopColor="var(--leaf-mid)"/><stop offset="100%" stopColor="var(--leaf-light)"/></linearGradient></defs>
        <path d="M78 141 Q79 99 98 68" stroke="var(--leaf-light)" strokeWidth="2.8" fill="none" strokeLinecap="round"/>
        <path d="M84 113 C47 110 29 88 31 55 C66 60 89 83 84 113Z" fill={`url(#${id})`} stroke="var(--leaf-vein)" strokeOpacity=".45"/>
        <path d="M90 99 C76 56 102 25 148 12 C151 56 134 86 90 99Z" fill={`url(#${id})`} stroke="var(--leaf-vein)" strokeOpacity=".5"/>
        <path d="M79 127 Q63 89 42 66 M85 116 Q111 65 139 24 M105 76 L101 52 M115 61 L134 56 M64 90 L48 89" fill="none" stroke="var(--leaf-vein)" strokeWidth="1.05" strokeLinecap="round" opacity=".65"/>
      </svg>
    </div>
  </section>;
}

export function SavingsCard({ data }) {
  const saved = data?.confirmed_savings;
  const perf = data?.optimization_performance;

  const verified =
    saved?.status === "verified" &&
    Number.isFinite(saved?.amount);

  const executed =
    ["execution_backed_estimate", "mixed_execution_and_reviewed"].includes(saved?.status) &&
    Number.isFinite(saved?.amount);

  const estimated = Number.isFinite(perf?.estimated_savings);
  const available = Number.isFinite(perf?.available_savings);

  const savings =
    verified || executed
      ? saved.amount
      : estimated
      ? perf.estimated_savings
      : available ? perf.available_savings : null;

  const currency =
    verified || executed
      ? saved.currency
      : perf?.currency;

  const fallbackTokens = perf?.accepted_input_tokens > 0 ? perf.accepted_input_tokens : perf?.available_input_tokens;
  const opportunities = perf?.opportunities ?? 0;
  const accepted = perf?.accepted_reviews ?? perf?.accepted ?? 0;

  const subtitle = verified
    ? "Reviewed billing savings"
    : executed
    ? (saved?.status === "mixed_execution_and_reviewed" ? "Reviewed + applied estimates" : "Execution-backed estimate")
    : estimated ? "Accepted estimated savings" : "Available estimated savings";

  return (
    <section className="panel visual-card bento-savings">
      <CardWave kind="savings" />

      <CardHeading
        icon="savings"
        title="Optimisation Savings"
        subtitle={subtitle}
      />

      <div className="visual-value">
        {savings !== null
          ? formatMoney(savings, currency)
          : fallbackTokens > 0 ? formatQuantity(fallbackTokens, "tokens") : "No data"}
      </div>

      {savings === null && fallbackTokens > 0 && <small>Potential input tokens · cost unavailable</small>}
      {available && (verified || executed || estimated) && <small>Available: {formatMoney(perf.available_savings, perf.currency)}</small>}
      {perf?.visible && (
        <small>
          {opportunities} opportunities · {accepted} accepted
        </small>
      )}

      {(verified || executed) && estimated && <small>Accepted estimates: {formatMoney(perf.estimated_savings, perf.currency)}</small>}

      {!verified && !executed && estimated && (
        <small>
          {perf.priced_reviews} priced reviews
        </small>
      )}

      {saved?.tokens != null && (
        <small>
          Tokens saved: {display(saved.tokens)}
        </small>
      )}

      {saved?.co2_g != null && (
        <small>
          CO₂e difference:{" "}
          {formatQuantity(saved.co2_g,"g")}
        </small>
      )}
    </section>
  );
}

export function OverviewVisuals({ data }) {
  const s=data?.summary || {};
  return <div className="overview-visual-grid">
    <section className="panel visual-card">
      <CardHeading icon="tokens" title="Tokens by model"/>
      <div className="visual-value">{display(s.tokens)}</div>
      <TokenBars models={data?.models}/><small>{display(s.token_coverage)} / {display(s.calls)} calls with complete token counts</small>
    </section>
    <section className="panel visual-card">
      <CardHeading icon="usage" title="Model consumption" subtitle="Share of model calls"/>
      <ModelRing models={data?.models}/>
    </section>
  </div>;
}
