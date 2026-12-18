import React, { useState } from "react";
import { api } from "../api";
import { post, useLoad } from "../shared";

export default function TeamAnswers() {
  const { data: members } = useLoad("/api/members");
  const { data, error, reload } = useLoad("/api/team-answers");
  const [message, setMessage] = useState("");
  const groups = [
    ...new Set(
      (members || [])
        .filter((m) => m.active)
        .map((m) => JSON.stringify([m.department, m.team])),
    ),
  ];
  async function publish(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const values = Object.fromEntries(new FormData(form));
    try {
      const [department, team] = JSON.parse(values.group);
      if (!/^[a-zA-Z0-9._\/-]+$/.test(values.context)) throw new Error("Use a version such as handbook/v2.");
      const bytes = new TextEncoder().encode(JSON.stringify(values.prompt));
      const hash = await crypto.subtle.digest("SHA-256", bytes);
      const fingerprint = Array.from(new Uint8Array(hash), (v) =>
        v.toString(16).padStart(2, "0"),
      ).join("");
      await post("/api/team-answers", {
        department,
        team,
        fingerprint,
        context: values.context,
        answer: values.answer,
        lifetime_hours: Number(values.hours),
        consent: true,
      });
      form.reset();
      setMessage("Published to " + department + " / " + team);
      reload();
    } catch (e) {
      setMessage(e.message);
    }
  }
  async function remove(id) {
    try {
      await api("/api/team-answers/" + id, { method: "DELETE" });
      setMessage("Publication revoked.");
      reload();
    } catch (e) {
      setMessage(e.message);
    }
  }
  return (
    <section className="panel team-library">
      <h2>Approved team answers</h2>
      <p>
        For standalone SDK questions only. Use a versioned context such as
        handbook/v2. A matching publication replaces the previous answer for
        that team, prompt and context.
      </p>
      <form onSubmit={publish}>
        <label>
          Department and team
          <select name="group" required>
            {groups.map((g) => (
              <option key={g} value={g}>
                {JSON.parse(g).join(" / ")}
              </option>
            ))}
          </select>
        </label>
        <label>
          Context version
          <input
            name="context"
            required
            maxLength={120}
          />
        </label>
        <label>
          Exact prompt (hashed in this browser)
          <textarea name="prompt" required rows={2} />
        </label>
        <label>
          Approved answer (stored on the server)
          <textarea name="answer" required maxLength={16000} rows={4} />
        </label>
        <label>
          Expires after this many hours
          <input type="number" min="1" max="720" required name="hours" />
        </label>
        <label className="check">
          <input required type="checkbox" />I reviewed this answer and approve
          sharing it with everyone on this team.
        </label>
        <button className="primary">Publish answer</button>
      </form>
      <p role="status">{message || error}</p>
      {(data || []).map((item) => (
        <p key={item.id}>
          {item.department} / {item.team} · {item.context} ·{" "}
          {item.id.slice(0, 8)} · Expires{" "}
          {new Date(item.expires * 1000).toLocaleString()}{" "}
          <button className="secondary" onClick={() => remove(item.id)}>
            Revoke
          </button>
        </p>
      ))}
    </section>
  );
}
