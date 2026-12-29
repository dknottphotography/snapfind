import { useEffect, useRef } from "react";
import { IconShield } from "./icons";

// Photographer-decides duplicate warning. Exact = same file bytes;
// similar = resized/recompressed-looking image (perceptual hash).
// dialog: { matches, exact, similar, onDecision }
export default function DuplicateWarningDialog({ dialog }) {
  const skipRef = useRef(null);
  const uploadRef = useRef(null);
  const cancelRef = useRef(null);
  useEffect(() => {
    if (!dialog) return undefined;
    const restore = document.activeElement;
    skipRef.current?.focus();
    const onKey = (e) => {
      if (e.key === "Escape") dialog.onDecision("cancel");
      if (e.key === "Tab") {
        const els = [skipRef.current, uploadRef.current, cancelRef.current]
          .filter(Boolean);
        const i = els.indexOf(document.activeElement);
        e.preventDefault();
        els[(i + (e.shiftKey ? -1 : 1) + els.length) % els.length]?.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
      restore?.focus?.();
    };
  }, [dialog]);
  if (!dialog) return null;
  const matches = dialog.matches || [];
  const exact = dialog.exact?.length || 0;
  const similar = dialog.similar?.length || 0;
  return (
    <div
      className="fixed inset-0 z-[10001] flex items-end justify-center bg-[rgba(23,18,20,0.72)] p-3 sm:items-center sm:p-4"
      role="alertdialog"
      aria-modal="true"
      aria-label="Duplicate photos found"
    >
      <div className="max-h-[92dvh] w-full max-w-xl overflow-y-auto rounded-[28px] bg-ivory p-5 shadow-float sm:p-7">
        <p className="mx-auto flex h-14 w-14 items-center justify-center rounded-full bg-wine-soft text-wine">
          <IconShield size={24} />
        </p>
        <p className="mt-4 text-center font-serif text-[26px] leading-tight text-ink">
          Duplicate photos found
        </p>
        <p className="mt-2 text-center text-sm leading-relaxed text-warmgrey">
          {exact ? `${exact} exact duplicate${exact === 1 ? "" : "s"}` : ""}
          {exact && similar ? " and " : ""}
          {similar ? `${similar} similar photo${similar === 1 ? "" : "s"}` : ""}
          {" "}found. Nothing has uploaded yet. Choose what to do — existing
          photos will not be deleted.
        </p>
        <div className="mt-5 space-y-2">
          {matches.slice(0, 50).map((m, i) => (
            <div
              key={`${m.client_index}-${i}`}
              className="rounded-2xl border border-hairline bg-white px-4 py-3 text-left"
            >
              <p className="break-words text-sm font-semibold text-ink">
                {m.filename}
                <span className="ml-2 rounded-full bg-wine-soft px-2 py-0.5 text-[11px] font-bold uppercase tracking-wide text-wine">
                  {m.type === "exact" ? "Exact duplicate" : "Similar photo"}
                </span>
              </p>
              <p className="mt-1 break-words text-[13px] leading-relaxed text-warmgrey">
                Matches {m.existing_filename || "an existing photo"}
                {m.existing_folder ? ` in ${m.existing_folder}` : ""}
                {m.source === "batch" ? " in this selection" : " already uploaded"}.
              </p>
            </div>
          ))}
          {matches.length > 50 && (
            <p className="text-center text-[13px] font-medium text-warmgrey">
              And {matches.length - 50} more flagged file(s).
            </p>
          )}
        </div>
        <div className="mt-6 grid gap-2.5 sm:grid-cols-3">
          <button
            type="button"
            ref={skipRef}
            onClick={() => dialog.onDecision("skip")}
            className="inline-flex min-h-[52px] items-center justify-center rounded-full bg-wine px-4 text-sm font-semibold text-white transition hover:bg-wine-deep"
          >
            Skip duplicates
          </button>
          <button
            type="button"
            ref={uploadRef}
            onClick={() => dialog.onDecision("upload")}
            className="inline-flex min-h-[52px] items-center justify-center rounded-full border border-hairline bg-white px-4 text-sm font-semibold text-ink transition hover:border-[#CFC2B2]"
          >
            Upload anyway
          </button>
          <button
            type="button"
            ref={cancelRef}
            onClick={() => dialog.onDecision("cancel")}
            className="inline-flex min-h-[52px] items-center justify-center rounded-full border border-hairline bg-white px-4 text-sm font-semibold text-ink transition hover:border-[#CFC2B2]"
          >
            Cancel
          </button>
        </div>
        <p className="mt-3 text-center text-[12px] leading-relaxed text-warmgrey">
          Skip uploads only the unflagged files. Upload anyway keeps every
          selected file.
        </p>
      </div>
    </div>
  );
}
