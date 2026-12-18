import React from "react";

const MODES = [
  { id: "system", symbol: "🖥️", title: "System theme" },
  { id: "dark", symbol: "🌙", title: "Dark theme" },
  { id: "light", symbol: "☀️", title: "Light theme" },
];

export default function ThemeSwitcher({ themeMode, setThemeMode }) {
  return (
    <div className="theme-switcher-wrap">
      <div className="theme-switcher-label">THEME MODE</div>
      <div className="theme-switcher-group" role="group" aria-label="Theme mode">
        {MODES.map((m) => {
          const active = themeMode === m.id;
          return (
            <button
              key={m.id}
              type="button"
              title={m.title}
              aria-label={m.title}
              aria-pressed={active}
              className={`theme-symbol-btn ${active ? "active" : ""}`}
              onClick={() => setThemeMode(m.id)}
            >
              {m.symbol}
            </button>
          );
        })}
      </div>
    </div>
  );
}