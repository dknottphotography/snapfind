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
    <div className={compact ? "flex shrink-0 items-center gap-1" : "order-first w-full min-w-0 shrink-0 rounded-[10px] border border-[var(--admin-line)] bg-[var(--admin-surface)] p-1.5 lg:order-none lg:border-0 lg:bg-transparent lg:p-0 lg:pt-2"} aria-label="Theme settings">
      {!compact && <p className="px-1 pb-1 text-left text-[10px] font-bold uppercase tracking-[0.14em] text-[var(--admin-muted)] lg:text-center">Theme</p>}
      <div className="flex gap-1 lg:grid lg:grid-cols-1" role="group" aria-label="Admin theme">
        {[["light", "☀", "Light theme"], ["dark", "◐", "Dark theme"]].map(([value, glyph, label]) => (
          <button key={value} type="button" aria-label={label} aria-pressed={theme === value}
            title={label} onClick={() => onChange(value)}
            className={`flex min-h-[44px] min-w-[76px] flex-1 items-center justify-center gap-1 rounded-[8px] px-2 text-xs font-bold transition lg:min-w-0 lg:flex-col lg:gap-0.5 lg:px-1 ${compact ? "min-w-[44px]" : "lg:w-full"} ${theme === value ? "bg-[var(--admin-primary-bg)] text-[var(--admin-on-primary)]" : "text-[var(--admin-muted)] hover:bg-[var(--admin-soft)] hover:text-[var(--admin-text)]"}`}>
            <span aria-hidden="true" className="text-[15px] leading-none">{glyph}</span><span className="text-[11px] leading-tight">{value === "light" ? "Light" : "Dark"}</span>
          </button>
        ))}
      </div>
    </div>
  );
}
