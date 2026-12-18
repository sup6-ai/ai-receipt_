import React, { useState } from "react";
import { Table } from "../components/Dashboard";
import Receipt, {
  downloadCompactReceiptPng,
} from "../components/Receipt";

export default function Receipts({
  data,
  user,
  resolvedTheme,
  initialSelected = "",
}) {
  const [trace, setTrace] = useState("");
  const [selected, setSelected] = useState(initialSelected);

  const rows = (data?.events || [])
    .filter((x) => x.kind === "inference")
    .map((x) => ({
      ...x,

      price_basis:
        x.details?.price_basis ||
        (x.estimated_usd == null
          ? "Unavailable"
          : "Historical reference estimate"),

      estimate_basis:
        x.details?.environment_basis ||
        (x.co2_g == null
          ? "Unavailable"
          : "Historical estimate"),
    }));

  const traces = [
    ...new Set(
      (data?.events || [])
        .map((x) => x.trace)
        .filter(Boolean)
    ),
  ];

  function exportCsv() {
    const cols = [
      "at",
      "member",
      "dept",
      "team",
      "model",
      "input_tokens",
      "output_tokens",
      "cached_tokens",
      "estimated_cost",
      "currency",
      "fx_rate",
      "fx_date",
      "energy_kwh",
      "co2_g",
      "source",
      "price_basis",
      "estimate_basis",
    ];

    const safe = (v) => {
      let s = String(v ?? "");

      if (/^[=+\-@\t\r]/.test(s)) {
        s = "'" + s;
      }

      return '"' + s.replaceAll('"', '""') + '"';
    };

    const csv = [
      cols.join(","),
      ...rows.map((r) =>
        cols.map((k) => safe(r[k])).join(",")
      ),
    ].join("\n");

    const url = URL.createObjectURL(
      new Blob([csv], {
        type: "text/csv;charset=utf-8",
      })
    );

    const a = document.createElement("a");

    a.href = url;
    a.download = "ai-receipts.csv";
    a.click();

    URL.revokeObjectURL(url);
  }

  return (
    <>
      {/* Optional individual receipt */}

      <details
        className="panel no-print"
        open={initialSelected ? true : undefined}
      >
        <summary>
          Individual call receipt
        </summary>

        {rows.length > 0 ? (
          <>
            <label>
              Select a recorded call

              <select
                value={
                  rows.some((r) => r.id === selected)
                    ? selected
                    : ""
                }
                onChange={(e) =>
                  setSelected(e.target.value)
                }
              >
                <option value="">
                  Latest available receipt
                </option>

                {rows.map((r) => (
                  <option
                    value={r.id}
                    key={r.id}
                  >
                    {new Date(r.at).toLocaleString()}
                    {" · "}
                    {r.model || "Unknown model"}
                    {" · "}
                    {r.member}
                  </option>
                ))}
              </select>
            </label>

            <div className="receipt-preview">
              <Receipt
                receipt={
                  rows.find(
                    (r) => r.id === selected
                  ) || rows[0]
                }
                orgName={user.organisation}
                onDownload={(receipt) =>
                  downloadCompactReceiptPng({
                    receipt,
                    orgName: user.organisation,
                    resolvedTheme,
                  })
                }
              />
            </div>
          </>
        ) : (
          <p>No recorded calls available.</p>
        )}
      </details>

      {/* Recent usage records */}

      <section className="panel no-print">
        <div className="comparehead">
          <h2>Recent activity</h2>

          <button
            className="secondary"
            onClick={exportCsv}
            disabled={!rows.length}
          >
            Export activity CSV
          </button>
        </div>

        <p>
          Up to 200 recent events.
          Costs and environmental figures are estimates.
        </p>

        <Table
          rows={rows}
          cols={[
            "at",
            "member",
            "dept",
            "team",
            "model",
            "input_tokens",
            "output_tokens",
            "cached_tokens",
            "estimated_cost",
            "energy_kwh",
            "co2_g",
            "source",
            "estimate_basis",
          ]}
        />
      </section>

      {/* Optional trace timeline */}

      <details className="panel no-print">
        <summary>Trace timeline</summary>

        <label>
          Select a trace

          <select
            value={trace}
            onChange={(e) =>
              setTrace(e.target.value)
            }
          >
            <option value="">
              Select a trace
            </option>

            {traces.map((t) => (
              <option key={t} value={t}>
                {t}
              </option>
            ))}
          </select>
        </label>

        {trace && (
          <Table
            rows={(data?.events || [])
              .filter((x) => x.trace === trace)
              .map((x) => ({
                ...x,
                tool: x.details?.tool,
              }))
              .sort(
                (a, b) =>
                  new Date(a.at) - new Date(b.at)
              )}
            cols={[
              "at",
              "kind",
              "model",
              "tool",
              "duration_ms",
              "failed",
            ]}
          />
        )}
      </details>
    </>
  );
}