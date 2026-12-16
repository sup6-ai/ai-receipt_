import ManualReview, { DecisionButtons } from "../components/ManualReview";
import React from "react";
import { Table, Empty } from "../components/Dashboard";
import { formatMoney as money } from "../currency";
import { amount, pretty } from "../shared";
export default function Findings({ data, user }) {
  const currency = data?.summary?.currency;
  return (
    <>
      <ManualReview data={data} user={user} />
      <section className="panel">
        <h2>Optimisation comparison bills</h2>
        <p>
          Each recommendation compares estimated prompt-input usage before and
          after. Output usage may be unknown. Offers can overlap, so potential
          savings are not added together. Accepting a recommendation is not
          proof of a provider-side saving.
        </p>
        {!(data?.findings || []).length && (
          <Empty message="Review a prompt or use a connected workspace for suggestions." />
        )}
        {(data?.findings || []).map((f) => (
          <article key={f.id} className="compare">
            <div className="comparehead">
              <div>
                <h3>{pretty(f.kind)}</h3>
                <small>
                  {f.member} · {new Date(f.at).toLocaleString()}
                </small>
              </div>
              <span className="status">{pretty(f.status)}</span>
            </div>
            <p>{f.reason}</p>
            {f.comparison ? (
              <>
                <table>
                  <thead>
                    <tr>
                      <th>Metric</th>
                      <th>Original</th>
                      <th>Proposed</th>
                      <th>Potential savings</th>
                    </tr>
                  </thead>
                  <tbody>
                    {[
                      [
                        "Model",
                        f.comparison.before.model,
                        f.comparison.after.model,
                        "—",
                      ],
                      [
                        "Input tokens",
                        amount(f.comparison.before.input),
                        amount(f.comparison.after.input),
                        amount(f.comparison.potential_input_tokens_saved),
                      ],
                      [
                        "Input cost",
                        money(f.comparison.before.amount, currency),
                        money(f.comparison.after.amount, currency),
                        money(f.comparison.potential_cost_saved, currency),
                      ],
                      [
                        "Input CO₂e (g)",
                        amount(f.comparison.before.co2_g),
                        amount(f.comparison.after.co2_g),
                        amount(f.comparison.potential_co2_g_saved),
                      ],
                    ].map((r, i) => (
                      <tr key={i}>
                        {r.map((v, j) => (
                          <td key={j}>{v ?? "Unknown"}</td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
                <small>{f.comparison.basis}</small>
              </>
            ) : (
              <small>
                Potential numerical savings are not known for this
                recommendation.
              </small>
            )}
            <DecisionButtons finding={f} />
          </article>
        ))}
      </section>
      <section className="panel">
        <h2>Decision history</h2>
        <Table rows={data?.finding_counts} cols={["kind", "status", "count"]} />
        <p>
          {data?.confirmed_savings?.status === "verified"
            ? "Reviewed billing evidence is shown in the savings card."
            : "Decision counts alone do not establish savings."}
        </p>
      </section>
    </>
  );
}
