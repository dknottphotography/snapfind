import { useEffect, useRef, useState } from "react";
import { IconShare, IconLink, IconQr, IconX, IconCheck, IconWhatsApp } from "./icons";

// Share sheet: WhatsApp, copy link, QR download, native share API.
// Props: open, onClose, title, url, text (full share message incl.
// PIN/contact when admin), qrUrl (optional).
export default function ShareSheet({ open, onClose, title, url, text, qrUrl, qrCaption = "Scan to open the gallery" }) {
  const [copied, setCopied] = useState(false);
  const [note, setNote] = useState("");
  const [moreOpen, setMoreOpen] = useState(false);
  const [qrFailed, setQrFailed] = useState(false);
  const moreRef = useRef(null);
  // Callers pass an inline onClose, so its identity changes on every parent
  // render. Keep it in a ref: depending on it here would re-run the reset
  // below and wipe the More-options panel/note moments after the click.
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;
  useEffect(() => {
    if (!open) return;
    setCopied(false); setNote(""); setMoreOpen(false); setQrFailed(false);
    const onKey = (e) => { if (e.key === "Escape") onCloseRef.current(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);
  useEffect(() => {
    if (moreOpen) moreRef.current?.scrollIntoView({ behavior: "smooth", block: "center" });
  }, [moreOpen]);
  if (!open) return null;

  const message = text || `${title}: ${url}`;
  const hasPin = /\bPIN:\s*\d{4}\b/.test(message);
  const hasContact = /\bContact:/.test(message);
  const extras = [hasPin && "PIN", hasContact && "contact"].filter(Boolean).join(" + ");
  const copy = async (successNote) => {
    const done = () => {
      setCopied(true);
      if (typeof successNote === "string") setNote(successNote);
      return true;
    };
    try {
      await navigator.clipboard.writeText(message);
      return done();
    } catch {
      try {
        const ta = document.createElement("textarea");
        ta.value = message; ta.style.position = "fixed"; ta.style.opacity = "0";
        document.body.appendChild(ta); ta.select();
        const ok = document.execCommand("copy"); ta.remove();
        if (ok) return done();
      } catch {}
      setNote("Copy failed — use Email or SMS below, or long-press the link.");
      return false;
    }
  };
  const nativeShare = async () => {
    // Always reveal the fallback panel first, so the click has a visible
    // result whether the native share sheet succeeds, is cancelled, fails,
    // or is not supported in this browser at all.
    setMoreOpen(true);
    setNote("More options are ready below — choose Email, SMS, or Copy.");
    const payload = message.includes(url)
      ? { title, text: message }
      : { title, text: message, url };
    if (navigator.share && (!navigator.canShare || navigator.canShare(payload))) {
      try {
        await navigator.share(payload);
        setNote("Shared. You can also use Email, SMS, or Copy below.");
        return;
      } catch (e) {
        if (e?.name === "AbortError") {
          setNote("Share cancelled — use Email, SMS, or Copy below.");
          return;
        }
        // fall through to copy fallback
      }
    }
    if (await copy()) {
      setNote("More options isn't available in this browser — message copied. Paste it in any app, or use Email / SMS below.");
    } else {
      setNote("More options isn't available in this browser — choose Email or SMS below.");
    }
  };
  const row =
    "flex min-h-[56px] w-full items-center gap-3.5 rounded-[10px] border border-[var(--admin-line,rgba(82,19,36,0.16))] bg-[var(--admin-surface,#FFFFFF)] px-4 py-3 text-left transition hover:bg-[var(--admin-hover,#F3ECE3)]";
  const iconBubble = "flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-[var(--admin-soft,rgba(82,19,36,0.07))] text-[var(--admin-accent,#7A1E38)]";

  return (
    <div className="admin-portal fixed inset-0 z-[70] flex items-stretch justify-end bg-[rgba(0,0,0,0.62)]"
      role="dialog" aria-modal="true" aria-label={`Share ${title}`}
      onClick={onClose}>
      <div className="h-full w-full max-w-[440px] overflow-y-auto bg-[var(--admin-bg,#FAF7F2)] p-5 text-[var(--admin-text,#21181C)] shadow-float sm:p-6"
        onClick={(e) => e.stopPropagation()}>
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <p className="eyebrow" style={{ color: "var(--admin-accent, #7A1E38)" }}>Share</p>
            <h2 className="mt-1 break-words text-[20px] font-bold uppercase tracking-[0.03em] leading-tight text-[var(--admin-text,#21181C)]">{title}</h2>
            <p className="mt-1 text-[13px] text-[var(--admin-muted,rgba(33,24,28,0.66))]">Send the link, or print the QR for the venue.</p>
          </div>
          <button type="button" autoFocus onClick={onClose} aria-label="Close share"
            className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full bg-[var(--admin-surface,#FFFFFF)] text-[var(--admin-text,#21181C)] shadow-soft"><IconX size={18} /></button>
        </div>
        <p className="mt-4 flex items-center gap-2 break-all rounded-[8px] border border-[var(--admin-line,rgba(82,19,36,0.16))] bg-[var(--admin-surface,#FFFFFF)] px-3.5 py-3 text-[13px] text-[var(--admin-muted,rgba(33,24,28,0.66))]"><IconLink size={15} className="shrink-0 text-[var(--admin-accent,#7A1E38)]" />{url}</p>
        <div className="mt-4 space-y-2">
          <a className={row} target="_blank" rel="noreferrer"
            href={`https://wa.me/?text=${encodeURIComponent(message)}`}>
            <span className={iconBubble}><IconWhatsApp size={19} /></span>
            <span><span className="block text-sm font-bold text-[var(--admin-text,#21181C)]">WhatsApp</span>
            <span className="block text-[12.5px] text-[var(--admin-muted,rgba(33,24,28,0.66))]">{extras ? `Link + ${extras}, ready to send` : "Link only, ready to send"}</span></span>
          </a>
          <button type="button" className={row} onClick={copy}>
            <span className={iconBubble}>{copied ? <IconCheck size={18} /> : <IconLink size={18} />}</span>
            <span><span className="block text-sm font-bold text-[var(--admin-text,#21181C)]">{copied ? "Copied" : extras ? `Copy link + ${extras}` : "Copy link"}</span>
            <span className="block text-[12.5px] text-[var(--admin-muted,rgba(33,24,28,0.66))]">{extras ? "Full message, ready to paste" : "Paste it anywhere"}</span></span>
          </button>
          {qrUrl && (
            <>
              <div className="rounded-[10px] border border-[var(--admin-line,rgba(82,19,36,0.16))] bg-[var(--admin-surface,#FFFFFF)] p-4 text-center">
                {qrFailed ? (
                  <p className="mx-auto flex h-44 w-44 items-center justify-center rounded-[8px] bg-[var(--admin-surface,#FFFFFF)] p-4 text-[12.5px] font-medium text-[var(--admin-muted,rgba(33,24,28,0.66))]">
                    QR preview unavailable — copy the link above instead.
                  </p>
                ) : (
                  <img src={qrUrl} alt={`QR code for ${title}`}
                    onError={() => setQrFailed(true)}
                    className="mx-auto h-44 w-44 rounded-[8px] bg-white p-2" />
                )}
                <p className="mt-2 font-serif text-lg text-[var(--admin-text,#21181C)]">{title}</p>
                <p className="text-[12px] text-[var(--admin-muted,rgba(33,24,28,0.66))]">{qrCaption}</p>
              </div>
              <a className={row} href={qrUrl} download>
                <span className={iconBubble}><IconQr size={18} /></span>
                <span><span className="block text-sm font-bold text-[var(--admin-text,#21181C)]">Download QR code</span>
                <span className="block text-[12.5px] text-[var(--admin-muted,rgba(33,24,28,0.66))]">For standee / table card print</span></span>
              </a>
            </>
          )}
          <button type="button" className={row} onClick={nativeShare}
            aria-expanded={moreOpen} aria-controls="share-more-options">
            <span className={iconBubble}><IconShare size={18} /></span>
            <span><span className="block text-sm font-bold text-[var(--admin-text,#21181C)]">More options…</span>
            <span className="block text-[12.5px] text-[var(--admin-muted,rgba(33,24,28,0.66))]">Email, SMS, Copy and other apps</span></span>
          </button>
          {moreOpen && (
            <div ref={moreRef} id="share-more-options" role="status" aria-live="polite"
              className="rounded-[10px] border border-[var(--admin-line,rgba(82,19,36,0.16))] bg-[var(--admin-soft,rgba(82,19,36,0.07))] p-4">
              <p className="text-sm font-bold text-[var(--admin-text,#21181C)]">More options</p>
              <p className="mt-1 text-[13px] leading-relaxed text-[var(--admin-muted,rgba(33,24,28,0.66))]">
                {note || "Choose Email, SMS, or Copy."}
              </p>
              <div className="mt-3 grid grid-cols-3 gap-2">
                <a className="flex min-h-[48px] items-center justify-center rounded-full bg-[var(--admin-surface,#FFFFFF)] px-3 text-sm font-bold text-[var(--admin-accent,#7A1E38)] shadow-soft"
                  href={`mailto:?subject=${encodeURIComponent(title)}&body=${encodeURIComponent(message)}`}>Email</a>
                <a className="flex min-h-[48px] items-center justify-center rounded-full bg-[var(--admin-surface,#FFFFFF)] px-3 text-sm font-bold text-[var(--admin-accent,#7A1E38)] shadow-soft"
                  href={`sms:?&body=${encodeURIComponent(message)}`}>SMS</a>
                <button type="button"
                  className="flex min-h-[48px] items-center justify-center rounded-full bg-[var(--admin-primary-bg,#521324)] px-3 text-sm font-bold text-[var(--admin-on-primary,#FAF7F2)] shadow-soft transition hover:opacity-90"
                  onClick={() => copy("Message copied — paste it in any app.")}>
                  {copied ? "Copied" : "Copy"}
                </button>
              </div>
            </div>
          )}
        </div>
        {!moreOpen && note && <p className="mt-3 text-[13px] font-medium text-[var(--admin-accent,#7A1E38)]" role="status" aria-live="polite">{note}</p>}
      </div>
    </div>
  );
}
