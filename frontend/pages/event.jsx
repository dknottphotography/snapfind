import { useCallback, useEffect, useRef, useState } from "react";
import Head from "next/head";
import Link from "next/link";
import { useRouter } from "next/router";
import {
  IconArrowRight,
  IconCamera,
  IconCheck,
  IconDownload,
  IconLock,
  IconRefresh,
  IconSearch,
  IconShare,
  IconX,
} from "../components/icons";
import {
  getEventPublic,
  searchEventPhotos,
  resolveUrl,
  eventShareUrl,
  readPinLockSeconds,
  savePinLock,
  clearPinLock,
  applyServerPinLock,
} from "../lib/api";
import ShareSheet from "../components/ShareSheet";

// Guest event flow: QR landing -> selfie -> only-my-photos.
// Strict gating: no photo URLs are shown before a successful selfie
// search; an invalid event code or wrong PIN shows an error and
// nothing else. No guest signup, no account.
// Real events only: unreachable API shows error with retry.

const MAX_SELFIE_EDGE = 1024;

// Resize/compress the selfie in the browser before upload: long edge
// capped at 1024px, JPEG. Falls back to the original file on error.
async function resizeSelfie(file) {
  try {
    const bitmap = await createImageBitmap(file);
    const scale = Math.min(1, MAX_SELFIE_EDGE / Math.max(bitmap.width, bitmap.height));
    if (scale === 1 && file.type === "image/jpeg") return file;
    const canvas = document.createElement("canvas");
    canvas.width = Math.round(bitmap.width * scale);
    canvas.height = Math.round(bitmap.height * scale);
    canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise((resolve) =>
      canvas.toBlob(resolve, "image/jpeg", 0.9)
    );
    if (!blob) return file;
    return new File([blob], "selfie.jpg", { type: "image/jpeg" });
  } catch {
    return file;
  }
}

function formatEventDate(value) {
  if (!value) return null;
  const d = new Date(/^\d{4}-\d{2}-\d{2}$/.test(value) ? `${value}T00:00:00` : value);
  if (Number.isNaN(d.getTime())) return null;
  return d.toLocaleDateString("en-IN", {
    day: "numeric",
    month: "short",
    year: "numeric",
  });
}

export default function EventPage() {
  const router = useRouter();
  const [phase, setPhase] = useState("loading");
  const [shareOpen, setShareOpen] = useState(false); // loading | code | invalid | ready | searching | results
  const [event, setEvent] = useState(null);
  const [loadError, setLoadError] = useState(false);
  const [reloadKey, setReloadKey] = useState(0);
  const [codeInput, setCodeInput] = useState("");
  const [pin, setPin] = useState("");
  const [lockSeconds, setLockSeconds] = useState(0);
  const [consent, setConsent] = useState(false);
  const [error, setError] = useState("");
  const [photos, setPhotos] = useState([]);
  const [viewerIndex, setViewerIndex] = useState(null);
  const [downloadingAll, setDownloadingAll] = useState(false);

  // In-page selfie camera.
  const [showCamera, setShowCamera] = useState(false);
  const [cameraError, setCameraError] = useState("");
  const videoRef = useRef(null);
  const streamRef = useRef(null);
  const cameraGenRef = useRef(0); // invalidates in-flight getUserMedia
  const lastSelfieRef = useRef(null); // kept in memory only, for re-search
  const touchStartXRef = useRef(null);

  const stopCamera = useCallback(() => {
    cameraGenRef.current += 1;
    try {
      streamRef.current?.getTracks().forEach((t) => t.stop());
    } catch {
      /* ignore */
    }
    streamRef.current = null;
  }, []);

  useEffect(() => () => stopCamera(), [stopCamera]);

  // PIN lockout countdown (persisted + server-confirmed on load, so
  // refresh does not offer a fresh PIN try).
  useEffect(() => {
    if (lockSeconds <= 0) return;
    const t = setInterval(
      () =>
        setLockSeconds((s) => {
          if (s <= 1 && event?.slug) clearPinLock("event", event.slug);
          return Math.max(0, s - 1);
        }),
      1000
    );
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [lockSeconds > 0]);

  // ---- load the event (public info only, no photos) ----
  useEffect(() => {
    if (!router.isReady) return;
    const slug =
      typeof router.query.slug === "string" ? router.query.slug.trim() : "";
    if (!slug) { setPhase("code"); return; }
    if (slug.toLowerCase() === "demo") { setEvent(null); setPhase("invalid"); return; }
    let cancelled = false;
    // Slug change: never carry PIN/selfie/consent/camera across events
    // (shared-device reuse).
    stopCamera(); setShowCamera(false);
    setPin(""); setConsent(false); lastSelfieRef.current = null;
    setPhase("loading"); setError(""); setLoadError(false); setPhotos([]); setViewerIndex(null);
    setLockSeconds(readPinLockSeconds("event", slug.toLowerCase()));
    getEventPublic(slug)
      .then(({ event: ev }) => {
        if (cancelled) return;
        if (!ev || !ev.slug) { setPhase("invalid"); return; }
        setLockSeconds(applyServerPinLock("event", ev.slug, { event: ev }));
        setEvent(ev); setPhase("ready");
      })
      .catch((err) => {
        if (cancelled) return;
        if (err?.status !== 404) setLoadError(true);
        setPhase("invalid");
      });
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [router.isReady, router.query.slug, reloadKey]);

  // ---- selfie search ----
  const runSearch = async (file) => {
    if (!event || !file) return;
    if (lockSeconds > 0) return;
    if (event.pin_required && pin.trim().length < 4) {
      setError("Enter the 4-digit event PIN, then take your selfie.");
      return;
    }
    setError("");
    setPhase("searching");
    try {
      const selfie = await resizeSelfie(file);
      lastSelfieRef.current = selfie;
      const data = await searchEventPhotos(event.slug, selfie, pin.trim() || undefined);
      clearPinLock("event", event.slug);
      setPhotos(data.photos);
      setPhase("results");
    } catch (err) {
      setPhotos([]);
      setPhase("ready");
      if (err.data?.locked) {
        setLockSeconds(
          savePinLock(
            "event",
            event.slug,
            err.retryAfter || err.data?.retry_after || 900,
            err.data?.retry_until
          )
        );
        setPin("");
      }
      setError(
        err.status === 401 || err.status === 403
          ? "Wrong PIN — check with your photographer and try again."
          : err.status === 429 && (err.retryAfter || err.data?.retry_after)
            ? `Too many incorrect PINs. Please try again in ${Math.max(1, Math.ceil((err.retryAfter || err.data.retry_after) / 60))} minute${Math.ceil((err.retryAfter || err.data.retry_after) / 60) === 1 ? "" : "s"}.`
            : err.status === 429
            ? "This event has reached its photo-search limit. Please ask your photographer for help."
            : err.status === 410
              ? "This event has ended and its photos have been removed. Please ask your photographer."
              : !err.status || err.status >= 500
              ? "Could not reach the photo service. Check your connection and try again."
              : err.message || "Something went wrong. Please try again."
      );
    }
  };

  const handleSelfieFile = (file) => {
    if (!file) return;
    if (!consent) {
      setError("Please tick the consent box first, then take your selfie.");
      return;
    }
    runSearch(file);
  };

  const openCamera = async () => {
    if (!consent) {
      setError("Please tick the consent box first, then take your selfie.");
      return;
    }
    setError("");
    setCameraError("");
    setShowCamera(true);
    stopCamera();
    const gen = cameraGenRef.current;
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: "user" },
        audio: false,
      });
      if (gen !== cameraGenRef.current) {
        // Modal closed / slug changed while permission was pending:
        // stop the late stream instead of leaving the camera on.
        stream.getTracks().forEach((t) => t.stop());
        return;
      }
      streamRef.current = stream;
      if (videoRef.current) {
        videoRef.current.srcObject = stream;
        await videoRef.current.play().catch(() => {});
      }
    } catch {
      setCameraError(
        "Couldn't access your camera. Check the browser permission, or choose a photo from your gallery instead."
      );
    }
  };

  const closeCamera = () => {
    stopCamera();
    setShowCamera(false);
    setCameraError("");
  };

  const capturePhoto = () => {
    const video = videoRef.current;
    if (!video || !video.videoWidth) return;
    const canvas = document.createElement("canvas");
    canvas.width = video.videoWidth;
    canvas.height = video.videoHeight;
    const ctx = canvas.getContext("2d");
    ctx.translate(canvas.width, 0);
    ctx.scale(-1, 1); // un-mirror the preview
    ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
    canvas.toBlob(
      (blob) => {
        closeCamera();
        if (blob) runSearch(new File([blob], "selfie.jpg", { type: "image/jpeg" }));
      },
      "image/jpeg",
      0.92
    );
  };

  // ---- downloads ----
  const downloadPhoto = async (photo) => {
    const url = resolveUrl(photo.full_url || photo.url);
    try {
      const res = await fetch(url);
      if (!res.ok) throw new Error("download failed");
      const blob = await res.blob();
      const objectUrl = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = objectUrl;
      a.download = photo.filename || "event-photo.jpg";
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(objectUrl), 5000);
    } catch {
      window.open(url, "_blank", "noopener");
    }
  };

  const downloadAll = async () => {
    if (downloadingAll) return;
    setDownloadingAll(true);
    try {
      for (const photo of photos) {
        // Sequential, through the same per-photo path.
        await downloadPhoto(photo);
      }
    } finally {
      setDownloadingAll(false);
    }
  };

  // ---- fullscreen viewer keyboard + swipe ----
  useEffect(() => {
    if (viewerIndex === null) return;
    const onKey = (e) => {
      if (e.key === "Escape") setViewerIndex(null);
      if (e.key === "ArrowRight")
        setViewerIndex((i) => Math.min(photos.length - 1, i + 1));
      if (e.key === "ArrowLeft") setViewerIndex((i) => Math.max(0, i - 1));
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [viewerIndex, photos.length]);

  const eventDate = formatEventDate(event?.date);
  const currentStep = phase === "results" ? 3 : phase === "searching" ? 2 : 1;
  const steps = [
    { n: 1, label: "Your event" },
    { n: 2, label: "Selfie" },
    { n: 3, label: "Your photos" },
  ];

  return (
    <>
      <Head>
        <title>Dknott</title>
        <meta name="robots" content="noindex, nofollow" />
        <meta
          name="description"
          content="Find only your event photos with one selfie. No app, no signup — your selfie is never stored."
        />
      </Head>

      <div className="min-h-screen bg-ivory text-ink">
        {/* slim guest header — Dknott Events branding */}
        <header className="sticky inset-x-0 top-0 z-40 border-b border-hairline bg-[rgba(250,247,242,0.9)] backdrop-blur-md">
          <div className="mx-auto flex h-[68px] max-w-site items-center justify-between gap-3 px-5 sm:px-8">
            <Link
              href="/events"
              aria-label="Dknott Events by Dknott Photography — home"
              className="flex min-w-0 items-center gap-2.5"
            >
              <img
                src="/dknott-logo-round.svg"
                alt=""
                className="h-12 w-12 shrink-0 rounded-full border border-hairline object-cover"
              />
              <span className="min-w-0 leading-none">
                <span className="block truncate font-serif text-[21px] leading-[1.05] text-ink">
                  Dknott Events
                </span>
                <span className="mt-0.5 block text-[9px] font-bold uppercase tracking-[0.16em] text-warmgrey">
                  by Dknott Photography
                </span>
              </span>
            </Link>
            <div className="flex shrink-0 items-center gap-2.5">
              <Link
                href="/events"
                className="hidden min-h-[44px] items-center text-[15px] font-medium text-ink transition hover:text-wine sm:inline-flex"
              >
                How it works
              </Link>
            </div>
          </div>
        </header>

        <main className="relative mx-auto max-w-site px-5 py-8 sm:px-8 sm:py-12">
          {phase === "loading" && (
            <div className="py-24 text-center" aria-live="polite">
              <p className="font-serif text-[28px]">
                Loading your <em className="text-wine">event…</em>
              </p>
            </div>
          )}

          {(phase === "code" || phase === "invalid") && (
            <div className="card mx-auto mt-6 max-w-[520px] p-7 text-center shadow-soft sm:p-9">
              <p className="eyebrow">Dknott Events · Guest photo finder</p>
              <h1 className="mt-3 font-serif text-[38px] leading-[1.12]">
                {phase === "invalid" ? (
                  loadError ? (
                    <>Something <em className="text-wine">went wrong</em></>
                  ) : (
                    <>Event <em className="text-wine">not found</em></>
                  )
                ) : (
                  <>
                    Find your <em className="text-wine">photos</em>
                  </>
                )}
              </h1>
              <p className="mx-auto mt-3 max-w-[400px] text-[15px] leading-relaxed text-warmgrey">
                {phase === "invalid" && loadError
                  ? "Could not reach the photo service. Check your connection and try again."
                  : phase === "invalid"
                    ? "This invite link looks invalid or expired. Check the event code, or ask your photographer for a fresh QR code."
                  : "Scan the QR code at the venue, or type the event code from your invite. One selfie then finds only your photos — no app, no signup."}
              </p>
              <form
                className="mt-7 flex flex-col gap-3 sm:flex-row"
                onSubmit={(e) => {
                  e.preventDefault();
                  const slug = codeInput.trim().toLowerCase();
                  if (slug) router.push(`/event?slug=${encodeURIComponent(slug)}`);
                }}
              >
                <input
                  value={codeInput}
                  onChange={(e) => setCodeInput(e.target.value)}
                  placeholder="Event code, e.g. ananya-rohan"
                  aria-label="Event code"
                  maxLength={120}
                  autoCapitalize="none"
                  autoCorrect="off"
                  className="field min-h-[48px] min-w-0 flex-1 px-4 py-3 text-[15px]"
                />
                <button
                  type="submit"
                  disabled={!codeInput.trim()}
                  className="btn-primary shrink-0"
                >
                  Open event <IconArrowRight size={16} />
                </button>
              </form>
              {loadError && (
                <button type="button" onClick={() => setReloadKey((k) => k + 1)} className="btn-secondary mt-4">
                  <IconRefresh size={16} /> Try again
                </button>
              )}
              <p className="mt-6 text-[13px] text-warmgrey">
                <Link href="/events" className="font-semibold text-wine hover:underline">
                  How guest photo finding works
                </Link>
              </p>
            </div>
          )}

          {(phase === "ready" || phase === "searching" || phase === "results") && event && (
            <>
              {/* progress */}
              <ol
                className="mx-auto flex max-w-[520px] items-center justify-center gap-1.5 rounded-full border border-hairline bg-white p-1.5"
                aria-label="Progress"
              >
                {steps.map((s) => {
                  const state =
                    s.n < currentStep ? "done" : s.n === currentStep ? "active" : "todo";
                  return (
                    <li
                      key={s.n}
                      aria-current={state === "active" ? "step" : undefined}
                      className={`flex min-h-[44px] flex-1 items-center justify-center gap-2 rounded-full px-2 text-[13px] font-semibold sm:text-sm ${
                        state === "active"
                          ? "bg-wine text-ivory"
                          : state === "done"
                            ? "bg-sage text-ink"
                            : "text-warmgrey"
                      }`}
                    >
                      <span
                        className={`flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-xs font-bold ${
                          state === "active"
                            ? "bg-ivory text-wine"
                            : state === "done"
                              ? "bg-success text-white"
                              : "bg-ivory text-warmgrey ring-1 ring-hairline"
                        }`}
                      >
                        {state === "done" ? <IconCheck size={12} /> : s.n}
                      </span>
                      <span className="truncate">{s.label}</span>
                    </li>
                  );
                })}
              </ol>

              {error && (
                <div
                  className="mx-auto mt-6 max-w-[720px] rounded-[14px] border border-[rgba(214,69,69,0.4)] bg-[#FDF0F0] px-4 py-3 text-sm font-medium text-danger"
                  role="alert"
                >
                  {error}
                </div>
              )}

              {phase !== "results" && (
                <article className="card mx-auto mt-6 max-w-[560px] overflow-hidden shadow-float">
                  {event.cover_url && (
                    <div className="relative">
                      <img
                        src={resolveUrl(event.cover_url)}
                        alt={`Cover photo for ${event.name}`}
                        className="aspect-[4/3] w-full object-cover object-[center_18%]"
                      />
                      <span className="absolute left-4 top-4 rounded-full bg-ivory px-3.5 py-1.5 text-[11px] font-bold uppercase tracking-[0.16em] text-wine">
                        You&apos;re invited
                      </span>
                    </div>
                  )}
                  <div className="p-6 sm:p-8">
                    <h1 className="text-center font-serif text-[34px] leading-[1.15] sm:text-[40px]">
                      {event.name}
                    </h1>
                    {(eventDate || event.photo_count > 0) && (
                      <p className="mt-2.5 text-center text-sm text-warmgrey">
                        {[eventDate, event.photo_count > 0 ? `${event.photo_count} photos` : null]
                          .filter(Boolean)
                          .join(" · ")}
                      </p>
                    )}
                    <p className="mx-auto mt-4 max-w-[420px] text-center text-[15px] leading-relaxed text-warmgrey">
                      Take one selfie and we&apos;ll find only the photos you
                      appear in — group shots included. No app, no signup.
                    </p>

                    {event.pin_required && (
                      <div className="mx-auto mt-6 max-w-[300px]">
                        <label
                          htmlFor="event-pin"
                          className="block text-center text-[13px] font-semibold text-ink"
                        >
                          Event PIN
                        </label>
                        <input
                          id="event-pin"
                          value={pin}
                          onChange={(e) =>
                            setPin(e.target.value.replace(/\D/g, "").slice(0, 4))
                          }
                          type="password"
                          inputMode="numeric"
                          autoComplete="off"
                          placeholder="4-digit PIN"
                          maxLength={4}
                          disabled={lockSeconds > 0}
                          className="field mt-2 min-h-[52px] w-full px-4 py-3 text-center text-[20px] font-semibold tracking-[0.35em]"
                        />
                        {lockSeconds > 0 ? (
                          <p role="alert" className="mt-3 rounded-[14px] border border-[rgba(214,69,69,0.4)] bg-[#FDF1F1] px-4 py-3 text-center text-sm font-medium text-[#B32626]">
                            Too many incorrect PINs. Please try again in{" "}
                            <span className="font-bold tabular-nums">
                              {Math.floor(lockSeconds / 60)}:
                              {String(lockSeconds % 60).padStart(2, "0")}
                            </span>
                          </p>
                        ) : (
                          <p className="mt-2 text-center text-[13px] text-warmgrey">
                            Ask your photographer if you don&apos;t have it.
                          </p>
                        )}
                      </div>
                    )}

                    <label className="mx-auto mt-6 flex max-w-[440px] cursor-pointer items-start gap-3 rounded-[14px] bg-blush px-4 py-3.5 text-left">
                      <input
                        type="checkbox"
                        checked={consent}
                        onChange={(e) => setConsent(e.target.checked)}
                        className="mt-1 h-5 w-5 shrink-0 accent-[#521324]"
                      />
                      <span className="text-[13.5px] font-medium leading-relaxed text-ink">
                        I agree to my selfie being used only to find my photos
                        in this event. It is matched in memory, never stored,
                        and only photos I appear in are shown to me.
                      </span>
                    </label>

                    {phase === "searching" ? (
                      <div className="py-8 text-center" aria-live="polite">
                        <div className="mx-auto grid max-w-[320px] grid-cols-4 gap-2.5">
                          {["bg-blush", "bg-peach", "bg-lavender", "bg-sage", "bg-peach", "bg-sage", "bg-blush", "bg-lavender"].map(
                            (bg, i) => (
                              <span
                                key={i}
                                className={`block aspect-square animate-pulse rounded-[14px] ${bg}`}
                                style={{ animationDelay: `${i * 0.18}s` }}
                              />
                            )
                          )}
                        </div>
                        <p className="mt-6 font-serif text-[22px]">
                          Finding <em className="text-wine">your photos…</em>
                        </p>
                      </div>
                    ) : (
                      <div className="mt-6 flex flex-col gap-3">
                        <button
                          type="button"
                          onClick={openCamera}
                          disabled={lockSeconds > 0}
                          className="btn-primary w-full disabled:opacity-50"
                        >
                          <IconCamera size={18} />{" "}
                          {lockSeconds > 0
                            ? `Try again in ${Math.floor(lockSeconds / 60)}:${String(lockSeconds % 60).padStart(2, "0")}`
                            : "Take selfie & find my photos"}
                        </button>
                      </div>
                    )}

                    <p className="mt-6 flex items-start justify-center gap-2 text-center text-[13px] leading-relaxed text-warmgrey">
                      <span className="mt-0.5 shrink-0 text-wine">
                        <IconLock size={14} />
                      </span>
                      <span>
                        Only confident face matches are shown. Event photos
                        and face data are deleted when the retention period
                        ends ({event.retention_days} days) or the photographer
                        deletes the event.
                      </span>
                    </p>
                    <p className="mt-4 text-center text-[12px] font-semibold uppercase tracking-[0.16em] text-warmgrey">
                      by Dknott Photography
                    </p>
                  </div>
                </article>
              )}

              {phase === "results" && (
                <section
                  className="card mx-auto mt-6 max-w-[960px] p-6 shadow-soft sm:p-8"
                  aria-label="Your matched photos"
                >
                  <div className="flex flex-wrap items-start justify-between gap-4">
                    <div className="min-w-0">
                      <p className="eyebrow">Only my photos · {event.name}</p>
                      <button type="button" onClick={() => setShareOpen(true)}
                        className="mt-3 inline-flex min-h-[44px] items-center rounded-full border border-hairline bg-white px-5 text-sm font-semibold text-ink">
                        <span className="inline-flex items-center gap-2"><IconShare size={16} /> Share event…</span>
                      </button>
                      <ShareSheet open={shareOpen} onClose={() => setShareOpen(false)}
                        title={event.name}
                        url={eventShareUrl(event.slug)}
                        text={`${event.name} — find your event photos with one selfie: ${eventShareUrl(event.slug)}`} />
                      <h1 className="mt-2 font-serif text-[34px] leading-[1.12] sm:text-[42px]">
                        {photos.length > 0 ? (
                          <>
                            We found{" "}
                            <em className="text-wine">
                              {photos.length} photo{photos.length === 1 ? "" : "s"}
                            </em>{" "}
                            of you
                          </>
                        ) : (
                          <>
                            No photos of you <em className="text-wine">yet</em>
                          </>
                        )}
                      </h1>
                    </div>
                    <span className="inline-flex shrink-0 items-center gap-1.5 rounded-full bg-sage px-3.5 py-1.5 text-[11px] font-bold uppercase tracking-[0.14em] text-ink">
                      <IconLock size={11} /> Private
                    </span>
                  </div>

                  {photos.length === 0 ? (
                    <div className="py-12 text-center">
                      <div className="flex justify-center text-stone2">
                        <IconSearch size={40} />
                      </div>
                      <p className="mx-auto mt-4 max-w-[440px] text-[15px] leading-relaxed text-warmgrey">
                        The photographer may still be uploading. Search again
                        in a little while, or try a clearer, front-facing
                        selfie.
                      </p>
                      <div className="mt-6 flex flex-wrap justify-center gap-3">
                        {lastSelfieRef.current && (
                          <button
                            type="button"
                            onClick={() => runSearch(lastSelfieRef.current)}
                            className="btn-primary"
                          >
                            <IconRefresh size={16} /> Search again
                          </button>
                        )}
                        <button
                          type="button"
                          onClick={() => setPhase("ready")}
                          className="btn-secondary"
                        >
                          Retake selfie
                        </button>
                      </div>
                    </div>
                  ) : (
                    <>
                      <div className="mt-6 flex flex-col gap-3 sm:flex-row sm:flex-wrap">
                        <button
                          type="button"
                          onClick={downloadAll}
                          disabled={downloadingAll}
                          className="btn-primary w-full sm:w-auto"
                        >
                          <IconDownload size={16} />
                          {downloadingAll ? "Downloading…" : "Download all"}
                        </button>
                        {lastSelfieRef.current && (
                          <button
                            type="button"
                            onClick={() => runSearch(lastSelfieRef.current)}
                            className="btn-secondary w-full sm:w-auto"
                          >
                            <IconRefresh size={16} /> Search again
                          </button>
                        )}
                        <button
                          type="button"
                          onClick={() => {
                            setPhotos([]);
                            setPhase("ready");
                          }}
                          className="btn-secondary w-full sm:w-auto"
                        >
                          <IconCamera size={16} /> New selfie
                        </button>
                      </div>
                      <div className="mt-6 grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4">
                        {photos.map((photo, i) => (
                          <button
                            key={photo.id}
                            type="button"
                            onClick={() => setViewerIndex(i)}
                            className="group relative block overflow-hidden rounded-[16px] text-left ring-1 ring-hairline transition hover:ring-wine"
                            aria-label={`Open photo ${i + 1} of ${photos.length}`}
                          >
                            <img
                              src={resolveUrl(photo.url)}
                              alt={photo.alt || photo.filename || "Your matched event photo"}
                              className="aspect-square w-full object-cover transition duration-500 group-hover:scale-[1.03]"
                              loading="lazy"
                            />
                            <span className="absolute left-2 top-2 inline-flex items-center gap-1 rounded-full bg-sage px-2.5 py-1 text-[11px] font-bold text-ink">
                              <span className="text-success">
                                <IconCheck size={11} />
                              </span>
                              {photo.score != null
                                ? `${Math.round(photo.score)}% match`
                                : "Match"}
                            </span>
                          </button>
                        ))}
                      </div>
                      <p className="mt-6 text-center text-[13px] text-warmgrey">
                        These are only the photos you appear in. More may
                        arrive as the photographer uploads — search again
                        later.
                      </p>
                    </>
                  )}
                </section>
              )}
            </>
          )}

          <p className="mx-auto mt-10 max-w-[720px] text-center text-[13px] text-warmgrey">
            by Dknott Photography ·{" "}
            <Link href="/privacy" className="underline-offset-4 hover:text-wine hover:underline">
              Privacy
            </Link>
            {" · "}
            <Link href="/terms" className="underline-offset-4 hover:text-wine hover:underline">
              Terms
            </Link>
            {" · "}
            <a
              href="https://www.dknottphotography.in"
              target="_blank"
              rel="noreferrer"
              className="underline-offset-4 hover:text-wine hover:underline"
            >
              dknottphotography.in
            </a>
          </p>
        </main>

        {/* ---- in-page selfie camera ---- */}
        {showCamera && (
          <div className="fixed inset-0 z-50 flex items-center justify-center bg-[rgba(23,18,20,0.72)] p-4">
            <div className="card w-full max-w-md overflow-hidden shadow-float">
              <div className="flex items-center justify-between gap-3 px-5 py-4">
                <h2 className="font-serif text-[26px]">
                  Take your <em className="text-wine">selfie</em>
                </h2>
                <button
                  type="button"
                  onClick={closeCamera}
                  className="btn-secondary !min-h-[44px] !px-4 !py-2 text-sm"
                >
                  <IconX size={15} /> Close
                </button>
              </div>
              {cameraError ? (
                <div className="px-5 pb-6">
                  <p
                    className="rounded-[14px] border border-[rgba(214,69,69,0.4)] bg-[#FDF0F0] px-4 py-3 text-sm leading-relaxed text-danger"
                    role="alert"
                  >
                    {cameraError}
                  </p>
                  <p className="mt-4 text-center text-sm text-warmgrey">For security, only a live camera selfie is accepted. Please allow camera access and try again.</p>
                </div>
              ) : (
                <>
                  <div className="relative bg-ink">
                    <video
                      ref={videoRef}
                      autoPlay
                      playsInline
                      muted
                      className="aspect-[3/2] w-full -scale-x-100 object-cover"
                    />
                    <div
                      aria-hidden="true"
                      className="pointer-events-none absolute inset-0 flex items-center justify-center"
                    >
                      <div className="h-[78%] w-[46%] rounded-[50%] border-2 border-dashed border-[rgba(250,247,242,0.9)]" />
                    </div>
                    <p className="absolute inset-x-0 bottom-3 text-center text-[11px] font-bold uppercase tracking-[0.16em] text-ivory">
                      Centre your face in the oval
                    </p>
                  </div>
                  <div className="flex items-center justify-center px-5 py-5">
                    <button
                      type="button"
                      onClick={capturePhoto}
                      className="btn-primary w-full sm:w-auto sm:px-10"
                    >
                      <IconCamera size={18} /> Capture
                    </button>
                  </div>
                </>
              )}
            </div>
          </div>
        )}

        {/* ---- fullscreen viewer: whole image fitted, big visible X,
                arrows; clicking the sides/backdrop must NOT close ---- */}
        {viewerIndex !== null && photos[viewerIndex] && (
          <div
            className="fixed inset-0 z-50 flex flex-col bg-[rgba(23,18,20,0.96)]"
            role="dialog"
            aria-modal="true"
            aria-label={`Photo ${viewerIndex + 1} of ${photos.length}`}
            onTouchStart={(e) => {
              touchStartXRef.current = e.touches[0].clientX;
            }}
            onTouchEnd={(e) => {
              if (touchStartXRef.current === null) return;
              const dx = e.changedTouches[0].clientX - touchStartXRef.current;
              touchStartXRef.current = null;
              if (dx < -48)
                setViewerIndex((i) => Math.min(photos.length - 1, i + 1));
              if (dx > 48) setViewerIndex((i) => Math.max(0, i - 1));
            }}
          >
            <div className="flex items-center justify-between gap-3 px-4 py-3 sm:px-6">
              <p className="text-sm font-semibold text-ivory">
                {viewerIndex + 1} / {photos.length}
              </p>
              <div className="flex items-center gap-2.5">
                <button
                  type="button"
                  onClick={() => downloadPhoto(photos[viewerIndex])}
                  className="inline-flex min-h-[48px] items-center gap-2 rounded-full bg-ivory px-5 py-2.5 text-sm font-semibold text-ink transition hover:bg-white"
                >
                  <IconDownload size={16} /> Download
                </button>
                <button
                  type="button"
                  onClick={() => setViewerIndex(null)}
                  aria-label="Close viewer"
                  className="flex h-14 w-14 shrink-0 items-center justify-center rounded-full bg-wine text-ivory shadow-float transition hover:bg-wine-deep"
                >
                  <IconX size={28} />
                </button>
              </div>
            </div>
            <div className="relative flex min-h-0 flex-1 items-center justify-center px-2 pb-6 sm:px-20">
              <img
                src={resolveUrl(photos[viewerIndex].full_url || photos[viewerIndex].url)}
                alt={
                  photos[viewerIndex].alt ||
                  photos[viewerIndex].filename ||
                  "Your matched event photo"
                }
                onError={(e) => {
                  const fb = resolveUrl(photos[viewerIndex].thumb_url || photos[viewerIndex].preview_url || photos[viewerIndex].display_url);
                  if (fb && e.currentTarget.src !== fb) e.currentTarget.src = fb;
                }}
                className="max-h-full max-w-full rounded-[12px] bg-[rgba(250,247,242,0.08)] object-contain"
              />
              <button
                type="button"
                onClick={() => setViewerIndex((i) => Math.max(0, i - 1))}
                disabled={viewerIndex === 0}
                aria-label="Previous photo"
                className="absolute left-3 top-1/2 flex h-14 w-14 -translate-y-1/2 items-center justify-center rounded-full bg-[rgba(250,247,242,0.92)] text-[26px] font-bold text-ink shadow-float transition hover:bg-white disabled:opacity-30 sm:left-5"
              >
                ‹
              </button>
              <button
                type="button"
                onClick={() =>
                  setViewerIndex((i) => Math.min(photos.length - 1, i + 1))
                }
                disabled={viewerIndex === photos.length - 1}
                aria-label="Next photo"
                className="absolute right-3 top-1/2 flex h-14 w-14 -translate-y-1/2 items-center justify-center rounded-full bg-[rgba(250,247,242,0.92)] text-[26px] font-bold text-ink shadow-float transition hover:bg-white disabled:opacity-30 sm:right-5"
              >
                ›
              </button>
            </div>
          </div>
        )}
      </div>
    </>
  );
}
