export function modelShare(rows, key) {
  const valid=(rows||[]).filter(r=>Number.isFinite(r[key]) && r[key]>=0);
  const total=valid.reduce((sum,r)=>sum+r[key],0);
  if (!total) return null;
  const top=valid.reduce((a,b)=>b[key]>a[key]?b:a);
  return {model:top.model||'Unknown model',percent:100*top[key]/total};
}
export function usageHeadline(data) {
  const top=modelShare(data?.models,'estimated_usd') || modelShare(data?.models,'estimated_cost');
  const carbon=modelShare(data?.models,'co2_g');
  if (!top) return data?.summary?.calls ? 'Pricing is unavailable. Review model coverage.' : 'No recorded usage yet.';
  const extra=carbon && carbon.model===top.model ? ` and ${carbon.percent.toFixed(1)}% of estimated emissions` : '';
  return `${top.model} accounts for ${top.percent.toFixed(1)}% of known cost${extra}. Review its usage.`;
}
export function isManualMatch(kind) {
  return ['semantic_candidate','lexical_candidate','lexical_similarity','semantic_response_cache'].includes(kind);
}
export function highestEmissionDay(rows) {
  const valid=(rows||[]).filter(r=>Number.isFinite(r.co2_g)&&r.co2_g>0);
  return valid.length?valid.reduce((a,b)=>b.co2_g>a.co2_g?b:a):null;
}
