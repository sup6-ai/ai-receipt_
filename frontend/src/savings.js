// Reporting values are estimates from the backend. Never convert missing prices to zero.
import { formatMoney, formatQuantity } from './currency.js';

export function estimateDisplay(amount, tokens, currency, empty, missing) {
  if (Number.isFinite(amount)) {
    return {value: amount < 0 ? `${formatMoney(-amount, currency)} extra` : formatMoney(amount, currency), unit: null};
  }
  if (Number.isFinite(tokens) && tokens > 0) {
    return {value: `${formatQuantity(tokens)} tokens`, unit: missing};
  }
  return {value: empty, unit: null};
}

export function savingsSummary(perf = {}, summary = {}) {
  const currency = perf.currency || summary.currency;
  const accepted = perf.accepted_reviews ?? perf.accepted ?? 0;
  const open = perf.open_reviews ?? 0;
  const openPriced = perf.open_priced_reviews ?? perf.available_reviews ?? 0;
  const acceptedPriced = perf.priced_reviews ?? 0;
  const fxMissing = currency === 'INR' && !(Number(summary.fx?.rate) > 0);
  const unavailable = (priced) => fxMissing && priced > 0 ? 'Exchange rate unavailable' : 'Cost unavailable';
  const openMissing = openPriced > 0 && !fxMissing && !perf.available_reviews ? 'No non-negative cost estimate' : unavailable(openPriced);
  const acceptedMissing = unavailable(acceptedPriced);
  const openEmpty = !open ? 'No open reviews' : openMissing;
  return {
    currency, open, accepted, openPriced, acceptedPriced,
    available: estimateDisplay(perf.available_savings, perf.available_input_tokens, currency, openEmpty, openMissing),
    acceptedEstimate: estimateDisplay(perf.estimated_savings, perf.accepted_input_tokens, currency, accepted ? acceptedMissing : 'No accepted reviews', acceptedMissing),
  };
}
