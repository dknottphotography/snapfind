import { useEffect, useRef } from "react";
import { IconTrash, IconShield } from "./icons";

// In-page wine/ivory confirmation replacing native window.confirm
// (which browsers can auto-cancel, making buttons look dead).
// dialog: { title, body, confirmLabel, danger, busy, error, onConfirm }
export default function ConfirmDialog({ dialog, onClose }) {
  const confirmRef = useRef(null);
  const cancelRef = useRef(null);
  const restoreRef = useRef(null);
  const danger = dialog?.danger !== false;
  useEffect(() => {
    if (!dialog) return;
    restoreRef.current = document.activeElement;
    // Destructive dialogs start on Cancel so Enter/Space can't delete
    // by reflex; safe dialogs start on the confirm action.
    (danger ? cancelRef.current : confirmRef.current)?.focus();
    return () => restoreRef.current?.focus?.();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [!!dialog]);
  useEffect(() => {
    if (!dialog) return;
    const onKey = (e) => {
      if (e.key === "Escape" && !dialog.busy) onClose();
      if (e.key === "Tab") {
        const els = [cancelRef.current, confirmRef.current].filter(Boolean);
        if (!els.length) return;
        const i = els.indexOf(document.activeElement);
        e.preventDefault();
        els[(i + (e.shiftKey ? -1 : 1) + els.length) % els.length]?.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [dialog, onClose]);
  if (!dialog) return null;
  return (
    <div
      className="admin-portal fixed inset-0 z-[10000] flex items-center justify-center bg-[rgba(23,18,20,0.72)] p-4"
      role="alertdialog"
      aria-modal="true"
      aria-label={dialog.title}
      onClick={() => !dialog.busy && onClose()}
    >
      <div
        className="w-full max-w-md rounded-[28px] bg-ivory p-7 text-center shadow-float"
        onClick={(e) => e.stopPropagation()}
      >
        <p
          className={`mx-auto flex h-14 w-14 items-center justify-center rounded-full ${
            danger ? "bg-[#FDF1F1] text-[#B32626]" : "bg-wine-soft text-wine"
          }`}
        >
          {danger ? <IconTrash size={24} /> : <IconShield size={24} />}
        </p>
        <p className="mt-4 font-serif text-[24px] leading-tight text-ink">{dialog.title}</p>
        {dialog.body && (
          <p className="mt-2 break-words text-sm leading-relaxed text-warmgrey">{dialog.body}</p>
        )}
        {dialog.error && <p className="mt-3 text-[13px] font-medium text-[#B32626]">{dialog.error}</p>}
        <div className="mt-6 flex justify-center gap-2.5">
          <button
            type="button"
            ref={cancelRef}
            disabled={dialog.busy}
            onClick={onClose}
            className="inline-flex min-h-[48px] items-center justify-center rounded-full border border-hairline bg-white px-6 text-sm font-semibold text-ink transition hover:border-[#CFC2B2] disabled:opacity-50"
          >
            Cancel
          </button>
          <button
            type="button"
            ref={confirmRef}
            disabled={dialog.busy}
            onClick={dialog.onConfirm}
            className={`inline-flex min-h-[48px] items-center justify-center rounded-full px-6 text-sm font-semibold text-white transition disabled:opacity-50 ${
              danger ? "bg-[#B3261E] hover:bg-[#9A1F18]" : "bg-wine hover:bg-wine-deep"
            }`}
          >
            {dialog.busy ? "Working…" : dialog.confirmLabel || "Confirm"}
          </button>
        </div>
      </div>
    </div>
  );
}
