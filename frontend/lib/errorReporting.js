// Always-on, privacy-safe browser error reporting.
//
// Reports go to our own API (/api/client-errors), which writes one
// structured CloudWatch log line. No third-party tracker, no auth
// token, no query string (gallery slugs/PINs can live there), no form
// values. Reporting is capped + de-duplicated so a render loop or a
// flaky network cannot flood the API or the log bill.

const API_URL = (process.env.NEXT_PUBLIC_API_URL || "").replace(/\/+$/, "");
const MAX_REPORTS_PER_PAGE = 10;
const DEDUPE_MS = 60 * 1000;

let installed = false;
let sent = 0;
const recent = new Map();

function isDemoMode() {
  try {
    return new URLSearchParams(window.location.search).get("demo") === "1";
  } catch {
    return false;
  }
}

function cleanText(value, limit) {
  return String(value || "")
    .replace(/\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b/g, "[redacted-token]")
    .replace(/([?&](?:token|password|pin|passcode|secret|signature)=)[^&\s"']+/gi, "$1[redacted]")
    .replace(/\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b/g, "[redacted-email]")
    .slice(0, limit);
}

function safePath() {
  try {
    // Pathname only: never send ?gallery=, ?demo= or any other query.
    return window.location.pathname.slice(0, 200);
  } catch {
    return "";
  }
}

export function reportClientError(input = {}) {
  if (typeof window === "undefined" || isDemoMode()) return false;
  if (sent >= MAX_REPORTS_PER_PAGE) return false;

  const type = cleanText(input.type || "client_error", 60) || "client_error";
  const message = cleanText(input.message || "Unknown browser error", 500);
  const key = `${type}:${message}:${safePath()}`;
  const now = Date.now();
  if (now - (recent.get(key) || 0) < DEDUPE_MS) return false;
  recent.set(key, now);
  sent += 1;

  const payload = JSON.stringify({
    type,
    message,
    stack: cleanText(input.stack || "", 3000),
    path: safePath(),
    component: cleanText(input.component || "", 200),
    status: Number.isFinite(input.status) ? input.status : null,
    request_id: cleanText(input.requestId || "", 80),
    online: typeof navigator === "undefined" ? null : navigator.onLine,
    viewport: `${window.innerWidth || 0}x${window.innerHeight || 0}`,
    release: cleanText(process.env.NEXT_PUBLIC_BUILD_ID || "", 80),
  });

  const url = `${API_URL}/api/client-errors`;
  try {
    if (navigator.sendBeacon) {
      // text/plain keeps sendBeacon a simple CORS request;
      // the API parses JSON by body, not by content type.
      const blob = new Blob([payload], { type: "text/plain;charset=UTF-8" });
      if (navigator.sendBeacon(url, blob)) return true;
    }
  } catch {
    /* fall through to fetch */
  }
  try {
    fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: payload,
      keepalive: true,
      credentials: "omit",
    }).catch(() => {});
    return true;
  } catch {
    return false;
  }
}

export function installGlobalErrorReporting() {
  if (typeof window === "undefined" || installed) return;
  installed = true;

  window.addEventListener("error", (event) => {
    // Resource-load errors (img/script) have no message and are very
    // noisy with expiring presigned URLs; React/API paths report the
    // actionable failures. Only report real JS errors here.
    if (!event.message && !event.error) return;
    reportClientError({
      type: "window_error",
      message: event.message || event.error?.message,
      stack: event.error?.stack || "",
    });
  });

  window.addEventListener("unhandledrejection", (event) => {
    const reason = event.reason;
    reportClientError({
      type: "unhandled_rejection",
      message: reason?.message || String(reason || "Unhandled promise rejection"),
      stack: reason?.stack || "",
      status: reason?.status,
      requestId: reason?.requestId,
    });
  });
}
