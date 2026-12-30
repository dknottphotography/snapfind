import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const source = fs.readFileSync(path.join(here, "../lib/api.js"), "utf8")
  .replace(
    'import { reportClientError } from "./errorReporting";',
    "const reportClientError = () => {};",
  );
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "dknott-api-test-"));
const modulePath = path.join(tmp, "api.mjs");
fs.writeFileSync(modulePath, source);
const api = await import(pathToFileURL(modulePath).href);

const file = (name, type = "") => ({ name, type, size: 10 });

// M-10 format filtering.
let filtered = api.filterGalleryUploadFiles([
  file("a.jpg", "image/jpeg"), file("b.heic", "image/heic"),
  file("c.cr2"), file("d.mp4", "video/mp4"), file("e.txt"),
]);
assert.deepEqual(filtered.accepted.map((f) => f.name), ["a.jpg", "d.mp4"]);
assert.match(filtered.message, /HEIC\/HEIF/);
assert.match(filtered.message, /RAW/);
assert.match(filtered.message, /unsupported/);

filtered = api.filterEventUploadFiles([
  file("a.jpg"), file("b.png"), file("c.webp"), file("d.nef"),
]);
assert.deepEqual(filtered.accepted.map((f) => f.name), ["a.jpg", "b.png"]);
assert.match(filtered.message, /JPEG or PNG/);
assert.match(filtered.message, /RAW/);

// H-03 exact matching: duplicate names, missing/duplicate indexes.
const batch = [file("IMG 1.jpg"), file("IMG 1.jpg"), file("IMG 1.jpg")];
const errors = [];
const jobs = api.matchUploadJobs(batch, [
  { filename: "IMG_1.jpg", client_index: 2, media_id: "c" },
  { filename: "IMG_1.jpg", client_index: 0, media_id: "a" },
  { filename: "IMG_1.jpg", client_index: 0, media_id: "dup" },
  { filename: "IMG_1.jpg", media_id: "missing" },
], errors);
assert.deepEqual(jobs.map((j) => j.upload.media_id), ["c", "a"]);
assert.equal(jobs[0].file, batch[2]);
assert.equal(jobs[1].file, batch[0]);
assert.equal(errors.length, 2);

// M-11 transient classification.
assert.equal(api.isTransientUploadError(new Error("network")), true);
assert.equal(api.isTransientUploadError({ status: 429 }), true);
assert.equal(api.isTransientUploadError({ status: 503 }), true);
assert.equal(api.isTransientUploadError({ status: 400 }), false);
assert.equal(api.isTransientUploadError({ status: 403 }), false);

// M-11: S3 403 refreshes same record once, then PUT succeeds.
globalThis.document = {
  addEventListener() {}, removeEventListener() {},
  visibilityState: "visible",
};
let xhrStatuses = [403, 200];
let xhrCount = 0;
globalThis.XMLHttpRequest = class {
  constructor() { this.upload = {}; }
  open() {}
  setRequestHeader() {}
  send() {
    this.status = xhrStatuses[xhrCount++];
    this.responseText = this.status === 403
      ? "<Error><Message>Request has expired</Message></Error>" : "";
    queueMicrotask(() => this.onload());
  }
};
let refreshCount = 0;
const outcome = await api.putFileToS3(
  file("a.jpg"),
  { media_id: "m1", client_index: 0, upload_url: "https://old",
    headers: { "Content-Type": "image/jpeg", "If-None-Match": "*" } },
  () => {}, {},
  async (current) => {
    refreshCount += 1;
    assert.equal(current.media_id, "m1");
    return { ...current, upload_url: "https://fresh" };
  },
);
assert.equal(outcome, "ok");
assert.equal(refreshCount, 1);
assert.equal(xhrCount, 2);

// A second 403 does not refresh again.
xhrStatuses = [403, 403];
xhrCount = 0;
refreshCount = 0;
await assert.rejects(
  api.putFileToS3(
    file("a.jpg"),
    { media_id: "m1", client_index: 0, upload_url: "https://old",
      headers: {} },
    () => {}, {},
    async (current) => {
      refreshCount += 1;
      return { ...current, upload_url: "https://fresh" };
    },
  ),
  /storage rejected/,
);
assert.equal(refreshCount, 1);
assert.equal(xhrCount, 2);

// Complete: permanent 4xx is not retried; transient 5xx is.
let fetchCount = 0;
globalThis.fetch = async () => {
  fetchCount += 1;
  return {
    ok: false, status: 400,
    headers: { get: () => null },
    text: async () => JSON.stringify({ error: "bad complete" }),
  };
};
await assert.rejects(
  api.completeUploadWithRetry("/api/admin/galleries/g/media/complete", ["m1"]),
  /bad complete/,
);
assert.equal(fetchCount, 1);

fetchCount = 0;
globalThis.fetch = async () => {
  fetchCount += 1;
  if (fetchCount === 1) {
    return {
      ok: false, status: 503,
      headers: { get: () => null },
      text: async () => JSON.stringify({ error: "busy" }),
    };
  }
  return {
    ok: true, status: 201,
    headers: { get: () => null },
    text: async () => JSON.stringify({ media: [], errors: [] }),
  };
};
const completed = await api.completeUploadWithRetry(
  "/api/admin/galleries/g/media/complete", ["m1"]);
assert.deepEqual(completed.media, []);
assert.equal(fetchCount, 2);


// Duplicate report: upload first, no pre-upload hash/check/dialog.
assert.ok(!source.includes("Checking duplicates"));
assert.ok(!source.includes("duplicate-check"));
assert.ok(!source.includes("onDuplicateWarning"));
assert.ok(!source.includes("resolveDuplicateDecision"));
assert.ok(!source.includes("prepareDuplicateMetadata"));
assert.match(source, /Upload all first; duplicate report is checked after processing/);
assert.match(source, /getGalleryDuplicates/);
assert.match(source, /dismissGalleryDuplicateGroup/);
assert.match(source, /getEventDuplicates/);
assert.match(source, /dismissEventDuplicateGroup/);

const dialogSource = fs.readFileSync(
  path.join(here, "../components/DuplicateWarningDialog.jsx"), "utf8");
for (const label of [
  "Duplicate report", "Duplicates found:", "Exact duplicate",
  "Similar photos", "Keep both", "Delete this copy", "Delete copy",
  "Preview unavailable", "Tap to enlarge", "Back to report",
  "Checking duplicates in background", "grid grid-cols-2",
  "object-contain", "sticky bottom-0", "loading=\"lazy\"",
  "suggested_keep_id", "Duplicate copy",
]) {
  assert.ok(dialogSource.includes(label), `dialog missing ${label}`);
}
assert.ok(!dialogSource.includes("Skip duplicates"));
assert.ok(!dialogSource.includes("Upload anyway"));

const adminSourceForDuplicates = fs.readFileSync(
  path.join(here, "../pages/admin.jsx"), "utf8");
assert.ok(!adminSourceForDuplicates.includes("onDuplicateWarning"));
assert.ok(!adminSourceForDuplicates.includes("checking-duplicates"));
assert.match(adminSourceForDuplicates, /Review duplicates/);
assert.match(adminSourceForDuplicates, /Duplicates found:/);
assert.match(adminSourceForDuplicates, /refreshDuplicateReport/);

const eventsSource = fs.readFileSync(
  path.join(here, "../components/AdminEvents.jsx"), "utf8");
assert.ok(!eventsSource.includes("onDuplicateWarning"));
assert.match(eventsSource, /Review duplicates/);
assert.match(eventsSource, /getEventDuplicates|refreshDuplicateReport/);

// Re-upload banner dismissal: X, 44px target, optimistic hide,
// exact displayed entries, and restore on API failure.
const adminSource = fs.readFileSync(
  path.join(here, "../pages/admin.jsx"), "utf8");
assert.match(adminSource, /aria-label="Dismiss re-upload notice"/);
assert.match(adminSource, /h-11 w-11 items-center justify-center rounded-full text-\[#7A1F1F\]/);
assert.match(adminSource, /pr-14 text-sm leading-relaxed/);
assert.match(adminSource, /setDismissedReuploadKeys\(\(prev\) => new Set\(\[\.\.\.prev, \.\.\.keys\]\)\)/);
assert.match(adminSource, /dismissGalleryReupload\(galleryId, entries\)/);
assert.match(adminSource, /Could not dismiss the re-upload notice/);
assert.match(source, /\/reupload-dismiss/);

// Admin list-first: plain /admin opens no gallery; click/back toggles.
assert.match(adminSource, /List-first: plain \/admin shows galleries only/);
assert.ok(!adminSource.includes("prev && live.some((g) => g.id === prev) ? prev : live[0].id"));
assert.match(adminSource, /selectedGallery \? "hidden" : ""/);
assert.match(adminSource, /aria-label="Back to galleries"/);

// Gallery PIN eye: masked default, independent reveal, no open on eye.
assert.match(adminSource, /function GalleryPinReveal/);
assert.match(adminSource, /aria-label=\{`\$\{visible \? "Hide" : "Show"\} \$\{label\} for \$\{galleryName\}`\}/);
assert.match(adminSource, /event\.stopPropagation\(\); setVisible/);
assert.match(adminSource, /min-h-\[44px\] min-w-\[44px\]/);
assert.match(adminSource, /IconEyeOff/);
assert.ok(!adminSource.includes('PIN ••••'));
// PIN reveal is text + eye only: no pill/background behind it.
const pinRevealSource = adminSource.slice(adminSource.indexOf("function GalleryPinReveal"), adminSource.indexOf("// QR image"));
assert.match(pinRevealSource, /border-0 bg-transparent/);
assert.ok(!pinRevealSource.includes("rounded-full"));
assert.ok(!pinRevealSource.includes("backdrop-blur"));
assert.ok(!pinRevealSource.includes("bg-[var(--admin-surface)]"));

// Gallery card hover overlay: full-bleed cover, text on hover/focus/touch.
// Overlay name/meta clicks must fall through to the card-open button;
// only the PIN eye toggles capture clicks (and stop propagation above).
assert.match(adminSource, /gallery-hover-card group relative aspect-\[4\/5\]/);
assert.match(adminSource, /gallery-hover-overlay pointer-events-none absolute inset-x-0 bottom-0/);
assert.match(adminSource, /GalleryPinReveal overlay label="PIN"/);
assert.match(adminSource, /object-cover object-\[center_18%\]/);
assert.match(pinRevealSource, /gallery-pin-reveal pointer-events-auto/);
const globalsSource = fs.readFileSync(path.join(here, "../styles/globals.css"), "utf8");
assert.match(globalsSource, /\.gallery-hover-card:hover \.gallery-hover-overlay[^{]*\{[^}]*pointer-events:none\}/);
assert.match(globalsSource, /@media \(hover:none\),\(pointer:coarse\)\{\.gallery-hover-card \.gallery-hover-overlay\{[^}]*pointer-events:none\}\}/);
assert.match(globalsSource, /\.gallery-hover-card \.gallery-pin-reveal\{pointer-events:auto\}/);
assert.ok(!globalsSource.includes(".gallery-hover-overlay{opacity:1;transform:none;pointer-events:auto}"));
// Old hover effect: bottom gradient overlay, plain white text, no strong
// outline/shadow font treatment and no PIN pill background.
assert.match(adminSource, /gallery-hover-overlay pointer-events-none absolute inset-x-0 bottom-0 z-10 bg-\[linear-gradient\(to_top,rgba\(8,6,7,\.92\)_0%,rgba\(8,6,7,\.78\)_58%,rgba\(8,6,7,0\)_100%\)\]/);
assert.ok(!adminSource.includes("gallery-overlay-name"));
assert.ok(!adminSource.includes("gallery-overlay-meta"));
assert.ok(!globalsSource.includes("gallery-overlay-name"));
assert.ok(!globalsSource.includes("text-shadow:0 0 2px rgba(0,0,0,.98)"));

// Admin counts: total primary everywhere, ready breakdown only.
const shareefCounts = {
  total: 74, photos: 74, images: 74, videos: 0, deliverable: 68,
  processing: 4, failed: 2, quarantined: 1, non_deliverable: 6,
  folders: { General: 74 }, folders_deliverable: { General: 68 },
};
let summary = api.mediaCountBreakdown(shareefCounts);
assert.equal(summary.total, 74);
assert.equal(summary.images, 74);
assert.equal(summary.videos, 0);
assert.equal(summary.deliverable, 68);
assert.equal(summary.nonDeliverable, 6);
assert.equal(summary.label, "68 ready · 6 processing/failed");
assert.equal(api.mediaCountBreakdown({ total: 3, photos: 3, deliverable: 3 }).label, "");
let gallery = api.applyGalleryCounts(
  { id: "g1", media_count: 68, images_count: 68, videos_count: 0 },
  { counts: shareefCounts, albums_count: 1, folders: ["General"] });
assert.equal(gallery.media_count, 74);
assert.equal(gallery.images_count, 74);
assert.equal(gallery.albums_count, 1);
assert.equal(api.galleryAdminCounts(gallery).label,
  "68 ready · 6 processing/failed");
// Delete processing: total drops, ready stays.
gallery = api.applyGalleryCounts(gallery, { counts: {
  ...shareefCounts, total: 73, photos: 73, images: 73,
  processing: 3, non_deliverable: 5,
  folders: { General: 73 } } });
assert.equal(gallery.media_count, 73);
assert.equal(api.galleryAdminCounts(gallery).deliverable, 68);
assert.equal(api.galleryAdminCounts(gallery).label,
  "68 ready · 5 processing/failed");
let event = api.applyEventCounts(
  { id: "e1", photo_count: 1 },
  { photo_count: 4, counts: { total: 4, photos: 4, deliverable: 1,
      processing: 2, failed: 1, non_deliverable: 3 },
    stats: { photos: 4, photos_deliverable: 1, photos_indexed: 1 } });
assert.equal(event.photo_count, 4);
assert.equal(api.eventAdminCounts(event).label,
  "1 ready · 3 processing/failed");
for (const label of [
  "selectedCounts.total", "selectedCounts.images",
  "selectedCounts.label", "albumCount(f)",
  "albumCount(activeFolderFilter)", "applyGalleryCounts",
  "galleryAdminCounts(g).label",
]) {
  assert.ok(adminSource.includes(label), `admin counts missing ${label}`);
}
assert.ok(!adminSource.includes("data.counts?.deliverable ?? g.media_count"));
assert.ok(!adminSource.includes("(g.media_count || 1) - 1"));
assert.ok(eventsSource.includes("eventAdminCounts(ev).total"));
assert.ok(eventsSource.includes("applyEventCounts(ev, data)"));
assert.ok(!eventsSource.includes("(ev.photo_count || 1) - 1") ||
  eventsSource.includes("demo"));

// Phantom deleted-processing count: failed rows visible with
// Retry/Delete; deleted ids tombstoned against poll/refresh;
// still-uploading local tile deletable + PUT/complete cancelled.
assert.ok(!adminSource.includes('m.status !== "failed" &&'));
assert.match(adminSource, /Failed rows are visible admin tiles/);
assert.match(adminSource, /Delete failed photo \$\{m\.filename\}/);
assert.match(adminSource, /deletedMediaIdsRef/);
assert.match(adminSource, /deletedLocalUploadsRef/);
assert.match(adminSource, /isUploadCancelled/);
assert.match(adminSource, /onPresigned/);
assert.match(source, /isUploadCancelled/);
assert.match(source, /onPresigned/);
assert.match(source, /completeIds/);
assert.match(eventsSource, /deletedMediaIdsRef/);
assert.match(eventsSource, /item\.status === "failed"/);
assert.match(eventsSource, /Retry processing/);

console.log("upload reliability + duplicate report + re-upload dismiss + admin counts + phantom delete frontend tests passed");
