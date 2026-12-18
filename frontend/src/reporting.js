/*
 * File: frontend/src/reporting.js
 * What this file does in our project:
 *   Builds downloadable CSV audit reports ("AI Receipt") directly in the browser
 *   from authorised backend aggregate payloads.
 * What it is responsible for:
 *   1. Defining the canonical list of exported metrics and their coverage counters.
 *   2. Sanitizing every CSV cell against spreadsheet formula injection and RFC-4180 quoting rules.
 *   3. Serializing metadata, period totals, optional department breakdowns, and per-model breakdowns.
 */
// Period totals come from the authorised backend; never sum the bounded history.

// Column specification tuples: [metricKey, humanLabel, optionalCoverageCountKey].
export const reportFields=[
  // Total number of LLM/model API calls in the period.
  ['calls','Model calls'],
  // Total reported token count across requests.
  ['tokens','Reported total tokens'],
  // Input/prompt token count and the number of calls that reported input tokens.
  ['input_tokens','Reported input tokens','input_coverage'],
  // Output/completion token count and its coverage count.
  ['output_tokens','Reported output tokens','output_coverage'],
  // Cached prompt token count and its coverage count.
  ['cached_tokens','Reported cached input','cached_coverage'],
  // Currency-converted estimated cost and the number of calls with known pricing.
  ['estimated_cost','Estimated cost','priced_calls'],
  // Estimated CO₂-equivalent emissions in grams and its coverage count.
  ['co2_g','Estimated CO₂e (g)','carbon_coverage'],
  // Estimated electricity consumption in kWh and its coverage count.
  ['energy_kwh','Estimated electricity (kWh)','energy_coverage']
];

// Escape a single value as a safe, RFC-4180 quoted CSV cell while blocking spreadsheet formula injection.
export function csvCell(v){
  // Convert null/undefined to an empty string and coerce other values to string.
  let s=String(v??'');
  // Prefix values starting with formula trigger characters (=, +, -, @, tab, CR, LF) with a single quote so Excel/Sheets won't execute them.
  if(/^[=+\-@\t\r\n]/.test(s))s="'"+s;
  // Double any internal double-quote characters and wrap the entire cell in double quotes.
  return '"'+s.replaceAll('"','""')+'"'
}

// Generate a complete CRLF-delimited CSV string representing the AI Receipt for a given scope and backend dataset.
export function receiptCSV(d,{scope,name,organisation}){
  // Flatten reportFields into a unique ordered list of metric and coverage keys to use as table columns.
  const fields=[...new Set(reportFields.flatMap(([key,,coverage])=>coverage?[key,coverage]:[key]))];
  // Assemble metadata header rows, an empty separator row, column headers, total row, department rows (org scope only), and model rows.
  const rows=[
    // Explicit disclaimer clarifying that figures are estimated usage rather than a provider billing invoice.
    ['AI Receipt — estimated usage, not a provider invoice'],
    // Organisation name for the exported report.
    ['Organisation',organisation],
    // Scope level being exported (e.g. 'organisation', 'department', 'team', 'member', or 'project').
    ['Scope',scope],
    // Specific entity name within that scope.
    ['Name',name],
    // Reporting period label (e.g. 'daily', 'weekly', 'monthly').
    ['Period',d.period],
    // Inclusive UTC start timestamp of the reporting window.
    ['Start UTC',d.start],
    // Exclusive/ending UTC timestamp of the reporting window.
    ['End UTC',d.end],
    // Active display currency code selected for the report.
    ['Currency',d.currency],
    // Foreign exchange USD-to-INR conversion rate provided by the backend.
    ['USD/INR rate',d.fx?.rate],
    // Effective date of the FX rate used for cost conversion.
    ['Rate date',d.fx?.date],
    // Carbon accounting methodology label returned by the backend.
    ['Carbon methodology',d.carbon_basis],
    // Explicit status noting that candidate optimisation savings are unverified in exports.
    ['Confirmed optimisation savings','Not verified'],
    // Note explaining how missing/unknown provider metrics are represented.
    ['Missing values','Unknown; totals may be partial'],
    // Blank separator row between report metadata and the breakdown data table.
    [],
    // Column header row for the breakdown table.
    ['Breakdown','Label',...fields],
    // Top-level aggregate summary row sourced directly from the backend summary object.
    ['Total',name,...fields.map(k=>d.summary[k])],
    // Include per-department breakdown rows only when exporting at the organisation scope.
    ...(scope==='organisation'?(d.departments||[]).map(r=>['Department',r.dept,...fields.map(k=>r[k])]):[]),
    // Include per-model breakdown rows across all scopes, defaulting null model names to 'Unknown'.
    ...(d.models||[]).map(r=>['Model',r.model??'Unknown',...fields.map(k=>r[k])])
  ];
  // Sanitize and quote every cell in every row, joining cells with commas and rows with Windows-standard CRLF line endings.
  return rows.map(row=>row.map(csvCell).join(',')).join('\r\n')
}
