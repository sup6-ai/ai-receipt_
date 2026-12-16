/*
 * ConfigurationPage.jsx
 *
 * What this file does in our project:
 *   This file implements the Organisation Configuration & Settings page for AI Receipt.
 *   Administrators and authorised members use it to configure organisation-wide currency,
 *   monthly spending budgets, monthly token allowances, cross-user prompt matching policies,
 *   department/team scoped budgets, and to inspect operator-managed pricing/carbon metadata
 *   and approved team answers.
 *
 * What it is responsible for:
 *   1. Providing the ScopedBudgets sub-component to create, edit, and remove independent
 *      monthly budget and token monitoring allocations per department or team.
 *   2. Loading and updating organisation preferences via "/api/settings" and displaying
 *      managed reference data (pricing snapshots, FX rate, carbon methodology) from
 *      "/api/reference".
 *   3. Gating privileged sections (budget.manage, policy.manage) and rendering the
 *      TeamAnswers management panel when cross-user repetition matching is enabled.
 */

// Import TeamAnswers to manage shared team-wide cached answers when cross-user matching is enabled.
import TeamAnswers from "../components/TeamAnswers";
// Import React and hooks for local form state (useState) and syncing loaded API data (useEffect).
import React, { useState, useEffect } from "react";
// Import the core API request wrapper for saving settings and scoped budgets.
import { api } from "../api";
// Import formatMoney (aliased as money) to format budget amounts with currency symbols.
import { formatMoney as money } from "../currency";
// Import numeric quantity formatting (amount) and data-fetching hook (useLoad).
import { amount, useLoad } from "../shared";

// Sub-component that lets budget managers configure monitoring limits per department or team.
function ScopedBudgets({ currency, onSaved }) {
  // Fetch the list of departments, teams, and existing budget allocations from the backend.
  const { data, error, reload } = useLoad("/api/settings/scoped-budgets");
  // Track the currently selected department name in the dropdown.
  const [department, setDepartment] = useState("");
  // Track the currently selected team name (empty string means "Entire department").
  const [team, setTeam] = useState("");
  // Hold editable draft values for currency, monthly spend budget, and monthly token allowance.
  const [draft, setDraft] = useState({ budget_currency: currency, monthly_budget: "", monthly_token_allowance: "" });
  // Track whether a save or remove API call is currently executing.
  const [busy, setBusy] = useState(false);
  // Store status or validation feedback message shown beneath the action buttons.
  const [message, setMessage] = useState("");
  // Look up whether the currently chosen department + team already has a saved allocation record.
  const selected = data?.allocations?.find(x => x.department === department && x.team === team);

  // Select a department (and optional team) and populate the draft fields with any existing allocation.
  function choose(d, t) {
    // Search loaded allocations for a matching department and team pair.
    const existing = data?.allocations?.find(x => x.department === d && x.team === t);
    // Update selected department state.
    setDepartment(d);
    // Update selected team state.
    setTeam(t);
    // Populate draft fields from the existing record, or fall back to defaults when none exists.
    setDraft({
      budget_currency: existing?.budget_currency || currency,
      monthly_budget: existing?.monthly_budget ?? "",
      monthly_token_allowance: existing?.monthly_token_allowance ?? ""
    });
    // Clear any previous status message when switching selections.
    setMessage("");
  }

  // Validate and persist (or remove when remove=true) the scoped budget allocation via PUT.
  async function save(remove = false) {
    // Convert empty string or removal action to null for monthly_budget; otherwise pass as string.
    const budget = remove || draft.monthly_budget === "" ? null : String(draft.monthly_budget);
    // Convert empty string or removal action to null for monthly_token_allowance; otherwise parse as Number.
    const tokens = remove || draft.monthly_token_allowance === "" ? null : Number(draft.monthly_token_allowance);
    // Guard against saving if no department has been selected yet.
    if (!department) return;
    // Validate that a provided monetary budget is a finite positive number up to 1 billion.
    if (budget !== null && (!Number.isFinite(Number(budget)) || Number(budget) <= 0 || Number(budget) > 1e9)) {
      setMessage("Enter a positive budget up to 1,000,000,000."); return;
    }
    // Validate that a provided token allowance is a positive safe integer up to 10^15.
    if (tokens !== null && (!Number.isSafeInteger(tokens) || tokens < 1 || tokens > 1e15)) {
      setMessage("Enter a positive whole token limit up to 1,000,000,000,000,000."); return;
    }
    // Ask for confirmation before clearing an existing saved allocation when both limits are null.
    if (budget === null && tokens === null && selected && !window.confirm("Remove this allocation?")) return;
    // Lock form controls while the PUT request is in flight.
    setBusy(true);
    // Send the updated allocation to the backend and handle success or error feedback.
    try {
      // Persist the department/team allocation via PUT /api/settings/scoped-budgets.
      await api("/api/settings/scoped-budgets", { method: "PUT", body: JSON.stringify({
        department, team, budget_currency: draft.budget_currency, monthly_budget: budget, monthly_token_allowance: tokens
      }) });
      // Clear draft numeric inputs if this call removed the allocation.
      if (remove) setDraft(x => ({...x, monthly_budget: "", monthly_token_allowance: ""}));
      // Re-fetch scoped budgets so the saved allocations summary reflects the change.
      await reload();
      // Display an appropriate confirmation message depending on whether limits were saved or cleared.
      setMessage(budget === null && tokens === null ? "Allocation removed." : "Allocation saved.");
      // Notify parent App/Configuration to refresh dashboard summary data if callback was supplied.
      await onSaved?.();
    } catch (e) { setMessage(e.message); }
    finally { setBusy(false); }
  }

  // Render the scoped department/team budget editor panel and list of existing saved allocations.
  return (
    <section className="panel">
      <h2>Department &amp; team budgets</h2>
      {/* Display any fetch error returned by useLoad */}
      {error && <div className="alert">{error}</div>}
      {/* Show loading placeholder until scoped-budget metadata arrives */}
      {!data ? <p>Loading…</p> : <>
        {/* Dropdown to choose which department's budget or teams to configure */}
        <label>Department<select disabled={busy} value={department} onChange={e => choose(e.target.value, "")}>
          <option value="">Select department</option>
          {data.departments.map(d => <option key={d} value={d}>{d}</option>)}
        </select></label>
        {/* Dropdown to target either the whole department or a specific team within it */}
        <label>Team<select disabled={busy || !department} value={team} onChange={e => choose(department, e.target.value)}>
          <option value="">Entire department</option>
          {data.teams.filter(x => x.department === department).map(x => <option key={x.team} value={x.team}>{x.team}</option>)}
        </select></label>
        {/* Show budget currency, monetary limit, token limit, and action buttons once a department is picked */}
        {department && <>
          {/* Currency selector with confirmation prompt if a budget amount is already typed */}
          <label>Budget currency<select disabled={busy} value={draft.budget_currency} onChange={e => {
            // Confirm before changing currency when an amount has been entered
            if (draft.monthly_budget !== "" && !window.confirm("Change the currency of this budget amount?")) return;
            // Update draft budget currency
            setDraft(x => ({...x, budget_currency:e.target.value}));
          }}><option value="INR">INR (₹)</option><option value="USD">USD ($)</option></select></label>
          {/* Numeric input for monthly spending budget */}
          <label>Monthly budget ({draft.budget_currency})<input disabled={busy} type="number" min="0" step="any" max="1000000000" placeholder="No budget" value={draft.monthly_budget} onChange={e => setDraft(x => ({...x, monthly_budget:e.target.value}))}/></label>
          {/* Numeric input for monthly token allocation */}
          <label>Monthly token allocation<input disabled={busy} type="number" min="1" step="1" max="1000000000000000" placeholder="No token limit" value={draft.monthly_token_allowance} onChange={e => setDraft(x => ({...x, monthly_token_allowance:e.target.value}))}/></label>
          {/* Save and Remove buttons for the active department/team allocation */}
          <div className="actions"><button className="primary" disabled={busy} onClick={() => save()}>Save allocation</button>{" "}
            <button className="secondary" disabled={busy || !selected} onClick={() => save(true)}>Remove allocation</button></div>
        </>}
        {/* Clarification note that limits are for monitoring rather than hard blocks */}
        <small>Monthly monitoring limits, not enforced caps. Department and team limits are independent.</small>
        {/* Show validation or save status feedback if present */}
        {message && <p>{message}</p>}
        {/* Collapsible quick-jump list of all currently saved department/team allocations */}
        {!!data.allocations.length && <details><summary>Saved allocations ({data.allocations.length})</summary>
          {data.allocations.map(x => <p key={JSON.stringify([x.department,x.team])}>
            {/* Clicking an allocation button loads it into the form above */}
            <button className="secondary" disabled={busy} onClick={() => choose(x.department,x.team)}>{x.department}{x.team ? ` / ${x.team}` : ""}</button>{" "}
            {x.monthly_budget != null ? money(x.monthly_budget,x.budget_currency) : "No budget"}
            {x.monthly_token_allowance != null ? ` · ${amount(x.monthly_token_allowance)} tokens` : ""}
          </p>)}
        </details>}
      </>}
    </section>
  );
}

// Export the Configuration page component; receives current user permissions and onSaved refresh hook.
export default function Configuration({ user, onSaved }) {
  // Check whether the signed-in user holds the "policy.manage" permission for cross-user matching controls.
  const policy = user.permissions.includes("policy.manage");
  // Load current organisation preferences from the backend.
  const { data, error } = useLoad("/api/settings");
  // Load operator-managed pricing, FX rate, and carbon methodology reference metadata.
  const { data: reference } = useLoad("/api/reference");
  // Hold editable form copy of the loaded settings object.
  const [form, setForm] = useState(null),
    // Store status or validation messages displayed below the save button.
    [msg, setMsg] = useState(""),
    // Track whether a save or budget-removal request is currently in flight.
    [busy, setBusy] = useState(false),
    // Hold an unsaved monthly budget override separately so changing display currency doesn't overwrite it silently.
    [budgetDraft, setBudgetDraft] = useState(null);

  // Sync fetched settings into local form state whenever /api/settings loads or updates.
  useEffect(() => {
    // Only initialize form state once settings data is available.
    if (data) {
      // Populate the editable form with server-returned preferences.
      setForm(data);
      // Reset any pending budget draft when fresh server state arrives.
      setBudgetDraft(null);
    }
  }, [data]);

  // If loading settings failed, render the error banner immediately.
  if (error) return <div className="alert">{error}</div>;
  // While settings are still loading, show a loading indicator.
  if (!form) return <p>Loading…</p>;

  // Validate inputs and save organisation preferences via PUT /api/settings.
  async function save() {
    // Read the token allowance input from form state.
    const limit = form.monthly_token_allowance;
    // Normalize empty/null values to null; otherwise convert to Number for validation.
    const allowance = limit == null || limit === "" ? null : Number(limit);
    // Validate that a non-null token allowance is a positive safe integer up to 10^15.
    if (
      allowance !== null &&
      (!Number.isSafeInteger(allowance) || allowance < 1 || allowance > 1e15)
    ) {
      setMsg("Enter a positive whole number up to 1,000,000,000,000,000.");
      return;
    }
    // Capture any edited monthly budget draft entered by the user.
    const value = budgetDraft;
    // If the user started editing the budget, ensure it is a finite positive number.
    if (
      budgetDraft !== null &&
      (value == null ||
        value === "" ||
        !Number.isFinite(Number(value)) ||
        Number(value) <= 0)
    ) {
      setMsg("Enter a positive budget.");
      return;
    }
    // Disable controls during the save request.
    setBusy(true);
    // Submit updated settings and merge the server's canonical response back into state.
    try {
      // Send updated preferences; include budget fields only if edited, and policy flag only if permitted.
      const result = await api("/api/settings", {
        method: "PUT",
        body: JSON.stringify({
          preferred_currency: form.preferred_currency,
          monthly_token_allowance: allowance,
          ...(budgetDraft !== null
            ? {
                budget_currency: form.preferred_currency,
                monthly_budget: String(value),
              }
            : {}),
          ...(policy
            ? { cross_user_repetition: form.cross_user_repetition }
            : {}),
        }),
      });
      // Merge server-confirmed fields back into the local form state.
      setForm((x) => ({ ...x, ...result }));
      // Clear the temporary budget draft now that it has been saved.
      setBudgetDraft(null);
      // Show confirmation feedback to the user.
      setMsg("Preferences saved.");
      // Notify parent component so global dashboard currency/budgets update immediately.
      await onSaved?.();
    } catch (e) {
      // Display any API error message returned during save.
      setMsg(e.message);
    } finally {
      // Re-enable controls once the request finishes.
      setBusy(false);
    }
  }

  // Render organisation preferences, optional scoped budgets, data-storage disclosure, reference data, and team answers.
  return (
    <>
      {/* Main panel for organisation-wide currency, budget, token allowance, and matching settings */}
      <section className="panel">
        <h2>Organisation preferences</h2>
        {/* Dropdown for selecting the application's primary display currency */}
        <label>
          Application currency
          <select
            value={form.preferred_currency}
            onChange={(e) => {
              // Confirm before discarding an unsaved budget draft when switching currency
              if (
                budgetDraft !== null &&
                !window.confirm(
                  "Discard unsaved budget amount and change currency?",
                )
              )
                return;
              // Update preferred display currency in form state
              setForm((x) => ({ ...x, preferred_currency: e.target.value }));
              // Clear the unsaved budget draft because it was tied to the prior currency
              setBudgetDraft(null);
            }}
          >
            <option value="USD">USD ($)</option>
            <option value="INR">INR (₹)</option>
          </select>
        </label>
        {/* Optional monthly monetary budget input bound to budgetDraft */}
        <label>
          Monthly AI budget ({form.preferred_currency})
          <input
            type="number"
            min="0.000001"
            step="any"
            value={
              budgetDraft ??
              (form.budget_currency === form.preferred_currency
                ? (form.monthly_budget ?? "")
                : "")
            }
            placeholder="Optional — enter a new amount"
            onChange={(e) => setBudgetDraft(e.target.value)}
          />
        </label>
        {/* Contextual helper note explaining how existing budgets behave when display currency changes */}
        <small>
          {budgetDraft === null &&
          form.monthly_budget != null &&
          form.budget_currency !== form.preferred_currency
            ? `Existing fixed budget: ${money(Number(form.monthly_budget), form.budget_currency)}. It will be preserved unless you enter a new amount.`
            : "Optional. Changing display currency alone preserves the existing budget."}
        </small>
        {/* Button to explicitly clear the organisation's monthly spending budget */}
        <button
          className="secondary"
          disabled={busy || form.monthly_budget == null}
          onClick={async () => {
            // Confirm destructive removal of the monthly budget limit
            if (!window.confirm("Remove the monthly budget limit?")) return;
            // Lock buttons while removal request runs
            setBusy(true);
            try {
              // Send null monthly_budget to clear the organisation's spending limit
              const result = await api("/api/settings", {
                method: "PUT",
                body: JSON.stringify({ monthly_budget: null }),
              });
              // Sync returned settings back into form state
              setForm((x) => ({ ...x, ...result }));
              // Clear any pending budget draft
              setBudgetDraft(null);
              // Inform user that the budget was removed
              setMsg("Budget removed.");
              // Trigger parent dashboard refresh
              await onSaved?.();
            } catch (e) {
              // Show error message if budget removal fails
              setMsg(e.message);
            } finally {
              // Re-enable controls
              setBusy(false);
            }
          }}
        >
          Remove budget
        </button>
        {/* Optional monthly token monitoring allocation across the organisation */}
        <label>
          Monthly token allocation
          <input
            type="number"
            min="1"
            max="1000000000000000"
            step="1"
            value={form.monthly_token_allowance ?? ""}
            placeholder="Optional"
            onChange={(e) =>
              setForm({ ...form, monthly_token_allowance: e.target.value })
            }
          />
        </label>
        {/* Note explaining UTC monthly reset and non-enforcing monitoring behavior */}
        <small>
          Shared across the organisation. Leave blank to track the spending
          budget. This meter resets monthly in UTC and does not limit usage.
        </small>
        {/* Policy toggle rendered only for users with policy.manage permission */}
        {policy && (
          <label className="check">
            <input
              type="checkbox"
              checked={form.cross_user_repetition}
              onChange={(e) =>
                setForm((x) => ({
                  ...x,
                  cross_user_repetition: e.target.checked,
                }))
              }
            />
            Allow organisation-wide exact and semantic prompt matching for
            consenting members. Turning this off deletes published team answers.
          </label>
        )}
        {/* Primary save button for organisation preferences */}
        <button className="primary" disabled={busy} onClick={save}>
          Save preferences
        </button>
        {/* Display save confirmation or validation error message */}
        {msg && <p>{msg}</p>}
      </section>
      {/* Render department/team budget manager only if user holds budget.manage permission */}
      {user.permissions.includes("budget.manage") && <ScopedBudgets currency={form.preferred_currency} onSaved={onSaved} />}
      {/* Collapsible privacy disclosure detailing what telemetry and matching artifacts are stored */}
      <details className="panel"><summary>What we store</summary><p>Usage records include model, token counts, cost and device/member identifiers. Eligible cached answers may be retained privately; approved team answers are shared only within authorised scope. Matching may retain fingerprints and embeddings. Raw prompt content is not required for usage telemetry.</p></details>
      {/* Read-only panel surfacing operator-maintained pricing, FX, and carbon reference sources */}
      <section className="panel">
        <h2>Managed reference data</h2>
        <p>
          No manual model rates, carbon coefficients or routing thresholds
          required. Prices are sourced and maintained by the service operator.
        </p>
        {/* Render reference links and snapshots once /api/reference resolves */}
        {reference && (
          <>
            {/* Official Copilot pricing source and snapshot timestamp */}
            <p>
              <a
                href={reference.prices_source}
                target="_blank"
                rel="noreferrer"
              >
                Official Copilot pricing
              </a>{" "}
              · Snapshot {reference.price_snapshot}
            </p>
            {/* Dynamic public model pricing source and latest refresh status */}
            <p>
              <a
                href={reference.dynamic_prices_source}
                target="_blank"
                rel="noreferrer"
              >
                Public model reference pricing
              </a>{" "}
              ·{" "}
              {reference.dynamic_price_snapshot ||
                "Waiting for first successful refresh"}
            </p>
            {/* Current USD to INR exchange rate and effective date if available */}
            <p>
              USD/INR:{" "}
              {reference.fx
                ? `${reference.fx.rate} (${reference.fx.date})`
                : "Unavailable — converted amounts may be unknown"}
            </p>
            {/* Description of the carbon emissions calculation basis */}
            <p>{reference.carbon_basis}</p>
            {/* Links to carbon methodology, energy scenario, and grid intensity references */}
            <p>
              <a
                href={reference.methodology_source}
                target="_blank"
                rel="noreferrer"
              >
                Antarctica methodology
              </a>{" "}
              ·{" "}
              <a
                href={reference.energy_source}
                target="_blank"
                rel="noreferrer"
              >
                Energy scenario
              </a>{" "}
              ·{" "}
              <a href={reference.grid_source} target="_blank" rel="noreferrer">
                Grid intensity
              </a>
            </p>
            {/* Status of operator-managed model routing recommendations */}
            <p>
              Model recommendations{" "}
              {reference.routing_enabled
                ? "Operator policy enabled; provider capability checks apply"
                : "Awaiting evaluated policy"}
            </p>
          </>
        )}
      </section>
      {/* Render TeamAnswers management section only for policy managers when cross-user matching is active */}
      {policy && form.cross_user_repetition && <TeamAnswers />}
    </>
  );
}
