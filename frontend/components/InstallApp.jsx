import { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { IconDownload, IconShare, IconX } from "./icons";

// "Install app" affordance for the photographer studio only (login +
// admin header — never on couple-gallery / event guest pages).
//
// Chrome/Edge: uses the native beforeinstallprompt when the browser
// offers it. Safari on Mac has no install prompt, so clicking shows
// the short "File > Add to Dock" steps instead. Hidden entirely once
// Dknott is already running as an installed app (standalone display).

function detectPlatform() {
  if (typeof navigator === "undefined") return "other";
  const ua = navigator.userAgent || "";
  const isIOS =
    /iPhone|iPad|iPod/.test(ua) ||
    (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  if (isIOS) return "ios";
  const isSafari =
    /Safari/.test(ua) && !/Chrome|Chromium|CriOS|Edg|OPR|Firefox/.test(ua);
  if (isSafari && /Mac/.test(ua)) return "safari-mac";
  if (/Chrome|Chromium|Edg/.test(ua)) return "chromium";
  return "other";
}

function isStandalone() {
  if (typeof window === "undefined") return false;
  return (
    window.matchMedia?.("(display-mode: standalone)").matches ||
    window.navigator.standalone === true
  );
}

const STEPS = {
  "safari-mac": {
    title: "Add Dknott to your Dock",
    intro: "In Safari on your Mac:",
    steps: [
      "Open the File menu at the top of the screen.",
      "Choose “Add to Dock…”.",
      "Keep the name Dknott and click Add.",
    ],
    note: "No File menu option? Use the Share button in Safari’s toolbar, then “Add to Dock”. Dknott then opens from your Dock like any other app — log in once inside it.",
  },
  chromium: {
    title: "Install Dknott as an app",
    intro: "In Chrome or Edge on your computer:",
    steps: [
      "Click the install icon at the right end of the address bar.",
      "Choose “Install”.",
      "Dknott opens in its own window and stays in your Dock / taskbar.",
    ],
    note: "No install icon? Open the browser menu (⋮), then “Save and share” → “Install page as app”.",
  },
  ios: {
    title: "Add Dknott to your Home Screen",
    intro: "In Safari on your iPhone or iPad:",
    steps: [
      "Tap the Share button.",
      "Choose “Add to Home Screen”.",
      "Keep the name Dknott and tap Add.",
    ],
    note: "Dknott then opens full-screen from your Home Screen — log in once inside it.",
  },
  other: {
    title: "Install Dknott as an app",
    intro: "On a Mac with Safari:",
    steps: [
      "Open the File menu at the top of the screen.",
      "Choose “Add to Dock…”.",
      "Keep the name Dknott and click Add.",
    ],
    note: "On Chrome or Edge, click the install icon in the address bar instead. Either way Dknott opens in its own window, like a direct app.",
  },
};

function InstallHelp({ platform, onClose }) {
  const copy = STEPS[platform] || STEPS.other;
  const closeRef = useRef(null);

  useEffect(() => {
    closeRef.current?.focus();
    const onKey = (e) => {
      if (e.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onClose]);

  return createPortal(
    <div
      className="admin-portal fixed inset-0 z-[90] flex items-end justify-center bg-[rgba(23,18,20,0.45)] p-4 sm:items-center"
      role="presentation"
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label={copy.title}
        className="w-full max-w-[440px] rounded-[24px] border border-hairline bg-ivory p-6 shadow-float sm:p-7"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start gap-3">
          <img
            src="/icons/icon-192.png"
            alt=""
            className="h-12 w-12 shrink-0 rounded-[12px] border border-hairline object-cover"
          />
          <div className="min-w-0 flex-1">
            <p className="eyebrow">Dknott app</p>
            <h2 className="mt-1 font-serif text-[26px] leading-[1.1] text-ink">
              {copy.title}
            </h2>
          </div>
          <button
            ref={closeRef}
            type="button"
            onClick={onClose}
            aria-label="Close install instructions"
            className="inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-full border border-hairline bg-white text-ink transition hover:border-[#CFC2B2]"
          >
            <IconX size={20} />
          </button>
        </div>

        <p className="mt-4 text-[15px] font-semibold text-ink">{copy.intro}</p>
        <ol className="mt-3 space-y-2.5">
          {copy.steps.map((step, i) => (
            <li key={step} className="flex items-start gap-3 text-[15px] leading-relaxed text-ink">
              <span className="mt-0.5 inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-wine text-[12px] font-bold text-ivory">
                {i + 1}
              </span>
              <span>{step}</span>
            </li>
          ))}
        </ol>
        <p className="mt-4 flex items-start gap-2 rounded-[14px] border border-hairline bg-white px-4 py-3 text-[13px] leading-relaxed text-warmgrey">
          <span className="mt-0.5 shrink-0 text-wine"><IconShare size={16} /></span>
          <span>{copy.note}</span>
        </p>
      </div>
    </div>,
    document.body
  );
}

// variant="header": compact pill for the studio header.
// variant="card": explanatory card under the login form.
export default function InstallApp({ variant = "header", dark = false }) {
  const [installed, setInstalled] = useState(false);
  const [deferredPrompt, setDeferredPrompt] = useState(null);
  const [showHelp, setShowHelp] = useState(false);
  const [platform, setPlatform] = useState("other");

  useEffect(() => {
    setPlatform(detectPlatform());
    setInstalled(isStandalone());

    const onBeforeInstall = (e) => {
      e.preventDefault();
      setDeferredPrompt(e);
    };
    const onInstalled = () => {
      setInstalled(true);
      setDeferredPrompt(null);
      setShowHelp(false);
    };
    const mq = window.matchMedia?.("(display-mode: standalone)");
    const onDisplayChange = () => setInstalled(isStandalone());

    window.addEventListener("beforeinstallprompt", onBeforeInstall);
    window.addEventListener("appinstalled", onInstalled);
    mq?.addEventListener?.("change", onDisplayChange);
    return () => {
      window.removeEventListener("beforeinstallprompt", onBeforeInstall);
      window.removeEventListener("appinstalled", onInstalled);
      mq?.removeEventListener?.("change", onDisplayChange);
    };
  }, []);

  const handleClick = useCallback(async () => {
    // Safari never fires beforeinstallprompt — always show the steps.
    if (platform !== "safari-mac" && platform !== "ios" && deferredPrompt) {
      const prompt = deferredPrompt;
      setDeferredPrompt(null);
      try {
        await prompt.prompt();
        const choice = await prompt.userChoice;
        if (choice?.outcome === "accepted") { setInstalled(true); return; }
      } catch { /* fall through to manual steps */ }
      // Prompt dismissed/blocked/consumed: never leave a dead button.
      setShowHelp(true);
      return;
    }
    setShowHelp(true);
  }, [deferredPrompt, platform]);

  if (installed) return null;

  const help = showHelp ? (
    <InstallHelp platform={platform} onClose={() => setShowHelp(false)} />
  ) : null;

  if (variant === "card") {
    return (
      <>
        <div className="mx-auto mb-5 flex w-full max-w-[400px] flex-wrap items-center gap-3.5 rounded-[18px] border border-hairline bg-white px-4 py-3.5">
          <img
            src="/icons/icon-192.png"
            alt=""
            className="h-11 w-11 shrink-0 rounded-[10px] border border-hairline object-cover"
          />
          <div className="min-w-[150px] flex-1">
            <p className="font-serif text-[18px] leading-[1.1] text-ink">
              Dknott on your Mac
            </p>
            <p className="mt-0.5 text-[12.5px] leading-snug text-warmgrey">
              Add it to your Dock and open your studio like a direct app.
            </p>
          </div>
          <button
            type="button"
            onClick={handleClick}
            className="inline-flex min-h-[44px] w-full shrink-0 items-center justify-center gap-1.5 rounded-full bg-wine px-4 py-2 text-sm font-semibold text-ivory transition hover:bg-wine-deep sm:w-auto"
          >
            <IconDownload size={16} />
            Install app
          </button>
        </div>
        {help}
      </>
    );
  }

  return (
    <>
      <button
        type="button"
        onClick={handleClick}
        aria-label="Install Dknott app"
        className={`inline-flex min-h-[44px] shrink-0 items-center gap-1.5 rounded-[8px] border px-3 py-2 text-sm font-semibold transition sm:px-4 ${dark ? "border-[var(--admin-line)] bg-[var(--admin-surface)] text-[var(--admin-text)] hover:bg-[var(--admin-hover)]" : "border-[rgba(82,19,36,0.35)] bg-white text-wine hover:border-wine hover:bg-wine-soft"}`}
      >
        <IconDownload size={16} />
        <span className="hidden sm:inline">Install app</span>
      </button>
      {help}
    </>
  );
}
