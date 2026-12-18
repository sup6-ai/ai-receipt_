import React, { useState, useEffect } from "react";
import { api } from "./api";
import DesktopApproval, { desktopLink } from "./components/DesktopApproval";
import { post } from "./shared";
import Login from "./pages/LoginPage";
import Workspace from "./pages/WorkspacePage";
export default function App() {
  const [user, setUser] = useState(null),
    [loading, setLoading] = useState(
      Boolean(sessionStorage.getItem("receipt_token")),
    ),
    [link, setLink] = useState(desktopLink);
  function logout() {
    sessionStorage.removeItem("receipt_token");
    setUser(null);
  }
  async function signOut() {
    try {
      await post("/api/logout", {});
    } catch {}
    logout();
  }
  function done() {
    history.replaceState({}, "", location.pathname + location.search);
    setLink(null);
  }
  useEffect(() => {
    if (loading)
      api("/api/me")
        .then(setUser)
        .catch(logout)
        .finally(() => setLoading(false));
  }, []);
  return loading ? (
    <div className="auth">Connecting…</div>
  ) : user ? (
    link ? (
      <DesktopApproval
        link={link}
        user={user}
        onDone={done}
        onLogout={signOut}
      />
    ) : (
      <Workspace user={user} onLogout={logout} />
    )
  ) : (
    <Login onLogin={setUser} />
  );
}
