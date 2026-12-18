import React, { useState } from "react";
import { api } from "../api";
import { post, useLoad, FormField } from "../shared";
export default function Team({ user, onLogout }) {
  const owner = user.permissions.includes("admins.manage");
  const org = user.member_scope === "organisation";
  const lead = user.member_scope === "team";
  const available = [
    "member",
    "team_lead",
    "department_head",
    "finance",
    "finance_manager",
    ...(owner ? ["admin"] : []),
  ];
  const [target, setTarget] = useState(null);
  const [password, setPassword] = useState("");
  async function transfer(e) {
    e.preventDefault();
    try {
      await post("/api/ownership/" + target.id, { password });
      onLogout();
    } catch (err) {
      setNotice(err.message);
    } finally {
      setPassword("");
    }
  }

  const { data, error, reload } = useLoad("/api/members");
  const [email, setEmail] = useState(""),
    [department, setDepartment] = useState(user.department),
    [team, setTeam] = useState(user.team),
    [notice, setNotice] = useState(""),
    [code, setCode] = useState(""),
    [edits, setEdits] = useState({});
  async function invite(e) {
    e.preventDefault();
    setNotice("");
    setCode("");
    try {
      const r = await post("/api/invitations", { email, department, team });
      setCode(r.invite);
      setNotice(`Invite created for ${r.email}; expires in 7 days.`);
    } catch (e) {
      setNotice(e.message);
    }
  }
  async function save(m) {
    try {
      await api(`/api/members/${m.id}`, {
        method: "PATCH",
        body: JSON.stringify(edits[m.id]),
      });
      setEdits({});
      reload();
      setNotice("Saved. This member must sign in and reconnect their devices.");
    } catch (e) {
      setNotice(e.message);
    }
  }
  return (
    <>
      <section className="panel">
        <h2>Invite a member</h2>
        <p>
          Send the invitation code to the intended person privately. Their login
          establishes their identity and team.
        </p>
        <form onSubmit={invite} className="formrow">
          <FormField
            label="Member email"
            type="email"
            value={email}
            onChange={setEmail}
          />
          {org ? (
            <FormField
              label="Department"
              value={department}
              onChange={setDepartment}
            />
          ) : (
            <span>{department}</span>
          )}
          {lead ? (
            <span>{team}</span>
          ) : (
            <FormField label="Team" value={team} onChange={setTeam} />
          )}
          <button className="primary">Create invitation</button>
        </form>
        {notice && <p className="hint">{notice}</p>}
        {code && (
          <div className="invite">
            <input readOnly value={code} />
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
      <section className="panel">
        <h2>Members in your {user.member_scope}</h2>
        <p>
          Everyone has personal AI access. Saving changes signs the member out
          of all devices.
        </p>
        {error && <p className="alert">{error}</p>}
        {target && (
          <form onSubmit={transfer} className="panel">
            <h3>Transfer ownership to {target.email}?</h3>
            <p>You will become an admin. Both accounts will be signed out.</p>
            <FormField
              label="Your current password"
              type="password"
              value={password}
              onChange={setPassword}
            />
            <button className="primary">Confirm transfer</button>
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
        {(data || []).map((m) => {
          const assigned = [m.role, ...m.extra_roles];
          const editable =
            m.id !== user.id &&
            m.role !== "owner" &&
            !lead &&
            (owner || !assigned.includes("admin")) &&
            (org || assigned.join() === "member");
          const val = edits[m.id] || {
            department: m.department,
            team: m.team,
            active: m.active,
            role: m.role,
            extra_roles: m.extra_roles,
          };
          function edit(change) {
            setEdits((old) => ({ ...old, [m.id]: { ...val, ...change } }));
          }
          return (
            <article key={m.id} className="access-row">
              <strong>
                {m.name} · {m.email}
              </strong>
              <p>
                {m.department} / {m.team} ·{" "}
                {assigned.join(" + ").replaceAll("_", " ")}
                {!m.active && " · Inactive"}
              </p>
              {editable && (
                <>
                  <div className="formrow">
                    {org && (
                      <FormField
                        label="Department"
                        value={val.department}
                        onChange={(department) => edit({ department })}
                      />
                    )}
                    <FormField
                      label="Team"
                      value={val.team}
                      onChange={(team) => edit({ team })}
                    />
                    {org && (
                      <>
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
                  <button
                    className="secondary"
                    disabled={!edits[m.id]}
                    onClick={() => save(m)}
                  >
                    Save changes
                  </button>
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
