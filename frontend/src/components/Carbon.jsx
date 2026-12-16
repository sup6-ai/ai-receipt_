/**
 * File: frontend/src/components/Carbon.jsx
 * Purpose in project: Renders the Carbon Footprint section of the AI Receipt web dashboard,
 *   including the emission/energy/cost KPI dashboard, activity history table, and CSV/JSON reports.
 * Responsibilities:
 *   - Polls `/api/carbon` for the selected reporting period and organisation/personal scope.
 *   - Visualises daily CO2 emission trends and per-model emission breakdowns using custom bar charts.
 *   - Provides client-side filtering of recent activity records and CSV/JSON report downloads
 *     with CSV formula-injection protection.
 */

// Import React and hooks for managing polling lifecycle (`useEffect`) and local UI/data state (`useState`).
import React,{useEffect,useState} from 'react';
// Import the shared API helper used to call authenticated backend endpoints.
import {api} from '../api';
// Import insight helpers that compute the top-emitting model share and peak emission day from API data.
import {modelShare, highestEmissionDay} from '../insights';
// Import reusable Table and Empty state components from Dashboard so tables and empty states stay consistent.
import {Table,Empty} from './Dashboard';
// Import decorative header and SVG wave graphics used on carbon and cost KPI cards.
import {CardHeading,CardWave} from './OverviewVisuals';
// Create a concise alias `fmt` for `formatQuantity` (imported below via ES module hoisting) to format numbers and units.
const fmt = formatQuantity;
// Import currency formatting (aliased as `money`) and unit quantity formatting utilities.
import {formatMoney as money, formatQuantity} from '../currency';

// Helper function that triggers a browser file download for generated CSV or JSON report strings.
function download(name,data,type){
  // Wrap the raw string data in a Blob with its MIME type and create a temporary object URL pointing to it.
  const u=URL.createObjectURL(new Blob([data],{type}));
  // Create an off-DOM anchor element to invoke the browser's native download behavior.
  const a=document.createElement('a');
  // Point the anchor's href to the temporary Blob URL.
  a.href=u;
  // Set the suggested filename that the browser will save the file under.
  a.download=name;
  // Programmatically click the anchor to start the file download.
  a.click();
  // Release the Blob URL after 1 second so the browser has time to start reading it without leaking memory.
  setTimeout(()=>URL.revokeObjectURL(u),1000)
}

// Helper function that safely formats and escapes a single value for a CSV cell.
function csvCell(v){
  // Convert null or undefined values to an empty string and coerce all other values to text.
  let s=String(v??'');
  // Prefix cells starting with spreadsheet formula characters (=, +, -, @, tab, CR, LF) with a single quote to prevent CSV injection.
  if(/^[=+\-@\t\r\n]/.test(s))s="'"+s;
  // Wrap the value in double quotes and escape any internal double quotes by doubling them per RFC 4180.
  return '"'+s.replaceAll('"','""')+'"'
}

// Ordered list of metric column keys included in every exported CSV report row.
const reportCols=['calls','tokens','carbon_coverage','energy_coverage','priced_calls','co2_g','energy_kwh','estimated_cost'];

// Builds a complete RFC-4180 CSV string from the carbon API payload, exported for unit tests and report downloads.
export function reportCSV(d){
  // Assemble metadata header rows, the column header row, total summary row, daily trend rows, and per-model rows.
  const rows=[
    // Record the active display currency in the CSV metadata block.
    ['Currency',d.currency],
    // Record the USD-to-INR exchange rate used for cost conversions (if present).
    ['USD/INR rate',d.fx?.rate],
    // Record the date of the exchange rate snapshot (if present).
    ['Rate date',d.fx?.date],
    // Write the main table header row combining Scope, Label, and all metric columns.
    ['Scope','Label',...reportCols],
    // Write the period total row by mapping each metric column key from `d.summary`.
    ['Total',d.period,...reportCols.map(k=>d.summary[k])],
    // Append one row per UTC day from the `d.trend` array.
    ...d.trend.map(r=>['UTC day',r.date,...reportCols.map(k=>r[k])]),
    // Append one row per AI model from the `d.models` array, falling back to 'Unknown' when missing.
    ...d.models.map(r=>['Model',r.model??'Unknown',...reportCols.map(k=>r[k])])
  ];
  // Escape each cell, join cells with commas, and join rows with Windows-style CRLF line endings for Excel compatibility.
  return rows.map(r=>r.map(csvCell).join(',')).join('\r\n')
}

// Reusable KPI metric card component displaying a label, primary value, explanatory note, and accent theme.
function Metric({label,value,note,accent='emerald'}){
  // Render a frosted glass card styled with the chosen accent colour and decorative background wave.
  return (
    <div className={`frost-card carbon-accent-${accent}`}>
      {/* Render a carbon wave for emerald cards or a cost wave for other accent colours */}
      <CardWave kind={accent==='emerald'?'carbon':'cost'}/>
      {/* Display the metric title */}
      <div className="kpi-label">{label}</div>
      {/* Display the formatted metric number/value */}
      <div className="kpi-value">{value}</div>
      {/* Display the secondary context note (e.g., coverage ratio) */}
      <div className="kpi-sub">{note}</div>
    </div>
  )
}

// Reusable bar chart component that renders either vertical daily trend bars or horizontal per-model emission bars.
function Bars({rows,labelKey,vertical=false}){
  // Show the standard empty-state placeholder if there are no rows to plot.
  if(!rows?.length)return <Empty message="No captured inference activity in this period."/>;
  // Find the maximum `co2_g` value across rows (minimum 0) to normalize bar percentages.
  const max=Math.max(0,...rows.map(r=>r.co2_g??0));
  // Render either the vertical trend chart container or the horizontal model list container.
  return (
    <div className={vertical?'trend-chart-wrap carbon-trend':'carbon-model-list'}>
      {/* Iterate through each data row to build its proportional bar */}
      {rows.map((r,i)=>{
        // Extract the CO2 grams value and compute its 0-100% fill ratio relative to the peak value.
        const val=r.co2_g,percent=val==null||!max?0:Math.max(0,val/max*100);
        // Read the label (date or model name), defaulting to 'Unknown model' when nullish.
        const label=r[labelKey]??'Unknown model';
        // Choose vertical column layout for daily trends or horizontal progress-bar layout for models.
        return vertical?(
          // Render one vertical day column with a hover tooltip showing exact emissions and estimation coverage.
          <div className="trend-col" key={i} title={`${label}: ${fmt(val,'g CO₂')}; ${r.carbon_coverage}/${r.calls} estimated`}>
            {/* Show the numeric value above the vertical bar */}
            <div className="trend-val">{fmt(val)}</div>
            {/* Outer shell holding the proportionally sized vertical bar */}
            <div className="trend-bar-shell">
              {/* Filled bar whose height reflects the row's percentage of the maximum emission */}
              <div className="trend-bar" style={{height:`${percent}%`}}/>
            </div>
            {/* Show MM-DD by slicing off the 4-digit year and hyphen prefix */}
            <div className="trend-lbl">{label.slice(5)}</div>
          </div>
        ):(
          // Render one horizontal model row with name, value, progress bar, and estimation coverage note.
          <div key={i} className="model-bar-row">
            {/* Header row showing model name on the left and CO2 grams on the right */}
            <div className="comparehead">
              <span>{label}</span>
              <b>{fmt(val,'g CO₂')}</b>
            </div>
            {/* Background track for the horizontal bar */}
            <div className="carbon-bar-track">
              {/* Proportional fill bar indicating relative emissions */}
              <div className="carbon-bar-fill" style={{width:`${percent}%`}}/>
            </div>
            {/* Footnote showing how many calls had CO2 estimates vs total calls */}
            <small>{r.carbon_coverage}/{r.calls} calls estimated</small>
          </div>
        )
      })}
    </div>
  )
}

// Main Carbon page component receiving global org/team/member `filter`, current `user`, and auth expiry handler `onUnauthorized`.
export default function Carbon({filter,user,onUnauthorized}){
 // Track active sub-tab ('dashboard' | 'history' | 'reports'), reporting period, personal-view toggle, search query, model filter, fetched payload, and error text.
 const [tab,setTab]=useState('dashboard'),[period,setPeriod]=useState('monthly'),[personal,setPersonal]=useState(false),[query,setQuery]=useState(''),[model,setModel]=useState(''),[data,setData]=useState(null),[error,setError]=useState('');
 // Build the URL query string from the selected period and either the current user ID (personal override) or the global sidebar filters.
 const params=new URLSearchParams({period,...(personal?{member:user.id}:filter)}).toString();
 // Fetch carbon metrics immediately whenever `params` changes and refresh every 10 seconds while mounted.
 useEffect(()=>{
  // Guard flag preventing state updates if the component unmounts or `params` changes before an in-flight request resolves.
  let active=true;
  // Clear previous data and error messages so the user sees a clean loading state for the new filter/period.
  setData(null);setError('');
  // Async loader that requests `/api/carbon` and handles both success and authentication/API errors.
  async function load(){
   try{
    // Call the backend carbon endpoint with the serialized query parameters.
    const d=await api('/api/carbon?'+params);
    // Only commit the response if this effect instance is still active.
    if(active){setData(d);setError('')}
   }catch(e){
    // Handle errors only if this effect instance is still active.
    if(active){
     // Redirect/logout via parent callback when the session token is rejected (HTTP 401); otherwise show the error banner.
     if(e.status===401)onUnauthorized();else setError(e.message)
    }
   }
  }
  // Perform the initial fetch right away.
  load();
  // Schedule automatic polling every 10 seconds to keep carbon data up to date.
  const t=setInterval(load,10000);
  // Cleanup function runs on unmount or dependency change to cancel polling and ignore stale responses.
  return()=>{active=false;clearInterval(t)}
 },[params]);
 // Derive the highest-emitting model and peak emission day from the loaded data for summary callouts.
 const topModel=modelShare(data?.models,'co2_g'),peak=highestEmissionDay(data?.trend);
 // Safely extract the summary object and display currency even while `data` is still loading.
 const s=data?.summary||{},currency=data?.currency;
 // Determine whether the signed-in user has organisation-wide scope (which enables the personal vs organisation view toggle).
 const scoped=user.scope==='organisation';
 // Filter the recent activity history client-side by selected model and case-insensitive substring match on ID, model, member, or source.
 const rows=(data?.history||[]).filter(r=>(!model||r.model===model)&&(!query||[r.id,r.model,r.member,r.source].some(v=>String(v??'').toLowerCase().includes(query.toLowerCase()))));
 // Render the carbon sub-navigation, scope notice, status indicators, and the active sub-tab view.
 return (
 <div className="carbon-page">
  {/* Top toolbar containing the sub-tab switcher and period/view filter dropdowns */}
  <div className="comparehead carbon-toolbar">
   {/* Accessible tablist switching between Dashboard, Activity History, and Reports */}
   <div className="subtab-bar" role="tablist" aria-label="Carbon sections">
    {[['dashboard','Dashboard'],['history','Activity History'],['reports','Reports']].map(([id,label])=><button key={id} role="tab" aria-selected={tab===id} className={`subtab-btn ${tab===id?'active':''}`} onClick={()=>setTab(id)}>{label}</button>)}
   </div>
   {/* Period selector and optional organisation/personal view selector */}
   <div className="filters carbon-controls">
    {/* Dropdown to pick monthly, weekly, or daily reporting window */}
    <label>Report period<select value={period} onChange={e=>setPeriod(e.target.value)}><option value="monthly">Current month (UTC)</option><option value="weekly">Last 7 days</option><option value="daily">Last 24 hours</option></select></label>
    {/* Only show the View toggle to users who have organisation-level visibility */}
    {scoped&&<label>View<select value={personal?'personal':'selected'} onChange={e=>setPersonal(e.target.value==='personal')}><option value="selected">Selected filters</option><option value="personal">My footprint</option></select></label>}
   </div>
  </div>
  {/* Collapsible disclaimer explaining estimation scope, unknowns, and methodology basis */}
  <details className="frost-card scope-notice">
   <summary>Measurement scope & methodology</summary>
   <p>Captured AI integrations only. Energy and CO₂ values are estimates, not measured hardware emissions. Unknown values remain unknown. {personal?'Personal view overrides the department, team and member filters.':''}</p>
   {data&&<small>{data.carbon_basis} Older receipts may use historical methodologies.</small>}
  </details>
  {/* Show any API error banner */}
  {error&&<div className="alert">{error}</div>}
  {/* Show a loading message before the first response arrives */}
  {!data&&!error&&<p>Loading carbon data…</p>}
  {/* Dashboard sub-tab: 4 KPI cards, trend + model charts, and personal contribution card */}
  {data&&tab==='dashboard'&&<>
   {/* Four-column KPI grid for CO2 emissions, electricity, organisation share, and usage cost */}
   <div className="kpi-grid-4">
    <Metric label="Estimated emissions" value={fmt(s.co2_g,'g CO₂')} note={`${s.carbon_coverage}/${s.calls} calls estimated`} />
    <Metric label="Estimated electricity" value={fmt(s.energy_kwh,'kWh')} note={`${s.energy_coverage}/${s.calls} calls estimated`} accent="cyan"/>
    <Metric label={personal?'My organisation share':'Selected organisation share'} value={fmt(data.organisation_share_percent,'%')} note={scoped?'Requires complete organisation estimates':'Organisation totals restricted by role'} accent="violet"/>
    <Metric label="Estimated usage cost" value={money(s.estimated_cost,currency)} note={`${s.priced_calls}/${s.calls} priced calls${s.priced_calls<s.calls?' · Partial':''}`} accent="amber"/>
   </div>
   {/* Two-column layout pairing daily emission trends with per-model emissions */}
   <div className="carbon-two-col">
    {/* Daily emission trend chart card */}
    <section className="frost-card">
     <CardHeading icon="carbon" title="Emission trends"/>
     {peak && <p>Highest recorded day: {peak.date} · {fmt(peak.co2_g,'g CO₂e')}. Cause unverified.</p>}
     <Bars rows={data.trend} labelKey="date" vertical/>
    </section>
    {/* Per-AI-model emission breakdown card */}
    <section className="frost-card">
     <CardHeading icon="usage" title="Footprint by AI model"/>
     {topModel && <p>{topModel.model} · {topModel.percent.toFixed(1)}% of known estimated emissions.</p>}
     <Bars rows={data.models} labelKey="model"/>
    </section>
   </div>
   {/* Personal share summary card respecting role-based visibility */}
   <section className="frost-card">
    <CardHeading icon="carbon" title="Personal contribution"/>
    <p>{scoped?`Your share of the organisation: ${fmt(data.personal_share_percent,'%')}.`:'Your own usage is shown. Organisation totals are restricted.'} Confirmed carbon savings: not verified.</p>
   </section>
  </>}
  {/* Activity History sub-tab: search/model filters and detailed per-call records table */}
  {data&&tab==='history'&&<section className="frost-card">
   <CardHeading icon="activity" title="Carbon activity history"/>
   <p>Latest {data.history.length} of {s.calls} captured inference records in the period (maximum {data.history_limit}). Search applies only to this history.</p>
   {/* Filter bar for free-text search and distinct model selection */}
   <div className="filters">
    <label>Search<input value={query} placeholder="Model, member, source or ID" onChange={e=>setQuery(e.target.value)}/></label>
    <label>Model<select value={model} onChange={e=>setModel(e.target.value)}><option value="">All models</option>{[...new Set(data.history.map(r=>r.model).filter(Boolean))].map(m=><option key={m}>{m}</option>)}</select></label>
   </div>
   {/* Render the filtered history rows using the shared Table component */}
   <Table rows={rows} cols={['at','member','model','input_tokens','output_tokens','cached_tokens','energy_kwh','co2_g','estimated_cost','source']}/>
  </section>}
  {/* Reports sub-tab: export buttons (CSV/JSON), period KPIs, and model/daily breakdown tables */}
  {data&&tab==='reports'&&<section className="frost-card">
   {/* Header row with report title and CSV/JSON download buttons */}
   <div className="comparehead">
    <CardHeading icon="carbon" title="Carbon footprint report"/>
    <div className="header-actions">
     {/* Download complete period aggregates as an escaped CSV file */}
     <button className="primary" onClick={()=>download(`carbon-${period}.csv`,reportCSV(data),'text/csv;charset=utf-8')}>Export CSV</button>
     {/* Download formatted JSON containing aggregates plus a note on bounded history */}
     <button className="secondary" onClick={()=>download(`carbon-${period}.json`,JSON.stringify({...data,history_scope:'Latest 200 records only; summary, trend and model aggregates cover full selected period'},null,2),'application/json')}>Export JSON</button>
    </div>
   </div>
   <p>Report period: {new Date(data.start).toLocaleString()} – {new Date(data.end).toLocaleString()}. CSV contains complete period aggregates (total, day, model); JSON also contains bounded recent history. No fabricated savings.</p>
   {/* Summary KPI cards for the selected reporting period */}
   <div className="kpi-grid-4">
    <Metric label="Reported calls" value={fmt(s.calls)} note="Full reporting period"/>
    <Metric label="Reported tokens" value={fmt(s.tokens)} note="Available input and output counts" accent="cyan"/>
    <Metric label="CO₂ estimate" value={fmt(s.co2_g,'g')} note={`${s.carbon_coverage}/${s.calls} calls estimated`} accent="violet"/>
    <Metric label="Electricity estimate" value={fmt(s.energy_kwh,'kWh')} note={`${s.energy_coverage}/${s.calls} calls estimated`} accent="amber"/>
   </div>
   {/* Model-level aggregate table */}
   <h3>Model breakdown</h3>
   <Table rows={data.models} cols={['model','calls','tokens','carbon_coverage','co2_g','energy_kwh','estimated_cost']}/>
   {/* Day-by-day UTC aggregate table */}
   <h3>Daily breakdown (UTC)</h3>
   <Table rows={data.trend} cols={['date','calls','carbon_coverage','co2_g','energy_kwh','estimated_cost']}/>
  </section>}
 </div>
 )
}
