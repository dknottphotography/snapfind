import { Children, useEffect, useLayoutEffect, useState } from "react";

// Dense masonry without CSS multi-column balancing.
//
// CSS `columns-*` + `break-inside-avoid` balances column heights, so a
// tall portrait tile that cannot split gets pushed to the next column
// and leaves a big empty void under the shorter columns (the gap seen
// after the first row of album images). Instead, tiles are distributed
// across real flex columns — each new tile goes to the currently
// shortest column (estimated heights), then stacks with only the
// normal gap. No internal empty space; order reads across the top row.

const useIsoLayoutEffect =
  typeof window !== "undefined" ? useLayoutEffect : useEffect;

function columnsForWidth(breakpoints, width) {
  for (const [minWidth, cols] of breakpoints) {
    if (width >= minWidth) return cols;
  }
  return breakpoints[breakpoints.length - 1][1];
}

// breakpoints: [[minWidth, columnCount], ...] widest first, ending [0, n].
// heights: optional estimated height/width ratio per child, same order.
export default function MasonryGrid({
  children,
  breakpoints = [[1536, 7], [1280, 6], [1024, 5], [640, 4], [0, 3]],
  heights,
  className = "",
  ...rest
}) {
  const fallback = breakpoints[breakpoints.length - 1][1];
  const [cols, setCols] = useState(fallback);

  useIsoLayoutEffect(() => {
    const update = () => setCols(columnsForWidth(breakpoints, window.innerWidth));
    update();
    window.addEventListener("resize", update);
    return () => window.removeEventListener("resize", update);
    // breakpoints is a stable literal at every call site
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const items = Children.toArray(children);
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
    <div className={`flex items-start gap-2 sm:gap-2.5 ${className}`} {...rest}>
      {columns.map((column, c) => (
        <div key={c} className="flex min-w-0 flex-1 flex-col gap-2 sm:gap-2.5">
          {column}
        </div>
      ))}
    </div>
  );
}
