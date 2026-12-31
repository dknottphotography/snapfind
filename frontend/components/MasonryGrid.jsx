import {
  Children,
  cloneElement,
  isValidElement,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";

// Dense masonry without CSS multi-column balancing.
//
// CSS `columns-*` + `break-inside-avoid` balances column heights, so a
// tall portrait tile that cannot split gets pushed to the next column
// and leaves a big empty void under the shorter columns (the gap seen
// after the first row of album images). Instead, tiles are distributed
// across real flex columns — each new tile goes to the currently
// shortest column (estimated heights), then stacks with only the
// normal gap. No internal empty space; order reads across the top row.
//
// Opening an album/gallery plays a diffusion reveal: tiles fade in
// from a soft blur, slightly scaled up, staggered across the grid
// (`.animate-diffuse` in globals.css; disabled for reduced motion).
// Each tile animates once per `animateKey` — pass a key that changes
// when the album/gallery changes so switching albums replays it,
// while background refreshes (admin polls every few seconds) and
// search filtering never replay tiles that are already on screen.
// Tiles that arrive later (uploads, "show more") diffuse in as a
// fresh small batch.

// Real height/width ratio for masonry distribution. Backend width/
// height (new uploads/reprocess) wins; legacy photos learn their
// natural ratio on <img> load, then columns rebalance. Assuming 1
// for every photo left big empty columns (26 Dec 2026 screenshot).
export function mediaHeightRatio(item, learned) {
  if (!item) return 1.25;
  if (item.media_type === "video") return 0.75;
  const w = Number(item.width) || 0;
  const h = Number(item.height) || 0;
  if (w > 0 && h > 0) return Math.min(3.2, Math.max(0.32, h / w));
  const r = Number(item.aspect_ratio) || learned?.[item.id];
  if (r > 0) return Math.min(3.2, Math.max(0.32, r));
  return 1.25; // wedding galleries are mostly portrait
}

export function useLearnedRatios() {
  const [ratios, setRatios] = useState({});
  const pendingRef = useRef({});
  const timerRef = useRef(null);
  const learn = (item, event) => {
    const img = event?.currentTarget;
    if (!item?.id || !img?.naturalWidth || !img?.naturalHeight) return;
    // Backend dimensions already give the ratio — learning it again
    // only triggers a pointless re-render/rebalance per tile.
    if (Number(item.width) > 0 && Number(item.height) > 0) return;
    pendingRef.current[item.id] = img.naturalHeight / img.naturalWidth;
    // Batch: one state update per 400ms, not one full-grid
    // re-render/rebalance per image load (upload lag, 28 Dec 2026).
    if (timerRef.current) return;
    timerRef.current = setTimeout(() => {
      timerRef.current = null;
      const pending = pendingRef.current;
      pendingRef.current = {};
      setRatios((prev) => {
        let changed = false;
        const next = { ...prev };
        for (const [id, ratio] of Object.entries(pending)) {
          if (Math.abs((prev[id] || 0) - ratio) >= 0.01) { next[id] = ratio; changed = true; }
        }
        return changed ? next : prev;
      });
    }, 400);
  };
  return [ratios, learn];
}

const useIsoLayoutEffect =
  typeof window !== "undefined" ? useLayoutEffect : useEffect;

function columnsForWidth(breakpoints, width) {
  for (const [minWidth, cols] of breakpoints) {
    if (width >= minWidth) return cols;
  }
  return breakpoints[breakpoints.length - 1][1];
}

const STAGGER_MS = 55;
const STAGGER_CAP = 24; // last tiles start by ~1.32s, never a long wait
const BATCH_GAP_MS = 900; // arrivals after this gap start a new batch

// breakpoints: [[minWidth, columnCount], ...] widest first, ending [0, n].
// heights: optional estimated height/width ratio per child, same order.
// animateKey: change it when the album/gallery changes to replay the
// diffusion reveal; omit it to animate only on first mount.
export default function MasonryGrid({
  children,
  breakpoints = [[1536, 7], [1280, 6], [1024, 5], [640, 4], [0, 3]],
  heights,
  animate = true,
  animateKey = "",
  className = "",
  ...rest
}) {
  const fallback = breakpoints[breakpoints.length - 1][1];
  const [cols, setCols] = useState(fallback);

  useIsoLayoutEffect(() => {
    let raf = 0;
    const update = () => {
      cancelAnimationFrame(raf);
      raf = requestAnimationFrame(() =>
        setCols((prev) => {
          const next = columnsForWidth(breakpoints, window.innerWidth);
          return next === prev ? prev : next;
        }));
    };
    update();
    window.addEventListener("resize", update);
    return () => { cancelAnimationFrame(raf); window.removeEventListener("resize", update); };
    // breakpoints is a stable literal at every call site
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Diffusion assignments: child key -> animation-delay (ms) for the
  // current animateKey. Kept in a ref and never removed mid-flight, so
  // re-renders (polls, resize, StrictMode double render) reuse the
  // same delay instead of restarting or cancelling the animation.
  const diffuseRef = useRef({
    key: null, delays: new Map(), done: new Set(), batch: 0, lastAt: 0,
  });
  const diffuse = diffuseRef.current;
  if (diffuse.key !== animateKey) {
    diffuse.key = animateKey;
    diffuse.delays = new Map();
    diffuse.done = new Set();
    diffuse.batch = 0;
    diffuse.lastAt = 0;
  }
  const now = Date.now();
  if (now - diffuse.lastAt > BATCH_GAP_MS) diffuse.batch = 0;

  const items = Children.toArray(children).map((item) => {
    if (!isValidElement(item)) return item;
    // No diffusion blur while uploading: animating 60 tiles with a
    // 34px blur saturates the GPU and makes upload feel stuck.
    // Mark done so it does not replay when the upload finishes.
    if (!animate) { diffuse.done.add(item.key); return item; }
    let delay = diffuse.delays.get(item.key);
    if (delay === undefined) {
      delay = Math.min(diffuse.batch, STAGGER_CAP) * STAGGER_MS;
      diffuse.batch += 1;
      diffuse.lastAt = now;
      diffuse.delays.set(item.key, delay);
    }
    if (diffuse.done.has(item.key)) return item;
    return cloneElement(item, {
      // Remount on animateKey change: onAnimationEnd strips the class
      // from the DOM node, and React will not reapply an unchanged
      // className — without a fresh key, switching albums in admin
      // (same tile ids, grid stays mounted) never replays the reveal.
      key: `${animateKey}::${item.key}`,
      className: `${item.props.className || ""} animate-diffuse`.trim(),
      style: { ...item.props.style, animationDelay: `${delay}ms` },
      "data-diffuse-key": item.key,
    });
  });

  const columns = Array.from({ length: cols }, () => []);
  const columnHeights = new Array(cols).fill(0);
  items.forEach((item, i) => {
    let target = 0;
    for (let c = 1; c < cols; c += 1) {
      if (columnHeights[c] < columnHeights[target]) target = c;
    }
    columns[target].push(item);
    columnHeights[target] += heights?.[i] ?? 1;
  });

  return (
    <div
      className={`flex items-start gap-2 sm:gap-2.5 ${className}`}
      {...rest}
      onAnimationEnd={(e) => {
        // Retire the class once a tile has diffused in, so later
        // re-renders / column reshuffles on resize never replay it.
        if (e.animationName === "moments-diffuse") {
          const k = e.target?.dataset?.diffuseKey;
          if (k) diffuse.done.add(k);
          e.target?.classList?.remove("animate-diffuse");
        }
        rest.onAnimationEnd?.(e);
      }}
    >
      {columns.map((column, c) => (
        <div key={c} className="flex min-w-0 flex-1 flex-col gap-2 sm:gap-2.5">
          {column}
        </div>
      ))}
    </div>
  );
}
