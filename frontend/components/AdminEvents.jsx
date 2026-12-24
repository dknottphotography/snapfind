import { useEffect, useMemo, useState } from "react";
import UploadDropzone from "./UploadDropzone";
import SearchBar, { matchesQuery } from "./SearchBar";
import ShareSheet from "./ShareSheet";
import Dropdown from "./Dropdown";
import ConfirmDialog from "./ConfirmDialog";
import { IconCopy, IconDownload, IconLock, IconRefresh, IconShare } from "./icons";
import {
  createEvent,
  deleteEvent,
  deleteEventMedia,
  listEventMedia,
  listEvents,
  reindexEventMedia,
  resetEventLockout,
  resolveUrl,
  updateEvent,
  uploadEventPhotosProgress,
  eventShareUrl,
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
  "min-h-[44px] rounded-[14px] border border-hairline bg-white px-3.5 py-2.5 text-sm text-ink outline-none transition placeholder:text-[#B4AA9C] focus:border-wine focus:ring-2 focus:ring-[rgba(82,19,36,0.16)]";
const btnPrimaryCls =
  "inline-flex min-h-[44px] items-center justify-center gap-2 rounded-full bg-wine px-5 py-2.5 text-sm font-semibold text-ivory transition hover:bg-wine-deep disabled:opacity-50";
const btnOutlineCls =
  "inline-flex min-h-[44px] items-center justify-center gap-2 rounded-full border border-hairline bg-white px-5 py-2.5 text-sm font-semibold text-ink transition hover:border-[#CFC2B2] disabled:opacity-50";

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
  const [eventSearch, setEventSearch] = useState("");
  const [mediaSearch, setMediaSearch] = useState("");
  const [shareOpen, setShareOpen] = useState(false);

  const selected = events.find((e) => e.id === selectedId) || null;
  const filteredEvents = events.filter((ev) =>
    matchesQuery(eventSearch, ev.name, ev.slug, ev.pin_display, ev.date));
  const visibleMedia = media.filter((item) =>
    matchesQuery(mediaSearch, item.filename));

  const shareUrl = useMemo(
    () => (selected && !demo
      ? selected.share_url || eventShareUrl(selected.slug) : ""),
    [selected, demo]);
  const joinUrl = useMemo(() => {
    if (!selected) return "";
    if (selected.join_url && !demo) return selected.join_url;
    const origin =
      typeof window !== "undefined" ? window.location.origin : "";
    return `${origin}/event?slug=${selected.slug}`;
  }, [selected, demo]);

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
      setSelectedId((prev) =>
        prev && data.events.some((e) => e.id === prev)
          ? prev
          : data.events[0]?.id || null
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
    if (!eventId) { setMedia([]); return; }
    if (demo) { setMedia(DEMO_ADMIN_MEDIA[eventId] || []); return; }
    setMediaLoading(true);
    try {
      const data = await listEventMedia(eventId);
      setMedia(data.media);
    } catch (err) {
      setError(err.message);
    } finally {
      setMediaLoading(false);
    }
  };

  useEffect(() => { loadMedia(selectedId); /* eslint-disable-next-line */ }, [selectedId, demo]);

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
    setMediaBusyId(item.id); setError("");
    try {
      if (!demo) await deleteEventMedia(item.id);
      setMedia((prev) => prev.filter((m) => m.id !== item.id));
      setEvents((prev) => prev.map((ev) => ev.id === selectedId
        ? { ...ev, photo_count: Math.max(0, (ev.photo_count || 1) - 1) } : ev));
      setNote("Photo deleted.");
    } catch (err) { throw err; }
    finally { setMediaBusyId(null); }
  };

  const handleReindexMedia = async (item) => {
    setMediaBusyId(item.id); setError("");
    try {
      if (demo) {
        setMedia((prev) => prev.map((m) => m.id === item.id
          ? { ...m, index_status: "indexed", face_count: m.face_count || 2 } : m));
      } else {
        const { media: updated } = await reindexEventMedia(selectedId, item.id);
        if (updated) setMedia((prev) => prev.map((m) => (m.id === item.id ? updated : m)));
        else await loadMedia(selectedId);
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

  const handleFiles = async (files) => {
    if (!selected || uploading || !files?.length) return;
    const photosOnly = files.filter((f) =>
      ["image/jpeg", "image/png"].includes(f.type)
    );
    if (photosOnly.length !== files.length) {
      setError(
        "Event photos must be JPEG or PNG (face matching cannot index other formats). Other files were skipped."
      );
      if (!photosOnly.length) return;
    } else {
      setError("");
    }
    setNote("");
    setUploading(true);
    setProgress({ done: 0, total: photosOnly.length, loadedBytes: 0, totalBytes: 1 });
    try {
      if (demo) {
        // DEMO ONLY: simulate progress, no files leave the browser.
        for (let i = 1; i <= photosOnly.length; i++) {
          await new Promise((r) => setTimeout(r, 160));
          setProgress({
            done: i,
            total: photosOnly.length,
            loadedBytes: i,
            totalBytes: photosOnly.length,
          });
        }
        setEvents((prev) =>
          prev.map((ev) =>
            ev.id === selected.id
              ? { ...ev, photo_count: (ev.photo_count || 0) + photosOnly.length }
              : ev
          )
        );
        setMedia((prev) => [
          ...photosOnly.map((f, i) => ({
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
        setNote(`Demo upload finished — ${photosOnly.length} photo(s) counted locally.`);
      } else {
        const data = await uploadEventPhotosProgress(
          selected.id,
          photosOnly,
          setProgress
        );
        if (data.errors.length) setError(data.errors.join(" "));
        setNote(
          `${data.uploaded} photo(s) uploaded. Watermarked previews and face indexing run in the background — guests can search in a few minutes.`
        );
        await load();
        await loadMedia(selected.id);
      }
    } catch (err) {
      setError(err.message);
    } finally {
      setUploading(false);
      setProgress(null);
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
    try {
      if (!demo) await deleteEvent(selected.id);
      const rest = events.filter((ev) => ev.id !== selected.id);
      setEvents(rest);
      setSelectedId(rest[0]?.id || null);
      setNote(demo ? "Demo event removed locally." : "Event deleted.");
    } catch (err) {
      throw err;
    }
  };

  const handlePinToggle = async (enable) => {
    if (!selected || pinSaving) return;
    if (enable && !/^\d{4}$/.test(newPin)) {
      setError("Event PIN must be exactly 4 digits.");
      return;
    }
    setPinSaving(true);
    setError("");
    try {
      if (demo) {
        setEvents((prev) =>
          prev.map((ev) =>
            ev.id === selected.id ? { ...ev, pin_required: enable, pin_display: enable ? newPin : null } : ev
          )
        );
      } else {
        const { event } = await updateEvent(
          selected.id,
          enable ? { pin_enabled: true, pin: newPin } : { pin_enabled: false }
        );
        setEvents((prev) =>
          prev.map((ev) => (ev.id === selected.id ? event : ev))
        );
      }
      setNewPin("");
      setNote(enable ? "Event PIN set — guests will need it to search." : "Event PIN removed — QR-only guest access.");
    } catch (err) {
      setError(err.message);
    } finally {
      setPinSaving(false);
    }
  };

  const handleDateChange = async (value) => {
    if (!selected || dateSaving) return;
    setDateSaving(true);
    setError("");
    try {
      if (demo) {
        setEvents((prev) => prev.map((ev) =>
          ev.id === selected.id ? { ...ev, date: value || null } : ev));
      } else {
        const { event } = await updateEvent(selected.id, { event_date: value });
        setEvents((prev) => prev.map((ev) =>
          ev.id === selected.id ? event : ev));
      }
      setNote(value ? "Event date updated." : "Event date cleared.");
    } catch (err) { setError(err.message); }
    finally { setDateSaving(false); }
  };

  const copyJoinLink = async () => {
    try {
      await navigator.clipboard.writeText(shareUrl || joinUrl);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      setError("Could not copy — copy the join link manually.");
    }
  };

  const downloadQrPng = () => {
    const a = document.createElement("a");
    a.href = qrPngDataUrl(joinUrl, 1024);
    a.download = `${selected.slug}-qr.png`;
    document.body.appendChild(a);
    a.click();
    a.remove();
  };

  const downloadQrSvg = () => {
    const blob = new Blob([qrSvg(joinUrl)], { type: "image/svg+xml" });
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
    events: events.length,
    photos: events.reduce((s, e) => s + (e.photo_count || 0), 0),
    searches: events.reduce((s, e) => s + (e.searches || 0), 0),
    pinProtected: events.filter((e) => e.pin_required).length,
  };

  return (
    <div className="mt-8">
      <div className="flex flex-wrap items-center gap-3">
        <h2 style={serif} className="text-[32px] font-normal leading-tight">
          All <em className="text-wine">events</em>
        </h2>
        <button
          type="button"
          onClick={load}
          className="ml-auto inline-flex min-h-[44px] items-center gap-1.5 px-2 text-sm font-semibold text-wine"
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
          className="mt-5 rounded-[14px] border border-[rgba(82,19,36,0.25)] bg-peach px-4 py-3 text-sm font-medium text-wine"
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
          <div key={label} className="card p-5">
            <p className="font-serif text-[38px] leading-none text-ink">{n}</p>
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
        <div className="mt-5 rounded-[14px] bg-sage px-4 py-3 text-sm font-medium text-ink" role="status">
          {note}
        </div>
      )}

      <ConfirmDialog dialog={confirmDialog} onClose={() => setConfirmDialog(null)} />
      <div className="mt-8 grid items-start gap-6 xl:grid-cols-[300px_minmax(0,1fr)]">
        {/* ------- left: create + list ------- */}
        <div className="xl:sticky xl:top-24 xl:max-h-[calc(100vh-7rem)] xl:self-start xl:overflow-y-auto xl:pr-1">
          <form
            id="new-event-form"
            onSubmit={handleCreate}
            className="card scroll-mt-28 p-5"
          >
            <p className="eyebrow eyebrow-grey">New event</p>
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
                  className="ml-2 font-bold text-wine underline underline-offset-2"
                  onClick={() => setDate(todayIST())}>Use today</button>)}
              {date && (
                <button type="button"
                  className="ml-2 font-bold text-wine underline underline-offset-2"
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
                className={`relative h-8 w-14 shrink-0 rounded-full transition ${
                  pinEnabled ? "bg-wine" : "bg-[#D8CEC0]"
                }`}
              >
                <span
                  aria-hidden="true"
                  className={`absolute top-1 h-6 w-6 rounded-full bg-white shadow transition-all ${
                    pinEnabled ? "left-7" : "left-1"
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

          <p className="eyebrow eyebrow-grey mt-8">Your events</p>
          <SearchBar className="mt-3" id="event-search" value={eventSearch}
            onChange={setEventSearch} placeholder="Search name, link or PIN…"
            resultCount={filteredEvents.length} totalCount={events.length} />
          <div className="mt-3 space-y-1">
            {loading && <p className="text-sm text-warmgrey">Loading events…</p>}
            {!loading && events.length > 0 && filteredEvents.length === 0 && (
              <p className="text-sm leading-relaxed text-warmgrey">
                No event matches “{eventSearch}”.
              </p>
            )}
            {!loading && events.length === 0 && (
              <p className="text-sm leading-relaxed text-warmgrey">
                No events yet. Create the first one above — guests join with
                its QR code.
              </p>
            )}
            {filteredEvents.map((ev) => (
              <button
                key={ev.id}
                type="button"
                onClick={() => { setSelectedId(ev.id); setMediaSearch(""); }}
                className="flex min-h-[52px] w-full items-center gap-3 rounded-[14px] px-3.5 py-2.5 text-left text-sm transition"
                style={{
                  borderLeft: `3px solid ${ev.id === selectedId ? "#521324" : "transparent"}`,
                  backgroundColor: ev.id === selectedId ? "#F3E4E7" : "transparent",
                }}
              >
                {ev.cover_url ? (
                  <img
                    src={resolveUrl(ev.cover_url)}
                    alt=""
                    onError={(e) => { e.currentTarget.style.display = "none"; }}
                    className="aspect-[4/3] w-14 shrink-0 rounded-[10px] bg-blush object-cover object-[center_18%]"
                    loading="lazy"
                  />
                ) : (
                  <span
                    aria-hidden="true"
                    className="flex aspect-[4/3] w-14 shrink-0 items-center justify-center rounded-[10px] bg-blush font-serif text-[18px] text-wine"
                  >
                    {ev.name.charAt(0)}
                  </span>
                )}
                <span className="min-w-0 flex-1">
                  <span
                    className={`block truncate ${ev.id === selectedId ? "font-semibold text-ink" : "text-warmgrey"}`}
                  >
                    {ev.name}
                  </span>
                  <span className="block text-xs text-warmgrey">
                    {ev.photo_count ?? 0} photos
                    {ev.pin_required ? ` · PIN ${ev.pin_display || "••••"}` : ""}
                    {ev.date ? ` · ${formatDate(ev.date)}` : ""}
                  </span>
                </span>
              </button>
            ))}
          </div>
        </div>

        {/* ------- right: selected event ------- */}
        <div className="min-w-0">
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
                  <div className="min-w-0 p-6 sm:p-7">
                    <h3 style={serif} className="text-[28px] font-normal leading-tight">
                      {selected.name}
                    </h3>
                    <div className="mt-2.5 flex flex-wrap items-center gap-x-3 gap-y-1.5 text-[13px] text-warmgrey">
                      {selected.pin_required ? (
                        <span className="inline-flex items-center gap-1 rounded-full bg-sage px-2.5 py-0.5 text-xs font-semibold text-[#1E6B45]">
                          <IconLock size={11} /> PIN {selected.pin_display || "••••"}
                        </span>
                      ) : (
                        <span className="rounded-full bg-peach px-2.5 py-0.5 text-xs font-semibold text-[#8A5A12]">
                          QR-only access
                        </span>
                      )}
                      <span>{selected.photo_count ?? 0} photos</span>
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
                        Kept {selected.retention_days} days
                        {selected.expires_at
                          ? ` · deletes ${formatDate(selected.expires_at)}`
                          : ""}
                      </span>
                    </div>

                    <p className="mt-6 text-[13px] font-medium text-warmgrey">
                      Guest join link
                    </p>
                    <div className="mt-1.5 flex gap-2">
                      <p className="min-w-0 flex-1 truncate rounded-[14px] border border-hairline bg-ivory px-3.5 py-3 text-sm text-ink">
                        {joinUrl}
                      </p>
                      <button type="button" onClick={copyJoinLink} className={`${btnOutlineCls} shrink-0`}>
                        <IconCopy size={15} /> {copied ? "Copied" : "Copy"}
                      </button>
                    </div>
                    <div className="mt-3 flex flex-wrap gap-2.5">
                      <a
                        href={`https://wa.me/?text=${encodeURIComponent(
                          `Your event photos are ready. Open this link, take one selfie, and get only the photos you are in: ${shareUrl || joinUrl}${selected.pin_required && selected.pin_display ? `\nEvent PIN: ${selected.pin_display}` : ""}`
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
                        title={selected.name} url={shareUrl || joinUrl}
                        text={`Your event photos are ready. Open this link, take one selfie, and get only the photos you are in: ${shareUrl || joinUrl}${selected.pin_required && selected.pin_display ? `\nEvent PIN: ${selected.pin_display}` : ""}`}
                        qrUrl={qrPngDataUrl(joinUrl, 1024)} />
                    </div>

                    {/* Event date — auto-filled on creation, editable */}
                    <div className="mt-7 border-t border-hairline pt-5">
                      <label className="block text-[13px] font-semibold text-ink" htmlFor="selected-event-date">
                        Event date
                      </label>
                      <div className="mt-1.5 flex flex-wrap items-center gap-2">
                        <input id="selected-event-date" type="date"
                          value={selected.date || ""} disabled={dateSaving}
                          onChange={(e) => handleDateChange(e.target.value)}
                          className={`${fieldCls} w-[190px]`} />
                        {selected.date !== todayIST() && (
                          <button type="button" disabled={dateSaving}
                            className={btnOutlineCls}
                            onClick={() => handleDateChange(todayIST())}>
                            Use today</button>)}
                        {selected.date && (
                          <button type="button" disabled={dateSaving}
                            className={btnOutlineCls}
                            onClick={() => handleDateChange("")}>
                            Clear date</button>)}
                      </div>
                      <p className="mt-1.5 text-[12.5px] leading-relaxed text-warmgrey">
                        Set automatically to the day the event was created.
                        Guests see this date on the event page.
                      </p>
                    </div>

                    {/* PIN management */}
                    <div className="mt-7 border-t border-hairline pt-5">
                      <p className="text-[13px] font-semibold text-ink">Guest PIN</p>
                      {selected.pin_required ? (
                        <div className="mt-2 flex flex-wrap items-center gap-3">
                          <p className="text-sm text-warmgrey">
                            Guests must enter PIN {selected.pin_display || "(set once to display)"} before searching.
                          </p>
                          <button
                            type="button"
                            onClick={() => handlePinToggle(false)}
                            disabled={pinSaving}
                            className={btnOutlineCls}
                          >
                            {pinSaving ? "Saving…" : "Remove PIN"}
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
                            className={`${fieldCls} w-36 text-center font-semibold tracking-[0.3em]`}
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
                      Scan here, get <em className="text-wine">your photos</em>
                    </p>
                    <div
                      className="mx-auto mt-4 w-40 overflow-hidden rounded-[14px] ring-1 ring-hairline [&>svg]:block [&>svg]:h-auto [&>svg]:w-full"
                      role="img"
                      aria-label={`QR code for ${selected.name}`}
                      dangerouslySetInnerHTML={{ __html: qrSvg(joinUrl) }}
                    />
                    <p className="mt-3 truncate font-serif text-[17px]">{selected.name}</p>
                    <p className="text-[11px] font-semibold uppercase tracking-[0.16em] text-warmgrey">
                      Dknott Events
                    </p>
                    <div className="mt-4 flex flex-col gap-2">
                      <button type="button" onClick={downloadQrPng} className={`${btnPrimaryCls} whitespace-nowrap px-4 text-[13px]`}>
                        <IconDownload size={15} /> Download QR (PNG)
                      </button>
                      <button type="button" onClick={downloadQrSvg} className={`${btnOutlineCls} whitespace-nowrap px-4 text-[13px]`}>
                        <IconDownload size={15} /> Download QR (SVG)
                      </button>
                    </div>
                  </div>
                </div>
              </div>

              {/* upload */}
              <div className="card mt-6 p-6 sm:p-7">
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
                    onFiles={handleFiles}
                    accept="image/jpeg,image/png"
                    label="Drop event photos here or click to browse"
                    hint="JPG or PNG · uploads 10 at a time"
                  />
                </div>
                {uploading && progress && (
                  <div className="mt-4" aria-live="polite">
                    <div className="flex justify-between text-[13px] text-warmgrey">
                      <span>
                        Uploading {progress.done} of {progress.total}…
                      </span>
                      <span className="font-semibold text-wine">
                        {progress.totalBytes > 0
                          ? Math.min(
                              100,
                              Math.round((progress.loadedBytes / progress.totalBytes) * 100)
                            )
                          : 0}
                        %
                      </span>
                    </div>
                    <div className="mt-2 h-2 overflow-hidden rounded-full bg-blush">
                      <div
                        className="h-full rounded-full bg-wine transition-all"
                        style={{
                          width: `${
                            progress.totalBytes > 0
                              ? Math.min(100, (progress.loadedBytes / progress.totalBytes) * 100)
                              : 0
                          }%`,
                        }}
                      />
                    </div>
                  </div>
                )}
              </div>

                            {/* uploaded photos grid */}
              <div className="card mt-6 p-6 sm:p-7">
                <div className="flex flex-wrap items-center gap-3">
                  <h3 style={serif} className="text-[24px] font-normal">Uploaded photos</h3>
                  <span className="rounded-full bg-peach px-2.5 py-0.5 text-xs font-semibold text-wine">
                    {media.length}
                  </span>
                  <button type="button" onClick={() => loadMedia(selected.id)}
                    className="ml-auto inline-flex min-h-[44px] items-center gap-1.5 px-2 text-sm font-semibold text-wine">
                    <IconRefresh size={15} /> Refresh
                  </button>
                </div>
                {media.length > 0 && (
                  <SearchBar className="mt-4 max-w-md" id="event-media-search"
                    value={mediaSearch} onChange={setMediaSearch} shortcut={false}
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
                    {visibleMedia.map((item) => (
                      <figure key={item.id} className="overflow-hidden rounded-[14px] border border-hairline bg-white">
                        <div className="relative aspect-square w-full bg-blush">
                          {item.url ? (
                            <img src={resolveUrl(item.url)} alt={item.filename}
                              className="absolute inset-0 h-full w-full object-cover" loading="lazy" />
                          ) : (
                            <span className="absolute inset-0 flex items-center justify-center px-3 text-center text-xs font-semibold text-warmgrey">
                              Processing…
                            </span>
                          )}
                          <span className="absolute left-2 top-2 rounded-full bg-[rgba(23,18,20,0.62)] px-2 py-0.5 text-[11px] font-semibold text-white">
                            {item.status}
                          </span>
                          {item.has_logo && (
                            <span className="absolute bottom-2 right-2 rounded-full bg-[rgba(31,157,99,0.9)] px-2 py-0.5 text-[11px] font-bold text-white"
                              title="DKNOTT logo already present — not printed again">Logo ✓</span>
                          )}
                          <span className="absolute right-2 top-2 rounded-full bg-[rgba(82,19,36,0.82)] px-2 py-0.5 text-[11px] font-semibold text-white">
                            {item.index_status === "indexed"
                              ? `${item.face_count} face${item.face_count === 1 ? "" : "s"}`
                              : item.index_status}
                          </span>
                        </div>
                        <figcaption className="p-2.5">
                          <p className="truncate text-xs font-medium text-ink" title={item.filename}>{item.filename}</p>
                          <div className="mt-2 flex gap-2">
                            {item.index_status === "failed" && (
                              <button type="button" disabled={mediaBusyId === item.id}
                                onClick={() => handleReindexMedia(item)}
                                className="min-h-[36px] flex-1 rounded-full border border-hairline bg-white px-2 text-xs font-semibold text-wine disabled:opacity-50">
                                {mediaBusyId === item.id ? "…" : "Reindex"}
                              </button>
                            )}
                            <button type="button" disabled={mediaBusyId === item.id}
                              onClick={() => handleDeleteMedia(item)}
                              className="min-h-[36px] flex-1 rounded-full border border-[rgba(214,69,69,0.45)] bg-[#FDF1F1] px-2 text-xs font-semibold text-[#B32626] disabled:opacity-50">
                              {mediaBusyId === item.id ? "…" : "Delete"}
                            </button>
                          </div>
                        </figcaption>
                      </figure>
                    ))}
                  </div>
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
    </div>
  );
}
