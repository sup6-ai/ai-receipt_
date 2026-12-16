/*
 * ============================================================================
 * File: frontend/src/components/ThemeSwitcher.jsx
 * Purpose in our project:
 *   Renders the compact segmented theme selector control in the UI so users
 *   can switch between OS-synchronized ("system"), "dark", and "light" themes.
 * Responsibilities:
 *   - Defines the supported theme mode options and their accessible labels/icons.
 *   - Highlights the currently active theme button using CSS and `aria-pressed`.
 *   - Calls `setThemeMode` when the user clicks any theme option button.
 * ============================================================================
 */

// Import React so JSX elements in this presentational component compile cleanly.
import React from "react";

// Ordered configuration list defining the three supported theme modes, icons, and tooltip/ARIA labels.
const MODES = [
  // Follow the operating system's light/dark preference automatically.
  { id: "system", symbol: "🖥️", title: "System theme" },
  // Force dark color scheme across the dashboard and background effects.
  { id: "dark", symbol: "🌙", title: "Dark theme" },
  // Force light color scheme across the dashboard and background effects.
  { id: "light", symbol: "☀️", title: "Light theme" },
];

// Export ThemeSwitcher, controlled by the parent via `themeMode` and `setThemeMode` props.
export default function ThemeSwitcher({ themeMode, setThemeMode }) {
  // Render the outer wrapper containing a small heading label and the segmented button group.
  return (
    <div className="theme-switcher-wrap">
      {/* Visual section label identifying the control as the theme mode selector. */}
      <div className="theme-switcher-label">THEME MODE</div>
      {/* Accessible ARIA group container holding the three mutually exclusive theme buttons. */}
      <div className="theme-switcher-group" role="group" aria-label="Theme mode">
        {/* Iterate over MODES to render one toggle button per theme option. */}
        {MODES.map((m) => {
          // Check whether this button corresponds to the currently active theme mode.
          const active = themeMode === m.id;
          // Return the icon button with accessible attributes and active styling.
          return (
            <button
              // Stable React key based on the unique mode identifier.
              key={m.id}
              // Explicit button type prevents accidental form submission if placed inside a form.
              type="button"
              // Tooltip text shown on mouse hover.
              title={m.title}
              // Screen-reader label describing the icon-only button.
              aria-label={m.title}
              // Expose toggle selection state to assistive technologies.
              aria-pressed={active}
              // Apply the "active" CSS class only to the currently selected mode button.
              className={`theme-symbol-btn ${active ? "active" : ""}`}
              // Notify the parent state setter when the user selects this theme mode.
              onClick={() => setThemeMode(m.id)}
            >
              {/* Render the emoji symbol representing this theme option. */}
              {m.symbol}
            </button>
          );
        })}
      </div>
    </div>
  );
}