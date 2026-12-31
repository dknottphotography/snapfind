import { useMemo, useRef, useState } from "react";

export const FULL_CROP = { x: 0, y: 0, w: 1, h: 1 };
const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

export function normalizeCrop(crop) {
  if (!crop || typeof crop !== "object") return { ...FULL_CROP };
  const x = clamp(Number(crop.x) || 0, 0, 0.98);
  const y = clamp(Number(crop.y) || 0, 0, 0.98);
  return {
    x, y,
    w: clamp(Number(crop.w) || 1, 0.02, 1 - x),
    h: clamp(Number(crop.h) || 1, 0.02, 1 - y),
  };
}

export function logoState(media) {
  const override = media?.logo_override || "";
  const uploadOff = media?.wm_apply === false && override !== "force";
  const on = override === "force" || (override !== "none" && !uploadOff);
  let label = "Logo ON · added at upload";
  if (override === "force") label = "Logo added by you";
  else if (override === "none" || uploadOff) label = "Logo OFF";
  return { on, label, override, uploadOff };
}

/** Phone-gallery style free crop: drag corners, edges, or the box. */
export function FreeCropOverlay({ crop, onChange }) {
  const boxRef = useRef(null);
  const dragRef = useRef(null);
  const c = normalizeCrop(crop);

  const start = (mode) => (event) => {
    event.preventDefault();
    event.stopPropagation();
    const rect = boxRef.current?.parentElement?.getBoundingClientRect();
    if (!rect) return;
    dragRef.current = { mode, rect, startX: event.clientX, startY: event.clientY, crop: c };
    event.currentTarget.setPointerCapture?.(event.pointerId);
  };
  const move = (event) => {
    const drag = dragRef.current;
    if (!drag) return;
    const dx = (event.clientX - drag.startX) / drag.rect.width;
    const dy = (event.clientY - drag.startY) / drag.rect.height;
    let { x, y, w, h } = drag.crop;
    const right = x + w;
    const bottom = y + h;
    if (drag.mode === "move") {
      x = clamp(x + dx, 0, 1 - w);
      y = clamp(y + dy, 0, 1 - h);
    } else {
      if (drag.mode.includes("w")) x = clamp(x + dx, 0, right - 0.02);
      if (drag.mode.includes("e")) w = clamp(w + dx, 0.02, 1 - x);
      if (drag.mode.includes("n")) y = clamp(y + dy, 0, bottom - 0.02);
      if (drag.mode.includes("s")) h = clamp(h + dy, 0.02, 1 - y);
      if (drag.mode.includes("w")) w = right - x;
      if (drag.mode.includes("n")) h = bottom - y;
    }
    onChange(normalizeCrop({ x, y, w, h }));
  };
  const end = () => { dragRef.current = null; };
  const handle = (mode, style, label) => (
    <button key={mode} type="button" aria-label={label} data-crop-handle={mode}
      onPointerDown={start(mode)} onPointerMove={move} onPointerUp={end} onPointerCancel={end}
      className="absolute z-20 flex h-11 w-11 -translate-x-1/2 -translate-y-1/2 touch-none items-center justify-center"
      style={style}>
      <span className="block h-5 w-5 rounded-full border-[3px] border-white bg-[#521324] shadow-[0_1px_8px_rgba(0,0,0,0.55)]" />
    </button>
  );

  return (
    <div ref={boxRef} data-testid="free-crop-box" className="absolute z-10 touch-none"
      style={{ left: `${c.x * 100}%`, top: `${c.y * 100}%`, width: `${c.w * 100}%`, height: `${c.h * 100}%`,
        border: "2px solid rgba(255,255,255,0.96)", boxShadow: "0 0 0 9999px rgba(10,8,9,0.58)" }}
      onPointerDown={start("move")} onPointerMove={move} onPointerUp={end} onPointerCancel={end}>
      <span aria-hidden="true" className="pointer-events-none absolute inset-0"
        style={{ backgroundImage: "linear-gradient(to right, transparent 33.333%, rgba(255,255,255,.45) 33.333%, rgba(255,255,255,.45) calc(33.333% + 1px), transparent calc(33.333% + 1px), transparent 66.666%, rgba(255,255,255,.45) 66.666%, rgba(255,255,255,.45) calc(66.666% + 1px), transparent calc(66.666% + 1px)), linear-gradient(to bottom, transparent 33.333%, rgba(255,255,255,.45) 33.333%, rgba(255,255,255,.45) calc(33.333% + 1px), transparent calc(33.333% + 1px), transparent 66.666%, rgba(255,255,255,.45) 66.666%, rgba(255,255,255,.45) calc(66.666% + 1px), transparent calc(66.666% + 1px))" }} />
      {handle("nw", { left: 0, top: 0, cursor: "nwse-resize" }, "Crop top left")}
      {handle("n", { left: "50%", top: 0, cursor: "ns-resize" }, "Crop top")}
      {handle("ne", { left: "100%", top: 0, cursor: "nesw-resize" }, "Crop top right")}
      {handle("e", { left: "100%", top: "50%", cursor: "ew-resize" }, "Crop right")}
      {handle("se", { left: "100%", top: "100%", cursor: "nwse-resize" }, "Crop bottom right")}
      {handle("s", { left: "50%", top: "100%", cursor: "ns-resize" }, "Crop bottom")}
      {handle("sw", { left: 0, top: "100%", cursor: "nesw-resize" }, "Crop bottom left")}
      {handle("w", { left: 0, top: "50%", cursor: "ew-resize" }, "Crop left")}
    </div>
  );
}

export function AlbumLogoPanel({ album, media, busyId, onClose, onToggleLogo, onCrop }) {
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(0);
  const photos = useMemo(() => (media || []).filter((m) => m.media_type !== "video"), [media]);
  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return q ? photos.filter((m) => String(m.filename || "").toLowerCase().includes(q)) : photos;
  }, [photos, query]);
  const pageSize = 50;
  const pages = Math.max(1, Math.ceil(filtered.length / pageSize));
  const safePage = Math.min(page, pages - 1);
  const rows = filtered.slice(safePage * pageSize, safePage * pageSize + pageSize);

  return (
    <div className="fixed inset-0 z-[70] flex items-end justify-center bg-[rgba(18,13,15,0.62)] p-0 sm:items-center sm:p-5"
      role="dialog" aria-modal="true" aria-label={`Logo and crop for ${album}`} onClick={onClose}>
      <div className="flex max-h-[94dvh] w-full max-w-3xl flex-col overflow-hidden rounded-t-[24px] bg-[var(--admin-surface)] text-[var(--admin-text)] shadow-float sm:rounded-[24px]"
        onClick={(e) => e.stopPropagation()}>
        <div className="flex items-start gap-3 border-b border-[var(--admin-line)] px-5 py-4">
          <div className="min-w-0 flex-1">
            <p className="text-[11px] font-bold uppercase tracking-[0.14em] text-[var(--admin-accent)]">Album Settings</p>
            <h2 className="mt-1 break-words font-serif text-[26px] leading-tight">Logo &amp; crop</h2>
            <p className="mt-1 text-[13px] leading-relaxed text-[var(--admin-muted)]">
              {album} · Logo ON prints the watermark on this photo. Logo OFF removes the added watermark.
            </p>
          </div>
          <button type="button" onClick={onClose} aria-label="Close logo and crop"
            className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full bg-[var(--admin-soft)] text-xl">×</button>
        </div>
        <div className="border-b border-[var(--admin-line)] px-5 py-3">
          <input value={query} onChange={(e) => { setQuery(e.target.value); setPage(0); }}
            placeholder="Search filename…" aria-label="Search photos in this album"
            className="min-h-[48px] w-full rounded-[12px] border border-[var(--admin-line)] bg-[var(--admin-bg)] px-4 text-base outline-none placeholder:text-[var(--admin-muted)]" />
          <p className="mt-2 text-[12px] font-medium text-[var(--admin-muted)]">
            {filtered.length} photo{filtered.length === 1 ? "" : "s"} · page {safePage + 1} of {pages}
          </p>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-3 py-2 sm:px-5">
          {rows.length === 0 && <p className="px-2 py-10 text-center text-sm text-[var(--admin-muted)]">No photos match.</p>}
          {rows.map((m) => {
            const state = logoState(m);
            const busy = busyId === m.id;
            return (
              <div key={m.id} className="flex min-w-0 items-start gap-2.5 border-b sm:gap-3 border-[var(--admin-line)] py-3 last:border-b-0">
                {(m.display_url || m.url || m.clean_url) ? (
                  <img src={m.display_url || m.url || m.clean_url} alt="" loading="lazy" decoding="async"
                    className="h-14 w-14 shrink-0 rounded-[10px] bg-[var(--admin-soft)] object-contain" />
                ) : <span className="flex h-14 w-14 shrink-0 items-center justify-center rounded-[10px] bg-[var(--admin-soft)] text-[11px] text-[var(--admin-muted)]">{m.status}</span>}
                <div className="min-w-0 flex-1">
                  <p className="break-all text-sm font-bold leading-snug">{m.filename}</p>
                  <p className="mt-0.5 text-[12px] leading-snug text-[var(--admin-muted)]">{state.label}</p>
                  <div className="mt-2 grid w-full min-w-0 grid-cols-2 gap-2" role="group" aria-label={`Logo choice for ${m.filename}`}>
                    <button type="button" disabled={busy || m.status === "processing"}
                      onClick={() => onToggleLogo(m, true)}
                      aria-label={`Logo on for ${m.filename}`} aria-pressed={state.on}
                      className={`min-h-[44px] min-w-0 whitespace-nowrap rounded-full border px-2 text-sm font-bold disabled:opacity-40 ${state.on ? "border-transparent bg-[var(--admin-primary-bg)] text-[var(--admin-on-primary)] shadow-sm" : "border-[var(--admin-line)] bg-[var(--admin-bg)] text-[var(--admin-text)]"}`}>
                      {busy ? "Working…" : "Logo ON"}
                    </button>
                    <button type="button" disabled={busy || m.status === "processing" || state.override === "none" || state.uploadOff}
                      onClick={() => onToggleLogo(m, false)}
                      aria-label={`Logo off for ${m.filename}`} aria-pressed={!state.on} style={!state.on ? { opacity: 1 } : undefined}
                      className={`min-h-[44px] min-w-0 whitespace-nowrap rounded-full border px-2 text-sm font-bold disabled:opacity-40 ${!state.on ? "border-transparent bg-[var(--admin-primary-bg)] text-[var(--admin-on-primary)] shadow-sm" : "border-[var(--admin-line)] bg-[var(--admin-bg)] text-[var(--admin-text)]"}`}>
                      Logo OFF
                    </button>
                  </div>
                  <div className="mt-2 flex min-w-0 items-center justify-between gap-2">
                    <button type="button" disabled={busy || m.status === "processing"} onClick={() => onCrop(m)}
                      className="min-h-[44px] shrink-0 rounded-full border border-[var(--admin-line)] px-3.5 text-sm font-bold disabled:opacity-40">
                      Crop
                    </button>
                    <span className="flex shrink-0 items-center gap-1.5">
                      <span className="text-[12px] font-bold">{state.on ? "ON" : "OFF"}</span>
                      <button type="button" role="switch" aria-checked={state.on}
                        aria-label={`Logo for ${m.filename}`} disabled={busy || m.status === "processing"}
                        onClick={() => onToggleLogo(m, !state.on)}
                        className="relative h-11 w-14 shrink-0 rounded-full disabled:opacity-40">
                        <span aria-hidden="true" className={`absolute inset-x-1 top-1/2 h-7 -translate-y-1/2 rounded-full transition ${state.on ? "bg-[var(--admin-primary-bg)]" : "bg-[var(--admin-soft)]"}`} />
                        <span aria-hidden="true" className={`absolute top-1/2 h-5 w-5 -translate-y-1/2 rounded-full bg-white shadow transition-all ${state.on ? "left-[28px]" : "left-2"}`} />
                      </button>
                    </span>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
        {pages > 1 && (
          <div className="flex items-center justify-between gap-3 border-t border-[var(--admin-line)] px-5 py-3">
            <button type="button" disabled={safePage === 0} onClick={() => setPage(safePage - 1)}
              className="min-h-[44px] rounded-full border border-[var(--admin-line)] px-4 text-sm font-bold disabled:opacity-40">Previous</button>
            <span className="text-sm font-semibold">{safePage + 1} / {pages}</span>
            <button type="button" disabled={safePage >= pages - 1} onClick={() => setPage(safePage + 1)}
              className="min-h-[44px] rounded-full border border-[var(--admin-line)] px-4 text-sm font-bold disabled:opacity-40">Next</button>
          </div>
        )}
      </div>
    </div>
  );
}
