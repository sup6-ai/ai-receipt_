/*
 * File: frontend/src/insights.js
 * What this file does in our project:
 *   Computes high-level analytical insights and headline summaries on the client
 *   from complete aggregate arrays returned by the backend.
 * What it is responsible for:
 *   1. Finding the top-contributing AI model and its percentage share for cost or emissions.
 *   2. Building a human-readable usage headline (handling missing pricing or zero calls).
 *   3. Distinguishing uncalibrated/manual candidate matches from verified exact matches.
 *   4. Identifying the day with the highest estimated CO₂ emissions in a trend series.
 */

// Compute the model with the highest share for a given numeric metric key (e.g. 'estimated_cost' or 'co2_g').
export function modelShare(rows, key) {
  // Keep only rows that have a finite, non-negative numeric value for the requested metric.
  const valid=(rows||[]).filter(r=>Number.isFinite(r[key]) && r[key]>=0);
  // Sum the valid metric values across all models to form the denominator for percentage share.
  const total=valid.reduce((sum,r)=>sum+r[key],0);
  // Return null if there is no positive total (avoiding division by zero when data is missing or zero).
  if (!total) return null;
  // Find the single model row with the maximum value for the metric.
  const top=valid.reduce((a,b)=>b[key]>a[key]?b:a);
  // Return the top model's name (with fallback) and its percentage share of the known total.
  return {model:top.model||'Unknown model',percent:100*top[key]/total};
}

// Generate the main narrative headline summarizing which model drives the majority of known cost and emissions.
export function usageHeadline(data) {
  // Determine the top cost model, checking both legacy 'estimated_usd' and currency-converted 'estimated_cost'.
  const top=modelShare(data?.models,'estimated_usd') || modelShare(data?.models,'estimated_cost');
  // Determine which model has the highest share of estimated CO₂ emissions.
  const carbon=modelShare(data?.models,'co2_g');
  // If no priced model share exists, differentiate between missing pricing data and zero recorded calls.
  if (!top) return data?.summary?.calls ? 'Pricing is unavailable. Review model coverage.' : 'No recorded usage yet.';
  // Append emissions share to the sentence if the top cost model is also the top emissions model.
  const extra=carbon && carbon.model===top.model ? ` and ${carbon.percent.toFixed(1)}% of estimated emissions` : '';
  // Return the formatted headline advising the user which model dominates known cost.
  return `${top.model} accounts for ${top.percent.toFixed(1)}% of known cost${extra}. Review its usage.`;
}

// Identify optimisation match kinds that are uncalibrated heuristics requiring manual review rather than confirmed exact savings.
export function isManualMatch(kind) {
  // Return true only for semantic/lexical candidate or heuristic cache match categories.
  return ['semantic_candidate','lexical_candidate','lexical_similarity','semantic_response_cache'].includes(kind);
}

// Find the day entry with the highest positive CO₂ estimate in a time-series trend array.
export function highestEmissionDay(rows) {
  // Filter out days with null, missing, or non-positive CO₂ estimates.
  const valid=(rows||[]).filter(r=>Number.isFinite(r.co2_g)&&r.co2_g>0);
  // Return the single peak emission day object, or null if no positive day exists.
  return valid.length?valid.reduce((a,b)=>b.co2_g>a.co2_g?b:a):null;
}
