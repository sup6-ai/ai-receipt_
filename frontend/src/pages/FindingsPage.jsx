import React from 'react';
import { formatMoney, formatQuantity } from '../currency';
import { pretty } from '../shared';
import './optimisation.css';

const categories = {
  prompt_compression: 'Prompt compression',
  exact_response_cache: 'Answer reuse', exact_repetition: 'Answer reuse',
  semantic_response_cache: 'Answer reuse',
  model_switch: 'Model selection', model_guidance: 'Model selection',
};
const name = kind => categories[kind] || pretty(kind || 'Unknown');
const quantity = value => value == null ? '—' : formatQuantity(value);
const money = (value, currency) => value == null ? '—' : formatMoney(value, currency);
const status = value => value === 'accepted_executed' ? ['Applied','applied'] :
  value?.startsWith('accepted_') ? ['Accepted','accepted'] :
  value === 'rejected' ? ['Rejected','rejected'] : [pretty(value || 'Unknown'),'other'];

export default function Findings({data}) {
  const p = data?.optimization_performance || {};
  const currency = p.currency || data?.summary?.currency;
  const saved = data?.confirmed_savings;
  const history = (data?.optimisation_history || data?.findings || []).filter(f => f.status !== 'offered');
  const grouped = new Map();
  for (const row of p.breakdown || []) {
    if (!Number.isFinite(row.amount)) continue;
    const label = name(row.kind);
    grouped.set(label, (grouped.get(label) || 0) + row.amount);
  }
  const rows = [...new Set(['Prompt compression','Answer reuse','Model selection', ...grouped.keys()])].map(label => [label, grouped.get(label)]);
  const max = Math.max(0, ...rows.map(([,v]) => v || 0));
  const [page, setPage] = React.useState(0);
  const pageSize = 20;
  const current = Math.min(page, Math.max(0, Math.ceil(history.length/pageSize)-1));
  const cards = [
    ['Opportunities detected', quantity(p.opportunities), `Available potential: ${money(p.available_savings,currency)}`, ''],
    ['Optimisations accepted', quantity(p.accepted_reviews ?? p.accepted), '', 'applied'],
    ['Potential input tokens saved', quantity(p.accepted_input_tokens), 'Accepted estimates', 'tokens'],
    ['Estimated applied savings', money(saved?.amount,currency), saved?.amount == null ? (saved?.executions > 0 ? 'Applied · pricing or FX unavailable' : 'Awaiting execution evidence') : `${saved.status === 'verified' ? 'Reviewed billing savings' : saved.status === 'mixed_execution_and_reviewed' ? 'Reviewed + applied estimates' : 'Execution-backed estimate'}${saved?.reference_executions > 0 ? ' · reference rates' : ''}${saved?.priced_executions < saved?.executions ? ' · partial' : ''}`, 'applied'],
  ];
  return <div className="opt-compact">
    <div className="opt-grid">{cards.map(([label,value,note,tone]) => <article className="opt-card" key={label}><div>{label}</div><strong className={tone}>{value}</strong>{note && <small>{note}</small>}</article>)}</div>
    <section className="opt-section"><h2>Optimisation breakdown</h2>
      {rows.map(([label,value],i) => <div className="opt-breakdown" key={label}><div className="opt-line"><span>{label}</span><strong>{money(value,currency)}</strong></div><div className="opt-track"><div className={`opt-fill tone-${i%3}`} style={{width:`${max>0?Math.max(0,value||0)/max*100:0}%`}} /></div></div>)}
      <small>Accepted potential savings: {money(p.estimated_savings,currency)} · {p.priced_reviews ?? 0} of {p.accepted_reviews ?? 0} accepted reviews priced{p.reference_reviews > 0 ? ` · ${p.reference_reviews} reference estimates` : ''}</small>
    </section>
    <section className="opt-section"><h2>Optimisation history</h2><div className="opt-tablewrap"><table><thead><tr><th>Optimisation</th><th>Status</th><th>Potential tokens saved</th><th>Est. savings</th></tr></thead><tbody>
      {history.slice(current*pageSize,(current+1)*pageSize).map(f => {const [label,tone]=status(f.status); const c=f.comparison; const rejected=f.status==='rejected'; const applied=f.status==='accepted_executed' && !!c?.execution_basis; const value=applied?c?.applied_cost_saved:c?.potential_cost_saved; const usd=applied && c?.execution_basis==='sdk_provider_receipt'?c?.execution_estimated_usd:c?.potential_usd_saved; return <tr key={f.id}><td title={`${f.member || ''} · ${f.reason || ''}`}>{name(f.kind)}</td><td className={tone}>{label}</td><td>{rejected?'—':quantity(c?.potential_input_tokens_saved)}</td><td title={value == null ? (c?.unpriced_reason || 'No reliable rate or measured comparison available') : c?.basis}>{rejected?'—':value == null ? (f.status?.startsWith('accepted_') ? (usd != null ? 'FX unavailable' : c?.before?.input != null && c?.after?.input != null ? 'Rate unavailable' : 'Not measurable') : '—') : `${c?.estimate_quality === 'reference_benchmark' && c?.execution_basis !== 'sdk_provider_receipt' ? '≈ ' : ''}${money(value,currency)}`}</td></tr>})}
      {!history.length && <tr><td colSpan="4">No recorded optimisation decisions.</td></tr>}
    </tbody></table></div>{history.length>pageSize && <div className="opt-pages"><button disabled={current===0} onClick={()=>setPage(current-1)}>Previous</button><small>{current*pageSize+1}–{Math.min(history.length,(current+1)*pageSize)} of {history.length} recent</small><button disabled={(current+1)*pageSize>=history.length} onClick={()=>setPage(current+1)}>Next</button></div>}
    </section>
  </div>;
}
