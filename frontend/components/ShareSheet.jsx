import { useEffect, useState } from "react";
import { IconShare, IconLink, IconQr, IconX, IconCheck } from "./icons";

// Share sheet: WhatsApp, copy link, QR download, native share API.
// Props: open, onClose, title, url, text (full share message incl.
// PIN/contact when admin), qrUrl (optional).
export default function ShareSheet({ open, onClose, title, url, text, qrUrl }) {
  const [copied, setCopied] = useState(false);
  const [note, setNote] = useState("");
  const [qrFailed, setQrFailed] = useState(false);
  useEffect(() => {
    if (!open) return;
    setCopied(false); setNote(""); setQrFailed(false);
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
    "flex min-h-[56px] w-full items-center gap-3.5 rounded-[18px] border border-hairline bg-white px-4 py-3 text-left transition hover:border-[#CFC2B2] hover:shadow-soft";
  const iconBubble = "flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-wine-soft text-wine";

  return (
    <div className="fixed inset-0 z-[70] flex items-end justify-center bg-[rgba(23,18,20,0.62)] p-3 sm:items-center"
      role="dialog" aria-modal="true" aria-label={`Share ${title}`}
      onClick={onClose}>
      <div className="max-h-[92vh] w-full max-w-[440px] overflow-y-auto rounded-[28px] bg-ivory p-6 shadow-float sm:p-7"
        onClick={(e) => e.stopPropagation()}>
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <p className="eyebrow">Share</p>
            <h2 className="mt-1 truncate font-serif text-[26px] leading-tight text-ink">{title}</h2>
            <p className="mt-1 text-[13px] text-warmgrey">Send the link, or print the QR for the venue.</p>
          </div>
          <button type="button" onClick={onClose} aria-label="Close share"
            className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full bg-white text-ink shadow-soft"><IconX size={18} /></button>
        </div>
        <p className="mt-4 flex items-center gap-2 break-all rounded-[14px] border border-hairline bg-white px-3.5 py-3 text-[13px] text-warmgrey"><IconLink size={15} className="shrink-0 text-wine" />{url}</p>
        <div className="mt-4 space-y-2">
          <a className={row} target="_blank" rel="noreferrer"
            href={`https://wa.me/?text=${encodeURIComponent(message)}`}>
            <span className={iconBubble}><IconShare size={18} /></span>
            <span><span className="block text-sm font-bold text-ink">WhatsApp</span>
            <span className="block text-[12.5px] text-warmgrey">Link + PIN + contact, ready to send</span></span>
          </a>
          <button type="button" className={row} onClick={copy}>
            <span className={iconBubble}>{copied ? <IconCheck size={18} /> : <IconLink size={18} />}</span>
            <span><span className="block text-sm font-bold text-ink">{copied ? "Link copied" : "Copy link"}</span>
            <span className="block text-[12.5px] text-warmgrey">Paste it anywhere</span></span>
          </button>
          {qrUrl && (
            <>
              <div className="rounded-[20px] border border-hairline bg-white p-4 text-center">
                {qrFailed ? (
                  <p className="mx-auto flex h-44 w-44 items-center justify-center rounded-[14px] bg-ivory p-4 text-[12.5px] font-medium text-warmgrey">
                    QR preview unavailable — copy the link above instead.
                  </p>
                ) : (
                  <img src={qrUrl} alt={`QR code for ${title}`}
                    onError={() => setQrFailed(true)}
                    className="mx-auto h-44 w-44" />
                )}
                <p className="mt-2 font-serif text-lg text-ink">{title}</p>
                <p className="text-[12px] text-warmgrey">Scan to open the gallery</p>
              </div>
              <a className={row} href={qrUrl} download>
                <span className={iconBubble}><IconQr size={18} /></span>
                <span><span className="block text-sm font-bold text-ink">Download QR code</span>
                <span className="block text-[12.5px] text-warmgrey">For standee / table card print</span></span>
              </a>
            </>
          )}
          <button type="button" className={row} onClick={nativeShare}>
            <span className={iconBubble}><IconShare size={18} /></span>
            <span><span className="block text-sm font-bold text-ink">More options…</span>
            <span className="block text-[12.5px] text-warmgrey">Email, SMS and other apps</span></span>
          </button>
        </div>
        {note && <p className="mt-3 text-[13px] text-wine">{note}</p>}
      </div>
    </div>
  );
}
