/*
 * TeamPage.jsx
 *
 * What this file does in our project:
 *   This file implements the "Team" (access and membership management) page of
 *   the frontend, used by owners, admins, department heads, and team leads.
 *
 * What it is responsible for:
 *   1. Creating single-use 7-day member invitation codes and shareable invite links
 *      scoped to the current user's permissions (organisation, department, or team).
 *   2. Listing members visible in the current user's scope along with their
 *      department, team, active status, and assigned roles.
 *   3. Allowing authorized managers to edit a member's department, team, primary
 *      role, additional roles, and active status via PATCH /api/members/:id.
 *   4. Supporting password-confirmed organisation ownership transfer from the
 *      owner to an active admin.
 */

// Import React and useState to manage form inputs, staged member edits, and status notices.
import React, { useState } from "react";
// Import the low-level api fetch helper for sending PATCH requests when updating members.
import { api } from "../api";
// Import shared helpers: post for POST requests, useLoad for fetching data on mount/reload, and FormField for labeled inputs.
import { post, useLoad, FormField } from "../shared";

// Team is the default exported page component receiving the current `user` session and `onLogout` callback.
export default function Team({ user, onLogout }) {
  // Determine whether the current user is the organisation owner (has permission to manage admins).
  const owner = user.permissions.includes("admins.manage");
  // Check if the user has organisation-wide member visibility and editing scope.
  const org = user.member_scope === "organisation";
  // Check if the user is restricted to a single team scope (team leads can invite to their team, not edit members).
  const lead = user.member_scope === "team";
  // Build the list of assignable roles; only the owner is allowed to assign the "admin" role.
  const available = [
    "member",
    "team_lead",
    "department_head",
    "finance",
    "finance_manager",
    ...(owner ? ["admin"] : []),
  ];
  // Track which admin member is currently targeted for an ownership transfer confirmation prompt (or null).
  const [target, setTarget] = useState(null);
  // Track the owner's current password typed into the ownership transfer confirmation form.
  const [password, setPassword] = useState("");
  // Handle the ownership transfer form submission by verifying the owner's password and logging out.
  async function transfer(e) {
    // Prevent default browser form submission / page reload.
    e.preventDefault();
    // Submit the ownership transfer request; on success, immediately sign out since roles changed.
    try {
      await post("/api/ownership/" + target.id, { password });
      onLogout();
    } catch (err) {
      // Surface any server or validation error message in the page notice banner.
      setNotice(err.message);
    } finally {
      // Always clear the sensitive password input from state once the request completes.
      setPassword("");
    }
  }

  // Fetch the list of members in the user's scope and expose a reload function after edits.
  const { data, error, reload } = useLoad("/api/members");
  // State variables for the invite form, feedback banner, generated invite code, and per-member unsaved edits.
  const [email, setEmail] = useState(""),
    [department, setDepartment] = useState(user.department),
    [team, setTeam] = useState(user.team),
    [notice, setNotice] = useState(""),
    [code, setCode] = useState(""),
    [edits, setEdits] = useState({});
  // Handle creating a new member invitation via POST /api/invitations.
  async function invite(e) {
    // Prevent default HTML form submission.
    e.preventDefault();
    // Clear any previous notice and invite code before starting the new request.
    setNotice("");
    setCode("");
    // Post the invitation payload and display the returned code and 7-day expiry notice.
    try {
      const r = await post("/api/invitations", { email, department, team });
      setCode(r.invite);
      setNotice(`Invite created for ${r.email}; expires in 7 days.`);
    } catch (e) {
      // Display any API error (e.g., invalid email or duplicate user) in the notice area.
      setNotice(e.message);
    }
  }
  // Persist staged edits for a specific member `m` via PATCH /api/members/:id.
  async function save(m) {
    // Send only the modified fields recorded in `edits[m.id]`, then clear staged edits and reload members.
    try {
      await api(`/api/members/${m.id}`, {
        method: "PATCH",
        body: JSON.stringify(edits[m.id]),
      });
      setEdits({});
      reload();
      setNotice("Saved. This member must sign in and reconnect their devices.");
    } catch (e) {
      // Show error details if the update fails (e.g., permission check or validation error).
      setNotice(e.message);
    }
  }
  // Render the invitation creation panel and the member management directory panel.
  return (
    <>
      {/* Panel 1: Invite a new member to the organisation/department/team */}
      <section className="panel">
        <h2>Invite a member</h2>
        {/* Explain how private invitation codes bind identity and team on login */}
        <p>
          Send the invitation code to the intended person privately. Their login
          establishes their identity and team.
        </p>
        {/* Invitation form with email, scope-constrained department/team fields, and submit button */}
        <form onSubmit={invite} className="formrow">
          {/* Email address input for the invited colleague */}
          <FormField
            label="Member email"
            type="email"
            value={email}
            onChange={setEmail}
          />
          {/* Organisation-scoped users can type any department; department/team-scoped users see their fixed department */}
          {org ? (
            <FormField
              label="Department"
              value={department}
              onChange={setDepartment}
            />
          ) : (
            <span>{department}</span>
          )}
          {/* Team leads are locked to their own team; higher scopes can specify any team name */}
          {lead ? (
            <span>{team}</span>
          ) : (
            <FormField label="Team" value={team} onChange={setTeam} />
          )}
          {/* Submit button triggering the invite() handler */}
          <button className="primary">Create invitation</button>
        </form>
        {/* Show status messages such as invite creation confirmation, clipboard status, or errors */}
        {notice && <p className="hint">{notice}</p>}
        {/* Once an invite code is generated, display it in a read-only field with copy-code and copy-link buttons */}
        {code && (
          <div className="invite">
            {/* Read-only input holding the raw invitation code */}
            <input readOnly value={code} />
            {/* Copy just the raw invite code to the clipboard */}
            <button
              className="secondary"
              onClick={() =>
                navigator.clipboard
                  .writeText(code)
                  .then(() => setNotice("Invitation copied."))
                  .catch(() => setNotice("Copy the displayed code manually."))
              }
            >
              Copy code
            </button>
            {/* Copy a full hash-based deep link that pre-fills the invite code on the login/signup screen */}
            <button
              className="secondary"
              onClick={() =>
                navigator.clipboard
                  .writeText(
                    `${location.origin}/#invite=${encodeURIComponent(code)}`,
                  )
                  .then(() => setNotice("Invitation link copied."))
                  .catch(() => setNotice("Copy the code manually."))
              }
            >
              Copy link
            </button>
          </div>
        )}
      </section>
      {/* Panel 2: Member list, role/team editing controls, and ownership transfer flow */}
      <section className="panel">
        <h2>Members in your {user.member_scope}</h2>
        {/* Inform managers that saving member changes invalidates that member's active sessions */}
        <p>
          Everyone has personal AI access. Saving changes signs the member out
          of all devices.
        </p>
        {/* Show fetch error if loading /api/members failed */}
        {error && <p className="alert">{error}</p>}
        {/* Modal-like inline confirmation form shown when the owner initiates an ownership transfer */}
        {target && (
          <form onSubmit={transfer} className="panel">
            <h3>Transfer ownership to {target.email}?</h3>
            <p>You will become an admin. Both accounts will be signed out.</p>
            {/* Require current password verification before transferring organisation ownership */}
            <FormField
              label="Your current password"
              type="password"
              value={password}
              onChange={setPassword}
            />
            {/* Confirm and execute the ownership transfer */}
            <button className="primary">Confirm transfer</button>
            {/* Cancel transfer: wipe typed password and dismiss the confirmation form */}
            <button
              type="button"
              className="secondary"
              onClick={() => {
                setPassword("");
                setTarget(null);
              }}
            >
              Cancel
            </button>
          </form>
        )}
        {/* Iterate over every member returned by /api/members and render their summary + edit controls */}
        {(data || []).map((m) => {
          // Combine primary role and any extra roles into one list for display and permission checks.
          const assigned = [m.role, ...m.extra_roles];
          // Enforce frontend editability rules: cannot edit self, cannot edit owner, team leads cannot edit,
          // only owner can edit admins, and non-org managers can only edit plain "member" accounts.
          const editable =
            m.id !== user.id &&
            m.role !== "owner" &&
            !lead &&
            (owner || !assigned.includes("admin")) &&
            (org || assigned.join() === "member");
          // Read staged edits for this member if present; otherwise fall back to their persisted values.
          const val = edits[m.id] || {
            department: m.department,
            team: m.team,
            active: m.active,
            role: m.role,
            extra_roles: m.extra_roles,
          };
          // Helper to merge a partial field change into `edits[m.id]` without mutating other members' edits.
          function edit(change) {
            setEdits((old) => ({ ...old, [m.id]: { ...val, ...change } }));
          }
          // Render the individual member row card.
          return (
            <article key={m.id} className="access-row">
              {/* Member display name and email address */}
              <strong>
                {m.name} · {m.email}
              </strong>
              {/* Department / team placement, human-readable role list, and inactive flag if deactivated */}
              <p>
                {m.department} / {m.team} ·{" "}
                {assigned.join(" + ").replaceAll("_", " ")}
                {!m.active && " · Inactive"}
              </p>
              {/* Only render editing inputs and action buttons if the current user is allowed to edit this member */}
              {editable && (
                <>
                  {/* Inline form controls for department, team, primary role, and active status */}
                  <div className="formrow">
                    {/* Only organisation-scoped users can reassign a member across departments */}
                    {org && (
                      <FormField
                        label="Department"
                        value={val.department}
                        onChange={(department) => edit({ department })}
                      />
                    )}
                    {/* Editable team name input */}
                    <FormField
                      label="Team"
                      value={val.team}
                      onChange={(team) => edit({ team })}
                    />
                    {/* Only organisation-scoped users can change roles or activate/deactivate accounts */}
                    {org && (
                      <>
                        {/* Primary role dropdown; also strips the newly chosen primary role from extra_roles to prevent duplicates */}
                        <label>
                          Primary role
                          <select
                            value={val.role}
                            onChange={(e) =>
                              edit({
                                role: e.target.value,
                                extra_roles: val.extra_roles.filter(
                                  (r) => r !== e.target.value,
                                ),
                              })
                            }
                          >
                            {available.map((r) => (
                              <option key={r} value={r}>
                                {r.replaceAll("_", " ")}
                              </option>
                            ))}
                          </select>
                        </label>
                        {/* Toggle checkbox controlling whether this member account is active */}
                        <label className="check">
                          <input
                            type="checkbox"
                            checked={val.active}
                            onChange={(e) => edit({ active: e.target.checked })}
                          />{" "}
                          Active
                        </label>
                      </>
                    )}
                  </div>
                  {/* Expandable checklist of secondary roles (excluding "member" and the current primary role) */}
                  {org && (
                    <details>
                      <summary>
                        Additional roles ({val.extra_roles.length})
                      </summary>
                      {available
                        .filter((r) => r !== "member" && r !== val.role)
                        .map((r) => (
                          <label key={r} className="check">
                            <input
                              type="checkbox"
                              checked={val.extra_roles.includes(r)}
                              onChange={(e) =>
                                edit({
                                  extra_roles: e.target.checked
                                    ? [...val.extra_roles, r]
                                    : val.extra_roles.filter((x) => x !== r),
                                })
                              }
                            />
                            {r.replaceAll("_", " ")}
                          </label>
                        ))}
                    </details>
                  )}
                  {/* Save button enabled only when this member has unsaved changes in `edits` */}
                  <button
                    className="secondary"
                    disabled={!edits[m.id]}
                    onClick={() => save(m)}
                  >
                    Save changes
                  </button>
                  {/* Owner-only action to transfer organisation ownership to an active admin */}
                  {owner && m.active && assigned.includes("admin") && (
                    <button
                      className="secondary"
                      onClick={() => {
                        setTarget(m);
                        setPassword("");
                        window.scrollTo(0, 0);
                      }}
                    >
                      Transfer ownership
                    </button>
                  )}
                </>
              )}
            </article>
          );
        })}
      </section>
    </>
  );
}
