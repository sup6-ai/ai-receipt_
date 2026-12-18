/*
 * ReceiptsPage.jsx
 *
 * What this file does in our project:
 *   This file implements the "Receipts" page of our AI usage tracker frontend,
 *   allowing users to inspect individual AI call receipts, export usage logs as
 *   CSV files, and trace multi-step agent execution timelines.
 *
 * What it is responsible for:
 *   1. Letting users pick any recorded inference event to preview an itemised
 *      receipt card and download it as a PNG image.
 *   2. Normalizing pricing and environmental estimation basis labels for display.
 *   3. Providing a spreadsheet-safe CSV export of up to 200 recent inference events.
 *   4. Rendering a chronological trace timeline table for debugging multi-call
 *      agent runs (model calls and tool invocations sharing a trace ID).
 */

// Import React and the useState hook to track the active trace filter and selected receipt ID.
import React, { useState } from "react";
// Import the reusable Table component for rendering receipt logs and trace timelines.
import { Table } from "../components/Dashboard";
// Import the Receipt visual card component and its PNG image export helper.
import Receipt, { downloadCompactReceiptPng } from "../components/Receipt";

// Receipts is the default exported page component receiving usage data, the signed-in user,
// the active color theme, and an optional pre-selected receipt ID (e.g., from OverviewPage).
export default function Receipts({ data, user, resolvedTheme, initialSelected = "" }) {
  // Store the selected trace ID for the timeline table and the selected receipt ID for the card preview.
  const [trace, setTrace] = useState(""),
    [selected, setSelected] = useState(initialSelected);
  // Extract only "inference" events from the payload and compute human-readable fallback labels
  // for both price_basis and estimate_basis when older records omit explicit metadata.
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
  // Collect a unique list of all non-empty trace identifiers present across events for the timeline dropdown.
  const traces = [
    ...new Set((data?.events || []).map((x) => x.trace).filter(Boolean)),
  ];
  // Build and download a CSV file containing all visible inference receipt rows.
  function exportCsv() {
    // Define the exact column order to include in the exported CSV spreadsheet.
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
    // Escape each cell safely: neutralize spreadsheet formula injection (leading =, +, -, @, tab, CR)
    // by prefixing a single quote, then wrap in double quotes with internal quotes doubled.
    const safe = (v) => {
      let s = String(v ?? "");
      if (/^[=+\-@\t\r]/.test(s)) s = "'" + s;
      return '"' + s.replaceAll('"', '""') + '"';
    };
    // Join the header line and every formatted row into a single newline-delimited CSV string.
    const csv = [
      cols.join(","),
      ...rows.map((r) => cols.map((k) => safe(r[k])).join(",")),
    ].join("\n");
    // Create a temporary in-memory Blob URL for the CSV text so the browser can download it.
    const u = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
    // Create an off-screen anchor element to trigger the file download.
    const a = document.createElement("a");
    // Point the anchor to the Blob object URL.
    a.href = u;
    // Set the default filename shown in the user's Save dialog.
    a.download = "ai-receipts.csv";
    // Programmatically click the anchor to initiate the download.
    a.click();
    // Release the temporary Blob URL immediately after triggering the download to avoid memory leaks.
    URL.revokeObjectURL(u);
  }
  // Render the three stacked panels: itemised receipt preview, receipts table, and trace timeline.
  return (
    <>
      {/* Panel 1: Interactive itemised receipt card with call selector and PNG export */}
      <section className="panel">
        <h2>Itemised receipt</h2>
        {/* Dropdown allowing the user to pick a specific inference call to inspect */}
        <label>
          Select a recorded call
          <select
            value={rows.some(r=>r.id===selected) ? selected : ""}
            onChange={(e) => setSelected(e.target.value)}
          >
            {/* Default option falls back to displaying the newest receipt */}
            <option value="">Latest available receipt</option>
            {/* Render one option per inference call showing timestamp, model, and member */}
            {rows.map((r) => (
              <option value={r.id} key={r.id}>
                {new Date(r.at).toLocaleString()} · {r.model || "Unknown model"}{" "}
                · {r.member}
              </option>
            ))}
          </select>
        </label>
        {/* Visual receipt card displaying either the chosen call or the latest call as fallback */}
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
      {/* Panel 2: Full tabular log of recent inference receipts with CSV export */}
      <section className="panel">
        {/* Header bar pairing the section title with the CSV export button */}
        <div className="comparehead">
          <h2>Latest usage receipts</h2>
          {/* Disabled when no inference rows are available to export */}
          <button
            className="secondary"
            onClick={exportCsv}
            disabled={!rows.length}
          >
            Export CSV
          </button>
        </div>
        {/* Explanatory disclaimer clarifying data window (up to 200 events) and non-invoice status */}
        <p>
          Reported usage, estimated cost and environmental estimates. Up to 200
          recent events. Missing values are unknown, not zero. These are not
          provider invoices.
        </p>
        {/* Tabular view of all inference receipt attributes */}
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
      {/* Panel 3: Chronological trace timeline for inspecting multi-step agent traces */}
      <section className="panel">
        <h2>Trace timeline</h2>
        {/* Dropdown to choose which trace ID to inspect */}
        <select value={trace} onChange={(e) => setTrace(e.target.value)}>
          <option value="">Select a trace</option>
          {/* Populate one option per distinct trace ID */}
          {traces.map((t) => (
            <option key={t}>{t}</option>
          ))}
        </select>
        {/* Filter events matching the selected trace, surface nested tool names, and sort oldest-to-newest */}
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
