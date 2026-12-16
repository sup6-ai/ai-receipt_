/*
 * File: frontend/src/currency.js
 * What this file does in our project:
 *   Provides presentation-layer formatting utilities for monetary amounts (USD/INR)
 *   and physical/usage quantities (counts, grams/kg/mg of CO₂e, and kWh/Wh).
 * What it is responsible for:
 *   Ensuring missing or invalid metrics clearly read as "Unknown", preserving
 *   tiny non-zero values (like <$0.01 or <0.01 mg) instead of misleadingly rounding
 *   them to zero, and scaling metric prefixes for readability without mutating raw data.
 */
// Display only: backend owns currency conversion and full-precision amounts.

// Format a backend-converted monetary value in either USD or INR with 2 decimal places.
export function formatMoney(value, currency) {
  // Reject null/undefined, non-finite numbers, or unsupported currency codes by returning "Unknown".
  if (value == null || !Number.isFinite(Number(value)) || !['USD','INR'].includes(currency)) return 'Unknown';
  // Coerce the validated value into a JavaScript Number for numeric comparisons and formatting.
  const n = Number(value);
  // Build a locale-aware Intl currency formatter (Indian numbering for INR, US numbering for USD).
  const format = v => new Intl.NumberFormat(currency === 'INR' ? 'en-IN' : 'en-US', {style:'currency', currency, minimumFractionDigits:2, maximumFractionDigits:2}).format(v);
  // Keep tiny non-zero costs distinguishable from true zero by formatting them as "<$0.01" / "<₹0.01" (with minus sign if negative).
  if (n !== 0 && Math.abs(n) < 0.01) return `${n < 0 ? '−' : ''}<${format(0.01)}`;
  // Format zero and normal-sized amounts using the standard two-decimal currency formatter.
  return format(n);
}

// Format a numeric quantity with optional unit scaling (g -> kg/mg, kWh -> Wh) for clear dashboard display.
export function formatQuantity(value, unit = '') {
  // Guard against missing or non-finite numbers so unmeasured data never renders as "NaN".
  if (value == null || !Number.isFinite(Number(value))) return 'Unknown';
  // Store the working numeric magnitude and unit label so we can scale prefixes cleanly.
  let n = Number(value), u = unit;
  // Scale mass-based carbon units (grams, g CO₂, g CO₂e) into kilograms or milligrams when appropriate.
  if (u === 'g' || u === 'g CO₂' || u === 'g CO₂e') {
    // Convert large gram values (1000 g or more) into kilograms for readability.
    if (Math.abs(n) >= 1000) { n /= 1000; u = u.replace(/^g/, 'kg'); }
    // Convert very small non-zero gram values (< 0.01 g) into milligrams so small calls remain legible.
    else if (n !== 0 && Math.abs(n) < 0.01) { n *= 1000; u = u.replace(/^g/, 'mg'); }
  // Scale very small non-zero electricity figures from kilowatt-hours (kWh) into watt-hours (Wh).
  } else if (u === 'kWh' && n !== 0 && Math.abs(n) < 0.01) { n *= 1000; u = 'Wh'; }
  // Format sub-0.01 non-zero values as "<0.01" (preserving negative sign), otherwise format up to 2 decimals using Indian grouping.
  const shown = n !== 0 && Math.abs(n) < 0.01 ? `${n < 0 ? '−' : ''}<0.01` : n.toLocaleString('en-IN',{maximumFractionDigits:2});
  // Append the scaled unit (separated by a space) if a unit string was provided.
  return shown + (u ? ' ' + u : '');
}
