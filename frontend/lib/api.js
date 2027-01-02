import { reportClientError } from "./errorReporting";

// Central API client for the Moments / Dknott Events backend (AWS Lambda + API Gateway,
// DynamoDB for records, private S3 bucket for gallery media).
// Backend base URL: NEXT_PUBLIC_API_URL (production: the SAM stack's
// ApiUrl output, e.g. https://<api-id>.execute-api.ap-southeast-2.amazonaws.com;
// empty => same-origin relative URLs for local development).

export const API_URL = (process.env.NEXT_PUBLIC_API_URL || "").replace(/\/+$/, "");

// ---------- demo kill-switch ----------
// Any page opened with ?demo=1 is a sample-data preview. It must never
// reach the real API — not even with a stored admin token — so every
// request helper below refuses before fetch/XHR, and API-backed image
// URLs (QR/cover) resolve empty in demo. Demo screens act on local
// sample state only.
export function isDemoMode() {
  if (typeof window === "undefined") return false;
  try {
    return new URLSearchParams(window.location.search).get("demo") === "1";
  } catch {
    return false;
  }
}

function demoBlockedError() {
  const err = new Error(
    "Demo preview — this action is disabled and nothing was sent."
  );
  err.code = "DEMO_MODE";
  err.status = 0;
  return err;
}

function assertNotDemo() {
  if (isDemoMode()) throw demoBlockedError();
}

// Only https:// links may be rendered/saved as gallery CTA targets.
// Rejects http:, javascript:, data:, protocol-relative and
// credential-bearing URLs. Returns "" for anything unsafe/empty.
export function safeHttpsUrl(value) {
  try {
    const u = new URL(String(value || "").trim());
    if (u.protocol !== "https:" || u.username || u.password) return "";
    return u.toString();
  } catch {
    return "";
  }
}

/** Resolve a backend-provided path into a fully-qualified URL for <img> tags. */
export function resolveUrl(u) {
  if (!u) return "";
  if (u.startsWith("http://") || u.startsWith("https://") || u.startsWith("blob:")) return u;
  return `${API_URL}${u.startsWith("/") ? "" : "/"}${u}`;
}


// ---------- admin media counts ----------
// Admin primary counts are TOTAL rows (processing/failed included)
// so list/detail/album/All agree. Deliverable/ready is a separate
// breakdown; guests only ever see deliverable media/counts.
const countNum = (v) => {
  const n = Number(v);
  return Number.isFinite(n) && n > 0 ? Math.floor(n) : 0;
};

export function mediaCountBreakdown(counts, fallback = {}) {
  const c = counts || {};
  const total = countNum(c.total ?? fallback.total ?? fallback.media_count);
  const images = countNum(c.photos ?? c.images ?? fallback.images_count);
  const videos = countNum(c.videos ?? fallback.videos_count);
  const deliverable = countNum(
    c.deliverable ?? fallback.deliverable_count ?? total);
  const processing = countNum(c.processing);
  const failed = countNum(c.failed);
  const quarantined = countNum(c.quarantined);
  const nonDeliverable = Math.max(
    0, countNum(c.non_deliverable ?? (total - deliverable)));
  return {
    total, images, videos, deliverable, processing, failed,
    quarantined, nonDeliverable,
    folders: c.folders || fallback.folders_counts || {},
    foldersDeliverable: c.folders_deliverable || {},
    label: nonDeliverable > 0
      ? `${deliverable} ready · ${nonDeliverable} processing/failed`
      : "",
  };
}

export function galleryAdminCounts(gallery) {
  if (!gallery) return mediaCountBreakdown(null);
  return mediaCountBreakdown(gallery.counts, gallery);
}

export function applyGalleryCounts(gallery, data) {
  if (!gallery || !data) return gallery;
  const counts = data.counts || data.gallery?.counts;
  if (!counts && data.media_count == null &&
      data.gallery_media_count == null) return gallery;
  const summary = mediaCountBreakdown(counts, {
    media_count: data.media_count ?? data.gallery_media_count,
    images_count: data.images_count,
    videos_count: data.videos_count,
    deliverable_count: data.deliverable_count,
  });
  return {
    ...gallery,
    ...(data.gallery || {}),
    media_count: summary.total,
    images_count: summary.images,
    videos_count: summary.videos,
    albums_count: data.albums_count ?? data.gallery?.albums_count ??
      gallery.albums_count,
    deliverable_count: summary.deliverable,
    counts: counts || gallery.counts,
    folders: data.folders || data.gallery?.folders || gallery.folders,
  };
}

export function eventAdminCounts(event) {
  if (!event) return mediaCountBreakdown(null);
  return mediaCountBreakdown(event.counts || event.stats?.counts, {
    total: event.photo_count,
    images_count: event.photo_count,
    deliverable_count: event.photos_deliverable ??
      event.stats?.photos_deliverable,
  });
}

export function applyEventCounts(event, data) {
  if (!event || !data) return event;
  const counts = data.counts || data.stats?.counts;
  const total = data.photo_count ?? counts?.total ?? data.stats?.photos;
  if (!counts && total == null) return event;
  const summary = mediaCountBreakdown(counts, {
    total, images_count: total,
    deliverable_count: data.stats?.photos_deliverable,
  });
  return {
    ...event,
    photo_count: summary.total,
    counts: counts || event.counts,
    photos_deliverable: summary.deliverable,
    photos_processing: summary.processing,
    photos_failed_media: summary.failed,
    photos_quarantined: summary.quarantined,
    photos_indexed: data.stats?.photos_indexed ?? event.photos_indexed,
    faces: data.stats?.faces ?? event.faces,
    searches: data.stats?.searches ?? event.searches,
  };
}

// ---------- auth storage (separate session per product) ----------
//
// Moments (couple galleries) and Dknott Events are separate products
// on the same domain with separate photographer logins, so each keeps
// its own session in localStorage:
//   moments -> "moments:token" / "moments:user"
//   events  -> "events:token"  / "events:user"
// Signing in or out of one product never touches the other. Sessions
// saved by the old combined login ("token" / "user") are migrated to
// Moments once, then the legacy keys are removed.

export function normalizeProduct(product) {
  return product === "events" ? "events" : "moments";
}

function authKeys(product) {
  const p = normalizeProduct(product);
  return { token: `${p}:token`, user: `${p}:user` };
}

// PINs are never persisted in the browser. Older builds saved them
// under "moments:pin:<galleryId>"; purge any leftovers whenever auth
// state is touched (load, login, logout, 401).
function purgeStoredPins() {
  try {
    const keys = [];
    for (let i = 0; i < localStorage.length; i++) {
      const k = localStorage.key(i);
      if (k && k.startsWith("moments:pin:")) keys.push(k);
    }
    keys.forEach((k) => localStorage.removeItem(k));
  } catch {
    /* storage unavailable */
  }
}

function migrateLegacyAuth() {
  purgeStoredPins();
  try {
    const legacyToken = localStorage.getItem("token");
    const legacyUser = localStorage.getItem("user");
    if (legacyToken && !localStorage.getItem("moments:token")) {
      localStorage.setItem("moments:token", legacyToken);
      if (legacyUser && !localStorage.getItem("moments:user")) {
        localStorage.setItem("moments:user", legacyUser);
      }
    }
    if (legacyToken) localStorage.removeItem("token");
    if (legacyUser) localStorage.removeItem("user");
  } catch {
    /* storage unavailable — treat as signed out */
  }
}

export function getToken(product = "moments") {
  if (typeof window === "undefined") return null;
  migrateLegacyAuth();
  try {
    return localStorage.getItem(authKeys(product).token);
  } catch {
    return null;
  }
}

export function getUser(product = "moments") {
  if (typeof window === "undefined") return null;
  migrateLegacyAuth();
  try {
    const raw = localStorage.getItem(authKeys(product).user);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

export function saveAuth(token, user, product = "moments") {
  migrateLegacyAuth();
  const keys = authKeys(product);
  localStorage.setItem(keys.token, token);
  localStorage.setItem(keys.user, JSON.stringify(user));
}

export function clearAuth(product = "moments") {
  migrateLegacyAuth();
  purgeStoredPins();
  const keys = authKeys(product);
  try {
    localStorage.removeItem(keys.token);
    localStorage.removeItem(keys.user);
  } catch {
    /* storage unavailable */
  }
}

export function authHeaders(product = "moments") {
  const t = getToken(product);
  return t ? { Authorization: `Bearer ${t}` } : {};
}

// Which product's session a request belongs to. Events admin calls
// use the Events token; everything else (gallery admin, public
// gallery/event guest calls) uses the Moments token. Auth calls pass
// their product explicitly, since /api/auth/* is shared.
export function productForPath(path) {
  return path.includes("/admin/events") || path.includes("/admin/event-media")
    ? "events"
    : "moments";
}

// ---------- core request helper ----------

// Safari/WebKit (Mac Dock PWA + iOS): fewer parallel large PUTs and
// a longer stall window. WebKit reports upload progress sparsely and
// a Mac/iPhone uplink shared by 6 originals can leave one file with
// no progress event long enough to look dead; aborting/restarting
// then makes congestion and memory pressure worse.
export function isWebKitLike() {
  if (typeof navigator === "undefined") return false;
  const ua = navigator.userAgent || "";
  const ios = /iP(hone|ad|od)/.test(ua) ||
    (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  const safari = /Safari\//.test(ua) && !/Chrome\/|Chromium\/|CriOS\/|FxiOS\/|EdgiOS\//.test(ua);
  return ios || safari;
}
export function isIOSLike() {
  if (typeof navigator === "undefined") return false;
  return /iP(hone|ad|od)/.test(navigator.userAgent || "") ||
    (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
}

async function api(path, { method = "GET", body, formData, product, headers: extraHeaders } = {}) {
  assertNotDemo();
  const resolvedProduct = product || productForPath(path);
  // Admin token is opt-in by route: only admin/account endpoints
  // receive it. Guest/public calls (gallery/event unlock, search,
  // login) must never carry the photographer credential.
  const needsAuth =
    path.startsWith("/api/admin/") ||
    path.startsWith("/api/auth/me") ||
    path.startsWith("/api/auth/change-password") ||
    path.startsWith("/api/auth/logout-all");
  const headers = {
    ...(needsAuth ? authHeaders(resolvedProduct) : {}),
    ...(extraHeaders || {}),
  };
  let payload;
  if (formData) {
    payload = formData; // browser sets multipart boundary automatically
  } else if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }

  const requestId =
    typeof crypto !== "undefined" && crypto.randomUUID
      ? crypto.randomUUID().replace(/-/g, "")
      : `${Date.now().toString(16)}${Math.random().toString(16).slice(2, 18)}`;
  headers["X-Request-Id"] = requestId;
  let res;
  // Safari can leave a cross-origin fetch pending far beyond the
  // API's own limit (sleep/wake, PWA resume, flaky Wi-Fi), which
  // looked like delete/upload buttons hanging forever. Bound every
  // request; retry once only for idempotent GET/DELETE.
  const timeoutMs = method === "DELETE" ? 45000 : method === "GET" ? 30000 : 60000;
  const doFetch = async () => {
    const controller = typeof AbortController !== "undefined" ? new AbortController() : null;
    const timer = controller ? setTimeout(() => controller.abort(), timeoutMs) : null;
    try {
      return await fetch(`${API_URL}${path}`, {
        method, headers, body: payload,
        ...(controller ? { signal: controller.signal } : {}),
      });
    } finally { if (timer) clearTimeout(timer); }
  };
  try {
    try { res = await doFetch(); }
    catch (firstErr) {
      // Gallery/folder/event deletes are idempotent tombstones
      // (202 + async purge; repeat re-queues), so retry is safe.
      const retryable = method === "GET" || method === "DELETE";
      if (!retryable) throw firstErr;
      await new Promise((r) => setTimeout(r, 800));
      res = await doFetch();
    }
  } catch (networkErr) {
    // Offline / DNS / gateway unreachable: report once (deduped in
    // errorReporting), then preserve the original failure for the UI.
    if (path !== "/api/client-errors") {
      reportClientError({
        type: "api_network_error",
        message: `${method} ${path.split("?")[0]} network failure`,
        stack: networkErr?.stack || "",
        requestId,
      });
    }
    networkErr.requestId = requestId;
    if (networkErr?.name !== "AbortError" && networkErr?.code !== "DEMO_MODE") {
      const err = new Error("Could not reach the server — check your internet and try again.");
      err.requestId = requestId; err.code = "network_error"; throw err;
    }
    if (networkErr?.name === "AbortError") {
      const err = new Error("Connection timed out — check your internet and try again.");
      err.requestId = requestId; err.code = "timeout"; throw err;
    }
    throw networkErr;
  }

  // API Gateway returns {"message":"Internal Server Error"} when
  // the Lambda times out/crashes; one GET retry rides out a cold
  // start / transient timeout instead of showing 0 photos.
  // Media pages retry in fetchMediaPageWithRetry (bounded, Retry-After);
  // a second retry layer here multiplied the storm.
  if (!res.ok && res.status >= 500 && method === "GET" &&
      !path.includes("/media")) {
    await new Promise((r) => setTimeout(r, 900));
    try { res = await doFetch(); } catch { /* keep first response */ }
  }
  const text = await res.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = null;
  }

  if (!res.ok) {
    // Expired/revoked admin session: drop the stored token/user and
    // any legacy persisted PINs. Guest unlock/search 401s (wrong PIN)
    // carry no admin Authorization header and never clear admin auth.
    if (
      res.status === 401 &&
      headers.Authorization &&
      (path.startsWith("/api/admin/") || path.startsWith("/api/auth/me"))
    ) {
      clearAuth(resolvedProduct);
    }
    let msg =
      (data && (data.message || data.error)) || `Request failed (${res.status})`;
    if (msg === "Internal Server Error")
      msg = "Server busy — please retry in a few seconds.";
    const err = new Error(msg);
    err.status = res.status;
    err.data = data;
    err.retryAfter = data?.retry_after ?? null;
    err.code = data?.code || null;
    err.requestId = data?.request_id || res.headers.get("X-Request-Id") || requestId;
    if (res.status >= 500 && path !== "/api/client-errors") {
      reportClientError({
        type: "api_5xx",
        message: `${method} ${path.split("?")[0]} returned ${res.status}`,
        status: res.status,
        requestId: err.requestId,
      });
    }
    throw err;
  }
  return data;
}

// ---------- PIN lockout persistence ----------
// Server is authoritative (status endpoints return locked /
// retry_after / retry_until); localStorage only bridges the gap so
// a refresh instantly shows the countdown before/without the
// status response. Keyed per product + slug.
const pinLockKey = (kind, slug) => `dknott:pin-lock:${kind}:${slug}`;

export function readPinLockSeconds(kind, slug) {
  if (!slug || typeof window === "undefined") return 0;
  try {
    const until = Number(localStorage.getItem(pinLockKey(kind, slug)) || 0);
    const secs = Math.ceil((until - Date.now()) / 1000);
    if (secs <= 0) {
      localStorage.removeItem(pinLockKey(kind, slug));
      return 0;
    }
    return secs;
  } catch {
    return 0;
  }
}

export function savePinLock(kind, slug, retryAfter, retryUntil) {
  if (!slug) return 0;
  const until = retryUntil
    ? Number(retryUntil) * 1000
    : Date.now() + Number(retryAfter || 0) * 1000;
  const secs = Math.max(0, Math.ceil((until - Date.now()) / 1000));
  try {
    if (secs > 0) localStorage.setItem(pinLockKey(kind, slug), String(until));
    else localStorage.removeItem(pinLockKey(kind, slug));
  } catch {
    /* private mode — server status still re-locks on load */
  }
  return secs;
}

export function clearPinLock(kind, slug) {
  try {
    localStorage.removeItem(pinLockKey(kind, slug));
  } catch {
    /* ignore */
  }
}

// Apply a server status payload ({locked, retry_after, retry_until}
// at top level or nested). Server wins over any local value: an
// unlocked server response clears the local countdown.
export function applyServerPinLock(kind, slug, payload) {
  const src =
    payload?.locked !== undefined
      ? payload
      : payload?.gallery?.locked !== undefined
        ? payload.gallery
        : payload?.event?.locked !== undefined
          ? payload.event
          : null;
  if (!src) return readPinLockSeconds(kind, slug);
  if (!src.locked) {
    clearPinLock(kind, slug);
    return 0;
  }
  return savePinLock(kind, slug, src.retry_after, src.retry_until);
}

// ---------- auth ----------

// Public signup is closed (invite-only); no signup client call.

export const login = (email, password, product = "moments") =>
  api("/api/auth/login", {
    method: "POST",
    product: normalizeProduct(product),
    body: { email, password, product: normalizeProduct(product) },
  });

export const updateMe = (fields, product = "moments") =>
  api("/api/auth/me", {
    method: "PATCH",
    product: normalizeProduct(product),
    body: fields,
  });

export const fetchMe = (product = "moments") =>
  api(`/api/auth/me?product=${normalizeProduct(product)}`, {
    product: normalizeProduct(product),
  });

// ---------- couple's gallery (passcode-only, no account) ----------

// Gallery unlock tokens live in sessionStorage (per gallery slug) —
// closing the tab forgets the passcode.
export function getGalleryToken(slug) {
  if (typeof window === "undefined") return null;
  try {
    return sessionStorage.getItem(`gallery-token:${slug}`);
  } catch {
    return null;
  }
}

export function saveGalleryToken(slug, token) {
  try {
    sessionStorage.setItem(`gallery-token:${slug}`, token);
  } catch {
    /* ignore */
  }
}

export function clearGalleryToken(slug) {
  try {
    sessionStorage.removeItem(`gallery-token:${slug}`);
  } catch {
    /* ignore */
  }
}

// Public info only: gallery name + media count. No media URLs, no passcode hint.
export const getGalleryPublic = (slug) =>
  api(`/api/gallery/${encodeURIComponent(slug)}`);

// Verify the passcode -> { token, expires_in_hours, gallery }.
export const unlockGallery = (slug, passcode) =>
  api(`/api/gallery/${encodeURIComponent(slug)}/unlock`, {
    method: "POST",
    body: { passcode },
  });

// Media lists are paginated server-side (200/page, cursor): one
// full-list response exceeded Lambda's 6 MB payload limit on big
// galleries -> HTTP 500, albums showing 0 (28 Dec 2026).
//
// Progressive loading (1 Jan 2027, 1,749-photo gallery showed only
// skeleton tiles): callers pass onPage and render page one as soon
// as it lands; remaining pages append in the background instead of
// blocking the whole grid on 9 sequential requests. Each page
// retries 429/502/503/network with backoff (photos-busy throttle),
// and a page that still fails throws with `partialMedia` attached
// so already-loaded tiles stay on screen behind a Retry banner
// instead of blanking. UI render caps (Show more) keep DOM light.
const MEDIA_PAGE_LIMIT = 200;
const MEDIA_MAX_PAGES = 100; // 20,000 photos safety bound

const mediaSleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function fetchMediaPageWithRetry(fetchPage, cursor) {
  for (let attempt = 0; ; attempt += 1) {
    try {
      return await fetchPage(cursor);
    } catch (err) {
      const retryable =
        [429, 502, 503].includes(err?.status) ||
        err?.code === "photos_busy" ||
        err?.code === "network_error" || err?.code === "timeout" ||
        err instanceof TypeError; // network drop / gateway reset
      if (!retryable || attempt >= 2) throw err;
      const retryAfterMs = Math.min(
        10000, Math.max(0, Number(err?.retryAfter || 0) * 1000));
      await mediaSleep(Math.max(
        retryAfterMs, 1500 * (attempt + 1) * (attempt + 1)));
    }
  }
}

async function fetchAllMediaPages(fetchPage, onPage) {
  let cursor = null;
  let first = null;
  const media = [];
  const seen = new Set();
  try {
    for (let page = 0; page < MEDIA_MAX_PAGES; page++) {
      const data = await fetchMediaPageWithRetry(fetchPage, cursor);
      if (!first) first = data;
      for (const item of data?.media || []) {
        if (item?.id && seen.has(item.id)) continue; // upload shift
        if (item?.id) seen.add(item.id);
        media.push(item);
      }
      cursor = data?.pagination?.next_cursor || null;
      if (onPage) {
        onPage({
          ...(first || {}),
          media: [...media],
          pageMedia: data?.media || [],
          pagination: data?.pagination || null,
          counts: data?.counts || first?.counts || null,
          complete: !cursor,
        });
      }
      if (!cursor) break;
    }
  } catch (err) {
    // Keep whatever loaded: caller renders partial tiles + Retry.
    err.partialMedia = media;
    err.partialData = first;
    throw err;
  }
  return { ...(first || {}), media };
}

const pageQuery = (cursor, folder) =>
  `?limit=${MEDIA_PAGE_LIMIT}` +
  (cursor ? `&cursor=${encodeURIComponent(cursor)}` : "") +
  (folder && folder !== "All"
    ? `&folder=${encodeURIComponent(folder)}`
    : "");

// Media list — needs the gallery token (NOT the user login token).
async function getGalleryMediaPage(slug, token, cursor, folder) {
  assertNotDemo();
  const res = await fetch(
    `${API_URL}/api/gallery/${encodeURIComponent(slug)}/media${pageQuery(cursor, folder)}`,
    { headers: { Authorization: `Bearer ${token}` } }
  );
  const text = await res.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = null;
  }
  if (!res.ok) {
    if (res.status === 401) clearGalleryToken(slug);
    const err = new Error(
      (data && (data.message || data.error)) || `Request failed (${res.status})`
    );
    err.status = res.status;
    err.code = data?.code || null;
    err.retryAfter = data?.retry_after ??
      res.headers.get("Retry-After") ?? null;
    throw err;
  }
  return data;
}

export const getGalleryMedia = (slug, token, options = {}) =>
  fetchAllMediaPages(
    (cursor) => getGalleryMediaPage(slug, token, cursor, options.folder),
    options.onPage);

// ---------- admin: couple's galleries ----------

export const listGalleries = () => api("/api/admin/galleries");

export const createGallery = (name) =>
  api("/api/admin/galleries", { method: "POST", body: { name } });

export const deleteGallery = (galleryId, confirm) =>
  api(`/api/admin/galleries/${encodeURIComponent(galleryId)}`, {
    method: "DELETE", body: { confirm },
  });

export const galleryDeleteStatus = (galleryId) =>
  api(`/api/admin/galleries/${encodeURIComponent(galleryId)}/delete-status`);

export const setGalleryPasscode = (galleryId, passcode, extra = {}) =>
  api(`/api/admin/galleries/${encodeURIComponent(galleryId)}/passcode`, {
    method: "PUT",
    body: { ...(passcode !== undefined ? { passcode } : {}), ...extra },
  });

export const getGallerySettings = (galleryId) =>
  api(`/api/admin/galleries/${encodeURIComponent(galleryId)}/settings`);

export const updateGallerySettings = (galleryId, fields) =>
  api(`/api/admin/galleries/${encodeURIComponent(galleryId)}/settings`, {
    method: "PATCH", body: fields,
  });

export const createGalleryFolder = (galleryId, name) =>
  api(`/api/admin/galleries/${encodeURIComponent(galleryId)}/folders`, {
    method: "POST", body: { name },
  });

export const deleteGalleryFolder = (galleryId, folder, confirm) =>
  api(`/api/admin/galleries/${encodeURIComponent(galleryId)}/folder`, {
    method: "DELETE", body: { folder, confirm },
  });

export const renameGalleryFolder = (galleryId, folder, newName) =>
  api(`/api/admin/galleries/${encodeURIComponent(galleryId)}/folder/rename`, {
    method: "PATCH", body: { folder, new_name: newName },
  });

export const setAlbumLock = (galleryId, folder, locked) =>
  api(`/api/admin/galleries/${encodeURIComponent(galleryId)}/folder/lock`, {
    method: "POST", body: { folder, locked },
  });

export const setAlbumCover = (galleryId, folder, mediaId) =>
  api(`/api/admin/galleries/${encodeURIComponent(galleryId)}/folder/cover`, {
    method: "PUT", body: { folder, media_id: mediaId },
  });

export const albumDownloadList = (galleryId, folder) =>
  api(`/api/admin/galleries/${encodeURIComponent(galleryId)}/folder/download?folder=${encodeURIComponent(folder)}`);

// Chunk bulk delete/move (10/call): one 500-id call deletes S3 objects
// sequentially inside a 29s API Lambda and times out on Safari,
// leaving the UI unsure what was deleted. 25/call stays bounded.
export async function bulkGalleryMedia(galleryId, action, mediaIds, folder) {
  const ids = [...(mediaIds || [])];
  let done = 0;
  for (let i = 0; i < ids.length; i += 10) {
    const data = await api(
      `/api/admin/galleries/${encodeURIComponent(galleryId)}/media/bulk`,
      { method: "POST", body: { action, media_ids: ids.slice(i, i + 10), folder } }
    );
    done += data?.done ?? Math.min(10, ids.length - i);
  }
  return { ok: true, done };
}

export const reorderGalleryMedia = (galleryId, mediaIds) =>
  api(`/api/admin/galleries/${encodeURIComponent(galleryId)}/media/order`, {
    method: "PUT", body: { media_ids: mediaIds },
  });

export async function submitGalleryVisitor(slug, token, visitor) {
  assertNotDemo();
  const res = await fetch(`${API_URL}/api/gallery/${encodeURIComponent(slug)}/visitor`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: JSON.stringify(visitor),
  });
  const data = await res.json().catch(() => null);
  if (!res.ok) throw new Error(data?.error || `Request failed (${res.status})`);
  return data;
}

// Server-side bulk ZIP: POST starts/reattaches one build in the
// backend (whole album/gallery in a single ZIP, no part files);
// GET polls progress and returns the presigned download URL when
// ready. Both need the gallery PIN token; the backend derives
// originals-vs-optimized from that token's role.
async function galleryZipRequest(slug, token, path, options = {}) {
  assertNotDemo();
  const res = await fetch(
    `${API_URL}/api/gallery/${encodeURIComponent(slug)}${path}`,
    {
      ...options,
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${token}`,
        ...(options.headers || {}),
      },
    }
  );
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    if (res.status === 401) clearGalleryToken(slug);
    const err = new Error(
      (data && (data.message || data.error)) || `Request failed (${res.status})`
    );
    err.status = res.status;
    err.code = data?.code || "";
    throw err;
  }
  return data;
}

export const startGalleryZip = (slug, token, { kind = "photo", album = null } = {}) =>
  galleryZipRequest(slug, token, "/zip", {
    method: "POST",
    body: JSON.stringify({ kind, album }),
  });

export const getGalleryZipStatus = (slug, token, jobId) =>
  galleryZipRequest(slug, token, `/zip/${encodeURIComponent(jobId)}`);

export function countGalleryDownload(slug, token) {
  if (isDemoMode()) return;
  fetch(`${API_URL}/api/gallery/${encodeURIComponent(slug)}/download-count`, {
    method: "POST", headers: { Authorization: `Bearer ${token}` },
  }).catch(() => {});
}

export const setGalleryCover = (galleryId, mediaId, crop) =>
  api(`/api/admin/galleries/${encodeURIComponent(galleryId)}/cover`, {
    method: "PUT",
    body: crop === undefined ? { media_id: mediaId } : { media_id: mediaId, crop },
  });

export const renameGallery = (galleryId, name) =>
  api(`/api/admin/galleries/${encodeURIComponent(galleryId)}/rename`, {
    method: "PUT",
    body: { name },
  });

export const setMediaWatermark = (mediaId, settings) =>
  api(`/api/admin/gallery-media/${encodeURIComponent(mediaId)}/watermark`, {
    method: "PUT",
    // {size, position, opacity, logo_override} — ve.ai per-photo
    // controls; omitted fields keep the photo's stored values.
    body: settings || {},
  });

export const setMediaEdit = (mediaId, edit, size, position, logoOverride) =>
  api(`/api/admin/gallery-media/${encodeURIComponent(mediaId)}/edit`, {
    method: "PUT", body: { edit, size, position, logo_override: logoOverride },
  });

export const setGalleryWatermark = (galleryId, size, position) =>
  api(`/api/admin/galleries/${encodeURIComponent(galleryId)}/watermark`, {
    method: "PUT",
    body: { size, position },
  });

export const listGalleryMedia = (galleryId, options = {}) =>
  fetchAllMediaPages(
    (cursor) => api(
      `/api/admin/galleries/${encodeURIComponent(galleryId)}/media${pageQuery(cursor, options.folder)}`),
    options.onPage);

// One bounded page only (processing poll): merging page one +
// gallery-wide counts keeps tiles live without re-fetching every
// page of a 1,749-photo gallery every 2.5 seconds.
export const listGalleryMediaPage = (galleryId) =>
  fetchMediaPageWithRetry(
    () => api(
      `/api/admin/galleries/${encodeURIComponent(galleryId)}/media${pageQuery(null)}`),
    null);

export const dismissGalleryReupload = (galleryId, entries) =>
  api(`/api/admin/galleries/${encodeURIComponent(galleryId)}/reupload-dismiss`, {
    method: "POST",
    body: { entries },
  });

export const reprocessGalleryMedia = (mediaId) =>
  api(`/api/admin/gallery-media/${encodeURIComponent(mediaId)}/reprocess`, { method: "POST" });

export const reprocessFailedGalleryMedia = (galleryId, folder, excludeIds) =>
  api(`/api/admin/galleries/${encodeURIComponent(galleryId)}/media/reprocess-failed`, {
    method: "POST",
    body: { folder: folder || "All", limit: 25, exclude_ids: excludeIds || [] },
  });

export const deleteGalleryMedia = async (mediaId) => {
  try { return await api(`/api/admin/gallery-media/${encodeURIComponent(mediaId)}`, { method: "DELETE" }); }
  catch (err) { if (err?.status === 404) return { ok: true, already_deleted: true }; throw err; }
};

// WhatsApp/copy share link on the pretty site domain: /g/<slug>
// (events /e/<slug>) is rewritten by Vercel (frontend/vercel.json) to
// the backend OG page — crawlers get the per-gallery preview image,
// humans are redirected to the gallery. Never share the raw
// execute-api URL. Origin-aware so local/preview builds share their
// own host; falls back to the production domain off-browser.
// Seeded studio contact: WhatsApp share shows this when gallery and
// account contact are both empty. Editable in admin account settings.
export const DEFAULT_CONTACT_NUMBER = "+919110708256";

export const SITE_URL = (
  process.env.NEXT_PUBLIC_SITE_URL || "https://dknott.dknottphotography.in"
).replace(/\/+$/, "");

const siteOrigin = () =>
  typeof window !== "undefined" && window.location?.origin
    ? window.location.origin
    : SITE_URL;

export const galleryShareUrl = (slug) =>
  `${siteOrigin()}/g/${encodeURIComponent(slug)}`;

export const eventShareUrl = (slug) =>
  `${siteOrigin()}/e/${encodeURIComponent(slug)}`;

// Parse whatever a guest pastes into an entry box: the pretty share
// links actually sent to guests (/g/<slug>, /e/<slug>), the long
// query forms (?gallery=, ?event=, ?slug=, /couple-gallery?…,
// /event?…), a bare path, or a raw code. Returns
// { type: "gallery" | "event" | null, slug, album } — type is null
// for a raw code, where the caller decides which product it is.
const safeDecode = (v) => {
  try { return decodeURIComponent(v); } catch { return v; }
};

export function parseGuestLink(text) {
  const t = String(text || "").trim();
  if (!t) return null;
  let url = null;
  try {
    url = new URL(t);
  } catch {
    try {
      url = new URL(t, "https://placeholder.invalid");
    } catch {
      url = null;
    }
  }
  if (url && (t.includes("/") || t.includes("?") || t.includes("."))) {
    const album = url.searchParams.get("album") || "";
    const gallery =
      url.searchParams.get("gallery") ||
      (url.pathname.match(/^\/g\/([^/]+)\/?$/) || [])[1];
    if (gallery)
      return { type: "gallery", slug: safeDecode(gallery).toLowerCase(), album };
    const event =
      url.searchParams.get("event") ||
      url.searchParams.get("slug") ||
      (url.pathname.match(/^\/e\/([^/]+)\/?$/) || [])[1];
    if (event)
      return { type: "event", slug: safeDecode(event).toLowerCase(), album: "" };
    return null;
  }
  if (/^[a-z0-9][a-z0-9-]{1,79}$/i.test(t))
    return { type: null, slug: t.toLowerCase(), album: "" };
  return null;
}

// Stable event DP/cover image (same image WhatsApp previews use).
// Public info carries no media URLs, so guests load cover from here.
export const eventCoverUrl = (slug, version) =>
  isDemoMode() || !slug
    ? ""
    : `${API_URL}/api/events/${encodeURIComponent(slug)}/share.jpg${version ? `?v=${encodeURIComponent(version)}` : ""}`;

// Absolute URL of a gallery's QR code image (encodes the direct
// gallery link — QR stays direct, no OG redirect hop).
export const galleryQrUrl = (slug) =>
  isDemoMode()
    ? ""
    : `${API_URL}/api/gallery/${encodeURIComponent(slug)}/qr.png`;

// Stable watermarked DP image for a gallery (branded card only when
// no ready photo / offline) — same image WhatsApp previews use.
// version (cover_media_id) busts the 1h cache when DP changes; the
// presigned cover_url expires, this never does.
export const galleryCoverUrl = (slug, version) =>
  isDemoMode() || !slug
    ? ""
    : `${API_URL}/api/gallery/${encodeURIComponent(slug)}/share.jpg${version ? `?v=${encodeURIComponent(version)}` : ""}`;

/**
 * Upload gallery photos/videos directly to S3, 10 files in parallel
 * with aggregate progress. Flow per batch of files:
 *   1. POST .../media/presign  -> one presigned S3 PUT URL per file
 *   2. PUT each file straight to S3 (XHR, so progress + cancel work;
 *      the file bytes never pass through Lambda/API Gateway)
 *   3. POST .../media/complete -> registers the uploaded media; the
 *      backend then builds watermarked previews asynchronously, so a
 *      returned photo may have status "processing" and empty URLs
 *      until its preview is ready.
 * Batches are presigned just before use so presigned URLs cannot
 * expire while a long queue of large files uploads.
 * Resolves with { media, gallery_media_count, errors, cancelled? }.
 * Per-file failures land in `errors` and the rest still upload;
 * gallery_media_count is null when no batch completed (count unknown,
 * caller should keep its previous count).
 */
const uploadBatchSize = () => (isWebKitLike() ? 6 : 20); // presigned URLs must not expire in queue
// 6 parallel PUTs: 10 large originals saturate a home uplink so
// some files get no bytes for 30s+ and falsely "stall" (RSR_2013,
// 28 Dec 2026); aborting+restarting them makes congestion worse.
const uploadConcurrency = () => (isWebKitLike() ? 3 : 6);

// M-10: one pre-queue format policy for every uploader. Backend
// allowlist/magic-byte checks remain authoritative.
export const GALLERY_UPLOAD_ACCEPT =
  ".jpg,.jpeg,.png,.webp,.gif,.mp4,.mov,.webm,.m4v," +
  "image/jpeg,image/png,image/webp,image/gif," +
  "video/mp4,video/quicktime,video/webm,video/x-m4v";
export const EVENT_UPLOAD_ACCEPT =
  ".jpg,.jpeg,.png,.heic,.heif,.cr2,.cr3,.nef,.arw,.dng,.raf,.orf,.rw2," +
  "image/jpeg,image/png,image/heic,image/heif";
const GALLERY_IMAGE_EXTS = new Set(["jpg", "jpeg", "png", "webp", "gif"]);
const GALLERY_VIDEO_EXTS = new Set(["mp4", "mov", "webm", "m4v"]);
const EVENT_IMAGE_EXTS = new Set(["jpg", "jpeg", "png"]);
const HEIC_EXTS = new Set(["heic", "heif", "hif"]);
const RAW_EXTS = new Set([
  "cr2", "cr3", "nef", "nrw", "arw", "dng", "raf", "orf", "rw2",
  "pef", "srw", "x3f", "iiq", "3fr", "erf", "kdc", "dcr", "mos", "mrw",
]);
const fileExtension = (file) => {
  const name = String(file?.name || "");
  const dot = name.lastIndexOf(".");
  return dot >= 0 ? name.slice(dot + 1).toLowerCase() : "";
};

export function filterUploadFiles(files, kind = "gallery") {
  const accepted = [];
  const skipped = [];
  for (const file of [...(files || [])]) {
    const ext = fileExtension(file);
    const type = String(file?.type || "").toLowerCase();
    if (HEIC_EXTS.has(ext) || /heic|heif/.test(type)) {
      skipped.push({ file, reason: "heic" });
    } else if (RAW_EXTS.has(ext)) {
      skipped.push({ file, reason: "raw" });
    } else if (kind === "event") {
      if (EVENT_IMAGE_EXTS.has(ext)) accepted.push(file);
      else skipped.push({ file, reason: "unsupported" });
    } else if (GALLERY_IMAGE_EXTS.has(ext) || GALLERY_VIDEO_EXTS.has(ext)) {
      accepted.push(file);
    } else {
      skipped.push({ file, reason: "unsupported" });
    }
  }
  const count = (reason) => skipped.filter((x) => x.reason === reason).length;
  const messages = [];
  if (count("heic")) messages.push(
    `${count("heic")} HEIC/HEIF file(s) skipped — export as JPG first` +
    (kind === "event"
      ? " (face matching needs JPEG/PNG)."
      : " (iPhone: Settings → Camera → Formats → Most Compatible)."));
  if (count("raw")) messages.push(
    `${count("raw")} RAW file(s) skipped — export as JPG first.`);
  if (count("unsupported")) messages.push(
    kind === "event"
      ? `${count("unsupported")} file(s) skipped — event photos must be JPEG or PNG.`
      : `${count("unsupported")} unsupported file(s) skipped — use JPG, PNG, WebP, GIF, MP4, MOV, WebM or M4V.`);
  return { accepted, skipped, message: messages.join(" ") };
}
export const filterGalleryUploadFiles = (files) =>
  filterUploadFiles(files, "gallery");
export const filterEventUploadFiles = (files) =>
  filterUploadFiles(files, "event");

// Duplicate report: uploads finish first. The admin report is
// fetched quietly afterwards; no hashing or duplicate check runs
// in the upload critical path.
export const getGalleryDuplicates = (galleryId, limit = 20, offset = 0) =>
  api(`/api/admin/galleries/${encodeURIComponent(galleryId)}/duplicates?limit=${limit}&offset=${offset}`);

export const dismissGalleryDuplicateGroup = (galleryId, signature) =>
  api(`/api/admin/galleries/${encodeURIComponent(galleryId)}/duplicates/dismiss`, {
    method: "POST",
    body: { signature },
  });

export const getEventDuplicates = (eventId, limit = 20, offset = 0) =>
  api(`/api/admin/events/${encodeURIComponent(eventId)}/duplicates?limit=${limit}&offset=${offset}`);

export const dismissEventDuplicateGroup = (eventId, signature) =>
  api(`/api/admin/events/${encodeURIComponent(eventId)}/duplicates/dismiss`, {
    method: "POST",
    body: { signature },
  });

export const isTransientUploadError = (err) => {
  const status = err?.status || 0;
  return !status || status === 429 || status >= 500;
};
const retryDelayMs = (attempt) =>
  800 * 2 ** attempt + Math.floor(Math.random() * 251);

export function matchUploadJobs(batch, uploads, errors) {
  const jobs = [];
  const used = new Set();
  for (const upload of uploads || []) {
    const idx = upload?.client_index;
    if (!Number.isInteger(idx) || idx < 0 || idx >= batch.length ||
        used.has(idx)) {
      errors.push(
        `${upload?.filename || "File"}: upload matching failed — ` +
        "please retry this file.");
      continue;
    }
    used.add(idx);
    jobs.push({ file: batch[idx], upload });
  }
  return jobs;
}

export async function completeUploadWithRetry(path, mediaIds) {
  let lastErr = null;
  for (let attempt = 0; attempt < 4; attempt++) {
    try {
      return await api(path, {
        method: "POST", body: { media_ids: mediaIds },
      });
    } catch (err) {
      lastErr = err;
      if (!isTransientUploadError(err) || attempt === 3) throw err;
      await sleep(retryDelayMs(attempt));
    }
  }
  throw lastErr;
}

function uploadErrorText(err, fallbackName) {
  if (!err) return fallbackName ? `${fallbackName}: upload failed` : "Upload failed";
  if (typeof err === "string") return err;
  const name = err.filename || err.file || fallbackName;
  const msg = err.error || err.message || "upload failed";
  return name ? `${name}: ${msg}` : msg;
}

// PUT one file to its presigned S3 URL. Resolves "ok" | "cancelled",
// rejects with an Error for this file only.
function putFileToS3Once(file, upload, report, hooks) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("PUT", upload.upload_url);
    // Exactly the headers the URL was signed with — nothing else,
    // and no Authorization header (S3 rejects mismatched signatures).
    for (const [name, value] of Object.entries(upload.headers || {})) {
      xhr.setRequestHeader(name, value);
    }
    if (hooks && hooks.onXhr) hooks.onXhr(xhr, upload);
    // Stall detection: no progress bytes for 90s -> abort; the
    // rejection is transient, so putFileToS3 retries with backoff.
    // 90s (not 30s): slow/shared uplinks starve individual files.
    // A fully-sent file waiting on S3's response is never stalled.
    let lastLoaded = 0;
    let lastProgressAt = Date.now();
    let stalled = false;
    const stallTimer = setInterval(() => {
      if (lastLoaded < file.size && Date.now() - lastProgressAt >= (isWebKitLike() ? 180000 : 90000)) {
        stalled = true;
        clearInterval(stallTimer);
        try { xhr.abort(); } catch { /* already done */ }
      }
    }, 5000);
    const stopStallTimer = () => { clearInterval(stallTimer); if (responseTimer) clearTimeout(responseTimer); document.removeEventListener?.("visibilitychange", onVisible); };
    const onVisible = () => { if (document.visibilityState === "visible") lastProgressAt = Date.now(); };
    document.addEventListener?.("visibilitychange", onVisible);
    // Response-wait guard: fully sent but S3 reply lost (iOS
    // sleep/wake, network switch) must not hang forever; retry is
    // safe via If-None-Match 412 = already landed.
    let responseTimer = null;
    const armResponseTimer = () => {
      if (responseTimer) return;
      responseTimer = setTimeout(() => { stalled = true; try { xhr.abort(); } catch {} }, 120000);
    };
    xhr.upload.onprogress = (e) => {
      if (e.loaded > lastLoaded) {
        lastLoaded = e.loaded;
        lastProgressAt = Date.now();
      }
      if (e.loaded >= file.size) armResponseTimer();
      report(file, e.loaded, e.lengthComputable ? e.total : file.size);
    };
    xhr.upload.onload = () => armResponseTimer();
    xhr.onabort = () => {
      stopStallTimer();
      if (!stalled) { resolve("cancelled"); return; }
      reportClientError({ type: "s3_upload_stalled", message: "Direct storage upload stalled (no progress)" });
      const err = new Error(`${file.name}: upload stalled — retrying.`);
      err.stalled = true; // no .status -> treated as transient/retryable
      reject(err);
    };
    xhr.onload = () => {
      stopStallTimer();
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve("ok");
      } else if (xhr.status === 412) {
        // If-None-Match: object already landed (earlier attempt
        // succeeded, response was lost) — that is success.
        resolve("ok");
      } else {
        // S3 errors are XML: <Error><Code>..</Code><Message>..</Message>
        const m = /<Message>([^<]+)<\/Message>/.exec(xhr.responseText || "");
        reportClientError({
          type: "s3_upload_error",
          message: `Direct storage upload returned ${xhr.status}`,
          status: xhr.status,
        });
        const err = new Error(
          `${file.name}: storage rejected the upload (HTTP ${xhr.status}${m ? ` — ${m[1]}` : ""})`
        );
        err.status = xhr.status;
        reject(err);
      }
    };
    xhr.onerror = () => {
      stopStallTimer();
      reportClientError({ type: "s3_upload_network_error", message: "Direct storage upload network failure" });
      reject(new Error(`${file.name}: upload failed — check your connection.`));
    };
    xhr.ontimeout = () => {
      stopStallTimer();
      reportClientError({ type: "s3_upload_timeout", message: "Direct storage upload timed out" });
      reject(new Error(`${file.name}: upload timed out — try again.`));
    };
    report(file, 0, file.size);
    xhr.send(file);
  });
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// Resumable-enough upload: transient network/5xx/429 PUT failures
// retry with jittered backoff (same presigned URL, If-None-Match
// makes a replay after a lost success response return 412 = ok).
// M-11: one 403 (expired URL after sleep) refreshes the same media
// record once. Other permanent 4xx fail immediately.
export async function putFileToS3(file, upload, report, hooks, refreshUpload) {
  let current = upload;
  let refreshed = false;
  let attempt = 0;
  while (true) {
    if (hooks && hooks.isCancelled && hooks.isCancelled()) return "cancelled";
    if (hooks && hooks.isUploadCancelled &&
        hooks.isUploadCancelled(current, file)) return "cancelled";
    try {
      return await putFileToS3Once(file, current, report, hooks);
    } catch (err) {
      if (err?.status === 403 && refreshUpload && !refreshed) {
        refreshed = true;
        let fresh;
        try {
          fresh = await refreshUpload(current);
        } catch (refreshErr) {
          const wrapped = new Error(
            `${file.name}: upload link expired and could not be refreshed` +
            ` (${refreshErr.message || "please retry"}).`);
          wrapped.status = refreshErr.status || err.status;
          throw wrapped;
        }
        if (!fresh?.upload_url ||
            (fresh.media_id && current.media_id &&
             fresh.media_id !== current.media_id)) {
          throw new Error(
            `${file.name}: upload link refresh failed — please retry.`);
        }
        current = { ...current, ...fresh };
        continue;
      }
      if (!isTransientUploadError(err) || attempt === 3) throw err;
      await sleep(retryDelayMs(attempt));
      attempt += 1;
    }
  }
}

export async function uploadGalleryMediaProgress(galleryId, files, onProgress, hooks, folder, watermark) {
  assertNotDemo();
  const filtered = filterGalleryUploadFiles(files);
  let list = filtered.accepted;
  const allMedia = [];
  let mediaCount = null;
  let mediaCounts = null;
  const errors = filtered.message ? [filtered.message] : [];
  // Upload all first; duplicate report is checked after processing.
  let done = 0;
  const totalBytes = list.reduce((sum, f) => sum + (f.size || 0), 0);
  let completedBytes = 0;
  const activeLoaded = new Map();
  const isCancelled = () => !!(hooks && hooks.isCancelled && hooks.isCancelled());
  const report = (file, loaded) => {
    if (file && loaded != null) activeLoaded.set(file, loaded);
    const loadedBytes =
      completedBytes +
      [...activeLoaded.values()].reduce((sum, n) => sum + n, 0);
    onProgress &&
      onProgress({
        done,
        total: list.length,
        fileName: file ? file.name : "",
        loaded: loadedBytes,
        fileTotal: totalBytes || 1,
        loadedBytes,
        totalBytes,
      });
  };
  const result = (cancelled) => ({
    media: allMedia,
    gallery_media_count: mediaCount,
    counts: mediaCounts,
    errors,
    ...(cancelled ? { cancelled: true } : {}),
  });
  for (let start = 0; start < list.length; start += uploadBatchSize()) {
    if (isCancelled()) return result(true);
    const batch = list.slice(start, start + uploadBatchSize());

    let presign;
    try {
      presign = await api(
        `/api/admin/galleries/${encodeURIComponent(galleryId)}/media/presign`,
        {
          method: "POST",
          body: {
            folder: folder || "",
            ...(watermark ? { watermark } : {}),
            files: batch.map((f, client_index) => ({
              filename: f.name,
              content_type: f.type || "application/octet-stream",
              size: f.size,
              client_index,
            })),
          },
        }
      );
    } catch (err) {
      // Nothing saved yet (bad login, storage not configured, ...):
      // surface it as a hard error like the old upload did. If earlier
      // batches already saved, keep them and report the rest as errors.
      if (allMedia.length === 0 && errors.length === 0) throw err;
      errors.push(err.message);
      break;
    }
    for (const err of presign.errors || []) errors.push(uploadErrorText(err));

    // H-03: exact client_index only. Duplicate/normalized names
    // can never put one file's bytes under another file's record.
    const jobs = matchUploadJobs(batch, presign.uploads, errors);
    if (hooks && hooks.onPresigned) {
      hooks.onPresigned(jobs.map(({ file, upload }) => ({
        file, upload,
        accepted_index: start + upload.client_index,
      })));
    }
    const notQueued = batch.length - jobs.length;
    done += notQueued;
    if (notQueued) report(batch[batch.length - 1], null);

    const uploadedIds = [];
    let cancelled = false;
    let nextJob = 0;
    const worker = async () => {
      while (nextJob < jobs.length) {
        if (isCancelled()) {
          cancelled = true;
          return;
        }
        const { file, upload } = jobs[nextJob++];
        if (!file) continue;
        try {
          const outcome = await putFileToS3(
            file, upload, report, hooks, async (current) => {
              const data = await api(
                `/api/admin/galleries/${encodeURIComponent(galleryId)}` +
                `/media/${encodeURIComponent(current.media_id)}/refresh-upload`,
                { method: "POST",
                  body: { client_index: current.client_index } });
              return data.upload || data;
            });
          if (outcome === "cancelled") {
            if (!(hooks && hooks.isUploadCancelled &&
                  hooks.isUploadCancelled(upload, file))) {
              cancelled = true;
            }
          } else if (!(hooks && hooks.isUploadCancelled &&
                       hooks.isUploadCancelled(upload, file))) {
            uploadedIds.push(upload.media_id);
          }
        } catch (err) {
          errors.push(err.message);
        }
        activeLoaded.delete(file);
        completedBytes += file.size || 0;
        done += 1;
        report(file, null);
      }
    };
    await Promise.all(
      Array.from(
        { length: Math.min(uploadConcurrency(), jobs.length) },
        () => worker()
      )
    );
    if (isCancelled()) cancelled = true;

    // Register whatever reached S3 — even after a cancel, so finished
    // files are saved instead of orphaned in the bucket. Individually
    // deleted uploads are excluded: delete means delete.
    const completeIds = uploadedIds.filter((id) =>
      !(hooks && hooks.isUploadCancelled &&
        hooks.isUploadCancelled({ media_id: id })));
    if (completeIds.length) {
      try {
        const data = await completeUploadWithRetry(
          `/api/admin/galleries/${encodeURIComponent(galleryId)}/media/complete`,
          completeIds);
        allMedia.push(...(data.media || []));
        if (data.gallery_media_count != null) {
          mediaCount = data.gallery_media_count;
        }
        if (data.counts) mediaCounts = data.counts;
        for (const err of data.errors || []) errors.push(uploadErrorText(err));
      } catch (lastErr) {
        errors.push(
          `${completeIds.length} file(s) reached storage but could not be registered (${lastErr.message}). Refresh the gallery before re-uploading.`
        );
      }
    }

    if (cancelled || isCancelled()) return result(true);
  }

  return result(false);
}

// ---------- admin ----------

export const listUsers = () => api("/api/admin/users");

export const updateUser = (id, data) =>
  api(`/api/admin/users/${encodeURIComponent(id)}`, { method: "PATCH", body: data });

// ---------- guest Events (QR -> selfie -> only-my-photos) ----------
//
// Backend contract: backend/EVENTS_API.md
//   GET  /api/events/:slug                 public event info, no photos
//   POST /api/events/:slug/search          multipart selfie (+ pin)
//   GET  /api/admin/events                 list with stats
//   POST /api/admin/events                 create { name, event_date,
//                                            retention_days, pin_enabled, pin }
//   PATCH/DELETE /api/admin/events/:id
//   POST /api/admin/events/:id/media/presign   presigned upload URLs
//   POST /api/admin/events/:id/media/complete  register uploads
// Responses are normalised here so pages see one stable shape even if
// the backend nests payloads ({ event: {...} }) or names fields
// slightly differently (photo_count vs media_count, url vs preview_url).

function normalizeEvent(raw) {
  if (!raw) return null;
  const e = raw.event || raw;
  return {
    id: e.id || e.slug,
    slug: e.slug,
    name: e.name || "Event",
    // Backend auto-fills the creation day; ""/null = admin cleared
    // it, so never fall back to created_at here.
    date: e.date || e.event_date || null,
    cover_url: e.cover_url || e.coverUrl || null,
    cover_media_id: e.cover_media_id || null,
    is_online: e.is_online !== false,
    join_url: e.join_url || null,
    share_url: e.share_url || null,
    qr_url: e.qr_url || null,
    photo_count:
      e.photo_count ?? e.stats?.photos ?? e.media_count ?? e.photos_count ?? 0,
    pin_required: !!(e.pin_required ?? e.pin_enabled ?? e.has_pin),
    pin_display: e.pin_display || null,
    retention_days: e.retention_days ?? 60,
    expires_at: e.expires_at || e.expiry_date || null,
    // Admin stats (present in the admin list, absent in public info).
    searches: e.stats?.searches ?? e.search_count ?? e.searches ?? null,
    search_cap: e.search_cap ?? e.stats?.search_cap ?? null,
    photos_indexed: e.stats?.photos_indexed ?? null,
    photos_deliverable: e.stats?.photos_deliverable ??
      e.counts?.deliverable ?? null,
    photos_processing: e.stats?.photos_processing ??
      e.counts?.processing ?? null,
    photos_failed_media: e.stats?.photos_failed_media ??
      e.counts?.failed ?? null,
    photos_quarantined: e.stats?.photos_quarantined ??
      e.counts?.quarantined ?? null,
    counts: e.counts || e.stats?.counts || null,
    faces: e.stats?.faces ?? null,
    status: e.status || null,
    delete_total: e.delete_total || 0,
    delete_done: e.delete_done || 0,
    // PIN lockout state from the public status endpoint (refresh
    // must re-render the countdown, server-authoritative).
    locked: !!(e.locked ?? raw.locked),
    retry_after: e.retry_after ?? raw.retry_after ?? 0,
    retry_until: e.retry_until ?? raw.retry_until ?? null,
  };
}

function normalizeEventPhoto(raw) {
  if (!raw) return null;
  const url = raw.preview_url || raw.url || raw.thumbnail_url || raw.full_url;
  if (!url) return null;
  return {
    id: raw.id || raw.media_id || url,
    url,
    full_url: raw.full_url || raw.original_url || url,
    download_url: raw.download_url || raw.full_url || url,
    filename: raw.filename || "",
    score: raw.score ?? raw.similarity ?? null,
  };
}

// Public info only: event name/date/cover + whether a PIN is needed.
// No photo URLs are returned before a selfie search.
export async function getEventPublic(slug) {
  const data = await api(`/api/events/${encodeURIComponent(slug)}`);
  return { event: normalizeEvent(data) };
}

// Verify the event PIN up front, before the camera opens, so a
// wrong/missing PIN never costs the guest a selfie. Returns a
// short-lived guest token the search then presents instead of the
// PIN (so re-searches do not re-count PIN attempts).
export async function unlockEvent(slug, pin) {
  const data = await api(`/api/events/${encodeURIComponent(slug)}/unlock`, {
    method: "POST",
    body: { pin },
  });
  return { token: data.token || null, pinRequired: !!data.pin_required };
}

// Send the guest's selfie (multipart) and get back only the photos
// they appear in. The selfie is matched server-side and not stored.
export async function searchEventPhotos(slug, selfieFile, pin, token) {
  const formData = new FormData();
  formData.append("selfie", selfieFile, selfieFile.name || "selfie.jpg");
  // Unlock token preferred; PIN header fallback (verified before the
  // backend reads/parses the selfie body either way).
  const headers = token
    ? { Authorization: `Bearer ${token}` }
    : pin
      ? { "X-Event-Pin": pin }
      : undefined;
  const data = await api(`/api/events/${encodeURIComponent(slug)}/search`, {
    method: "POST",
    formData,
    headers,
  });
  const list = data.photos || data.matches || data.results || [];
  return {
    event: data.event ? normalizeEvent(data) : null,
    photos: list.map(normalizeEventPhoto).filter(Boolean),
    searchesRemaining:
      typeof data.searches_remaining === "number"
        ? data.searches_remaining
        : null,
  };
}

// ---------- admin: Events ----------

export async function listEvents() {
  const data = await api("/api/admin/events");
  const list = data.events || data.items || [];
  return { events: list.map(normalizeEvent).filter(Boolean) };
}

export async function createEvent({ name, date, retentionDays, pinRequired, pin }) {
  const data = await api("/api/admin/events", {
    method: "POST",
    body: {
      name,
      // Send "" when cleared so backend does not auto-fill today;
      // omit only when caller did not specify a date at all.
      ...(date !== undefined ? { event_date: date || "" } : {}),
      retention_days: retentionDays ?? 60,
      // PIN on by default: pinRequired with no pin = backend
      // auto-generates one (returned as pin_display for the owner).
      pin_enabled: !!pinRequired,
      ...(pinRequired && pin ? { pin } : {}),
    },
  });
  return { event: normalizeEvent(data) };
}

// Owner manual unlock after a global wrong-PIN lockout.
export const resetEventLockout = (eventId) =>
  api(`/api/admin/events/${encodeURIComponent(eventId)}/unlock-reset`, {
    method: "POST",
  });

export const resetGalleryLockout = (galleryId) =>
  api(`/api/admin/galleries/${encodeURIComponent(galleryId)}/unlock-reset`, {
    method: "POST",
  });

export const deleteEvent = (eventId) =>
  api(`/api/admin/events/${encodeURIComponent(eventId)}`, { method: "DELETE" });

export const eventDeleteStatus = (eventId) =>
  api(`/api/admin/events/${encodeURIComponent(eventId)}/delete-status`);

export async function updateEvent(eventId, fields) {
  const data = await api(`/api/admin/events/${encodeURIComponent(eventId)}`, {
    method: "PATCH",
    body: fields,
  });
  return { event: normalizeEvent(data) };
}

export const getEventStats = (eventId) =>
  api(`/api/admin/events/${encodeURIComponent(eventId)}/stats`);

// Events studio accounts (separate from Moments users). Owner-only
// on the backend; a non-owner admin gets a 403 the UI explains.
export const listEventUsers = () => api("/api/admin/events/users");

export const createEventUser = (fields) =>
  api("/api/admin/events/users", { method: "POST", body: fields });

export const updateEventUser = (id, fields) =>
  api(`/api/admin/events/users/${encodeURIComponent(id)}`, {
    method: "PATCH",
    body: fields,
  });

/**
 * Upload event photos directly to S3, 10 files in parallel — the same
 * presigned pattern as gallery uploads. Per batch of 20 files:
 *   1. POST /api/admin/events/:id/media/presign -> presigned PUT/file
 *   2. PUT each file straight to S3 (progress via onProgress)
 *   3. POST /api/admin/events/:id/media/complete to register them;
 *      watermarked derivatives + face indexing then run server-side.
 * Resolves { uploaded, errors }; per-file failures land in `errors`.
 */
export async function uploadEventPhotosProgress(eventId, files, onProgress, hooks, watermark) {
  assertNotDemo();
  const isCancelled = () => !!(hooks && hooks.isCancelled && hooks.isCancelled());
  const filtered = filterEventUploadFiles(files);
  let list = filtered.accepted;
  const errors = filtered.message ? [filtered.message] : [];
  // Upload all first; duplicate report is checked after processing.
  let uploaded = 0;
  let done = 0;
  const totalBytes = list.reduce((sum, f) => sum + (f.size || 0), 0);
  let completedBytes = 0;
  const activeLoaded = new Map();
  const report = (file, loaded) => {
    if (file && loaded != null) activeLoaded.set(file, loaded);
    const loadedBytes =
      completedBytes + [...activeLoaded.values()].reduce((s, n) => s + n, 0);
    onProgress &&
      onProgress({
        done,
        total: list.length,
        fileName: file ? file.name : "",
        loadedBytes,
        totalBytes,
      });
  };

  for (let start = 0; start < list.length; start += uploadBatchSize()) {
    if (isCancelled()) return { uploaded, errors, cancelled: true };
    const batch = list.slice(start, start + uploadBatchSize());
    let presign;
    try {
      presign = await api(
        `/api/admin/events/${encodeURIComponent(eventId)}/media/presign`,
        {
          method: "POST",
          body: {
            ...(watermark ? { watermark } : {}),
            files: batch.map((f, client_index) => ({
              filename: f.name,
              content_type: f.type || "application/octet-stream",
              size: f.size,
              client_index,
            })),
          },
        }
      );
    } catch (err) {
      if (uploaded === 0 && errors.length === 0) throw err;
      errors.push(err.message);
      break;
    }
    for (const err of presign.errors || []) errors.push(uploadErrorText(err));

    const jobs = matchUploadJobs(
      batch, presign.uploads || presign.urls || [], errors);
    if (hooks && hooks.onPresigned) {
      hooks.onPresigned(jobs.map(({ file, upload }) => ({
        file, upload,
        accepted_index: start + upload.client_index,
      })));
    }
    const notQueued = batch.length - jobs.length;
    done += notQueued;
    if (notQueued) report(batch[batch.length - 1], null);

    const uploadedIds = [];
    let cancelled = false;
    let nextJob = 0;
    const worker = async () => {
      while (nextJob < jobs.length) {
        if (isCancelled()) { cancelled = true; return; }
        const { file, upload } = jobs[nextJob++];
        if (!file) continue;
        try {
          const outcome = await putFileToS3(
            file, upload, report, hooks, async (current) => {
              const data = await api(
                `/api/admin/events/${encodeURIComponent(eventId)}` +
                `/media/${encodeURIComponent(current.media_id)}/refresh-upload`,
                { method: "POST",
                  body: { client_index: current.client_index } });
              return data.upload || data;
            });
          if (outcome === "cancelled") {
            if (!(hooks && hooks.isUploadCancelled &&
                  hooks.isUploadCancelled(upload, file))) {
              cancelled = true;
            }
          } else if (!(hooks && hooks.isUploadCancelled &&
                       hooks.isUploadCancelled(upload, file))) {
            uploaded += 1;
            if (upload.media_id) uploadedIds.push(upload.media_id);
          }
        } catch (err) {
          errors.push(err.message);
        }
        activeLoaded.delete(file);
        completedBytes += file.size || 0;
        done += 1;
        report(file, null);
      }
    };
    await Promise.all(
      Array.from({ length: Math.min(uploadConcurrency(), jobs.length) }, () =>
        worker()
      )
    );

    // Register whatever reached S3 even after a cancel, so finished
    // files are saved instead of orphaned in the bucket. Individually
    // deleted uploads are excluded: delete means delete.
    const completeIds = uploadedIds.filter((id) =>
      !(hooks && hooks.isUploadCancelled &&
        hooks.isUploadCancelled({ media_id: id })));
    if (completeIds.length) {
      try {
        await completeUploadWithRetry(
          `/api/admin/events/${encodeURIComponent(eventId)}/media/complete`,
          completeIds);
      } catch (err) {
        errors.push(
          `${completeIds.length} file(s) reached storage but could not be registered (${err.message}). Refresh before re-uploading.`
        );
      }
    }
    if (cancelled || isCancelled())
      return { uploaded, errors, cancelled: true };
  }

  return { uploaded, errors, };
}

// ---------- admin: Events uploaded photos grid ----------

function normalizeAdminEventMedia(raw) {
  if (!raw) return null;
  const url =
    raw.preview_url || raw.display_url || raw.url || raw.thumbnail_url || raw.full_url || "";
  return {
    id: raw.id || raw.media_id,
    thumb_url: raw.thumb_url || "",
    thumb_webp_url: raw.thumb_webp_url || "",
    display_url: raw.display_url || raw.preview_url || "",
    display_webp_url: raw.display_webp_url || "",
    url,
    full_url: raw.full_url || raw.url || url,
    filename: raw.filename || "photo.jpg",
    status: raw.status || "processing",
    index_status: raw.index_status || "pending",
    face_count: raw.face_count ?? 0,
    created_at: raw.created_at || null,
  };
}

export async function listEventMedia(eventId) {
  const data = await fetchAllMediaPages((cursor) =>
    api(`/api/admin/events/${encodeURIComponent(eventId)}/media${pageQuery(cursor)}`));
  const list = data.media || data.photos || data.items || [];
  return {
    media: list.map(normalizeAdminEventMedia).filter(Boolean),
    stats: data.stats || null,
    counts: data.counts || null,
  };
}

export const deleteEventMedia = async (mediaId) => {
  try { return await api(`/api/admin/event-media/${encodeURIComponent(mediaId)}`, { method: "DELETE" }); }
  catch (err) { if (err?.status === 404) return { ok: true, already_deleted: true }; throw err; }
};

export async function reindexEventMedia(eventId, mediaId) {
  const data = await api(
    `/api/admin/events/${encodeURIComponent(eventId)}/media/${encodeURIComponent(mediaId)}/reindex`,
    { method: "POST" }
  );
  return { media: normalizeAdminEventMedia(data.media || data) };
}

// ---------- logo settings (per account) ----------
export const getLogoSettings = () => api("/api/admin/logo-settings");
export function uploadLogo(kind, file) {
  const fd = new FormData();
  fd.append("file", file);
  return api(`/api/admin/logo-settings/${kind}`, { method: "POST", formData: fd });
}
export const resetLogo = (kind) =>
  api(`/api/admin/logo-settings/${kind}`, { method: "DELETE" });
export const updateLogoDefaults = (body) =>
  api("/api/admin/logo-settings", { method: "PATCH", body });
