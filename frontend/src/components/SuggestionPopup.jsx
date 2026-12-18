import React from 'react';
import { MetricGrid, Empty } from './Dashboard';
import { formatNumber } from '../api';

export default function SuggestionPopup({ data }) {
  const summary = data?.summary || {};
  const findings = data?.events?.filter((event) => event.kind !== 'inference') || [];

  const items = [
    ['Exact/similar reuses', formatNumber(summary.cache_reuses), 'New Copilot call avoided'],
    ['Repeated prompts', formatNumber(summary.repeat_prompts), 'Identical prompt fingerprints'],
    ['Potential loop signals', formatNumber(summary.loop_warnings), 'Same result / sequence detected'],
    ['Input tokens avoided (estimate)', formatNumber(summary.compression_estimate), 'Tokenizer comparison, not billed savings'],
  ];

  return (
    <>
      <MetricGrid items={items} />
      <section className="panel">
        <h2>Live optimisation findings</h2>
        <p>Native hooks analyse prompts and tool operations without rewriting them. Use the extension command for active optimisation.</p>
        {findings.length ? (
          findings.map((event) => (
            <div className="finding" key={event.id}>
              <div>
                <b>
                  {event.kind.replaceAll('_', ' ')} {event.details.warning ? '· Possible loop' : ''}
                </b>
                <small>
                  {new Date(event.at).toLocaleString()} · {event.member} · {event.model || event.details.tool || 'Copilot'}
                </small>
              </div>
              <div className="details">
                {event.details.tier && `Complexity ${event.details.score}/100 · ${event.details.tier} `}
                {event.details.repeat_count > 1 && `Repeated ${event.details.repeat_count} times. `}
                {event.details.compressed_chars < event.details.original_chars &&
                  `Possible compression: ${event.details.original_chars} → ${event.details.compressed_chars} chars. `}
                {event.details.action && `Action: ${event.details.action}. `}
                {event.details.input_tokenizer_count != null && `Input tokenizer count: ${event.details.input_tokenizer_count}. `}
                {event.details.accepted != null && `Useful: ${event.details.accepted ? 'yes' : 'not confirmed'}. `}
              </div>
            </div>
          ))
        ) : (
          <Empty />
        )}
      </section>
    </>
  );
}
