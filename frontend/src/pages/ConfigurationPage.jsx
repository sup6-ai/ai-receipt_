import TeamAnswers from "../components/TeamAnswers";
import React, { useState, useEffect } from "react";
import { api } from "../api";
import { formatMoney as money } from "../currency";
import { amount, useLoad } from "../shared";
function ScopedBudgets({ currency, onSaved }) {
  const { data, error, reload } = useLoad("/api/settings/scoped-budgets");
  const [department, setDepartment] = useState("");
  const [team, setTeam] = useState("");
  const [draft, setDraft] = useState({ budget_currency: currency, monthly_budget: "", monthly_token_allowance: "" });
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const selected = data?.allocations?.find(x => x.department === department && x.team === team);
  function choose(d, t) {
    const existing = data?.allocations?.find(x => x.department === d && x.team === t);
    setDepartment(d);
    setTeam(t);
    setDraft({
      budget_currency: existing?.budget_currency || currency,
      monthly_budget: existing?.monthly_budget ?? "",
      monthly_token_allowance: existing?.monthly_token_allowance ?? ""
    });
    setMessage("");
  }
  async function save(remove = false) {
    const budget = remove || draft.monthly_budget === "" ? null : String(draft.monthly_budget);
    const tokens = remove || draft.monthly_token_allowance === "" ? null : Number(draft.monthly_token_allowance);
    if (!department) return;
    if (budget !== null && (!Number.isFinite(Number(budget)) || Number(budget) <= 0 || Number(budget) > 1e9)) {
      setMessage("Enter a positive budget up to 1,000,000,000."); return;
    }
    if (tokens !== null && (!Number.isSafeInteger(tokens) || tokens < 1 || tokens > 1e15)) {
      setMessage("Enter a positive whole token limit up to 1,000,000,000,000,000."); return;
    }
    if (budget === null && tokens === null && selected && !window.confirm("Remove this allocation?")) return;
    setBusy(true);
    try {
      await api("/api/settings/scoped-budgets", { method: "PUT", body: JSON.stringify({
        department, team, budget_currency: draft.budget_currency, monthly_budget: budget, monthly_token_allowance: tokens
      }) });
      if (remove) setDraft(x => ({...x, monthly_budget: "", monthly_token_allowance: ""}));
      await reload();
      setMessage(budget === null && tokens === null ? "Allocation removed." : "Allocation saved.");
      await onSaved?.();
    } catch (e) { setMessage(e.message); }
    finally { setBusy(false); }
  }
  return <section className="panel">
    <h2>Department &amp; team budgets</h2>
    {error && <div className="alert">{error}</div>}
    {!data ? <p>Loading…</p> : <>
      <label>Department<select disabled={busy} value={department} onChange={e => choose(e.target.value, "")}>
        <option value="">Select department</option>
        {data.departments.map(d => <option key={d} value={d}>{d}</option>)}
      </select></label>
      <label>Team<select disabled={busy || !department} value={team} onChange={e => choose(department, e.target.value)}>
        <option value="">Entire department</option>
        {data.teams.filter(x => x.department === department).map(x => <option key={x.team} value={x.team}>{x.team}</option>)}
      </select></label>
      {department && <>
        <label>Budget currency<select disabled={busy} value={draft.budget_currency} onChange={e => {
          if (draft.monthly_budget !== "" && !window.confirm("Change the currency of this budget amount?")) return;
          setDraft(x => ({...x, budget_currency:e.target.value}));
        }}><option value="INR">INR (₹)</option><option value="USD">USD ($)</option></select></label>
        <label>Monthly budget ({draft.budget_currency})<input disabled={busy} type="number" min="0" step="any" max="1000000000" placeholder="No budget" value={draft.monthly_budget} onChange={e => setDraft(x => ({...x, monthly_budget:e.target.value}))}/></label>
        <label>Monthly token allocation<input disabled={busy} type="number" min="1" step="1" max="1000000000000000" placeholder="No token limit" value={draft.monthly_token_allowance} onChange={e => setDraft(x => ({...x, monthly_token_allowance:e.target.value}))}/></label>
        <div className="actions"><button className="primary" disabled={busy} onClick={() => save()}>Save allocation</button>{" "}
          <button className="secondary" disabled={busy || !selected} onClick={() => save(true)}>Remove allocation</button></div>
      </>}
      <small>Monthly monitoring limits, not enforced caps. Department and team limits are independent.</small>
      {message && <p>{message}</p>}
      {!!data.allocations.length && <details><summary>Saved allocations ({data.allocations.length})</summary>
        {data.allocations.map(x => <p key={JSON.stringify([x.department,x.team])}>
          <button className="secondary" disabled={busy} onClick={() => choose(x.department,x.team)}>{x.department}{x.team ? ` / ${x.team}` : ""}</button>{" "}
          {x.monthly_budget != null ? money(x.monthly_budget,x.budget_currency) : "No budget"}
          {x.monthly_token_allowance != null ? ` · ${amount(x.monthly_token_allowance)} tokens` : ""}
        </p>)}
      </details>}
    </>}
  </section>;
}

export default function Configuration({ user, onSaved }) {
  const policy = user.permissions.includes("policy.manage");
  const { data, error } = useLoad("/api/settings");
  const { data: reference } = useLoad("/api/reference");
  const [form, setForm] = useState(null),
    [msg, setMsg] = useState(""),
    [busy, setBusy] = useState(false),
    [budgetDraft, setBudgetDraft] = useState(null);
  useEffect(() => {
    if (data) {
      setForm(data);
      setBudgetDraft(null);
    }
  }, [data]);
  if (error) return <div className="alert">{error}</div>;
  if (!form) return <p>Loading…</p>;
  async function save() {
    const limit = form.monthly_token_allowance;
    const allowance = limit == null || limit === "" ? null : Number(limit);
    if (
      allowance !== null &&
      (!Number.isSafeInteger(allowance) || allowance < 1 || allowance > 1e15)
    ) {
      setMsg("Enter a positive whole number up to 1,000,000,000,000,000.");
      return;
    }
    const value = budgetDraft;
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
    setBusy(true);
    try {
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
      setForm((x) => ({ ...x, ...result }));
      setBudgetDraft(null);
      setMsg("Preferences saved.");
      await onSaved?.();
    } catch (e) {
      setMsg(e.message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <section className="panel">
        <h2>Organisation preferences</h2>
        <label>
          Application currency
          <select
            value={form.preferred_currency}
            onChange={(e) => {
              if (
                budgetDraft !== null &&
                !window.confirm(
                  "Discard unsaved budget amount and change currency?",
                )
              )
                return;
              setForm((x) => ({ ...x, preferred_currency: e.target.value }));
              setBudgetDraft(null);
            }}
          >
            <option value="USD">USD ($)</option>
            <option value="INR">INR (₹)</option>
          </select>
        </label>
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
        <small>
          {budgetDraft === null &&
          form.monthly_budget != null &&
          form.budget_currency !== form.preferred_currency
            ? `Existing fixed budget: ${money(Number(form.monthly_budget), form.budget_currency)}. It will be preserved unless you enter a new amount.`
            : "Optional. Changing display currency alone preserves the existing budget."}
        </small>
        <button
          className="secondary"
          disabled={busy || form.monthly_budget == null}
          onClick={async () => {
            if (!window.confirm("Remove the monthly budget limit?")) return;
            setBusy(true);
            try {
              const result = await api("/api/settings", {
                method: "PUT",
                body: JSON.stringify({ monthly_budget: null }),
              });
              setForm((x) => ({ ...x, ...result }));
              setBudgetDraft(null);
              setMsg("Budget removed.");
              await onSaved?.();
            } catch (e) {
              setMsg(e.message);
            } finally {
              setBusy(false);
            }
          }}
        >
          Remove budget
        </button>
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
        <small>
          Shared across the organisation. Leave blank to track the spending
          budget. This meter resets monthly in UTC and does not limit usage.
        </small>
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
        <button className="primary" disabled={busy} onClick={save}>
          Save preferences
        </button>
        {msg && <p>{msg}</p>}
      </section>
      {user.permissions.includes("budget.manage") && <ScopedBudgets currency={form.preferred_currency} onSaved={onSaved} />}
      <details className="panel"><summary>What we store</summary><p>Usage records include model, token counts, cost and device/member identifiers. Eligible cached answers may be retained privately; approved team answers are shared only within authorised scope. Matching may retain fingerprints and embeddings. Raw prompt content is not required for usage telemetry.</p></details>
      <section className="panel">
        <h2>Managed reference data</h2>
        <p>
          No manual model rates, carbon coefficients or routing thresholds
          required. Prices are sourced and maintained by the service operator.
        </p>
        {reference && (
          <>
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
            <p>
              USD/INR:{" "}
              {reference.fx
                ? `${reference.fx.rate} (${reference.fx.date})`
                : "Unavailable — converted amounts may be unknown"}
            </p>
            <p>{reference.carbon_basis}</p>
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
            <p>
              Model recommendations{" "}
              {reference.routing_enabled
                ? "Operator policy enabled; provider capability checks apply"
                : "Awaiting evaluated policy"}
            </p>
          </>
        )}
      </section>
      {policy && form.cross_user_repetition && <TeamAnswers />}
    </>
  );
}
