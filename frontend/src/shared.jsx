/*
 * File: frontend/src/shared.jsx
 * What this file does in our project:
 *   Provides reusable UI and data-fetching primitives shared across multiple React pages
 *   and components in our frontend.
 * What it is responsible for:
 *   1. Exporting `post` for JSON POST requests and `amount`/`pretty` display helpers.
 *   2. Exporting the `useLoad` custom React hook for declarative GET data fetching with error & reload support.
 *   3. Exporting the `FormField` reusable controlled input component.
 */

// Import React and hooks for managing fetched data, error messages, and lifecycle reloads.
import React, { useState, useEffect } from "react";
// Import the centralized authenticated fetch wrapper.
import { api } from "./api";
// Import the unit-less quantity formatter used by the `amount` display helper.
import { formatQuantity } from "./currency";

// Convenience helper for sending an authenticated HTTP POST request with a JSON-serialized body.
const post = (path, body) =>
  // Delegate to api() with POST method and stringified JSON payload.
  api(path, { method: "POST", body: JSON.stringify(body) });

// Format numeric quantities consistently across tables and summary cards.
const amount = (v) => formatQuantity(v);

// Convert snake_case backend identifiers into readable space-separated labels, or "—" if empty.
const pretty = (s) => s?.replaceAll("_", " ") || "—";

// Custom React hook that fetches JSON from `path` whenever `path` or `enabled` changes, exposing { data, error, reload }.
function useLoad(path, enabled = true) {
  // Store the latest response payload (null until loaded) and any fetch error message.
  const [data, setData] = useState(null),
    // Hold a user-readable error string if the API call fails, or "" when healthy.
    [error, setError] = useState("");

  // Imperative async reload function exposed to callers (e.g. after mutations or manual refresh).
  async function reload() {
    // Attempt the API GET call and reset error state on success, or capture error message on failure.
    try {
      // Fetch fresh data from the backend and update component state.
      setData(await api(path));
      // Clear any previous error banner once a subsequent fetch succeeds.
      setError("");
    } catch (e) {
      // Store the Error message so the calling UI can display feedback.
      setError(e.message);
    }
  }

  // Trigger a fetch automatically on mount and whenever `path` or `enabled` changes.
  useEffect(() => {
    // Skip fetching when the caller disables loading (e.g. missing required parameter or inactive tab).
    if (enabled) reload();
  }, [path, enabled]);

  // Return the fetched data, error string, and manual reload trigger to the consuming component.
  return { data, error, reload };
}

// Reusable controlled form input wrapped in a <label> for consistent styling and accessibility.
function FormField({ label, value, onChange, type = "text", required = true }) {
  // Render a label wrapping both the caption text and its controlled HTML input element.
  return (
    <label>
      {/* Display the field label text above/beside the input control. */}
      {label}
      {/* Controlled input element syncing its value with parent state via onChange. */}
      <input
        // Input type (defaults to "text", can be "password", "email", "number", etc.).
        type={type}
        // Controlled value provided by the parent form state.
        value={value}
        // Extract only the string value from the DOM change event and pass it upward.
        onChange={(e) => onChange(e.target.value)}
        // Enforce HTML5 required validation by default unless explicitly opted out.
        required={required}
      />
    </label>
  );
}

// Export all shared helpers, hook, and form component for use across pages and components.
export { post, amount, pretty, useLoad, FormField };
