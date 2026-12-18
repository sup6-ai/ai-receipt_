import React, { useState, useEffect } from "react";
import { api } from "../api";
import Receipt from "../components/Receipt";
import { post, FormField } from "../shared";
export default function Login({ onLogin }) {
  const [mode, setMode] = useState("login"),
    [fields, setFields] = useState({
      email: "",
      password: "",
      name: "",
      organisation: "",
      invite: "",
    }),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false);
  const change = (k) => (v) => setFields((x) => ({ ...x, [k]: v }));
  useEffect(() => {
    const code =
      new URLSearchParams(location.hash.slice(1)).get("invite") ||
      new URLSearchParams(location.search).get("invite");
    if (code) {
      setMode("join");
      setFields((x) => ({ ...x, invite: code }));
      history.replaceState({}, "", location.pathname);
    }
  }, []);
  async function submit(e) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      const body = { email: fields.email, password: fields.password };
      if (mode !== "login") {
        body.name = fields.name;
        body[mode === "join" ? "invite" : "organisation"] =
          fields[mode === "join" ? "invite" : "organisation"];
      }
      const result = await post(
        mode === "login" ? "/api/login" : "/api/register",
        body,
      );
      sessionStorage.setItem("receipt_token", result.token);
      onLogin(result.user);
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="auth">
      <section className="panel authcard">
        <div className="brand">
          <span className="mark">R</span> AI Receipt
        </div>
        <h1>
          {mode === "login"
            ? "Welcome back"
            : mode === "join"
              ? "Join your team"
              : "Create your organisation"}
        </h1>
        <p>
          Track AI usage and optimisation without routing your AI requests
          through a gateway.
        </p>
        <div className="switcher">
          {[
            ["login", "Sign in"],
            ["create", "New organisation"],
            ["join", "Join with invite"],
          ].map(([id, label]) => (
            <button
              className={id === mode ? "primary" : "secondary"}
              onClick={() => {
                setMode(id);
                setError("");
              }}
              key={id}
            >
              {label}
            </button>
          ))}
        </div>
        <form className="formstack" onSubmit={submit}>
          {mode !== "login" && (
            <FormField
              label="Full name"
              value={fields.name}
              onChange={change("name")}
            />
          )}
          <FormField
            label="Email"
            type="email"
            value={fields.email}
            onChange={change("email")}
          />
          <FormField
            label="Password (12+ characters for new accounts)"
            type="password"
            value={fields.password}
            onChange={change("password")}
          />
          {mode === "create" && (
            <FormField
              label="Organisation name"
              value={fields.organisation}
              onChange={change("organisation")}
            />
          )}
          {mode === "join" && (
            <FormField
              label="Invitation code"
              value={fields.invite}
              onChange={change("invite")}
            />
          )}
          {error && <div className="alert">{error}</div>}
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
