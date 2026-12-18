// Display only: backend owns currency conversion and full-precision amounts.
export function formatMoney(value, currency) {
  if (value == null || !Number.isFinite(Number(value)) || !['USD','INR'].includes(currency)) return 'Unknown';
  const n = Number(value);
  const format = v => new Intl.NumberFormat(currency === 'INR' ? 'en-IN' : 'en-US', {style:'currency', currency, minimumFractionDigits:2, maximumFractionDigits:2}).format(v);
  if (n !== 0 && Math.abs(n) < 0.01) return `${n < 0 ? '−' : ''}<${format(0.01)}`;
  return format(n);
}
export function formatQuantity(value, unit = '') {
  if (value == null || !Number.isFinite(Number(value))) return 'Unknown';
  let n = Number(value), u = unit;
  if (u === 'g' || u === 'g CO₂' || u === 'g CO₂e') {
    if (Math.abs(n) >= 1000) { n /= 1000; u = u.replace(/^g/, 'kg'); }
    else if (n !== 0 && Math.abs(n) < 0.01) { n *= 1000; u = u.replace(/^g/, 'mg'); }
  } else if (u === 'kWh' && n !== 0 && Math.abs(n) < 0.01) { n *= 1000; u = 'Wh'; }
  const shown = n !== 0 && Math.abs(n) < 0.01 ? `${n < 0 ? '−' : ''}<0.01` : n.toLocaleString('en-IN',{maximumFractionDigits:2});
  return shown + (u ? ' ' + u : '');
}
