import React, { useState } from "react";
import { Table } from "../components/Dashboard";
import Receipt, { downloadCompactReceiptPng } from "../components/Receipt";
export default function Receipts({ data, user, resolvedTheme, initialSelected = "" }) {
  const [trace, setTrace] = useState(""),
    [selected, setSelected] = useState(initialSelected);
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
        (x.co2_g == null ? "Unavailable" : "Historical estimate"),
    }));
  const traces = [
    ...new Set((data?.events || []).map((x) => x.trace).filter(Boolean)),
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
      if (/^[=+\-@\t\r]/.test(s)) s = "'" + s;
      return '"' + s.replaceAll('"', '""') + '"';
    };
    const csv = [
      cols.join(","),
      ...rows.map((r) => cols.map((k) => safe(r[k])).join(",")),
    ].join("\n");
    const u = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
    const a = document.createElement("a");
    a.href = u;
    a.download = "ai-receipts.csv";
    a.click();
    URL.revokeObjectURL(u);
  }
  return (
    <>
      <section className="panel">
        <h2>Itemised receipt</h2>
        <label>
          Select a recorded call
          <select
            value={rows.some(r=>r.id===selected) ? selected : ""}
            onChange={(e) => setSelected(e.target.value)}
          >
            <option value="">Latest available receipt</option>
            {rows.map((r) => (
              <option value={r.id} key={r.id}>
                {new Date(r.at).toLocaleString()} · {r.model || "Unknown model"}{" "}
                · {r.member}
              </option>
            ))}
          </select>
        </label>
        <div className="receipt-preview">
          <Receipt
            receipt={rows.find((r) => r.id === selected) || rows[0]}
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
      </section>
      <section className="panel">
        <div className="comparehead">
          <h2>Latest usage receipts</h2>
          <button
            className="secondary"
            onClick={exportCsv}
            disabled={!rows.length}
          >
            Export CSV
          </button>
        </div>
        <p>
          Reported usage, estimated cost and environmental estimates. Up to 200
          recent events. Missing values are unknown, not zero. These are not
          provider invoices.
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
      <section className="panel">
        <h2>Trace timeline</h2>
        <select value={trace} onChange={(e) => setTrace(e.target.value)}>
          <option value="">Select a trace</option>
          {traces.map((t) => (
            <option key={t}>{t}</option>
          ))}
        </select>
        <Table
          rows={(data?.events || [])
            .filter((x) => trace && x.trace === trace)
            .map((x) => ({ ...x, tool: x.details?.tool }))
            .sort((a, b) => new Date(a.at) - new Date(b.at))}
          cols={["at", "kind", "model", "tool", "duration_ms", "failed"]}
        />
      </section>
    </>
  );
}
