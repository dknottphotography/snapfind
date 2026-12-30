import { useEffect, useRef, useState } from "react";
import { IconShield } from "./icons";

function formatBytes(value) {
  const bytes = Number(value || 0);
  if (!bytes) return "";
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function formatDate(value) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleDateString("en-IN", {
    day: "numeric",
    month: "short",
    year: "numeric",
  });
}

function MediaCard({
  media,
  suggestedKeep,
  failed,
  onError,
  onEnlarge,
  onDelete,
  busy,
  large = false,
}) {
  const isVideo = media.media_type === "video";
  const showImage = Boolean(media.preview_url && !failed);
  const meta = [
    media.folder ? `Album: ${media.folder}` : "",
    formatDate(media.created_at),
    formatBytes(media.size_bytes),
    media.width && media.height ? `${media.width}×${media.height}` : "",
  ].filter(Boolean).join(" · ");
  return (
    <figure className="min-w-0 rounded-2xl border border-hairline bg-ivory p-2.5">
      <button
        type="button"
        onClick={large ? undefined : onEnlarge}
        disabled={!showImage || large}
        aria-label={
          showImage
            ? `Enlarge ${media.filename || "photo"}`
            : `${media.filename || "Photo"} preview unavailable`
        }
        className={`relative block w-full overflow-hidden rounded-xl border border-hairline bg-[#EFE9E1] text-left ${
          large ? "aspect-[3/4] sm:aspect-[4/3]" : "aspect-[4/3]"
        } ${showImage && !large ? "cursor-zoom-in" : "cursor-default"}`}
      >
        {showImage ? (
          // Short-lived admin preview URL; object-contain keeps the
          // whole image visible for visual duplicate comparison.
          // eslint-disable-next-line @next/next/no-img-element
          <img
            src={media.preview_url}
            alt={media.filename || "Duplicate photo"}
            loading="lazy" decoding="async"
            onError={onError}
            className="h-full w-full object-contain"
          />
        ) : (
          <span className="flex h-full w-full flex-col items-center justify-center gap-1 px-3 text-center">
            <span className="text-[12px] font-bold text-warmgrey">
              Preview unavailable
            </span>
            <span className="max-w-full break-words text-[11px] text-warmgrey">
              {media.filename || "Photo"}
            </span>
          </span>
        )}
        {showImage && !large ? (
          <span className="absolute bottom-2 right-2 rounded-full bg-[rgba(23,18,20,0.72)] px-2 py-1 text-[10px] font-bold uppercase tracking-wide text-white">
            Tap to enlarge
          </span>
        ) : null}
      </button>
      <div className="mt-2 flex flex-wrap items-center gap-1.5">
        <span
          className={`rounded-full px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide ${
            suggestedKeep
              ? "bg-sage text-ink"
              : "bg-wine-soft text-wine"
          }`}
        >
          {suggestedKeep ? "Keep" : "Duplicate copy"}
        </span>
        {isVideo ? (
          <span className="rounded-full bg-white px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide text-warmgrey">
            Video
          </span>
        ) : null}
      </div>
      <p
        title={media.filename || ""}
        className="mt-1.5 break-words text-[12px] font-semibold leading-snug text-ink [display:-webkit-box] [-webkit-box-orient:vertical] [-webkit-line-clamp:2] overflow-hidden"
      >
        {media.filename || "Photo"}
      </p>
      {meta ? (
        <p className="mt-0.5 break-words text-[11px] leading-snug text-warmgrey">
          {meta}
        </p>
      ) : null}
      {!large ? (
        <button
          type="button"
          disabled={busy}
          onClick={onDelete}
          className="mt-2.5 inline-flex min-h-[44px] w-full items-center justify-center rounded-full border border-[#E5B4B4] bg-white px-3 text-[12px] font-bold text-[#B32626] transition hover:bg-[#FDF0F0] disabled:opacity-50"
        >
          Delete this copy
        </button>
      ) : null}
    </figure>
  );
}

// Post-upload duplicate report. Uploads finish first; this dialog
// only reports groups afterwards. Nothing is auto-deleted: admin
// chooses Keep both or deletes one chosen copy with confirmation.
export default function DuplicateReportDialog({
  open,
  report,
  loading = false,
  error = "",
  busyKey = "",
  onClose,
  onRefresh,
  onKeepBoth,
  onDeleteCopy,
}) {
  const dialogRef = useRef(null);
  const closeRef = useRef(null);
  const [enlarged, setEnlarged] = useState(null); // {group, media}
  const [confirmDelete, setConfirmDelete] = useState(null);
  const [failedUrls, setFailedUrls] = useState(() => new Set());
  const stateRef = useRef({ enlarged: null, confirmDelete: null });
  stateRef.current = { enlarged, confirmDelete };

  useEffect(() => {
    if (!open) return undefined;
    setEnlarged(null);
    setConfirmDelete(null);
    setFailedUrls(new Set());
    const restore = document.activeElement;
    closeRef.current?.focus();
    const onKey = (e) => {
      if (e.key === "Escape") {
        e.preventDefault();
        if (stateRef.current.confirmDelete) setConfirmDelete(null);
        else if (stateRef.current.enlarged) setEnlarged(null);
        else onClose?.();
      }
      if (e.key === "Tab") {
        const els = [
          ...(dialogRef.current?.querySelectorAll(
            "button:not([disabled])",
          ) || []),
        ];
        if (!els.length) return;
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
  }, [open, onClose]);

  if (!open) return null;
  const groups = report?.groups || [];
  const exact = report?.exact_group_count || 0;
  const similar = report?.similar_group_count || 0;
  const checking = report && !report.complete;

  const markFailed = (url) => {
    if (!url) return;
    setFailedUrls((prev) => {
      if (prev.has(url)) return prev;
      const next = new Set(prev);
      next.add(url);
      return next;
    });
  };

  return (
    <div
      className="admin-portal fixed inset-0 z-[10001] flex items-end justify-center bg-[rgba(23,18,20,0.72)] p-2 sm:items-center sm:p-4"
      role="dialog"
      aria-modal="true"
      aria-label="Duplicate report"
    >
      <div
        ref={dialogRef}
        className="flex max-h-[94dvh] w-full max-w-4xl flex-col overflow-hidden rounded-[28px] bg-ivory shadow-float"
      >
        <div className="overflow-y-auto px-4 pb-4 pt-5 sm:px-7 sm:pt-7">
          <p className="mx-auto flex h-12 w-12 items-center justify-center rounded-full bg-wine-soft text-wine">
            <IconShield size={22} />
          </p>
          <p className="mt-3 text-center font-serif text-[28px] leading-tight text-ink">
            Duplicate report
          </p>
          <p className="mx-auto mt-2 max-w-2xl text-center text-sm leading-relaxed text-warmgrey">
            Uploads are already saved. Review each group side-by-side,
            then keep both or delete one copy. Nothing is deleted
            automatically.
          </p>
          <p className="mt-3 text-center text-sm font-bold text-ink">
            Duplicates found: {exact} exact group{exact === 1 ? "" : "s"},{" "}
            {similar} similar
          </p>
          {checking ? (
            <p className="mx-auto mt-2 max-w-xl rounded-2xl bg-peach px-4 py-2.5 text-center text-[13px] font-medium text-wine">
              Checking duplicates in background: {report.checked}/
              {report.total} photos checked
              {report.missing_hash_count
                ? ` · ${report.missing_hash_count} still to check`
                : ""}
              . This report will update.
            </p>
          ) : null}
          {error ? (
            <p className="mx-auto mt-3 max-w-xl rounded-2xl border border-[#E5B4B4] bg-[#FDF0F0] px-4 py-2.5 text-center text-sm font-medium text-[#B32626]">
              {error}
            </p>
          ) : null}

          {confirmDelete ? (
            <div className="mx-auto mt-5 max-w-xl rounded-3xl border border-[#E5B4B4] bg-white p-5 text-center">
              <p className="font-serif text-[22px] text-ink">
                Delete this copy?
              </p>
              <p className="mt-2 break-words text-sm leading-relaxed text-warmgrey">
                “{confirmDelete.media.filename}” will be permanently
                removed. The other photo(s) in this group will stay.
              </p>
              <div className="mt-4 grid gap-2.5 sm:grid-cols-2">
                <button
                  type="button"
                  disabled={Boolean(busyKey)}
                  onClick={() => setConfirmDelete(null)}
                  className="inline-flex min-h-[52px] items-center justify-center rounded-full border border-hairline bg-white px-4 text-sm font-semibold text-ink disabled:opacity-50"
                >
                  Cancel
                </button>
                <button
                  type="button"
                  disabled={Boolean(busyKey)}
                  onClick={async () => {
                    await onDeleteCopy?.(
                      confirmDelete.group,
                      confirmDelete.media,
                    );
                    setConfirmDelete(null);
                  }}
                  className="inline-flex min-h-[52px] items-center justify-center rounded-full bg-[#B32626] px-4 text-sm font-semibold text-white disabled:opacity-50"
                >
                  {busyKey ? "Deleting…" : "Delete copy"}
                </button>
              </div>
            </div>
          ) : enlarged ? (
            <div className="mt-5">
              <button
                type="button"
                onClick={() => setEnlarged(null)}
                className="mb-3 inline-flex min-h-[44px] items-center rounded-full border border-hairline bg-white px-4 text-sm font-semibold text-ink"
              >
                ← Back to report
              </button>
              <div className="grid grid-cols-2 gap-2 sm:gap-4">
                {enlarged.group.media.map((media) => (
                  <MediaCard
                    key={media.id}
                    media={media}
                    large
                    suggestedKeep={
                      media.id === enlarged.group.suggested_keep_id
                    }
                    failed={failedUrls.has(media.preview_url)}
                    onError={() => markFailed(media.preview_url)}
                    busy={Boolean(busyKey)}
                  />
                ))}
              </div>
            </div>
          ) : loading && !report ? (
            <p className="mt-8 text-center text-sm font-medium text-warmgrey">
              Loading duplicate report…
            </p>
          ) : groups.length ? (
            <div className="mt-5 space-y-4">
              {groups.map((group) => (
                <section
                  key={group.signature}
                  className="rounded-3xl border border-hairline bg-white p-3 sm:p-4"
                >
                  <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="rounded-full bg-wine-soft px-2.5 py-1 text-[11px] font-bold uppercase tracking-wide text-wine">
                        {group.type === "exact"
                          ? "Exact duplicate"
                          : "Similar photos"}
                      </span>
                      <span className="text-[12px] font-medium text-warmgrey">
                        {group.count} photos · compare side-by-side
                      </span>
                    </div>
                    <button
                      type="button"
                      disabled={Boolean(busyKey)}
                      onClick={() => onKeepBoth?.(group)}
                      className="inline-flex min-h-[44px] items-center rounded-full border border-hairline bg-ivory px-4 text-[12px] font-bold text-ink disabled:opacity-50"
                    >
                      {busyKey === `keep:${group.signature}`
                        ? "Saving…"
                        : "Keep both"}
                    </button>
                  </div>
                  <div className={`grid grid-cols-2 gap-2 sm:gap-3 ${group.count > 2 ? "lg:grid-cols-3" : ""}`}>
                    {group.media.map((media) => (
                      <MediaCard
                        key={media.id}
                        media={media}
                        suggestedKeep={media.id === group.suggested_keep_id}
                        failed={failedUrls.has(media.preview_url)}
                        onError={() => markFailed(media.preview_url)}
                        onEnlarge={() => setEnlarged({ group, media })}
                        onDelete={() =>
                          setConfirmDelete({ group, media })
                        }
                        busy={Boolean(busyKey)}
                      />
                    ))}
                  </div>
                </section>
              ))}
              {report?.has_more ? (
                <p className="text-center text-[13px] font-medium text-warmgrey">
                  Showing first {groups.length} groups. Resolve these and
                  refresh to see more.
                </p>
              ) : null}
            </div>
          ) : (
            <p className="mx-auto mt-8 max-w-md rounded-3xl border border-hairline bg-white px-5 py-6 text-center text-sm font-medium text-warmgrey">
              {checking
                ? "No duplicates found yet. Checking is still running in the background."
                : "No duplicates found in this gallery/event."}
            </p>
          )}
        </div>

        <div className="sticky bottom-0 border-t border-hairline bg-ivory px-4 py-3 sm:px-7 sm:py-4">
          <div className="grid gap-2.5 sm:grid-cols-2">
            <button
              type="button"
              disabled={loading || Boolean(busyKey)}
              onClick={onRefresh}
              className="inline-flex min-h-[52px] items-center justify-center rounded-full border border-hairline bg-white px-4 text-sm font-semibold text-ink disabled:opacity-50"
            >
              {loading ? "Refreshing…" : "Refresh report"}
            </button>
            <button
              type="button"
              ref={closeRef}
              onClick={onClose}
              className="inline-flex min-h-[52px] items-center justify-center rounded-full bg-wine px-4 text-sm font-semibold text-white transition hover:bg-wine-deep"
            >
              Close
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
