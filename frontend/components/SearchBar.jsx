import { useEffect, useRef } from "react";
import { IconSearch, IconX, IconFolder, IconChevronRight } from "./icons";
import CoverImage from "./CoverImage";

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
    <div className={`box-border min-w-0 ${className}`} style={style}>
      <div
        className="search-pill box-border flex overflow-hidden h-11 w-full min-w-0 max-w-full items-center gap-2 rounded-[10px] border pl-3 pr-1 shadow-none transition focus-within:ring-2 focus-within:ring-[rgba(82,19,36,0.14)]"
        style={{
          background: "var(--admin-surface, var(--ws-soft2, #FFFFFF))",
          borderColor: "var(--admin-line, var(--ws-line, #E7DFD6))",
          color: "var(--admin-text, var(--ws-text, #171214))",
        }}>
        <span aria-hidden="true" className="flex shrink-0 items-center"
          style={{ color: "var(--admin-accent, var(--ws-accent, #521324))" }}>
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
          className="min-h-[44px] min-w-[120px] flex-1 border-0 bg-transparent p-0 text-[15px] leading-none outline-none focus:outline-none focus-visible:outline-none placeholder:text-[var(--admin-muted,var(--ws-muted,#8A7F72))] placeholder:opacity-100 [&::-webkit-search-cancel-button]:hidden"
          style={{ color: "inherit", ...inputStyle }}
        />
        {value ? (
          <button type="button" aria-label="Clear search" title="Clear search"
            onClick={() => { onChange(""); ref.current?.focus(); }}
            className="flex h-11 w-11 shrink-0 items-center justify-center rounded-[8px] transition hover:opacity-80"
            style={{ background: "var(--ws-soft, #F3E4E7)", color: "var(--admin-accent, var(--ws-accent, #521324))" }}>
            <IconX size={15} />
          </button>
        ) : shortcut ? (
          <kbd aria-hidden="true"
            className="pointer-events-none mr-2 hidden shrink-0 rounded-md border px-1.5 py-0.5 text-[11px] font-semibold opacity-60 sm:block"
            style={{ borderColor: "var(--admin-line, var(--ws-line, #E7DFD6))" }}>
            /
          </kbd>
        ) : (
          <span aria-hidden="true" className="w-2 shrink-0" />
        )}
      </div>
      {value && resultCount != null && (
        <p className="mt-2 px-3 text-xs font-semibold" role="status"
          style={{ color: "var(--ws-muted, #8A7F72)" }}>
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

// Matching-album perforated tickets under a search bar: compact
// 2x2 grid (up to 4) of mini tickets — DP thumb left, serif name +
// photo count, dashed tear line with notch circles, OPEN stub right.
// Themed through the --ws-* workspace vars (wine/ivory fallbacks).
// folders: [{ name, count, cover?, fallbackCover? }] (cover = DP);
// onPick(name) jumps to that folder.
export function FolderMatchChips({ folders, onPick, label = "Matching album", align = "start", style }) {
  if (!folders?.length) return null;
  const centered = align === "center";
  const shown = folders.slice(0, 4);
  const extra = folders.length - shown.length;
  return (
    <div className="mt-3" style={style} role="group" aria-label={`${label}${folders.length === 1 ? "" : "s"}`}>
      <p className="mb-1.5 text-[9.5px] font-bold uppercase tracking-[0.22em]"
        style={{ color: "var(--ws-muted, #8A7F72)", textAlign: centered ? "center" : "left" }}>
        {label}{folders.length === 1 ? "" : "s"}
      </p>
      <div className={`grid grid-cols-2 gap-2 ${centered ? "mx-auto max-w-[520px]" : "max-w-[520px]"}`}>
        {shown.map(({ name, count, cover, fallbackCover }) => (
          <button key={name} type="button" onClick={() => onPick(name)}
            aria-label={`Open ${name} album, ${count} photo${count === 1 ? "" : "s"}`}
            className="group relative flex min-h-[72px] w-full items-stretch overflow-hidden rounded-[14px] border text-left shadow-soft transition hover:-translate-y-px focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-[rgba(82,19,36,0.18)]"
            style={{
              background: "var(--admin-surface, var(--ws-soft2, #FFFFFF))",
              borderColor: "var(--admin-line, var(--ws-line, #E7DFD6))",
              color: "var(--admin-text, var(--ws-text, #171214))",
            }}>
            {/* wine ribbon edge */}
            <span aria-hidden="true" className="w-[4px] shrink-0"
              style={{ background: "var(--ws-btn, linear-gradient(180deg, #521324, #A12B4C))" }} />
            {/* DP thumb */}
            <span aria-hidden="true" className="relative my-2 ml-1.5 block h-[52px] w-[38px] shrink-0 self-center overflow-hidden rounded-[9px]"
              style={{ background: "var(--ws-btn, linear-gradient(120deg, #521324, #A12B4C))", color: "var(--ws-on-accent, #FAF7F2)" }}>
              <span className="absolute inset-0 flex items-center justify-center"><IconFolder size={16} /></span>
              {cover && <CoverImage src={cover} fallbackSrc={fallbackCover || null} />}
            </span>
            {/* name + count */}
            <span className="flex min-w-0 flex-1 flex-col justify-center py-1.5 pl-2 pr-1">
              <span className="block break-words font-serif text-[12.5px] uppercase leading-[1.15]">{name}</span>
              <span className="mt-0.5 block truncate text-[10.5px] font-semibold" style={{ color: "var(--ws-muted, #8A7F72)" }}>
                {count} photo{count === 1 ? "" : "s"}
              </span>
            </span>
            {/* perforated tear line + notches */}
            <span aria-hidden="true" className="relative w-0 shrink-0 border-l border-dashed"
              style={{ borderColor: "var(--admin-line, var(--ws-line, #E7DFD6))" }}>
              <span className="absolute -left-[6px] -top-[6px] h-[11px] w-[11px] rounded-full"
                style={{ background: "var(--ws-ground, #FAF7F2)" }} />
              <span className="absolute -bottom-[6px] -left-[6px] h-[11px] w-[11px] rounded-full"
                style={{ background: "var(--ws-ground, #FAF7F2)" }} />
            </span>
            {/* OPEN stub */}
            <span aria-hidden="true" className="flex w-[31px] shrink-0 flex-col items-center justify-center gap-1">
              <span className="flex h-6 w-6 items-center justify-center rounded-full transition group-hover:translate-x-0.5"
                style={{ background: "var(--ws-btn, linear-gradient(120deg, #521324, #A12B4C))", color: "var(--ws-on-accent, #FAF7F2)" }}>
                <IconChevronRight size={13} />
              </span>
              <span className="text-[7.5px] font-bold uppercase tracking-[0.18em]"
                style={{ color: "var(--ws-muted, #8A7F72)" }}>Open</span>
            </span>
          </button>
        ))}
      </div>
      {extra > 0 && (
        <p className="mt-1.5 text-[11px] font-semibold"
          style={{ color: "var(--ws-muted, #8A7F72)", textAlign: centered ? "center" : "left" }}>
          +{extra} more matching album{extra === 1 ? "" : "s"} — keep typing to narrow
        </p>
      )}
    </div>
  );
}
