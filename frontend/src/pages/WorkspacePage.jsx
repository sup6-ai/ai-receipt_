import { CardWave } from "../components/OverviewVisuals";
const PAGE_DESCRIPTIONS = {
  analytics: "Explore token consumption, model usage and estimated costs.",
  carbon: "Track estimated emissions and electricity from AI usage.",
  receipts: "Review individual AI calls and generate scoped receipts.",
  optimisation: "Compare recommendations and review optimisation outcomes.",
  organisation: "Understand how usage is distributed across your organisation.",
  activity: "Monitor usage and recent activity across your team.",
  members: "Manage invitations, team assignments and access.",
  devices: "Connect AI tools and manage authorised devices.",
  configuration: "Manage organisation preferences and reference data.",
};
import React, { useState, useEffect } from "react";
import { api } from "../api";
import { Table } from "../components/Dashboard";
import ThemeSwitcher from "../components/ThemeSwitcher";
import SnowBackground from "../components/SnowBackground";
import GuideCharacter from "../components/GuideCharacter";
import Receipt from "../components/Receipt";
import Carbon from "../components/Carbon";
import {
  UsageAnalytics,
  TeamActivity,
  ScopeReceipt,
  NavIcon,
} from "../components/LiveViews";
import Device from "../components/Devices";
import { post } from "../shared";
import Team from "./TeamPage";
import Configuration from "./ConfigurationPage";
import Findings from "./FindingsPage";
import Overview from "./OverviewPage";
import Receipts from "./ReceiptsPage";
const NAV = [
  ["overview", "Overview"],
  ["analytics", "Usage Analytics"],
  ["carbon", "Carbon Footprint"],
  ["receipts", "Receipts"],
  ["optimisation", "Optimisation"],
  ["organisation", "Organisation"],
  ["activity", "Team Activity"],
  ["members", "Members"],
  ["devices", "Devices"],
  ["configuration", "Configuration"],
];
export default function Workspace({ user, onLogout }) {
  const [tab, setTab] = useState(() => [user.role,...(user.extra_roles||[])].some(r=>["finance","finance_manager"].includes(r)) && !user.permissions?.includes("policy.manage") ? "receipts" : user.scope === "personal" ? "optimisation" : "overview"),
    [data, setData] = useState(null),
    [error, setError] = useState(""),
    [filter, setFilter] = useState({ dept: "", team: "", member: "" }),
    [options, setOptions] = useState([]);
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [recentFiltersOpen, setRecentFiltersOpen] = useState(false);
  const [receiptId, setReceiptId] = useState("");
  const managesMembers = user.member_scope && user.member_scope !== "personal";
  const canConfigure = user.permissions?.includes("budget.manage");
  const tabs = NAV.filter(([id]) => {
    if (id === "members") return managesMembers;
    if (id === "configuration") return canConfigure;
    if (["organisation", "activity"].includes(id))
      return user.scope !== "personal";
    return true;
  });
  const [themeMode, setThemeMode] = useState(() => {
    const t = localStorage.getItem("receipt_theme");
    return ["light", "dark", "system"].includes(t) ? t : "dark";
  });
  const [resolvedTheme, setResolvedTheme] = useState("dark"),
    [bgEffect, setBgEffect] = useState(
      () => localStorage.getItem("receipt_background") || "off",
    );
  useEffect(() => {
    const media = matchMedia("(prefers-color-scheme: dark)");
    const apply = () => {
      const next =
        themeMode === "system" ? (media.matches ? "dark" : "light") : themeMode;
      document.documentElement.dataset.theme = next;
      document.documentElement.style.colorScheme = next;
      setResolvedTheme(next);
    };
    apply();
    media.addEventListener("change", apply);
    localStorage.setItem("receipt_theme", themeMode);
    return () => media.removeEventListener("change", apply);
  }, [themeMode]);
  useEffect(() => {
    localStorage.setItem("receipt_background", bgEffect);
  }, [bgEffect]);
  useEffect(() => {
    let active = true;
    setData(null);
    async function refresh() {
      try {
        const d = await api("/api/dashboard?" + new URLSearchParams(filter));
        if (active) {
          setData(d);
          setOptions(d.options || []);
          setError("");
        }
      } catch (e) {
        if (active) {
          if (e.status === 401) onLogout();
          else setError(e.message);
        }
      }
    }
    refresh();
    const t = setInterval(refresh, 4000);
    return () => {
      active = false;
      clearInterval(t);
    };
  }, [filter, tab]);
  async function refreshDashboard() {
    const d = await api("/api/dashboard?" + new URLSearchParams(filter));
    setData(d); setOptions(d.options || []); setError("");
  }
  const opts = options;
  async function logout() {
    try {
      await post("/api/logout", {});
    } catch {}
    onLogout();
  }
  function navigate(id) {
    if (tabs.some((t) => t[0] === id)) setTab(id);
  }
  return (
    <>
      {bgEffect !== "off" && (
        <SnowBackground resolvedTheme={resolvedTheme} effectMode={bgEffect} />
      )}
      <div className="app-shell">
        <aside className="sidebar">
          <CardWave kind="sidebar" />
          <div className="sidebar-top">
            <div className="brand-header">
              <div className="brand-badge">
                <NavIcon id="receipts" />
              </div>
              <div className="brand-title">AI Receipt</div>
            </div>{" "}
            <div className="nav-section-label">WORKSPACE</div>
            <nav className="nav-list">
              {[["overview","Overview",["overview"]],["analytics","Analytics",["analytics","carbon","organisation","activity"]],["receipts","Receipts",["receipts"]],["optimisation","Optimisation",["optimisation"]],["configuration","Settings",["members","devices","configuration"]]].map(([id,label,children])=>{
                const visible=tabs.filter(([key])=>children.includes(key));
                if(!visible.length)return null;
                const active=children.includes(tab);
                return <button key={id} aria-label={label} title={label} className={`nav-btn ${active?'active':''}`} aria-current={active?'page':undefined} onClick={()=>navigate(active?tab:visible[0][0])}><NavIcon id={id}/><span>{label}</span></button>;
              })}
            </nav>
          </div>
          <div className="sidebar-footer">
            <ThemeSwitcher themeMode={themeMode} setThemeMode={setThemeMode} />
            <div className="user-footer-box">
              <div>
                <b>{user.name}</b>
                <small>{user.organisation}</small>
                <small>
                  {user.department} / {user.team}
                </small>
              </div>
              <button className="secondary" onClick={logout}>
                Sign out
              </button>
            </div>
          </div>
        </aside>
        <main
          className={
            tab === "overview"
              ? "main-content reference-overview"
              : "main-content detail-page page-" + tab
          }
        >
          <header className="page-header">
            <div>
              {tab !== "overview" && (
                <div className="page-eyebrow">
                  AI EFFICIENCY /{" "}
                  {[user.role, ...(user.extra_roles || [])]
                    .join(" · ")
                    .replaceAll("_", " ")
                    .toUpperCase()}
                </div>
              )}
              <h1 className="page-title">
                {tabs.find((t) => t[0] === tab)?.[1]}
              </h1>
              <div className="page-subtitle">
                {tab === "overview"
                  ? "Your AI usage, cost and impact"
                  : PAGE_DESCRIPTIONS[tab]}
                <span className="overview-scope-line">
                  {user.organisation} ·{" "}
                  {tab === "carbon"
                    ? "Selected reporting period (UTC)"
                    : "Current calendar month (UTC)"}{" "}
                  ·{" "}
                  {
                    {
                      organisation: "Organisation view",
                      department: "Department view",
                      team: "Team view",
                      personal: "Your usage",
                    }[user.scope]
                  }
                </span>
              </div>
            </div>
            <div className="header-actions">
              {tab === "overview" && (
                <>
                  <span className="period-pill">
                    <NavIcon id="activity" />
                    Current month (UTC)
                  </span>
                  <button
                    type="button"
                    className="secondary filter-toggle"
                    aria-expanded={filtersOpen}
                    aria-controls="overview-filters"
                    onClick={() => setFiltersOpen((x) => !x)}
                  >
                    Filters{Object.values(filter).some(Boolean) ? " •" : ""}
                  </button>
                </>
              )}
              <details className="background-menu">
                <summary aria-label="Background settings">
                  <NavIcon id="configuration" />
                </summary>
                <label className="effect-control">
                  Background
                  <select
                    value={bgEffect}
                    onChange={(e) => setBgEffect(e.target.value)}
                  >
                    <option value="off">Off</option>
                    <option value="aurora-snow">Drifting leaves / snow</option>
                    <option value="shooting-stars">Fireflies / stars</option>
                    <option value="orbs">Floating orbs</option>
                    <option value="constellation">Network mesh</option>
                  </select>
                </label>
              </details>
              <div className="status-pill">
                {error ? "Disconnected" : data ? "● Connected" : "Loading"}
              </div>
            </div>
          </header>
          {[["analytics","carbon","organisation","activity"],["members","devices","configuration"]].filter(group=>group.includes(tab)).map(group=><nav key={group[0]} className="subtab-bar" aria-label="Section pages">{tabs.filter(([id])=>group.includes(id)).map(([id,label])=><button key={id} className={`subtab-btn ${tab===id?'active':''}`} aria-current={tab===id?'page':undefined} onClick={()=>navigate(id)}>{label}</button>)}</nav>)}
          {error && <div className="alert">{error}</div>}
          {tab === "receipts" && (
              <>
                <ScopeReceipt
                  user={user}
                  resolvedTheme={resolvedTheme}
                />

                <button
                  type="button"
                  className="secondary recent-filter-toggle"
                  aria-expanded={recentFiltersOpen}
                  onClick={() => setRecentFiltersOpen(v => !v)}
                >
                  {recentFiltersOpen ? "−" : "+"} Recent activity filters
                  {(filter.dept || filter.team || filter.member)
                    ? " · Active"
                    : ""}
                </button>
              </>
            )}
        {[
            "overview",
            "analytics",
            "carbon",
            "receipts",
            "optimisation",
            "organisation",
            "activity",
          ].includes(tab) &&
            (tab !== "overview" || filtersOpen) &&
            (tab !== "receipts" || recentFiltersOpen) && (
              <div
                className="filters"
                id="overview-filters"
                aria-label={
                  tab === "receipts"
                    ? "Recent itemised activity filters"
                    : "Usage filters"
                }
              >
                {tab === "receipts" && (
                  <small>Filters for recent itemised activity only</small>
                )}
                <label>
                  Department
                  <select
                    value={filter.dept}
                    onChange={(e) =>
                      setFilter({ dept: e.target.value, team: "", member: "" })
                    }
                  >
                    <option value="">All</option>
                    {[...new Set(opts.map((x) => x.department))].map((v) => (
                      <option key={v}>{v}</option>
                    ))}
                  </select>
                </label>
                <label>
                  Team
                  <select
                    value={filter.team}
                    onChange={(e) =>
                      setFilter((x) => ({
                        ...x,
                        team: e.target.value,
                        member: "",
                      }))
                    }
                  >
                    <option value="">All</option>
                    {[
                      ...new Set(
                        opts
                          .filter(
                            (x) => !filter.dept || x.department === filter.dept,
                          )
                          .map((x) => x.team),
                      ),
                    ].map((v) => (
                      <option key={v}>{v}</option>
                    ))}
                  </select>
                </label>
                <label>
                  Member
                  <select
                    value={filter.member}
                    onChange={(e) =>
                      setFilter((x) => ({ ...x, member: e.target.value }))
                    }
                  >
                    <option value="">All</option>
                    {opts
                      .filter(
                        (x) =>
                          (!filter.dept || x.department === filter.dept) &&
                          (!filter.team || x.team === filter.team),
                      )
                      .map((x) => (
                        <option key={x.id} value={x.id}>
                          {x.name}
                        </option>
                      ))}
                  </select>
                </label>
              </div>
            )}
            {tab === "receipts" && (
              <small>Filters for recent itemised activity only</small>
            )}
          {tab === "overview" && (
            <Overview
              data={data}
              filter={filter}
              onViewReceipts={(id) => { setReceiptId(id || ""); navigate("receipts"); }}
            />
          )}
          {tab === "analytics" && (
            <UsageAnalytics filter={filter} data={data} />
          )}
          {tab === "activity" && <TeamActivity data={data} />}
          {tab === "carbon" && (
            <Carbon filter={filter} user={user} onUnauthorized={onLogout} />
          )}
          {tab === "receipts" && (
              <Receipts
                data={data}
                user={user}
                resolvedTheme={resolvedTheme}
                initialSelected={receiptId}
              />
            )}
          {tab === "optimisation" && <Findings data={data} user={user} onDecision={refreshDashboard} />}
          {tab === "organisation" && (
            <section className="panel">
              <h2>Department / team / individual allocation</h2>
              <Table
                rows={data?.groups}
                cols={[
                  "dept",
                  "team",
                  "member",
                  "calls",
                  "tokens",
                  "estimated_cost",
                  "co2_g",
                ]}
              />
            </section>
          )}
          {tab === "members" && managesMembers && (
            <Team user={user} onLogout={onLogout} />
          )}
          {tab === "devices" && (
            <div className="detail-split devices-split">
              <Device />
            </div>
          )}
          {tab === "configuration" && canConfigure && (
            <div className="detail-split">
              <Configuration user={user} onSaved={refreshDashboard} />
            </div>
          )}
        </main>
      </div>
      {
        <GuideCharacter
          userName={user.name}
          triggerKey={user.id}
          onNavigateTab={navigate}
        />
      }
    </>
  );
}
