import { useEffect, useMemo, useState } from "react";

export function preloadViewerNeighbours(items, index) {
  if (typeof window === "undefined" || !items?.length) return;
  [-1, 1].forEach((d) => {
    const i = (index + d + items.length) % items.length;
    if (i === index) return;
    const it = items[i];
    if (!it || it.media_type === "video") return;
    const src = it.display_webp_url || it.display_url || it.thumb_webp_url || it.thumb_url || it.clean_url;
    if (!src) return;
    const img = new window.Image(); img.decoding = "async"; img.src = src;
  });
}

export default function ViewerImage({ item, zoom = false, onDoubleClick, onError, fallbackSrc = "" }) {
  const candidates = useMemo(() => [...new Set([
    fallbackSrc, item?.display_webp_url, item?.display_url,
    item?.thumb_webp_url, item?.thumb_url, item?.clean_url, item?.url,
  ].filter(Boolean))], [fallbackSrc, item?.display_webp_url,
    item?.display_url, item?.thumb_webp_url, item?.thumb_url,
    item?.clean_url, item?.url]);
  const full = item?.url && candidates[0] !== item.url ? item.url : "";
  const [previewIndex, setPreviewIndex] = useState(0);
  const [previewReady, setPreviewReady] = useState(false);
  const [fullReady, setFullReady] = useState(false);
  const [fullFailed, setFullFailed] = useState(false);
  const [retryNonce, setRetryNonce] = useState(0);
  const preview = candidates[previewIndex] || "";

  useEffect(() => {
    setPreviewIndex(0); setPreviewReady(false); setFullReady(false); setFullFailed(false);
  }, [item?.id, candidates.join("|"), retryNonce]);

  useEffect(() => {
    if (!full) return;
    let live = true;
    const img = new window.Image();
    img.decoding = "async"; img.fetchPriority = "high";
    img.onload = () => { const done = () => live && setFullReady(true); if (img.decode) img.decode().then(done).catch(done); else done(); };
    img.onerror = () => live && setFullFailed(true);
    img.src = full;
    return () => { live = false; };
  }, [item?.id, full, retryNonce]);

  const showFull = fullReady && !fullFailed;
  const failed = !preview && !showFull;
  const hdLoading = !!(full && !showFull && !fullFailed && preview);
  const advancePreview = () => {
    onError && onError();
    setPreviewReady(false);
    setPreviewIndex((i) => i + 1);
  };

  return (
    <div onDoubleClick={onDoubleClick} role="img" aria-label={item?.filename || ""}
      className={`flex h-full w-full select-none flex-col ${zoom ? "cursor-zoom-out" : "cursor-zoom-in"}`}
      style={zoom ? { transform: "scale(2)", transformOrigin: "center" } : undefined}>
      <div className="relative min-h-0 w-full flex-1">
        {preview && <img key={`${preview}-${retryNonce}`} src={preview} alt="" draggable={false} decoding="async" fetchPriority="high"
          onLoad={() => setPreviewReady(true)} onError={advancePreview}
          className="absolute inset-0 h-full w-full rounded-[12px] object-contain"
          style={{ opacity: showFull ? 0 : 1, transition: "opacity 180ms ease" }} />}
        {showFull && <img src={full} alt={item?.filename || ""} draggable={false}
          decoding="async" fetchPriority="high"
          className="absolute inset-0 h-full w-full rounded-[12px] object-contain" />}
        {preview && !previewReady && !showFull && (
          <div className="absolute inset-0 flex items-center justify-center text-sm text-[rgba(250,247,242,0.85)]" role="status">Loading photo…</div>
        )}
        {failed && (
          <div className="absolute inset-0 flex flex-col items-center justify-center gap-3 px-6 text-center text-[rgba(250,247,242,0.9)]" role="alert">
            <p className="text-sm font-semibold">Photo could not load.</p>
            <button type="button" onClick={(e) => { e.stopPropagation(); setRetryNonce((n) => n + 1); }}
              className="min-h-[44px] rounded-full bg-[#faf7f2] px-5 text-sm font-bold text-[#171214]">Retry photo</button>
          </div>
        )}
      </div>
      <div aria-live="polite" className="pointer-events-none flex h-10 w-full shrink-0 items-center justify-end px-1 pt-2">
        {hdLoading && !zoom && (
          <span className="inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-[11px] font-semibold leading-none tracking-wide"
            style={{ backgroundColor: "rgba(23,18,20,0.88)", borderColor: "rgba(250,247,242,0.28)", color: "#FAF7F2" }}>
            <span aria-hidden="true" className="h-1.5 w-1.5 animate-pulse rounded-full" style={{ backgroundColor: "#E8B4C4" }} />
            HD loading…
          </span>)}
        {fullFailed && preview && !zoom && <span className="text-[11px] font-semibold text-[rgba(250,247,242,0.75)]">Preview shown · HD unavailable</span>}
      </div>
    </div>
  );
}
