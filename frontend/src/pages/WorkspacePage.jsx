/**
 * WorkspacePage.jsx
 * -----------------
 * What this file does in our project:
 *   This is the main authenticated workspace shell for the AI Receipt web application.
 *   Once a user logs in, the application mounts the `Workspace` component from this file
 *   to provide the persistent sidebar, page header, filters, theme/background controls,
 *   and dynamic content area for every dashboard sub-page.
 *
 * What it is responsible for:
 *   1. Determining which navigation tabs a user can access based on their role,
 *      permissions, and scope (organisation, department, team, or personal).
 *   2. Polling `/api/dashboard` every 4 seconds with the active department/team/member
 *      filters, handling 401 session expiry by logging out, and tracking connection status.
 *   3. Managing UI preferences persisted in `localStorage` (light/dark/system theme and
 *      optional background visual effects).
 *   4. Routing between workspace sections (`overview`, `analytics`, `carbon`, `receipts`,
 *      `optimisation`, `organisation`, `activity`, `members`, `devices`, `configuration`)
 *      and passing the required props and callbacks down to each child page component.
 */

// Import the decorative animated wave SVG/canvas component used at the top of the sidebar.
import { CardWave } from "../components/OverviewVisuals";
// Mapping from each detail page tab ID to the descriptive subtitle shown in the page header;
// we keep this outside the component so it is created once and looked up in O(1) time on tab switches.
const PAGE_DESCRIPTIONS = {
  // Subtitle shown when viewing the Usage Analytics tab.
  analytics: "Explore token consumption, model usage and estimated costs.",
  // Subtitle shown when viewing the Carbon Footprint tab.
  carbon: "Track estimated emissions and electricity from AI usage.",
  // Subtitle shown when viewing the Receipts tab.
  receipts: "Review individual AI calls and generate scoped receipts.",
  // Subtitle shown when viewing the Optimisation tab.
  optimisation: "Compare recommendations and review optimisation outcomes.",
  // Subtitle shown when viewing the Organisation allocation tab.
  organisation: "Understand how usage is distributed across your organisation.",
  // Subtitle shown when viewing the Team Activity tab.
  activity: "Monitor usage and recent activity across your team.",
  // Subtitle shown when viewing the Members management tab.
  members: "Manage invitations, team assignments and access.",
  // Subtitle shown when viewing the Devices tab.
  devices: "Connect AI tools and manage authorised devices.",
  // Subtitle shown when viewing the Configuration tab.
  configuration: "Manage organisation preferences and reference data.",
};
// Import React and its state/lifecycle hooks (`useState` for local state, `useEffect` for side effects like polling and theme listeners).
import React, { useState, useEffect } from "react";
// Import the authenticated GET helper `api` used to fetch dashboard data from the backend.
import { api } from "../api";
// Import the reusable `Table` component used on the Organisation allocation tab.
import { Table } from "../components/Dashboard";
// Import the `ThemeSwitcher` control rendered in the sidebar footer for toggling light/dark/system themes.
import ThemeSwitcher from "../components/ThemeSwitcher";
// Import the optional animated particle background component (`SnowBackground`) rendered behind the workspace.
import SnowBackground from "../components/SnowBackground";
// Import the interactive onboarding/helper mascot (`GuideCharacter`) that guides users across tabs.
import GuideCharacter from "../components/GuideCharacter";
// Import `Receipt` (kept available for receipt rendering in this workspace module).
import Receipt from "../components/Receipt";
// Import the `Carbon` view component that displays emissions and electricity metrics.
import Carbon from "../components/Carbon";
// Import live workspace view components (`UsageAnalytics`, `TeamActivity`, `ScopeReceipt`) and the sidebar icon helper (`NavIcon`).
import {
  UsageAnalytics,
  TeamActivity,
  ScopeReceipt,
  NavIcon,
} from "../components/LiveViews";
// Import the `Device` management component so users can connect AI tools and manage authorised devices.
import Device from "../components/Devices";
// Import the `post` helper from shared utilities to send the POST logout request to the backend.
import { post } from "../shared";
// Import the `Team` page component for managing invitations, teams, and members.
import Team from "./TeamPage";
// Import the `Configuration` page component for organisation preferences and reference data.
import Configuration from "./ConfigurationPage";
// Import the `Findings` page component that presents optimisation recommendations and outcomes.
import Findings from "./FindingsPage";
// Import the `Overview` page component that renders the high-level executive summary dashboard.
import Overview from "./OverviewPage";
// Import the `Receipts` page component that lists itemised AI call receipts.
import Receipts from "./ReceiptsPage";
// Master ordered list of `[tabId, displayLabel]` pairs defining every workspace page and its header title;
// we filter this list per user permissions to build the visible navigation tabs.
const NAV = [
  // Main summary dashboard tab.
  ["overview", "Overview"],
  // Token, model, and cost analytics tab.
  ["analytics", "Usage Analytics"],
  // Emissions and electricity footprint tab.
  ["carbon", "Carbon Footprint"],
  // Individual AI call receipts tab.
  ["receipts", "Receipts"],
  // Optimisation recommendations tab.
  ["optimisation", "Optimisation"],
  // Organisation-wide usage breakdown tab.
  ["organisation", "Organisation"],
  // Team-level recent activity tab.
  ["activity", "Team Activity"],
  // Member and invitation management tab.
  ["members", "Members"],
  // Authorised AI tools/devices tab.
  ["devices", "Devices"],
  // Organisation configuration and budget settings tab.
  ["configuration", "Configuration"],
];
// Main Workspace component: receives the authenticated `user` profile object and an `onLogout` callback from the root App.
export default function Workspace({ user, onLogout }) {
  // Active tab state: uses a lazy initializer so finance-only users (without `policy.manage`) land on "receipts",
  // personal-scope users land on "optimisation", and all other users start on "overview".
  const [tab, setTab] = useState(() => [user.role,...(user.extra_roles||[])].some(r=>["finance","finance_manager"].includes(r)) && !user.permissions?.includes("policy.manage") ? "receipts" : user.scope === "personal" ? "optimisation" : "overview"),
    // Holds the latest JSON payload returned by `/api/dashboard` (null while initial load or tab switch is in flight).
    [data, setData] = useState(null),
    // Holds any non-401 API error message so we can display an alert banner and mark status as Disconnected.
    [error, setError] = useState(""),
    // Tracks the currently selected Department, Team, and Member filter values sent as query parameters to `/api/dashboard`.
    [filter, setFilter] = useState({ dept: "", team: "", member: "" }),
    // Stores the list of selectable member/department/team filter options returned by the backend in `d.options`.
    [options, setOptions] = useState([]);
  // Controls whether the collapsible filter bar is shown when viewing the Overview tab (starts collapsed).
  const [filtersOpen, setFiltersOpen] = useState(false);
  // Stores an optional receipt ID clicked from Overview so the Receipts tab can pre-select and highlight that receipt.
  const [receiptId, setReceiptId] = useState("");
  // Boolean flag indicating whether this user manages members beyond a purely personal scope.
  const managesMembers = user.member_scope && user.member_scope !== "personal";
  // Boolean flag indicating whether this user has the `budget.manage` permission required to view Configuration.
  const canConfigure = user.permissions?.includes("budget.manage");
  // Filter the master `NAV` array down to only the tabs this user is authorised and scoped to access.
  const tabs = NAV.filter(([id]) => {
    // Only show the Members tab if the user manages a team, department, or organisation.
    if (id === "members") return managesMembers;
    // Only show the Configuration tab if the user holds the `budget.manage` permission.
    if (id === "configuration") return canConfigure;
    // Hide Organisation and Team Activity tabs for single-user personal accounts.
    if (["organisation", "activity"].includes(id))
      return user.scope !== "personal";
    // All remaining tabs (Overview, Analytics, Carbon, Receipts, Optimisation, Devices) are visible to everyone.
    return true;
  });
  // Theme preference state ("light", "dark", or "system"): reads the saved choice from `localStorage` or defaults to "dark".
  const [themeMode, setThemeMode] = useState(() => {
    // Retrieve the previously persisted theme preference string from browser storage.
    const t = localStorage.getItem("receipt_theme");
    // Validate the stored value against allowed modes so corrupted storage falls back safely to "dark".
    return ["light", "dark", "system"].includes(t) ? t : "dark";
  });
  // Stores the concrete resolved theme ("light" or "dark") after evaluating "system" against OS preferences; passed to visual components.
  const [resolvedTheme, setResolvedTheme] = useState("dark"),
    // Stores the selected ambient background animation mode ("off", "aurora-snow", etc.), persisted in `localStorage`.
    [bgEffect, setBgEffect] = useState(
      () => localStorage.getItem("receipt_background") || "off",
    );
  // Effect that synchronises the active `themeMode` with the document's CSS `data-theme` attribute, native `colorScheme`, and `localStorage`,
  // and listens for OS dark-mode changes when `themeMode` is set to "system".
  useEffect(() => {
    // Query the browser's OS-level dark color scheme media matcher so we can track system theme changes.
    const media = matchMedia("(prefers-color-scheme: dark)");
    // Helper function that computes the effective light/dark theme and applies it to `<html>` and React state.
    const apply = () => {
      // If mode is "system", follow `media.matches`; otherwise use the user's explicit "light" or "dark" choice.
      const next =
        themeMode === "system" ? (media.matches ? "dark" : "light") : themeMode;
      // Set `data-theme` on the root `<html>` element so CSS theme variables switch immediately.
      document.documentElement.dataset.theme = next;
      // Set native `colorScheme` so scrollbars, form controls, and browser UI match the active theme.
      document.documentElement.style.colorScheme = next;
      // Update `resolvedTheme` state so canvas/SVG child components (like SnowBackground and Receipts) stay in sync.
      setResolvedTheme(next);
    };
    // Apply the theme right away on mount or whenever `themeMode` changes.
    apply();
    // Subscribe to OS color-scheme changes so "system" mode updates live without a page reload.
    media.addEventListener("change", apply);
    // Persist the user's selected `themeMode` in `localStorage` for future sessions.
    localStorage.setItem("receipt_theme", themeMode);
    // Cleanup listener when `themeMode` changes or the component unmounts to avoid memory leaks.
    return () => media.removeEventListener("change", apply);
  }, [themeMode]);
  // Effect that persists changes to the background visual effect preference in `localStorage`.
  useEffect(() => {
    // Save the current `bgEffect` string under the `"receipt_background"` key.
    localStorage.setItem("receipt_background", bgEffect);
  }, [bgEffect]);
  // Effect that fetches dashboard data immediately and polls `/api/dashboard` every 4 seconds whenever `filter` or `tab` changes.
  useEffect(() => {
    // Guard flag to prevent updating state after this effect cleans up (avoids race conditions or unmounted-state updates).
    let active = true;
    // Clear existing data so the status pill shows "Loading" while fetching for the new filter/tab context.
    setData(null);
    // Async polling function that requests filtered dashboard metrics from the backend.
    async function refresh() {
      // Wrap network call in `try/catch` to handle expired sessions (401) or transient network/server errors.
      try {
        // Call `/api/dashboard` with URL-encoded `dept`, `team`, and `member` query parameters.
        const d = await api("/api/dashboard?" + new URLSearchParams(filter));
        // Only apply the response if this effect instance is still active.
        if (active) {
          // Store the fresh dashboard metrics payload.
          setData(d);
          // Update filter dropdown options from the server response (defaulting to an empty array if absent).
          setOptions(d.options || []);
          // Clear any previous error banner on a successful fetch.
          setError("");
        }
      } catch (e) {
        // Only handle the error if this effect instance has not been cancelled/unmounted.
        if (active) {
          // If the backend returns HTTP 401 Unauthorized, trigger logout immediately to return to the login screen.
          if (e.status === 401) onLogout();
          // Otherwise show the error message in the workspace alert banner.
          else setError(e.message);
        }
      }
    }
    // Perform an immediate initial fetch as soon as the effect runs.
    refresh();
    // Schedule automatic background polling every 4000 ms (4 seconds) to keep usage metrics live.
    const t = setInterval(refresh, 4000);
    // Cleanup function: mark this effect inactive and stop the polling interval when dependencies change or on unmount.
    return () => {
      // Disable pending async state updates from any in-flight fetch.
      active = false;
      // Cancel the 4-second polling timer.
      clearInterval(t);
    };
  }, [filter, tab]);
  // Imperative refresh helper passed to child pages (e.g., Findings and Configuration) so they can force an immediate data reload after a mutation.
  async function refreshDashboard() {
    // Re-fetch `/api/dashboard` using the current filter state.
    const d = await api("/api/dashboard?" + new URLSearchParams(filter));
    // Atomically update dashboard data, filter options, and clear any stale error message.
    setData(d); setOptions(d.options || []); setError("");
  }
  // Convenient alias for the `options` array used when building the Department, Team, and Member `<select>` dropdowns.
  const opts = options;
  // Sign-out handler invoked by the sidebar "Sign out" button: notifies the backend and resets frontend auth state.
  async function logout() {
    // Attempt to invalidate the server session cookie via POST `/api/logout`; ignore network errors so local logout always succeeds.
    try {
      // Send empty payload to the backend logout endpoint.
      await post("/api/logout", {});
    } catch {}
    // Clear the user session in the parent `App` component regardless of whether the network call succeeded.
    onLogout();
  }
  // Safe tab navigation helper used by sidebar buttons, sub-tab buttons, Overview drill-downs, and `GuideCharacter`.
  function navigate(id) {
    // Only switch tabs if `id` exists in the user's permitted `tabs` list, preventing navigation to restricted pages.
    if (tabs.some((t) => t[0] === id)) setTab(id);
  }
  // Render the complete workspace layout: optional ambient background, sidebar navigation, main header/content area, and guide mascot.
  return (
    <>
      {/* Conditionally render the animated canvas background when the user has enabled a visual effect */}
      {bgEffect !== "off" && (
        <SnowBackground resolvedTheme={resolvedTheme} effectMode={bgEffect} />
      )}
      {/* Root two-column application shell containing the fixed sidebar and scrollable main content pane */}
      <div className="app-shell">
        {/* Persistent left navigation sidebar */}
        <aside className="sidebar">
          {/* Decorative animated wave graphic behind the sidebar header */}
          <CardWave kind="sidebar" />
          {/* Top section of the sidebar housing the brand logo and primary navigation buttons */}
          <div className="sidebar-top">
            {/* Application brand mark and title */}
            <div className="brand-header">
              {/* Circular icon badge displaying the receipt emblem */}
              <div className="brand-badge">
                <NavIcon id="receipts" />
              </div>
              {/* Brand name shown beside the badge */}
              <div className="brand-title">AI Receipt</div>
            </div>{" "}
            {/* Section heading above the primary navigation list */}
            <div className="nav-section-label">WORKSPACE</div>
            {/* Primary navigation menu grouping related tabs under 5 top-level sidebar buttons */}
            <nav className="nav-list">
              {/* Map each top-level sidebar group [icon/groupId, label, childTabIds] to a clickable navigation button */}
              {[["overview","Overview",["overview"]],["analytics","Analytics",["analytics","carbon","organisation","activity"]],["receipts","Receipts",["receipts"]],["optimisation","Optimisation",["optimisation"]],["configuration","Settings",["members","devices","configuration"]]].map(([id,label,children])=>{
                // Keep only child tabs that this user is permitted to view based on `tabs`.
                const visible=tabs.filter(([key])=>children.includes(key));
                // Hide the entire top-level sidebar button if none of its child tabs are accessible to this user.
                if(!visible.length)return null;
                // Mark this sidebar button active if the currently selected `tab` belongs to its `children` group.
                const active=children.includes(tab);
                // Render the sidebar button; clicking stays on the active tab or opens the first visible child tab in the group.
                return <button key={id} aria-label={label} title={label} className={`nav-btn ${active?'active':''}`} aria-current={active?'page':undefined} onClick={()=>navigate(active?tab:visible[0][0])}><NavIcon id={id}/><span>{label}</span></button>;
              })}
            </nav>
          </div>
          {/* Bottom section of the sidebar containing the theme toggle and signed-in user profile card */}
          <div className="sidebar-footer">
            {/* Segmented control allowing the user to switch between Light, Dark, and System themes */}
            <ThemeSwitcher themeMode={themeMode} setThemeMode={setThemeMode} />
            {/* Signed-in user details card paired with the Sign out action button */}
            <div className="user-footer-box">
              {/* User name, organisation, and department/team hierarchy */}
              <div>
                {/* User's display name */}
                <b>{user.name}</b>
                {/* User's organisation name */}
                <small>{user.organisation}</small>
                {/* User's department and team label */}
                <small>
                  {user.department} / {user.team}
                </small>
              </div>
              {/* Sign out button invoking `logout()` to clear the session */}
              <button className="secondary" onClick={logout}>
                Sign out
              </button>
            </div>
          </div>
        </aside>
        {/* Main content panel: applies overview layout styling on the Overview tab or tab-specific detail styling otherwise */}
        <main
          className={
            tab === "overview"
              ? "main-content reference-overview"
              : "main-content detail-page page-" + tab
          }
        >
          {/* Sticky/top page header displaying the current page title, user scope context, and action controls */}
          <header className="page-header">
            {/* Left side of the header: role eyebrow, page title, and subtitle with scope metadata */}
            <div>
              {/* On detail pages (non-overview), display an uppercase eyebrow badge listing all of the user's roles */}
              {tab !== "overview" && (
                <div className="page-eyebrow">
                  AI EFFICIENCY /{" "}
                  {[user.role, ...(user.extra_roles || [])]
                    .join(" · ")
                    .replaceAll("_", " ")
                    .toUpperCase()}
                </div>
              )}
              {/* Primary H1 heading dynamically pulled from the active tab's display label */}
              <h1 className="page-title">
                {tabs.find((t) => t[0] === tab)?.[1]}
              </h1>
              {/* Subtitle showing either the Overview tagline or the active tab's description from `PAGE_DESCRIPTIONS` */}
              <div className="page-subtitle">
                {tab === "overview"
                  ? "Your AI usage, cost and impact"
                  : PAGE_DESCRIPTIONS[tab]}
                {/* Inline metadata span showing organisation, UTC reporting window, and data visibility scope */}
                <span className="overview-scope-line">
                  {user.organisation} ·{" "}
                  {/* Carbon tab uses a custom reporting period selector; all other tabs report the current UTC calendar month */}
                  {tab === "carbon"
                    ? "Selected reporting period (UTC)"
                    : "Current calendar month (UTC)"}{" "}
                  ·{" "}
                  {/* Lookup user-friendly label for the user's visibility scope (`organisation`, `department`, `team`, or `personal`) */}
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
            {/* Right side of the header: period indicator, Overview filter toggle, background effect picker, and live connection status */}
            <div className="header-actions">
              {/* On the Overview tab, show the current-month UTC badge and the toggle button for collapsible filters */}
              {tab === "overview" && (
                <>
                  {/* Informational pill indicating the Overview data covers the current UTC month */}
                  <span className="period-pill">
                    <NavIcon id="activity" />
                    Current month (UTC)
                  </span>
                  {/* Button that toggles the Overview filter bar and displays a dot indicator when any filter is active */}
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
              {/* Collapsible `<details>` dropdown menu for selecting an ambient background effect */}
              <details className="background-menu">
                {/* Gear/settings icon button that opens/closes the background effect selector */}
                <summary aria-label="Background settings">
                  <NavIcon id="configuration" />
                </summary>
                {/* Dropdown bound to `bgEffect` state so changing it updates and persists the background animation */}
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
              {/* Live backend polling status indicator: shows Disconnected on error, Connected when data is loaded, or Loading initially */}
              <div className="status-pill">
                {error ? "Disconnected" : data ? "● Connected" : "Loading"}
              </div>
            </div>
          </header>
          {/* Secondary horizontal sub-tab bar rendered when the active tab belongs to the Analytics or Settings group */}
          {[["analytics","carbon","organisation","activity"],["members","devices","configuration"]].filter(group=>group.includes(tab)).map(group=><nav key={group[0]} className="subtab-bar" aria-label="Section pages">{tabs.filter(([id])=>group.includes(id)).map(([id,label])=><button key={id} className={`subtab-btn ${tab===id?'active':''}`} aria-current={tab===id?'page':undefined} onClick={()=>navigate(id)}>{label}</button>)}</nav>)}
          {/* Display a dismissible/visible error banner whenever a non-401 API error occurs */}
          {error && <div className="alert">{error}</div>}
          {/* Render the cascading Department / Team / Member filter bar on usage-related tabs (and on Overview only when expanded) */}
          {[
            "overview",
            "analytics",
            "carbon",
            "receipts",
            "optimisation",
            "organisation",
            "activity",
          ].includes(tab) &&
            (tab !== "overview" || filtersOpen) && (
              <div
                className="filters"
                id="overview-filters"
                aria-label={
                  tab === "receipts"
                    ? "Recent itemised activity filters"
                    : "Usage filters"
                }
              >
                {/* Clarify on the Receipts tab that these filters narrow the recent itemised calls table */}
                {tab === "receipts" && (
                  <small>Filters for recent itemised activity only</small>
                )}
                {/* Department dropdown: selecting a department resets Team and Member filters so invalid child selections cannot remain */}
                <label>
                  Department
                  <select
                    value={filter.dept}
                    onChange={(e) =>
                      setFilter({ dept: e.target.value, team: "", member: "" })
                    }
                  >
                    {/* Default option representing no department filter */}
                    <option value="">All</option>
                    {/* Deduplicate department names from `opts` using a `Set` and render one `<option>` per department */}
                    {[...new Set(opts.map((x) => x.department))].map((v) => (
                      <option key={v}>{v}</option>
                    ))}
                  </select>
                </label>
                {/* Team dropdown: cascades from the chosen Department and resets Member when changed */}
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
                    {/* Default option representing no team filter */}
                    <option value="">All</option>
                    {/* Show only unique teams belonging to the selected department (or all teams if no department is chosen) */}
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
                {/* Member dropdown: cascades from both the selected Department and Team */}
                <label>
                  Member
                  <select
                    value={filter.member}
                    onChange={(e) =>
                      setFilter((x) => ({ ...x, member: e.target.value }))
                    }
                  >
                    {/* Default option representing no member filter */}
                    <option value="">All</option>
                    {/* Filter `opts` to members matching the current department and team, storing `x.id` as the option value */}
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
          {/* Overview tab: renders executive summary KPIs and allows drilling directly into a specific receipt */}
          {tab === "overview" && (
            <Overview
              data={data}
              filter={filter}
              onViewReceipts={(id) => { setReceiptId(id || ""); navigate("receipts"); }}
            />
          )}
          {/* Usage Analytics tab: renders token, model, and cost breakdown charts for the active filter */}
          {tab === "analytics" && (
            <UsageAnalytics filter={filter} data={data} />
          )}
          {/* Team Activity tab: renders live team usage and recent activity feeds */}
          {tab === "activity" && <TeamActivity data={data} />}
          {/* Carbon Footprint tab: renders emissions and electricity views; delegates 401 handling back to `onLogout` */}
          {tab === "carbon" && (
            <Carbon filter={filter} user={user} onUnauthorized={onLogout} />
          )}
          {/* Receipts tab: shows both the scoped receipt generator (`ScopeReceipt`) and the itemised `Receipts` list */}
          {tab === "receipts" && (
            <>
              {/* Scoped receipt export/generation controls for the current user */}
              <ScopeReceipt user={user} />
              {/* Itemised AI call receipts viewer, passing `resolvedTheme` for styling and `receiptId` if drilled down from Overview */}
              <Receipts data={data} user={user} resolvedTheme={resolvedTheme} initialSelected={receiptId} />
            </>
          )}
          {/* Optimisation tab: displays optimisation findings and refreshes dashboard data immediately after any user decision */}
          {tab === "optimisation" && <Findings data={data} user={user} onDecision={refreshDashboard} />}
          {/* Organisation tab: renders a tabular breakdown of usage, cost, and CO2 grouped by department, team, and member */}
          {tab === "organisation" && (
            <section className="panel">
              {/* Section heading for the organisation-wide allocation table */}
              <h2>Department / team / individual allocation</h2>
              {/* Reusable `Table` displaying `data?.groups` across the 7 core usage and impact columns */}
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
          {/* Members tab (guarded by `managesMembers`): renders invitation and team membership management */}
          {tab === "members" && managesMembers && (
            <Team user={user} onLogout={onLogout} />
          )}
          {/* Devices tab: renders AI tool and authorised device connection management inside a split layout */}
          {tab === "devices" && (
            <div className="detail-split devices-split">
              {/* Device management component */}
              <Device />
            </div>
          )}
          {/* Configuration tab (guarded by `canConfigure`): renders organisation preferences and notifies `refreshDashboard` on save */}
          {tab === "configuration" && canConfigure && (
            <div className="detail-split">
              {/* Organisation configuration form component */}
              <Configuration user={user} onSaved={refreshDashboard} />
            </div>
          )}
        </main>
      </div>
      {/* Floating interactive guide character that greets the user and can navigate between workspace tabs */}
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
