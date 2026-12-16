/*
 * ============================================================================
 * File: frontend/src/components/TeamAnswers.jsx
 * Purpose in our project:
 *   Provides the "Approved team answers" management view where administrators
 *   or team leads can publish curated, time-limited answers for exact SDK
 *   prompts and revoke existing publications when they become outdated.
 * Responsibilities:
 *   - Loads active members (to derive department/team dropdown options) and
 *     currently published team answers from the backend API.
 *   - Hashes the exact prompt in the browser with SHA-256 so raw prompt text
 *     does not need to be stored on the server.
 *   - Validates the versioned context string and submits new publications.
 *   - Allows revoking active publications via DELETE requests.
 * ============================================================================
 */

// Import React and useState to manage status/error feedback messages shown after form actions.
import React, { useState } from "react";
// Import the low-level api helper used here to send DELETE requests when revoking an answer.
import { api } from "../api";
// Import the shared POST helper and useLoad data-fetching hook.
import { post, useLoad } from "../shared";

// Export the TeamAnswers component for publishing and revoking team-scoped approved answers.
export default function TeamAnswers() {
  // Fetch the roster of members so we can populate the department/team selector.
  const { data: members } = useLoad("/api/members");
  // Fetch the current list of published team answers along with any load error and a reload callback.
  const { data, error, reload } = useLoad("/api/team-answers");
  // Store transient user feedback (success confirmation or validation/API error) for the status region.
  const [message, setMessage] = useState("");
  // Derive a deduplicated list of active [department, team] pairs serialized as JSON strings for <option> values.
  const groups = [
    ...new Set(
      // Default to an empty array while members are still loading.
      (members || [])
        // Include only currently active team members.
        .filter((m) => m.active)
        // Serialize [department, team] into a string so Set deduplicates identical pairs cleanly.
        .map((m) => JSON.stringify([m.department, m.team])),
    ),
  ];
  // Handle form submission to validate inputs, hash the prompt client-side, and publish the approved answer.
  async function publish(event) {
    // Prevent the browser's default full-page form submission reload.
    event.preventDefault();
    // Capture the <form> element reference before asynchronous operations reset or read it.
    const form = event.currentTarget;
    // Collect all named form fields into a plain key-value object.
    const values = Object.fromEntries(new FormData(form));
    // Wrap validation, hashing, and network submission in try/catch to surface errors to the user.
    try {
      // Parse the selected department and team tuple back out of the serialized <select> value.
      const [department, team] = JSON.parse(values.group);
      // Enforce a safe, version-like context identifier (letters, digits, dots, underscores, slashes, hyphens).
      if (!/^[a-zA-Z0-9._\/-]+$/.test(values.context)) throw new Error("Use a version such as handbook/v2.");
      // Encode the JSON-stringified prompt into UTF-8 bytes for cryptographic hashing.
      const bytes = new TextEncoder().encode(JSON.stringify(values.prompt));
      // Compute a SHA-256 digest in the browser using the Web Crypto API so raw prompts stay private.
      const hash = await crypto.subtle.digest("SHA-256", bytes);
      // Convert the binary hash buffer into a lowercase 64-character hexadecimal fingerprint string.
      const fingerprint = Array.from(new Uint8Array(hash), (v) =>
        v.toString(16).padStart(2, "0"),
      ).join("");
      // Send the publication payload (with hashed fingerprint, answer text, TTL, and explicit consent) to the API.
      await post("/api/team-answers", {
        // Target department name.
        department,
        // Target team name.
        team,
        // Client-computed SHA-256 prompt fingerprint.
        fingerprint,
        // Versioned context identifier (e.g., handbook/v2).
        context: values.context,
        // Approved answer text to serve when a matching prompt/context is asked.
        answer: values.answer,
        // Convert the expiration hours field from string to number.
        lifetime_hours: Number(values.hours),
        // Record that the publisher checked the required review/consent box.
        consent: true,
      });
      // Clear all form inputs after a successful publication.
      form.reset();
      // Display a clear confirmation message naming the target department and team.
      setMessage("Published to " + department + " / " + team);
      // Refresh the list of active team answers from the backend.
      reload();
    } catch (e) {
      // Display any validation or network error in the live status message area.
      setMessage(e.message);
    }
  }
  // Revoke (delete) an existing published team answer by its unique ID.
  async function remove(id) {
    // Wrap the DELETE request in try/catch so failures are reported cleanly.
    try {
      // Call the backend DELETE endpoint for the selected answer ID.
      await api("/api/team-answers/" + id, { method: "DELETE" });
      // Inform the user that the publication was revoked.
      setMessage("Publication revoked.");
      // Reload the list so the revoked entry disappears immediately.
      reload();
    } catch (e) {
      // Show the error message if revoking fails.
      setMessage(e.message);
    }
  }
  // Render the publication form, live status feedback, and list of active publications.
  return (
    <section className="panel team-library">
      {/* Panel title explaining the purpose of this section. */}
      <h2>Approved team answers</h2>
      {/* Guidance explaining scope, versioned contexts, and replacement behavior for matching entries. */}
      <p>
        For standalone SDK questions only. Use a versioned context such as
        handbook/v2. A matching publication replaces the previous answer for
        that team, prompt and context.
      </p>
      {/* Form for creating or replacing an approved team answer. */}
      <form onSubmit={publish}>
        {/* Dropdown selecting which active department and team will receive the answer. */}
        <label>
          Department and team
          <select name="group" required>
            {/* Populate one option per deduplicated active [department, team] group. */}
            {groups.map((g) => (
              <option key={g} value={g}>
                {JSON.parse(g).join(" / ")}
              </option>
            ))}
          </select>
        </label>
        {/* Text input for the versioned context tag, capped at 120 characters. */}
        <label>
          Context version
          <input
            name="context"
            required
            maxLength={120}
          />
        </label>
        {/* Textarea for the exact prompt; hashed in-browser via SHA-256 before leaving the client. */}
        <label>
          Exact prompt (hashed in this browser)
          <textarea name="prompt" required rows={2} />
        </label>
        {/* Textarea for the curated answer stored on the server (up to 16,000 characters). */}
        <label>
          Approved answer (stored on the server)
          <textarea name="answer" required maxLength={16000} rows={4} />
        </label>
        {/* Numeric TTL input constraining answer lifetime between 1 hour and 720 hours (30 days). */}
        <label>
          Expires after this many hours
          <input type="number" min="1" max="720" required name="hours" />
        </label>
        {/* Mandatory review and sharing-consent checkbox required before submission. */}
        <label className="check">
          <input required type="checkbox" />I reviewed this answer and approve
          sharing it with everyone on this team.
        </label>
        {/* Submit button triggering the `publish` handler. */}
        <button className="primary">Publish answer</button>
      </form>
      {/* Accessible status line displaying action feedback or initial fetch errors. */}
      <p role="status">{message || error}</p>
      {/* Render each currently published team answer with metadata and a Revoke button. */}
      {(data || []).map((item) => (
        <p key={item.id}>
          {/* Display department, team, context version, short 8-char ID prefix, and localized expiration time. */}
          {item.department} / {item.team} · {item.context} ·{" "}
          {item.id.slice(0, 8)} · Expires{" "}
          {new Date(item.expires * 1000).toLocaleString()}{" "}
          {/* Button to immediately revoke and delete this published answer. */}
          <button className="secondary" onClick={() => remove(item.id)}>
            Revoke
          </button>
        </p>
      ))}
    </section>
  );
}
