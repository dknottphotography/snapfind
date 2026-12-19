// Central API client for the Moments backend (AWS Lambda + API Gateway,
// DynamoDB for records, private S3 bucket for gallery media).
// Backend base URL: NEXT_PUBLIC_API_URL (production: the SAM stack's
// ApiUrl output, e.g. https://<api-id>.execute-api.ap-southeast-2.amazonaws.com;
// empty => same-origin relative URLs for local development).

export const API_URL = (process.env.NEXT_PUBLIC_API_URL || "").replace(/\/+$/, "");

/** Resolve a backend-provided path into a fully-qualified URL for <img> tags. */
export function resolveUrl(u) {
  if (!u) return "";
  if (u.startsWith("http://") || u.startsWith("https://") || u.startsWith("blob:")) return u;
  return `${API_URL}${u.startsWith("/") ? "" : "/"}${u}`;
}

// ---------- auth storage ----------

export function getToken() {
  if (typeof window === "undefined") return null;
  return localStorage.getItem("token");
}

export function getUser() {
  if (typeof window === "undefined") return null;
  try {
    const raw = localStorage.getItem("user");
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

export function saveAuth(token, user) {
  localStorage.setItem("token", token);
  localStorage.setItem("user", JSON.stringify(user));
}

export function clearAuth() {
  localStorage.removeItem("token");
  localStorage.removeItem("user");
}

export function authHeaders() {
  const t = getToken();
  return t ? { Authorization: `Bearer ${t}` } : {};
}

// ---------- core request helper ----------

async function api(path, { method = "GET", body, formData } = {}) {
  const headers = { ...authHeaders() };
  let payload;
  if (formData) {
    payload = formData; // browser sets multipart boundary automatically
  } else if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }

  const res = await fetch(`${API_URL}${path}`, {
    method,
    headers,
    body: payload,
  });

  const text = await res.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = null;
  }

  if (!res.ok) {
    const msg =
      (data && (data.message || data.error)) || `Request failed (${res.status})`;
    throw new Error(msg);
  }
  return data;
}

// ---------- auth ----------

export const signup = (name, email, password, phone) =>
  api("/api/auth/signup", {
    method: "POST",
    body: { name, email, password, phone },
  });

export const login = (email, password) =>
  api("/api/auth/login", { method: "POST", body: { email, password } });

export const fetchMe = () => api("/api/auth/me");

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

// Media list — needs the gallery token (NOT the user login token).
export async function getGalleryMedia(slug, token) {
  const res = await fetch(
    `${API_URL}/api/gallery/${encodeURIComponent(slug)}/media`,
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
    throw new Error(
      (data && (data.message || data.error)) || `Request failed (${res.status})`
    );
  }
  return data;
}

// ---------- admin: couple's galleries ----------

export const listGalleries = () => api("/api/admin/galleries");

export const createGallery = (name) =>
  api("/api/admin/galleries", { method: "POST", body: { name } });

export const deleteGallery = (galleryId) =>
  api(`/api/admin/galleries/${galleryId}`, { method: "DELETE" });

export const setGalleryPasscode = (galleryId, passcode) =>
  api(`/api/admin/galleries/${galleryId}/passcode`, {
    method: "PUT",
    body: { passcode },
  });

export const setGalleryCover = (galleryId, mediaId) =>
  api(`/api/admin/galleries/${galleryId}/cover`, {
    method: "PUT",
    body: { media_id: mediaId },
  });

export const renameGallery = (galleryId, name) =>
  api(`/api/admin/galleries/${galleryId}/rename`, {
    method: "PUT",
    body: { name },
  });

export const setMediaWatermark = (mediaId, size, position) =>
  api(`/api/admin/gallery-media/${mediaId}/watermark`, {
    method: "PUT",
    body: { size, position },
  });

export const setGalleryWatermark = (galleryId, size, position) =>
  api(`/api/admin/galleries/${galleryId}/watermark`, {
    method: "PUT",
    body: { size, position },
  });

export const listGalleryMedia = (galleryId) =>
  api(`/api/admin/galleries/${galleryId}/media`);

export const deleteGalleryMedia = (mediaId) =>
  api(`/api/admin/gallery-media/${mediaId}`, { method: "DELETE" });

// Absolute URL of a gallery's QR code image (encodes the share link).
export const galleryQrUrl = (slug) =>
  `${API_URL}/api/gallery/${encodeURIComponent(slug)}/qr.png`;

/**
 * Upload gallery photos/videos directly to S3, 5 files in parallel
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
const UPLOAD_BATCH_SIZE = 20;
const UPLOAD_CONCURRENCY = 5;

function uploadErrorText(err, fallbackName) {
  if (!err) return fallbackName ? `${fallbackName}: upload failed` : "Upload failed";
  if (typeof err === "string") return err;
  const name = err.filename || err.file || fallbackName;
  const msg = err.error || err.message || "upload failed";
  return name ? `${name}: ${msg}` : msg;
}

// PUT one file to its presigned S3 URL. Resolves "ok" | "cancelled",
// rejects with an Error for this file only.
function putFileToS3(file, upload, report, hooks) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("PUT", upload.upload_url);
    // Exactly the headers the URL was signed with — nothing else,
    // and no Authorization header (S3 rejects mismatched signatures).
    for (const [name, value] of Object.entries(upload.headers || {})) {
      xhr.setRequestHeader(name, value);
    }
    if (hooks && hooks.onXhr) hooks.onXhr(xhr);
    xhr.upload.onprogress = (e) =>
      report(file, e.loaded, e.lengthComputable ? e.total : file.size);
    xhr.onabort = () => resolve("cancelled");
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve("ok");
      } else {
        // S3 errors are XML: <Error><Code>..</Code><Message>..</Message>
        const m = /<Message>([^<]+)<\/Message>/.exec(xhr.responseText || "");
        reject(
          new Error(
            `${file.name}: storage rejected the upload (HTTP ${xhr.status}${m ? ` — ${m[1]}` : ""})`
          )
        );
      }
    };
    xhr.onerror = () =>
      reject(new Error(`${file.name}: upload failed — check your connection.`));
    xhr.ontimeout = () =>
      reject(new Error(`${file.name}: upload timed out — try again.`));
    report(file, 0, file.size);
    xhr.send(file);
  });
}

export async function uploadGalleryMediaProgress(galleryId, files, onProgress, hooks, folder) {
  const list = [...files];
  const allMedia = [];
  let mediaCount = null;
  const errors = [];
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
    errors,
    ...(cancelled ? { cancelled: true } : {}),
  });

  for (let start = 0; start < list.length; start += UPLOAD_BATCH_SIZE) {
    if (isCancelled()) return result(true);
    const batch = list.slice(start, start + UPLOAD_BATCH_SIZE);

    let presign;
    try {
      presign = await api(
        `/api/admin/galleries/${encodeURIComponent(galleryId)}/media/presign`,
        {
          method: "POST",
          body: {
            folder: folder || "",
            files: batch.map((f) => ({
              filename: f.name,
              content_type: f.type || "application/octet-stream",
              size: f.size,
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

    // Match each presigned URL back to its file. Filenames can repeat,
    // so consume matching files in order; fall back to the first
    // unmatched file if the backend normalised a name.
    const unmatched = [...batch];
    const jobs = (presign.uploads || []).map((upload) => {
      let idx = unmatched.findIndex((f) => f.name === upload.filename);
      if (idx === -1) idx = 0;
      const [file] = unmatched.splice(idx, 1);
      return { file, upload };
    });
    // Files the backend refused at presign time count as done.
    done += unmatched.length;
    if (unmatched.length) report(batch[batch.length - 1], null);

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
          const outcome = await putFileToS3(file, upload, report, hooks);
          if (outcome === "cancelled") {
            cancelled = true;
          } else {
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
        { length: Math.min(UPLOAD_CONCURRENCY, jobs.length) },
        () => worker()
      )
    );
    if (isCancelled()) cancelled = true;

    // Register whatever reached S3 — even after a cancel, so finished
    // files are saved instead of orphaned in the bucket.
    if (uploadedIds.length) {
      let lastErr = null;
      for (let attempt = 0; attempt < 2; attempt++) {
        try {
          const data = await api(
            `/api/admin/galleries/${encodeURIComponent(galleryId)}/media/complete`,
            { method: "POST", body: { media_ids: uploadedIds } }
          );
          allMedia.push(...(data.media || []));
          if (data.gallery_media_count != null) {
            mediaCount = data.gallery_media_count;
          }
          for (const err of data.errors || []) errors.push(uploadErrorText(err));
          lastErr = null;
          break;
        } catch (err) {
          lastErr = err;
        }
      }
      if (lastErr) {
        errors.push(
          `${uploadedIds.length} file(s) reached storage but could not be registered (${lastErr.message}). Refresh the gallery before re-uploading.`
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
  api(`/api/admin/users/${id}`, { method: "PATCH", body: data });
