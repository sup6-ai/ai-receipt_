import React from 'react';
import { Table, Empty } from './Dashboard';
import { keys, formatNumber, formatUsd } from '../api';

export default function Organization({ data }) {
  const groups = data?.groups || [];
  const maxTokens = Math.max(1, ...groups.map((group) => group.tokens));

  return (
    <>
      <section className="panel">
        <h2>Usage by organisation / department / team / member</h2>
        <p>Filter to a member above for a personal usage view. Labels are local launch metadata, not authenticated identities.</p>
        {groups.length ? (
          groups.map((group) => (
            <div className="group" key={keys.slice(0, 4).map((key) => group[key]).join('/')}>
              <div>
                <b>{group.dept} / {group.team} / {group.member}</b>
                <small>
                  {group.org} · {group.calls} calls · {formatNumber(group.tokens)} tokens · {formatUsd(group.estimated_usd)}
                </small>
              </div>
              <div className="bar">
                <span style={{ width: `${(100 * group.tokens) / maxTokens}%` }} />
              </div>
            </div>
          ))
        ) : (
          <Empty />
        )}
      </section>

      <section className="panel">
        <h2>Detailed allocation</h2>
        <Table rows={groups} cols={['org', 'dept', 'team', 'member', 'calls', 'tokens', 'estimated_usd', 'failed']} />
      </section>
    </>
  );
}
