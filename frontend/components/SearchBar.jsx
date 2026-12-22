import { useEffect, useRef } from "react";

// Live-filter search input: clear (×) button, Esc clears, and the "/"
// keyboard shortcut focuses it (unless typing in another field).
// shortcut=false for secondary search bars on the same page.
export default function SearchBar({
  value, onChange, placeholder = "Search…", id, shortcut = true,
  resultCount = null, totalCount = null, style, inputStyle, className = "",
}) {
  const ref = useRef(null);
  useEffect(() => {
    if (!shortcut) return;
    const onKey = (e) => {
      if (e.key !== "/" || e.metaKey || e.ctrlKey || e.altKey) return;
      const t = e.target;
      if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" ||
                t.tagName === "SELECT" || t.isContentEditable)) return;
      e.preventDefault();
      ref.current?.focus();
      ref.current?.select();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [shortcut]);

  return (
    <div className={`relative ${className}`} style={style}>
      <span aria-hidden="true"
        className="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 text-[15px] opacity-60">
        ⌕
      </span>
      <input
        ref={ref}
        id={id}
        type="search"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        onKeyDown={(e) => { if (e.key === "Escape") onChange(""); }}
        placeholder={placeholder}
        aria-label={placeholder}
        autoComplete="off"
        className="min-h-[44px] w-full rounded-full border border-hairline bg-white py-2.5 pl-10 pr-16 text-sm text-ink outline-none transition placeholder:text-[#B4AA9C] focus:border-wine focus:ring-2 focus:ring-[rgba(82,19,36,0.16)] [&::-webkit-search-cancel-button]:hidden"
        style={inputStyle}
      />
      {value ? (
        <button type="button" aria-label="Clear search" title="Clear search"
          onClick={() => { onChange(""); ref.current?.focus(); }}
          className="absolute right-1.5 top-1/2 flex h-9 w-9 -translate-y-1/2 items-center justify-center rounded-full text-base leading-none opacity-70 transition hover:opacity-100">
          ×
        </button>
      ) : shortcut ? (
        <kbd aria-hidden="true"
          className="pointer-events-none absolute right-3.5 top-1/2 -translate-y-1/2 rounded-md border border-hairline px-1.5 py-0.5 text-[11px] font-semibold opacity-60">
          /
        </kbd>
      ) : null}
      {value && resultCount != null && (
        <p className="mt-1.5 px-2 text-xs opacity-70" role="status">
          {resultCount} of {totalCount} shown
        </p>
      )}
    </div>
  );
}

// Case-insensitive substring match across the given fields.
export function matchesQuery(query, ...fields) {
  const q = (query || "").trim().toLowerCase();
  if (!q) return true;
  return fields.some((f) => String(f ?? "").toLowerCase().includes(q));
}
