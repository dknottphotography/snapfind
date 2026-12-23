import { useEffect, useRef } from "react";
import { IconSearch, IconX } from "./icons";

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
        className="pointer-events-none absolute left-4 top-1/2 -translate-y-1/2 text-wine">
        <IconSearch size={18} />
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
        maxLength={100}
        className="min-h-[52px] w-full rounded-full border border-hairline bg-white py-3 pl-11 pr-14 text-base sm:pr-16 sm:text-[15px] text-ink shadow-soft outline-none transition placeholder:text-[#B4AA9C] focus:border-wine focus:ring-4 focus:ring-[rgba(82,19,36,0.12)] [&::-webkit-search-cancel-button]:hidden"
        style={inputStyle}
      />
      {value ? (
        <button type="button" aria-label="Clear search" title="Clear search"
          onClick={() => { onChange(""); ref.current?.focus(); }}
          className="absolute right-1.5 top-1/2 flex h-11 w-11 -translate-y-1/2 items-center justify-center rounded-full bg-wine-soft text-wine transition hover:bg-peach">
          <IconX size={15} />
        </button>
      ) : shortcut ? (
        <kbd aria-hidden="true"
          className="pointer-events-none absolute right-3.5 hidden sm:block top-1/2 -translate-y-1/2 rounded-md border border-hairline px-1.5 py-0.5 text-[11px] font-semibold opacity-60">
          /
        </kbd>
      ) : null}
      {value && resultCount != null && (
        <p className="mt-2 px-3 text-xs font-semibold text-warmgrey" role="status">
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
