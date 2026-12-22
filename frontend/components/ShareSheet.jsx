import { useEffect, useState } from "react";

// Share sheet: WhatsApp, copy link, QR download, native share API.
// Props: open, onClose, title, url, text (full share message incl.
// PIN/contact when admin), qrUrl (optional).
export default function ShareSheet({ open, onClose, title, url, text, qrUrl }) {
  const [copied, setCopied] = useState(false);
  const [note, setNote] = useState("");
  useEffect(() => {
    if (!open) return;
    setCopied(false); setNote("");
    const onKey = (e) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);
  if (!open) return null;

  const message = text || `${title}: ${url}`;
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(url);
      setCopied(true);
    } catch {
      setNote("Copy failed — long-press the link to copy it.");
    }
  };
  const nativeShare = async () => {
    if (navigator.share) {
      try { await navigator.share({ title, text: message, url }); }
      catch { /* user cancelled */ }
    } else {
      copy();
      setNote("Native share not available here — link copied.");
    }
  };
  const row =
    "flex min-h-[52px] w-full items-center gap-3 rounded-[14px] border border-hairline bg-white px-4 py-3 text-left text-sm font-semibold text-ink transition hover:border-[#CFC2B2]";

  return (
    <div className="fixed inset-0 z-[70] flex items-end justify-center bg-[rgba(23,18,20,0.62)] p-3 sm:items-center"
      role="dialog" aria-modal="true" aria-label={`Share ${title}`}
      onClick={onClose}>
      <div className="w-full max-w-[420px] rounded-[24px] bg-ivory p-6 shadow-float"
        onClick={(e) => e.stopPropagation()}>
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <p className="eyebrow">Share</p>
            <h2 className="mt-1 truncate font-serif text-[24px] leading-tight text-ink">{title}</h2>
          </div>
          <button type="button" onClick={onClose} aria-label="Close share"
            className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full bg-white text-2xl leading-none text-ink">×</button>
        </div>
        <p className="mt-3 break-all rounded-[12px] bg-white px-3.5 py-2.5 text-[13px] text-warmgrey">{url}</p>
        <div className="mt-4 space-y-2">
          <a className={row} target="_blank" rel="noreferrer"
            href={`https://wa.me/?text=${encodeURIComponent(message)}`}>
            <span aria-hidden="true">💬</span> WhatsApp
          </a>
          <button type="button" className={row} onClick={copy}>
            <span aria-hidden="true">🔗</span> {copied ? "Link copied ✓" : "Copy link"}
          </button>
          {qrUrl && (
            <>
              <img src={qrUrl} alt={`QR code for ${title}`}
                className="mx-auto h-44 w-44 rounded-[16px] border border-hairline bg-white p-2" />
              <a className={row} href={qrUrl} download>
                <span aria-hidden="true">▦</span> Download QR code
              </a>
            </>
          )}
          <button type="button" className={row} onClick={nativeShare}>
            <span aria-hidden="true">↗</span> More options…
          </button>
        </div>
        {note && <p className="mt-3 text-[13px] text-wine">{note}</p>}
      </div>
    </div>
  );
}
