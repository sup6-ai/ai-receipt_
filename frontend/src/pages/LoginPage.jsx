/*
 * LoginPage.jsx
 *
 * What this file does in our project:
 *   This file renders the entry/authentication page for the AI Receipt web application.
 *   When a user is not yet signed in, the app displays this page so they can log in to
 *   an existing account, register a brand-new organisation, or join an existing team
 *   using an invitation code.
 *
 * What it is responsible for:
 *   1. Reading any "?invite=" or "#invite=" code from the browser URL on initial load
 *      and automatically switching the form to the team-join flow.
 *   2. Managing the authentication mode ("login", "create", or "join"), form field values,
 *      loading/busy state, and error feedback.
 *   3. Submitting credentials to "/api/login" or "/api/register", storing the returned
 *      session token in sessionStorage, and passing the authenticated user object up to
 *      the parent App via onLogin.
 */

// Import React along with useState (for form/UI state) and useEffect (to inspect URL invite params on mount).
import React, { useState, useEffect } from "react";
// Import the core API helper module (retained here alongside shared helpers).
import { api } from "../api";
// Import the Receipt component module.
import Receipt from "../components/Receipt";
// Import the POST request helper and reusable FormField input component from shared utilities.
import { post, FormField } from "../shared";

// Export the Login page component; accepts onLogin callback to notify the root App once authenticated.
export default function Login({ onLogin }) {
  // Track which tab/flow is active: "login" (existing user), "create" (new org), or "join" (invite code).
  const [mode, setMode] = useState("login"),
    // Hold all controlled input field values in a single state object so any mode can read/update them cleanly.
    [fields, setFields] = useState({
      // User's email address used across all three authentication modes.
      email: "",
      // User's password (minimum 12 characters when creating a new account).
      password: "",
      // User's full display name (only sent during registration/join).
      name: "",
      // Organisation name (only used when creating a new organisation).
      organisation: "",
      // Invitation code (only used when joining an existing team).
      invite: "",
    }),
    // Store any validation or server error message to show below the form fields.
    [error, setError] = useState(""),
    // Track whether a login/registration request is currently in flight to prevent duplicate submissions.
    [busy, setBusy] = useState(false);

  // Curried helper that returns an onChange callback for a specific field key k, updating only that field.
  const change = (k) => (v) => setFields((x) => ({ ...x, [k]: v }));

  // Run once on component mount to detect if the user arrived via an invitation link.
  useEffect(() => {
    // Check both the URL hash (#invite=...) and query string (?invite=...) for an invite code.
    const code =
      new URLSearchParams(location.hash.slice(1)).get("invite") ||
      new URLSearchParams(location.search).get("invite");
    // If an invite code was provided in the URL, pre-fill the join form automatically.
    if (code) {
      // Switch the active form mode to "join" so the invite field is shown.
      setMode("join");
      // Store the extracted invite code inside the form state.
      setFields((x) => ({ ...x, invite: code }));
      // Remove the invite parameter from the browser address bar without reloading the page.
      history.replaceState({}, "", location.pathname);
    }
  }, []);

  // Handle form submission for signing in, creating an organisation, or joining via invite.
  async function submit(e) {
    // Prevent the browser's default full-page form submission reload.
    e.preventDefault();
    // Lock the submit button and show a connecting state while the request runs.
    setBusy(true);
    // Clear any previous error banner before attempting the new request.
    setError("");
    // Wrap the network call in try/catch/finally so errors display cleanly and busy always resets.
    try {
      // Build the base request payload required by both login and registration endpoints.
      const body = { email: fields.email, password: fields.password };
      // When registering ("create" or "join"), attach the user's name and either invite code or org name.
      if (mode !== "login") {
        // Include the user's full name for account creation.
        body.name = fields.name;
        // Map the dynamic property key ("invite" or "organisation") to its corresponding field value.
        body[mode === "join" ? "invite" : "organisation"] =
          fields[mode === "join" ? "invite" : "organisation"];
      }
      // Send the payload to the appropriate backend authentication endpoint.
      const result = await post(
        mode === "login" ? "/api/login" : "/api/register",
        body,
      );
      // Persist the returned bearer token in sessionStorage so subsequent API requests are authenticated.
      sessionStorage.setItem("receipt_token", result.token);
      // Pass the authenticated user profile back to the parent App to transition into the dashboard.
      onLogin(result.user);
    } catch (e) {
      // Display any API or network error message inside the form alert box.
      setError(e.message);
    } finally {
      // Re-enable the submit button regardless of whether authentication succeeded or failed.
      setBusy(false);
    }
  }

  // Render the centered authentication card with mode switcher and dynamic form fields.
  return (
    <div className="auth">
      {/* Main card panel containing branding, mode tabs, and the login/signup form */}
      <section className="panel authcard">
        {/* Product logo mark and application title */}
        <div className="brand">
          <span className="mark">R</span> AI Receipt
        </div>
        {/* Dynamic page heading reflecting the currently selected authentication mode */}
        <h1>
          {mode === "login"
            ? "Welcome back"
            : mode === "join"
              ? "Join your team"
              : "Create your organisation"}
        </h1>
        {/* Short value proposition explaining how AI Receipt monitors usage without a proxy */}
        <p>
          Track AI usage and optimisation without routing your AI requests
          through a gateway.
        </p>
        {/* Tab-style mode switcher allowing the user to toggle between login, create, and join */}
        <div className="switcher">
          {[
            ["login", "Sign in"],
            ["create", "New organisation"],
            ["join", "Join with invite"],
          ].map(([id, label]) => (
            // Render each mode button, highlighting the active one and clearing stale errors on switch
            <button
              className={id === mode ? "primary" : "secondary"}
              onClick={() => {
                // Switch to the clicked authentication mode
                setMode(id);
                // Clear any previous error message from the prior mode
                setError("");
              }}
              key={id}
            >
              {label}
            </button>
          ))}
        </div>
        {/* Form container bound to the async submit handler */}
        <form className="formstack" onSubmit={submit}>
          {/* Only ask for the user's full name when creating a new account ("create" or "join") */}
          {mode !== "login" && (
            <FormField
              label="Full name"
              value={fields.name}
              onChange={change("name")}
            />
          )}
          {/* Email input shown in every authentication mode */}
          <FormField
            label="Email"
            type="email"
            value={fields.email}
            onChange={change("email")}
          />
          {/* Password input shown in every mode, noting the 12-character minimum for new accounts */}
          <FormField
            label="Password (12+ characters for new accounts)"
            type="password"
            value={fields.password}
            onChange={change("password")}
          />
          {/* Organisation name input shown only when registering a brand-new organisation */}
          {mode === "create" && (
            <FormField
              label="Organisation name"
              value={fields.organisation}
              onChange={change("organisation")}
            />
          )}
          {/* Invitation code input shown only when joining an existing team */}
          {mode === "join" && (
            <FormField
              label="Invitation code"
              value={fields.invite}
              onChange={change("invite")}
            />
          )}
          {/* Render the error banner only when an authentication error message is present */}
          {error && <div className="alert">{error}</div>}
          {/* Primary submit button; disabled during network requests to prevent double submission */}
          <button className="primary" disabled={busy}>
            {busy
              ? "Connecting…"
              : mode === "login"
                ? "Sign in"
                : "Create account"}
          </button>
        </form>
      </section>
    </div>
  );
}
