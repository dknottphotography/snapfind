import { useEffect, useMemo, useRef, useState } from "react";

// ve.ai-style pre-upload watermark panel: Apply watermark ON/OFF,
// Position Left/Right, Opacity slider, Size slider, live preview on
// the first selected photo. The chosen settings apply to the whole
// selected batch and are stored per photo on the server. Simple
// photographer choice only: Apply ON prints the logo exactly as
// previewed, Apply OFF adds none. No existing-logo detection.
export const DEFAULT_WATERMARK_CHOICE = {
  apply: true, opacity: 85, size: 9, position: "left",
};

export default function UploadWatermarkPanel({
  files,
  initial,
  logoWhiteUrl = "",
  logoBlackUrl = "",
  contextLabel = "",
  onConfirm,
  onCancel,
}) {
  const [apply, setApply] = useState(initial?.apply !== false);
  const [opacity, setOpacity] = useState(
    Math.min(100, Math.max(10, Number(initial?.opacity) || 85)));
  const [size, setSize] = useState(
    Math.min(25, Math.max(5, Number(initial?.size) || 9)));
  const [position, setPosition] = useState(
    initial?.position === "right" ? "right" : "left");
  const [variant, setVariant] = useState("white");
  const imgRef = useRef(null);

  const photos = useMemo(
    () => (files || []).filter((f) => (f.type || "").startsWith("image/")),
    [files]);
  const previewFile = photos[0] || null;
  const previewUrl = useMemo(
    () => (previewFile ? URL.createObjectURL(previewFile) : ""),
    [previewFile]);
  const stripUrls = useMemo(
    () => photos.slice(0, 8).map((f) => URL.createObjectURL(f)),
    [photos]);
  useEffect(() => () => {
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    stripUrls.forEach((u) => URL.revokeObjectURL(u));
  }, [previewUrl, stripUrls]);

  // Pick light/dark logo from the chosen bottom corner's brightness,
  // mirroring the server rule (dark photo -> light logo).
  const sampleBrightness = (pos = position) => {
    const img = imgRef.current;
    if (!img || !img.naturalWidth) return;
    try {
      const canvas = document.createElement("canvas");
      canvas.width = 48; canvas.height = 48;
      const ctx = canvas.getContext("2d", { willReadFrequently: true });
      const sw = img.naturalWidth * 0.3;
      const sh = img.naturalHeight * 0.3;
      const sx = pos === "right" ? img.naturalWidth - sw : 0;
      ctx.drawImage(img, sx, img.naturalHeight - sh, sw, sh, 0, 0, 48, 48);
      const data = ctx.getImageData(0, 0, 48, 48).data;
      let sum = 0;
      for (let i = 0; i < data.length; i += 16) {
        sum += 0.299 * data[i] + 0.587 * data[i + 1] + 0.114 * data[i + 2];
      }
      const mean = sum / (data.length / 16);
      setVariant(mean >= 150 ? "black" : "white");
    } catch { /* keep white */ }
  };

  const customLogoUrl = variant === "black" ? logoBlackUrl : logoWhiteUrl;
  const logoUrl = customLogoUrl || "/dknott-logo.svg";
  const photoCount = photos.length;
  const otherCount = (files || []).length - photoCount;

  return (
    <div className="fixed inset-0 z-[90] flex items-end justify-center p-0 sm:items-center sm:p-4"
      style={{ background: "rgba(10,8,9,0.62)" }}
      role="dialog" aria-modal="true" aria-label="Watermark settings for this upload"
      data-testid="upload-watermark-panel">
      <div className="max-h-[94dvh] w-full max-w-[560px] overflow-y-auto rounded-t-[22px] p-5 shadow-2xl sm:rounded-[22px]"
        style={{ background: "var(--admin-surface,#202020)", color: "var(--admin-text,#faf7f2)" }}>
        <div className="flex items-start justify-between gap-3">
          <div>
            <h2 className="text-[19px] font-bold leading-tight">Watermark</h2>
            <p className="mt-0.5 text-[13px]" style={{ color: "var(--admin-muted,rgba(250,247,242,.68))" }}>
              {photoCount} photo{photoCount === 1 ? "" : "s"}
              {otherCount > 0 ? ` + ${otherCount} video${otherCount === 1 ? "" : "s"} (no logo on videos)` : ""}
              {contextLabel ? ` · ${contextLabel}` : ""}
            </p>
          </div>
          <button type="button" onClick={onCancel} aria-label="Cancel upload"
            className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full text-lg"
            style={{ background: "var(--admin-soft,rgba(250,247,242,.09))" }}>×</button>
        </div>

        {/* Live preview */}
        <div className="relative mt-4 overflow-hidden rounded-[16px]"
          style={{ background: "var(--admin-soft,rgba(250,247,242,.09))" }}>
          {previewUrl ? (
            <img ref={imgRef} src={previewUrl} alt="First selected photo preview"
              onLoad={() => sampleBrightness()}
              className="block max-h-[46dvh] w-full object-contain" />
          ) : (
            <div className="flex h-40 items-center justify-center text-sm"
              style={{ color: "var(--admin-muted,rgba(250,247,242,.68))" }}>
              No photo preview — videos carry no logo.
            </div>
          )}
          {apply && previewUrl && (
            logoUrl ? (
              <img src={logoUrl} alt="" aria-hidden="true"
                className="pointer-events-none absolute"
                style={{
                  [position === "right" ? "right" : "left"]: "1.5%",
                  bottom: "3%",
                  width: `${size}%`, opacity: opacity / 100,
                  filter: !customLogoUrl && variant === "black" ? "brightness(0)" : undefined,
                }} />
            ) : (
              <span aria-hidden="true"
                className="pointer-events-none absolute font-bold tracking-wide"
                style={{
                  [position === "right" ? "right" : "left"]: "1.5%",
                  bottom: "3%", opacity: opacity / 100,
                  fontSize: `clamp(10px, ${size * 0.55}vw, 30px)`,
                  color: variant === "black" ? "#171214" : "#faf7f2",
                  textShadow: variant === "black"
                    ? "0 1px 6px rgba(250,247,242,.55)"
                    : "0 1px 6px rgba(10,8,9,.55)",
                }}>DKNOTT</span>
            )
          )}
        </div>
        {stripUrls.length > 1 && (
          <div className="mt-2 flex gap-1.5 overflow-x-auto pb-1" aria-hidden="true">
            {stripUrls.map((u, i) => (
              <img key={i} src={u} alt="" className="h-12 w-16 shrink-0 rounded-[8px] object-cover" />
            ))}
            {photoCount > stripUrls.length && (
              <span className="flex h-12 shrink-0 items-center px-2 text-[12px] font-semibold"
                style={{ color: "var(--admin-muted,rgba(250,247,242,.68))" }}>
                +{photoCount - stripUrls.length} more
              </span>
            )}
          </div>
        )}

        {/* Apply toggle */}
        <div className="mt-4 flex items-center justify-between gap-3">
          <div>
            <p className="text-[15px] font-semibold">Apply watermark</p>
            <p className="text-[12.5px]" style={{ color: "var(--admin-muted,rgba(250,247,242,.68))" }}>
              {apply
                ? "Logo printed on every photo in this batch, as previewed."
                : "No logo will be added to this batch."}
            </p>
          </div>
          <button type="button" role="switch" aria-checked={apply}
            aria-label="Apply watermark"
            onClick={() => setApply((v) => !v)}
            className="relative h-9 w-16 shrink-0 rounded-full transition-colors"
            style={{ background: apply ? "var(--admin-primary-bg,#faf7f2)" : "var(--admin-soft,rgba(250,247,242,.18))" }}>
            <span className="absolute top-1 h-7 w-7 rounded-full transition-all"
              style={{
                left: apply ? "calc(100% - 32px)" : "4px",
                background: apply ? "var(--admin-on-primary,#171214)" : "var(--admin-muted,rgba(250,247,242,.68))",
              }} />
          </button>
        </div>

        <div className={apply ? "" : "pointer-events-none opacity-40"}>
          <div className="mt-4">
            <span className="text-[14px] font-semibold">Position</span>
            <div className="mt-1.5 grid grid-cols-2 gap-2" role="group"
              aria-label="Watermark position">
              {[["left", "Bottom left"], ["right", "Bottom right"]].map(([value, label]) => (
                <button key={value} type="button" disabled={!apply}
                  aria-pressed={position === value}
                  aria-label={`Logo position ${label.toLowerCase()}`}
                  onClick={() => { setPosition(value); sampleBrightness(value); }}
                  className="min-h-[44px] rounded-full border px-3 text-[14px] font-bold disabled:opacity-40"
                  style={position === value
                    ? { background: "var(--admin-primary-bg,#faf7f2)", color: "var(--admin-on-primary,#171214)", borderColor: "transparent" }
                    : { borderColor: "var(--admin-line,rgba(250,247,242,.17))" }}>
                  {label}
                </button>
              ))}
            </div>
          </div>
          <label className="mt-3 block">
            <span className="flex items-center justify-between text-[14px] font-semibold">
              Opacity <span>{opacity}%</span>
            </span>
            <input type="range" min="10" max="100" step="1" value={opacity}
              disabled={!apply} aria-label="Watermark opacity"
              onChange={(e) => setOpacity(Number(e.target.value))}
              className="mt-1 h-11 w-full accent-[#a12b4c]" />
          </label>
          <label className="block">
            <span className="flex items-center justify-between text-[14px] font-semibold">
              Size <span>{size}% of photo width</span>
            </span>
            <input type="range" min="5" max="25" step="0.5" value={size}
              disabled={!apply} aria-label="Watermark size"
              onChange={(e) => setSize(Number(e.target.value))}
              className="mt-1 h-11 w-full accent-[#a12b4c]" />
          </label>
        </div>

        <p className="mt-2 text-[12.5px] leading-relaxed"
          style={{ color: "var(--admin-muted,rgba(250,247,242,.68))" }}>
          Apply ON adds the watermark to every selected photo at this
          position, opacity and size. Apply OFF adds none. You can
          change Logo ON/OFF, position, opacity and size per photo
          later in Album Settings.
        </p>

        <div className="mt-5 flex gap-2.5">
          <button type="button" onClick={onCancel}
            className="min-h-[48px] flex-1 rounded-full border px-4 text-[15px] font-semibold"
            style={{ borderColor: "var(--admin-line,rgba(250,247,242,.17))" }}>
            Cancel
          </button>
          <button type="button"
            onClick={() => onConfirm({ apply, opacity, size, position })}
            className="min-h-[48px] flex-[2] rounded-full px-4 text-[15px] font-bold"
            style={{ background: "var(--admin-primary-bg,#faf7f2)", color: "var(--admin-on-primary,#171214)" }}>
            Start upload
          </button>
        </div>
      </div>
    </div>
  );
}
