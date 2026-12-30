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
    <div className={compact ? "flex shrink-0 items-center gap-1" : "mt-2 border-t border-[var(--admin-line)] pt-2"} aria-label="Theme settings">
      {!compact && <p className="px-1 pb-1 text-[10px] font-bold uppercase tracking-[0.14em] text-[var(--admin-muted)] lg:hidden">Theme</p>}
      <div className="flex gap-1 lg:flex-col" role="group" aria-label="Admin theme">
        {[["light", "☀", "Light theme"], ["dark", "◐", "Dark theme"]].map(([value, glyph, label]) => (
          <button key={value} type="button" aria-label={label} aria-pressed={theme === value}
            title={label} onClick={() => onChange(value)}
            className={`flex min-h-[44px] items-center justify-center gap-1.5 rounded-[8px] px-2.5 text-xs font-bold transition ${compact ? "min-w-[44px]" : "flex-1 lg:w-full"} ${theme === value ? "bg-[var(--admin-primary-bg)] text-[var(--admin-on-primary)]" : "text-[var(--admin-muted)] hover:bg-[var(--admin-soft)] hover:text-[var(--admin-text)]"}`}>
            <span aria-hidden="true">{glyph}</span><span className="lg:hidden">{value === "light" ? "Light" : "Dark"}</span>
          </button>
        ))}
      </div>
    </div>
  );
}
