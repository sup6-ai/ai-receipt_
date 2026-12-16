// Presentation only. Amounts are already converted by FastAPI.
export function formatMoney(value, currency) {
  if (value == null || !Number.isFinite(Number(value))) return 'Unknown';
  if (!['USD', 'INR'].includes(currency)) return 'Unknown';
  return new Intl.NumberFormat(currency === 'INR' ? 'en-IN' : 'en-US', {
    style: 'currency', currency, minimumFractionDigits: 2,
    maximumFractionDigits: Math.abs(Number(value)) > 0 && Math.abs(Number(value)) < 0.01 ? 8 : 2
  }).format(Number(value));
}
