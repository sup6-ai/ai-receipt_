import React, { useState, useEffect } from "react";
import { api } from "./api";
const post = (path, body) =>
  api(path, { method: "POST", body: JSON.stringify(body) });
const amount = (v) =>
  v == null
    ? "Unknown"
    : Number(v.toPrecision(6)).toLocaleString("en-IN", {
        maximumFractionDigits: 12,
      });
const pretty = (s) => s?.replaceAll("_", " ") || "—";
function useLoad(path, enabled = true) {
  const [data, setData] = useState(null),
    [error, setError] = useState("");
  async function reload() {
    try {
      setData(await api(path));
      setError("");
    } catch (e) {
      setError(e.message);
    }
  }
  useEffect(() => {
    if (enabled) reload();
  }, [path, enabled]);
  return { data, error, reload };
}
function FormField({ label, value, onChange, type = "text", required = true }) {
  return (
    <label>
      {label}
      <input
        type={type}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        required={required}
      />
    </label>
  );
}

export { post, amount, pretty, useLoad, FormField };
