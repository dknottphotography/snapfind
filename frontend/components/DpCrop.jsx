import { useEffect, useRef, useState } from "react";

// WhatsApp DP: square crop (drag to pan, zoom slider) OR full
// size image (whole photo, natural aspect, no crop). No round.
// Crop model shared with backend gallery_s3.apply_square_crop:
// { mode: "square"|"full", zoom: 1-3, pan_x: -1..1, pan_y: -1..1 }
// zoom 1 = largest centred square. No saved crop = full size,
// matching share.jpg (backend applies no crop then).
export const DEFAULT_DP_CROP = { mode: "square", zoom: 1, pan_x: 0, pan_y: 0 };
export const FULL_DP = { mode: "full", zoom: 1, pan_x: 0, pan_y: 0 };

export function normalizeDpCrop(crop) {
  if (!crop || typeof crop !== "object") return { ...FULL_DP };
  const clamp = (v, lo, hi, fallback) => {
    const n = Number(v);
    return Number.isFinite(n) ? Math.min(hi, Math.max(lo, n)) : fallback;
  };
  return {
    mode: crop.mode === "full" ? "full" : "square",
    zoom: clamp(crop.zoom, 1, 3, 1),
    pan_x: clamp(crop.pan_x, -1, 1, 0),
    pan_y: clamp(crop.pan_y, -1, 1, 0),
  };
}

// Image placement inside a square frame, in % of frame size.
function placement(aspect, crop) {
  const { zoom, pan_x, pan_y } = normalizeDpCrop(crop);
  let w, h;
  if (aspect >= 1) { h = 100 * zoom; w = aspect * 100 * zoom; }
  else { w = 100 * zoom; h = (100 / aspect) * zoom; }
  // pan_x > 0 = crop square moves right = image moves left.
  const offX = -pan_x * Math.max(0, (w - 100) / 2);
  const offY = -pan_y * Math.max(0, (h - 100) / 2);
  return { w, h, offX, offY };
}

function CropImg({ src, crop, aspect, onAspect, alt }) {
  const { w, h, offX, offY } = placement(aspect, crop);
  return (
    // eslint-disable-next-line @next/next/no-img-element
    <img
      src={src}
      alt={alt || ""}
      draggable={false}
      onLoad={(e) => {
        const { naturalWidth, naturalHeight } = e.currentTarget;
        if (naturalWidth && naturalHeight && onAspect) {
          onAspect(naturalWidth / naturalHeight);
        }
      }}
      className="pointer-events-none absolute max-w-none select-none"
      style={{
        width: `${w}%`,
        height: `${h}%`,
        left: `calc(50% + ${offX}%)`,
        top: `calc(50% + ${offY}%)`,
        transform: "translate(-50%, -50%)",
      }}
    />
  );
}

// Small preview of the saved (or draft) DP: square crop, or the
// whole photo at natural aspect in full size mode.
export function DpCropPreview({ src, crop, size = 72, label }) {
  const [aspect, setAspect] = useState(1.5);
  const full = normalizeDpCrop(crop).mode === "full";
  const box = size + 20;
  const w = full ? Math.min(box, box * aspect) : size;
  const h = full ? Math.min(box, box / aspect) : size;
  return (
    <figure className="flex flex-col items-center gap-1.5">
      <span
        className="relative block shrink-0 overflow-hidden rounded-[14px] bg-[#171214] ring-1 ring-hairline"
        style={{ width: w, height: h }}
      >
        {src ? (
          full ? (
            // eslint-disable-next-line @next/next/no-img-element
            <img src={src} alt="WhatsApp display picture preview" draggable={false}
              onLoad={(e) => { const { naturalWidth, naturalHeight } = e.currentTarget;
                if (naturalWidth && naturalHeight) setAspect(naturalWidth / naturalHeight); }}
              className="absolute inset-0 h-full w-full object-contain" />
          ) : (
            <CropImg src={src} crop={crop} aspect={aspect} onAspect={setAspect} alt="WhatsApp display picture preview" />
          )
        ) : null}
      </span>
      {label ? <figcaption className="text-[11px] font-medium text-warmgrey">{label}</figcaption> : null}
    </figure>
  );
}

export default function DpCropEditor({ src, initialCrop, saving, onSave, onCancel }) {
  const [crop, setCrop] = useState(() => normalizeDpCrop(initialCrop));
  const [aspect, setAspect] = useState(1.5);
  const frameRef = useRef(null);
  const dragRef = useRef(null);

  useEffect(() => { setCrop(normalizeDpCrop(initialCrop)); }, [initialCrop, src]);

  const onPointerDown = (e) => {
    const rect = frameRef.current?.getBoundingClientRect();
    if (!rect) return;
    dragRef.current = { x: e.clientX, y: e.clientY, crop, rect };
    e.currentTarget.setPointerCapture?.(e.pointerId);
  };
  const onPointerMove = (e) => {
    const drag = dragRef.current;
    if (!drag) return;
    const { w, h } = placement(aspect, drag.crop);
    const maxOffX = Math.max(0, (w - 100) / 2); // % of frame
    const maxOffY = Math.max(0, (h - 100) / 2);
    const dxPct = ((e.clientX - drag.x) / drag.rect.width) * 100;
    const dyPct = ((e.clientY - drag.y) / drag.rect.height) * 100;
    setCrop(normalizeDpCrop({
      ...drag.crop,
      // Dragging the photo right moves the crop square left.
      pan_x: maxOffX > 0 ? drag.crop.pan_x - dxPct / maxOffX : 0,
      pan_y: maxOffY > 0 ? drag.crop.pan_y - dyPct / maxOffY : 0,
    }));
  };
  const endDrag = () => { dragRef.current = null; };

  const full = crop.mode === "full";
  const modeBtn = (mode, text) => (
    <button type="button" aria-pressed={crop.mode === mode}
      onClick={() => setCrop((c) => normalizeDpCrop({ ...c, mode }))}
      className={`inline-flex min-h-[44px] flex-1 items-center justify-center rounded-full px-4 py-2 text-sm font-semibold transition sm:flex-none ${crop.mode === mode ? "bg-wine text-white" : "text-warmgrey hover:text-ink"}`}>
      {text}
    </button>
  );
  return (
    <div className="mt-4 rounded-[18px] border border-hairline bg-ivory p-4 sm:p-5">
      <div className="mb-4 flex rounded-full border border-hairline bg-white p-1 sm:inline-flex" role="group" aria-label="Display picture size">
        {modeBtn("square", "Square crop")}
        {modeBtn("full", "Full size image")}
      </div>
      <div className="flex flex-col gap-5 sm:flex-row sm:items-start">
        {/* Square crop frame */}
        <div className="mx-auto w-full max-w-[320px] shrink-0 sm:mx-0">
          {full ? (
            <div className="relative mx-auto w-fit max-w-full overflow-hidden rounded-[18px] bg-[#171214] ring-1 ring-hairline">
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img src={src} alt="Full size display picture" draggable={false}
                onLoad={(e) => { const { naturalWidth, naturalHeight } = e.currentTarget;
                  if (naturalWidth && naturalHeight) setAspect(naturalWidth / naturalHeight); }}
                className="block max-h-[320px] w-auto max-w-full object-contain" />
            </div>
          ) : (
            <div
              ref={frameRef}
              role="application"
              aria-label="Drag to adjust the display picture crop"
              onPointerDown={onPointerDown}
              onPointerMove={onPointerMove}
              onPointerUp={endDrag}
              onPointerCancel={endDrag}
              className="relative aspect-square w-full cursor-grab touch-none overflow-hidden rounded-[18px] bg-[#171214] ring-1 ring-hairline active:cursor-grabbing"
            >
              <CropImg src={src} crop={crop} aspect={aspect} onAspect={setAspect} alt="Adjust display picture" />
              {/* Thirds grid (square only — no circle guide) */}
              <span className="pointer-events-none absolute inset-y-0 left-1/3 w-px bg-white/35" />
              <span className="pointer-events-none absolute inset-y-0 left-2/3 w-px bg-white/35" />
              <span className="pointer-events-none absolute inset-x-0 top-1/3 h-px bg-white/35" />
              <span className="pointer-events-none absolute inset-x-0 top-2/3 h-px bg-white/35" />
            </div>
          )}
          <p className="mt-2 text-center text-[12px] text-warmgrey">
            {full ? "Whole photo, no crop — exactly as it shows in the link preview."
                  : "Drag the photo to position it inside the square."}
          </p>
        </div>

        <div className="min-w-0 flex-1">
          <div className="flex items-start gap-4">
            <DpCropPreview src={src} crop={crop} size={72} label="Link preview" />
          </div>

          {!full && (
          <label className="mt-5 block text-[13px] font-medium text-ink">
            Zoom
            <span className="mt-2 flex items-center gap-3">
              <span aria-hidden="true" className="text-warmgrey">−</span>
              <input
                type="range"
                min="1"
                max="3"
                step="0.01"
                value={crop.zoom}
                aria-label="Zoom"
                onChange={(e) => setCrop((c) => normalizeDpCrop({ ...c, zoom: Number(e.target.value) }))}
                className="h-11 w-full accent-[#521324]"
              />
              <span aria-hidden="true" className="text-warmgrey">+</span>
              <span className="w-12 shrink-0 text-right text-[13px] tabular-nums text-warmgrey">
                {crop.zoom.toFixed(2)}×
              </span>
            </span>
          </label>
          )}

          <div className="mt-3 flex flex-wrap items-center gap-2.5">
            <button
              type="button"
              disabled={saving}
              onClick={() => onSave(crop)}
              className="inline-flex min-h-[48px] items-center justify-center rounded-full bg-wine px-6 py-2.5 text-sm font-semibold text-white transition hover:opacity-90 disabled:opacity-50"
            >
              {saving ? "Saving…" : full ? "Save full size" : "Save crop"}
            </button>
            <button
              type="button"
              disabled={saving}
              onClick={() => setCrop({ ...DEFAULT_DP_CROP })}
              className="inline-flex min-h-[48px] items-center justify-center rounded-full border border-hairline bg-white px-5 py-2.5 text-sm font-semibold transition hover:border-[#CFC2B2] disabled:opacity-50"
            >
              Reset
            </button>
            <button
              type="button"
              disabled={saving}
              onClick={onCancel}
              className="inline-flex min-h-[48px] items-center justify-center rounded-full px-4 py-2.5 text-sm font-semibold text-warmgrey transition hover:text-ink disabled:opacity-50"
            >
              Cancel
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
