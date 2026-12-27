import { useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/router";
import Head from "next/head";
import {
  GALLERY_THEMES,
  readGalleryTheme,
  resolveGalleryTheme,
} from "../components/galleryThemes";
import SearchBar, { matchesQuery, FolderMatchChips } from "../components/SearchBar";
import ShareSheet from "../components/ShareSheet";
import CoverImage from "../components/CoverImage";
import MasonryGrid, { mediaHeightRatio, useLearnedRatios } from "../components/MasonryGrid";
import ViewerImage, { preloadViewerNeighbours } from "../components/ViewerImage";
import BrandingLogo from "../components/BrandingLogo";
import { IconShare } from "../components/icons";
import {
  buildZipBlob, chunkForZip, crc32OfBlob, safeZipSegment, uniqueZipNames,
} from "../lib/zipDownload";
import {
  getGalleryPublic,
  unlockGallery,
  getGalleryMedia,
  getGalleryToken,
  saveGalleryToken,
  clearGalleryToken,
  submitGalleryVisitor,
  parseGuestLink,
  countGalleryDownload,
  galleryShareUrl,
  safeHttpsUrl,
  readPinLockSeconds,
  savePinLock,
  clearPinLock,
  applyServerPinLock,
} from "../lib/api";

// STANDALONE PAGE — the couple's private gallery.
// Wine & ivory editorial design: full-screen cover -> PIN gate
// (nothing revealed before the correct PIN) -> editorial gallery
// with ceremony folder tabs, masonry grid and a lightbox offering
// Original / Optimized downloads. Gallery ground + accent follow
// the palette chosen on the Moments landing (localStorage, visual
// only). Flow: open private link -> ENTER -> PIN -> gallery.
// No account, no signup.

const serif = { fontFamily: "'Instrument Serif', Georgia, 'Times New Roman', serif" };
const FAV_KEY = (slug) => `moments:favs:${slug}`;
const ENTRY_PHOTO =
  "https://res.cloudinary.com/ddcwf9ji/image/upload/c_fill,g_auto,ar_4:5,w_1200,q_auto,f_auto/v1788940083/DKN_6954.jpg";

// Rotating headlines on the entry / PIN hero panels.
const HERO_LINES = [
  "Your photos, beautifully kept.",
  "Every frame, yours to keep.",
  "A private gallery, made for two.",
];

// Video thumbnails: a poster image only exists if the derivative
// Lambda produced one (display_url set and different from the video
// URL itself). Never use the video URL as a poster/<img> src — that
// renders blank/broken. Without a poster, seek the <video> to 1s
// (#t=1.0 + preload="metadata") so the browser paints that frame.
function videoPoster(item) {
  return item?.display_url && item.display_url !== item.url
    ? item.display_url
    : undefined;
}
function videoThumbSrc(item) {
  if (!item?.url) return undefined;
  return item.url.includes("#") ? item.url : `${item.url}#t=1.0`;
}

function countLabel(n, singular = "Photo", plural = "Photos") {
  return `${n} ${n === 1 ? singular : plural}`;
}

// Four separate PIN boxes (reference-style OTP entry): typing fills
// left to right, Backspace moves back, pasting 4 digits fills all.
function PinBoxes({ value, onChange, disabled }) {
  const refs = useRef([]);
  const digits = [0, 1, 2, 3].map((i) => value[i] || "");
  const setAt = (i, d) => {
    const next = (value + "    ").slice(0, 4).split("");
    next[i] = d;
    onChange(next.join("").replace(/ /g, "").slice(0, 4));
  };
  return (
    <div className="flex gap-3">
      {digits.map((d, i) => (
        <input
          key={i}
          ref={(el) => (refs.current[i] = el)}
          value={d}
          disabled={disabled}
          type="password"
          inputMode="numeric"
          autoComplete="off"
          aria-label={`PIN digit ${i + 1}`}
          maxLength={1}
          onChange={(e) => {
            const ch = e.target.value.replace(/\D/g, "").slice(-1);
            if (!ch) return;
            setAt(i, ch);
            if (i < 3) refs.current[i + 1]?.focus();
          }}
          onKeyDown={(e) => {
            if (e.key === "Backspace") {
              e.preventDefault();
              if (digits[i]) {
                setAt(i, "");
              } else if (i > 0) {
                refs.current[i - 1]?.focus();
                setAt(i - 1, "");
              }
            } else if (e.key === "ArrowLeft" && i > 0) {
              refs.current[i - 1]?.focus();
            } else if (e.key === "ArrowRight" && i < 3) {
              refs.current[i + 1]?.focus();
            }
          }}
          onPaste={(e) => {
            e.preventDefault();
            const text = (e.clipboardData.getData("text") || "")
              .replace(/\D/g, "")
              .slice(0, 4);
            if (text) onChange(text);
            refs.current[Math.min(text.length, 3)]?.focus();
          }}
          onFocus={(e) => e.target.select()}
          className={`h-14 w-12 rounded-[14px] border bg-white text-center text-2xl font-semibold text-ink outline-none transition focus:border-wine focus:ring-2 focus:ring-[rgba(82,19,36,0.2)] disabled:opacity-40 sm:h-16 sm:w-14 ${
            d ? "border-wine bg-blush" : "border-hairline"
          }`}
        />
      ))}
    </div>
  );
}

function formatGalleryDate(value) {
  if (!value) return null;
  const d = new Date(/^\d{4}-\d{2}-\d{2}$/.test(value) ? `${value}T00:00:00` : value);
  if (Number.isNaN(d.getTime())) return null;
  return d.toLocaleDateString("en-IN", {
    day: "numeric", month: "long", year: "numeric",
  });
}

export default function CoupleGallery() {
  const router = useRouter();
  const [slug, setSlug] = useState(null);

  // Entry form (no ?gallery= in the URL yet)
  const [codeInput, setCodeInput] = useState("");
  const [codeError, setCodeError] = useState("");

  // Public info
  const [eventInfo, setEventInfo] = useState(null);
  const [infoLoading, setInfoLoading] = useState(false);
  const [infoError, setInfoError] = useState("");

  // Screens: hero | pin | albums | folder | videos | favs | more
  const [view, setView] = useState("hero");
  const [openFolder, setOpenFolder] = useState(null);

  // PIN
  const [pin, setPin] = useState("");
  const [unlocking, setUnlocking] = useState(false);
  const [unlockError, setUnlockError] = useState("");
  const [lockSeconds, setLockSeconds] = useState(0);

  // Media
  const [unlocked, setUnlocked] = useState(false);
  const [media, setMedia] = useState([]);
  const [mediaLoading, setMediaLoading] = useState(false);
  const [error, setError] = useState("");

  const [theme, setTheme] = useState(GALLERY_THEMES[0]);
  useEffect(() => {
    setTheme(readGalleryTheme());
  }, []);
  const [shake, setShake] = useState(false);
  const [toast, setToast] = useState("");
  const showToast = (msg) => {
    setToast(msg);
    setTimeout(() => setToast(""), 2600);
  };

  const [galleryMeta, setGalleryMeta] = useState(null);
  const [visitor, setVisitor] = useState({ name: "", email: "", phone: "" });
  const [visitorDone, setVisitorDone] = useState(false);
  const [visitorBusy, setVisitorBusy] = useState(false);
  const [visitorSkipped, setVisitorSkipped] = useState(false);
  const [visitorError, setVisitorError] = useState("");
  const [viewer, setViewer] = useState(null); // {item, list}
  const [sheet, setSheet] = useState(null); // null | "download"
  const [downloadingAll, setDownloadingAll] = useState(false);
  const [downloadProgress, setDownloadProgress] = useState(null);
  const downloadCancelRef = useRef(false);
  const downloadAbortRef = useRef(null);
  const [viewerZoom, setViewerZoom] = useState(false);
  const viewerTouchXRef = useRef(null);
  const [copied, setCopied] = useState(false);
  const [guestSearch, setGuestSearch] = useState("");
  const pinFormRef = useRef(null);
  const [shareOpen, setShareOpen] = useState(false);

  // Favourites live on this device only.
  const [favs, setFavs] = useState([]);
  useEffect(() => {
    if (!slug) return;
    try {
      setFavs(JSON.parse(localStorage.getItem(FAV_KEY(slug)) || "[]"));
    } catch {
      setFavs([]);
    }
  }, [slug]);
  const toggleFav = (id) => {
    setFavs((prev) => {
      const next = prev.includes(id)
        ? prev.filter((x) => x !== id)
        : [...prev, id];
      try {
        localStorage.setItem(FAV_KEY(slug), JSON.stringify(next));
      } catch {
        /* private mode — favourites just won't persist */
      }
      return next;
    });
  };

  useEffect(() => {
    if (!router.isReady) return;
    const s = router.query.gallery || router.query.event;
    if (!s || typeof s !== "string") return;
    setSlug(s.toLowerCase());
  }, [router.isReady, router.query]);

  useEffect(() => {
    if (!slug) return;
    setInfoLoading(true);
    setInfoError("");
    setEventInfo(null);
    setUnlocked(false);
    setMedia([]);
    setView("hero");
    // Refresh must not offer a fresh PIN try: restore the persisted
    // countdown instantly, then let the server status confirm it.
    setLockSeconds(readPinLockSeconds("gallery", slug));
    getGalleryPublic(slug)
      .then((d) => {
        setLockSeconds(applyServerPinLock("gallery", slug, d));
        setEventInfo(d.gallery || d.event);
        const t = resolveGalleryTheme((d.gallery || {}).theme);
        if (t) setTheme(t);
        const saved = getGalleryToken(slug);
        if (saved) fetchMedia(saved, true);
      })
      .catch(() => setInfoError("Gallery not found. Check the link and try again."))
      .finally(() => setInfoLoading(false));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [slug]);

  const fetchMedia = async (token, silent) => {
    setMediaLoading(true);
    if (!silent) setError("");
    try {
      const data = await getGalleryMedia(slug, token);
      setMedia(data.media || []);
      setGalleryMeta(data);
      const t = resolveGalleryTheme(data.theme);
      if (t) setTheme(t);
      try { setVisitorDone(localStorage.getItem(`moments:visitor:${slug}`) === "1"); } catch {}
      setUnlocked(true);
      setUnlockError("");
      const wantedAlbum = typeof router.query.album === "string" ? router.query.album : "";
      const albumNames = [...new Set([
        ...(data.folders || []),
        ...(data.media || []).map((m) => (m.folder || "").trim() || "General"),
      ])];
      const match = wantedAlbum && albumNames.find(
        (n) => n.toLowerCase() === wantedAlbum.toLowerCase());
      if (match) { setOpenFolder(match); setView("folder"); }
      else if (wantedAlbum && (data.locked_folders || []).some(
        (n) => n.toLowerCase() === wantedAlbum.toLowerCase())) {
        setOpenFolder(wantedAlbum); setView("locked-folder");
      } else setView("albums");
    } catch (err) {
      clearGalleryToken(slug);
      setUnlocked(false);
      setView("hero");
      if (!silent) setError(err.message);
    } finally {
      setMediaLoading(false);
    }
  };

  // Lockout countdown after 5 wrong PINs (backend 429 + retry_after).
  useEffect(() => {
    if (lockSeconds <= 0) return;
    const t = setInterval(
      () =>
        setLockSeconds((s) => {
          if (s <= 1) clearPinLock("gallery", slug);
          return Math.max(0, s - 1);
        }),
      1000);
    return () => clearInterval(t);
  }, [lockSeconds > 0]);

  const attemptUnlock = async (code) => {
    if (unlocking || lockSeconds > 0 || code.length !== 4) return;
    setUnlocking(true);
    setUnlockError("");
    try {
      const data = await unlockGallery(slug, code);
      clearPinLock("gallery", slug);
      saveGalleryToken(slug, data.token);
      setPin("");
      await fetchMedia(data.token);
    } catch (err) {
      if (err.status === 429 || err.data?.locked) {
        setLockSeconds(
          savePinLock(
            "gallery",
            slug,
            err.retryAfter || err.data?.retry_after || 900,
            err.data?.retry_until
          )
        );
        setUnlockError("");
      } else if (err.status === 401 || err.status === 403) {
        setUnlockError("Incorrect PIN. Please try again — or ask your photographer for the gallery PIN.");
      } else if (!err.status || err.status >= 500) {
        setUnlockError("Could not reach the gallery. Check your connection and try again — your PIN was not checked.");
      } else {
        setUnlockError(err.message || "Something went wrong. Please try again.");
      }
      setPin("");
      setShake(true);
      setTimeout(() => setShake(false), 600);
    } finally {
      setUnlocking(false);
    }
  };

  // Enter gallery -> PIN form must be in view (mobile hero is tall).
  useEffect(() => {
    if (view !== "pin") return;
    const t = setTimeout(() => {
      pinFormRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
      window.scrollTo({ top: 0, behavior: "smooth" });
    }, 60);
    return () => clearTimeout(t);
  }, [view]);

  // 4th digit typed -> unlock right away.
  useEffect(() => {
    if (view === "pin" && pin.length === 4) attemptUnlock(pin);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pin, view]);

  // Rotating headline on the entry / PIN hero panels.
  const [heroLine, setHeroLine] = useState(0);
  useEffect(() => {
    if (view !== "pin" && slug) return;
    const t = setInterval(
      () => setHeroLine((i) => (i + 1) % HERO_LINES.length),
      4500
    );
    return () => clearInterval(t);
  }, [view, slug]);

  // Physical keyboard support on the PIN screen when no box is focused
  // (the boxes handle their own keys once focused).
  useEffect(() => {
    if (view !== "pin") return;
    const onKey = (e) => {
      const tag = e.target && e.target.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA") return;
      if (/^[0-9]$/.test(e.key)) {
        setPin((p) => (p.length < 4 ? p + e.key : p));
        setUnlockError("");
      } else if (e.key === "Backspace") {
        setPin((p) => p.slice(0, -1));
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [view]);

  const handleLock = () => {
    clearGalleryToken(slug);
    setUnlocked(false);
    setMedia([]);
    setPin("");
    setViewer(null);
    setSheet(null);
    setOpenFolder(null);
    setView("hero");
  };

  const handleOpenGallery = (e) => {
    e.preventDefault();
    const parsed = parseGuestLink(codeInput);
    if (!parsed) {
      setCodeError("That does not look like a gallery link or code. Paste the full link your photographer sent, or type the gallery code.");
      return;
    }
    if (parsed.type === "event") {
      router.push(`/event?slug=${encodeURIComponent(parsed.slug)}`);
      return;
    }
    router.push(
      `/couple-gallery?gallery=${encodeURIComponent(parsed.slug)}${parsed.album ? `&album=${encodeURIComponent(parsed.album)}` : ""}`);
  };

  const copyLink = async () => {
    try {
      await navigator.clipboard.writeText(
        slug ? galleryShareUrl(slug) : window.location.href);
      setCopied(true);
      showToast("Gallery link copied");
      setTimeout(() => setCopied(false), 2000);
    } catch {
      /* clipboard unavailable — nothing to show */
    }
  };

  const downloadMode = galleryMeta?.download_mode || media[0]?.download_mode || "optimized";
  const allowedDownloadUrl = (item) =>
    downloadMode === "off" ? ""
    : downloadMode === "originals"
      ? item.download_original_url || item.download_url
      : item.download_optimized_url || "";
  // Bulk download = ZIP file(s), never one-by-one saves. Files are
  // fetched from the same presigned URLs single downloads use, so the
  // photographer's download mode is honoured exactly: "originals" zips
  // originals, "optimized" zips optimized copies, "off" has no URLs at
  // all and the buttons stay disabled. Large albums split into part
  // ZIPs (smaller parts on phones / low-memory devices) so the browser
  // never has to hold a whole wedding in RAM.
  const handleDownloadAll = async (kind = "photo", albumItems = null, albumName = "") => {
    const source = albumItems || media;
    const downloadable = source.filter(
      (m) => (kind === "video" ? m.media_type === "video" : m.media_type !== "video")
        && m.status !== "failed" && allowedDownloadUrl(m));
    if (!downloadable.length) { showToast("Downloads are off for this gallery"); return; }
    if (downloadingAll) return;
    downloadCancelRef.current = false;
    setDownloadingAll(true);
    countGalleryDownload(slug, getGalleryToken(slug));

    const lowMemory =
      (typeof navigator !== "undefined" && navigator.deviceMemory && navigator.deviceMemory <= 4)
      || window.matchMedia("(pointer: coarse)").matches
      || window.innerWidth < 768;
    const MB = 1024 * 1024;
    const limits = kind === "video"
      ? { maxCount: lowMemory ? 5 : 20, maxBytes: (lowMemory ? 150 : 500) * MB }
      : { maxCount: lowMemory ? 30 : 100, maxBytes: (lowMemory ? 150 : 400) * MB };
    // size_bytes is the original; optimized copies are far smaller, so
    // estimate generously rather than splitting into needless parts.
    const estimateBytes = (m) => {
      const original = Number(m.size_bytes) || 0;
      if (kind === "video" || downloadMode === "originals") return original || 8 * MB;
      return original ? Math.max(400 * 1024, original * 0.35) : 2 * MB;
    };
    const chunks = chunkForZip(downloadable, { ...limits, estimateBytes });
    const galleryLabel = safeZipSegment(
      galleryMeta?.couple_names || galleryMeta?.title || slug || "gallery", "gallery");
    const baseName = albumName
      ? `${galleryLabel} - ${safeZipSegment(albumName, "album")}`
      : `${galleryLabel} - ${kind === "video" ? "videos" : "photos"}`;

    let done = 0;
    let saved = 0;
    let failed = 0;
    try {
      for (let part = 0; part < chunks.length; part += 1) {
        if (downloadCancelRef.current) break;
        const chunk = chunks[part];
        const entries = new Array(chunk.length).fill(null);
        let next = 0;
        const worker = async () => {
          while (next < chunk.length && !downloadCancelRef.current) {
            const index = next; next += 1;
            const item = chunk[index];
            let blob = null;
            for (let attempt = 0; attempt < 3 && !blob; attempt += 1) {
              try {
                const controller = new AbortController();
                downloadAbortRef.current = controller;
                const res = await fetch(allowedDownloadUrl(item),
                  { signal: controller.signal });
                if (!res.ok) throw new Error(`HTTP ${res.status}`);
                blob = await res.blob();
              } catch (err) {
                if (downloadCancelRef.current) break;
                if (attempt < 2) await new Promise((r) => setTimeout(r, 600 * (attempt + 1)));
              }
            }
            if (blob) {
              const fileName = safeZipSegment(
                downloadMode === "optimized" && kind !== "video"
                  ? `${(item.filename || "photo").replace(/\.[^.]+$/, "")}.jpg`
                  : item.filename || (kind === "video" ? "video.mp4" : "photo.jpg"));
              // All-photos ZIP keeps albums as folders inside the ZIP.
              const entryName = albumName
                ? fileName
                : `${safeZipSegment((item.folder || "").trim() || "General", "General")}/${fileName}`;
              entries[index] = { name: entryName, blob, crc: await crc32OfBlob(blob) };
              saved += 1;
            } else if (!downloadCancelRef.current) {
              failed += 1;
            }
            done += 1;
            setDownloadProgress({
              done, total: downloadable.length, kind,
              part: part + 1, parts: chunks.length,
            });
          }
        };
        await Promise.all([worker(), worker(), worker()]);
        if (downloadCancelRef.current) break;
        const ready = entries.filter(Boolean);
        if (!ready.length) continue;
        const names = uniqueZipNames(ready.map((e) => e.name));
        ready.forEach((entry, i) => { entry.name = names[i]; });
        const zip = buildZipBlob(ready);
        const url = URL.createObjectURL(zip);
        const a = document.createElement("a");
        a.href = url;
        a.download = chunks.length > 1
          ? `${baseName} (part ${part + 1} of ${chunks.length}).zip`
          : `${baseName}.zip`;
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 60000);
        // Let the browser start saving this part before building the next.
        if (part < chunks.length - 1) await new Promise((r) => setTimeout(r, 800));
      }
    } finally {
      setDownloadingAll(false);
      setDownloadProgress(null);
      downloadAbortRef.current = null;
    }
    if (downloadCancelRef.current) {
      showToast(`Download stopped — ${saved} of ${downloadable.length} photos packed`);
    } else if (failed) {
      showToast(`ZIP saved — ${saved} photos inside, ${failed} could not be fetched, try again for those`);
    } else {
      showToast(chunks.length > 1
        ? `${chunks.length} ZIP files saved — ${saved} ${kind === "video" ? "videos" : "photos"} inside`
        : `ZIP saved — ${saved} ${kind === "video" ? "videos" : "photos"} inside`);
    }
  };

  const downloadItem = (item, original) => {
    const href = original
      ? (downloadMode === "originals" ? item.download_original_url : "")
      : item.download_optimized_url;
    if (!href) { showToast("Downloads are off for this gallery"); setSheet(null); return; }
    countGalleryDownload(slug, getGalleryToken(slug));
    const a = document.createElement("a");
    a.href = href;
    a.download = item.filename || "";
    document.body.appendChild(a);
    a.click();
    a.remove();
    setSheet(null);
    showToast(original ? "Downloading original…" : "Downloading optimized copy…");
  };

  const photos = media.filter((m) => m.media_type !== "video" && m.status !== "failed");
  const videos = media.filter((m) => m.media_type === "video" && m.status !== "failed");
  const favItems = media.filter((m) => favs.includes(m.id));

  // Folders, in the order their first photo was uploaded (oldest first);
  // uncategorised photos form an "All Photos" card at the end.
  const folders = useMemo(() => {
    const map = new Map();
    for (const name of galleryMeta?.folders || []) {
      const f = (name || "").trim();
      if (f && f !== "All Photos" && !map.has(f)) map.set(f, []);
    }
    for (const m of [...media].reverse()) {
      const f = (m.folder || "").trim() || "General";
      if (!map.has(f)) map.set(f, []);
      map.get(f).push(m);
    }
    const entries = [...map.entries()];
    const named = entries.filter(([n]) => n !== "General");
    const general = entries.filter(([n]) => n === "General" && n[1].length);
    return [...named, ...general];
  }, [media, galleryMeta]);

  const folderCover = (items) => {
    const photo = items.find((m) => m.media_type !== "video");
    if (photo) return photo.display_url || photo.url;
    // Video-only folder: poster image only, never the video URL.
    return items[0] ? videoPoster(items[0]) || null : null;
  };

  const searchedMedia = media.filter((m) => m.status !== "failed" &&
    matchesQuery(guestSearch, m.filename, m.folder || "General",
      m.media_type === "video" ? "video videos" : "photo photos"));
  const searchedFolders = folders.filter(([name]) =>
    matchesQuery(guestSearch, name));
  const searching = guestSearch.trim().length > 0;
  const cover = eventInfo?.cover_url || null;
  const mediaCount = eventInfo?.media_count ?? media.length;

  const openViewer = (item, list) => { setViewerZoom(false); setViewer({ item, list }); };
  const viewerIndex = viewer
    ? viewer.list.findIndex((m) => m.id === viewer.item.id)
    : -1;
  useEffect(() => {
    if (!viewer) return;
    const onKey = (e) => {
      if (e.key === "Escape") {
        setViewer(null);
        setSheet(null);
      } else if (e.key === "ArrowRight") stepViewer(1);
      else if (e.key === "ArrowLeft") stepViewer(-1);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [viewer]);

  useEffect(() => { if (viewer) preloadViewerNeighbours(viewer.list, viewerIndex); }, [viewer, viewerIndex]);
  const stepViewer = (dir) => {
    if (!viewer || viewer.list.length < 2) return;
    const next =
      (viewerIndex + dir + viewer.list.length) % viewer.list.length;
    setViewerZoom(false);
    setViewer({ item: viewer.list[next], list: viewer.list });
  };

  const lockedFolders = galleryMeta?.locked_folders || [];
  const tabs = [
    { key: "albums", label: "All Photos" },
    ...folders.filter(([, items]) => items.length > 0)
      .map(([name]) => ({ key: `folder:${name}`, label: name })),
    ...lockedFolders.map((name) => ({ key: `locked:${name}`, label: `🔒 ${name}` })),
    ...(videos.length > 0 || view === "videos"
      ? [{ key: "videos", label: "Videos" }] : []),
    ...(favItems.length > 0 || view === "favs"
      ? [{ key: "favs", label: "Favourites" }] : []),
    { key: "more", label: "More" },
  ];
  const activeTab =
    view === "folder" && openFolder ? `folder:${openFolder}`
    : view === "locked-folder" && openFolder ? `locked:${openFolder}` : view;
  const pickTab = (key) => {
    setGuestSearch(""); // tabs must respond even while searching
    if (key.startsWith("locked:")) {
      setOpenFolder(key.slice("locked:".length));
      setView("locked-folder");
    } else if (key.startsWith("folder:")) {
      setOpenFolder(key.slice("folder:".length));
      setView("folder");
    } else {
      setOpenFolder(null);
      setView(key);
    }
  };

  return (
    <>
      <Head>
        <title>Dknott</title>
        <meta name="robots" content="noindex, nofollow" />
        <meta name="theme-color" content={theme.ground} />
        <link rel="icon" type="image/svg+xml" href="/gallery-favicon.svg?v=2" />
        <meta
          name="description"
          content="A private photo and video gallery for the bride and groom. Open it with the PIN from your photographer."
        />
      </Head>

      <div
        className="min-h-[100dvh] transition-colors duration-500"
        style={{
          backgroundColor: theme.ground, color: theme.text,
          backgroundImage: theme.isGradient ? theme.gradient : undefined,
          backgroundAttachment: theme.isGradient ? "fixed" : undefined,
        }}
      >
        {/* ---- loading (never a blank screen) ---- */}
        {slug && infoLoading && (
          <div className="flex min-h-[100dvh] flex-col items-center justify-center bg-ivory px-6 text-center text-ink">
            <p style={serif} className="text-4xl">
              Private <em className="text-wine">Gallery</em>
            </p>
            <p className="eyebrow eyebrow-grey mt-5">Loading your gallery</p>
            <div className="mt-6 flex gap-2" aria-hidden="true">
              {[0, 1, 2].map((i) => (
                <span
                  key={i}
                  className="h-2 w-2 animate-pulse rounded-full bg-wine"
                  style={{ animationDelay: `${i * 0.2}s` }}
                />
              ))}
            </div>
          </div>
        )}

        {/* ---- no link yet: split-screen entry ---- */}
        {!slug && !infoLoading && (
          <div className="flex min-h-[100dvh] flex-col bg-ivory text-ink lg:flex-row">
            <div className="relative flex aspect-[4/3] shrink-0 flex-col justify-end overflow-hidden lg:aspect-auto lg:h-auto lg:flex-1">
              <img
                src={ENTRY_PHOTO}
                alt="Couple in traditional wedding attire"
                className="absolute inset-0 h-full w-full object-cover object-[center_8%] lg:object-[center_18%]"
              />
              <div aria-hidden="true" className="absolute inset-0" style={{ background: "linear-gradient(180deg, rgba(23,18,20,0) 45%, rgba(23,18,20,0.55) 100%)" }} />
              <div className="relative px-6 pb-10 sm:px-10 lg:pb-14">
                <p className="text-[11px] font-bold uppercase tracking-[0.18em] text-[rgba(250,247,242,0.85)]">
                  Dknott Photography
                </p>
                <h2 style={serif} className="mt-3 max-w-md text-[34px] leading-[1.15] text-ivory lg:text-[42px]">
                  {HERO_LINES[heroLine]}
                </h2>
                <div className="mt-5 flex gap-2">
                  {HERO_LINES.map((_, i) => (
                    <button
                      key={i}
                      type="button"
                      aria-label={`Show headline ${i + 1}`}
                      onClick={() => setHeroLine(i)}
                      className="flex h-11 items-center"
                    >
                      <span
                        className={`block h-1.5 rounded-full transition-all ${
                          i === heroLine ? "w-8 bg-ivory" : "w-2 bg-[rgba(250,247,242,0.45)]"
                        }`}
                      />
                    </button>
                  ))}
                </div>
              </div>
            </div>
            <div className="flex flex-1 flex-col justify-center px-6 py-12 sm:px-10 lg:max-w-[520px] lg:shrink-0">
              <p className="eyebrow">Private gallery</p>
              <h1 style={serif} className="mt-3 text-[42px] leading-[1.08]">
                Your private <em className="text-wine">gallery</em>
              </h1>
              <p className="mt-3 leading-relaxed text-warmgrey">
                Your photographer sent you a private link. Paste it below, or
                type your gallery code, then enter the PIN to open your photos
                and videos.
              </p>
              <ul className="mt-6 space-y-2.5 text-[15px] text-ink">
                {[
                  "Only your photos, organised by ceremony",
                  "Download originals in one tap",
                  "Private by PIN. No account, no signup.",
                ].map((t) => (
                  <li key={t} className="flex items-start gap-2.5">
                    <span
                      aria-hidden="true"
                      className="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-sage text-[11px] font-bold text-[#2E4A34]"
                    >
                      ✓
                    </span>
                    {t}
                  </li>
                ))}
              </ul>
              <form onSubmit={handleOpenGallery} className="mt-8 w-full">
                <input
                  value={codeInput}
                  onChange={(e) => {
                    setCodeInput(e.target.value);
                    setCodeError("");
                  }}
                  placeholder="Paste your gallery link or code"
                  aria-label="Gallery link or code"
                  maxLength={2048}
                  className="w-full rounded-[14px] border border-hairline bg-white px-4 py-3.5 text-[15px] text-ink outline-none transition placeholder:text-[#B4AA9C] focus:border-wine focus:ring-2 focus:ring-[rgba(82,19,36,0.16)]"
                />
                <button
                  type="submit"
                  disabled={!codeInput.trim()}
                  className="btn-primary mt-3 w-full"
                >
                  Enter gallery
                </button>
              </form>
              {codeError && (
                <p className="mt-3 text-sm font-medium text-danger">{codeError}</p>
              )}
            </div>
          </div>
        )}

        {/* ---- gallery not found ---- */}
        {slug && infoError && !infoLoading && (
          <div className="mx-auto flex min-h-[100dvh] max-w-md flex-col items-center justify-center bg-ivory px-6 py-14 text-center text-ink">
            <p className="eyebrow">Private gallery</p>
            <h1 style={serif} className="mt-3 text-[42px] leading-[1.08]">
              Gallery <em className="text-wine">not found</em>
            </h1>
            <p className="mt-4 leading-relaxed text-warmgrey">
              This gallery link looks invalid. Check the link, or ask your
              photographer for a fresh one.
            </p>
            <button
              onClick={() => router.push("/couple-gallery")}
              className="btn-secondary mt-8"
            >
              Try another link
            </button>
          </div>
        )}

        {/* ---- cover: editorial PIN-gate door (nothing revealed yet) ---- */}
        {slug && eventInfo && !unlocked && view === "hero" && !infoLoading && (
          <div className="relative min-h-[100dvh]">
            {cover ? (
              <img
                src={cover}
                alt={eventInfo.name}
                className="absolute inset-0 h-full w-full object-cover object-[center_18%]"
              />
            ) : (
              <div className="absolute inset-0 bg-wine" aria-hidden="true" />
            )}
            {/* bottom-only gradient for text — photo stays clear, no theme wash */}
            <div aria-hidden="true" className="absolute inset-0"
                style={{ background: "linear-gradient(180deg, rgba(23,18,20,0) 42%, rgba(23,18,20,0.28) 68%, rgba(23,18,20,0.72) 100%)" }} />
            <div className="relative flex min-h-[100dvh] flex-col items-center justify-end px-6 pb-14 text-center" style={{ textShadow: "0 1px 14px rgba(23,18,20,0.45)" }}>
              <p className="text-[11px] font-bold uppercase tracking-[0.22em] text-[rgba(250,247,242,0.9)]">
                Private Gallery
              </p>
              <h1
                style={serif}
                className="mt-3 max-w-[720px] text-[44px] leading-[1.08] text-ivory sm:text-[64px]"
              >
                {eventInfo.name}
              </h1>
              <p className="mt-3 text-[13px] font-semibold uppercase tracking-[0.18em] text-[rgba(250,247,242,0.85)]">
                by Dknott Photography
              </p>
              {formatGalleryDate(eventInfo.gallery_date) && (
                <p className="mt-2 text-[15px] font-medium text-[rgba(250,247,242,0.92)]">
                  {formatGalleryDate(eventInfo.gallery_date)}
                </p>
              )}
              <button
                onClick={() => setView("pin")}
                className="btn-primary mt-8 !px-10"
              >
                Enter gallery
              </button>
            </div>
          </div>
        )}

        {/* ---- PIN gate: editorial split screen ---- */}
        {slug && eventInfo && !unlocked && view === "pin" && !infoLoading && (
          <div className="flex min-h-[100dvh] flex-col bg-ivory text-ink lg:flex-row">
            {/* photo panel (top on mobile, right on desktop) */}
            <div className="relative order-1 flex aspect-[4/3] shrink-0 flex-col justify-end overflow-hidden lg:order-2 lg:aspect-auto lg:h-auto lg:flex-1">
              {cover ? (
                <img
                  src={cover}
                  alt={eventInfo.name}
                  className="absolute inset-0 h-full w-full object-cover object-[center_12%] lg:object-[center_18%]"
                />
              ) : (
                <img
                  src={ENTRY_PHOTO}
                  alt="Couple in traditional wedding attire"
                  className="absolute inset-0 h-full w-full object-cover object-[center_12%] lg:object-[center_18%]"
                />
              )}
              <div aria-hidden="true" className="absolute inset-0" style={{ background: "linear-gradient(180deg, rgba(23,18,20,0) 45%, rgba(23,18,20,0.55) 100%)" }} />
              <div className="relative hidden px-10 pb-14 lg:block">
                <h2 style={serif} className="max-w-md text-[42px] leading-[1.15] text-ivory">
                  {HERO_LINES[heroLine]}
                </h2>
                <div className="mt-5 flex gap-2">
                  {HERO_LINES.map((_, i) => (
                    <button
                      key={i}
                      type="button"
                      aria-label={`Show headline ${i + 1}`}
                      onClick={() => setHeroLine(i)}
                      className="flex h-11 items-center"
                    >
                      <span
                        className={`block h-1.5 rounded-full transition-all ${
                          i === heroLine ? "w-8 bg-ivory" : "w-2 bg-[rgba(250,247,242,0.45)]"
                        }`}
                      />
                    </button>
                  ))}
                </div>
              </div>
            </div>

            {/* form panel */}
            <div ref={pinFormRef} className="order-2 flex flex-1 scroll-mt-0 flex-col px-5 py-5 sm:px-10 lg:order-1 lg:max-w-[520px] lg:shrink-0 lg:py-6">
              <button
                onClick={() => {
                  setView("hero");
                  setPin("");
                  setUnlockError("");
                }}
                className="btn-secondary self-start !min-h-[44px] !px-5 !py-2 text-sm"
              >
                ← Back
              </button>

              <div className="mx-auto flex w-full max-w-[400px] flex-1 flex-col justify-center py-10">
                <p className="eyebrow">Private Gallery</p>
                <h1 style={serif} className="mt-3 text-[40px] leading-[1.1]">
                  {eventInfo.name}
                </h1>
                <p className="mt-2 text-sm text-warmgrey">
                  by Dknott Photography · Private gallery
                  {formatGalleryDate(eventInfo.gallery_date)
                    ? ` · ${formatGalleryDate(eventInfo.gallery_date)}` : ""}
                </p>

                <p className="mt-9 text-[11px] font-bold uppercase tracking-[0.18em] text-warmgrey">
                  Enter your 4-digit PIN
                </p>
                <div className={`mt-4 ${shake ? "animate-shake" : ""}`}>
                  <PinBoxes
                    value={pin}
                    disabled={unlocking || lockSeconds > 0}
                    onChange={(v) => {
                      setPin(v);
                      setUnlockError("");
                    }}
                  />
                </div>

                {lockSeconds > 0 ? (
                  <p role="alert" className="mt-4 max-w-[320px] rounded-[14px] border border-[rgba(214,69,69,0.4)] bg-[#FDF1F1] px-4 py-3 text-center text-sm font-medium text-[#B32626]">
                    Too many incorrect PINs. Please try again in{" "}
                    <span className="font-bold tabular-nums">
                      {Math.floor(lockSeconds / 60)}:
                      {String(lockSeconds % 60).padStart(2, "0")}
                    </span>
                  </p>
                ) : unlockError && (
                  <p role="alert" className="mt-4 text-sm font-medium text-danger">
                    {unlockError}
                  </p>
                )}

                {eventInfo?.is_online === false && (
                  <p className="mt-4 max-w-[320px] rounded-[14px] border border-[rgba(214,69,69,0.4)] bg-[#FDF1F1] px-4 py-3 text-center text-sm font-medium text-[#B32626]">
                    This gallery is currently offline. Please contact your photographer.
                  </p>
                )}
                <button
                  type="button"
                  onClick={() => attemptUnlock(pin)}
                  disabled={unlocking || lockSeconds > 0 || pin.length !== 4}
                  className="btn-primary mt-7 w-full max-w-[320px]"
                >
                  {unlocking ? "Checking…"
                    : lockSeconds > 0
                      ? `Try again in ${Math.floor(lockSeconds / 60)}:${String(lockSeconds % 60).padStart(2, "0")}`
                      : "Open gallery"}
                </button>

                <p className="mt-8 max-w-[320px] text-[12px] leading-relaxed text-warmgrey">
                  By continuing you agree to our{" "}
                  <a href="/terms" className="font-semibold text-wine underline-offset-2 hover:underline">
                    Terms
                  </a>{" "}
                  and{" "}
                  <a href="/privacy" className="font-semibold text-wine underline-offset-2 hover:underline">
                    Privacy Policy
                  </a>
                  .
                </p>
              </div>
            </div>
          </div>
        )}

        {/* ---- unlocked: editorial gallery ---- */}
        {slug && eventInfo && unlocked && !infoLoading && (
          <div className="mx-auto flex min-h-[100dvh] w-full max-w-[1100px] flex-col px-5 pb-16 sm:px-8">
            <header className="flex items-center justify-between gap-4 py-6">
              <p style={serif} className="flex min-w-0 items-center gap-2.5 truncate text-[22px]" >
                <BrandingLogo src={eventInfo?.site_logo_url || ""} alt=""
                  className="h-10 w-10 shrink-0 rounded-full border border-hairline object-cover" />
                <span className="truncate" style={{ color: theme.accent }}>Dknott Photography</span>
              </p>
              <div className="flex shrink-0 items-center gap-3">
                <p
                  className="text-[11px] font-bold uppercase tracking-[0.16em]"
                  style={{ color: theme.muted }}
                >
                  {countLabel(media.length, "Item", "Items")}
                </p>
                <button
                  onClick={() => setShareOpen(true)}
                  aria-label="Share gallery"
                  title="Share gallery"
                  className="flex h-11 w-11 items-center justify-center rounded-full border transition"
                  style={{ borderColor: theme.line, backgroundColor: theme.card, color: theme.text }}
                >
                  {copied ? (
                    <span aria-hidden="true" className="text-base font-bold">✓</span>
                  ) : (
<IconShare size={18} />
                  )}
                </button>
              </div>
            </header>

            <ShareSheet open={shareOpen} onClose={() => setShareOpen(false)}
              title={eventInfo.name}
              url={galleryShareUrl(slug)}
              text={`${eventInfo.name} — private gallery by Dknott Photography: ${galleryShareUrl(slug)}`} />
            {/* hero cover — container adjusts to the DP's natural aspect:
                whole photo, no crop, no background space/bars */}
            {cover && (
              <span className="relative mx-auto block w-fit max-w-full overflow-hidden rounded-[24px]">
                <CoverImage src={cover} alt={eventInfo.name} fit="natural" />
              </span>
            )}
            <p
              className="mt-8 text-center text-[11px] font-bold uppercase tracking-[0.22em]"
              style={{ color: theme.muted }}
            >
              Gallery by Dknott Photography
            </p>
            <h1
              style={theme.isGradient ? { ...serif,
                backgroundImage: theme.buttonGradient,
                WebkitBackgroundClip: "text", backgroundClip: "text",
                color: "transparent" } : serif}
              className="mt-2 text-center text-[42px] leading-[1.08] sm:text-[58px]"
            >
              {eventInfo.name}
            </h1>

            {formatGalleryDate(galleryMeta?.gallery_date || eventInfo.gallery_date) && (
              <p className="mt-3 text-center text-[15px] font-medium"
                style={{ color: theme.muted }}>
                {formatGalleryDate(galleryMeta?.gallery_date || eventInfo.gallery_date)}
              </p>
            )}
            {galleryMeta?.cta?.text && safeHttpsUrl(galleryMeta.cta.url) && (
              <p className="mt-5 text-center">
                <a href={safeHttpsUrl(galleryMeta.cta.url)} target="_blank" rel="noopener noreferrer"
                  className="inline-flex min-h-[48px] items-center rounded-full px-6 text-sm font-bold"
                  style={{ backgroundColor: theme.accent, backgroundImage: theme.buttonGradient, color: theme.onAccent || theme.ground }}>
                  {galleryMeta.cta.text}
                </a>
              </p>
            )}
            {galleryMeta?.visitor_form_enabled && !visitorDone && !visitorSkipped && (
              <form className="mx-auto mt-6 w-full max-w-[520px] rounded-[20px] border p-5"
                style={{ borderColor: theme.line, backgroundColor: theme.card }}
                onSubmit={async (e) => {
                  e.preventDefault();
                  if (visitorBusy) return;
                  setVisitorError("");
                  if (!visitor.name.trim()) { setVisitorError("Please enter your name."); return; }
                  if (visitor.email && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(visitor.email.trim())) {
                    setVisitorError("That email does not look right — check it or leave it blank."); return;
                  }
                  if (visitor.phone && visitor.phone.replace(/\D/g, "").length < 10) {
                    setVisitorError("That mobile number looks too short — check it or leave it blank."); return;
                  }
                  setVisitorBusy(true);
                  try {
                    await submitGalleryVisitor(slug, getGalleryToken(slug), visitor);
                    setVisitorDone(true);
                    try { localStorage.setItem(`moments:visitor:${slug}`, "1"); } catch {}
                    showToast("Thank you!");
                  } catch (err) {
                    setVisitorError(/429|too many/i.test(err.message || "")
                      ? "Too many submissions from this connection (shared Wi-Fi can cause this). You can skip and browse — nothing is blocked."
                      : err.message);
                  } finally { setVisitorBusy(false); }
                }}>
                <p className="text-sm font-semibold">Before you browse</p>
                <p className="mt-1 text-[13px]" style={{ color: theme.muted }}>
                  Share your details with the photographer so they know
                  who visited. Optional — you can skip and browse.</p>
                {visitorError && <p className="mt-2 text-[13px] text-[#B32626]">{visitorError}</p>}
                <div className="mt-3 grid gap-2">
                  {[["name", "Your name", "text", 120], ["email", "Email", "email", 254], ["phone", "Mobile number", "tel", 20]].map(([k, ph, type, max]) => (
                    <input key={k} type={type} required={k === "name"} placeholder={ph} maxLength={max}
                      value={visitor[k]} onChange={(e) => setVisitor({ ...visitor, [k]: e.target.value })}
                      className="min-h-[48px] rounded-[14px] border px-3.5 text-sm outline-none"
                      style={{ borderColor: theme.line, backgroundColor: theme.ground, color: theme.text }} />
                  ))}
                  <button disabled={visitorBusy}
                    className="min-h-[48px] rounded-full text-sm font-bold disabled:opacity-50"
                    style={{ backgroundColor: theme.accent, backgroundImage: theme.buttonGradient, color: theme.onAccent || theme.ground }}>
                    {visitorBusy ? "Sending…" : "Continue"}</button>
                  <button type="button" onClick={() => setVisitorSkipped(true)}
                    className="min-h-[44px] rounded-full text-sm font-semibold"
                    style={{ color: theme.muted }}>Skip for now</button>
                </div>
              </form>
            )}
            {error && (
              <p className="mx-auto mt-6 w-full max-w-[640px] rounded-[14px] border border-[rgba(214,69,69,0.4)] bg-[#FDF1F1] px-4 py-3 text-center text-sm font-medium text-[#B32626]">
                {error}
              </p>
            )}

            {media.length > 0 && (
              <SearchBar className="mx-auto mt-8 box-border w-full min-w-0 max-w-[520px]"
                id="guest-gallery-search" value={guestSearch}
                onChange={setGuestSearch} placeholder="Search album name, or type video…"
                resultCount={searchedMedia.length} totalCount={media.length}
                style={{ "--ws-text": theme.text, "--ws-line": theme.line,
                  "--ws-accent": theme.accent, "--ws-soft2": theme.card,
                  "--ws-soft": theme.dark ? "rgba(255,255,255,0.14)" : "rgba(23,18,20,0.07)" }} />
            )}
            {searching && searchedFolders.length > 0 && (
              <FolderMatchChips align="center"
                folders={searchedFolders.map(([name, items]) => {
                  const coverItem = items.find((m) => m.media_type !== "video" && (m.display_url || m.url));
                  const albumCover = coverItem ? (coverItem.display_url || coverItem.url) : null;
                  // DP (gallery cover) first, album photo as fallback.
                  return { name, count: items.length, cover: cover || albumCover, fallbackCover: albumCover };
                })}
                onPick={(name) => { pickTab(`folder:${name}`); setGuestSearch(""); }}
                style={{
                  "--ws-text": theme.text, "--ws-muted": theme.muted,
                  "--ws-line": theme.line, "--ws-accent": theme.accent,
                  "--ws-on-accent": theme.onAccent || theme.ground,
                  "--ws-btn": theme.buttonGradient || theme.accent,
                  "--ws-soft": theme.dark ? "rgba(255,255,255,0.14)" : "rgba(23,18,20,0.07)",
                  "--ws-soft2": theme.card, "--ws-ground": theme.ground,
                }} />
            )}

            {/* folder text tabs, accent underline */}
            <nav
              aria-label="Gallery folders"
              className="scrollbar-hide sticky top-0 z-30 -mx-5 mt-9 overflow-x-auto px-5 sm:-mx-8 sm:px-8"
              style={{ backgroundColor: theme.ground }}
            >
              <div className="flex min-w-max justify-start gap-7 sm:justify-center">
                {tabs.map((t) => {
                  const active = activeTab === t.key;
                  return (
                    <button
                      key={t.key}
                      type="button"
                      onClick={() => pickTab(t.key)}
                      aria-current={active ? "page" : undefined}
                      className="min-h-[48px] whitespace-nowrap border-b-2 px-0.5 py-3 text-[15px] transition"
                      style={
                        active
                          ? { borderColor: theme.accent, color: theme.accent, fontWeight: 700 }
                          : { borderColor: "transparent", color: theme.muted, fontWeight: 500 }
                      }
                    >
                      {t.label}
                    </button>
                  );
                })}
              </div>
              <div aria-hidden="true" className="h-px" style={{ backgroundColor: theme.line }} />
            </nav>

            {searching ? (
              <main className="mt-8">
                {searchedMedia.length === 0 ? (
                  <p className="py-16 text-center text-[15px]" style={{ color: theme.muted }}>
                    Nothing matches “{guestSearch}”.
                  </p>
                ) : (
                  <Masonry items={searchedMedia} theme={theme} animateKey="search"
                    onOpen={(item, list) => openViewer(item, list)} />
                )}
              </main>
            ) : view === "albums" ? (
              <main className="mt-8">
                {mediaLoading ? (
                  <p className="py-16 text-center text-sm" style={{ color: theme.muted }}>
                    Loading your photos and videos…
                  </p>
                ) : media.length === 0 ? (
                  <div
                    className="rounded-[20px] border p-10 text-center"
                    style={{ borderColor: theme.line, backgroundColor: theme.card }}
                  >
                    <p className="text-[15px]" style={{ color: theme.muted }}>
                      Nothing here yet. Your photographer is still uploading.
                      Check back soon.
                    </p>
                  </div>
                ) : (
                  <Masonry
                    items={media}
                    theme={theme}
                    onOpen={(item, list) => openViewer(item, list)}
                  />
                )}
              </main>
            ) : null}

            {!searching && view === "locked-folder" && openFolder && (
              <main className="mx-auto mt-10 w-full max-w-[520px]">
                <div className="rounded-[24px] border p-10 text-center"
                  style={{ borderColor: theme.line, backgroundColor: theme.card }}>
                  <p aria-hidden="true" className="text-4xl">🔒</p>
                  <h2 style={serif} className="mt-3 text-[26px]">{openFolder}</h2>
                  <p className="mt-2 text-[15px] leading-relaxed" style={{ color: theme.muted }}>
                    This album is locked by your photographer. Please contact
                    them if you need access.
                  </p>
                </div>
              </main>
            )}

            {!searching && view === "folder" && openFolder && (
              <FolderGrid
                title={openFolder}
                items={folders.find(([n]) => n === openFolder)?.[1] || []}
                theme={theme}
                onOpen={(item, list) => openViewer(item, list)}
                downloadAction={downloadMode !== "off" ? (
                  <span className="ml-auto flex items-center gap-2">
                    <button
                      onClick={() => handleDownloadAll(
                        "photo",
                        folders.find(([n]) => n === openFolder)?.[1] || [],
                        openFolder)}
                      disabled={downloadingAll}
                      className="btn-secondary disabled:opacity-50"
                      style={{ padding: "8px 16px", fontSize: 13 }}
                    >
                      {downloadingAll && downloadProgress
                        ? `Preparing ZIP ${downloadProgress.done}/${downloadProgress.total}${downloadProgress.parts > 1 ? ` · part ${downloadProgress.part}/${downloadProgress.parts}` : ""}…`
                        : "Download album as ZIP"}
                    </button>
                    {downloadingAll && (
                      <button
                        onClick={() => { downloadCancelRef.current = true; downloadAbortRef.current?.abort(); }}
                        className="btn-secondary"
                        style={{ padding: "8px 16px", fontSize: 13 }}
                      >
                        Stop
                      </button>
                    )}
                  </span>
                ) : null}
              />
            )}

            {!searching && view === "videos" && (
              <FolderGrid
                title="Videos"
                items={videos}
                theme={theme}
                onOpen={(item, list) => openViewer(item, list)}
                emptyText="No videos in this gallery yet."
              />
            )}

            {!searching && view === "favs" && (
              <FolderGrid
                title="Favourites"
                items={favItems}
                theme={theme}
                onOpen={(item, list) => openViewer(item, list)}
                emptyText="Open any photo and tap the heart to keep it here."
              />
            )}

            {!searching && view === "more" && (
              <main className="mx-auto mt-10 w-full max-w-[420px] space-y-3">
                <button
                  onClick={() => handleDownloadAll("photo")}
                  disabled={downloadingAll || photos.length === 0 || downloadMode === "off"}
                  className="btn-primary w-full disabled:opacity-50"
                >
                  {downloadingAll && downloadProgress?.kind === "photo"
                    ? `Preparing ZIP ${downloadProgress.done}/${downloadProgress.total}${downloadProgress.parts > 1 ? ` · part ${downloadProgress.part}/${downloadProgress.parts}` : ""}…`
                    : `Download all photos as ZIP (${photos.length})`}
                </button>
                {videos.length > 0 && (
                  <button
                    onClick={() => handleDownloadAll("video")}
                    disabled={downloadingAll || downloadMode === "off"}
                    className="btn-secondary w-full disabled:opacity-50"
                  >
                    {downloadingAll && downloadProgress?.kind === "video"
                      ? `Preparing ZIP ${downloadProgress.done}/${downloadProgress.total}${downloadProgress.parts > 1 ? ` · part ${downloadProgress.part}/${downloadProgress.parts}` : ""}…`
                      : `Download all videos as ZIP (${videos.length})`}
                  </button>
                )}
                {downloadingAll && (
                  <button onClick={() => { downloadCancelRef.current = true; downloadAbortRef.current?.abort(); }}
                    className="btn-secondary w-full">
                    Stop download
                  </button>
                )}
                {downloadMode === "off" && (
                  <p className="text-center text-[13px]" style={{ color: theme.muted }}>
                    Downloads are off for this gallery — please ask your
                    photographer.
                  </p>
                )}
                <button onClick={handleLock} className="btn-secondary w-full">
                  Lock gallery
                </button>
                <p
                  className="pt-4 text-center text-[13px] leading-relaxed"
                  style={{ color: theme.muted }}
                >
                  This is a private gallery, shared only with the couple by
                  their photographer. Please keep your PIN to yourselves.
                </p>
              </main>
            )}

            <footer
              className="mt-16 border-t pt-8 text-center"
              style={{ borderColor: theme.line }}
            >
              <p style={serif} className="text-[22px]">
                <span style={{ color: theme.accent }}>Dknott Photography</span>
              </p>
              <p className="mt-3 flex flex-wrap items-center justify-center gap-x-6 gap-y-1 text-sm font-semibold">
                <a
                  href="https://www.dknottphotography.in"
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex min-h-[44px] items-center underline-offset-2 hover:underline"
                  style={{ color: theme.text }}
                >
                  dknottphotography.in
                </a>
                <a
                  href="https://www.instagram.com/dknottphotography"
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex min-h-[44px] items-center underline-offset-2 hover:underline"
                  style={{ color: theme.text }}
                >
                  Instagram
                </a>
                <a
                  href="https://m.youtube.com/@dknottphotography"
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex min-h-[44px] items-center underline-offset-2 hover:underline"
                  style={{ color: theme.text }}
                >
                  YouTube
                </a>
              </p>
              <p className="text-[12px]" style={{ color: theme.muted }}>
                Private gallery · Dknott
              </p>
            </footer>
          </div>
        )}

        {/* ---- lightbox ---- */}
        {viewer && (
          <div
            className="fixed inset-0 z-50 flex flex-col bg-ink"
            role="dialog"
            aria-modal="true"
            aria-label={viewer.item.filename}
          >
            <div className="flex items-center justify-between gap-2 px-3 pb-2 pt-[max(0.75rem,env(safe-area-inset-top))] sm:px-4">
              <button
                onClick={() => {
                  setViewer(null);
                  setSheet(null);
                }}
                aria-label="Close"
                className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full bg-[rgba(250,247,242,0.14)] text-xl text-ivory transition hover:bg-[rgba(250,247,242,0.26)]"
              >
                ✕
              </button>
              <p className="min-w-0 flex-1 truncate text-center text-sm text-[rgba(250,247,242,0.85)]">
                {viewer.item.filename}
                {viewer.list.length > 1
                  ? ` · ${viewerIndex + 1} / ${viewer.list.length}`
                  : ""}
              </p>
              <div className="flex shrink-0 items-center gap-2">
                <button
                  onClick={() => toggleFav(viewer.item.id)}
                  aria-label="Favourite"
                  aria-pressed={favs.includes(viewer.item.id)}
                  className="flex h-11 w-11 items-center justify-center rounded-full bg-[rgba(250,247,242,0.14)] text-xl text-ivory transition hover:bg-[rgba(250,247,242,0.26)]"
                >
                  {favs.includes(viewer.item.id) ? "♥" : "♡"}
                </button>
                {viewer.item.media_type !== "video" && (
                <button
                  onClick={() => setViewerZoom((z) => !z)}
                  aria-label={viewerZoom ? "Zoom out" : "Zoom in"}
                  aria-pressed={viewerZoom}
                  className="flex h-11 w-11 items-center justify-center rounded-full bg-[rgba(250,247,242,0.14)] text-xl text-ivory transition hover:bg-[rgba(250,247,242,0.26)]"
                >
                  {viewerZoom ? "−" : "+"}
                </button>
                )}
                {downloadMode !== "off" && (
                <button
                  onClick={() => setSheet("download")}
                  aria-label="Download options"
                  className="flex h-11 w-11 items-center justify-center rounded-full bg-[rgba(250,247,242,0.14)] text-xl text-ivory transition hover:bg-[rgba(250,247,242,0.26)]"
                >
                  ↓
                </button>
                )}
              </div>
            </div>

            <div
              className={`relative flex min-h-0 flex-1 items-center justify-center px-2 pb-[max(0.75rem,env(safe-area-inset-bottom))] ${viewerZoom ? "overflow-auto" : ""}`}
              onTouchStart={(e) => { viewerTouchXRef.current = e.touches[0].clientX; }}
              onTouchEnd={(e) => {
                if (viewerTouchXRef.current === null || viewerZoom
                    || viewer.item.media_type === "video") return;
                const dx = e.changedTouches[0].clientX - viewerTouchXRef.current;
                viewerTouchXRef.current = null;
                if (dx < -48) stepViewer(1);
                if (dx > 48) stepViewer(-1);
              }}
            >
              {viewer.list.length > 1 && (
                <>
                  <button
                    onClick={() => stepViewer(-1)}
                    aria-label="Previous"
                    className="absolute left-2 z-10 flex h-11 w-11 items-center justify-center rounded-full bg-[rgba(23,18,20,0.72)] text-2xl text-ivory transition hover:bg-wine"
                  >
                    ‹
                  </button>
                  <button
                    onClick={() => stepViewer(1)}
                    aria-label="Next"
                    className="absolute right-2 z-10 flex h-11 w-11 items-center justify-center rounded-full bg-[rgba(23,18,20,0.72)] text-2xl text-ivory transition hover:bg-wine"
                  >
                    ›
                  </button>
                </>
              )}
              {viewer.item.media_type === "video" ? (
                viewer.item.url ? (
                  <video
                    key={viewer.item.id}
                    src={viewer.item.url}
                    poster={videoPoster(viewer.item)}
                    controls
                    autoPlay
                    playsInline
                    className="max-h-full max-w-full rounded-[12px] object-contain"
                  />
                ) : (
                  <div className="max-w-[520px] px-4 text-center">
                    {videoPoster(viewer.item) && (
                      <img src={videoPoster(viewer.item)} alt={viewer.item.filename}
                        className="mx-auto max-h-[60vh] rounded-[12px] object-contain" />
                    )}
                    <p className="mt-4 text-sm leading-relaxed text-[rgba(250,247,242,0.85)]">
                      Video playback is off for this gallery. Please ask
                      your photographer for this video.
                    </p>
                  </div>
                )
              ) : (
                <ViewerImage key={viewer.item.id} item={viewer.item} zoom={viewerZoom}
                  onDoubleClick={() => setViewerZoom((z) => !z)} />
              )}
            </div>

            {sheet === "download" && (
              <div
                className="absolute inset-0 z-10 flex items-end bg-[rgba(23,18,20,0.6)] sm:items-center sm:justify-center"
                onClick={() => setSheet(null)}
              >
                <div
                  className="w-full rounded-t-[24px] bg-ivory p-6 pb-[max(1.5rem,env(safe-area-inset-bottom))] text-ink sm:max-w-[400px] sm:rounded-[24px]"
                  onClick={(e) => e.stopPropagation()}
                >
                  <p style={serif} className="text-center text-[26px]">
                    Download <em className="text-wine">photo</em>
                  </p>
                  {downloadMode === "originals" && viewer.item.download_original_url && (
                  <button
                    onClick={() => downloadItem(viewer.item, true)}
                    className="btn-primary mt-5 w-full"
                  >
                    Download Original
                  </button>
                  )}
                  {downloadMode !== "off" && viewer.item.download_optimized_url && (
                  <button
                    onClick={() => downloadItem(viewer.item, false)}
                    className="btn-secondary mt-2.5 w-full"
                  >
                    Download Optimized
                  </button>
                  )}
                  {downloadMode === "off" && (
                    <p className="mt-5 text-center text-sm text-warmgrey">
                      Downloads are off for this gallery.
                    </p>
                  )}
                  <button
                    onClick={() => setSheet(null)}
                    className="mt-2.5 min-h-[48px] w-full rounded-full text-[15px] font-semibold text-warmgrey transition hover:text-ink"
                  >
                    Close
                  </button>
                </div>
              </div>
            )}
          </div>
        )}

        {/* ---- toast ---- */}
        {toast && (
          <div
            role="status"
            className="fixed bottom-6 left-1/2 z-[60] w-max max-w-[92vw] -translate-x-1/2 rounded-full bg-ink px-5 py-3 text-center text-sm font-semibold text-ivory shadow-float"
          >
            {toast}
          </div>
        )}
      </div>
    </>
  );
}

const MASONRY_PAGE = 60;

function Masonry({ items, theme, onOpen, animateKey = "" }) {
  // Large galleries render in pages instead of thousands of tiles.
  const [shown, setShown] = useState(MASONRY_PAGE);
  const [ratios, learnRatio] = useLearnedRatios();
  useEffect(() => { setShown(MASONRY_PAGE); }, [items]);
  const visible = items.slice(0, shown);
  return (
    <>
      <MasonryGrid
        animateKey={animateKey}
        breakpoints={[[1024, 5], [640, 4], [0, 2]]}
        heights={visible.map((item) => mediaHeightRatio(item, ratios))}>
        {visible.map((item) => (
          <div
            key={item.id}
            className="group relative block w-full overflow-hidden rounded-[10px]"
          >
            <button
              onClick={() => onOpen(item, items)}
              className="block w-full"
              aria-label={item.filename}
            >
              {item.media_type === "video" ? (
                <span className="relative block aspect-[4/3] w-full overflow-hidden">
                  {item.url || videoPoster(item) ? (
                    <video
                      src={videoThumbSrc(item)}
                      poster={videoPoster(item)}
                      preload="metadata"
                      muted
                      playsInline
                      className="h-full w-full object-cover"
                    />
                  ) : (
                    <span className="flex h-full w-full items-center justify-center px-3 text-center text-[12px] font-semibold"
                      style={{ color: theme.muted }}>
                      Video
                    </span>
                  )}
                  <span className="absolute inset-0 flex items-center justify-center">
                    <span className="flex h-11 w-11 items-center justify-center rounded-full bg-[rgba(23,18,20,0.72)] text-sm text-ivory">
                      {item.url ? "▶" : "🔒"}
                    </span>
                  </span>
                </span>
              ) : (
                <img
                  src={item.display_url || item.url}
                  alt={item.filename}
                  width={item.width || undefined}
                  height={item.height || undefined}
                  onLoad={(e) => learnRatio(item, e)}
                  style={{ aspectRatio: `1 / ${mediaHeightRatio(item, ratios)}` }}
                  className="block w-full bg-[#FAF7F2] object-cover transition duration-500 group-hover:scale-[1.02]"
                  loading="lazy"
                />
              )}
            </button>
          </div>
        ))}
      </MasonryGrid>
      {shown < items.length && (
        <div className="mt-4 text-center">
          <button
            type="button"
            onClick={() => setShown((n) => n + MASONRY_PAGE)}
            className="btn-secondary"
          >
            Show more ({items.length - shown} remaining)
          </button>
        </div>
      )}
    </>
  );
}

function FolderGrid({ title, items, theme, onOpen, emptyText, animateKey = "", downloadAction = null }) {
  return (
    <main className="mt-8">
      <div className="flex flex-wrap items-center gap-3 pb-5">
        <h2 style={serif} className="text-[30px] leading-tight">
          {title}
        </h2>
        <span
          className="rounded-full border px-3 py-1 text-[12px] font-semibold"
          style={{ borderColor: theme.line, color: theme.muted }}
        >
          {countLabel(items.length, "Item", "Items")}
        </span>
        {downloadAction}
      </div>
      {items.length === 0 ? (
        <p className="py-16 text-center text-[15px]" style={{ color: theme.muted }}>
          {emptyText || "Nothing here yet."}
        </p>
      ) : (
        <Masonry items={items} theme={theme} onOpen={onOpen}
          animateKey={animateKey || title} />
      )}
    </main>
  );
}
