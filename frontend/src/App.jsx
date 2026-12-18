/*
 * File: frontend/src/App.jsx
 * What this file does in our project:
 *   Acts as the top-level authentication gate and view switcher for the frontend.
 * What it is responsible for:
 *   1. Restoring an existing session from sessionStorage on page load via /api/me.
 *   2. Routing between the Login screen, the Desktop CLI approval flow, and the main Workspace.
 *   3. Managing logout/sign-out state transitions cleanly.
 */

// Import React along with useState (local state) and useEffect (startup session check).
import React, { useState, useEffect } from "react";
// Import the authenticated fetch helper used to verify the stored token against /api/me.
import { api } from "./api";
// Import the desktop-link approval screen and helper that detects pending CLI auth query params.
import DesktopApproval, { desktopLink } from "./components/DesktopApproval";
// Import the JSON POST helper used to revoke the server-side session on sign-out.
import { post } from "./shared";
// Import the Login page shown when no authenticated user session is active.
import Login from "./pages/LoginPage";
// Import the authenticated main Workspace dashboard page.
import Workspace from "./pages/WorkspacePage";

// Root application component orchestrating authentication state and screen selection.
export default function App() {
  // Store the currently authenticated user profile object (null when signed out).
  const [user, setUser] = useState(null),
    // Track initial session verification: true only if a token already exists in sessionStorage.
    [loading, setLoading] = useState(
      Boolean(sessionStorage.getItem("receipt_token")),
    ),
    // Capture any desktop CLI approval parameters present in the URL on launch.
    [link, setLink] = useState(desktopLink);

  // Clear local client authentication state by removing the token and resetting user to null.
  function logout() {
    // Delete the bearer token from sessionStorage so future API calls are unauthenticated.
    sessionStorage.removeItem("receipt_token");
    // Reset user state so React renders the Login screen.
    setUser(null);
  }

  // Perform a full sign-out by notifying the backend logout endpoint before clearing local state.
  async function signOut() {
    // Best-effort POST to /api/logout; ignore network/auth errors so local logout always completes.
    try {
      // Tell the backend to invalidate the current token/session.
      await post("/api/logout", {});
    } catch {}
    // Always clear client-side token and user state afterward.
    logout();
  }

  // Clean up desktop approval query/hash state from the browser URL once approval finishes.
  function done() {
    // Replace the current browser history entry keeping only pathname and search parameters.
    history.replaceState({}, "", location.pathname + location.search);
    // Clear the desktop link object so the app transitions into the main Workspace.
    setLink(null);
  }

  // On initial mount, validate any existing session token with the backend /api/me endpoint.
  useEffect(() => {
    // Only call /api/me when loading was initialized to true (meaning a token was found).
    if (loading)
      // Fetch the current user profile; clear the stale token if verification fails, then stop loading.
      api("/api/me")
        // Save the verified user object into state on success.
        .then(setUser)
        // Clear invalid/expired token and return to login on error.
        .catch(logout)
        // Mark startup loading complete regardless of success or failure.
        .finally(() => setLoading(false));
  }, []);

  // Render: loading banner while checking token -> Login if unauthenticated -> DesktopApproval or Workspace if signed in.
  return loading ? (
    // Show a minimal status banner while /api/me verifies the saved session token.
    <div className="auth">
      {/* Visible connection feedback so the user knows session validation is in progress. */}
      Connecting…
    </div>
  ) : user ? (
    // When authenticated and a desktop CLI approval link is pending, show the approval prompt first.
    link ? (
      <DesktopApproval
        // Pass the parsed desktop link payload (code/state/device details).
        link={link}
        // Pass the authenticated user profile to display who is approving.
        user={user}
        // Callback invoked after approval/cancellation to strip URL state and open Workspace.
        onDone={done}
        // Callback allowing the user to sign out and switch accounts during approval.
        onLogout={signOut}
      />
    ) : (
      // Otherwise render the main authenticated Workspace dashboard.
      <Workspace
        // Pass the authenticated user object (role, scopes, preferences).
        user={user}
        // Pass local logout callback so Workspace can sign the user out or recover from 401s.
        onLogout={logout}
      />
    )
  ) : (
    // When no user is authenticated, render the Login page and update user state upon login.
    <Login
      // Callback invoked with the authenticated user object after successful sign-in.
      onLogin={setUser}
    />
  );
}
