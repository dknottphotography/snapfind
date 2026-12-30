import { useEffect, useState } from "react";

export function useAdminTheme() {
  const [theme, setTheme] = useState("dark");
  useEffect(() => {
    let next = "dark";
    try {
      const q = new URLSearchParams(window.location.search).get("theme");
      const saved = localStorage.getItem("dknott:admin-theme");
      next = q === "light" || q === "dark" ? q
        : saved === "light" || saved === "dark" ? saved
        : window.matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark";
    } catch {}
    setTheme(next);
    document.documentElement.dataset.adminTheme = next;
  }, []);
  const pickTheme = (next) => {
    setTheme(next);
    document.documentElement.dataset.adminTheme = next;
    try { localStorage.setItem("dknott:admin-theme", next); } catch {}
  };
  return [theme, pickTheme];
}

export function AdminThemeToggle({ theme, onChange, compact = false }) {
  return (
    <div className={compact ? "flex shrink-0 items-center gap-1" : "admin-theme-toggle"} aria-label="Theme settings">
      {!compact && <p className="admin-theme-label">Theme</p>}
      <div className={compact ? "flex gap-1" : "admin-theme-options"} role="group" aria-label="Admin theme">
        {[["light", "☀", "Light theme"], ["dark", "◐", "Dark theme"]].map(([value, glyph, label]) => (
          <button key={value} type="button" aria-label={label} aria-pressed={theme === value}
            title={label} onClick={() => onChange(value)}
            className={`admin-theme-button ${compact ? "min-w-[44px]" : ""} ${theme === value ? "bg-[var(--admin-primary-bg)] text-[var(--admin-on-primary)]" : "text-[var(--admin-muted)] hover:bg-[var(--admin-soft)] hover:text-[var(--admin-text)]"}`}>
            <span aria-hidden="true" className="text-[15px] leading-none">{glyph}</span><span className="text-[11px] leading-tight">{value === "light" ? "Light" : "Dark"}</span>
          </button>
        ))}
      </div>
    </div>
  );
}
