/*
 * File: frontend/src/components/Organization.jsx
 * Role in our project: Renders the "Organisation" view inside the AI Receipt dashboard.
 * Responsibilities:
 *   1. Displays a visual horizontal bar breakdown of token usage grouped by
 *      organisation, department, team, and member.
 *   2. Shows an empty-state fallback when no usage groups exist for the current filter.
 *   3. Renders a detailed allocation table with call counts, tokens, estimated USD cost,
 *      and failed call counts for each organisational group.
 */

// Import React so JSX syntax compiles and renders properly as a React component.
import React from 'react';
// Import the reusable Table and Empty components from Dashboard so we keep tables and empty states consistent across tabs.
import { Table, Empty } from './Dashboard';
// Import the hierarchy field keys and formatting helpers so group React keys, token counts, and USD values display cleanly.
import { keys, formatNumber, formatUsd } from '../api';

// Export the Organization view component, which receives the aggregated dashboard payload in `data`.
export default function Organization({ data }) {
  // Extract the grouped usage rows from the API response, defaulting to an empty array if `data` is not loaded yet.
  const groups = data?.groups || [];
  // Find the highest token count across all groups (minimum 1 to avoid dividing by zero when calculating bar widths).
  const maxTokens = Math.max(1, ...groups.map((group) => group.tokens));

  // Render the two-panel organisational breakdown (visual bar chart + detailed allocation table).
  return (
    <>
      {/* First panel: visual comparison of token consumption across org/dept/team/member groups */}
      <section className="panel">
        {/* Section heading explaining the four-level organisational hierarchy shown below */}
        <h2>Usage by organisation / department / team / member</h2>
        {/* Clarifying note reminding examiners/users that hierarchy labels come from local launch metadata, not SSO auth */}
        <p>Filter to a member above for a personal usage view. Labels are local launch metadata, not authenticated identities.</p>
        {/* Check whether we have any grouped records to display; otherwise show the shared Empty state */}
        {groups.length ? (
          // Map each organisational group to a labelled progress bar row
          groups.map((group) => (
            // Group row container; its React key joins org/dept/team/member using the first 4 hierarchy keys for uniqueness
            <div className="group" key={keys.slice(0, 4).map((key) => group[key]).join('/')}>
              {/* Left side: hierarchy label and summary metrics for this group */}
              <div>
                {/* Bold breadcrumb showing department, team, and member name */}
                <b>{group.dept} / {group.team} / {group.member}</b>
                {/* Secondary summary line with organisation name, call count, formatted tokens, and estimated USD */}
                <small>
                  {group.org} · {group.calls} calls · {formatNumber(group.tokens)} tokens · {formatUsd(group.estimated_usd)}
                </small>
              </div>
              {/* Right side: relative horizontal bar track comparing this group's tokens against the highest group */}
              <div className="bar">
                {/* Filled bar whose percentage width scales proportionally to `maxTokens` */}
                <span style={{ width: `${(100 * group.tokens) / maxTokens}%` }} />
              </div>
            </div>
          ))
        ) : (
          // Fallback component shown when no groups match the active dashboard filters
          <Empty />
        )}
      </section>

      {/* Second panel: full tabular breakdown for auditing exact numbers per group */}
      <section className="panel">
        {/* Heading for the tabular allocation breakdown */}
        <h2>Detailed allocation</h2>
        {/* Reusable Table component displaying every organisational column and metric */}
        <Table rows={groups} cols={['org', 'dept', 'team', 'member', 'calls', 'tokens', 'estimated_usd', 'failed']} />
      </section>
    </>
  );
}
