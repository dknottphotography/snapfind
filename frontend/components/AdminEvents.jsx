import { useEffect, useMemo, useRef, useState } from "react";
import UploadDropzone from "./UploadDropzone";
import SearchBar, { matchesQuery } from "./SearchBar";
import ShareSheet from "./ShareSheet";
import Dropdown from "./Dropdown";
import ConfirmDialog from "./ConfirmDialog";
import UploadWatermarkPanel from "./UploadWatermarkPanel";
import DuplicateReportDialog from "./DuplicateWarningDialog";
import ResponsivePhoto from "./ResponsivePhoto";
import { IconCopy, IconDownload, IconLock, IconRefresh, IconShare } from "./icons";
import {
  createEvent,
  deleteEvent,
  eventDeleteStatus,
  deleteEventMedia,
  getEventDuplicates,
  dismissEventDuplicateGroup,
  listEventMedia,
  listEvents,
  reindexEventMedia,
  resetEventLockout,
  resolveUrl,
  updateEvent,
  uploadEventPhotosProgress,
  filterEventUploadFiles,
  EVENT_UPLOAD_ACCEPT,
  eventShareUrl,
  eventAdminCounts,
  applyEventCounts,
  listEventUsers,
  createEventUser,
  updateEventUser,
} from "../lib/api";
import { DEMO_ADMIN_EVENTS, DEMO_ADMIN_MEDIA, isApiUnreachable } from "../lib/events-demo";
import { qrPngDataUrl, qrSvg } from "../lib/qrcode";

// Dknott Events studio (/events-admin, separate from Moments):
// create events,
// upload photos (10-parallel presigned, same pattern as galleries),
// share the guest QR / join link, see stats, delete events.
// Demo preview: with ?demo=1 on /events-admin, or when the Events API is
// unreachable, sample events are shown with a "Demo preview" badge
// and create/upload/delete act on local state only.

const serif = { fontFamily: "'Instrument Serif', Georgia, 'Times New Roman', serif" };
const fieldCls =
  "min-h-[44px] rounded-[14px] border border-hairline bg-white px-3.5 py-2.5 text-sm text-ink outline-none transition focus:border-[var(--admin-accent)] focus:ring-2 focus:ring-[var(--admin-soft)]";
const btnPrimaryCls =
  "inline-flex min-h-[44px] items-center justify-center gap-2 rounded-full bg-[var(--admin-primary-bg)] px-5 py-2.5 text-sm font-semibold text-[var(--admin-on-primary)] transition hover:opacity-90 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--admin-accent)] disabled:opacity-50";
const btnOutlineCls =
  "inline-flex min-h-[44px] items-center justify-center gap-2 rounded-full border border-hairline bg-white px-5 py-2.5 text-sm font-semibold text-ink transition hover:border-[var(--admin-accent)] hover:bg-[var(--admin-hover)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--admin-accent)] disabled:opacity-50";

function todayIST() {
  return new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Kolkata", year: "numeric", month: "2-digit", day: "2-digit",
  }).format(new Date());
}

function formatDate(value) {
  if (!value) return null;
  // Date-only values parse as UTC midnight; pin to local midnight so
  // the shown day never shifts.
  const d = new Date(/^\d{4}-\d{2}-\d{2}$/.test(value) ? `${value}T00:00:00` : value);
  if (Number.isNaN(d.getTime())) return value;
  return d.toLocaleDateString("en-IN", {
    day: "numeric",
    month: "short",
    year: "numeric",
  });
}

function slugify(name) {
  return name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 60);
}

export default function AdminEvents({ demoMode = false }) {
  const [events, setEvents] = useState([]);
  const [loading, setLoading] = useState(true);
  const [demo, setDemo] = useState(demoMode);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const [selectedId, setSelectedId] = useState(null);
  // Async delete progress: event leaves the list instantly, banner
  // polls delete-status until the background purge finishes.
  const [deleteJobs, setDeleteJobs] = useState([]);
  const deleteJobsRef = useRef([]);
  deleteJobsRef.current = deleteJobs;
  useEffect(() => {
    if (!deleteJobs.length || demo) return undefined;
    const timer = setInterval(async () => {
      for (const job of deleteJobsRef.current) {
        try {
          const st = await eventDeleteStatus(job.eventId);
          if (st.deleted) {
            setDeleteJobs((prev) => prev.filter((j) => j.key !== job.key));
            setNote(`Deleted event "${job.label}".`);
          } else {
            setDeleteJobs((prev) => prev.map((j) => j.key === job.key
              ? { ...j, total: st.total, done: st.done, percent: st.percent } : j));
          }
        } catch { /* keep polling; purge continues server-side */ }
      }
    }, 2000);
    return () => clearInterval(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [deleteJobs.length > 0, demo]);

  // Create form.
  const [name, setName] = useState("");
  // Auto-filled with today (IST); admin can change or clear it.
  const [date, setDate] = useState(todayIST);
  const [retentionDays, setRetentionDays] = useState(60);
  // PIN on by default for new events (backend auto-generates one
  // when left blank); admin can switch it off per event.
  const [pinEnabled, setPinEnabled] = useState(true);
  const [pin, setPin] = useState("");
  const [creating, setCreating] = useState(false);

  // Selected-event actions.
  const [uploading, setUploading] = useState(false);
  const [progress, setProgress] = useState(null);
  const [copied, setCopied] = useState(false);
  const [pinSaving, setPinSaving] = useState(false);
  const [dateSaving, setDateSaving] = useState(false);
  const [newPin, setNewPin] = useState("");
  const [media, setMedia] = useState([]);
  const [mediaLoading, setMediaLoading] = useState(false);
  const [mediaBusyId, setMediaBusyId] = useState(null);
  const [confirmDialog, setConfirmDialog] = useState(null);
  const [duplicateReport, setDuplicateReport] = useState(null);
  const [duplicateReportOpen, setDuplicateReportOpen] = useState(false);
  const [duplicateReportLoading, setDuplicateReportLoading] = useState(false);
  const [duplicateReportError, setDuplicateReportError] = useState("");
  const [duplicateBusyKey, setDuplicateBusyKey] = useState("");
  const duplicateReportEventRef = useRef(null);
  const duplicatePollCountRef = useRef(0);
  const [eventSearch, setEventSearch] = useState("");
  const [mediaSearch, setMediaSearch] = useState("");
  const [mediaShown, setMediaShown] = useState(60);
  const [shareOpen, setShareOpen] = useState(false);
  // Upload queue (H4): batches dropped during an upload queue up for
  // their event instead of vanishing; cancel + retry included.
  const [queuedCount, setQueuedCount] = useState(0);
  const [uploadEventId, setUploadEventId] = useState(null);
  const [uploadEventName, setUploadEventName] = useState("");
  const [failedUpload, setFailedUpload] = useState(null); // {eventId, files}
  const [pendingUpload, setPendingUpload] = useState(null); // {eventId,eventName,files}
  const [lastWatermarkChoice, setLastWatermarkChoice] = useState(null);
  const [dropzoneKey, setDropzoneKey] = useState(0);
  const queueRef = useRef([]);
  const uploadingRef = useRef(false);
  const cancelRef = useRef({ cancelled: false, xhrs: new Set() });
  // Media race guard (H12): only the latest load may paint.
  const mediaGenRef = useRef(0);
  // Delete means delete: never re-add a deleted id on poll/refresh.
  const deletedMediaIdsRef = useRef(new Set());
  const selectedIdRef = useRef(null);
  const detailRef = useRef(null);
  // Selected-event settings drafts (rename/retention/cap/date/cover/
  // online were backend-only — H9).
  const [settingsSaving, setSettingsSaving] = useState("");
  const [nameDraft, setNameDraft] = useState("");
  const [dateDraft, setDateDraft] = useState("");
  const [retentionDraft, setRetentionDraft] = useState(60);
  const [searchCapDraft, setSearchCapDraft] = useState(2000);
  const [pinReveal, setPinReveal] = useState(false);
  const settingsForRef = useRef(null);

  const selected = events.find((e) => e.id === selectedId) || null;
  useEffect(() => { selectedIdRef.current = selectedId; }, [selectedId]);
  // Sync settings drafts when a different event is opened (not on
  // every refresh of the same event, which would eat typing).
  useEffect(() => {
    if (selected && settingsForRef.current !== selected.id) {
      settingsForRef.current = selected.id;
      setNameDraft(selected.name || "");
      setDateDraft(selected.date || "");
      setRetentionDraft(selected.retention_days || 60);
      setSearchCapDraft(selected.search_cap || 2000);
      setNewPin("");
      setPinReveal(false);
    }
    if (!selected) settingsForRef.current = null;
  }, [selected]);
  const liveEvents = events.filter((ev) => ev.status !== "deleting");
  const filteredEvents = liveEvents.filter((ev) =>
    matchesQuery(eventSearch, ev.name, ev.slug, ev.date));
  const visibleMedia = media.filter((item) =>
    matchesQuery(mediaSearch, item.filename));
  // Render cap: thousands of tiles lag Safari/Mac PWA; Show more.
  const pagedMedia = visibleMedia.slice(0, mediaShown);

  const shareUrl = useMemo(
    () => (selected && !demo
      ? selected.share_url || eventShareUrl(selected.slug) : ""),
    [selected, demo]);
  // Direct guest page (preview button). Copy/QR/WhatsApp all use the
  // pretty /e/<slug> share link so every route matches.
  const joinUrl = useMemo(() => {
    if (!selected) return "";
    if (selected.join_url && !demo) return selected.join_url;
    const origin =
      typeof window !== "undefined" ? window.location.origin : "";
    return `${origin}/event?slug=${selected.slug}`;
  }, [selected, demo]);
  const guestUrl = demo ? "" : shareUrl || joinUrl;

  const selectEvent = (ev) => {
    setSelectedId(ev.id);
    setMediaSearch("");
    setMediaShown(60);
    // Mobile stacks create+list above the detail: bring the event
    // the admin just tapped into view instead of leaving them at
    // the list wondering if the tap worked.
    if (typeof window !== "undefined" && window.innerWidth < 1280) {
      setTimeout(() => detailRef.current?.scrollIntoView(
        { behavior: "smooth", block: "start" }), 60);
    }
  };

  const load = async () => {
    setLoading(true);
    setError("");
    if (demoMode) {
      setDemo(true);
      setEvents(DEMO_ADMIN_EVENTS);
      setSelectedId(DEMO_ADMIN_EVENTS[0].id);
      setLoading(false);
      return;
    }
    try {
      const data = await listEvents();
      setDemo(false);
      setEvents(data.events);
      const jobs = data.events.filter((e) => e.status === "deleting")
        .map((e) => ({ key: `event:${e.id}`, eventId: e.id, label: e.name,
          total: e.delete_total || 0, done: e.delete_done || 0, percent: 0 }));
      if (jobs.length) setDeleteJobs(jobs);
      const live = data.events.filter((e) => e.status !== "deleting");
      setSelectedId((prev) =>
        prev && live.some((e) => e.id === prev)
          ? prev
          : live[0]?.id || null
      );
    } catch (err) {
      if (isApiUnreachable(err)) {
        // Backend not deployed yet: badged demo preview.
        setDemo(true);
        setEvents(DEMO_ADMIN_EVENTS);
        setSelectedId(DEMO_ADMIN_EVENTS[0].id);
      } else {
        setError(err.message);
      }
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [demoMode]);

  const loadMedia = async (eventId = selectedId) => {
    const gen = ++mediaGenRef.current;
    if (!eventId) { setMedia([]); setMediaLoading(false); return; }
    if (demo) { setMedia(DEMO_ADMIN_MEDIA[eventId] || []); return; }
    setMediaLoading(true);
    try {
      const data = await listEventMedia(eventId);
      if (gen !== mediaGenRef.current) return; // stale: another event won
      setMedia((data.media || []).filter(
        (m) => !deletedMediaIdsRef.current.has(m.id)));
      setEvents((prev) => prev.map((ev) =>
        ev.id === eventId ? applyEventCounts(ev, data) : ev));
    } catch (err) {
      if (gen === mediaGenRef.current) setError(err.message);
    } finally {
      if (gen === mediaGenRef.current) setMediaLoading(false);
    }
  };

  useEffect(() => {
    // Never show the previous event's photos under a new event.
    setMedia([]);
    loadMedia(selectedId);
    /* eslint-disable-next-line */
  }, [selectedId, demo]);

  // Poll while any photo is still processing / indexing.
  useEffect(() => {
    if (demo || !selectedId) return;
    const pending = media.some(
      (m) => m.status !== "ready" || ["pending", "processing"].includes(m.index_status)
    );
    if (!pending) return;
    const t = setTimeout(() => loadMedia(selectedId), 4000);
    return () => clearTimeout(t);
    /* eslint-disable-next-line */
  }, [media, selectedId, demo]);


  const refreshDuplicateReport = async (eventId = selectedId, quiet = false) => {
    if (!eventId || demo) return null;
    duplicateReportEventRef.current = eventId;
    if (!quiet) setDuplicateReportLoading(true);
    try {
      const data = await getEventDuplicates(eventId, 20, 0);
      if (duplicateReportEventRef.current !== eventId) return null;
      setDuplicateReport(data);
      setDuplicateReportError("");
      return data;
    } catch (err) {
      if (duplicateReportEventRef.current === eventId && !quiet) {
        setDuplicateReportError(err.message || "Could not load duplicate report.");
      }
      return null;
    } finally {
      if (duplicateReportEventRef.current === eventId) {
        setDuplicateReportLoading(false);
      }
    }
  };

  useEffect(() => {
    duplicatePollCountRef.current = 0;
    setDuplicateReport(null);
    setDuplicateReportOpen(false);
    setDuplicateReportError("");
    if (selectedId && !demo) refreshDuplicateReport(selectedId, true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedId, demo]);

  useEffect(() => {
    if (!selectedId || demo || !duplicateReport || duplicateReport.complete) return undefined;
    if (duplicatePollCountRef.current >= 30) return undefined;
    const timer = setTimeout(() => {
      duplicatePollCountRef.current += 1;
      refreshDuplicateReport(selectedId, true);
    }, 3000);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedId, demo, duplicateReport]);

  const handleKeepDuplicateGroup = async (group) => {
    if (!selectedId || duplicateBusyKey) return;
    setDuplicateBusyKey(`keep:${group.signature}`);
    setDuplicateReportError("");
    try {
      const data = await dismissEventDuplicateGroup(selectedId, group.signature);
      setDuplicateReport(data);
      setNote("Kept both — this duplicate group will not show again unless another copy joins it.");
    } catch (err) {
      setDuplicateReportError(err.message || "Could not keep both.");
    } finally {
      setDuplicateBusyKey("");
    }
  };

  const handleDeleteDuplicateCopy = async (group, mediaItem) => {
    if (!selectedId || duplicateBusyKey) return;
    setDuplicateBusyKey(`delete:${mediaItem.id}`);
    setDuplicateReportError("");
    try {
      await deleteMediaNow(mediaItem);
      const data = await getEventDuplicates(selectedId, 20, 0);
      setDuplicateReport(data);
    } catch (err) {
      setDuplicateReportError(err.message || "Could not delete that copy.");
    } finally {
      setDuplicateBusyKey("");
    }
  };

  const handleDeleteMedia = (item) => {
    setConfirmDialog({
      title: "Delete this photo?",
      body: `"${item.filename}" will be permanently removed from this event, including its face-matching data.`,
      confirmLabel: "Delete photo",
      onConfirm: async () => {
        setConfirmDialog((d) => d && { ...d, busy: true, error: "" });
        try { await deleteMediaNow(item); setConfirmDialog(null); }
        catch (err) { setConfirmDialog((d) => d && { ...d, busy: false, error: err.message }); }
      },
    });
  };
  const deleteMediaNow = async (item) => {
    const eventId = selectedIdRef.current;
    setMediaBusyId(item.id); setError("");
    deletedMediaIdsRef.current.add(item.id);
    try {
      const data = demo ? null : await deleteEventMedia(item.id);
      if (selectedIdRef.current === eventId)
        setMedia((prev) => prev.filter((m) => m.id !== item.id));
      setEvents((prev) => prev.map((ev) => ev.id === eventId
        ? (demo
            ? { ...ev, photo_count: Math.max(0, (ev.photo_count || 1) - 1) }
            : applyEventCounts(ev, data))
        : ev));
      if (!demo && !data?.counts) loadMedia(eventId);
      if (!demo) refreshDuplicateReport(eventId, true);
      setNote("Photo deleted.");
    } catch (err) {
      deletedMediaIdsRef.current.delete(item.id);
      loadMedia(eventId);
      throw err;
    }
    finally { setMediaBusyId(null); }
  };

  const handleReindexMedia = async (item) => {
    const eventId = selectedIdRef.current;
    setMediaBusyId(item.id); setError("");
    try {
      if (demo) {
        setMedia((prev) => prev.map((m) => m.id === item.id
          ? { ...m, index_status: "indexed", face_count: m.face_count || 2 } : m));
      } else {
        const { media: updated } = await reindexEventMedia(eventId, item.id);
        if (selectedIdRef.current !== eventId) return;
        if (updated) setMedia((prev) => prev.map((m) => (m.id === item.id ? updated : m)));
        else await loadMedia(eventId);
      }
      setNote("Face indexing re-run for that photo.");
    } catch (err) { setError(err.message); }
    finally { setMediaBusyId(null); }
  };

  const handleCreate = async (e) => {
    e.preventDefault();
    if (!name.trim() || creating) return;
    if (pinEnabled && pin && !/^\d{4}$/.test(pin)) {
      setError("Event PIN must be exactly 4 digits, or leave it blank to auto-generate.");
      return;
    }
    setCreating(true);
    setError("");
    setNote("");
    try {
      if (demo) {
        // DEMO ONLY: local event, nothing is sent anywhere.
        const slug = slugify(name) || "demo-event";
        const ev = {
          id: `demo-${slug}`,
          slug,
          name: name.trim(),
          date: date || null,
          cover_url: null,
          photo_count: 0,
          pin_required: pinEnabled,
          retention_days: Number(retentionDays) || 60,
          expires_at: null,
          searches: 0,
          search_cap: 2000,
          photos_indexed: 0,
          faces: 0,
          status: "active",
        };
        setEvents((prev) => [ev, ...prev]);
        setSelectedId(ev.id);
        setNote("Demo event created locally. Upload photos and share its QR below.");
      } else {
        const { event } = await createEvent({
          name: name.trim(),
          date: date || null,
          retentionDays: Number(retentionDays) || 60,
          pinRequired: pinEnabled,
          pin: pinEnabled && pin ? pin : undefined,
        });
        setEvents((prev) => [event, ...prev]);
        setSelectedId(event.id);
        setNote("Event created. Upload photos, then print or share its QR code.");
      }
      setName("");
      setDate(todayIST());
      setRetentionDays(60);
      setPinEnabled(true);
      setPin("");
    } catch (err) {
      setError(err.message);
    } finally {
      setCreating(false);
    }
  };

  const processUploadBatch = async ({ eventId, eventName, files, watermark }) => {
    uploadingRef.current = true;
    setUploading(true);
    setUploadEventId(eventId);
    setUploadEventName(eventName);
    cancelRef.current = { cancelled: false, xhrs: new Set() };
    setProgress({ done: 0, total: files.length, loadedBytes: 0, totalBytes: 1 });
    try {
      if (demo) {
        // DEMO ONLY: simulate progress, no files leave the browser.
        for (let i = 1; i <= files.length; i++) {
          if (cancelRef.current.cancelled) break;
          await new Promise((r) => setTimeout(r, 160));
          setProgress({
            done: i, total: files.length,
            loadedBytes: i, totalBytes: files.length,
          });
        }
        if (!cancelRef.current.cancelled) {
          setEvents((prev) =>
            prev.map((ev) =>
              ev.id === eventId
                ? { ...ev, photo_count: (ev.photo_count || 0) + files.length }
                : ev
            )
          );
          if (selectedIdRef.current === eventId) {
            setMedia((prev) => [
              ...files.map((f, i) => ({
                id: `demo-upload-${Date.now()}-${i}`,
                url: URL.createObjectURL(f),
                full_url: "",
                filename: f.name,
                status: "ready",
                index_status: "indexed",
                face_count: 2,
              })),
              ...prev,
            ]);
          }
          setNote(`Demo upload finished — ${files.length} photo(s) counted locally.`);
        } else {
          setNote("Demo upload cancelled.");
        }
      } else {
        let lastProgressAt = 0;
        const throttledProgress = (p) => { const now = Date.now(); if (p.done >= p.total || now - lastProgressAt >= 500) { lastProgressAt = now; setProgress(p); } };
        const data = await uploadEventPhotosProgress(eventId, files, throttledProgress, {
          isCancelled: () => cancelRef.current.cancelled,
          onXhr: (xhr) => cancelRef.current.xhrs.add(xhr),
        }, watermark);
        if (data.errors.length) {
          setError(data.errors.join(" "));
          const realErrors = data.errors;
          if (realErrors.length) {
            const failed = files.filter((f) =>
              realErrors.some((e) => e.includes(f.name)));
            setFailedUpload({ eventId, files: failed.length ? failed : files });
          } else {
            setFailedUpload(null);
          }
        } else {
          setFailedUpload(null);
        }
        setNote(data.cancelled
          ? `Upload cancelled — ${data.uploaded} photo(s) already saved to ${eventName}.`
          : `${data.uploaded} photo(s) uploaded to ${eventName}. Watermarked previews, face indexing and duplicate checking run in the background — duplicates will be reported here.`);
        await load();
        if (selectedIdRef.current === eventId) await loadMedia(eventId);
        duplicatePollCountRef.current = 0;
        setTimeout(() => refreshDuplicateReport(eventId, true), 1500);
      }
    } catch (err) {
      setError(err.message);
      setFailedUpload({ eventId, files });
    } finally {
      uploadingRef.current = false;
      setUploading(false);
      setProgress(null);
      setUploadEventId(null);
      setUploadEventName("");
      // Remount the dropzone so its selected-file tray clears
      // instead of looking like the batch is still pending.
      setDropzoneKey((k) => k + 1);
      const next = queueRef.current.shift();
      setQueuedCount(queueRef.current.reduce((n, b) => n + b.files.length, 0));
      if (next) processUploadBatch(next);
    }
  };

  const handleFiles = (files) => {
    if (!selected || !files?.length) return;
    const target = selected;
    const filtered = filterEventUploadFiles(files);
    const photosOnly = filtered.accepted;
    const skipped = filtered.message ? [filtered.message] : [];
    if (skipped.length) setError(skipped.join(" "));
    else setError("");
    if (!photosOnly.length) return;
    setNote("");
    // ve.ai-style panel first: Apply/Opacity/Size for this batch.
    setPendingUpload({ eventId: target.id, eventName: target.name, files: photosOnly });
  };

  const confirmEventUpload = (watermark) => {
    const pending = pendingUpload;
    setPendingUpload(null);
    if (!pending) return;
    setLastWatermarkChoice(watermark);
    const batch = { ...pending, watermark };
    const photosOnly = pending.files;
    const target = { id: pending.eventId, name: pending.eventName };
    if (uploadingRef.current) {
      // Queue, never silently lose a batch dropped mid-upload.
      queueRef.current.push(batch);
      setQueuedCount(queueRef.current.reduce((n, b) => n + b.files.length, 0));
      setNote(`Queued ${photosOnly.length} photo(s) for ${target.name} — they upload automatically when the current upload finishes.`);
      return;
    }
    processUploadBatch(batch);
  };

  const cancelUpload = () => {
    cancelRef.current.cancelled = true;
    cancelRef.current.xhrs.forEach((xhr) => { try { xhr.abort(); } catch {} });
    if (queueRef.current.length) {
      queueRef.current = [];
      setQueuedCount(0);
    }
  };

  const handleDelete = () => {
    if (!selected) return;
    setConfirmDialog({
      title: `Delete "${selected.name}"?`,
      body: "This removes its photos, face-matching data and QR link permanently. Guests will no longer be able to open it.",
      confirmLabel: "Delete event",
      onConfirm: async () => {
        setConfirmDialog((d) => d && { ...d, busy: true, error: "" });
        try { await deleteEventNow(); setConfirmDialog(null); }
        catch (err) { setConfirmDialog((d) => d && { ...d, busy: false, error: err.message }); }
      },
    });
  };
  const deleteEventNow = async () => {
    if (!selected) return;
    setError("");
    setNote("");
    const deletingEvent = selected;
    try {
      const d = demo ? null : await deleteEvent(deletingEvent.id);
      // Instant remove: purge continues in the background.
      const rest = events.filter((ev) => ev.id !== deletingEvent.id);
      setEvents(rest);
      const liveRest = rest.filter((ev) => ev.status !== "deleting");
      setSelectedId(liveRest[0]?.id || null);
      if (demo) setNote("Demo event removed locally.");
      else if (d.deleted) setNote("Event deleted.");
      else {
        setDeleteJobs((prev) => [...prev.filter(
          (j) => j.key !== `event:${deletingEvent.id}`),
          { key: `event:${deletingEvent.id}`, eventId: deletingEvent.id,
            label: deletingEvent.name, total: d.total || 0,
            done: d.done || 0, percent: d.percent || 0 }]);
        setNote(`Deleting event "${deletingEvent.name}" in the background…`);
      }
    } catch (err) {
      throw err;
    }
  };

  // One saver for rename / retention / search cap / cover / online /
  // date / PIN: demo edits local state, real edits PATCH and swap in
  // the server's event (never another event's row).
  const saveSettings = async (fields, noteText, demoPatch) => {
    if (!selected) return false;
    const eventId = selected.id;
    setError("");
    try {
      if (demo) {
        setEvents((prev) => prev.map((ev) =>
          ev.id === eventId ? { ...ev, ...demoPatch } : ev));
      } else {
        const { event } = await updateEvent(eventId, fields);
        setEvents((prev) => prev.map((ev) =>
          ev.id === eventId ? event : ev));
      }
      if (noteText) setNote(noteText);
      return true;
    } catch (err) {
      setError(err.message);
      return false;
    }
  };

  const handlePinToggle = async (enable) => {
    if (!selected || pinSaving) return;
    if (enable && !/^\d{4}$/.test(newPin)) {
      setError("Event PIN must be exactly 4 digits.");
      return;
    }
    setPinSaving(true);
    const ok = await saveSettings(
      enable ? { pin_enabled: true, pin: newPin } : { pin_enabled: false },
      enable
        ? (selected.pin_required
            ? "Event PIN changed — guests need the new PIN from now."
            : "Event PIN set — guests will need it to search.")
        : "Event PIN removed — QR-only guest access.",
      { pin_required: enable, pin_display: enable ? newPin : null });
    if (ok) setNewPin("");
    setPinSaving(false);
  };

  const confirmRemovePin = () => {
    setConfirmDialog({
      title: "Remove the event PIN?",
      body: "Anyone with the QR/link will be able to search with a selfie. You can turn a PIN back on any time.",
      confirmLabel: "Remove PIN",
      onConfirm: async () => {
        setConfirmDialog((d) => d && { ...d, busy: true, error: "" });
        await handlePinToggle(false);
        setConfirmDialog(null);
      },
    });
  };

  const handleDateSave = async () => {
    if (!selected || dateSaving) return;
    setDateSaving(true);
    await saveSettings(
      { event_date: dateDraft },
      dateDraft ? "Event date updated." : "Event date cleared.",
      { date: dateDraft || null });
    setDateSaving(false);
  };

  const copyJoinLink = async () => {
    try {
      await navigator.clipboard.writeText(guestUrl);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      setError("Could not copy — copy the join link manually.");
    }
  };

  const downloadQrPng = () => {
    const a = document.createElement("a");
    a.href = qrPngDataUrl(guestUrl, 1024);
    a.download = `${selected.slug}-qr.png`;
    document.body.appendChild(a);
    a.click();
    a.remove();
  };

  // Branded printable standee (PNG): logo, event name, pretty-link
  // QR and PIN — ready to print for the venue table.
  const downloadStandee = async () => {
    const W = 1080, H = 1440;
    const canvas = document.createElement("canvas");
    canvas.width = W; canvas.height = H;
    const ctx = canvas.getContext("2d");
    ctx.fillStyle = "#FAF7F2"; ctx.fillRect(0, 0, W, H);
    ctx.strokeStyle = "#521324"; ctx.lineWidth = 6;
    ctx.strokeRect(36, 36, W - 72, H - 72);
    ctx.fillStyle = "#171214"; ctx.textAlign = "center";
    const loadImg = (src) => new Promise((resolve) => {
      const img = new Image();
      img.onload = () => resolve(img);
      img.onerror = () => resolve(null);
      img.src = src;
    });
    const logo = await loadImg("/dknott-logo-round.svg");
    if (logo) ctx.drawImage(logo, W / 2 - 70, 80, 140, 140);
    ctx.font = "600 34px Georgia, serif";
    ctx.fillText("Dknott Events", W / 2, 280);
    ctx.font = "64px Georgia, serif";
    ctx.fillText("Scan here, get", W / 2, 380);
    ctx.fillStyle = "#521324";
    ctx.fillText("your photos", W / 2, 460);
    ctx.fillStyle = "#171214";
    const qr = await loadImg(qrPngDataUrl(guestUrl, 1024));
    if (qr) ctx.drawImage(qr, W / 2 - 260, 520, 520, 520);
    ctx.font = "44px Georgia, serif";
    const name = selected.name.length > 34
      ? `${selected.name.slice(0, 33)}…` : selected.name;
    ctx.fillText(name, W / 2, 1130);
    ctx.font = "30px sans-serif"; ctx.fillStyle = "#6F6A64";
    ctx.fillText("One selfie finds only the photos you are in.", W / 2, 1190);
    if (selected.pin_required && selected.pin_display) {
      ctx.font = "bold 40px sans-serif"; ctx.fillStyle = "#521324";
      ctx.fillText(`Event PIN: ${selected.pin_display}`, W / 2, 1270);
    }
    ctx.font = "26px sans-serif"; ctx.fillStyle = "#6F6A64";
    ctx.fillText("by Dknott Photography", W / 2, 1350);
    const a = document.createElement("a");
    a.href = canvas.toDataURL("image/png");
    a.download = `${selected.slug}-standee.png`;
    document.body.appendChild(a);
    a.click();
    a.remove();
  };

  const downloadQrSvg = () => {
    const blob = new Blob([qrSvg(guestUrl)], { type: "image/svg+xml" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${selected.slug}-qr.svg`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 5000);
  };

  const totals = {
    events: liveEvents.length,
    photos: liveEvents.reduce((s, e) => s + (e.photo_count || 0), 0),
    searches: liveEvents.reduce((s, e) => s + (e.searches || 0), 0),
    pinProtected: liveEvents.filter((e) => e.pin_required).length,
  };

  return (
    <div className="mt-8">
      <div className="flex flex-wrap items-center gap-3">
        <h2 style={serif} className="text-[32px] font-normal leading-tight">
          All <em className="text-[var(--admin-accent)]">events</em>
        </h2>
        <button
          type="button"
          onClick={load}
          className="ml-auto inline-flex min-h-[44px] items-center gap-1.5 rounded-full px-3 text-sm font-semibold text-[var(--admin-accent)] transition hover:bg-[var(--admin-soft)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--admin-accent)]"
        >
          <IconRefresh size={15} /> Refresh
        </button>
      </div>
      <p className="mt-1.5 max-w-[640px] text-[15px] leading-relaxed text-warmgrey">
        Guests scan the event QR, take one selfie, and see only the photos
        they appear in. Selfies are never stored; photos and face data are
        deleted when retention ends.
      </p>

      {demo && (
        <div
          role="status"
          className="mt-5 rounded-[14px] border border-[var(--admin-line)] bg-[var(--admin-soft)] px-4 py-3 text-sm font-medium text-[var(--admin-text)]"
        >
          <strong>Demo preview.</strong> These are sample events — creating,
          uploading or deleting here changes only this screen and is not
          saved to your studio.
        </div>
      )}

      <div className="mt-6 grid grid-cols-2 gap-3 sm:gap-4 xl:grid-cols-4">
        {[
          [totals.events, "Events"],
          [totals.photos, "Event photos"],
          [totals.searches, "Guest searches"],
          [totals.pinProtected, "PIN-protected"],
        ].map(([n, label]) => (
          <div key={label} className="card min-w-0 p-4 sm:p-5">
            <p className="font-serif text-[32px] leading-none text-ink sm:text-[38px]">{n}</p>
            <p className="mt-2 text-[13px] font-medium text-warmgrey">{label}</p>
          </div>
        ))}
      </div>

      {error && (
        <div
          className="mt-5 rounded-[14px] border border-[rgba(214,69,69,0.4)] bg-[#FDF1F1] px-4 py-3 text-sm font-medium text-[#B32626]"
          role="alert"
        >
          {error}
        </div>
      )}
      {note && (
        <div className="mt-5 rounded-[14px] border border-[var(--admin-line)] bg-[var(--admin-soft)] px-4 py-3 text-sm font-medium text-[var(--admin-text)]" role="status">
          {note}
        </div>
      )}
      {deleteJobs.length > 0 && (
        <div role="status" className="mt-4 space-y-2">
          {deleteJobs.map((job) => (
            <div key={job.key} className="rounded-[14px] border border-hairline bg-white px-4 py-3 shadow-soft">
              <div className="flex items-center justify-between gap-3 text-sm font-semibold text-ink">
                <span className="min-w-0 truncate">Deleting event “{job.label}”…</span>
                <span className="shrink-0 text-warmgrey">{job.total ? `${job.done || 0}/${job.total} · ${job.percent || 0}%` : "working"}</span>
              </div>
              <div className="mt-2 h-2 overflow-hidden rounded-full bg-[var(--admin-soft)]">
                <div className="h-full rounded-full bg-[var(--admin-accent)] transition-all duration-500" style={{ width: `${Math.max(4, job.percent || 0)}%` }} />
              </div>
              <p className="mt-1.5 text-xs text-warmgrey">Already removed from your studio and guest QR. You can keep working.</p>
            </div>
          ))}
        </div>
      )}

      {pendingUpload && (
        <UploadWatermarkPanel
          files={pendingUpload.files}
          initial={lastWatermarkChoice || { apply: true, opacity: 85, size: 9 }}
          contextLabel={pendingUpload.eventName}
          onCancel={() => setPendingUpload(null)}
          onConfirm={confirmEventUpload} />
      )}
      <ConfirmDialog dialog={confirmDialog} onClose={() => setConfirmDialog(null)} />
      <DuplicateReportDialog
        open={duplicateReportOpen}
        report={duplicateReport}
        loading={duplicateReportLoading}
        error={duplicateReportError}
        busyKey={duplicateBusyKey}
        onClose={() => setDuplicateReportOpen(false)}
        onRefresh={() => refreshDuplicateReport(selectedId)}
        onKeepBoth={handleKeepDuplicateGroup}
        onDeleteCopy={handleDeleteDuplicateCopy}
      />
      <div className="mt-8 grid items-start gap-6 xl:grid-cols-[300px_minmax(0,1fr)]">
        {/* ------- left: create + list ------- */}
        <div className="min-w-0 xl:sticky xl:top-24 xl:max-h-[calc(100vh-7rem)] xl:self-start xl:overflow-y-auto xl:overscroll-contain xl:pb-2 xl:pr-1.5 [scrollbar-width:thin]">
          <form
            id="new-event-form"
            onSubmit={handleCreate}
            className="card scroll-mt-28 p-5"
          >
            <p className="eyebrow" style={{ color: "var(--admin-muted)" }}>New event</p>
            <label className="mt-4 block text-[13px] font-semibold text-ink" htmlFor="event-name">
              Event name
            </label>
            <input
              id="event-name"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Ananya & Rohan — Reception"
              maxLength={120}
              className={`${fieldCls} mt-1.5 w-full`}
            />
            <label className="mt-4 block text-[13px] font-semibold text-ink" htmlFor="event-date">
              Event date
            </label>
            <input
              id="event-date"
              type="date"
              value={date}
              onChange={(e) => setDate(e.target.value)}
              className={`${fieldCls} mt-1.5 w-full`}
            />
            <p className="mt-1.5 text-[12.5px] leading-relaxed text-warmgrey">
              Filled automatically with today — change it if the event is
              on another day, or clear it to show no date.
              {date !== todayIST() && (
                <button type="button"
                  className="ml-1 inline-flex min-h-[44px] items-center px-1.5 font-bold text-[var(--admin-accent)] underline underline-offset-2"
                  onClick={() => setDate(todayIST())}>Use today</button>)}
              {date && (
                <button type="button"
                  className="ml-1 inline-flex min-h-[44px] items-center px-1.5 font-bold text-[var(--admin-accent)] underline underline-offset-2"
                  onClick={() => setDate("")}>Clear</button>)}
            </p>
            <label className="mt-4 block text-[13px] font-semibold text-ink" htmlFor="event-retention">
              Keep photos for (days)
            </label>
            <Dropdown id="event-retention" className="mt-1.5" ariaLabel="Keep photos for (days)"
              value={String(retentionDays)}
              options={[30, 60, 90, 180, 365].map((d) => ({ value: String(d), label: `${d} days` }))}
              onChange={(v) => setRetentionDays(Number(v))} />
            <p className="mt-1.5 text-[12.5px] leading-relaxed text-warmgrey">
              Default 60 days, then photos and face data are deleted
              automatically.
            </p>
            <div className="mt-4 flex items-center justify-between gap-3">
              <span className="text-[13px] font-semibold text-ink" id="event-pin-switch-label">
                Require a guest PIN
              </span>
              <button
                type="button"
                role="switch"
                aria-checked={pinEnabled}
                aria-labelledby="event-pin-switch-label"
                onClick={() => setPinEnabled((v) => !v)}
                className={`relative h-11 w-[68px] shrink-0 rounded-full border border-[var(--admin-line)] transition focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--admin-accent)] ${
                  pinEnabled ? "bg-[var(--admin-primary-bg)]" : "bg-[var(--admin-soft)]"
                }`}
              >
                <span
                  aria-hidden="true"
                  className={`absolute top-1.5 h-8 w-8 rounded-full shadow transition-all ${
                    pinEnabled ? "left-[30px] bg-[var(--admin-on-primary)]" : "left-1.5 bg-[var(--admin-muted)]"
                  }`}
                />
              </button>
            </div>
            <p className="mt-1.5 text-[12.5px] leading-relaxed text-warmgrey">
              On by default — guests need the PIN as well as the QR/link.
              Leave the PIN blank and one is generated for you (shown
              after creating, included in the share text).
            </p>
            {pinEnabled && (
              <input
                value={pin}
                onChange={(e) => setPin(e.target.value.replace(/\D/g, "").slice(0, 4))}
                type="password"
                inputMode="numeric"
                autoComplete="off"
                placeholder="4-digit PIN (blank = auto)"
                aria-label="Event PIN"
                maxLength={4}
                className={`${fieldCls} mt-3 w-full text-center text-[17px] font-semibold tracking-[0.35em]`}
              />
            )}
            <button
              type="submit"
              disabled={creating || !name.trim()}
              className={`${btnPrimaryCls} mt-5 w-full`}
            >
              {creating ? "Creating…" : "Create event"}
            </button>
            {!name.trim() && (
              <p className="mt-2 text-center text-[12.5px] text-warmgrey">Type an event name to enable Create.</p>
            )}
            {pinEnabled && pin.length > 0 && pin.length !== 4 && (
              <p className="mt-2 text-center text-[12.5px] font-medium text-warmgrey">PIN needs {4 - pin.length} more digit{pin.length === 3 ? "" : "s"}.</p>
            )}
          </form>

          <p className="eyebrow mt-8" style={{ color: "var(--admin-muted)" }}>Your events</p>
          <SearchBar className="mt-3" id="event-search" value={eventSearch}
            onChange={setEventSearch} placeholder="Search name or link…"
            resultCount={filteredEvents.length} totalCount={liveEvents.length} />
          <div className="mt-3 space-y-1">
            {loading && <p className="text-sm text-warmgrey">Loading events…</p>}
            {!loading && liveEvents.length > 0 && filteredEvents.length === 0 && (
              <p className="text-sm leading-relaxed text-warmgrey">
                No event matches “{eventSearch}”.
              </p>
            )}
            {!loading && liveEvents.length === 0 && (
              <p className="text-sm leading-relaxed text-warmgrey">
                No events yet. Create the first one above — guests join with
                its QR code.
              </p>
            )}
            {filteredEvents.map((ev) => (
              <button
                key={ev.id}
                type="button"
                onClick={() => selectEvent(ev)}
                aria-current={ev.id === selectedId ? "true" : undefined}
                className="flex min-h-[56px] w-full items-center gap-3 rounded-[14px] px-3.5 py-2.5 text-left text-sm transition hover:bg-[var(--admin-hover)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--admin-accent)]"
                style={{
                  borderLeft: `3px solid ${ev.id === selectedId ? "var(--admin-accent)" : "transparent"}`,
                  backgroundColor: ev.id === selectedId ? "var(--admin-soft)" : "transparent",
                }}
              >
                {ev.cover_url ? (
                  <img
                    src={resolveUrl(ev.cover_url)}
                    alt=""
                    onError={(e) => { e.currentTarget.style.display = "none"; }}
                    className="aspect-[4/3] w-14 shrink-0 rounded-[10px] bg-[var(--admin-soft)] object-cover object-[center_18%]"
                    loading="lazy" decoding="async"
                  />
                ) : (
                  <span
                    aria-hidden="true"
                    className="flex aspect-[4/3] w-14 shrink-0 items-center justify-center rounded-[10px] bg-[var(--admin-soft)] font-serif text-[18px] text-[var(--admin-accent)]"
                  >
                    {ev.name.charAt(0)}
                  </span>
                )}
                <span className="min-w-0 flex-1">
                  <span
                    className={`block truncate ${ev.id === selectedId ? "font-semibold text-ink" : "font-medium text-[var(--admin-text)]"}`}
                  >
                    {ev.name}
                  </span>
                  <span className="block text-xs text-warmgrey">
                    {eventAdminCounts(ev).total} photos
                    {eventAdminCounts(ev).label ? ` · ${eventAdminCounts(ev).label}` : ""}
                    {ev.pin_required ? " · PIN on" : ""}
                    {ev.is_online === false ? " · Offline" : ""}
                    {ev.date ? ` · ${formatDate(ev.date)}` : ""}
                  </span>
                </span>
              </button>
            ))}
          </div>
        </div>

        {/* ------- right: selected event ------- */}
        <div className="min-w-0 scroll-mt-24" ref={detailRef}>
          {!selected && !loading && (
            <div className="card p-8 text-center">
              <p className="text-sm text-warmgrey">
                Create or select an event to upload photos and get its guest
                QR code.
              </p>
            </div>
          )}

          {selected && (
            <>
              <div className="card overflow-hidden">
                <div className="grid sm:grid-cols-[1fr_240px]">
                  <div className="min-w-0 p-5 sm:p-7">
                    <h3 style={serif} className="text-[28px] font-normal leading-tight">
                      {selected.name}
                    </h3>
                    <div className="mt-2.5 flex flex-wrap items-center gap-x-3 gap-y-1.5 text-[13px] text-warmgrey">
                      {selected.pin_required ? (
                        <span className="inline-flex items-center gap-1 rounded-full bg-sage px-2.5 py-0.5 text-xs font-semibold text-[#1E6B45]">
                          <IconLock size={11} /> PIN {pinReveal ? (selected.pin_display || "••••") : "••••"}
                          <button type="button" onClick={() => setPinReveal((v) => !v)}
                            className="-my-1.5 ml-1 inline-flex min-h-[44px] items-center px-1.5 font-bold underline underline-offset-2">
                            {pinReveal ? "Hide" : "Show"}
                          </button>
                        </span>
                      ) : (
                        <span className="rounded-full bg-peach px-2.5 py-0.5 text-xs font-semibold text-[#8A5A12]">
                          QR-only access
                        </span>
                      )}
                      <span>{eventAdminCounts(selected).total} photos{eventAdminCounts(selected).label ? ` · ${eventAdminCounts(selected).label}` : ""}</span>
                      {selected.photos_indexed != null && (
                        <span>{selected.photos_indexed} face-indexed</span>
                      )}
                      {selected.searches != null && (
                        <span>
                          {selected.searches} searches
                          {selected.search_cap ? ` of ${selected.search_cap}` : ""}
                        </span>
                      )}
                      {selected.date && <span>{formatDate(selected.date)}</span>}
                      <span>
                        Kept {selected.retention_days} days from creation
                        {selected.expires_at
                          ? ` · deletes ${formatDate(selected.expires_at)}`
                          : ""}
                      </span>
                      {selected.is_online === false && (
                        <span className="rounded-full bg-[#FDF1F1] px-2.5 py-0.5 text-xs font-semibold text-[#B32626]">
                          Offline for guests
                        </span>
                      )}
                    </div>

                    <p className="mt-6 text-[13px] font-medium text-warmgrey">
                      Guest join link
                    </p>
                    <div className="mt-1.5 flex gap-2">
                      <p className="min-w-0 flex-1 truncate rounded-[14px] border border-hairline bg-ivory px-3.5 py-3 text-sm text-ink">
                        {demo ? "Demo preview — no real guest link" : guestUrl}
                      </p>
                      <button type="button" onClick={copyJoinLink} disabled={demo}
                        className={`${btnOutlineCls} shrink-0 disabled:opacity-50`}>
                        <IconCopy size={15} /> {copied ? "Copied" : "Copy"}
                      </button>
                    </div>
                    <div className="mt-3 flex flex-wrap gap-2.5">
                      {demo ? (
                        <span className="text-[13px] text-warmgrey">
                          WhatsApp / QR sharing is disabled in demo preview
                          so a sample link is never printed by mistake.
                        </span>
                      ) : (
                        <>
                          <a
                            href={`https://wa.me/?text=${encodeURIComponent(
                              `Your event photos are ready. Open this link, take one selfie, and get only the photos you are in: ${guestUrl}${selected.pin_required && selected.pin_display ? `\nEvent PIN: ${selected.pin_display}` : ""}`
                            )}`}
                            target="_blank"
                            rel="noreferrer"
                            className={btnOutlineCls}
                          >
                            Share on WhatsApp
                          </a>
                          <a
                            href={joinUrl}
                            target="_blank"
                            rel="noreferrer"
                            className={btnOutlineCls}
                          >
                            Preview guest page
                          </a>
                          <button type="button" onClick={() => setShareOpen(true)}
                            className={btnOutlineCls}><span className="inline-flex items-center gap-2"><IconShare size={16} /> Share…</span></button>
                          <ShareSheet open={shareOpen} onClose={() => setShareOpen(false)}
                            title={selected.name} url={guestUrl}
                            text={`Your event photos are ready. Open this link, take one selfie, and get only the photos you are in: ${guestUrl}${selected.pin_required && selected.pin_display ? `\nEvent PIN: ${selected.pin_display}` : ""}`}
                            qrUrl={qrPngDataUrl(guestUrl, 1024)} />
                        </>
                      )}
                    </div>

                    {/* Event settings: rename / date / retention /
                        search cap / online (backend existed, UI did not) */}
                    <div className="mt-7 border-t border-hairline pt-5">
                      <p className="text-[13px] font-semibold text-ink">Event settings</p>
                      <div className="mt-3 grid gap-4 sm:grid-cols-2">
                        <div className="min-w-0">
                          <label className="block text-[13px] font-semibold text-ink" htmlFor="selected-event-name">
                            Event name
                          </label>
                          <div className="mt-1.5 flex gap-2">
                            <input id="selected-event-name" value={nameDraft}
                              onChange={(e) => setNameDraft(e.target.value)}
                              maxLength={120} className={`${fieldCls} min-w-0 flex-1`} />
                            <button type="button"
                              disabled={settingsSaving === "name" || !nameDraft.trim() || nameDraft.trim() === selected.name}
                              onClick={async () => {
                                setSettingsSaving("name");
                                await saveSettings({ name: nameDraft.trim() },
                                  "Event renamed. The guest link stays the same.",
                                  { name: nameDraft.trim() });
                                setSettingsSaving("");
                              }}
                              className={`${btnOutlineCls} shrink-0`}>
                              {settingsSaving === "name" ? "Saving…" : "Rename"}
                            </button>
                          </div>
                          <p className="mt-1.5 text-[12.5px] text-warmgrey">
                            Renaming does not change the QR/link.
                          </p>
                        </div>
                        <div className="min-w-0">
                          <label className="block text-[13px] font-semibold text-ink" htmlFor="selected-event-date">
                            Event date
                          </label>
                          <div className="mt-1.5 flex flex-wrap items-center gap-2">
                            <input id="selected-event-date" type="date"
                              value={dateDraft} disabled={dateSaving}
                              onChange={(e) => setDateDraft(e.target.value)}
                              className={`${fieldCls} w-[170px] max-w-full`} />
                            <button type="button" disabled={dateSaving || dateDraft === (selected.date || "")}
                              onClick={handleDateSave} className={btnOutlineCls}>
                              {dateSaving ? "Saving…" : "Save date"}
                            </button>
                            {dateDraft !== todayIST() && (
                              <button type="button" className="inline-flex min-h-[44px] items-center px-1.5 text-[13px] font-bold text-[var(--admin-accent)] underline underline-offset-2"
                                onClick={() => setDateDraft(todayIST())}>Use today</button>)}
                            {dateDraft && (
                              <button type="button" className="inline-flex min-h-[44px] items-center px-1.5 text-[13px] font-bold text-[var(--admin-accent)] underline underline-offset-2"
                                onClick={() => setDateDraft("")}>Clear</button>)}
                          </div>
                          <p className="mt-1.5 text-[12.5px] text-warmgrey">
                            Guests see this date. Nothing saves until you tap Save date.
                          </p>
                        </div>
                        <div className="min-w-0">
                          <label className="block text-[13px] font-semibold text-ink" htmlFor="selected-event-retention">
                            Keep photos for
                          </label>
                          <div className="mt-1.5 flex gap-2">
                            <Dropdown id="selected-event-retention" className="min-w-0 flex-1"
                              ariaLabel="Keep photos for"
                              value={String(retentionDraft)}
                              options={[...new Set([30, 60, 90, 180, 365, retentionDraft])]
                                .sort((a, b) => a - b)
                                .map((d) => ({ value: String(d), label: `${d} days` }))}
                              onChange={(v) => setRetentionDraft(Number(v))} />
                            <button type="button"
                              disabled={settingsSaving === "retention" || retentionDraft === selected.retention_days}
                              onClick={async () => {
                                setSettingsSaving("retention");
                                await saveSettings({ retention_days: retentionDraft },
                                  `Retention set to ${retentionDraft} days from creation.`,
                                  { retention_days: retentionDraft });
                                setSettingsSaving("");
                              }}
                              className={`${btnOutlineCls} shrink-0`}>
                              {settingsSaving === "retention" ? "Saving…" : "Save"}
                            </button>
                          </div>
                          <p className="mt-1.5 text-[12.5px] leading-relaxed text-warmgrey">
                            Counted from the day the event was created
                            {selected.expires_at ? ` — deletes ${formatDate(selected.expires_at)}` : ""}.
                            Shortening it can delete photos sooner.
                          </p>
                        </div>
                        <div className="min-w-0">
                          <label className="block text-[13px] font-semibold text-ink" htmlFor="selected-event-search-cap">
                            Guest search limit
                          </label>
                          <div className="mt-1.5 flex gap-2">
                            <input id="selected-event-search-cap" type="number"
                              min={1} max={20000} value={searchCapDraft}
                              onChange={(e) => setSearchCapDraft(e.target.value)}
                              className={`${fieldCls} min-w-0 flex-1`} />
                            <button type="button"
                              disabled={settingsSaving === "cap" || Number(searchCapDraft) === selected.search_cap
                                || !(Number(searchCapDraft) >= 1 && Number(searchCapDraft) <= 20000)}
                              onClick={async () => {
                                setSettingsSaving("cap");
                                await saveSettings({ search_cap: Number(searchCapDraft) },
                                  `Search limit set to ${Number(searchCapDraft)}.`,
                                  { search_cap: Number(searchCapDraft) });
                                setSettingsSaving("");
                              }}
                              className={`${btnOutlineCls} shrink-0`}>
                              {settingsSaving === "cap" ? "Saving…" : "Save"}
                            </button>
                          </div>
                          <p className="mt-1.5 text-[12.5px] text-warmgrey">
                            {selected.searches ?? 0} searches used
                            {selected.search_cap ? ` of ${selected.search_cap}` : ""}.
                          </p>
                        </div>
                      </div>
                      <div className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-[14px] bg-ivory px-4 py-3">
                        <div className="min-w-0">
                          <p className="text-[13px] font-semibold text-ink" id="event-online-label">
                            Event online for guests
                          </p>
                          <p className="text-[12.5px] text-warmgrey">
                            Off pauses guest access without deleting anything.
                          </p>
                        </div>
                        <button
                          type="button" role="switch"
                          aria-checked={selected.is_online !== false}
                          aria-labelledby="event-online-label"
                          disabled={settingsSaving === "online"}
                          onClick={async () => {
                            const next = selected.is_online === false;
                            setSettingsSaving("online");
                            await saveSettings({ is_online: next },
                              next ? "Event is online for guests." : "Event is offline — guests cannot open it.",
                              { is_online: next });
                            setSettingsSaving("");
                          }}
                          className={`relative h-11 w-[68px] shrink-0 rounded-full border border-[var(--admin-line)] transition focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--admin-accent)] disabled:opacity-50 ${selected.is_online !== false ? "bg-[var(--admin-primary-bg)]" : "bg-[var(--admin-soft)]"}`}
                        >
                          <span aria-hidden="true"
                            className={`absolute top-1.5 h-8 w-8 rounded-full shadow transition-all ${selected.is_online !== false ? "left-[30px] bg-[var(--admin-on-primary)]" : "left-1.5 bg-[var(--admin-muted)]"}`} />
                        </button>
                      </div>
                      {selected.cover_media_id && (
                        <button type="button"
                          disabled={settingsSaving === "cover"}
                          onClick={async () => {
                            setSettingsSaving("cover");
                            await saveSettings({ cover_media_id: null },
                              "Cover cleared — the oldest photo is used again.",
                              { cover_media_id: null });
                            setSettingsSaving("");
                          }}
                          className="mt-2 inline-flex min-h-[44px] items-center px-1.5 text-[13px] font-bold text-[var(--admin-accent)] underline underline-offset-2">
                          Clear chosen cover photo
                        </button>
                      )}
                    </div>

                    {/* PIN management */}
                    <div className="mt-7 border-t border-hairline pt-5">
                      <p className="text-[13px] font-semibold text-ink">Guest PIN</p>
                      {selected.pin_required ? (
                        <>
                          <p className="mt-2 text-sm text-warmgrey">
                            Guests must enter PIN {pinReveal ? (selected.pin_display || "(set once to display)") : "••••"} before searching.
                          </p>
                          <div className="mt-3 flex flex-wrap items-center gap-2.5">
                            <input
                              value={newPin}
                              onChange={(e) =>
                                setNewPin(e.target.value.replace(/\D/g, "").slice(0, 4))
                              }
                              type="password"
                              inputMode="numeric"
                              autoComplete="off"
                              placeholder="New 4-digit PIN"
                              aria-label="New event PIN"
                              maxLength={4}
                              className={`${fieldCls} w-40 max-w-full text-center font-semibold tracking-[0.3em]`}
                            />
                            <button
                              type="button"
                              onClick={() => handlePinToggle(true)}
                              disabled={pinSaving || newPin.length !== 4}
                              className={btnOutlineCls}
                            >
                              {pinSaving ? "Saving…" : "Change PIN"}
                            </button>
                            <button
                              type="button"
                              onClick={confirmRemovePin}
                              disabled={pinSaving}
                              className={btnOutlineCls}
                            >
                              Remove PIN
                            </button>
                            <button
                              type="button"
                              onClick={async () => {
                                try {
                                  if (!demo) await resetEventLockout(selected.id);
                                  setNote("PIN lockout cleared — guests can try again.");
                                } catch (err) { setError(err.message); }
                              }}
                              className={btnOutlineCls}
                            >
                              Clear PIN lockout
                            </button>
                          </div>
                          <p className="mt-1.5 text-[12.5px] text-warmgrey">
                            Changing the PIN keeps protection on the whole
                            time — no QR-only window.
                          </p>
                        </>
                      ) : (
                        <div className="mt-2 flex flex-wrap items-center gap-2.5">
                          <input
                            value={newPin}
                            onChange={(e) =>
                              setNewPin(e.target.value.replace(/\D/g, "").slice(0, 4))
                            }
                            type="password"
                            inputMode="numeric"
                            autoComplete="off"
                            placeholder="4-digit PIN"
                            aria-label="New event PIN"
                            maxLength={4}
                            className={`${fieldCls} w-36 max-w-full text-center font-semibold tracking-[0.3em]`}
                          />
                          <button
                            type="button"
                            onClick={() => handlePinToggle(true)}
                            disabled={pinSaving || newPin.length !== 4}
                            className={btnOutlineCls}
                          >
                            {pinSaving ? "Saving…" : "Turn PIN on"}
                          </button>
                          <span className="text-[12.5px] text-warmgrey">
                            {newPin.length === 4 ? "Ready — guests will need this PIN." : `Type a 4-digit PIN to enable (${newPin.length}/4).`}
                          </span>
                        </div>
                      )}
                    </div>
                  </div>

                  {/* QR standee preview + downloads (QR generated in-browser) */}
                  <div className="border-t border-hairline bg-ivory p-6 text-center sm:border-l sm:border-t-0">
                    <img
                      src="/dknott-logo-round.svg"
                      alt="Dknott Photography"
                      className="mx-auto h-11 w-11 rounded-full border border-hairline object-cover"
                    />
                    <p className="mt-2.5 font-serif text-[20px] leading-tight">
                      Scan here, get <em className="text-[var(--admin-accent)]">your photos</em>
                    </p>
                    <div
                      className="mx-auto mt-4 w-40 overflow-hidden rounded-[14px] ring-1 ring-hairline [&>svg]:block [&>svg]:h-auto [&>svg]:w-full"
                      role="img"
                      aria-label={`QR code for ${selected.name}`}
                      dangerouslySetInnerHTML={{ __html: qrSvg(demo ? joinUrl : guestUrl) }}
                    />
                    <p className="mt-3 truncate font-serif text-[17px]">{selected.name}</p>
                    <p className="text-[11px] font-semibold uppercase tracking-[0.16em] text-warmgrey">
                      Dknott Events
                    </p>
                    <div className="mt-4 flex flex-col gap-2">
                      <button type="button" onClick={downloadStandee} disabled={demo}
                        className={`${btnPrimaryCls} whitespace-nowrap px-4 text-[13px] disabled:opacity-50`}>
                        <IconDownload size={15} /> Print standee (PNG)
                      </button>
                      <button type="button" onClick={downloadQrPng} disabled={demo}
                        className={`${btnOutlineCls} whitespace-nowrap px-4 text-[13px] disabled:opacity-50`}>
                        <IconDownload size={15} /> Download QR (PNG)
                      </button>
                      <button type="button" onClick={downloadQrSvg} disabled={demo}
                        className={`${btnOutlineCls} whitespace-nowrap px-4 text-[13px] disabled:opacity-50`}>
                        <IconDownload size={15} /> Download QR (SVG)
                      </button>
                      {demo && (
                        <p className="text-[12px] text-warmgrey">
                          Downloads disabled in demo preview.
                        </p>
                      )}
                    </div>
                  </div>
                </div>
              </div>

              {/* upload */}
              <div className="card mt-6 p-5 sm:p-7">
                <h3 style={serif} className="text-[24px] font-normal">
                  Upload event photos
                </h3>
                <p className="mt-1.5 text-sm leading-relaxed text-warmgrey">
                  JPEG or PNG, ten files at a time. Faces are indexed as
                  photos arrive, so guests can find themselves during the
                  event.
                </p>
                <div className="mt-4">
                  <UploadDropzone
                    key={dropzoneKey}
                    onFiles={handleFiles}
                    uploading={uploading}
                    accept={EVENT_UPLOAD_ACCEPT}
                    validateFiles={filterEventUploadFiles}
                    label={uploading
                      ? `Uploading to ${uploadEventName} — drop more to queue`
                      : "Drop event photos here or click to browse"}
                    hint="JPG or PNG · uploads 10 at a time · extra batches queue automatically"
                  />
                </div>
                {queuedCount > 0 && (
                  <p role="status" className="mt-3 rounded-[14px] border border-[var(--admin-line)] bg-[var(--admin-soft)] px-4 py-3 text-sm font-medium text-[var(--admin-text)]">
                    {queuedCount} photo(s) queued — they upload automatically
                    when the current upload finishes.
                  </p>
                )}
                {failedUpload && failedUpload.eventId === selected.id && !uploading && (
                  <div className="mt-3 flex flex-wrap items-center gap-3 rounded-[14px] border border-[rgba(214,69,69,0.4)] bg-[#FDF1F1] px-4 py-3">
                    <p className="text-sm font-medium text-[#B32626]">
                      {failedUpload.files.length} photo(s) did not upload.
                    </p>
                    <button type="button"
                      onClick={() => {
                        const retry = { eventId: selected.id, eventName: selected.name, files: failedUpload.files };
                        setFailedUpload(null);
                        processUploadBatch(retry);
                      }}
                      className={btnOutlineCls}>
                      Retry failed photos
                    </button>
                  </div>
                )}
                {uploading && progress && uploadEventId === selected.id && (
                  <div className="mt-4" aria-live="polite">
                    <div className="flex justify-between text-[13px] text-warmgrey">
                      <span>
                        Uploading to {uploadEventName}: {progress.done} of {progress.total}…
                      </span>
                      <span className="font-semibold text-[var(--admin-accent)]">
                        {progress.totalBytes > 0
                          ? Math.min(
                              100,
                              Math.round((progress.loadedBytes / progress.totalBytes) * 100)
                            )
                          : 0}
                        %
                      </span>
                    </div>
                    <div className="mt-2 h-2 overflow-hidden rounded-full bg-[var(--admin-soft)]">
                      <div
                        className="h-full rounded-full bg-[var(--admin-accent)] transition-all"
                        style={{
                          width: `${
                            progress.totalBytes > 0
                              ? Math.min(100, (progress.loadedBytes / progress.totalBytes) * 100)
                              : 0
                          }%`,
                        }}
                      />
                    </div>
                    <button type="button" onClick={cancelUpload}
                      className={`${btnOutlineCls} mt-3`}>
                      Cancel upload{queuedCount > 0 ? " and clear queue" : ""}
                    </button>
                  </div>
                )}
                {uploading && uploadEventId && uploadEventId !== selected.id && (
                  <p role="status" className="mt-4 rounded-[14px] border border-[var(--admin-line)] bg-[var(--admin-soft)] px-4 py-3 text-sm font-medium text-[var(--admin-text)]">
                    Uploading to {uploadEventName} in the background
                    {progress ? ` (${progress.done}/${progress.total})` : ""}.
                    Photos dropped here queue for {selected.name}.
                    <button type="button" onClick={cancelUpload}
                      className="ml-1 inline-flex min-h-[44px] items-center px-1.5 font-bold underline underline-offset-2">
                      Cancel
                    </button>
                  </p>
                )}
              </div>

                            {/* uploaded photos grid */}
              <div className="card mt-6 p-5 sm:p-7">
                <div className="flex flex-wrap items-center gap-3">
                  <h3 style={serif} className="text-[24px] font-normal">Uploaded photos</h3>
                  <span className="rounded-full border border-[var(--admin-line)] bg-[var(--admin-soft)] px-2.5 py-0.5 text-xs font-semibold text-[var(--admin-accent)]">
                    {selected.counts ? eventAdminCounts(selected).total : media.length}
                  </span>
                  <button type="button" onClick={() => loadMedia(selected.id)}
                    className="ml-auto inline-flex min-h-[44px] items-center gap-1.5 rounded-full px-3 text-sm font-semibold text-[var(--admin-accent)] transition hover:bg-[var(--admin-soft)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--admin-accent)]">
                    <IconRefresh size={15} /> Refresh
                  </button>
                </div>
                {!demo && duplicateReport && (duplicateReport.group_count > 0 || !duplicateReport.complete) && (
                  <div role="status" className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-[14px] border border-[var(--admin-line)] bg-[var(--admin-soft)] px-4 py-3 text-sm text-[var(--admin-text)]">
                    <span>
                      <strong>
                        {duplicateReport.group_count > 0
                          ? `Duplicates found: ${duplicateReport.exact_group_count} exact group${duplicateReport.exact_group_count === 1 ? "" : "s"}, ${duplicateReport.similar_group_count} similar`
                          : "Checking duplicates in background"}
                      </strong>
                      {!duplicateReport.complete && (
                        <span className="block text-[12px] font-medium">
                          {duplicateReport.checked}/{duplicateReport.total} photos checked
                        </span>
                      )}
                    </span>
                    <button
                      type="button"
                      onClick={() => {
                        setDuplicateReportOpen(true);
                        refreshDuplicateReport(selected.id);
                      }}
                      className="inline-flex min-h-[44px] items-center rounded-full bg-[var(--admin-primary-bg)] px-4 text-[13px] font-bold text-[var(--admin-on-primary)] transition hover:opacity-90 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--admin-accent)]"
                    >
                      Review duplicates
                    </button>
                  </div>
                )}
                {media.length > 0 && (
                  <SearchBar className="mt-4 max-w-md" id="event-media-search"
                    value={mediaSearch} onChange={(v) => { setMediaSearch(v); setMediaShown(60); }} shortcut={false}
                    placeholder="Search photos by filename…"
                    resultCount={visibleMedia.length} totalCount={media.length} />
                )}
                {media.length > 0 && visibleMedia.length === 0 && (
                  <p className="mt-4 text-sm text-warmgrey">
                    No photo matches “{mediaSearch}”.
                  </p>
                )}
                {mediaLoading && media.length === 0 && (
                  <p className="mt-4 text-sm text-warmgrey">Loading uploaded photos…</p>
                )}
                {!mediaLoading && media.length === 0 && (
                  <p className="mt-4 text-sm leading-relaxed text-warmgrey">
                    No photos uploaded yet for this event. Upload above and they will appear here.
                  </p>
                )}
                {media.length > 0 && (
                  <div className="mt-5 grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4 2xl:grid-cols-5">
                    {pagedMedia.map((item) => (
                      <figure key={item.id} className="min-w-0 overflow-hidden rounded-[14px] border border-hairline bg-white">
                        <div className="relative aspect-square w-full bg-[var(--admin-soft)]">
                          {item.thumb_url || item.url ? (
                            <ResponsivePhoto
                              item={{ ...item,
                                thumb_url: resolveUrl(item.thumb_url),
                                display_url: resolveUrl(item.display_url),
                                thumb_webp_url: resolveUrl(item.thumb_webp_url),
                                display_webp_url: resolveUrl(item.display_webp_url),
                                url: resolveUrl(item.url) }}
                              alt={item.filename}
                              pictureClassName="absolute inset-0 block"
                              className="h-full w-full object-contain" />
                          ) : (
                            <span className="absolute inset-0 flex items-center justify-center px-3 text-center text-xs font-semibold text-warmgrey">
                              {item.status === "failed"
                                ? "Preview failed"
                                : "Processing…"}
                            </span>
                          )}
                          <span className="absolute left-2 top-2 max-w-[46%] truncate rounded-full bg-[rgba(23,18,20,0.72)] px-2 py-0.5 text-[11px] font-semibold text-white">
                            {item.status}
                          </span>
                          {selected.cover_media_id === item.id && (
                            <span className="absolute bottom-2 left-2 rounded-full bg-[var(--admin-primary-bg)] px-2 py-0.5 text-[11px] font-bold text-[var(--admin-on-primary)]">
                              Cover
                            </span>
                          )}
                          <span className="absolute right-2 top-2 max-w-[46%] truncate rounded-full bg-[rgba(82,19,36,0.88)] px-2 py-0.5 text-[11px] font-semibold text-white">
                            {item.index_status === "indexed"
                              ? `${item.face_count} face${item.face_count === 1 ? "" : "s"}`
                              : item.index_status}
                          </span>
                        </div>
                        <figcaption className="p-2.5">
                          <p className="truncate text-xs font-medium text-ink" title={item.filename}>{item.filename}</p>
                          <div className="mt-2 flex flex-wrap gap-2">
                            {selected.cover_media_id !== item.id && item.status === "ready" && (
                              <button type="button" disabled={settingsSaving === "cover"}
                                onClick={async () => {
                                  setSettingsSaving("cover");
                                  await saveSettings({ cover_media_id: item.id },
                                    "Cover photo set.",
                                    { cover_media_id: item.id, cover_url: item.url });
                                  setSettingsSaving("");
                                }}
                                className="min-h-[44px] min-w-[72px] flex-1 rounded-full border border-hairline bg-white px-2 text-xs font-semibold text-[var(--admin-accent)] transition hover:bg-[var(--admin-hover)] disabled:opacity-50">
                                Set cover
                              </button>
                            )}
                            {(item.index_status === "failed" ||
                              item.status === "failed") && (
                              <button type="button" disabled={mediaBusyId === item.id}
                                onClick={() => handleReindexMedia(item)}
                                aria-label={`Retry processing ${item.filename}`}
                                className="min-h-[44px] min-w-[72px] flex-1 rounded-full border border-hairline bg-white px-2 text-xs font-semibold text-[var(--admin-accent)] transition hover:bg-[var(--admin-hover)] disabled:opacity-50">
                                {mediaBusyId === item.id ? "…" : "Retry"}
                              </button>
                            )}
                            <button type="button" disabled={mediaBusyId === item.id}
                              onClick={() => handleDeleteMedia(item)}
                              className="min-h-[44px] min-w-[72px] flex-1 rounded-full border border-[rgba(214,69,69,0.45)] bg-[#FDF1F1] px-2 text-xs font-semibold text-[#B32626] disabled:opacity-50">
                              {mediaBusyId === item.id ? "…" : "Delete"}
                            </button>
                          </div>
                        </figcaption>
                      </figure>
                    ))}
                  </div>
                )}
                {visibleMedia.length > pagedMedia.length && (
                  <button type="button"
                    onClick={() => setMediaShown((n) => n + 60)}
                    className="mt-5 inline-flex min-h-[44px] items-center rounded-full border border-hairline bg-white px-5 text-sm font-semibold text-[var(--admin-accent)] transition hover:bg-[var(--admin-hover)]">
                    Show more ({visibleMedia.length - pagedMedia.length} remaining)
                  </button>
                )}
              </div>

              {/* danger zone */}
              <div className="mt-10 flex flex-wrap items-center justify-between gap-4 border-t border-hairline pt-6">
                <div className="min-w-0 max-w-xl">
                  <h3 className="font-semibold text-ink">Delete this event</h3>
                  <p className="mt-1 text-sm leading-relaxed text-warmgrey">
                    Removes the event photos, face-matching data and QR link
                    permanently. Guests will no longer find their photos.
                  </p>
                </div>
                <button
                  type="button"
                  onClick={handleDelete}
                  className="min-h-[44px] shrink-0 rounded-full border border-[rgba(214,69,69,0.45)] bg-[#FDF1F1] px-5 py-2.5 text-sm font-semibold text-[#B32626] transition hover:bg-[#FBE4E4]"
                >
                  Delete event
                </button>
              </div>
            </>
          )}
        </div>
      </div>

      <EventUsers demo={demo} setConfirmDialog={setConfirmDialog} />
    </div>
  );
}

// Events studio accounts (H9: backend existed, no UI). Owner-only;
// a non-owner admin sees why the list is empty instead of a dead end.
const DEMO_EVENT_USERS = [
  { id: "demo-owner", name: "Dknott", email: "owner@example.com", phone: "", role: "admin", is_active: true, is_owner: true },
  { id: "demo-helper", name: "Studio Helper", email: "helper@example.com", phone: "", role: "guest", is_active: true, is_owner: false },
];

function EventUsers({ demo, setConfirmDialog }) {
  const [users, setUsers] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const [busyId, setBusyId] = useState(null);
  const [form, setForm] = useState({ name: "", email: "", phone: "", password: "", role: "guest" });
  const [creating, setCreating] = useState(false);
  const [resetFor, setResetFor] = useState(null);
  const [resetPassword, setResetPassword] = useState("");

  const load = async () => {
    setLoading(true);
    if (demo) { setUsers(DEMO_EVENT_USERS); setLoading(false); return; }
    try {
      const data = await listEventUsers();
      setUsers(data.users || []);
      setError("");
    } catch (err) {
      setUsers([]);
      setError(err.status === 403
        ? "Only the main admin can see and manage Events accounts."
        : err.message);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => { load(); /* eslint-disable-next-line */ }, [demo]);

  const patchUser = async (user, fields, noteText) => {
    setBusyId(user.id);
    setError("");
    try {
      if (demo) {
        setUsers((prev) => prev.map((u) => u.id === user.id
          ? { ...u, ...(fields.role ? { role: fields.role } : {}),
              ...(fields.is_active !== undefined ? { is_active: fields.is_active } : {}) }
          : u));
      } else {
        const { user: updated } = await updateEventUser(user.id, fields);
        setUsers((prev) => prev.map((u) => u.id === user.id ? updated : u));
      }
      setNote(noteText);
      return true;
    } catch (err) {
      setError(err.message);
      return false;
    } finally {
      setBusyId(null);
    }
  };

  const confirmPatch = (user, fields, title, body, noteText) => {
    setConfirmDialog({
      title, body,
      confirmLabel: title.replace(/\?$/, ""),
      onConfirm: async () => {
        setConfirmDialog((d) => d && { ...d, busy: true, error: "" });
        const ok = await patchUser(user, fields, noteText);
        if (ok) setConfirmDialog(null);
        else setConfirmDialog((d) => d && { ...d, busy: false });
      },
    });
  };

  const handleCreate = async (e) => {
    e.preventDefault();
    if (creating) return;
    if (!form.name.trim() || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(form.email.trim())) {
      setError("Enter a name and a valid email for the new account.");
      return;
    }
    if (form.password.length < 12) {
      setError("Password must be at least 12 characters.");
      return;
    }
    setCreating(true);
    setError("");
    try {
      if (demo) {
        setUsers((prev) => [...prev, {
          id: `demo-user-${Date.now()}`, name: form.name.trim(),
          email: form.email.trim().toLowerCase(), phone: form.phone,
          role: form.role, is_active: true, is_owner: false,
        }]);
      } else {
        const { user } = await createEventUser({
          name: form.name.trim(), email: form.email.trim().toLowerCase(),
          phone: form.phone.trim(), password: form.password, role: form.role,
        });
        setUsers((prev) => [...prev, user]);
      }
      setForm({ name: "", email: "", phone: "", password: "", role: "guest" });
      setNote("Account created. Share the password with them securely — it is not shown again.");
    } catch (err) {
      setError(err.message);
    } finally {
      setCreating(false);
    }
  };

  return (
    <section className="card mt-10 p-5 sm:p-7" aria-label="Events studio accounts">
      <h3 style={serif} className="text-[26px] font-normal">
        Studio <em className="text-[var(--admin-accent)]">accounts</em>
      </h3>
      <p className="mt-1.5 max-w-[640px] text-sm leading-relaxed text-warmgrey">
        People who can sign in to Dknott Events. Admins manage events;
        guests cannot open the studio. These accounts are separate from
        Moments gallery accounts.
      </p>
      {error && (
        <p role="alert" className="mt-4 rounded-[14px] border border-[rgba(214,69,69,0.4)] bg-[#FDF1F1] px-4 py-3 text-sm font-medium text-[#B32626]">
          {error}
        </p>
      )}
      {note && (
        <p role="status" className="mt-4 rounded-[14px] border border-[var(--admin-line)] bg-[var(--admin-soft)] px-4 py-3 text-sm font-medium text-[var(--admin-text)]">
          {note}
        </p>
      )}
      {loading ? (
        <p className="mt-4 text-sm text-warmgrey">Loading accounts…</p>
      ) : users.length > 0 && (
        <>
        <p className="mt-4 text-[12.5px] font-medium text-warmgrey lg:hidden">
          Scroll the table sideways to see account actions <span aria-hidden="true">→</span>
        </p>
        <div className="relative mt-2 lg:mt-5">
          <div tabIndex={0} role="region" aria-label="Events studio accounts table, scrollable"
            className="overflow-x-auto pb-2 [scrollbar-width:thin] [&::-webkit-scrollbar]:h-2 [&::-webkit-scrollbar-thumb]:rounded-full [&::-webkit-scrollbar-thumb]:bg-[var(--admin-line)]">
          <table className="w-full min-w-[640px] text-left text-sm">
            <thead>
              <tr className="border-b border-hairline text-[12px] uppercase tracking-[0.12em] text-warmgrey">
                <th className="py-2 pr-3 font-semibold">Name</th>
                <th className="py-2 pr-3 font-semibold">Email</th>
                <th className="py-2 pr-3 font-semibold">Role</th>
                <th className="py-2 pr-3 font-semibold">Status</th>
                <th className="py-2 font-semibold">Actions</th>
              </tr>
            </thead>
            <tbody>
              {users.map((u) => (
                <tr key={u.id} className="border-b border-hairline align-top">
                  <td className="py-3 pr-3 font-medium text-ink">
                    {u.name}{u.is_owner ? " (main admin)" : ""}
                  </td>
                  <td className="py-3 pr-3 text-warmgrey">{u.email}</td>
                  <td className="py-3 pr-3">
                    <span className={`rounded-full px-2.5 py-0.5 text-xs font-semibold ${u.role === "admin" ? "bg-sage text-[#1E6B45]" : "bg-peach text-[#8A5A12]"}`}>
                      {u.role === "admin" ? "Admin" : "Guest"}
                    </span>
                  </td>
                  <td className="py-3 pr-3 text-warmgrey">
                    {u.is_active === false ? "Deactivated" : "Active"}
                  </td>
                  <td className="py-3">
                    {u.is_owner ? (
                      <span className="text-[13px] text-warmgrey">—</span>
                    ) : (
                      <div className="flex flex-wrap gap-2">
                        {u.role === "admin" ? (
                          <button type="button" disabled={busyId === u.id}
                            onClick={() => confirmPatch(u, { role: "guest" },
                              `Remove admin from ${u.name}?`,
                              "They keep their account but can no longer open the Events studio.",
                              `${u.name} is no longer an admin.`)}
                            className="min-h-[44px] rounded-full border border-hairline bg-white px-3.5 text-[13px] font-semibold transition hover:bg-[var(--admin-hover)] text-ink disabled:opacity-50">
                            Remove admin
                          </button>
                        ) : (
                          <button type="button" disabled={busyId === u.id}
                            onClick={() => confirmPatch(u, { role: "admin" },
                              `Make ${u.name} an admin?`,
                              "Admins can create, edit and delete every event in this studio.",
                              `${u.name} is now an admin.`)}
                            className="min-h-[44px] rounded-full border border-hairline bg-white px-3.5 text-[13px] font-semibold transition hover:bg-[var(--admin-hover)] text-[var(--admin-accent)] disabled:opacity-50">
                            Make admin
                          </button>
                        )}
                        <button type="button" disabled={busyId === u.id}
                          onClick={() => confirmPatch(u,
                            { is_active: u.is_active === false },
                            u.is_active === false ? `Reactivate ${u.name}?` : `Deactivate ${u.name}?`,
                            u.is_active === false
                              ? "They will be able to sign in again."
                              : "They will be signed out and cannot sign in until reactivated.",
                            u.is_active === false ? `${u.name} reactivated.` : `${u.name} deactivated.`)}
                          className="min-h-[44px] rounded-full border border-hairline bg-white px-3.5 text-[13px] font-semibold transition hover:bg-[var(--admin-hover)] text-ink disabled:opacity-50">
                          {u.is_active === false ? "Reactivate" : "Deactivate"}
                        </button>
                        <button type="button" disabled={busyId === u.id}
                          onClick={() => { setResetFor(resetFor === u.id ? null : u.id); setResetPassword(""); }}
                          className="min-h-[44px] rounded-full border border-hairline bg-white px-3.5 text-[13px] font-semibold transition hover:bg-[var(--admin-hover)] text-ink disabled:opacity-50">
                          Reset password
                        </button>
                      </div>
                    )}
                    {resetFor === u.id && !u.is_owner && (
                      <div className="mt-2.5 flex flex-wrap gap-2">
                        <input type="password" value={resetPassword}
                          onChange={(e) => setResetPassword(e.target.value)}
                          placeholder="New password (12+ characters)"
                          aria-label={`New password for ${u.name}`}
                          autoComplete="new-password"
                          className={`${fieldCls} min-w-[200px] flex-1`} />
                        <button type="button"
                          disabled={busyId === u.id || resetPassword.length < 12}
                          onClick={async () => {
                            const ok = await patchUser(u, { password: resetPassword },
                              `Password reset for ${u.name}. They are signed out everywhere.`);
                            if (ok) { setResetFor(null); setResetPassword(""); }
                          }}
                          className={`${btnOutlineCls} disabled:opacity-50`}>
                          Save password
                        </button>
                      </div>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>
          <div aria-hidden="true" className="pointer-events-none absolute inset-y-0 right-0 w-10 bg-gradient-to-l from-[var(--admin-surface)] to-transparent lg:hidden" />
        </div>
        </>
      )}

      <form onSubmit={handleCreate} className="mt-7 border-t border-hairline pt-5">
        <p className="text-[13px] font-semibold text-ink">Add an account</p>
        <div className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          <input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })}
            placeholder="Name" aria-label="New account name" maxLength={120}
            className={`${fieldCls} w-full min-w-0`} />
          <input value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })}
            placeholder="Email" aria-label="New account email" type="email" maxLength={254}
            className={`${fieldCls} w-full min-w-0`} />
          <input value={form.phone} onChange={(e) => setForm({ ...form, phone: e.target.value })}
            placeholder="Phone (optional)" aria-label="New account phone" type="tel" maxLength={32}
            className={`${fieldCls} w-full min-w-0`} />
          <input value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })}
            placeholder="Password (12+ characters)" aria-label="New account password"
            type="password" autoComplete="new-password" className={`${fieldCls} w-full min-w-0`} />
          <Dropdown ariaLabel="New account role" value={form.role}
            options={[{ value: "guest", label: "Guest (no studio access)" },
                      { value: "admin", label: "Admin (full studio access)" }]}
            onChange={(v) => setForm({ ...form, role: v })} />
          <button type="submit" disabled={creating} className={`${btnPrimaryCls} disabled:opacity-50`}>
            {creating ? "Creating…" : "Create account"}
          </button>
        </div>
      </form>
    </section>
  );
}
