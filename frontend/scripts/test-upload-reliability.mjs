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

console.log("upload reliability + duplicate report + re-upload dismiss frontend tests passed");
