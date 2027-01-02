import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import Head from "next/head";
import { useRouter } from "next/router";
import StudioHeader from "../components/StudioHeader";
import { useAdminTheme, AdminThemeToggle } from "../components/AdminTheme";
import GallerySettings from "../components/GallerySettings";
import LogoSettings from "../components/LogoSettings";
import SearchBar, { matchesQuery, FolderMatchChips } from "../components/SearchBar";
import ShareSheet from "../components/ShareSheet";
import Dropdown from "../components/Dropdown";
import ConfirmDialog from "../components/ConfirmDialog";
import DuplicateReportDialog from "../components/DuplicateWarningDialog";
import { qrPngDataUrl } from "../lib/qrcode";
import CoverImage from "../components/CoverImage";
import DpCropEditor, { DpCropPreview } from "../components/DpCrop";
import MasonryGrid, { mediaHeightRatio, useLearnedRatios } from "../components/MasonryGrid";
import { AlbumLogoPanel, FreeCropOverlay, FULL_CROP, logoState, normalizeCrop } from "../components/AlbumLogoCrop";
import UploadWatermarkPanel from "../components/UploadWatermarkPanel";
import ViewerImage, { preloadViewerNeighbours } from "../components/ViewerImage";
import ResponsivePhoto from "../components/ResponsivePhoto";
import { resolveGalleryTheme, GALLERY_THEMES } from "../components/galleryThemes";
import { IconRefresh, IconTrash, IconCheck, IconSliders, IconPalette, IconShare, IconChevronRight, IconLock, IconPlus, IconUpload, IconEye, IconEyeOff, IconSearch, IconX, IconImage, IconQr, IconUsers, IconWhatsApp, IconMenu } from "../components/icons";
import {
  getToken,
  clearAuth,
  fetchMe,
  listGalleries,
  createGallery,
  deleteGallery,
  galleryDeleteStatus,
  setGalleryPasscode,
  setGalleryCover,
  renameGallery,
  listGalleryMedia,
  listGalleryMediaPage,
  dismissGalleryReupload,
  getGalleryDuplicates,
  dismissGalleryDuplicateGroup,
  deleteGalleryMedia,
  reprocessGalleryMedia,
  reprocessFailedGalleryMedia,
  galleryQrUrl,
  galleryShareUrl,
  galleryCoverUrl,
  updateMe,
  DEFAULT_CONTACT_NUMBER,
  uploadGalleryMediaProgress,
  filterGalleryUploadFiles,
  GALLERY_UPLOAD_ACCEPT,
  isIOSLike,
  isWebKitLike,
  listUsers,
  updateUser,
  bulkGalleryMedia,
  reorderGalleryMedia,
  setMediaEdit,
  setMediaWatermark,
  deleteGalleryFolder,
  createGalleryFolder,
  renameGalleryFolder,
  setAlbumLock,
  setAlbumCover,
  albumDownloadList,
  getGallerySettings,
  updateGallerySettings,
  getLogoSettings,
  resolveUrl,
  galleryAdminCounts,
  applyGalleryCounts,
  isDemoMode,
} from "../lib/api";

// Moments Photographer Studio (couple galleries only; Dknott Events
// has its own studio at /events-admin) — wine & ivory editorial system: ivory ground,
// white hairline panels, Instrument Serif headings, wine pill actions.
const serif = { fontFamily: "'Instrument Serif', Georgia, 'Times New Roman', serif" };
const INK = "var(--admin-bg)";
const PANEL = "var(--admin-surface)";
const TEAL = "var(--admin-primary-bg)";
const TEAL_BRIGHT = "var(--admin-accent)";
const GREEN = "#1F9D63";
const PAPER = "var(--admin-text)";
const MUTED = "var(--admin-muted)";

// Dknott social links shared in the WhatsApp gallery message.
const INSTAGRAM_URL =
  "https://www.instagram.com/dknottphotography?knvt=MTkyaGh2aXlic3hu";
const YOUTUBE_URL = "https://m.youtube.com/@dknottphotography";

// Shared styling: hairline fields, wine pill primary, white pill secondary.
const fieldCls =
  "min-h-[48px] rounded-[14px] border border-hairline bg-white px-3.5 py-2.5 text-base text-ink outline-none transition placeholder:text-[#B4AA9C] focus:border-wine focus:ring-2 focus:ring-[rgba(82,19,36,0.16)] sm:text-sm";
const btnTealCls =
  "inline-flex min-h-[48px] items-center justify-center rounded-full px-5 py-2.5 text-sm font-semibold transition hover:opacity-90 disabled:opacity-50";
const btnOutlineCls =
  "inline-flex min-h-[48px] items-center justify-center rounded-full border border-hairline bg-white px-5 py-2.5 text-sm font-semibold transition hover:border-[#CFC2B2] disabled:opacity-50";
const panelStyle = { backgroundColor: PANEL, color: PAPER, border: "1px solid var(--admin-line)" };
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

// Gallery row helpers: "22 Dec 2026" date + couple initials behind the
// cover thumb (shown until/if the cover image loads).
function formatGalleryDate(value) {
  if (!value) return "";
  const d = new Date(`${String(value).slice(0, 10)}T00:00:00`);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleDateString("en-IN", {
    day: "numeric", month: "short",
    ...(d.getFullYear() !== new Date().getFullYear() ? { year: "numeric" } : {}),
  });
}
function galleryInitials(name) {
  const parts = String(name || "").split(/&|\s+/).filter(Boolean);
  return parts.slice(0, 2).map((w) => w[0].toUpperCase()).join("") || "D";
}
// Backend timestamps are naive UTC (no trailing Z); JS would
// parse them as local time (IST = +5:30), making fresh uploads
// look 5.5h old. Normalize naive ISO strings to UTC.
function parseUtcMs(value) {
  if (!value) return NaN;
  const str = String(value);
  const naive = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?$/.test(str);
  return Date.parse(naive ? `${str}Z` : str);
}
// ve.ai galleries home: relative age under the gallery name.
function relativeAge(value) {
  if (!value) return "";
  const t = parseUtcMs(value);
  if (Number.isNaN(t)) return "";
  const days = Math.floor((Date.now() - t) / 86400000);
  if (days <= 0) return "today";
  if (days === 1) return "1 day ago";
  if (days < 30) return `${days} days ago`;
  const months = Math.floor(days / 30);
  if (months < 12) return `${months} month${months === 1 ? "" : "s"} ago`;
  const years = Math.floor(months / 12);
  return `${years} year${years === 1 ? "" : "s"} ago`;
}
const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
// Gallery card cover: container aspect follows the DP/cover image
// itself — whole image, full width, no blurred side spaces/bars and
// no crop (portrait DP = tall card, landscape DP = wide card).
// Initials box only when there is no cover or it fails to load.
function GalleryCardCover({ gallery, variant = "grid", children = null }) {
  const primary = galleryCoverUrl(gallery.slug, gallery.cover_version || gallery.cover_media_id) || gallery.cover_url;
  const [src, setSrc] = useState(primary);
  const [failed, setFailed] = useState(false);
  useEffect(() => { setSrc(primary); setFailed(false); }, [primary]);
  const onError = () => {
    if (gallery.cover_url && src !== gallery.cover_url) setSrc(gallery.cover_url);
    else setFailed(true);
  };
  if (!src || failed) {
    return (
      <span className={variant === "grid"
        ? "relative flex h-full w-full items-center justify-center overflow-hidden bg-[linear-gradient(145deg,#521324,#8A4B5E)] text-[rgba(250,247,242,0.75)]"
        : "relative flex h-14 w-14 shrink-0 items-center justify-center overflow-hidden rounded-[14px] bg-[linear-gradient(135deg,#521324,#8A4B5E)] sm:h-16 sm:w-24 sm:rounded-[16px]"}>
        <span aria-hidden="true" className={variant === "grid" ? "text-3xl" : "text-lg"}>▱</span><span className="sr-only">{galleryInitials(gallery.name)}</span>
        {children}
      </span>
    );
  }
  return (
    <span className={variant === "grid"
      ? "relative block h-full w-full overflow-hidden bg-[var(--admin-hover)]"
      : "relative block shrink-0 overflow-hidden rounded-[14px] bg-[linear-gradient(135deg,#521324,#8A4B5E)] sm:rounded-[16px]"}>
      <img src={src} alt="" loading="lazy" decoding="async" onError={onError}
        className={variant === "grid" ? "gallery-hover-image block h-full w-full object-cover object-[center_18%]" : "block h-auto w-auto max-h-14 max-w-[72px] sm:max-h-16 sm:max-w-24"} />
      {children}
    </span>
  );
}
const MEDIA_SORTS = [
  ["default", "Sort: Default order"],
  ["name-asc", "Name A-Z"],
  ["name-desc", "Name Z-A"],
  ["size-asc", "Size: Small to large"],
  ["size-desc", "Size: Large to small"],
  ["date-desc", "Uploaded: Newest first"],
  ["date-asc", "Uploaded: Oldest first"],
  ["type-photo", "Type: Photos first"],
  ["type-video", "Type: Videos first"],
];
const GALLERY_SORTS = [
  ["updated", "Recently Updated"],
  ["created", "Recently Created"],
  ["name", "A-Z"],
  ["albums", "Albums Count"],
  ["images", "Images Count"],
];


// Owner-only PIN reveal for gallery cards/list. The value comes from
// the authenticated owner payload; default is always masked and each
// gallery/PIN toggles independently without opening the gallery.
function GalleryPinReveal({ label, value, hasPin, galleryName, overlay = false }) {
  const [visible, setVisible] = useState(false);
  if (!hasPin && !value) {
    return <span className="inline-flex min-h-[44px] items-center text-[12px] font-semibold" style={{ color: overlay ? "rgba(255,255,255,.82)" : "var(--admin-muted)" }}>{label === "Guest PIN" ? "Guest PIN off" : "No PIN yet"}</span>;
  }
  const unavailable = visible && !value;
  return (
    <button type="button"
      aria-label={`${visible ? "Hide" : "Show"} ${label} for ${galleryName}`}
      aria-pressed={visible}
      title={unavailable ? `${label} unavailable — set it once in Gallery settings to display it` : `${visible ? "Hide" : "Show"} ${label}`}
      onClick={(event) => { event.preventDefault(); event.stopPropagation(); setVisible((v) => !v); }}
      className={overlay ? "gallery-pin-reveal pointer-events-auto inline-flex min-h-[44px] min-w-[44px] items-center gap-1.5 border-0 bg-transparent p-0 text-[12px] font-bold text-white transition hover:opacity-85 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white" : "gallery-pin-reveal inline-flex min-h-[44px] min-w-[44px] items-center gap-1.5 border-0 bg-transparent p-0 text-[12px] font-bold text-[var(--admin-text)] transition hover:opacity-75 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--admin-accent)]"}>
      <span>{label} {visible ? (value || "set once") : "••••"}</span>
      {visible ? <IconEyeOff size={16} /> : <IconEye size={16} />}
    </button>
  );
}

// QR image with a graceful fallback instead of broken-image alt text.
function QrImage({ src, alt }) {
  const [failed, setFailed] = useState(false);
  if (failed) {
    return (
      <div className="flex aspect-square w-[min(68vw,220px)] items-center justify-center rounded-[16px] border border-dashed border-hairline bg-ivory p-4 text-center text-[13px] font-medium text-warmgrey sm:w-44">
        QR preview unavailable — use Download QR or copy the gallery link.
      </div>
    );
  }
  return (
    <img src={src} alt={alt} loading="lazy" decoding="async" onError={() => setFailed(true)}
      className="aspect-square w-[min(68vw,220px)] rounded-[16px] border border-hairline bg-white p-2.5 sm:w-44" />
  );
}

export default function AdminPage() {
  const router = useRouter();
  const [adminTheme, setAdminTheme] = useAdminTheme();
  const [sidebarOpen, setSidebarOpen] = useState(true);
  useEffect(() => {
    try {
      const saved = window.localStorage.getItem("dknott-admin-sidebar-open");
      if (saved === "0") setSidebarOpen(false);
    } catch {}
  }, []);
  const toggleSidebar = (open) => {
    setSidebarOpen(open);
    try { window.localStorage.setItem("dknott-admin-sidebar-open", open ? "1" : "0"); } catch {}
  };
  const [me, setMe] = useState(null);
  const [authChecked, setAuthChecked] = useState(false);
  const [notAdmin, setNotAdmin] = useState(false);

  const [error, setError] = useState("");

  const [tab, setTab] = useState("gallery"); // gallery | users
  const [demoAdmin, setDemoAdmin] = useState(false);
  const [users, setUsers] = useState([]);
  const [usersLoading, setUsersLoading] = useState(false);
  const [defaultContactInput, setDefaultContactInput] = useState(null);
  const [defaultContactNote, setDefaultContactNote] = useState("");
  const [defaultContactSaving, setDefaultContactSaving] = useState(false);
  const [pinVisible, setPinVisible] = useState(false);
  const [mediaSort, setMediaSort] = useState("default");
  const [downloadState, setDownloadState] = useState(null); // {album,done,total}
  const downloadCancelRef = useRef(false);
  const editorSnapshotRef = useRef(null);
  const galleryRequestRef = useRef(0);
  const mediaFetchedAtRef = useRef(0);
  const previewErrorRefreshRef = useRef(0);
  const clearBrokenOnRefreshRef = useRef(false);
  const prevGalleryIdRef = useRef(null);

  // ---- couple's gallery ----
  const [galleryMedia, setGalleryMedia] = useState([]);
  const [reuploadFiles, setReuploadFiles] = useState([]);
  const [dismissedReuploadKeys, setDismissedReuploadKeys] = useState(() => new Set());
  const [reuploadDismissBusy, setReuploadDismissBusy] = useState(false);
  const [galleryLoading, setGalleryLoading] = useState(false);
  // Progressive large-gallery load: page one renders immediately,
  // remaining pages append; a failed page keeps loaded tiles
  // behind a Retry banner instead of skeleton-forever.
  const [mediaLoadError, setMediaLoadError] = useState("");
  const [mediaLoadProgress, setMediaLoadProgress] = useState(null);
  const mediaFullyLoadedRef = useRef(false);
  const folderPriorityRef = useRef("");
  const pollTickRef = useRef(0);
  const [galleryUploading, setGalleryUploading] = useState(false);
  const [galleryProgress, setGalleryProgress] = useState(null);
  const [galleryNote, setGalleryNote] = useState("");
  const [passcodeInput, setPasscodeInput] = useState("");
  const [passcodeSaving, setPasscodeSaving] = useState(false);
  const [passcodeNote, setPasscodeNote] = useState("");
  // PIN most recently saved in this visit, kept in memory only for
  // this gallery (never localStorage — audit 23 Dec 2026). Cleared
  // when another gallery is picked, on logout and on page close.
  const [savedPin, setSavedPin] = useState({ galleryId: null, pin: "" });
  // WhatsApp display picture: the admin-picked cover photo for the link
  // preview (NULL = first photo uploaded).
  const [coverSaving, setCoverSaving] = useState(false);
  const [coverNote, setCoverNote] = useState("");
  const [dpCropOpen, setDpCropOpen] = useState(false);
  // Rename: inline editor for the couple's name on the ticket card.
  const [renameEditing, setRenameEditing] = useState(false);
  const [renameInput, setRenameInput] = useState("");
  const [renameSaving, setRenameSaving] = useState(false);
  const [renameNote, setRenameNote] = useState("");
  // Logo size: resize the Dknott watermark on one photo or a whole
  // gallery (slider = logo width as % of the photo width, 5-25;
  // standard is 9%). Videos carry no watermark.
  const [wmEditingId, setWmEditingId] = useState(null);
  const [wmSize, setWmSize] = useState(9);
  const [wmPosition, setWmPosition] = useState("left");
  const [wmSaving, setWmSaving] = useState(false);
  const [wmNote, setWmNote] = useState("");
  const DEFAULT_EDIT = { crop: FULL_CROP, aspect: "free", zoom: 1, pan_x: 0, pan_y: 0, rotate: 0, brightness: 1, contrast: 1, saturation: 1, filter: "original" };
  const [editParams, setEditParams] = useState(DEFAULT_EDIT);
  const [galleryCopied, setGalleryCopied] = useState(false);
  const [galleryFolderFilter, setGalleryFolderFilter] = useState("All");
  const [diffuseNonce, setDiffuseNonce] = useState(0);
  const [addDragOver, setAddDragOver] = useState(false);
  const [queuedUploadCount, setQueuedUploadCount] = useState(0);
  // ve.ai-style pre-upload watermark panel: selected batch waits
  // here for Apply/Opacity/Size; choice is stored per photo.
  const [pendingUploadFiles, setPendingUploadFiles] = useState(null);
  const [lastWatermarkChoice, setLastWatermarkChoice] = useState(null);
  const uploadInputRef = useRef(null);
  const uploadQueueRef = useRef([]);
  const uploadProcessingRef = useRef(false);
  const addDragDepthRef = useRef(0);
  const [viewerIndex, setViewerIndex] = useState(null);
  const [viewerMenuOpen, setViewerMenuOpen] = useState(false);
  const [viewerZoom, setViewerZoom] = useState(1);
  const [rearrangeMode, setRearrangeMode] = useState(false);
  const [rearrangeIds, setRearrangeIds] = useState([]);
  const [rearrangeBusy, setRearrangeBusy] = useState(false);
  const dragMediaIdRef = useRef(null);
  const [brokenPreviewIds, setBrokenPreviewIds] = useState(() => new Set());
  const [mediaRatios, learnMediaRatio] = useLearnedRatios();
  const [reprocessingId, setReprocessingId] = useState(null);
  const [retryAll, setRetryAll] = useState(null); // {done,total} while bulk retry runs
  const [selectMode, setSelectMode] = useState(false);
  const [selectedMedia, setSelectedMedia] = useState([]);
  const [bulkFolder, setBulkFolder] = useState("");
  const [deleteGalleryConfirm, setDeleteGalleryConfirm] = useState(null);
  // Async delete progress: item leaves the grid instantly, banner
  // polls delete-status until the background purge finishes.
  const [deleteJobs, setDeleteJobs] = useState([]);
  const deleteJobsRef = useRef([]);
  deleteJobsRef.current = deleteJobs;
  const addDeleteJob = (job) => setDeleteJobs((prev) =>
    [...prev.filter((j) => j.key !== job.key), job]);
  useEffect(() => {
    if (!deleteJobs.length || demoAdmin) return undefined;
    const timer = setInterval(async () => {
      for (const job of deleteJobsRef.current) {
        try {
          const st = await galleryDeleteStatus(job.galleryId);
          if (job.folder) {
            const entry = (st.folders || []).find((f) => f.folder === job.folder);
            if (!entry || entry.remaining === 0) {
              setDeleteJobs((prev) => prev.filter((j) => j.key !== job.key));
              showAdminToast(`Deleted album ${job.folder}.`);
            } else {
              setDeleteJobs((prev) => prev.map((j) => j.key === job.key
                ? { ...j, total: entry.total, done: entry.done, percent: entry.percent } : j));
            }
          } else if (st.deleted) {
            setDeleteJobs((prev) => prev.filter((j) => j.key !== job.key));
            showAdminToast(`Deleted gallery "${job.label}".`);
          } else {
            setDeleteJobs((prev) => prev.map((j) => j.key === job.key
              ? { ...j, total: st.total, done: st.done, percent: st.percent } : j));
          }
        } catch { /* keep polling; purge continues server-side */ }
      }
    }, 2000);
    return () => clearInterval(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [deleteJobs.length > 0, demoAdmin]);
  const [newFolderName, setNewFolderName] = useState("");
  const [folderCreating, setFolderCreating] = useState(false);
  const [previewSrc, setPreviewSrc] = useState("");
  const [previewStatus, setPreviewStatus] = useState("idle"); // loading|ready|error
  const [previewNote, setPreviewNote] = useState("");
  const [confirmDialog, setConfirmDialog] = useState(null);
  const [duplicateReport, setDuplicateReport] = useState(null);
  const [duplicateReportOpen, setDuplicateReportOpen] = useState(false);
  const [duplicateReportLoading, setDuplicateReportLoading] = useState(false);
  const [duplicateReportError, setDuplicateReportError] = useState("");
  const [duplicateBusyKey, setDuplicateBusyKey] = useState("");
  const duplicateReportGalleryRef = useRef(null);
  const duplicatePollCountRef = useRef(0);
  const previewQueueRef = useRef([]);
  const wmEditingIdRef = useRef(null);
  const [bulkBusy, setBulkBusy] = useState(false);
  const [folderDelete, setFolderDelete] = useState(null); // {name, confirm, busy, error}
  const [menuItem, setMenuItem] = useState(null); // tile settings sheet
  const galleryCancelRef = useRef(false);
  const galleryXhrRef = useRef(new Set());
  // Delete means delete: ids deleted in this session can never be
  // re-added by a poll/refresh/upload-complete landing afterwards.
  const deletedMediaIdsRef = useRef(new Set());
  const deletedLocalUploadsRef = useRef(new Set());
  const serverMediaByLocalRef = useRef(new Map());
  const xhrByMediaRef = useRef(new Map());
  const pollInFlightRef = useRef(false);
  // Grid paging: render 60 tiles at a time (thousands of DOM tiles
  // jank scrolling/uploading); counts/selection/viewer use full list.
  const [gridShown, setGridShown] = useState(60);
  // Standalone galleries: own list + own selection.
  const [galleries, setGalleries] = useState([]);
  const [selectedGalleryId, setSelectedGalleryId] = useState(null);
  const [newGalleryName, setNewGalleryName] = useState("");
  const [gallerySearch, setGallerySearch] = useState("");
  const [mediaSearch, setMediaSearch] = useState("");
  const [shareOpen, setShareOpen] = useState(false);
  // Control room lives in a right side panel (full-screen sheet on
  // mobile), not in the main scroll — photos/albums stay clean.
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [logoOpen, setLogoOpen] = useState(false);
  const [logoSettings, setLogoSettings] = useState(null);
  const [settingsOpenCount, setSettingsOpenCount] = useState(0);
  const [addAlbumMenuOpen, setAddAlbumMenuOpen] = useState(false);
  const settingsTriggerRef = useRef(null);
  const settingsPanelRef = useRef(null);
  const settingsCloseRef = useRef(null);
  const [onlineBusy, setOnlineBusy] = useState(false);
  // ve.ai circled features (24 Dec): galleries sort/view, detail tabs,
  // Edit menu, album menu, dialogs, toast.
  const [gallerySort, setGallerySort] = useState("updated");
  const [gallerySortDir, setGallerySortDir] = useState("desc");
  const [galleriesView, setGalleriesView] = useState("grid"); // list | grid
  const [detailTab, setDetailTab] = useState("albums"); // albums | videos | insights
  const [editMenuOpen, setEditMenuOpen] = useState(false);
  const [albumMenuOpen, setAlbumMenuOpen] = useState(false);
  const [albumLogoOpen, setAlbumLogoOpen] = useState(false);
  const [logoToggleBusyId, setLogoToggleBusyId] = useState(null);
  const [albumShare, setAlbumShare] = useState(null); // album name
  const [adminToast, setAdminToast] = useState("");
  const [editDialog, setEditDialog] = useState(null); // rename|date|expiry|cover|style
  const [albumDialog, setAlbumDialog] = useState(null); // rename|cover|lightroom
  const [dialogValue, setDialogValue] = useState("");
  const [dialogBusy, setDialogBusy] = useState(false);
  const [dialogError, setDialogError] = useState("");
  const [insightsVisitors, setInsightsVisitors] = useState([]);
  const toastTimerRef = useRef(null);
  const showAdminToast = (msg) => {
    setAdminToast(msg);
    if (toastTimerRef.current) clearTimeout(toastTimerRef.current);
    toastTimerRef.current = setTimeout(() => setAdminToast(""), 3200);
  };
  useEffect(() => {
    try {
      const sort = localStorage.getItem("dknott:galleries-sort");
      const dir = localStorage.getItem("dknott:galleries-sort-dir");
      const view = localStorage.getItem("dknott:galleries-view");
      if (GALLERY_SORTS.some(([k]) => k === sort)) setGallerySort(sort);
      if (dir === "asc" || dir === "desc") setGallerySortDir(dir);
      if (view === "list" || view === "grid") setGalleriesView(view);
    } catch { /* private mode */ }
  }, []);
  const pickGallerySort = (key) => {
    const dir = key === gallerySort
      ? (gallerySortDir === "desc" ? "asc" : "desc")
      : (key === "name" ? "asc" : "desc");
    setGallerySort(key); setGallerySortDir(dir);
    try {
      localStorage.setItem("dknott:galleries-sort", key);
      localStorage.setItem("dknott:galleries-sort-dir", dir);
    } catch {}
  };
  const pickGalleriesView = (view) => {
    setGalleriesView(view);
    try { localStorage.setItem("dknott:galleries-view", view); } catch {}
  };
  const toggleGalleryOnline = async () => { if (!selectedGallery || onlineBusy || selectedGallery.access === "view") return; const v = selectedGallery.is_online === false; if (demoAdmin) { setGalleries((gs)=>gs.map((g)=>g.id===selectedGallery.id?{...g,is_online:v,is_live:v}:g)); return; } setOnlineBusy(true); try { const d = await updateGallerySettings(selectedGallery.id,{is_online:v}); if(d.gallery) setGalleries((gs)=>gs.map((g)=>g.id===d.gallery.id?{...g,...d.gallery}:g)); } catch(e){ setError(e.message); } finally { setOnlineBusy(false); } };
  const openGallerySettings = (trigger) => {
    if (!selectedGallery) {
      setTab("gallery");
      setError("Select a gallery first — then Gallery settings opens its PINs, downloads and team access.");
      setTimeout(() => document.getElementById("your-galleries")?.scrollIntoView({ behavior: "smooth" }), 60);
      return;
    }
    if (trigger) settingsTriggerRef.current = trigger;
    setError(""); setTab("gallery"); setSettingsOpenCount((n) => n + 1); setSettingsOpen(true);
  };
  const closeGallerySettings = () => { setSettingsOpen(false); document.body.style.overflow = ""; };
  // Drawer behaviour: lock page scroll, focus the close button,
  // Escape closes, Tab stays inside, focus returns to the trigger.
  useEffect(() => {
    if (!settingsOpen) return undefined;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    requestAnimationFrame(() => settingsCloseRef.current?.focus({ preventScroll: true }));
    const onKey = (e) => {
      if (e.key === "Escape") { e.preventDefault(); closeGallerySettings(); return; }
      if (e.key !== "Tab" || !settingsPanelRef.current) return;
      const focusables = settingsPanelRef.current.querySelectorAll(
        'button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), a[href], [tabindex]:not([tabindex="-1"])'
      );
      if (!focusables.length) return;
      const first = focusables[0];
      const last = focusables[focusables.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    };
    document.addEventListener("keydown", onKey);
    return () => {
      document.body.style.overflow = prevOverflow;
      document.removeEventListener("keydown", onKey);
      document.body.style.overflow = "";
      settingsTriggerRef.current?.focus?.({ preventScroll: true });
    };
  }, [settingsOpen]);
  const [logoOverride, setLogoOverride] = useState("");
  useEffect(() => {
    if (demoAdmin) return;
    getLogoSettings().then((d) => setLogoSettings(d.settings)).catch(() => {});
  }, [demoAdmin, logoOpen]);
  const [galleryCreating, setGalleryCreating] = useState(false);

  // ---- auth guard ----
  useEffect(() => {
    if (!router.isReady) return;
    // Old combined-studio links (?tab=events) now go to the separate
    // Dknott Events studio, keeping the demo flag if present.
    if (router.query.tab === "events") {
      router.replace(
        router.query.demo === "1" ? "/events-admin?demo=1" : "/events-admin"
      );
      return;
    }
    // Demo preview (?demo=1): sample Moments studio with no login,
    // for local screenshots. Nothing is sent anywhere.
    if (router.query.demo === "1") {
      setDemoAdmin(true);
      setError("");
      setMe({ name: "Dknott", email: "demo preview", role: "admin", product: "moments" });
      const demoMedia = Array.from({ length: 36 }, (_, i) => ({
        id: `demo-media-${i + 1}`,
        filename: `demo-photo-${i + 1}.jpg`,
        media_type: i % 5 === 4 ? "video" : "photo",
        size_bytes: (i + 1) * 734003,
        created_at: new Date(Date.UTC(2026, 11, 1 + i)).toISOString(),
        folder: ["Pre-Wedding","Haldi","Wedding","Reception"][i % 4],
        status: i===34?"failed":i===35?"processing":"ready", media_type: i===33?"video":"photo", filename: i===34?"DKN_FAILED_034.jpg":i===35?"DKN_PROCESSING_035.jpg":`DKN_${1000+i}.jpg`, processing_error: i===34?"Preview failed — original kept.":null, width: 700, height: [900,520,700,460][i % 4],
        display_url: `https://res.cloudinary.com/ddcwf9ji/image/upload/w_700,${["h_900","h_520","h_700","h_460"][i % 4]},c_fill,g_auto,q_auto,f_auto/${["v1788939947/DSC_5088.jpg","v1788939889/DKN_6119.jpg","v1788939963/DKN_2843.jpg","v1788940079/DKN_6907.jpg"][i % 4]}`,
        url: `https://res.cloudinary.com/ddcwf9ji/image/upload/w_1200,q_auto,f_auto/${["v1788939947/DSC_5088.jpg","v1788939889/DKN_6119.jpg","v1788939963/DKN_2843.jpg","v1788940079/DKN_6907.jpg"][i % 4]}`,
        clean_url: `https://res.cloudinary.com/ddcwf9ji/image/upload/w_1200,q_auto,f_auto/${["v1788939947/DSC_5088.jpg","v1788939889/DKN_6119.jpg","v1788939963/DKN_2843.jpg","v1788940079/DKN_6907.jpg"][i % 4]}`,
        logo_override: i % 11 === 3 ? "none" : "", wm_apply: i % 11 !== 3, wm_size: i % 3 === 0 ? 12 : 9, wm_position: i % 2 ? "right" : "left", wm_opacity: 0.85,
        edit: i === 2 ? { crop: { x: 0.12, y: 0.08, w: 0.76, h: 0.84 } } : {},
      }));
      const demoCover = (id) => `https://res.cloudinary.com/ddcwf9ji/image/upload/w_700,h_460,c_fill,g_auto,q_auto,f_auto/${id}`;
      setGalleries([
        { id: "demo-gallery-3", name: "Ashruth & Ramya", slug: "ashruth-ramya", media_count: 40, albums_count: 1, images_count: 39, videos_count: 1, has_passcode: true, pin_display: "1234", gallery_date: "2026-12-22", created_at: "2026-12-15T10:00:00Z", updated_at: "2026-12-15T10:00:00Z", is_online: true, is_live: true, gallery_url: "/couple-gallery?gallery=ashruth-ramya", folders: ["Wedding"], cover_url: demoCover("v1788939889/DKN_6119.jpg") },
        { id: "demo-gallery", theme: (typeof router.query.theme === "string" ? router.query.theme : "wine-rose"), name: "Ananya & Rohan", slug: "ananya-rohan", media_count: 16, albums_count: 4, images_count: 16, videos_count: 0, has_passcode: true, pin_display: "4021", guest_pin_display: "2468", gallery_date: "2026-12-20", created_at: "2026-11-24T10:00:00Z", updated_at: "2026-12-23T10:00:00Z", is_online: true, is_live: true, gallery_url: "/couple-gallery?gallery=ananya-rohan", insights: { views: 128, pin_opens: 46, downloads: 32, visitors: 18 }, cover_media_id: "demo-media-1", cover_crop: { zoom: 1.35, pan_x: -0.25, pan_y: 0 }, folders: ["Pre-Wedding","Haldi","Wedding","Reception"], album_meta: { Haldi: { locked: true, cover_media_id: null } }, cover_url: demoCover("v1788939947/DSC_5088.jpg") },
        { id: "demo-gallery-2", name: "Kavya & Goutham", slug: "kavya-goutham", media_count: 42, albums_count: 2, images_count: 40, videos_count: 2, has_passcode: true, pin_display: "1357", gallery_date: "2026-12-14", created_at: "2026-08-24T10:00:00Z", updated_at: "2026-08-24T10:00:00Z", is_online: false, is_live: false, gallery_url: "/couple-gallery?gallery=kavya-goutham", folders: ["Wedding","Reception"], cover_url: demoCover("v1788939963/DKN_2843.jpg") },
        { id: "demo-gallery-4", name: "Sravya & Shankar With A Very Long Gallery Name For Wrapping", slug: "sravya-shankar", media_count: 0, albums_count: 0, images_count: 0, videos_count: 0, has_passcode: false, gallery_date: "2026-12-01", created_at: "2026-12-01T10:00:00Z", updated_at: "2026-12-01T10:00:00Z", is_online: true, is_live: true, gallery_url: "/couple-gallery?gallery=sravya-shankar", folders: [], cover_url: null },
        { id: "demo-gallery-5", name: "Priya & Sanjeev", slug: "priya-sanjeev", media_count: 512, albums_count: 8, images_count: 500, videos_count: 12, has_passcode: true, pin_display: "9876", gallery_date: "2025-12-24", created_at: "2025-12-24T10:00:00Z", updated_at: "2025-12-24T10:00:00Z", is_online: true, is_live: false, expiry_date: "2026-01-01", gallery_url: "/couple-gallery?gallery=priya-sanjeev", folders: ["Wedding"], cover_url: demoCover("v1788940079/DKN_6907.jpg") },
      ]);
      setGalleries((prev)=>[...prev,...Array.from({length:16},(_,i)=>({id:`demo-extra-${i}`,name:["Reshma | Prakash","Pooja | Sai Charan","Mahesh | Mounika","Sravya | Akhil","Bharat | Gayathri","Anusha | Nikhil","Yashwanth | Sujin","Sathwika | Kavya","Priya | Sandeep","Keerthana | Charan","Shivani | Durga","Harshini | Kiran","Kavya | Dinesh","Likhitha | Chaitanya","Mounika | Sai","Vineela | Sravan"][i],slug:`demo-extra-${i}`,media_count:120+i*37,albums_count:2+(i%6),images_count:118+i*37,videos_count:i%3,has_passcode:i%4!==0,pin_display:i%4!==0?String(1000+i):null,created_at:"2026-12-10T10:00:00Z",updated_at:"2026-12-20T10:00:00Z",is_online:i%5!==0,is_live:i%5!==0,folders:["Wedding"],cover_url:i%6===5?null:demoCover(["v1788939947/DSC_5088.jpg","v1788939889/DKN_6119.jpg","v1788939963/DKN_2843.jpg","v1788940079/DKN_6907.jpg"][i%4])}))]);
      if(router.query.view==="list"||router.query.view==="grid") setGalleriesView(router.query.view);
      if(router.query.share==="1") setTimeout(()=>setShareOpen(true),500);
      if(router.query.viewer==="1") setTimeout(()=>setViewerIndex(4),600);
      if(router.query.focus==="detail") setTimeout(()=>document.getElementById("gallery-photos")?.scrollIntoView(),700);
      if(router.query.rearrange==="1") setTimeout(()=>{setRearrangeIds(demoMedia.map(m=>m.id));setRearrangeMode(true);},600);
      const demoDetailIntent = ["share","viewer","focus","rearrange","settings","wm","albumlogo"].some((k) => router.query[k]) || router.query.gallery;
      setSelectedGalleryId(demoDetailIntent ? "demo-gallery" : null);
      if (router.query.settings === "1") setSettingsOpen(true);
      setGalleryMedia(demoMedia);
      if (router.query.large === "1") {
        // 1,749-photo gallery (live scale case): album counts and
        // ready/processing split match the reported screenshot.
        const albums = [["ENGAGEMENT",316],["ALANKRITA RESORT",107],["HALDI",379],["MEHENDI",89],["SANGEET",262],["WEDDING",590],["GENERAL",6]];
        const largeMedia = [];
        let n = 0;
        for (const [folder, count] of albums) {
          for (let i = 0; i < count; i += 1) {
            n += 1;
            const base = demoMedia[n % demoMedia.length];
            largeMedia.push({ ...base, id: `demo-large-${n}`,
              filename: `DKN_${1000 + n}.jpg`, folder,
              status: n > 1721 ? "processing" : "ready",
              media_type: "photo", processing_error: null });
          }
        }
        setGalleries((prev) => prev.map((g) => g.id === "demo-gallery" ? {
          ...g, name: "PAVAN I MEGHANA", media_count: 1749,
          images_count: 1749, videos_count: 0, albums_count: 7,
          folders: albums.map(([f]) => f),
          counts: { total: 1749, photos: 1749, videos: 0, ready: 1721,
            processing: 28, failed: 0, deliverable: 1721,
            non_deliverable: 28,
            folders: Object.fromEntries(albums),
            folders_deliverable: Object.fromEntries(albums) },
        } : g));
        setSelectedGalleryId("demo-gallery");
        setGalleryMedia(largeMedia);
        setTimeout(() => document.getElementById("gallery-photos")?.scrollIntoView(), 700);
      }
      setAuthChecked(true);
      if (router.query.albumlogo === "1") setTimeout(() => { setGalleryFolderFilter("Wedding"); setAlbumLogoOpen(true); }, 500);
      if (router.query.wm === "1") {
        setTimeout(() => { setEditParams({ ...DEFAULT_EDIT, crop: { x: 0.12, y: 0.08, w: 0.76, h: 0.84 } }); setWmEditingId("demo-media-3"); }, 400);
      }
      return;
    }
    // Guarded by the Moments session only — an Events login does not
    // open the gallery studio, and vice versa.
    const t = getToken("moments");
    if (!t) {
      router.replace("/login");
      return;
    }
    fetchMe("moments")
      .then((data) => {
        const user = data.user;
        if (user.product && user.product !== "moments") {
          clearAuth("moments");
          router.replace("/login");
          return;
        }
        if (user.role !== "admin") {
          setNotAdmin(true);
        } else {
          setMe(user);
        }
        setAuthChecked(true);
      })
      .catch(() => {
        clearAuth("moments");
        router.replace("/login");
      });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [router.isReady]);

  const selectedGallery =
    galleries.find((g) => g.id === selectedGalleryId) || null;
  // View-only collaborators can preview/share; every edit control is
  // hidden or disabled for them (backend also rejects writes).
  const canEditGallery = selectedGallery?.access !== "view";
  const wsTheme = { id:`reference-${adminTheme}`, dark:adminTheme==="dark" };
  const wsVars = adminTheme === "dark" ? {
    backgroundColor:"#181818", color:"rgba(250,247,242,0.96)",
    "--ws-text":"rgba(250,247,242,0.96)", "--ws-muted":"rgba(250,247,242,0.62)",
    "--ws-line":"rgba(250,247,242,0.14)", "--ws-card":"#202020",
    "--ws-accent":"#D8A7B4", "--ws-on-accent":"#171214", "--ws-btn":"#FAF7F2",
    "--ws-soft":"rgba(250,247,242,0.09)", "--ws-ground":"#181818",
    "--ws-soft2":"rgba(250,247,242,0.055)",
  } : {
    backgroundColor:"#FAF7F2", color:"#21181C",
    "--ws-text":"#21181C", "--ws-muted":"rgba(33,24,28,0.66)",
    "--ws-line":"rgba(82,19,36,0.16)", "--ws-card":"#FFFFFF",
    "--ws-accent":"#7A1E38", "--ws-on-accent":"#FAF7F2", "--ws-btn":"#521324",
    "--ws-soft":"rgba(82,19,36,0.07)", "--ws-ground":"#FAF7F2",
    "--ws-soft2":"rgba(82,19,36,0.045)",
  };
  // Gallery folders: chosen at upload time, used to organise the grid.
  const GALLERY_FOLDERS = [
    "General",
    "Pre-Wedding",
    "Engagement",
    "Haldi",
    "Mehndi",
    "Sangeet",
    "Wedding",
    "Reception",
    "Wedding Videos",
    "Custom…",
  ];
  const galleryFoldersPresent = [
    ...new Set([
      ...(selectedGallery?.folders || []),
      ...galleryMedia.map((m) => m.folder || "General"),
    ]),
  ];
  const activeFolderFilter =
    galleryFolderFilter === "All" ||
    galleryFoldersPresent.includes(galleryFolderFilter)
      ? galleryFolderFilter
      : "All";
  // Uploads go into the album currently open (All -> General/unfiled).
  const effectiveGalleryFolder = () =>
    activeFolderFilter === "All" || activeFolderFilter === "General"
      ? ""
      : activeFolderFilter;
  const uploadAlbumLabel =
    activeFolderFilter === "All" ? "General (unfiled)" : activeFolderFilter;
  const gallerySearchActive = gallerySearch.trim().length > 0;
  // Admin primary counts: server TOTAL rows + local optimistic
  // tiles not yet registered. Deliverable/ready is breakdown only.
  const localMedia = galleryMedia.filter((m) => m.local_preview);
  const serverCounts = galleryAdminCounts(selectedGallery);
  const hasServerCounts = !!selectedGallery?.counts;
  const selectedCounts = hasServerCounts ? {
    ...serverCounts,
    total: serverCounts.total + localMedia.length,
    images: serverCounts.images +
      localMedia.filter((m) => m.media_type !== "video").length,
    videos: serverCounts.videos +
      localMedia.filter((m) => m.media_type === "video").length,
    processing: serverCounts.processing + localMedia.length,
    nonDeliverable: serverCounts.nonDeliverable + localMedia.length,
    label: (serverCounts.nonDeliverable + localMedia.length) > 0
      ? `${serverCounts.deliverable} ready · ${serverCounts.nonDeliverable + localMedia.length} processing/failed`
      : "",
  } : {
    total: galleryMedia.length,
    images: galleryMedia.filter((m) => m.media_type !== "video").length,
    videos: galleryMedia.filter((m) => m.media_type === "video").length,
    deliverable: galleryMedia.filter((m) => m.status === "ready" ||
      (m.media_type === "video" && m.status === "uploaded")).length,
    processing: galleryMedia.filter((m) =>
      ["processing", "uploaded"].includes(m.status)).length,
    failed: galleryMedia.filter((m) => m.status === "failed").length,
    quarantined: galleryMedia.filter((m) => m.quarantined).length,
    nonDeliverable: 0, folders: {}, foldersDeliverable: {}, label: "",
  };
  if (!hasServerCounts) {
    selectedCounts.nonDeliverable = Math.max(
      0, selectedCounts.total - selectedCounts.deliverable);
    selectedCounts.label = selectedCounts.nonDeliverable > 0
      ? `${selectedCounts.deliverable} ready · ${selectedCounts.nonDeliverable} processing/failed`
      : "";
  }
  const albumCount = (album) => {
    const local = localMedia.filter(
      (m) => (m.folder || "General") === album).length;
    if (hasServerCounts && serverCounts.folders &&
        Object.prototype.hasOwnProperty.call(serverCounts.folders, album)) {
      return Number(serverCounts.folders[album] || 0) + local;
    }
    return galleryMedia.filter(
      (m) => (m.folder || "General") === album).length;
  };
  const liveGalleries = galleries.filter((g) => g.status !== "deleting");
  const filteredGalleries = liveGalleries.filter((g) =>
    matchesQuery(gallerySearch, g.name, g.slug, g.pin_display,
      g.guest_pin_display));
  const sortedGalleries = [...filteredGalleries].sort((a, b) => {
    const dir = gallerySortDir === "asc" ? 1 : -1;
    const num = (g, k) => Number(g[k] || 0);
    let cmp = 0;
    if (gallerySort === "name") cmp = String(a.name || "").localeCompare(String(b.name || ""));
    else if (gallerySort === "albums") cmp = (a.albums_count ?? a.folders?.length ?? 0) - (b.albums_count ?? b.folders?.length ?? 0);
    else if (gallerySort === "images") cmp = num(a, "images_count") - num(b, "images_count") || num(a, "media_count") - num(b, "media_count");
    else if (gallerySort === "created") cmp = String(a.created_at || "").localeCompare(String(b.created_at || ""));
    else cmp = String(a.updated_at || a.created_at || "").localeCompare(String(b.updated_at || b.created_at || ""));
    return cmp * dir || String(a.name || "").localeCompare(String(b.name || ""));
  });
  const folderFilteredMedia = useMemo(
    () =>
      activeFolderFilter === "All"
        ? galleryMedia
        : galleryMedia.filter(
            (m) => (m.folder || "General") === activeFolderFilter
          ),
    [galleryMedia, activeFolderFilter]
  );
  // Media search matches photo filename or its folder name.
  const reuploadEntryKey = (e) =>
    `${selectedGalleryId || ""}\u0000${e.filename || ""}\u0000${e.folder || ""}`;
  // Backend reupload_files is the visible notice (permanent failed
  // rows + legacy entries, minus dismissed). Do not re-add failed
  // rows here or a dismissed banner would immediately return.
  const failedMedia = reuploadFiles
    .filter((e) => activeFolderFilter === "All" || !e.folder || e.folder === activeFolderFilter)
    .map((e) => ({ filename: e.filename, folder: e.folder || "" }))
    .filter((e) => !dismissedReuploadKeys.has(reuploadEntryKey(e)))
    .filter((e,i,a)=>a.findIndex(x=>reuploadEntryKey(x)===reuploadEntryKey(e))===i);
  // Failed rows are visible admin tiles (Retry/Delete), never
  // phantom count-only rows hidden from the grid.
  const visibleGalleryMedia = useMemo(() => folderFilteredMedia.filter((m) =>
    (detailTab !== "videos" || m.media_type === "video") &&
    matchesQuery(mediaSearch, m.filename, m.folder || "General"))
    .slice().sort((a, b) => {
      const name = String(a.filename || "").localeCompare(String(b.filename || ""), undefined, { numeric: true, sensitivity: "base" });
      const size = (Number(a.size_bytes) || 0) - (Number(b.size_bytes) || 0);
      const date = String(a.created_at || "").localeCompare(String(b.created_at || ""));
      const typeRank = (m, first) => (m.media_type || "photo") === first ? 0 : 1;
      switch (mediaSort) {
        case "name-asc": return name;
        case "name-desc": return -name;
        case "size-asc": return size || name;
        case "size-desc": return -size || name;
        case "date-desc": return -date || name;
        case "date-asc": return date || name;
        case "type-photo": return typeRank(a, "photo") - typeRank(b, "photo") || name;
        case "type-video": return typeRank(a, "video") - typeRank(b, "video") || name;
        default: return 0;
      }
    }), [folderFilteredMedia, detailTab, mediaSearch, mediaSort]);
  const searchedFolders = galleryFoldersPresent.filter((f) =>
    matchesQuery(mediaSearch, f));
  const viewerItem =
    viewerIndex != null ? visibleGalleryMedia[viewerIndex] : null;
  const pagedGalleryMedia = visibleGalleryMedia.slice(0, gridShown);
  useEffect(() => { setGridShown(60); },
    [selectedGalleryId, activeFolderFilter, mediaSearch]);
  useEffect(() => { if (viewerIndex != null) preloadViewerNeighbours(visibleGalleryMedia, viewerIndex); }, [viewerIndex, visibleGalleryMedia]);
  useEffect(() => { setViewerMenuOpen(false); }, [viewerIndex]);
  useEffect(() => {
    if (viewerIndex == null) return;
    const onKey = (e) => {
      if (e.key === "Escape") setViewerIndex(null);
      if (e.key === "ArrowRight")
        setViewerIndex((i) =>
          Math.min(visibleGalleryMedia.length - 1, (i ?? 0) + 1)
        );
      if (e.key === "ArrowLeft")
        setViewerIndex((i) => Math.max(0, (i ?? 0) - 1));
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [viewerIndex, visibleGalleryMedia.length]);

  useEffect(() => {
    const onKey = (e) => {
      if (e.key !== "Escape") return;
      setEditMenuOpen(false); setAlbumMenuOpen(false);
      setEditDialog(null); setAlbumDialog(null);
    };
    const onDown = (e) => {
      if (!e.target.closest('[role="menu"]') &&
          !e.target.closest('[aria-haspopup="menu"]')) {
        setEditMenuOpen(false); setAlbumMenuOpen(false);
      }
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("mousedown", onDown);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("mousedown", onDown);
    };
  }, []);

  const requestCloseEditorRef = useRef(null);
  useEffect(() => {
    if (!wmEditingId) return;
    const onKey = (e) => { if (e.key === "Escape") requestCloseEditorRef.current?.(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [wmEditingId]);

  // ---- couple's galleries ----
  const loadGalleries = async () => {
    if (demoAdmin || router.query.demo === "1" || isDemoMode()) return [];
    try {
      const data = await listGalleries();
      const list = data.galleries || [];
      setGalleries(list);
      // Refresh mid-purge: restore progress banners.
      const jobs = [];
      for (const g of list) {
        if (g.status === "deleting") jobs.push({
          key: `gallery:${g.id}`, galleryId: g.id, label: g.name,
          total: g.delete_total || 0, done: g.delete_done || 0, percent: 0 });
        for (const f of g.deleting_folders || []) jobs.push({
          key: `folder:${g.id}:${f.folder}`, galleryId: g.id,
          folder: f.folder, label: f.folder,
          total: f.total || 0, done: 0, percent: 0 });
      }
      if (jobs.length) setDeleteJobs(jobs);
      const live = list.filter((g) => g.status !== "deleting");
      // List-first: plain /admin shows galleries only. A gallery opens
      // on click, or via explicit deep link (?gallery=<id|slug>).
      const deep = typeof window !== "undefined"
        ? new URLSearchParams(window.location.search).get("gallery") : null;
      const deepGallery = deep
        ? live.find((g) => g.id === deep || g.slug === deep) : null;
      setSelectedGalleryId((prev) =>
        prev && live.some((g) => g.id === prev) ? prev
          : deepGallery ? deepGallery.id : null
      );
      return list;
    } catch (err) {
      setError(err.message);
      return [];
    }
  };

  useEffect(() => {
    if (error) showAdminToast(error);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [error]);

  useEffect(() => {
    if (tab === "gallery") loadGalleries();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab]);

  // preserveUrls (poll/full-sync only): unchanged ready items keep
  // their existing presigned URLs so tiles do not reload.
  // Non-poll refreshes (10-min expiry, preview-error) replace URLs.
  //
  // Progressive load: page one renders as soon as it lands and the
  // remaining pages append in the background. A 1,749-photo gallery
  // previously blocked on 9 sequential page requests before ANY
  // tile showed (skeleton-forever, nothing opening, 1 Jan 2027).
  const applyGalleryMediaData = (galleryId, data, preserveUrls) => {
    mediaFetchedAtRef.current = Date.now();
    if (Array.isArray(data.reupload_files) || data.gallery?.reupload_files) {
      setReuploadFiles(data.reupload_files || data.gallery?.reupload_files || []);
    }
    if (clearBrokenOnRefreshRef.current) { clearBrokenOnRefreshRef.current = false; setBrokenPreviewIds(new Set()); }
    setGalleryMedia((prev) => {
      let server = data.media || [];
      if (preserveUrls) {
        const prevById = new Map(
          prev.filter((m) => !m.local_preview).map((m) => [m.id, m]));
        server = server.map((m) => {
          const old = prevById.get(m.id);
          if (!old || old.status !== "ready" || m.status !== "ready") return m;
          if (old.filename === m.filename && old.folder === m.folder &&
              old.width === m.width &&
              old.height === m.height && old.size_bytes === m.size_bytes) return old;
          const merged = { ...m };
          for (const k of ["thumb_url", "display_url", "url",
                           "download_url", "clean_url", "preview_url"]) {
            if (old[k]) merged[k] = old[k];
          }
          return merged;
        });
      }
      server = server.filter(
        (m) => !deletedMediaIdsRef.current.has(m.id));
      const locals = prev.filter((m) => m.local_preview &&
        !deletedMediaIdsRef.current.has(m.id));
      const next = locals.length ? [...locals, ...server] : server;
      if (next.length === prev.length && next.every((m, i) => m === prev[i])) return prev;
      return next;
    });
    setGalleries((prev) =>
      prev.map((g) =>
        g.id === galleryId
          ? applyGalleryCounts({
              ...g,
              has_passcode: data.has_passcode ?? g.has_passcode,
              gallery_url: data.gallery_url ?? g.gallery_url,
              cover_media_id: data.cover_media_id ?? g.cover_media_id,
            }, data)
          : g
      )
    );
  };

  const refreshGallery = async (galleryId, silent = false, preserveUrls = false) => {
    if (demoAdmin || router.query.demo === "1") return;
    const req = ++galleryRequestRef.current;
    if (!silent) {
      setGalleryLoading(true);
      setMediaLoadError("");
      setMediaLoadProgress(null);
    }
    mediaFullyLoadedRef.current = false;
    try {
      const data = await listGalleryMedia(galleryId, {
        onPage: (pageData) => {
          if (req !== galleryRequestRef.current) return;
          applyGalleryMediaData(galleryId, pageData, preserveUrls);
          // First page on screen: skeleton ends here, remaining
          // pages keep appending behind the progress note.
          setGalleryLoading(false);
          setMediaLoadProgress({
            loaded: pageData.media.length,
            total: pageData.pagination?.total ?? pageData.media.length,
            complete: !!pageData.complete,
          });
          if (pageData.complete) mediaFullyLoadedRef.current = true;
        },
      });
      if (req !== galleryRequestRef.current) return;
      mediaFullyLoadedRef.current = true;
      setMediaLoadProgress(null);
      setMediaLoadError("");
      // Final accumulated shape (onPage already applied it; this
      // covers the zero-page/empty-gallery path).
      if (!(data.media || []).length) {
        applyGalleryMediaData(galleryId, data, preserveUrls);
      }
    } catch (err) {
      if (req !== galleryRequestRef.current) return;
      // Partial load: keep loaded tiles, show Retry banner. Only a
      // load with nothing on screen also toasts via setError.
      if (err.partialMedia?.length && err.partialData) {
        applyGalleryMediaData(
          galleryId,
          { ...err.partialData, media: err.partialMedia },
          preserveUrls);
      }
      setMediaLoadProgress(null);
      if (!silent) {
        // One surface only: this banner. setError here also fired
        // the sticky error banner + toast with the same text
        // (duplicate toasts, live 1 Jan 2027 screenshot).
        setMediaLoadError(
          `Photos stopped loading (${err.message}). ` +
          "Loaded photos stay usable — tap Retry to continue.");
      }
    } finally {
      if (req === galleryRequestRef.current) setGalleryLoading(false);
    }
  };

  // Album priority fetch: opening an album before the background
  // pages finish fetches THAT album server-side first, so its
  // tiles open immediately instead of waiting for All pages.
  useEffect(() => {
    const folder = activeFolderFilter;
    if (!selectedGalleryId || demoAdmin || folder === "All") return;
    if (mediaFullyLoadedRef.current) return;
    if (mediaLoadError) return; // main load failed: Retry first, no parallel storm
    const key = `${selectedGalleryId}|${folder}`;
    if (folderPriorityRef.current === key) return;
    folderPriorityRef.current = key;
    const galleryId = selectedGalleryId;
    listGalleryMedia(galleryId, {
      folder,
      onPage: (pageData) => {
        if (galleryId !== selectedGalleryId) return;
        const incoming = (pageData.pageMedia || []).filter(
          (m) => !deletedMediaIdsRef.current.has(m.id));
        if (!incoming.length) return;
        setGalleryMedia((prev) => {
          const known = new Set(prev.map((m) => m.id));
          const fresh = incoming.filter((m) => !known.has(m.id));
          return fresh.length ? [...prev, ...fresh] : prev;
        });
      },
    }).catch((err) => {
      if (galleryId === selectedGalleryId && !mediaFullyLoadedRef.current) {
        setMediaLoadError(
          `Album photos stopped loading (${err.message}). Tap Retry.`);
      }
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedGalleryId, activeFolderFilter, demoAdmin, mediaLoadError]);

  // Poll while derivatives processing so tiles flip to ready live.
  // Page-one merge + gallery-wide counts only (full sync every
  // ~30 s and once processing reaches zero): re-fetching all pages
  // of a big gallery every 2.5 s saturated the backend and the
  // list itself started failing. Paused during upload.
  const hasProcessingMedia = galleryMedia.some(
    (m) => !m.local_preview && (m.status === "processing" || m.status === "uploaded"));
  useEffect(() => {
    if (!selectedGalleryId || galleryUploading) return;
    if (!hasProcessingMedia) return;
    const galleryId = selectedGalleryId;
    const t = setInterval(async () => {
      if (pollInFlightRef.current) return;
      pollInFlightRef.current = true;
      pollTickRef.current += 1;
      try {
        if (pollTickRef.current % 12 === 0) {
          await refreshGallery(galleryId, true, true);
          return;
        }
        const data = await listGalleryMediaPage(galleryId);
        if (galleryId !== selectedGalleryId) return;
        mediaFetchedAtRef.current = Date.now();
        if (Array.isArray(data.reupload_files)) {
          setReuploadFiles(data.reupload_files);
        }
        setGalleryMedia((prev) => {
          const byId = new Map(prev.map((m) => [m.id, m]));
          let changed = false;
          const fresh = [];
          for (const m of data.media || []) {
            if (deletedMediaIdsRef.current.has(m.id)) continue;
            const old = byId.get(m.id);
            if (!old) { fresh.push(m); changed = true; continue; }
            if (old.status === "ready" && m.status === "ready" &&
                old.filename === m.filename && old.folder === m.folder) {
              continue; // unchanged ready tile: keep object + URLs
            }
            byId.set(m.id, m);
            changed = true;
          }
          if (!changed) return prev;
          const merged = prev.map((m) => byId.get(m.id) || m);
          return fresh.length ? [...fresh, ...merged] : merged;
        });
        setGalleries((prev) => prev.map((g) =>
          g.id === galleryId ? applyGalleryCounts(g, data) : g));
        if ((data.counts?.processing ?? 1) === 0) {
          // Everything finished: one full sync flips tiles that
          // were processing beyond page one.
          await refreshGallery(galleryId, true, true);
        }
      } catch {
        // Transient poll failure: next tick retries; loaded tiles
        // stay. No toast spam every 2.5 seconds.
      } finally {
        pollInFlightRef.current = false;
      }
    }, 2500);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedGalleryId, hasProcessingMedia, galleryUploading]);

  // Presigned preview URLs expire in 1h (clean_url 15m). A long-open
  // admin tab kept dead URLs; diffusion remounts on album switch then
  // re-requested them -> 403 -> "Preview missing" on almost every tile
  // (25 Dec 2026). Refresh silently every 10 min and on refocus.
  useEffect(() => {
    if (!selectedGalleryId || demoAdmin) return;
    const t = setInterval(() => refreshGallery(selectedGalleryId, true), 10 * 60 * 1000);
    const onVisible = () => {
      if (document.visibilityState === "visible" && Date.now() - mediaFetchedAtRef.current > 10 * 60 * 1000) {
        refreshGallery(selectedGalleryId, true);
      }
    };
    document.addEventListener("visibilitychange", onVisible);
    window.addEventListener("focus", onVisible);
    return () => { clearInterval(t); document.removeEventListener("visibilitychange", onVisible); window.removeEventListener("focus", onVisible); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedGalleryId]);

  // Image error: first try fresh presigned URLs (expiry is the usual
  // cause); only badge "Preview missing" if a fresh URL also fails.
  const handlePreviewError = (m) => {
    const now = Date.now();
    if (selectedGalleryId && !demoAdmin && now - mediaFetchedAtRef.current > 60 * 1000 && now - previewErrorRefreshRef.current > 60 * 1000) {
      previewErrorRefreshRef.current = now;
      clearBrokenOnRefreshRef.current = true;
      setBrokenPreviewIds(new Set());
      refreshGallery(selectedGalleryId, true);
      return;
    }
    setBrokenPreviewIds((prev) => new Set(prev).add(m.id));
  };

  // PINs are not persisted in the browser (audit 23 Dec 2026): the
  // in-memory savedPin above only covers the visit where the PIN was
  // set, and legacy "moments:pin:*" localStorage keys are purged by
  // lib/api.js whenever auth state is touched.

  useEffect(() => {
    // Cross-gallery stale state: nothing from the previous gallery may
    // act on, or show inside, the next one.
    const prev = prevGalleryIdRef.current;
    prevGalleryIdRef.current = selectedGalleryId;
    if (prev && prev !== selectedGalleryId) {
      galleryRequestRef.current += 1; // invalidate in-flight media loads
      setGalleryMedia([]); setReuploadFiles([]);
      setMediaLoadError(""); setMediaLoadProgress(null);
      mediaFullyLoadedRef.current = false;
      folderPriorityRef.current = "";
      pollTickRef.current = 0;
      if (!demoAdmin) setGalleryLoading(true);
    }
    setBulkFolder("");
    setDeleteGalleryConfirm(null);
    setSavedPin({ galleryId: null, pin: "" });
    setPasscodeNote("");
    setPasscodeInput("");
    setPinVisible(false);
    setCoverNote(""); setDpCropOpen(false);
    setRenameEditing(false);
    setRenameNote("");
    setWmEditingId(null);
    setWmNote("");
    setSelectedMedia([]);
    setSelectMode(false);
    setViewerIndex(null);
    setMenuItem(null);
    setInsightsVisitors([]);
    setDetailTab("albums");
    setShareOpen(false);
    setAlbumShare(null);
    setEditMenuOpen(false);
    setAlbumMenuOpen(false);
    setEditDialog(null);
    setAlbumDialog(null);
    setFolderDelete(null);
    setConfirmDialog(null);
    setGalleryFolderFilter("All");
    setMediaSearch("");
    setNewFolderName("");
    setBrokenPreviewIds(new Set());
    setGalleryNote("");
    setGalleryCopied(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedGalleryId]);

  // MUST stay below the cross-gallery reset effect above: effects run
  // in declaration order, and the reset invalidates in-flight media
  // loads. When this fetch ran first, switching galleries cancelled
  // its own request, cleared media, and left "Loading…" at 0 images
  // forever (25 Dec 2026). Reset first, then fetch the new gallery.
  useEffect(() => {
    if (tab === "gallery" && selectedGalleryId) refreshGallery(selectedGalleryId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab, selectedGalleryId]);


  const refreshDuplicateReport = async (galleryId = selectedGalleryId, quiet = false) => {
    if (!galleryId || demoAdmin || router.query.demo === "1" || !canEditGallery) {
      if (!canEditGallery) setDuplicateReport(null);
      return null;
    }
    duplicateReportGalleryRef.current = galleryId;
    if (!quiet) setDuplicateReportLoading(true);
    try {
      const data = await getGalleryDuplicates(galleryId, 20, 0);
      if (duplicateReportGalleryRef.current !== galleryId) return null;
      setDuplicateReport(data);
      setDuplicateReportError("");
      return data;
    } catch (err) {
      if (duplicateReportGalleryRef.current === galleryId && !quiet) {
        setDuplicateReportError(err.message || "Could not load duplicate report.");
      }
      return null;
    } finally {
      if (duplicateReportGalleryRef.current === galleryId) {
        setDuplicateReportLoading(false);
      }
    }
  };

  useEffect(() => {
    duplicatePollCountRef.current = 0;
    setDuplicateReport(null);
    setDuplicateReportOpen(false);
    setDuplicateReportError("");
    if (tab === "gallery" && selectedGalleryId && canEditGallery) {
      refreshDuplicateReport(selectedGalleryId, true);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab, selectedGalleryId, canEditGallery]);

  useEffect(() => {
    if (!selectedGalleryId || !duplicateReport || duplicateReport.complete) return undefined;
    if (duplicatePollCountRef.current >= 30) return undefined;
    const timer = setTimeout(() => {
      duplicatePollCountRef.current += 1;
      refreshDuplicateReport(selectedGalleryId, true);
    }, 3000);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedGalleryId, duplicateReport]);

  const handleKeepDuplicateGroup = async (group) => {
    if (!selectedGalleryId || duplicateBusyKey) return;
    setDuplicateBusyKey(`keep:${group.signature}`);
    setDuplicateReportError("");
    try {
      const data = await dismissGalleryDuplicateGroup(
        selectedGalleryId, group.signature);
      setDuplicateReport(data);
      showAdminToast("Kept both — this duplicate group will not show again unless another copy joins it.");
    } catch (err) {
      setDuplicateReportError(err.message || "Could not keep both.");
    } finally {
      setDuplicateBusyKey("");
    }
  };

  const handleDeleteDuplicateCopy = async (group, media) => {
    if (!selectedGalleryId || duplicateBusyKey) return;
    setDuplicateBusyKey(`delete:${media.id}`);
    setDuplicateReportError("");
    try {
      await deleteGalleryItemNow(media);
      const data = await getGalleryDuplicates(selectedGalleryId, 20, 0);
      setDuplicateReport(data);
      showAdminToast(`Deleted duplicate copy ${media.filename}.`);
    } catch (err) {
      setDuplicateReportError(err.message || "Could not delete that copy.");
    } finally {
      setDuplicateBusyKey("");
    }
  };

  const demoBlocked = (what) => {
    if (!demoAdmin) return false;
    showAdminToast(`Demo preview — ${what} is disabled and nothing was sent.`);
    return true;
  };

  const handleCreateGallery = async (e) => {
    e.preventDefault();
    if (demoBlocked("creating galleries")) return;
    if (!newGalleryName.trim() || galleryCreating) return;
    setGalleryCreating(true);
    setError("");
    try {
      const data = await createGallery(newGalleryName.trim());
      const g = data.gallery;
      setGalleries((prev) => [g, ...prev]);
      setSelectedGalleryId(g.id);
      setNewGalleryName("");
      setGalleryMedia([]);
      setPasscodeNote("");
    } catch (err) {
      setError(err.message);
    } finally {
      setGalleryCreating(false);
    }
  };

  const handleDeleteGallery = async () => {
    if (demoBlocked("deleting galleries")) { setDeleteGalleryConfirm(null); return; }
    if (!selectedGallery || deleteGalleryConfirm?.busy || !canEditGallery) return;
    if (deleteGalleryConfirm?.confirm !== selectedGallery.name) return;
    setDeleteGalleryConfirm((c) => ({ ...c, busy: true, error: "" }));
    setError("");
    const deletingGallery = selectedGallery;
    try {
      const d = await deleteGallery(deletingGallery.id, deleteGalleryConfirm.confirm);
      setSavedPin({ galleryId: null, pin: "" });
      // Instant remove: purge continues in the background.
      const rest = galleries.filter((g) => g.id !== deletingGallery.id);
      setGalleries(rest);
      setSelectedGalleryId(null);
      setGalleryMedia([]);
      setDeleteGalleryConfirm(null);
      if (d.deleted) {
        showAdminToast(`Deleted gallery "${deletingGallery.name}".`);
      } else {
        addDeleteJob({ key: `gallery:${deletingGallery.id}`,
          galleryId: deletingGallery.id, label: deletingGallery.name,
          total: d.total || 0, done: d.done || 0, percent: d.percent || 0 });
        showAdminToast(`Deleting gallery "${deletingGallery.name}" in the background…`);
      }
    } catch (err) {
      setDeleteGalleryConfirm((c) => ({ ...c, busy: false, error: err.message }));
      setError(err.message);
    }
  };

  const handleCreateFolder = async (nameRaw) => {
    const name = (nameRaw || "").trim();
    if (!selectedGalleryId || !name || folderCreating || !canEditGallery) return;
    if (name === "All" || name === "General") {
      setError(`"${name}" is a built-in album name — pick another name.`);
      return;
    }
    setFolderCreating(true); setError("");
    try {
      const data = demoAdmin
        ? { folders: [...new Set([...(selectedGallery?.folders || []), name])] }
        : await createGalleryFolder(selectedGalleryId, name);
      setGalleries((gs) => gs.map((g) => g.id === selectedGalleryId
        ? { ...g, folders: data.folders || g.folders } : g));
      setGalleryFolderFilter(name);
      setNewFolderName("");
      showAdminToast(`Album "${name}" created — tap Add Photos or drop files to upload into it.`);
    } catch (err) { setError(err.message); }
    finally { setFolderCreating(false); }
  };

  const handleSavePasscode = async (e) => {
    e.preventDefault();
    if (demoBlocked("changing the PIN")) return;
    if (!selectedGalleryId || !canEditGallery) return;
    const pin = passcodeInput.trim();
    if (!/^\d{4}$/.test(pin)) {
      setError("The PIN must be exactly 4 digits.");
      return;
    }
    setPasscodeSaving(true);
    setPasscodeNote("");
    setError("");
    try {
      const data = await setGalleryPasscode(selectedGalleryId, pin);
      setGalleries((prev) =>
        prev.map((g) =>
          g.id === selectedGalleryId
            ? { ...g, has_passcode: data.has_passcode, gallery_url: data.gallery_url }
            : g
        )
      );
      // Keep the just-saved PIN in memory for this visit's WhatsApp
      // message only — never written to browser storage.
      setSavedPin({
        galleryId: selectedGalleryId,
        pin: data.has_passcode ? pin : "",
      });
      if (data.gallery) setGalleries((gs) => gs.map((g) => g.id === selectedGalleryId ? { ...g, ...data.gallery } : g));
      setPasscodeInput("");
      setPasscodeNote(
        data.has_passcode
          ? "PIN saved — included in the WhatsApp message for this visit only (not stored on this browser)."
          : "PIN removed — the gallery stays locked until a new one is set."
      );
    } catch (err) {
      setError(err.message);
    } finally {
      setPasscodeSaving(false);
    }
  };

  const handleRemovePasscode = () => {
    if (!selectedGallery?.has_passcode || passcodeSaving) return;
    setConfirmDialog({
      title: "Remove the gallery PIN?",
      body: "The gallery stays locked and guests cannot open it until you set a new PIN. The couple is signed out immediately.",
      confirmLabel: "Remove PIN",
      onConfirm: async () => {
        if (demoBlocked("removing the PIN")) { setConfirmDialog(null); return; }
        setConfirmDialog((d) => d && { ...d, busy: true, error: "" });
        setPasscodeSaving(true);
        try {
          const data = await setGalleryPasscode(selectedGalleryId, "");
          setGalleries((prev) => prev.map((g) =>
            g.id === selectedGalleryId
              ? { ...g, has_passcode: data.has_passcode, pin_display: null, gallery_url: data.gallery_url }
              : g));
          if (data.gallery) setGalleries((gs) => gs.map((g) => g.id === selectedGalleryId ? { ...g, ...data.gallery } : g));
          setSavedPin({ galleryId: null, pin: "" });
          setPasscodeInput("");
          setPasscodeNote("PIN removed — the gallery stays locked until a new one is set.");
          setConfirmDialog(null);
        } catch (err) {
          setConfirmDialog((d) => d && { ...d, busy: false, error: err.message });
        } finally { setPasscodeSaving(false); }
      },
    });
  };

  // WhatsApp share message: gallery link + the PIN remembered for this
  // gallery on this browser (if any) + Dknott's Instagram and YouTube.
  // Share link (OG preview image) — direct gallery link shows no
  // picture on WhatsApp. Contact: gallery's own, else account default.
  const shareUrlFor = (gallery) =>
    gallery.share_url || galleryShareUrl(gallery.slug);
  const whatsappShareText = (gallery) => {
    const lines = [
      `Hi! Your private photo gallery is ready: ${shareUrlFor(gallery)}`,
    ];
    const pin =
      gallery.pin_display ||
      (savedPin.galleryId === gallery.id ? savedPin.pin : "");
    if (pin) lines.push("", `Gallery PIN: ${pin}`);
    const contact = gallery.contact_number || me?.default_contact_number || DEFAULT_CONTACT_NUMBER;
    if (contact) lines.push("", `Contact: ${contact}`);
    lines.push("", `Instagram: ${INSTAGRAM_URL}`, `YouTube: ${YOUTUBE_URL}`);
    return lines.join("\n");
  };
  const confirmWhatsAppShare = (gallery) => {
    if (!gallery) return;
    setConfirmDialog({
      title: "Open WhatsApp?",
      body: "WhatsApp will open in a new tab with this gallery link and PIN in the message. Nothing is sent until you press Send in WhatsApp.",
      confirmLabel: "Open WhatsApp",
      danger: false,
      onConfirm: () => {
        setConfirmDialog(null);
        window.open(`https://wa.me/?text=${encodeURIComponent(whatsappShareText(gallery))}`, "_blank", "noopener,noreferrer");
      },
    });
  };

  const handleSetCover = async (mediaId, crop) => {
    if (demoAdmin) {
      patchGalleryLocal(selectedGalleryId, {
        cover_media_id: mediaId,
        cover_crop: crop ?? null,
        cover_version: `${mediaId || "first"}-${JSON.stringify(crop || {})}`,
      });
      setDpCropOpen(false);
      setCoverNote("Display picture updated — this photo will show in the WhatsApp preview.");
      return;
    }
    if (!selectedGalleryId || coverSaving || !canEditGallery) return;
    setCoverSaving(true);
    setCoverNote("");
    setError("");
    try {
      const data = await setGalleryCover(selectedGalleryId, mediaId, crop);
      setGalleries((prev) =>
        prev.map((g) =>
          g.id === selectedGalleryId
            ? { ...g, cover_media_id: data.cover_media_id,
                cover_crop: data.cover_crop ?? null,
                cover_version: data.cover_version || g.cover_version }
            : g
        )
      );
      setDpCropOpen(false);
      setCoverNote(
        data.cover_media_id
          ? "Display picture updated — this photo will show in the WhatsApp preview."
          : "Display picture reset — the first photo is used again."
      );
    } catch (err) {
      setError(err.message);
    } finally {
      setCoverSaving(false);
    }
  };

  // Rename the couple: only the display name changes — the slug (and
  // therefore the share link and QR code) stays the same.
  const handleRenameGallery = async (e) => {
    e.preventDefault();
    if (demoBlocked("renaming galleries")) return;
    if (!selectedGalleryId || renameSaving || !canEditGallery) return;
    const name = renameInput.trim();
    if (!name) {
      setError("Please enter the couple's name.");
      return;
    }
    setRenameSaving(true);
    setRenameNote("");
    setError("");
    try {
      const data = await renameGallery(selectedGalleryId, name);
      setGalleries((prev) =>
        prev.map((g) =>
          g.id === selectedGalleryId ? { ...g, name: data.gallery.name } : g
        )
      );
      setRenameEditing(false);
      setRenameNote("Renamed — the share link and QR stay the same.");
    } catch (err) {
      setError(err.message);
    } finally {
      setRenameSaving(false);
    }
  };

  // ---- ve.ai circled menus: album + gallery Edit actions ----
  const patchGalleryLocal = (id, patch) =>
    setGalleries((gs) => gs.map((g) => g.id === id ? { ...g, ...patch } : g));
  const albumMetaFor = (album) =>
    (selectedGallery?.album_meta || {})[album] || {};
  const albumItems = (album) =>
    galleryMedia.filter((m) => (m.folder || "General") === album);
  const openDialog = (kind, which, value = "") => {
    setDialogError(""); setDialogValue(value);
    if (which === "edit") setEditDialog(kind); else setAlbumDialog(kind);
    setEditMenuOpen(false); setAlbumMenuOpen(false);
  };
  const saveGalleryField = async (fields, msg) => {
    if (!selectedGallery || !canEditGallery || dialogBusy) return;
    setDialogBusy(true); setDialogError("");
    try {
      if (demoAdmin) patchGalleryLocal(selectedGallery.id, fields);
      else {
        const d = await updateGallerySettings(selectedGallery.id, fields);
        if (d.gallery) patchGalleryLocal(selectedGallery.id, d.gallery);
      }
      setEditDialog(null); showAdminToast(msg);
    } catch (e) { setDialogError(e.message); }
    finally { setDialogBusy(false); }
  };
  const handleAlbumLock = async (album, locked) => {
    if (!selectedGallery || !canEditGallery) return;
    setAlbumMenuOpen(false);
    try {
      if (demoAdmin) {
        patchGalleryLocal(selectedGallery.id, { album_meta: {
          ...(selectedGallery.album_meta || {}),
          [album]: { ...albumMetaFor(album), locked } } });
      } else {
        const d = await setAlbumLock(selectedGallery.id, album, locked);
        if (d.gallery) patchGalleryLocal(selectedGallery.id, d.gallery);
      }
      showAdminToast(locked
        ? `"${album}" locked — guests cannot see this album.`
        : `"${album}" unlocked — guests can see this album.`);
    } catch (e) { setError(e.message); }
  };
  const handleAlbumRename = async () => {
    const album = activeFolderFilter;
    const name = dialogValue.trim();
    if (!selectedGallery || !name || album === "All" || !canEditGallery) return;
    if (album === "General") {
      setDialogError("General is the built-in unfiled album and can't be renamed. Move its photos into a named album instead.");
      return;
    }
    if (name === "All" || name === "General") {
      setDialogError(`"${name}" is a built-in album name — pick another name.`);
      return;
    }
    setDialogBusy(true); setDialogError("");
    try {
      if (demoAdmin) {
        setGalleryMedia((ms) => ms.map((m) =>
          (m.folder || "General") === album ? { ...m, folder: name } : m));
        const meta = { ...(selectedGallery.album_meta || {}) };
        if (meta[album]) { meta[name] = meta[album]; delete meta[album]; }
        patchGalleryLocal(selectedGallery.id, {
          folders: (selectedGallery.folders || []).map((f) => f === album ? name : f),
          album_meta: meta });
      } else {
        const d = await renameGalleryFolder(selectedGallery.id, album, name);
        if (d.gallery) patchGalleryLocal(selectedGallery.id, d.gallery);
        refreshGallery(selectedGallery.id, true);
      }
      setGalleryFolderFilter(name);
      setAlbumDialog(null); showAdminToast(`Album renamed to "${name}".`);
    } catch (e) { setDialogError(e.message); }
    finally { setDialogBusy(false); }
  };
  const handleAlbumCover = async (mediaId) => {
    const album = activeFolderFilter;
    if (!selectedGallery || album === "All" || !canEditGallery) return;
    setDialogBusy(true); setDialogError("");
    try {
      if (demoAdmin) {
        patchGalleryLocal(selectedGallery.id, { album_meta: {
          ...(selectedGallery.album_meta || {}),
          [album]: { ...albumMetaFor(album), cover_media_id: mediaId } } });
      } else {
        const d = await setAlbumCover(selectedGallery.id, album, mediaId);
        if (d.gallery) patchGalleryLocal(selectedGallery.id, d.gallery);
      }
      setAlbumDialog(null);
      showAdminToast(mediaId ? "Album cover updated." : "Album cover reset.");
    } catch (e) { setDialogError(`${e.message} Tap a photo to retry.`); }
    finally { setDialogBusy(false); }
  };
  const handleDownloadAlbum = async (album) => {
    if (!selectedGallery || downloadState) return;
    setAlbumMenuOpen(false);
    downloadCancelRef.current = false;
    try {
      const files = demoAdmin
        ? albumItems(album).map((m) => ({ filename: m.filename, download_url: m.url }))
        : (await albumDownloadList(selectedGallery.id, album)).files || [];
      if (!files.length) { showAdminToast(`"${album}" has no downloadable files yet.`); return; }
      setDownloadState({ album, done: 0, total: files.length });
      let done = 0;
      for (const f of files) {
        if (downloadCancelRef.current) break;
        const a = document.createElement("a");
        a.href = f.download_url; a.download = f.filename || "";
        document.body.appendChild(a); a.click(); a.remove();
        done += 1;
        setDownloadState({ album, done, total: files.length });
        await new Promise((r) => setTimeout(r, 400));
      }
      showAdminToast(downloadCancelRef.current
        ? `Download stopped — ${done} of ${files.length} files from "${album}" were sent to your browser.`
        : `Sent ${files.length} file${files.length === 1 ? "" : "s"} from "${album}" to your browser downloads.`);
    } catch (e) { setError(e.message); }
    finally { setDownloadState(null); }
  };
  const handleLightRoomCopy = async (album) => {
    setAlbumMenuOpen(false);
    const names = albumItems(album)
      .filter((m) => m.media_type !== "video")
      .map((m) => m.filename).filter(Boolean);
    if (!names.length) { showAdminToast(`"${album}" has no photos to copy.`); return; }
    const list = names.join("\n");
    try {
      await navigator.clipboard.writeText(list);
      showAdminToast(`Lightroom list copied — ${names.length} filename${names.length === 1 ? "" : "s"}.`);
    } catch {
      openDialog("lightroom", "album", list);
    }
  };
  const albumShareUrl = (album) => {
    const origin = typeof window !== "undefined" ? window.location.origin : "";
    return `${origin}/couple-gallery?gallery=${encodeURIComponent(selectedGallery.slug)}&album=${encodeURIComponent(album)}`;
  };
  const albumShareText = (album) => {
    const lines = [`Hi! Your "${album}" album is ready: ${albumShareUrl(album)}`];
    const pin = selectedGallery.pin_display ||
      (savedPin.galleryId === selectedGallery.id ? savedPin.pin : "");
    if (pin) lines.push("", `Gallery PIN: ${pin}`);
    const contact = selectedGallery.contact_number || me?.default_contact_number || DEFAULT_CONTACT_NUMBER;
    if (contact) lines.push("", `Contact: ${contact}`);
    return lines.join("\n");
  };

  // Logo size editor: open it for one photo, then apply the slider
  // value to that photo alone or to every photo in the gallery.
  const openWatermarkEditor = (m) => {
    if (!canEditGallery) return;
    const initial = {
      editParams: { ...DEFAULT_EDIT, ...(m.edit || {}), crop: normalizeCrop(m.edit?.crop) },
      wmSize: m.wm_size || 9,
      wmPosition: m.wm_position || "left",
      logoOverride: m.logo_override || "",
    };
    editorSnapshotRef.current = initial;
    setWmEditingId(m.id);
    setWmSize(initial.wmSize);
    setWmPosition(initial.wmPosition);
    setEditParams(initial.editParams);
    setLogoOverride(initial.logoOverride);
    setWmNote("");
    setError("");
  };
  const editorDirty = () => {
    const snap = editorSnapshotRef.current;
    if (!snap) return false;
    const cropPart = (e) => JSON.stringify({ crop: normalizeCrop(e.crop), aspect: e.aspect, zoom: e.zoom, pan_x: e.pan_x, pan_y: e.pan_y });
    return cropPart(editParams) !== cropPart(snap.editParams);
  };
  const closeEditorNow = () => {
    editorSnapshotRef.current = null;
    setWmEditingId(null);
    setWmNote("");
  };
  const requestCloseEditor = () => {
    if (wmSaving || confirmDialog) return;
    if (!editorDirty()) { closeEditorNow(); return; }
    setConfirmDialog({
      title: "Discard unsaved edits?",
      body: "You changed the crop but haven't applied it. Closing now discards it.",
      confirmLabel: "Discard edits",
      onConfirm: () => { setConfirmDialog(null); closeEditorNow(); },
    });
  };
  requestCloseEditorRef.current = requestCloseEditor;

  // Editor preview: show the already-cached delivered photo FIRST so
  // the pane is never blank, then upgrade to the clean original in the
  // background (clean_url is a 15-min presigned original — slow, and
  // expired by the time a photographer opens the editor after browsing).
  // Any load failure walks the candidate chain; total failure shows a
  // retry that refetches fresh presigned URLs.
  const startPreview = (m) => {
    if (!m) { setPreviewSrc(""); setPreviewStatus("error"); return; }
    const thumb = m.display_url || m.url || m.preview_url || "";
    const clean = m.clean_url || "";
    const chain = [...new Set([thumb, m.url, m.preview_url, clean].filter(Boolean))];
    previewQueueRef.current = chain.slice(1);
    setPreviewNote("");
    if (!chain.length) { setPreviewSrc(""); setPreviewStatus("error"); return; }
    setPreviewSrc(chain[0]);
    setPreviewStatus("loading");
    if (clean && clean !== chain[0]) {
      const img = new window.Image();
      img.onload = () => {
        if (wmEditingIdRef.current !== m.id) return;
        previewQueueRef.current = [];
        setPreviewSrc(clean);
        setPreviewStatus("ready");
        setPreviewNote("Previewing the clean original photo.");
      };
      img.onerror = () => {
        if (wmEditingIdRef.current !== m.id) return;
        setPreviewNote("Clean original could not load — previewing the delivered photo instead. Editing still applies to the original.");
      };
      img.src = clean;
    } else if (!clean) {
      setPreviewNote("Previewing the delivered photo. Editing still applies to the original.");
    }
  };
  useEffect(() => {
    wmEditingIdRef.current = wmEditingId;
    if (!wmEditingId) return;
    startPreview(galleryMedia.find((x) => x.id === wmEditingId));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [wmEditingId]);
  const onPreviewError = () => {
    const next = previewQueueRef.current.shift();
    if (next) { setPreviewSrc(next); setPreviewStatus("loading"); }
    else setPreviewStatus("error");
  };
  const retryPreview = async () => {
    setPreviewStatus("loading");
    if (demoAdmin || !selectedGalleryId) {
      startPreview(galleryMedia.find((x) => x.id === wmEditingId));
      return;
    }
    try {
      const data = await listGalleryMedia(selectedGalleryId);
      const media = data.media || [];
      setGalleryMedia(media);
      startPreview(media.find((x) => x.id === wmEditingId));
    } catch {
      setPreviewStatus("error");
    }
  };


  const dismissReuploadNotice = async () => {
    if (!selectedGalleryId || !failedMedia.length || reuploadDismissBusy) return;
    if (demoBlocked("dismissing the re-upload notice")) return;
    const galleryId = selectedGalleryId;
    const entries = failedMedia.map((e) => ({
      filename: e.filename, folder: e.folder || "",
    }));
    const keys = entries.map((e) =>
      `${galleryId}\u0000${e.filename}\u0000${e.folder || ""}`);
    setReuploadDismissBusy(true);
    setDismissedReuploadKeys((prev) => new Set([...prev, ...keys]));
    try {
      const data = await dismissGalleryReupload(galleryId, entries);
      if (galleryId === selectedGalleryId && Array.isArray(data.reupload_files)) {
        setReuploadFiles(data.reupload_files);
      }
      setDismissedReuploadKeys((prev) => {
        const next = new Set(prev);
        keys.forEach((k) => next.delete(k));
        return next;
      });
      showAdminToast("Re-upload notice dismissed.");
    } catch (err) {
      setDismissedReuploadKeys((prev) => {
        const next = new Set(prev);
        keys.forEach((k) => next.delete(k));
        return next;
      });
      setError(`Could not dismiss the re-upload notice: ${err.message}`);
    } finally {
      setReuploadDismissBusy(false);
    }
  };

  const handleReprocess = async (m) => {
    if (!m || reprocessingId) return;
    setReprocessingId(m.id); setError("");
    try {
      const data = await reprocessGalleryMedia(m.id);
      if (data.media) {
        setGalleryMedia((prev) => prev.map((p) => (p.id === m.id ? data.media : p)));
        setBrokenPreviewIds((s) => { const n = new Set(s); n.delete(m.id); return n; });
        showAdminToast(data.queued || data.media.status === "processing"
          ? `${m.filename} queued — preview will appear shortly.`
          : `${m.filename} reprocessed — preview is ready.`);
        if (wmEditingId === m.id) startPreview(data.media);
        refreshGallery(selectedGalleryId, true);
      }
    } catch (err) {
      // C-01: failed photo + original are kept; tile stays.
      if (err.data?.reupload_files) setReuploadFiles(err.data.reupload_files);
      if (err.data?.media) setGalleryMedia((prev) => prev.map((p) => (p.id === m.id ? err.data.media : p)));
      setError(`${m.filename}: ${err.message}`);
    } finally { setReprocessingId(null); }
  };

  const handleRetryAllFailed = async () => {
    if (demoBlocked("retrying failed photos") || retryAll || !selectedGalleryId) return;
    const folder = activeFolderFilter;
    const total = folderFilteredMedia.filter(
      (m) => ["failed", "uploaded", "processing"].includes(m.status)).length;
    if (!total) return;
    setError("");
    setRetryAll({ done: 0, total });
    const exclude = [];
    let done = 0, fixed = 0, queued = 0, stillFailed = 0;
    try {
      for (;;) {
        // 503/502/429 = photos busy (store throttled while repair
        // batches process), not a hard failure: back off and retry
        // the same batch a few times with a visible status instead
        // of stopping auto-retry on a console-only error.
        let data;
        for (let attempt = 0; ; attempt += 1) {
          try {
            data = await reprocessFailedGalleryMedia(selectedGalleryId, folder, exclude);
            break;
          } catch (err) {
            if (![429, 502, 503].includes(err.status) || attempt >= 3) throw err;
            setError("Photos are busy — retrying automatically…");
            await new Promise((r) => setTimeout(r, 2000 * (attempt + 1)));
          }
        }
        setError("");
        const updated = data.media || [];
        if (data.reupload_files) setReuploadFiles(data.reupload_files);
        if (!updated.length) break;
        setGalleryMedia((prev) => prev.map((x) => updated.find((u) => u.id === x.id) || x));
        setBrokenPreviewIds((prev) => {
          const n = new Set(prev);
          updated.forEach((u) => { if (u.status === "ready") n.delete(u.id); });
          return n;
        });
        (data.failures || []).forEach((f) => { exclude.push(f.id); stillFailed += 1; });
        fixed += updated.filter((u) => u.status === "ready").length;
        queued += updated.filter((u) => u.status === "processing").length;
        done += updated.length;
        setRetryAll({ done, total });
        if (!data.remaining) break;
      }
      showAdminToast(queued
        ? `Queued ${queued} photo(s) — previews will appear as they finish.${stillFailed ? ` ${stillFailed} could not be queued.` : ""}`
        : stillFailed
          ? `Retry finished: ${fixed} fixed, ${stillFailed} still failed.`
          : `Retry finished: ${fixed} photo(s) fixed.`);
      if (stillFailed) setError(`Please re-upload the photo(s) listed above.`);
      refreshGallery(selectedGalleryId, true);
    } catch (err) {
      setError(`Auto-retry stopped: ${err.message}`);
    } finally { setRetryAll(null); }
  };

  // Auto-retry transient failures invisibly (P-01): per-photo
  // rounds (never a whole-batch signature that resets when a
  // sibling finishes), 60s cooldown, max 2 rounds. Fresh
  // "uploaded" photos are already with the S3-triggered worker
  // — only stale (>10 min) uploads are re-queued.
  const autoRetryRef = useRef(new Map()); // id -> {rounds, at}
  useEffect(() => {
    if (!selectedGalleryId || demoAdmin || retryAll || galleryUploading) return;
    const now = Date.now();
    const stuck = galleryMedia.filter((m) => {
      if (m.media_type === "video" || m.local_preview) return false;
      if (m.status === "failed") return !!m.transient;
      if (m.status === "uploaded") {
        const created = parseUtcMs(m.created_at || "");
        return Number.isFinite(created) && now - created > 10 * 60 * 1000;
      }
      return false;
    });
    const eligible = stuck.filter((m) => {
      const state = autoRetryRef.current.get(m.id);
      const jitter = [...String(m.id)].reduce(
        (sum, ch) => sum + ch.charCodeAt(0), 0) % 15001;
      return !state || (state.rounds < 2 &&
        now - state.at >= 60000 + jitter);
    });
    if (!eligible.length) return;
    const t = setTimeout(() => {
      const at = Date.now();
      eligible.forEach((m) => {
        const state = autoRetryRef.current.get(m.id) || { rounds: 0, at: 0 };
        autoRetryRef.current.set(m.id, { rounds: state.rounds + 1, at });
      });
      handleRetryAllFailed();
    }, 3000);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedGalleryId, galleryMedia, retryAll, galleryUploading]);

  const handleToggleLogo = async (m, on) => {
    if (!m || logoToggleBusyId || !canEditGallery) return;
    const override = on ? "force" : "none";
    if (demoAdmin) {
      setGalleryMedia((prev) => prev.map((p) => p.id === m.id ? { ...p, logo_override: override } : p));
      showAdminToast(on ? `Logo added for ${m.filename}.`
        : `Logo OFF for ${m.filename}.`);
      return;
    }
    setLogoToggleBusyId(m.id); setError("");
    try {
      const data = await setMediaEdit(m.id, m.edit || {}, m.wm_size || 9,
        m.wm_position || "left", override);
      if (data.media) setGalleryMedia((prev) => prev.map((p) => p.id === m.id ? data.media : p));
      showAdminToast(on ? `Logo added for ${m.filename} — photo reprocessed.`
        : `Logo OFF for ${m.filename} — photo reprocessed.`);
    } catch (err) { setError(err.message); }
    finally { setLogoToggleBusyId(null); }
  };

  // Album Settings ve.ai controls for ONE photo: position, opacity,
  // size. Apply reprocesses that photo with the logo ON exactly as
  // chosen; the choice persists on the photo (manual wins).
  const handleApplyLogoSettings = async (m, settings) => {
    if (!m || logoToggleBusyId || !canEditGallery) return;
    if (demoAdmin) {
      setGalleryMedia((prev) => prev.map((p) => p.id === m.id
        ? { ...p, logo_override: "force", wm_apply: true,
            wm_position: settings.position, wm_size: settings.size,
            wm_opacity: settings.opacity / 100 }
        : p));
      showAdminToast(`Logo settings applied for ${m.filename}.`);
      return;
    }
    setLogoToggleBusyId(m.id); setError("");
    try {
      const data = await setMediaWatermark(m.id, {
        size: settings.size, position: settings.position,
        opacity: settings.opacity, logo_override: "force",
      });
      if (data.media) setGalleryMedia((prev) => prev.map((p) => p.id === m.id ? data.media : p));
      showAdminToast(`Logo settings applied for ${m.filename} — photo reprocessed.`);
    } catch (err) { setError(err.message); }
    finally { setLogoToggleBusyId(null); }
  };

  const handleApplyCrop = async () => {
    if (!selectedGalleryId || !wmEditingId || wmSaving || !canEditGallery) return;
    const editing = galleryMedia.find((m) => m.id === wmEditingId);
    setWmSaving(true); setWmNote(""); setError("");
    try {
      if (demoAdmin) {
        setGalleryMedia((prev) => prev.map((p) => p.id === wmEditingId ? { ...p, edit: editParams } : p));
      } else {
        const data = await setMediaEdit(wmEditingId, editParams,
          editing?.wm_size || wmSize, editing?.wm_position || wmPosition,
          editing?.logo_override || "");
        if (data.media) setGalleryMedia((prev) => prev.map((p) => p.id === wmEditingId ? data.media : p));
      }
      editorSnapshotRef.current = { editParams, wmSize, wmPosition, logoOverride };
      setWmNote("Crop applied to this photo. Original stays untouched.");
    } catch (err) { setError(err.message); }
    finally { setWmSaving(false); }
  };

  const handleResetCrop = () => {
    setEditParams((e) => ({ ...e, crop: FULL_CROP, aspect: "free", zoom: 1, pan_x: 0, pan_y: 0 }));
    setWmNote("");
  };

  // Current display picture for the WhatsApp preview: the admin-picked
  // photo, else the first photo uploaded (media list is newest-first).
  const dpMedia =
    galleryMedia.find((m) => m.id === selectedGallery?.cover_media_id) ||
    (galleryMedia.length > 0 ? galleryMedia[galleryMedia.length - 1] : null);

  const copyGalleryLink = async (url) => {
    try {
      await navigator.clipboard.writeText(url);
      setGalleryCopied(true);
      setTimeout(() => setGalleryCopied(false), 2000);
    } catch {
      setError("Could not copy to clipboard");
    }
  };

  const cancelGalleryUpload = () => {
    uploadQueueRef.current = [];
    setQueuedUploadCount(0);
    galleryCancelRef.current = true;
    try {
      galleryXhrRef.current.forEach((xhr) => xhr.abort());
    } catch {
      /* ignore */
    }
  };

  const uploadGalleryBatch = async (files, watermark) => {
    if (!selectedGalleryId || !files.length || !canEditGallery) return;
    galleryCancelRef.current = false;
    galleryXhrRef.current = new Set();
    setGalleryUploading(true);
    setGalleryNote("");
    setGalleryProgress({ done: 0, total: files.length, fileName: "Preparing…", loaded: 0, fileTotal: 1 });
    setError("");
    const targetFolder = effectiveGalleryFolder();
    // Instant preview: local object-URL tiles appear in the album
    // immediately, before any upload/processing finishes.
    // Cap full-res local previews at 24: decoding 60+ originals
    // (15MB each) as tiles froze the page during upload. The rest
    // show as filename tiles until their server thumbnail lands.
    let localPreviewCount = 0;
    const localTiles = files
      .map((f, file_index) => ((f.type || "").startsWith("image/") ? {
        id: `local-${Date.now()}-${file_index}-${f.name}`,
        file_index,
        filename: f.name,
        media_type: "photo",
        status: "processing",
        folder: targetFolder || "General",
        display_url: localPreviewCount++ < (isIOSLike() ? 6 : isWebKitLike() ? 12 : 24) ? URL.createObjectURL(f) : "",
        url: "",
        local_preview: true,
        width: 0, height: 0,
      } : null))
      .filter(Boolean);
    if (localTiles.length) {
      setGalleryMedia((prev) => [...localTiles, ...prev]);
    }
    const clearLocalTiles = () => {
      localTiles.forEach((t) => { if (t.display_url) { try { URL.revokeObjectURL(t.display_url); } catch {} } });
      if (localTiles.length) {
        const ids = new Set(localTiles.map((t) => t.id));
        setGalleryMedia((prev) => prev.filter((m) => !ids.has(m.id)));
      }
    };
    let lastProgressAt = 0;
    let lastProgressPct = -1;
    try {
      const data = await uploadGalleryMediaProgress(
        selectedGalleryId,
        files,
        (p) => {
          const now = Date.now();
          const complete = p.totalBytes > 0 && p.loadedBytes >= p.totalBytes;
          const pct = p.totalBytes > 0 ? Math.round((p.loadedBytes / p.totalBytes) * 100) : 0;
          // Progress state re-renders the studio: at most ~2x/sec
          // and only when the visible percent/count actually moves.
          if (!complete && (now - lastProgressAt < 500 || pct === lastProgressPct)) return;
          lastProgressAt = now;
          lastProgressPct = pct;
          setGalleryProgress({ ...p });
        },
        {
          isCancelled: () => galleryCancelRef.current,
          isUploadCancelled: (upload) =>
            deletedMediaIdsRef.current.has(upload?.media_id),
          onPresigned: (jobs) => {
            for (const job of jobs) {
              const tile = localTiles.find(
                (t) => t.file_index === job.accepted_index);
              if (!tile || !job.upload?.media_id) continue;
              serverMediaByLocalRef.current.set(
                tile.id, job.upload.media_id);
              if (deletedLocalUploadsRef.current.has(tile.id)) {
                deletedMediaIdsRef.current.add(job.upload.media_id);
                deleteGalleryMedia(job.upload.media_id).catch(() => {});
              }
            }
          },
          onXhr: (xhr, upload) => {
            galleryXhrRef.current.add(xhr);
            if (upload?.media_id) {
              xhrByMediaRef.current.set(upload.media_id, xhr);
            }
            xhr.addEventListener("loadend", () => {
              galleryXhrRef.current.delete(xhr);
              if (upload?.media_id &&
                  xhrByMediaRef.current.get(upload.media_id) === xhr) {
                xhrByMediaRef.current.delete(upload.media_id);
              }
            });
          },
        },
        targetFolder,
        watermark
      );
      clearLocalTiles();
      setGalleryMedia((prev) => {
        const server = (data.media || []).filter(
          (m) => !deletedMediaIdsRef.current.has(m.id));
        const serverIds = new Set(server.map((m) => m.id));
        return [...server, ...prev.filter((m) =>
          !serverIds.has(m.id) &&
          !deletedMediaIdsRef.current.has(m.id))];
      });
      setGalleries((prev) =>
        prev.map((g) =>
          g.id === selectedGalleryId ? applyGalleryCounts(g, data) : g
        )
      );
      // Reconcile grid/counts/notices with the server after upload;
      // local tiles were already cleared, so no double count.
      refreshGallery(selectedGalleryId, true);
      const errs = data.errors || [];
      const savedCount = data.media?.length || 0;
      const processingCount = (data.media || []).filter(
        (m) => m.status === "processing"
      ).length;
      setGalleryNote(
        data.cancelled
          ? `Upload stopped — ${savedCount} of ${files.length} saved.`
          : errs.length
            ? `Saved ${savedCount} of ${files.length}. ${errs[0]}`
            : `Uploaded ${savedCount} file${savedCount === 1 ? "" : "s"}${targetFolder ? ` in the ${targetFolder} folder` : ""}. Duplicates will be reported here after processing.`
      );
      duplicatePollCountRef.current = 0;
      setTimeout(() => refreshDuplicateReport(selectedGalleryId, true), 1500);
    } catch (err) {
      clearLocalTiles();
      setError(err.message);
    } finally {
      setGalleryUploading(false);
      setGalleryProgress(null);
      galleryXhrRef.current = new Set();
    }
  };

  // Selected files first open the watermark panel (Apply/Opacity/
  // Size + live preview); Start upload queues the batch with that
  // choice. Queue: drops/picks during an upload wait their turn.
  const handleGalleryFiles = (files) => {
    const filtered = filterGalleryUploadFiles(files || []);
    const arr = filtered.accepted;
    if (filtered.message) setError(filtered.message);
    if (!arr.length || !canEditGallery) return;
    if (demoBlocked("uploading")) return;
    setPendingUploadFiles(arr);
  };

  const confirmGalleryUpload = (watermark) => {
    const arr = pendingUploadFiles;
    setPendingUploadFiles(null);
    if (!arr?.length) return;
    setLastWatermarkChoice(watermark);
    uploadQueueRef.current.push({ files: arr, watermark });
    setQueuedUploadCount(uploadQueueRef.current.reduce((n, b) => n + b.files.length, 0));
    if (uploadProcessingRef.current) {
      setGalleryNote(`Queued ${arr.length} file${arr.length === 1 ? "" : "s"} — uploading after the current batch.`);
      return;
    }
    uploadProcessingRef.current = true;
    (async () => {
      try {
        while (uploadQueueRef.current.length) {
          const batch = uploadQueueRef.current.shift();
          setQueuedUploadCount(uploadQueueRef.current.reduce((n, b) => n + b.files.length, 0));
          await uploadGalleryBatch(batch.files, batch.watermark);
        }
      } finally {
        uploadProcessingRef.current = false;
        setQueuedUploadCount(0);
      }
    })();
  };

  const handleDeleteGalleryItem = (item) => {
    if (!canEditGallery) return;
    const noun = item.media_type === "video" ? "video" : "photo";
    setConfirmDialog({
      title: `Delete this ${noun}?`,
      body: `"${item.filename}" will be permanently removed from the couple's gallery.`,
      confirmLabel: `Delete ${noun}`,
      onConfirm: async () => {
        setConfirmDialog((d) => d && { ...d, busy: true, error: "" });
        try { await deleteGalleryItemNow(item); setConfirmDialog(null); }
        catch (err) { setConfirmDialog((d) => d && { ...d, busy: false, error: err.message }); }
      },
    });
  };
  const deleteGalleryItemNow = async (item) => {
    setError("");
    const galleryId = selectedGalleryId;
    if (item.local_preview) {
      // Still uploading: remove tile now, cancel its PUT/complete,
      // and delete the presigned server record permanently.
      deletedLocalUploadsRef.current.add(item.id);
      deletedMediaIdsRef.current.add(item.id);
      const serverId = serverMediaByLocalRef.current.get(item.id);
      setGalleryMedia((prev) => prev.filter((m) => m.id !== item.id));
      if (serverId) {
        deletedMediaIdsRef.current.add(serverId);
        try { xhrByMediaRef.current.get(serverId)?.abort(); } catch {}
        await deleteGalleryMedia(serverId);
        refreshGallery(galleryId, true);
      }
      return;
    }
    deletedMediaIdsRef.current.add(item.id);
    try {
      const data = await deleteGalleryMedia(item.id);
      // Processing/failed delete: remove everywhere immediately.
      // Server counts are authoritative (total -1, ready unchanged
      // when the deleted photo was not ready).
      setGalleryMedia((prev) => prev.filter((m) => m.id !== item.id));
      setSelectedMedia((prev) => prev.filter((id) => id !== item.id));
      if (menuItem?.id === item.id) setMenuItem(null);
      if (viewerItem?.id === item.id) setViewerIndex(null);
      if (Array.isArray(data?.reupload_files)) {
        setReuploadFiles(data.reupload_files);
      }
      setCoverNote("");
      setGalleries((prev) =>
        prev.map((g) =>
          g.id === galleryId
            ? applyGalleryCounts({
                ...g,
                cover_media_id:
                  item.id === g.cover_media_id ? null : g.cover_media_id,
              }, data)
            : g
        )
      );
      if (!data?.counts) refreshGallery(galleryId, true);
      refreshDuplicateReport(galleryId, true);
    } catch (err) {
      deletedMediaIdsRef.current.delete(item.id);
      refreshGallery(galleryId, true);
      throw err;
    }
  };

  // ---- user access control ----
  const refreshUsers = async () => {
    setUsersLoading(true);
    try {
      const data = await listUsers();
      setUsers(data.users || []);
    } catch (err) {
      setError(err.message);
    } finally {
      setUsersLoading(false);
    }
  };

  useEffect(() => {
    if (tab === "users" && authChecked && !notAdmin) refreshUsers();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab, authChecked]);

  const handleToggleActive = async (u) => {
    setError("");
    try {
      const data = await updateUser(u.id, { is_active: !u.is_active });
      setUsers((prev) => prev.map((x) => (x.id === u.id ? data.user : x)));
    } catch (err) {
      setError(err.message);
    }
  };

  const handleToggleRole = (u) => {
    const toAdmin = u.role !== "admin";
    setConfirmDialog({
      title: toAdmin ? "Make this person an admin?" : "Remove admin access?",
      body: toAdmin
        ? `${u.name} (${u.email}) will be able to manage galleries and users.`
        : `${u.name} (${u.email}) will become a regular guest.`,
      confirmLabel: toAdmin ? "Make admin" : "Remove admin",
      danger: !toAdmin,
      onConfirm: async () => {
        setConfirmDialog((d) => d && { ...d, busy: true, error: "" });
        try { await toggleRoleNow(u, toAdmin); setConfirmDialog(null); }
        catch (err) { setConfirmDialog((d) => d && { ...d, busy: false, error: err.message }); }
      },
    });
  };
  const toggleRoleNow = async (u, toAdmin) => {
    setError("");
    try {
      const data = await updateUser(u.id, { role: toAdmin ? "admin" : "guest" });
      setUsers((prev) => prev.map((x) => (x.id === u.id ? data.user : x)));
    } catch (err) {
      throw err;
    }
  };

  if (!authChecked) {
    return (
      <div
        className="flex min-h-screen items-center justify-center"
        style={{ backgroundColor: INK, color: MUTED }}
      >
        Loading…
      </div>
    );
  }

  if (notAdmin) {
    return (
      <div className="reference-admin min-h-screen" data-admin-theme={adminTheme}>
        <StudioHeader dark={adminTheme==="dark"} studioName="Dknott Studio" homeHref="/" onLogout={() => { clearAuth("moments"); router.push("/"); }} />
        <div className="mx-auto max-w-xl px-5 pb-24 pt-32 text-center sm:px-8">
          <h1 style={serif} className="text-4xl font-normal">Admins only</h1>
          <p className="mt-3 text-sm leading-relaxed" style={{ color: MUTED }}>
            This studio panel is for photographer accounts. The couple&apos;s
            gallery is waiting for you instead.
          </p>
          <button
            onClick={() => router.push("/couple-gallery")}
            className={btnTealCls + " mt-6 px-6 py-2.5"}
            style={{ backgroundColor: TEAL, color: "var(--admin-on-primary)" }}
          >
            Go to the couple&apos;s gallery
          </button>
        </div>
      </div>
    );
  }

  const renderCreateGallery = (variant = "grid") => (
    <form onSubmit={handleCreateGallery}
                    className={`reference-create relative flex min-w-0 overflow-hidden rounded-[8px] border ${variant === "grid" ? "min-h-[196px] w-full flex-col justify-between p-2.5 sm:p-3" : "flex-wrap items-center gap-3 px-3 py-2.5"}`}
                    style={{
                      backgroundColor: "var(--admin-surface)",
                      backgroundImage: "none",
                      borderColor: "var(--admin-line)", color: "var(--admin-text)",
                      "--ws-text": "var(--admin-text)", "--ws-muted": "var(--admin-muted)", "--ws-line": "var(--admin-line)",
                      "--ws-card": "var(--admin-bg)", "--ws-accent": "var(--admin-accent)",
                      "--ws-on-accent": "var(--admin-on-primary)",
                      "--ws-btn": "var(--admin-primary-bg)",
                      "--ws-soft": "var(--admin-soft)",
                    }}>
                      <span className="relative block min-w-0 flex-1">
                        <span className="flex min-w-0 items-center gap-2">
                          <span aria-hidden="true" className="flex h-8 w-8 shrink-0 items-center justify-center rounded-[8px] border sm:h-9 sm:w-9" style={{ borderColor: "var(--ws-line)", backgroundColor: "var(--ws-soft)", color: "var(--ws-text)" }}><IconPlus size={17} /></span>
                          <span className="min-w-0 flex-1 break-words text-[10.5px] font-bold uppercase leading-tight tracking-[0.06em]" style={{ color: "var(--ws-accent)" }}>Create Gallery</span>
                        </span>
                      <span className="block min-w-0">
                                                <span className="mt-1.5 block break-words text-[13px] leading-snug" style={{ color: "var(--ws-muted)" }}>
                          Name only. Albums, PIN and sharing come next.
                        </span>
                        <span className={`relative mt-3 flex min-w-0 gap-2 ${variant === "list" ? "items-stretch" : "flex-col items-start"}`}>
                          <label htmlFor="new-gallery-name" className="sr-only">Couple&apos;s name</label>
                          <input id="new-gallery-name" value={newGalleryName}
                            onChange={(e) => setNewGalleryName(e.target.value)}
                            placeholder="Couple name" maxLength={120}
                            className="h-11 w-full min-w-0 flex-1 rounded-[8px] border px-3 text-[15px] font-medium outline-none transition placeholder:text-[var(--ws-muted)] focus:ring-2 focus:ring-[var(--ws-line)]"
                            style={{ color: "var(--ws-text)", backgroundColor: "var(--ws-card)", borderColor: "var(--ws-line)" }} />
                          <button type="submit" aria-label="Create gallery"
                            disabled={galleryCreating || !newGalleryName.trim()}
                            title={galleryCreating ? "Creating gallery…" : !newGalleryName.trim() ? "Enter a couple name to create a gallery" : "Create gallery"}
                            className="admin-primary-action flex min-h-[44px] w-auto shrink-0 items-center justify-center gap-1 whitespace-nowrap rounded-[8px] px-4 text-sm font-bold transition"
                            style={{ background: "var(--ws-btn)", color: "var(--ws-on-accent)" }}>
                            {galleryCreating ? "Creating…" : "+ Create"}
                          </button>
                        </span>
                      </span>
                    </span>
                  </form>
  );

  return (
    <>
      <Head>
        <title>Dknott</title>
      </Head>
      <div className="reference-admin min-h-screen" data-admin-theme={adminTheme}>
        <StudioHeader dark={adminTheme==="dark"} studioName="Dknott Studio" homeHref="/" onLogout={() => { clearAuth("moments"); router.push("/"); }} />

        <div className={`admin-layout mx-auto grid w-full max-w-[1920px] grid-cols-[minmax(0,1fr)] gap-3 px-3 pb-12 pt-[76px] sm:px-5 sm:pt-[76px] lg:gap-3 ${sidebarOpen ? "lg:grid-cols-[184px_minmax(0,1fr)]" : "lg:grid-cols-[52px_minmax(0,1fr)]"}`}>
          {!sidebarOpen && (
            <button type="button" onClick={() => toggleSidebar(true)} aria-label="Open sidebar" aria-expanded="false" title="Open sidebar"
              className="admin-sidebar-open flex h-11 w-11 items-center justify-center justify-self-start self-start rounded-[11px] border border-[var(--admin-line)] bg-[var(--admin-surface)] text-[var(--admin-text)] shadow-soft transition hover:bg-[var(--admin-hover)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--admin-accent)]">
              <IconMenu size={20} />
            </button>
          )}
          {/* ------- grouped sidebar (wraps to two rows on mobile) ------- */}
          {sidebarOpen && (
          <aside id="admin-sidebar" className="admin-sidebar relative z-10 min-w-0 rounded-[14px] border border-[var(--admin-line)] bg-[var(--admin-surface)] p-2 lg:sticky lg:top-[76px] lg:h-[calc(100dvh-88px)] lg:w-[184px] lg:shrink-0 lg:self-start lg:overflow-hidden lg:p-0">
            <div className="admin-sidebar-head">
              <span>Menu</span>
              <button type="button" onClick={() => toggleSidebar(false)} aria-label="Close sidebar" aria-expanded="true" aria-controls="admin-sidebar" title="Close sidebar"
                className="flex h-11 w-11 shrink-0 items-center justify-center rounded-[10px] text-[var(--admin-text)] transition hover:bg-[var(--admin-hover)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--admin-accent)]">
                <IconX size={18} />
              </button>
            </div>
            {/* Fixed 64px rail: no hover expansion, transition or
              backdrop — it cannot stick, overlay or reflow the grid
              while uploads saturate the main thread. Labels are
              native title tooltips on desktop; chips keep labels
              on mobile. Pointer events pause during upload. */}
            <nav aria-label="Studio" aria-disabled={galleryUploading || undefined} className={`admin-sidebar-nav ${galleryUploading ? "pointer-events-none" : ""}`}>
              {[
                {
                  head: "Workspace",
                  items: [
                    {
                      label: "Galleries", icon: <IconImage size={19} />,
                      active: tab === "gallery",
                      onClick: () => {
                        setTab("gallery"); setSelectedGalleryId(null); setShareOpen(false);
                        window.scrollTo({ top: 0, behavior: "smooth" });
                      },
                    },
                  ],
                },
                {
                  head: "Events",
                  items: [
                    {
                      label: "Events", title: "Events admin (separate login)", icon: <IconImage size={19} />,
                      active: false,
                      onClick: () => router.push(router.query.demo === "1" ? "/events-admin?demo=1" : "/events-admin"),
                    },
                  ],
                },
                {
                  head: "Share",
                  items: [
                    {
                      label: "Share QR & Link", title: "Share QR & Link for selected gallery", icon: <IconQr size={19} />,
                      active: shareOpen,
                      onClick: () => {
                        if (!selectedGallery) { setTab("gallery"); setError("Select a gallery first — then QR & Links opens its QR code and share link."); setTimeout(() => document.getElementById("your-galleries")?.scrollIntoView({ behavior: "smooth" }), 60); return; }
                        setError(""); setTab("gallery");
                        setTimeout(() => setShareOpen(true), 80);
                      },
                    },
                    {
                      label: "WhatsApp", icon: <IconWhatsApp size={19} />,
                      active: false,
                      onClick: () => {
                        if (!selectedGallery) { setTab("gallery"); setError("Select a gallery first — then WhatsApp opens its ready-to-send message."); setTimeout(() => document.getElementById("your-galleries")?.scrollIntoView({ behavior: "smooth" }), 60); return; }
                        confirmWhatsAppShare(selectedGallery);
                      },
                    },
                  ],
                },
                {
                  head: "Manage",
                  items: [
                    {
                      label: "Gallery settings", icon: <IconSliders size={19} />,
                      active: settingsOpen, dialog: true,
                      onClick: (e) => openGallerySettings(e?.currentTarget),
                    },
                    {
                      label: "Logo settings", icon: <IconPalette size={19} />,
                      active: logoOpen, dialog: true,
                      onClick: () => { setError(""); setLogoOpen(true); },
                    },
                    {
                      label: "User access", icon: <IconUsers size={19} />,
                      active: tab === "users",
                      onClick: () => { setTab("users"); window.scrollTo({ top: 0, behavior: "smooth" }); },
                    },
                  ],
                },
              ].map((group) => (
                <div key={group.head} className="admin-sidebar-group">
                  <p className="hidden">
                    {group.head}
                  </p>
                  {group.items.map((item) => (
                    <button
                      key={item.label}
                      type="button"
                      onClick={item.onClick}
                      title={item.title || item.label}
                      aria-label={item.label}
                      aria-current={item.active && !item.dialog ? "page" : undefined}
                      aria-haspopup={item.dialog ? "dialog" : undefined}
                      aria-expanded={item.dialog ? (item.label === "Logo settings" ? logoOpen : settingsOpen) : undefined}
                      className={`admin-sidebar-item ${
                        item.active
                          ? "admin-active font-semibold"
                          : "font-medium text-[var(--admin-text)] hover:bg-[var(--admin-hover)]"
                      }`}
                    >
                      <span aria-hidden="true" className="flex h-5 w-5 shrink-0 items-center justify-center">{item.icon}</span>
                      <span className="admin-sidebar-label">{item.label}</span>
                    </button>
                  ))}
                </div>
              ))}
              <AdminThemeToggle theme={adminTheme} onChange={setAdminTheme} />
              <div className="admin-sidebar-account-wrap">
                <p className="hidden">
                  Account
                </p>
                <div className="admin-sidebar-account" title={me?.email || me?.name || "Account"}>
                  <span aria-hidden="true" className="admin-sidebar-avatar">
                    {(me?.name || "D").trim().charAt(0).toUpperCase()}
                  </span>
                  <span className="admin-sidebar-account-text">
                    <span className="block truncate font-semibold text-[var(--admin-text)]">{me?.name || "Admin"}</span>
                    {me?.email ? <span className="admin-sidebar-email">{me.email}</span> : null}
                  </span>
                </div>
              </div>
            </nav>
          </aside>
          )}

          <main className="min-w-0">
            {tab === "gallery" && (
              <div className="hidden">
                {[
                  [liveGalleries.length, "Galleries"],
                  [
                    liveGalleries.reduce((sum, g) => sum + (g.media_count || 0), 0),
                    "Photos & videos",
                  ],
                  [liveGalleries.filter((g) => g.has_passcode).length, "PINs set"],
                  [selectedCounts.total, "In selected gallery"],
                ].map(([n, label]) => (
                  <div key={label} className="card min-w-0 px-4 py-4 sm:p-5">
                    <p className="font-serif text-[32px] leading-none text-ink sm:text-[38px]">{n}</p>
                    <p className="mt-2 text-[13px] font-medium leading-snug text-warmgrey">{label}</p>
                  </div>
                ))}
              </div>
            )}

          {error && (
            <div role="alert" className="sticky top-[76px] z-40 mt-4 flex items-center gap-3 rounded-[14px] border border-[rgba(214,69,69,0.4)] bg-[#FDF1F1] px-4 py-2 text-sm font-medium text-[#B32626] shadow-soft sm:top-24">
              <span className="min-w-0 flex-1 py-1.5">{error}</span>
              <button type="button" aria-label="Dismiss error" onClick={() => setError("")}
                className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full transition hover:bg-white">
                <IconX size={16} />
              </button>
            </div>
          )}

          {deleteJobs.length > 0 && (
            <div role="status" className="mt-4 space-y-2">
              {deleteJobs.map((job) => (
                <div key={job.key} className="rounded-[14px] border border-hairline bg-white px-4 py-3 shadow-soft">
                  <div className="flex items-center justify-between gap-3 text-sm font-semibold text-ink">
                    <span className="min-w-0 truncate">Deleting {job.folder ? `album “${job.label}”` : `gallery “${job.label}”`}…</span>
                    <span className="shrink-0 text-warmgrey">{job.total ? `${job.done || 0}/${job.total} · ${job.percent || 0}%` : "working"}</span>
                  </div>
                  <div className="mt-2 h-2 overflow-hidden rounded-full bg-[rgba(82,19,36,0.12)]">
                    <div className="h-full rounded-full bg-wine transition-all duration-500" style={{ width: `${Math.max(4, job.percent || 0)}%` }} />
                  </div>
                  <p className="mt-1.5 text-xs text-warmgrey">Already removed from your studio and guest link. You can keep working.</p>
                </div>
              ))}
            </div>
          )}

          {tab === "gallery" && (
          <div className="mt-3">
            {/* ------- YOUR GALLERIES: long full-width rows ------- */}
            <section id="your-galleries" aria-label="Your galleries" className={`scroll-mt-28 ${selectedGallery ? "hidden" : ""}`}>
              <div className="flex flex-wrap items-center gap-2">
                <div className="flex min-w-0 items-center gap-2">
                  <h2 className="text-sm font-bold uppercase tracking-[0.08em]">Galleries</h2>
                  <span className="rounded-[6px] border border-[var(--admin-line)] bg-[var(--admin-surface)] px-2 py-1 text-[11px] font-bold text-[var(--admin-muted)]">
                    {liveGalleries.length} {liveGalleries.length === 1 ? "gallery" : "galleries"}
                  </span>
                  {demoAdmin && <span className="hidden rounded-[6px] bg-peach px-2 py-1 text-[10px] font-bold uppercase tracking-[0.12em] text-wine sm:inline">Demo preview</span>}
                </div>
                <Dropdown value={gallerySort} ariaLabel={`Sort galleries, currently ${GALLERY_SORTS.find(([k]) => k === gallerySort)?.[1]} ${gallerySortDir === "asc" ? "ascending" : "descending"}. Tap the same sort again to reverse.`}
                  options={GALLERY_SORTS.map(([value, label]) => ({ value, label }))}
                  onChange={pickGallerySort}
                  buttonClassName="rounded-[10px]" className="order-3 shrink-0 sm:order-none" />
                <SearchBar className="order-5 min-w-[170px] flex-1 basis-full sm:order-none sm:basis-auto sm:max-w-xs" id="gallery-search" value={gallerySearch}
                  onChange={setGallerySearch} placeholder="Search name or PIN…"
                  resultCount={filteredGalleries.length} totalCount={galleries.length} />
                <span className="ml-auto inline-flex shrink-0 items-center gap-1 rounded-[10px] border border-[var(--admin-line)] bg-[var(--admin-surface)] p-0.5" role="group" aria-label="Galleries view">
                  {[["grid", "Grid view", "▦"], ["list", "List view", "☰"]].map(([v, label, glyph]) => (
                    <button key={v} type="button" aria-label={label} aria-pressed={galleriesView === v}
                      onClick={() => pickGalleriesView(v)}
                      className={`flex h-11 w-11 items-center justify-center rounded-[8px] text-[15px] transition ${galleriesView === v ? "admin-active font-bold" : "text-[var(--admin-muted)] hover:text-[var(--admin-text)]"}`}>
                      {glyph}
                    </button>
                  ))}
                </span>
                <button type="button" onClick={() => { const el = document.getElementById("new-gallery-name"); el?.scrollIntoView({ behavior: "smooth", block: "center" }); setTimeout(() => el?.focus(), 120); }}
                  className="reference-primary min-h-[44px] shrink-0 rounded-[10px] px-3.5 text-sm font-bold">+ Gallery</button>
              </div>

              {galleriesView === "grid" ? (
              <div className={`mt-2 grid grid-cols-2 items-stretch gap-2 sm:grid-cols-3 ${sidebarOpen ? "lg:grid-cols-[repeat(4,minmax(0,1fr))] xl:grid-cols-[repeat(6,minmax(0,1fr))] 2xl:grid-cols-[repeat(7,minmax(0,1fr))]" : "lg:grid-cols-[repeat(5,minmax(0,1fr))] xl:grid-cols-[repeat(7,minmax(0,1fr))]"}`}>
                {renderCreateGallery("grid")}
                {galleries.length === 0 && (
                  <div className="col-span-full rounded-[20px] border border-dashed border-[#CFC2B2] bg-white/60 px-5 py-7 text-center">
                    <p className="text-sm leading-relaxed" style={{ color: MUTED }}>
                      No galleries yet. Create the first one in the tile beside this message.
                    </p>
                  </div>
                )}
                {galleries.length > 0 && filteredGalleries.length === 0 && (
                  <div className="col-span-full rounded-[20px] border border-dashed border-[#CFC2B2] bg-white/60 px-5 py-7 text-center">
                    <p className="text-sm font-medium" style={{ color: PAPER }}>No gallery matches “{gallerySearch}”.</p>
                    <button type="button" onClick={() => setGallerySearch("")}
                      className="mt-3 inline-flex min-h-[44px] items-center rounded-full border border-hairline bg-white px-4 py-2 text-sm font-semibold text-wine">Clear search</button>
                  </div>
                )}
                {sortedGalleries.map((g) => {
                  const selected = g.id === selectedGalleryId;
                  const status = g.is_live !== false ? "Online" : g.is_online === false ? "Offline" : "Expired";
                  return (
                    <div key={g.id}
                      className={`gallery-hover-card group relative aspect-[4/5] w-full min-w-0 cursor-pointer overflow-hidden rounded-[10px] border bg-[var(--admin-surface)] text-left transition ${
                        selected ? "border-[var(--admin-accent)] ring-2 ring-[var(--admin-accent)]" : "border-[var(--admin-line)] hover:border-[var(--admin-accent)]"}`}>
                      <button type="button" aria-pressed={selected}
                        aria-label={`Open gallery ${g.name}`}
                        onClick={() => { setSelectedGalleryId(g.id); setGalleryFolderFilter("All"); setMediaSearch("");
                          setTimeout(() => { const detail=document.getElementById("gallery-detail"); detail?.scrollIntoView({ behavior: "smooth", block: "start" }); detail?.focus({preventScroll:true}); }, 60); }}
                        className="absolute inset-0 block h-full w-full text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[var(--admin-accent)]">
                        <GalleryCardCover gallery={g} variant="grid" />
                      </button>
                      <span className="pointer-events-none absolute right-2 top-2 z-10 rounded-full bg-[rgba(23,18,20,0.68)] px-2 py-0.5 text-[10.5px] font-bold text-white backdrop-blur-sm">{status}</span>
                      {selected && <span className="pointer-events-none absolute left-2 top-2 z-10 rounded-full bg-[var(--admin-primary-bg)] px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide text-[var(--admin-on-primary)]">Open</span>}
                      <div className="gallery-hover-overlay pointer-events-none absolute inset-x-0 bottom-0 z-10 bg-[linear-gradient(to_top,rgba(8,6,7,.92)_0%,rgba(8,6,7,.78)_58%,rgba(8,6,7,0)_100%)] px-2.5 pb-2 pt-10 text-white">
                        <span className="block truncate text-[12px] font-bold uppercase tracking-[0.04em]" title={g.name}>{g.name}</span>
                        <span className="mt-1 block text-[12px] leading-snug text-[rgba(255,255,255,.86)]">
                          {relativeAge(g.updated_at || g.created_at)} · {plural(g.albums_count ?? (g.folders?.length || 0), "album")} · {plural(galleryAdminCounts(g).images, "image")} · {plural(galleryAdminCounts(g).videos, "video")}
                          {galleryAdminCounts(g).label && (
                            <span className="block font-semibold text-[rgba(255,255,255,.95)]">{galleryAdminCounts(g).label}</span>
                          )}
                        </span>
                        <span className="mt-1.5 flex flex-wrap items-center gap-1.5">
                          <GalleryPinReveal overlay label="PIN" value={g.pin_display} hasPin={g.has_passcode} galleryName={g.name} />
                          {(g.guest_pin_display || g.has_guest_pin) && (
                            <GalleryPinReveal overlay label="Guest PIN" value={g.guest_pin_display} hasPin={g.has_guest_pin} galleryName={g.name} />
                          )}
                        </span>
                      </div>
                    </div>
                  );
                })}
              </div>
              ) : (
              <div className={`mt-2 space-y-1.5 ${filteredGalleries.length > 5 ? "xl:max-h-[540px] xl:overflow-y-auto xl:pr-1" : ""}`}>
                {renderCreateGallery("list")}
                {galleries.length > 0 && filteredGalleries.length === 0 && (
                  <div className="rounded-[20px] border border-dashed border-[#CFC2B2] bg-white/60 px-5 py-7 text-center">
                    <p className="text-sm font-medium" style={{ color: PAPER }}>
                      No gallery matches “{gallerySearch}”.
                    </p>
                    <button type="button" onClick={() => setGallerySearch("")}
                      className="mt-3 inline-flex min-h-[44px] items-center rounded-full border border-hairline bg-white px-4 py-2 text-sm font-semibold text-wine transition hover:border-[#CFC2B2]">
                      Clear search
                    </button>
                  </div>
                )}
                {galleries.length === 0 && (
                  <div className="rounded-[20px] border border-dashed border-[#CFC2B2] bg-white/60 px-5 py-7 text-center">
                    <p className="text-sm leading-relaxed" style={{ color: MUTED }}>
                      No galleries yet. Create the first one above — all it
                      needs is the couple&apos;s name.
                    </p>
                  </div>
                )}
                {sortedGalleries.map((g) => {
                  const selected = g.id === selectedGalleryId;
                  const status = g.is_live !== false
                    ? { label: "Online", bg: "#E7EDE4", fg: "#1F7A4D", dot: "#1F9D63" }
                    : g.is_online === false
                      ? { label: "Offline", bg: "#F6E7DA", fg: "#8A5A12", dot: "#C98A1B" }
                      : { label: "Expired", bg: "#F3E4E7", fg: "#8A2438", dot: "#B32626" };
                  const dateLabel = formatGalleryDate(g.gallery_date);
                  const fileCount = galleryAdminCounts(g).total;
                  const pinChips = (
                    <>
                      <GalleryPinReveal label="PIN" value={g.pin_display} hasPin={g.has_passcode} galleryName={g.name} />
                      <GalleryPinReveal label="Guest PIN" value={g.guest_pin_display} hasPin={g.has_guest_pin} galleryName={g.name} />
                    </>
                  );
                  return (
                    <div
                      key={g.id} onClick={() => { setSelectedGalleryId(g.id); setGalleryFolderFilter("All"); setMediaSearch(""); }}
                      className={`group relative flex cursor-pointer w-full flex-wrap items-center gap-3 overflow-hidden rounded-[8px] border px-2.5 py-2 text-left transition sm:gap-4 sm:px-3 ${
                        selected
                          ? "border-[rgba(250,247,242,0.55)] bg-[var(--admin-hover)]"
                           : "border-[var(--admin-line)] bg-[var(--admin-surface)] hover:bg-[var(--admin-hover)]"
                      }`}
                    >
                      <button type="button" aria-pressed={selected} aria-label={`Open gallery ${g.name}`}
                        onClick={() => {
                          setSelectedGalleryId(g.id);
                          setGalleryFolderFilter("All");
                          setMediaSearch("");
                          setTimeout(() => {
                            const detail = document.getElementById("gallery-detail");
                            detail?.scrollIntoView({ behavior: "smooth", block: "start" });
                            detail?.focus({ preventScroll: true });
                          }, 60);
                        }}
                        className="flex min-w-0 flex-1 items-center gap-3 text-left sm:gap-4">
                      {selected && (
                        <span aria-hidden="true" className="absolute inset-y-0 left-0 w-1.5 bg-wine" />
                      )}
                      <GalleryCardCover gallery={g} variant="list" />

                      <span className="min-w-0 flex-1">
                        <span className="flex min-w-0 items-center gap-2.5">
                          <span className="truncate text-[13px] font-bold uppercase tracking-[0.04em]">
                            {g.name}
                          </span>
                          {selected && (
                            <span className="shrink-0 rounded-full bg-[var(--admin-primary-bg)] px-2.5 py-0.5 text-[10px] font-bold uppercase tracking-[0.12em] text-[var(--admin-on-primary)]">
                              Open
                            </span>
                          )}
                        </span>
                        <span className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[13px]" style={{ color: MUTED }}>
                          <span>{relativeAge(g.updated_at || g.created_at) || dateLabel}</span>
                          <span aria-hidden="true">·</span>
                          <span>{plural(g.albums_count ?? (g.folders?.length || 0), "album")} · {plural(galleryAdminCounts(g).images, "image")} · {plural(galleryAdminCounts(g).videos, "video")}{galleryAdminCounts(g).label ? ` · ${galleryAdminCounts(g).label}` : ""}</span>
                          <span className="inline-flex items-center gap-1.5 font-bold sm:hidden" style={{ color: status.fg }}>
                            <span aria-hidden="true" className="h-2 w-2 rounded-full" style={{ backgroundColor: status.dot }} />
                            {status.label}
                          </span>
                        </span>
                      </span>

                      </button>

                      <span className="hidden w-44 shrink-0 flex-col items-start gap-1.5 md:flex">{pinChips}</span>

                      <span className="hidden w-20 shrink-0 text-right lg:block">
                        <span style={serif} className="block text-[26px] leading-none">{fileCount}</span>
                        <span className="mt-1 block text-xs font-medium" style={{ color: MUTED }}>
                          file{fileCount === 1 ? "" : "s"}
                        </span>
                      </span>

                      <span className="hidden shrink-0 items-center gap-1.5 rounded-full px-3 py-1 text-xs font-bold sm:inline-flex"
                        style={{ backgroundColor: status.bg, color: status.fg }}>
                        <span aria-hidden="true" className="h-2 w-2 rounded-full" style={{ backgroundColor: status.dot }} />
                        {status.label}
                      </span>

                      <span aria-hidden="true"
                        className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-full border transition ${
                          selected
                            ? "border-wine bg-[var(--admin-primary-bg)] text-[var(--admin-on-primary)]"
                            : "border-hairline bg-white text-wine group-hover:border-[#CFC2B2]"
                        }`}>
                        <IconChevronRight size={18} />
                      </span>
                      <span className="flex w-full flex-wrap gap-1.5 md:hidden">{pinChips}</span>
                    </div>
                  );
                })}
              </div>
              )}

              <p className="mt-2.5 px-1 text-xs leading-relaxed" style={{ color: MUTED }}>
                Files are stored permanently in private cloud storage.
              </p>
            </section>

            {/* ------- SELECTED GALLERY: ticket card + media + danger ------- */}
            {selectedGallery && (
            <div id="gallery-detail" tabIndex={-1} className="min-w-0 scroll-mt-[76px] outline-none">
              {selectedGallery && (
                <>
                  {!canEditGallery && (
                    <p className="mb-4 rounded-[16px] bg-lavender px-4 py-3 text-sm font-medium text-ink" role="status">
                      You have view access to this gallery — you can preview and share it, but editing, uploading and deleting are disabled.
                    </p>
                  )}
                  {/* ticket card — dark premium: deep panel, paper text,
                      teal accents, same ticket shape (notches + dashed stub) */}
                  <details id="gallery-share" className="scroll-mt-24 overflow-hidden rounded-[10px] border border-[var(--admin-line)] bg-[var(--admin-surface)]">
                    <summary className="flex min-h-[44px] cursor-pointer list-none items-center justify-between gap-3 px-3 py-2 text-sm font-bold text-[var(--admin-text)] [&::-webkit-details-marker]:hidden">
                      <span className="min-w-0 truncate">Gallery link, PIN, QR &amp; cover</span>
                      <span className="shrink-0 text-[12px] font-semibold text-[var(--admin-muted)]">Show / hide</span>
                    </summary>
                  <div className="flex flex-col overflow-visible sm:flex-row" style={panelStyle}>
                    <div className="min-w-0 flex-1 p-5 sm:p-7">
                      {renameEditing ? (
                        <form onSubmit={handleRenameGallery} className="flex flex-wrap items-center gap-2">
                          <input
                            value={renameInput}
                            onChange={(e) => setRenameInput(e.target.value)}
                            placeholder="Couple's name"
                            maxLength={120}
                            autoFocus
                            className="min-h-[44px] min-w-0 flex-1 rounded-[14px] border border-hairline bg-white px-3.5 py-2 text-[17px] outline-none focus:border-wine"
                            style={{ color: PAPER }}
                          />
                          <button
                            type="submit"
                            disabled={renameSaving || !renameInput.trim()}
                            className={`${btnTealCls} px-4 py-2`}
                            style={{ backgroundColor: TEAL, color: "var(--admin-on-primary)" }}
                          >
                            {renameSaving ? "Saving…" : "Save"}
                          </button>
                          <button
                            type="button"
                            onClick={() => {
                              setRenameEditing(false);
                              setRenameNote("");
                            }}
                            className={`${btnOutlineCls} px-4 py-2`}
                            style={{ color: PAPER }}
                          >
                            Cancel
                          </button>
                        </form>
                      ) : (
                        <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
                          <h2 style={serif} className="text-[28px] font-normal leading-tight">
                            {selectedGallery.name}
                          </h2>
                          {canEditGallery && (
                          <button
                            onClick={() => {
                              setRenameInput(selectedGallery.name);
                              setRenameEditing(true);
                            }}
                            className={`${btnOutlineCls} px-3 py-1.5 text-[13px]`}
                            style={{ color: PAPER }}
                            aria-label="Rename this couple's gallery"
                          >
                            Rename
                          </button>
                          )}
                        </div>
                      )}
                      {renameNote && (
                        <p className="mt-2 text-[13px]" style={{ color: "#1F9D63" }}>
                          {renameNote}
                        </p>
                      )}
                      <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1.5">
                        {selectedGallery.has_passcode ? (
                          <span
                            className="rounded-full px-2.5 py-0.5 text-xs font-semibold"
                            style={{ backgroundColor: "#E7EDE4", color: "#1F9D63" }}
                          >
                            PIN set
                          </span>
                        ) : (
                          <span
                            className="rounded-full px-2.5 py-0.5 text-xs font-semibold"
                            style={{ backgroundColor: "#F6E7DA", color: "#8A5A12" }}
                          >
                            No PIN yet
                          </span>
                        )}
                        <span className="text-[13px]" style={{ color: MUTED }}>
                          {selectedCounts.total} file{selectedCounts.total === 1 ? "" : "s"} in this gallery{selectedCounts.label ? ` · ${selectedCounts.label}` : ""}
                        </span>
                      </div>

                      {selectedGallery.gallery_url && (
                        <>
                          <p className="mt-6 text-[13px] font-medium" style={{ color: MUTED }}>
                            Gallery link
                          </p>
                          <div className="mt-1.5 flex gap-2">
                            <p className="min-w-0 flex-1 truncate rounded-[14px] border border-hairline bg-ivory px-3.5 py-3 text-sm" style={{ color: PAPER }}>
                              {shareUrlFor(selectedGallery)}
                            </p>
                            <button
                              onClick={() => copyGalleryLink(shareUrlFor(selectedGallery))}
                              className={`${btnOutlineCls} shrink-0 px-4 py-2.5`}
                              style={{ color: PAPER }}
                            >
                              {galleryCopied ? "Copied" : "Copy"}
                            </button>
                          </div>
                          <div className="mt-4 grid grid-cols-2 gap-2.5 sm:flex sm:flex-wrap">
                            <button type="button" onClick={() => confirmWhatsAppShare(selectedGallery)}
                              className={`${btnTealCls} col-span-2 px-4 py-2.5 sm:col-span-1`}
                              style={{ backgroundColor: TEAL, color: "var(--admin-on-primary)" }}>
                              Send on WhatsApp
                            </button>
                            <a
                              href={selectedGallery.gallery_url}
                              target="_blank"
                              rel="noreferrer"
                              className={`${btnOutlineCls} whitespace-nowrap px-2 py-2.5 text-[13px] sm:px-4 sm:text-sm`}
                              style={{ color: PAPER }}
                            >
                              Preview as couple
                            </a>
                            <button type="button" onClick={() => setShareOpen(true)}
                              className={`${btnOutlineCls} px-3 py-2.5`} style={{ color: PAPER }}>
                              <span className="inline-flex items-center gap-2"><IconShare size={16} /> Share…</span>
                            </button>
                          </div>
                        </>
                      )}

                      {canEditGallery && (
                      <form onSubmit={handleSavePasscode} className="mt-6">
                        <label
                          htmlFor="gallery-passcode"
                          className="text-[13px] font-medium"
                          style={{ color: MUTED }}
                        >
                          Gallery PIN — 4 digits (changing it signs the couple
                          out immediately)
                        </label>
                        <div className="mt-1.5 flex flex-wrap gap-2">
                          <input
                            id="gallery-passcode"
                            type={pinVisible ? "text" : "password"}
                            value={passcodeInput}
                            onChange={(e) =>
                              setPasscodeInput(
                                e.target.value.replace(/\D/g, "").slice(0, 4)
                              )
                            }
                            placeholder="4-digit PIN"
                            inputMode="numeric"
                            maxLength={4}
                            autoComplete="off"
                            className={`${fieldCls} min-w-[150px] flex-1 tracking-[0.3em]`}
                            style={{ color: PAPER }}
                          />
                          <button type="button" aria-pressed={pinVisible}
                            aria-label={pinVisible ? "Hide PIN" : "Show PIN"}
                            onClick={() => setPinVisible(!pinVisible)}
                            className={`${btnOutlineCls} shrink-0 px-3.5 py-2.5 text-[13px]`}
                            style={{ color: PAPER }}>
                            {pinVisible ? "Hide" : "Show"}
                          </button>
                          <button
                            type="submit"
                            disabled={passcodeSaving || passcodeInput.length !== 4}
                            title={passcodeSaving ? "Saving PIN…" : passcodeInput.length !== 4 ? "Enter a 4-digit PIN to enable this button" : selectedGallery.has_passcode ? "Change PIN" : "Set PIN"}
                            className={`${btnTealCls} admin-primary-action shrink-0 px-4 py-2.5`}
                            style={{ backgroundColor: TEAL, color: "var(--admin-on-primary)" }}
                          >
                            {passcodeSaving ? "Saving…" : selectedGallery.has_passcode ? "Change" : "Set PIN"}
                          </button>
                          {selectedGallery.has_passcode && (
                            <button type="button" disabled={passcodeSaving}
                              onClick={handleRemovePasscode}
                              className="inline-flex min-h-[48px] shrink-0 items-center justify-center rounded-full border border-[rgba(214,69,69,0.45)] bg-[#FDF1F1] px-4 py-2.5 text-sm font-semibold text-[#B32626] transition hover:bg-[#FBE4E4] disabled:opacity-50">
                              Remove PIN
                            </button>
                          )}
                        </div>
                        {passcodeInput.length > 0 && passcodeInput.length !== 4 && (
                          <p className="mt-2 text-[13px] font-medium" style={{ color: MUTED }}>
                            {4 - passcodeInput.length} more digit{passcodeInput.length === 3 ? "" : "s"} needed.
                          </p>
                        )}
                        {passcodeNote ? (
                          <p className="mt-2 text-[13px]" style={{ color: TEAL_BRIGHT }}>{passcodeNote}</p>
                        ) : (
                          <p className="mt-2 text-[13px]" style={{ color: MUTED }}>
                            {selectedGallery.has_passcode
                              ? savedPin.pin &&
                                savedPin.galleryId === selectedGallery.id
                                ? "PIN is set — it's included in the WhatsApp message above."
                                : selectedGallery.pin_display
                                  ? "PIN is set — it's included in the WhatsApp message above."
                                : "PIN is set — type it again above and save to include it in the WhatsApp message."
                              : "No PIN yet — the gallery stays locked until you set one."}
                          </p>
                        )}
                      </form>
                      )}

                      {/* WhatsApp display picture */}
                      <div className="mt-6 border-t border-hairline pt-5">
                        <p className="text-[13px] font-medium" style={{ color: MUTED }}>
                          WhatsApp display picture
                        </p>
                        {dpMedia ? (
                          <>
                            <div className="mt-3 flex flex-wrap items-start gap-4">
                              {dpMedia.media_type !== "video" && (dpMedia.display_url || dpMedia.url) ? (
                                <>
                                  <DpCropPreview src={dpMedia.display_url || dpMedia.url}
                                    crop={selectedGallery.cover_crop} size={76} label="Link preview" />
                                </>
                              ) : dpMedia.media_type === "video" && dpMedia.url ? (
                                <video src={videoThumbSrc(dpMedia)} poster={videoPoster(dpMedia)}
                                  preload="metadata" muted playsInline
                                  className="block h-auto max-h-24 w-auto max-w-[160px] shrink-0 rounded-[14px] object-contain ring-1 ring-hairline" />
                              ) : (
                                <div className="flex h-16 w-16 shrink-0 items-center justify-center rounded-[14px] text-center text-[11px] ring-1 ring-hairline" style={{ color: MUTED }}>
                                  Processing…
                                </div>
                              )}
                              <div className="min-w-[180px] flex-1">
                                <p className="text-sm" style={{ color: PAPER }}>
                                  {selectedGallery.cover_media_id
                                    ? "This photo shows in the WhatsApp link preview."
                                    : "First photo uploaded — it shows in the WhatsApp link preview."}
                                </p>
                                <p className="mt-0.5 truncate text-[13px]" style={{ color: MUTED }}>
                                  {dpMedia.filename}
                                </p>
                                {canEditGallery && dpMedia.media_type !== "video" && (dpMedia.display_url || dpMedia.url) && (
                                  <button type="button" onClick={() => setDpCropOpen((v) => !v)}
                                    disabled={coverSaving} aria-expanded={dpCropOpen}
                                    className="mt-2 inline-flex min-h-[44px] items-center justify-center rounded-full border border-hairline bg-white px-4 py-2 text-[13px] font-semibold transition hover:border-[#CFC2B2] disabled:opacity-50">
                                    {dpCropOpen ? "Close adjust" : "Adjust DP"}
                                  </button>
                                )}
                                {canEditGallery && selectedGallery.cover_media_id && (
                                  <button onClick={() => handleSetCover(null)} disabled={coverSaving}
                                    className="ml-2 inline-flex min-h-[44px] items-center text-[13px] font-medium underline-offset-2 hover:underline disabled:opacity-50"
                                    style={{ color: TEAL_BRIGHT }}>
                                    Reset to first photo
                                  </button>
                                )}
                              </div>
                            </div>
                            {dpCropOpen && dpMedia.media_type !== "video" && (dpMedia.display_url || dpMedia.url) && (
                              <DpCropEditor
                                src={dpMedia.display_url || dpMedia.url}
                                initialCrop={selectedGallery.cover_crop}
                                saving={coverSaving}
                                onCancel={() => setDpCropOpen(false)}
                                onSave={(crop) => handleSetCover(dpMedia.id, crop)}
                              />
                            )}
                          </>
                        ) : (
                          <p className="mt-2 text-[13px]" style={{ color: MUTED }}>
                            Upload a photo first — the first one becomes the preview picture.
                          </p>
                        )}
                        {coverNote && (
                          <p className="mt-2 text-[13px]" style={{ color: TEAL_BRIGHT }}>{coverNote}</p>
                        )}
                      </div>
                    </div>

                    {/* QR stub */}
                    <div className="relative flex flex-col items-center border-t border-dashed border-hairline px-5 py-6 sm:w-[248px] sm:shrink-0 sm:border-l sm:border-t-0 sm:py-7">
                      <span className="absolute -top-3 left-1/2 hidden h-6 w-6 -translate-x-1/2 rounded-full sm:block" style={{ backgroundColor: INK }} />
                      <span className="absolute -bottom-3 left-1/2 hidden h-6 w-6 -translate-x-1/2 rounded-full sm:block" style={{ backgroundColor: INK }} />
                      <span className="absolute -left-3 top-1/2 h-6 w-6 -translate-y-1/2 rounded-full sm:hidden" style={{ backgroundColor: INK }} />
                      <span className="absolute -right-3 top-1/2 h-6 w-6 -translate-y-1/2 rounded-full sm:hidden" style={{ backgroundColor: INK }} />
                      {selectedGallery.gallery_url && !demoAdmin ? (
                        <>
                          <QrImage src={galleryQrUrl(selectedGallery.slug)}
                            alt={`QR code for ${selectedGallery.name} gallery`} />
                          <a
                            href={galleryQrUrl(selectedGallery.slug)}
                            download={`${selectedGallery.slug}-gallery-qr.png`}
                            className={`${btnOutlineCls} mt-4 w-[min(68vw,220px)] px-4 py-2 sm:w-auto`}
                            style={{ color: PAPER }}
                          >
                            Download QR
                          </a>
                          <p className="mt-3 text-center text-[13px] leading-relaxed" style={{ color: MUTED }}>
                            Couples can scan this instead of opening the link.
                          </p>
                        </>
                      ) : (
                        <p className="text-center text-[13px]" style={{ color: MUTED }}>
                          {demoAdmin
                            ? "QR code is disabled in demo preview."
                            : "Set a passcode to activate the link and QR code."}
                        </p>
                      )}
                    </div>
                  </div>
                  </details>
                  <ShareSheet open={shareOpen} onClose={() => setShareOpen(false)}
                    title={selectedGallery.name} url={shareUrlFor(selectedGallery)}
                    text={whatsappShareText(selectedGallery)}
                    qrUrl={galleryQrUrl(selectedGallery.slug)} />

                  {/* Control room (PINs/downloads/insights/team) opens
                      from "Gallery settings" in the left workspace
                      panel (Manage group) as a settings window. */}

                  {/* photos & videos — ve.ai-inspired album workspace, wine/ivory */}
                  <div id="gallery-photos" data-theme={wsTheme.id} style={wsVars} className="mt-2 scroll-mt-20 overflow-hidden rounded-[10px] border border-[var(--admin-line)] p-2.5 sm:p-3">
                    <div className="flex flex-wrap items-center gap-x-2 gap-y-2">
                      <button type="button" aria-label="Back to galleries"
                        onClick={() => { setSelectedGalleryId(null); setShareOpen(false); window.scrollTo({ top: 0, behavior: "smooth" }); }}
                        className="flex h-11 w-11 shrink-0 items-center justify-center rounded-[8px] text-xl font-bold transition hover:bg-[var(--ws-soft)]">‹</button>
                      <span className="relative flex h-10 w-10 shrink-0 items-center justify-center overflow-hidden rounded-full bg-[var(--ws-soft)] font-serif text-base">
                        {galleryInitials(selectedGallery.name)}
                        <CoverImage fit="cover-top" src={galleryCoverUrl(selectedGallery.slug, selectedGallery.cover_version || selectedGallery.cover_media_id) || selectedGallery.cover_url} fallbackSrc={selectedGallery.cover_url || null} />
                      </span>
                      <div className="min-w-[170px] flex-1">
                        <h2 className="truncate text-[17px] font-bold uppercase tracking-[0.03em]">{selectedGallery.name}</h2>
                        <p className="text-[12.5px] text-[var(--ws-muted)]">
                          {plural(selectedCounts.images, "image")}
                          {selectedCounts.videos ? ` · ${plural(selectedCounts.videos, "video")}` : ""}
                          {selectedCounts.label ? ` · ${selectedCounts.label}` : ""}
                        </p>
                      </div>
                      {canEditGallery && (
                      <span className="relative">
                        <button type="button" aria-haspopup="menu" aria-expanded={editMenuOpen}
                          onClick={() => { setEditMenuOpen(!editMenuOpen); setAlbumMenuOpen(false); }}
                          className="inline-flex min-h-[44px] items-center gap-1.5 rounded-[8px] px-3 text-sm font-semibold transition hover:bg-[var(--ws-soft)]">
                          <IconSliders size={16}/> Edit</button>
                        {editMenuOpen && (
                          <span role="menu" aria-label="Edit gallery" className="absolute left-0 right-auto top-full z-40 mt-1 block w-60 max-w-[calc(100vw-3rem)] overflow-hidden rounded-[16px] border border-hairline bg-white py-1.5 text-ink shadow-float sm:left-auto sm:right-0">
                            {[["rename", "Rename Gallery", selectedGallery.name],
                              ["date", "Change Gallery Date", selectedGallery.gallery_date || ""],
                              ["expiry", "Change Expiry Date", selectedGallery.expiry_date || ""],
                              ["cover", "Change Gallery Cover", ""],
                              ["style", "Change Gallery Style", ""]].map(([kind, label, val]) => (
                              <button key={kind} type="button" role="menuitem"
                                onClick={() => openDialog(kind, "edit", val)}
                                className="flex min-h-[44px] w-full items-center px-4 text-left text-sm font-medium transition hover:bg-wine-soft">
                                {label}
                              </button>
                            ))}
                          </span>
                        )}
                      </span>
                      )}
                      <button type="button" onClick={() => setShareOpen(true)}
                        className="inline-flex min-h-[44px] items-center gap-1.5 rounded-[8px] px-3 text-sm font-semibold transition hover:bg-[var(--ws-soft)]">
                        <IconShare size={16}/> Share</button>
                      <span className="inline-flex items-center gap-1 rounded-[8px] border border-[var(--ws-line)] py-0.5 pl-3 pr-0.5 text-[13px] font-bold"
                        title={selectedGallery.is_live === false && selectedGallery.is_online !== false
                          ? "Expired: the expiry date has passed, so guests can't open it even though the switch is on. Extend the expiry in Gallery settings."
                          : undefined}>
                        Gallery {selectedGallery.is_live === false && selectedGallery.is_online !== false ? "Expired" : selectedGallery.is_online === false ? "Offline" : "Online"}
                        <button type="button" role="switch" aria-checked={selectedGallery.is_online !== false}
                          aria-label="Gallery online" disabled={onlineBusy || !canEditGallery} onClick={toggleGalleryOnline}
                          className="relative h-11 w-14 shrink-0 rounded-full transition disabled:opacity-50">
                          <span aria-hidden="true" className={`absolute inset-x-1 top-1/2 h-7 -translate-y-1/2 rounded-full transition ${selectedGallery.is_online === false ? "bg-[var(--ws-soft)]" : "bg-[#1F9D63]"}`} />
                          <span className={`absolute top-1/2 h-5 w-5 -translate-y-1/2 rounded-full bg-white shadow transition-all ${selectedGallery.is_online === false ? "left-2" : "left-[28px]"}`} />
                        </button>
                      </span>
                    </div>
                    <div className="mt-3 flex flex-wrap gap-1.5" role="tablist" aria-label="Gallery sections">
                      {[["albums", "Albums", selectedGallery.albums_count ?? galleryFoldersPresent.length],
                        ["videos", "Videos", selectedCounts.videos],
                        ["insights", "Insights", null]].map(([key, label, count]) => (
                        <button key={key} type="button" role="tab" aria-selected={detailTab === key}
                          onClick={() => {
                            setDetailTab(key);
                            if (key === "insights") {
                              setSelectMode(false);
                              setSelectedMedia([]); setMenuItem(null); setViewerIndex(null);
                            }
                            if (key === "insights" && !demoAdmin) {
                              const gid = selectedGallery.id;
                              getGallerySettings(gid)
                                .then((d) => {
                                  if (prevGalleryIdRef.current !== gid) return;
                                  setInsightsVisitors(d.visitors || []);
                                  if (d.gallery) patchGalleryLocal(gid, d.gallery);
                                })
                                .catch(() => {});
                            }
                          }}
                          className={`min-h-[44px] min-w-[78px] rounded-[8px] px-2.5 py-1 text-left transition ${
                            detailTab === key ? "bg-[var(--ws-card)] shadow-soft ring-1 ring-[var(--ws-line)]" : "bg-[var(--ws-soft)] hover:bg-[var(--ws-card)]"}`}>
                          <span className="block text-[13px] font-bold">{label}</span>
                          {count !== null && <span className="block text-[12px] text-[var(--ws-muted)]">{count}</span>}
                        </button>
                      ))}
                    </div>
                    {detailTab === "insights" && (
                      <div className="mt-4 rounded-[20px] bg-[var(--ws-card)] p-5 shadow-soft">
                        <h3 className="font-serif text-[24px]">Insights</h3>
                        <p className="mt-1 text-[13px] text-[var(--ws-muted)]">How this gallery is being enjoyed.</p>
                        <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-4">
                          {[["Views", selectedGallery.insights?.views], ["PIN opens", selectedGallery.insights?.pin_opens],
                            ["Downloads", selectedGallery.insights?.downloads], ["Visitors", selectedGallery.insights?.visitors]]
                            .map(([t, v]) => (
                              <div key={t} className="rounded-[16px] bg-[var(--ws-soft)] px-3 py-4 text-center">
                                <p className="font-serif text-[32px] leading-none">{v ?? 0}</p>
                                <p className="mt-1.5 text-[11px] font-bold uppercase tracking-wide text-[var(--ws-muted)]">{t}</p>
                              </div>))}
                        </div>
                        {!(selectedGallery.insights?.views) && (
                          <p className="mt-4 text-sm text-[var(--ws-muted)]">No views yet — share the link to start.</p>)}
                        {insightsVisitors.length === 0 && (
                          <p className="mt-4 text-sm text-[var(--ws-muted)]">No visitor details yet.</p>)}
                        {insightsVisitors.length > 0 && (
                          <ul className="mt-4 divide-y divide-[var(--ws-line)]">
                            {[...insightsVisitors].reverse().slice(0, 20).map((v, i) => (
                              <li key={i} className="flex flex-wrap gap-x-3 py-2.5 text-sm">
                                <span className="font-semibold">{v.name}</span>
                                <span className="text-[var(--ws-muted)]">{v.email || "—"} · {v.phone || "—"}</span>
                                {v.at && <span className="ml-auto text-[12px] text-[var(--ws-muted)]">{new Date(v.at).toLocaleDateString("en-IN", { day: "numeric", month: "short" })}</span>}
                              </li>))}
                          </ul>)}
                      </div>
                    )}
                    {galleryMedia.length > 0 && detailTab === "albums" && (
                      <SearchBar className="mt-3 max-w-sm [&_input]:border-transparent" id="media-search"
                        value={mediaSearch} onChange={setMediaSearch} shortcut={false}
                        placeholder="Search photos or folders…"
                        resultCount={visibleGalleryMedia.length}
                        totalCount={activeFolderFilter === "All" ? selectedCounts.total : albumCount(activeFolderFilter)} />
                    )}
                    {detailTab === "albums" && mediaSearch.trim() && searchedFolders.length > 0 && (
                      <FolderMatchChips
                        folders={searchedFolders.map((f) => {
                          const items = galleryMedia.filter((m) => (m.folder || "General") === f);
                          const coverItem = items.find((m) => m.media_type !== "video" && m.status === "ready" && !brokenPreviewIds.has(m.id) && (m.display_url || m.url)) || items.find((m) => m.media_type !== "video" && m.clean_url);
                          const albumCover = coverItem ? (coverItem.status === "ready" ? (coverItem.display_url || coverItem.url) : coverItem.clean_url) : null;
                          // Matching-album cards show the gallery DP first
                          // (admin-picked cover), album photo as fallback.
                          const dpCover = selectedGallery.cover_url
                            || (dpMedia && dpMedia.media_type !== "video" ? (dpMedia.display_url || dpMedia.url || dpMedia.clean_url) : null)
                            || galleryCoverUrl(selectedGallery.slug, selectedGallery.cover_version || selectedGallery.cover_media_id);
                          return {
                            name: f,
                            count: albumCount(f),
                            cover: albumCover || dpCover,
                            fallbackCover: coverItem?.clean_url || dpCover || null,
                          };
                        })}
                        onPick={(f) => { setGalleryFolderFilter(f); setMediaSearch(""); }} />
                    )}
                    {detailTab === "albums" && (
                      <div className="admin-scroll-fade -mx-2.5 mt-2 flex gap-2 overflow-x-auto px-2.5 pb-2 pt-1.5 [scroll-padding-inline:10px] sm:-mx-3 sm:px-3 sm:[scroll-padding-inline:12px]" aria-label="Albums">
                        {canEditGallery && (
                        <button type="button"
                          onClick={() => document.getElementById("new-album-name")?.focus()}
                          className="flex h-[68px] w-[118px] shrink-0 flex-col items-center justify-center gap-1 rounded-[8px] bg-[var(--ws-soft)] text-[12.5px] font-bold transition hover:bg-[var(--ws-card)]">
                          <IconPlus size={16}/> Create Album
                        </button>
                        )}
                        {galleryFoldersPresent.map((f) => {
                          const items = galleryMedia.filter((m) => (m.folder || "General") === f);
                          const meta = (selectedGallery.album_meta || {})[f] || {};
                          const cover = items.find((m) => m.id === meta.cover_media_id)
                            || items.find((m) => m.media_type !== "video" && m.status === "ready" && !brokenPreviewIds.has(m.id) && (m.display_url || m.url))
                            || items.find((m) => m.media_type !== "video" && m.clean_url);
                          const active = activeFolderFilter === f;
                          return (
                            <button key={f} type="button" aria-pressed={active}
                              onClick={() => { setGalleryFolderFilter(f); setDetailTab("albums"); setDiffuseNonce((n) => n + 1); }}
                              className={`relative block h-[76px] w-[152px] shrink-0 overflow-hidden rounded-[8px] text-left transition sm:w-[168px] ${active ? "ring-[3px] ring-[var(--admin-accent)] ring-offset-1 ring-offset-[var(--ws-ground)]" : "ring-1 ring-[var(--ws-line)] hover:ring-[var(--ws-accent)]"}`}>
                              <span className="relative block h-full [background:var(--ws-btn)]">
                                {cover && <CoverImage fit="contain" src={cover.status === "ready" ? (cover.display_url || cover.url) : cover.clean_url} fallbackSrc={cover.clean_url || null} />}
                                {meta.locked && (
                                  <span className="absolute right-2 top-2 flex items-center gap-1 rounded-full bg-[rgba(23,18,20,0.68)] px-2 py-0.5 text-[10.5px] font-bold text-white">
                                    <IconLock size={11}/> Locked
                                  </span>)}
                                <span className="absolute inset-x-0 bottom-0 bg-[linear-gradient(transparent,rgba(23,18,20,0.62))] px-2.5 pb-1.5 pt-5 [text-shadow:0_1px_4px_rgba(0,0,0,0.55)]">
                                  <span className="block break-words text-[11px] font-bold uppercase leading-tight tracking-wide text-white">{f}</span>
                                  <span className="block text-[11px] text-[rgba(255,255,255,0.85)]">{albumCount(f)} photo{albumCount(f) === 1 ? "" : "s"}</span>
                                </span>
                              </span>
                            </button>
                          );
                        })}
                        <span aria-hidden="true" className="w-1 shrink-0" />
                      </div>
                    )}
                    <div className={`mt-2 flex flex-wrap items-center gap-2 ${detailTab !== "albums" || !canEditGallery ? "hidden" : ""}`}>
                      <input id="new-album-name" value={newFolderName}
                        onChange={(e) => setNewFolderName(e.target.value)}
                        onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); handleCreateFolder(newFolderName); } }}
                        placeholder="New album name" aria-label="New empty folder name" maxLength={60}
                        className="min-h-[44px] min-w-0 flex-1 rounded-[10px] border border-[var(--ws-line)] bg-[var(--ws-soft2)] px-3 text-sm outline-none placeholder:text-[var(--ws-muted)] focus:border-[var(--ws-accent)] sm:max-w-[240px]" />
                      <button type="button" disabled={folderCreating || !newFolderName.trim()}
                        title={folderCreating ? "Creating album…" : !newFolderName.trim() ? "Enter an album name to create an album" : "Create album"}
                        onClick={() => handleCreateFolder(newFolderName)}
                        className="admin-primary-action min-h-[44px] rounded-[10px] px-3.5 text-sm font-bold text-[var(--ws-on-accent)] [background:var(--ws-btn)] transition">
                        {folderCreating ? "Creating…" : "+ Create album"}</button>
                    </div>

                    {wmEditingId && (() => {
                      const editing = galleryMedia.find((p) => p.id === wmEditingId);
                      const closeWm = requestCloseEditor;
                      const hasLegacyAdjust = editing?.edit && ((editing.edit.filter && editing.edit.filter !== "original") || editing.edit.brightness !== undefined && editing.edit.brightness !== 1 || editing.edit.contrast !== undefined && editing.edit.contrast !== 1 || editing.edit.saturation !== undefined && editing.edit.saturation !== 1 || editing.edit.rotate);
                      return (
                        <div className="admin-portal fixed inset-0 z-[80] flex items-center justify-center bg-[rgba(23,18,20,0.72)] p-3 sm:p-6" data-admin-theme={adminTheme} onClick={closeWm} role="dialog" aria-modal="true" aria-label="Crop photo">
                          <div className="relative flex h-[min(94dvh,100%)] max-h-[94dvh] w-full max-w-5xl flex-col overflow-hidden rounded-[24px] bg-[var(--admin-surface)] text-[var(--admin-text)] shadow-float md:h-[92dvh]" onClick={(e) => e.stopPropagation()}>
                            <button type="button" onClick={closeWm} aria-label="Close crop" className="absolute right-4 top-4 z-30 flex h-11 w-11 items-center justify-center rounded-full bg-[var(--admin-surface)] text-2xl leading-none shadow-float">×</button>
                            <div className="grid min-h-0 flex-1 grid-rows-[minmax(320px,58dvh)_minmax(0,1fr)] md:grid-cols-[minmax(0,1.5fr)_minmax(280px,0.75fr)] md:grid-rows-1">
                              <div className="relative flex min-h-0 items-center justify-center overflow-hidden bg-[var(--admin-soft)] p-4">
                                {previewSrc && previewStatus !== "error" ? (
                                  <div className="relative inline-block max-h-full max-w-full leading-none">
                                    <img key={previewSrc} src={previewSrc} alt={editing?.filename || "Photo preview"}
                                      onLoad={() => setPreviewStatus("ready")} onError={onPreviewError} draggable={false}
                                      className={`block h-auto max-h-[calc(58dvh-2rem)] w-auto max-w-full select-none object-contain transition-opacity duration-200 md:max-h-[calc(92dvh-2rem)] ${previewStatus === "loading" ? "opacity-40" : "opacity-100"}`} />
                                    <FreeCropOverlay crop={editParams.crop}
                                      onChange={(crop) => setEditParams((e) => ({ ...e, crop, aspect: "free", zoom: 1, pan_x: 0, pan_y: 0 }))} />
                                  </div>
                                ) : null}
                                {previewStatus === "loading" && (
                                  <p className="absolute inset-x-0 bottom-4 text-center text-[13px] font-semibold" role="status">
                                    <span className="inline-block animate-pulse rounded-full bg-[var(--admin-surface)] px-4 py-1.5 shadow-soft">Loading photo…</span>
                                  </p>
                                )}
                                {previewStatus === "error" && (
                                  <div className="px-6 text-center">
                                    <p className="font-serif text-[22px]">Preview could not load</p>
                                    <p className="mx-auto mt-2 max-w-sm text-sm leading-relaxed text-[var(--admin-muted)]">{editing?.processing_error || "The photo link may have expired. Retry fetches a fresh link — your crop is kept."}</p>
                                    <button type="button" onClick={retryPreview} className="mt-4 inline-flex min-h-[44px] items-center justify-center rounded-full bg-[var(--admin-primary-bg)] px-6 text-sm font-semibold text-[var(--admin-on-primary)]">Retry preview</button>
                                  </div>
                                )}
                              </div>
                              <div className="flex min-h-0 flex-col">
                                <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain p-6 sm:p-8">
                                  <p className="eyebrow">Crop</p>
                                  <h2 className="mt-2 break-all font-serif text-[26px] leading-tight">{editing?.filename || "Photo"}</h2>
                                  <p className="mt-3 text-sm leading-relaxed text-[var(--admin-muted)]">Drag the corners or edges, or drag inside the box to move it — like your phone gallery. No ratio buttons.</p>
                                  <div className="mt-5 rounded-[16px] bg-[var(--admin-soft)] px-4 py-3 text-[13px] leading-relaxed">
                                    <strong>Logo:</strong> {editing ? logoState(editing).label : ""}. Change it in Album Settings → Logo &amp; crop.
                                  </div>
                                  {hasLegacyAdjust && <p className="mt-4 text-[13px] leading-relaxed text-[var(--admin-muted)]">Existing saved adjustments on this photo stay unchanged.</p>}
                                  {previewNote && <p className="mt-4 rounded-[14px] bg-[var(--admin-soft)] px-4 py-3 text-[12.5px] font-medium leading-relaxed">{previewNote}</p>}
                                  <p className="mt-4 text-xs leading-relaxed text-[var(--admin-muted)]">Applying re-renders the delivered photo from the original. The original file stays untouched.</p>
                                </div>
                                <div className="relative z-10 shrink-0 border-t border-[var(--admin-line)] bg-[var(--admin-surface)] px-6 pb-[max(1rem,env(safe-area-inset-bottom))] pt-4 sm:px-8">
                                  {wmNote && <p className="mb-3 text-[13px] font-semibold text-[#1F9D63]" role="status">{wmNote}</p>}
                                  <div className="flex flex-col gap-2.5">
                                    <button type="button" onClick={handleApplyCrop} disabled={wmSaving} className="min-h-[48px] w-full rounded-full bg-[var(--admin-primary-bg)] px-4 py-3 text-sm font-bold text-[var(--admin-on-primary)] disabled:opacity-50">{wmSaving ? "Saving…" : "Apply crop"}</button>
                                    <div className="grid grid-cols-2 gap-2.5">
                                      <button type="button" onClick={handleResetCrop} disabled={wmSaving} className="min-h-[44px] rounded-full border border-[var(--admin-line)] px-4 py-2.5 text-sm font-bold disabled:opacity-50">Reset crop</button>
                                      <button type="button" onClick={closeWm} className="min-h-[44px] rounded-full border border-[var(--admin-line)] px-4 py-2.5 text-sm font-bold">Close</button>
                                    </div>
                                  </div>
                                </div>
                              </div>
                            </div>
                          </div>
                        </div>
                      );
                    })()}
                      {pendingUploadFiles && (
                        <UploadWatermarkPanel
                          files={pendingUploadFiles}
                          initial={lastWatermarkChoice || {
                            apply: true, opacity: 85,
                            size: logoSettings?.wm_default_size || 9,
                            position: logoSettings?.wm_default_position || "left",
                          }}
                          logoWhiteUrl={logoSettings?.wm_white_url || ""}
                          logoBlackUrl={logoSettings?.wm_black_url || ""}
                          contextLabel={activeFolderFilter || ""}
                          onCancel={() => setPendingUploadFiles(null)}
                          onConfirm={confirmGalleryUpload} />
                      )}
                    {albumLogoOpen && activeFolderFilter !== "All" && (
                      <AlbumLogoPanel album={activeFolderFilter} media={albumItems(activeFolderFilter)}
                        busyId={logoToggleBusyId} onClose={() => setAlbumLogoOpen(false)}
                        onToggleLogo={handleToggleLogo}
                        onApplyLogoSettings={handleApplyLogoSettings}
                        onCrop={(m) => { setAlbumLogoOpen(false); openWatermarkEditor(m); }} />
                    )}
                    {folderDelete && (
                      <div className="fixed inset-0 z-50 flex items-center justify-center bg-[rgba(23,18,20,0.72)] p-4"
                        role="dialog" aria-modal="true" aria-label={`Delete folder ${folderDelete.name}`}
                        onClick={() => !folderDelete.busy && setFolderDelete(null)}>
                        <div className="w-full max-w-md rounded-[28px] bg-ivory p-7 text-center shadow-float"
                          onClick={(e) => e.stopPropagation()}>
                          <p className="mx-auto flex h-14 w-14 items-center justify-center rounded-full bg-[#FDF1F1] text-[#B32626]"><IconTrash size={24} /></p>
                          <p className="mt-4 font-serif text-[24px] leading-tight text-ink">Delete “{folderDelete.name}” album?</p>
                          <p className="mt-2 text-sm leading-relaxed text-warmgrey">
                            {albumItems(folderDelete.name).length} photo{albumItems(folderDelete.name).length === 1 ? "" : "s"} in this album will be permanently deleted. To confirm, type the album name exactly:
                          </p>
                          <p className="mt-3 inline-block rounded-full bg-wine-soft px-4 py-1.5 font-mono text-sm font-bold tracking-wide text-wine">{folderDelete.name}</p>
                          <input autoFocus value={folderDelete.confirm}
                            onChange={(e) => setFolderDelete({ ...folderDelete, confirm: e.target.value, error: "" })}
                            placeholder={`Type ${folderDelete.name} here`} maxLength={60}
                            aria-label="Type folder name to confirm delete"
                            className={`${fieldCls} mt-4 w-full text-center`} style={{ color: PAPER }} />
                          <p className="mt-3 text-[12.5px] font-medium" style={{ color: folderDelete.confirm === folderDelete.name ? "#1E6B45" : MUTED }}>
                            {folderDelete.confirm === folderDelete.name
                              ? "✓ Name matches — you can delete now."
                              : "Delete button unlocks when the name matches."}
                          </p>
                          {folderDelete.error && <p className="mt-2 text-[13px] text-[#B32626]">{folderDelete.error}</p>}
                          <div className="mt-5 flex justify-center gap-2">
                            <button type="button" className={btnOutlineCls} disabled={folderDelete.busy}
                              onClick={() => setFolderDelete(null)}>Cancel</button>
                            <button type="button" disabled={folderDelete.busy || folderDelete.confirm !== folderDelete.name}
                              className="inline-flex min-h-[44px] items-center justify-center rounded-full bg-[#B3261E] px-6 py-2.5 text-sm font-semibold text-white disabled:opacity-40"
                              onClick={async () => {
                                setFolderDelete({ ...folderDelete, busy: true, error: "" });
                                try {
                                  const d = demoAdmin
                                    ? { folder: folderDelete.name, deleted: albumItems(folderDelete.name).length, folders: galleryFoldersPresent.filter((f) => f !== folderDelete.name) }
                                    : await deleteGalleryFolder(selectedGalleryId, folderDelete.name, folderDelete.confirm);
                                  // Instant remove; purge in background.
                                  setGalleryMedia((ms) => ms.filter((m) => (m.folder || "General") !== folderDelete.name));
                                  setFolderDelete(null);
                                  if (d.folders) setGalleries((gs) => gs.map((g) => g.id === selectedGalleryId ? { ...g, folders: d.folders } : g));
                                  setGalleryFolderFilter("All");
                                  if (demoAdmin || d.remaining === 0) {
                                    showAdminToast(`Deleted album ${d.folder} (${d.deleted} file(s)).`);
                                  } else {
                                    addDeleteJob({ key: `folder:${selectedGalleryId}:${d.folder}`,
                                      galleryId: selectedGalleryId, folder: d.folder, label: d.folder,
                                      total: d.total || d.deleted || 0, done: d.done || 0, percent: d.percent || 0 });
                                    showAdminToast(`Deleting album ${d.folder} in the background…`);
                                  }
                                  if (!demoAdmin) { refreshGallery(selectedGalleryId); refreshDuplicateReport(selectedGalleryId, true); }
                                } catch (e) {
                                  setFolderDelete((fd) => fd && { ...fd, busy: false, error: e.message });
                                }
                              }}>
                              {folderDelete.busy ? "Deleting…" : "Delete"}
                            </button>
                          </div>
                        </div>
                      </div>
                    )}
                    {detailTab === "albums" && (
                      <div className="mt-2 flex flex-wrap items-center gap-1.5">
                        <button type="button" aria-pressed={activeFolderFilter === "All"}
                          onClick={() => { setGalleryFolderFilter("All"); setDiffuseNonce((n) => n + 1); }}
                          className={`inline-flex min-h-[44px] items-center gap-2 rounded-[8px] px-3 text-sm font-semibold transition ${
                            activeFolderFilter === "All" ? "bg-[var(--ws-card)] shadow-soft ring-1 ring-[var(--ws-line)]" : "hover:bg-[var(--ws-soft)]"}`}>
                          All
                          <span className="rounded-[6px] bg-[var(--ws-soft)] px-1.5 py-0.5 text-[11px] font-bold">{selectedCounts.total}</span>
                        </button>
                        {activeFolderFilter !== "All" && (
                          <span className="text-sm font-semibold text-[var(--ws-muted)]">
                            {activeFolderFilter} · {albumCount(activeFolderFilter)}
                            {albumMetaFor(activeFolderFilter).locked ? " · Locked for guests" : ""}
                          </span>
                        )}
                      </div>
                    )}
                    {(galleryMedia.length > 0 || activeFolderFilter !== "All") && detailTab !== "insights" && (
                      <div className={`mt-2 flex flex-wrap items-center gap-x-1 gap-y-2 ${selectMode ? "sticky top-3 z-30 rounded-[20px] bg-[var(--ws-card)] p-3 shadow-float backdrop-blur-xl" : ""}`}>
                        {(() => { const tb = "inline-flex min-h-[44px] items-center gap-1.5 rounded-[8px] px-3 text-sm font-semibold transition hover:bg-[var(--ws-soft)]";
                          const tbOn = `${tb} admin-active`;
                          const toggleSelect = () => { const next = !selectMode; setSelectMode(next); setSelectedMedia([]); if (next) setBulkFolder(activeFolderFilter !== "All" ? activeFolderFilter : ""); };
                          return (<>
                        {canEditGallery && (visibleGalleryMedia.length > 0 || selectMode) && (<>
                        <button type="button" className={selectMode ? tbOn : tb} aria-pressed={selectMode} onClick={toggleSelect}>
                          {selectMode && <IconCheck size={15}/>} {selectMode ? "Done selecting" : "Select mode"}
                        </button>
                        <button type="button" className={rearrangeMode ? tbOn : tb} aria-pressed={rearrangeMode}
                          onClick={() => { setRearrangeIds(visibleGalleryMedia.map((m)=>m.id)); setRearrangeMode(!rearrangeMode); setSelectMode(false); }}>
                          Rearrange
                        </button>
                        </>)}
                        {visibleGalleryMedia.length > 0 && (
                        <Dropdown value={mediaSort} ariaLabel="Sort images in this album"
                          options={MEDIA_SORTS.map(([value, label]) => ({ value, label }))}
                          onChange={setMediaSort} buttonClassName="rounded-[10px]" className="shrink-0" />
                        )}
                        {canEditGallery && (() => {
                          const failedCount = folderFilteredMedia.filter(
                            (m) => m.status === "failed" && m.transient).length;
                          if (!retryAll) return null;
                          return (
                            <button type="button" disabled={!!retryAll} onClick={handleRetryAllFailed}
                              className="inline-flex min-h-[44px] items-center gap-1.5 rounded-full bg-[#B32626] px-4 text-sm font-bold text-white shadow-soft transition hover:brightness-110 disabled:opacity-70">
                              {`Auto-retrying ${retryAll.done}/${retryAll.total}…`}
                            </button>
                          );
                        })()}
                        <span className="relative ml-auto flex flex-wrap items-center justify-end gap-1">
                          <button type="button" className={tb} aria-haspopup="menu" aria-expanded={albumMenuOpen}
                            disabled={activeFolderFilter === "All"}
                            title={activeFolderFilter === "All" ? "Select an album first" : `Album menu for ${activeFolderFilter}`}
                            onClick={() => { setAlbumMenuOpen(!albumMenuOpen); setEditMenuOpen(false); }}>
                            Album Settings ▾
                          </button>
                          {activeFolderFilter === "All" && (
                            <span className="text-[12.5px] font-medium text-[var(--ws-muted)]">Select an album first</span>
                          )}
                          {albumMenuOpen && activeFolderFilter !== "All" && (
                            <span role="menu" aria-label={`Album menu for ${activeFolderFilter}`}
                              className="absolute right-0 top-full z-40 mt-1 block w-64 max-w-[calc(100vw-3rem)] overflow-hidden rounded-[16px] border border-hairline bg-white py-1.5 text-ink shadow-float">
                              {canEditGallery && (
                              <span className="flex min-h-[52px] items-center justify-between gap-3 px-4">
                                <span className="text-sm font-medium">Lock Album<span className="block text-[12px] font-normal text-warmgrey">Off = guests can see it</span></span>
                                <button type="button" role="switch"
                                  aria-checked={!!albumMetaFor(activeFolderFilter).locked}
                                  aria-label={`Lock album ${activeFolderFilter}`}
                                  onClick={() => handleAlbumLock(activeFolderFilter, !albumMetaFor(activeFolderFilter).locked)}
                                  className="relative h-11 w-14 shrink-0 rounded-full transition">
                                  <span aria-hidden="true" className={`absolute inset-x-1 top-1/2 h-7 -translate-y-1/2 rounded-full transition ${albumMetaFor(activeFolderFilter).locked ? "bg-wine" : "bg-[#D8CEC0]"}`} />
                                  <span className={`absolute top-1/2 h-5 w-5 -translate-y-1/2 rounded-full bg-white shadow transition-all ${albumMetaFor(activeFolderFilter).locked ? "left-[28px]" : "left-2"}`} />
                                </button>
                              </span>
                              )}
                              {canEditGallery && (
                              <button type="button" role="menuitem"
                                onClick={() => { setAlbumMenuOpen(false); setAlbumLogoOpen(true); }}
                                className="flex min-h-[44px] w-full items-center px-4 text-left text-sm font-semibold transition hover:bg-wine-soft">
                                Logo &amp; crop
                              </button>
                              )}
                              {(activeFolderFilter === "General" ? [
                                ["Share Album", () => { setAlbumMenuOpen(false); setAlbumShare(activeFolderFilter); }],
                                ["Download Album", () => handleDownloadAlbum(activeFolderFilter)],
                                ["Lightroom Copy List", () => handleLightRoomCopy(activeFolderFilter)],
                              ] : canEditGallery ? [
                                ["Rename Album", () => openDialog("rename", "album", activeFolderFilter)],
                                ["Share Album", () => { setAlbumMenuOpen(false); setAlbumShare(activeFolderFilter); }],
                                ["Download Album", () => handleDownloadAlbum(activeFolderFilter)],
                                ["Lightroom Copy List", () => handleLightRoomCopy(activeFolderFilter)],
                                ["Album Cover", () => openDialog("cover", "album")],
                              ] : [
                                ["Share Album", () => { setAlbumMenuOpen(false); setAlbumShare(activeFolderFilter); }],
                                ["Download Album", () => handleDownloadAlbum(activeFolderFilter)],
                                ["Lightroom Copy List", () => handleLightRoomCopy(activeFolderFilter)],
                              ]).map(([label, fn]) => (
                                <button key={label} type="button" role="menuitem" onClick={fn}
                                  className="flex min-h-[44px] w-full items-center px-4 text-left text-sm font-medium transition hover:bg-wine-soft">
                                  {label}
                                </button>
                              ))}
                              {canEditGallery && activeFolderFilter !== "General" && (
                              <button type="button" role="menuitem"
                                onClick={() => { setAlbumMenuOpen(false); setFolderDelete({ name: activeFolderFilter, confirm: "", busy: false, error: "" }); }}
                                className="flex min-h-[44px] w-full items-center px-4 text-left text-sm font-semibold text-[#B32626] transition hover:bg-[#FDF1F1]">
                                Delete Album
                              </button>
                              )}
                              {activeFolderFilter === "General" && (
                                <p className="px-4 py-2.5 text-[12.5px] leading-snug text-warmgrey">
                                  General is the built-in unfiled album — it can&apos;t be renamed or deleted. Move photos into a named album to organise them.
                                </p>
                              )}
                            </span>
                          )}
                        </span>
                        {activeFolderFilter !== "All" && albumMetaFor(activeFolderFilter).locked && (
                          <span className="inline-flex items-center gap-1.5 rounded-full bg-[var(--ws-soft)] px-3 py-1.5 text-[12.5px] font-bold">
                            <IconLock size={12}/> Locked for guests
                          </span>
                        )}
                          </>); })()}
                        {selectMode && (
                        <div className="flex w-full flex-col gap-2.5 pt-1">
                          <div className="flex flex-wrap items-center gap-2">
                          <span className="inline-flex items-center gap-1.5 rounded-full px-3 py-1.5 text-[12.5px] font-bold text-[var(--ws-on-accent)] [background:var(--ws-btn)]">
                            <IconCheck size={13} /> {selectedMedia.length} selected
                          </span>
                          <span className="hidden text-[12.5px] text-[var(--ws-muted)] lg:inline">Tap photos to select</span>
                          </div>
                          <Dropdown value={bulkFolder} ariaLabel="Move to folder"
                            placeholder="Move to… choose folder" className="w-full sm:max-w-[20rem]"
                            options={[...new Set([...GALLERY_FOLDERS.filter((f) => f !== "Custom…"), ...galleryFoldersPresent])]
                              .map((f) => f === "General" ? { value: "General", label: "General (unfiled)" } : f)}
                            onChange={(v) => setBulkFolder(v)} />
                          <div className="flex w-full gap-2.5">
                          <button type="button" aria-describedby="bulk-action-hint"
                            className="inline-flex min-h-[48px] flex-1 items-center justify-center rounded-full border px-5 py-2.5 text-sm font-bold transition disabled:cursor-not-allowed"
                            style={(bulkBusy || !selectedMedia.length || !bulkFolder)
                              ? { background: "var(--ws-soft2)", color: "var(--ws-muted)", borderColor: "var(--ws-line)" }
                              : { background: "var(--ws-btn)", color: "var(--ws-on-accent)", borderColor: "transparent" }}
                            disabled={bulkBusy || !selectedMedia.length || !bulkFolder}
                            onClick={async () => { if (demoBlocked("moving photos")) return; setBulkBusy(true); try { const d = await bulkGalleryMedia(selectedGalleryId, "move", selectedMedia, bulkFolder); setSelectedMedia([]); setGalleries((prev) => prev.map((g) => g.id === selectedGalleryId ? applyGalleryCounts(g, d) : g)); refreshGallery(selectedGalleryId); showAdminToast(`Moved to ${bulkFolder}.`); } catch (e) { setError(e.message); } finally { setBulkBusy(false); } }}>
                            Move</button>
                          <button type="button" aria-describedby="bulk-action-hint"
                            className="inline-flex min-h-[48px] flex-1 items-center justify-center rounded-full border px-5 py-2.5 text-sm font-bold transition disabled:cursor-not-allowed"
                            disabled={bulkBusy || !selectedMedia.length}
                            style={{ background: "var(--ws-soft2)", color: wsTheme.dark ? "#FF9A94" : "#B32626", borderColor: wsTheme.dark ? "rgba(255,154,148,0.45)" : "rgba(179,38,38,0.35)" }}
                            onClick={() => setConfirmDialog({
                              title: `Delete ${selectedMedia.length} file${selectedMedia.length === 1 ? "" : "s"}?`,
                              body: "The selected photos/videos will be permanently removed from this gallery.",
                              confirmLabel: "Delete selected",
                              onConfirm: async () => {
                                setConfirmDialog((d) => d && { ...d, busy: true, error: "" });
                                setBulkBusy(true);
                                if (demoBlocked("deleting photos")) { setConfirmDialog(null); return; }
                                try { const ids = [...selectedMedia]; const d = await bulkGalleryMedia(selectedGalleryId, "delete", ids); const gone = new Set(d.deleted_ids?.length ? d.deleted_ids : ids); gone.forEach((id) => deletedMediaIdsRef.current.add(id)); setGalleryMedia((prev) => prev.filter((m) => !gone.has(m.id))); if (Array.isArray(d.reupload_files)) setReuploadFiles(d.reupload_files); setGalleries((prev) => prev.map((g) => g.id === selectedGalleryId ? applyGalleryCounts(g, d) : g)); setSelectedMedia([]); refreshGallery(selectedGalleryId); refreshDuplicateReport(selectedGalleryId, true); setConfirmDialog(null); }
                                catch (e) { setConfirmDialog((d) => d && { ...d, busy: false, error: e.message }); }
                                finally { setBulkBusy(false); }
                              },
                            })}>
                            Delete selected</button>
                          </div>
                          <p id="bulk-action-hint" className="text-[12.5px] leading-snug text-[var(--ws-muted)]">
                            {!selectedMedia.length ? "Tap photos to select them, then choose a folder to Move or Delete selected." : !bulkFolder ? "Choose a folder above to enable Move." : `Ready — Move ${selectedMedia.length} selected to ${bulkFolder}, or Delete selected.`}
                          </p>
                        </div>)}
                      </div>
                    )}
                    {rearrangeMode && detailTab !== "insights" ? (
                      <section aria-label="Rearrange photos" className="mt-3">
                        <div className="flex items-center gap-2">
                          <p className="min-w-0 flex-1 break-words text-xs font-semibold text-[var(--admin-text)]">Galleries / {selectedGallery.name} / {activeFolderFilter}</p>
                          <button type="button" className="min-h-[44px] shrink-0 rounded-[8px] border border-[var(--admin-line)] bg-[var(--admin-surface)] px-3 text-sm font-bold text-[var(--admin-text)]" onClick={()=>setRearrangeMode(false)}>Cancel</button>
                          <button type="button" disabled={rearrangeBusy} className="min-h-[44px] shrink-0 rounded-[8px] bg-[var(--admin-primary-bg)] px-4 text-sm font-bold text-[var(--admin-on-primary)] disabled:opacity-50"
                            onClick={async()=>{ if(demoBlocked("rearranging photos")){setRearrangeMode(false);return;} setRearrangeBusy(true); try{ await reorderGalleryMedia(selectedGalleryId,rearrangeIds); const rank=new Map(rearrangeIds.map((id,i)=>[id,i])); setGalleryMedia((prev)=>[...prev].sort((a,b)=>(rank.get(a.id)??9999)-(rank.get(b.id)??9999))); setRearrangeMode(false); showAdminToast("Order saved."); }catch(e){setError(e.message);}finally{setRearrangeBusy(false);} }}>
                            {rearrangeBusy?"Saving…":"Save Changes"}
                          </button>
                        </div>
                        <div className="mt-3 grid grid-cols-2 gap-2 min-[480px]:grid-cols-3 sm:grid-cols-5 lg:grid-cols-8 xl:grid-cols-10">
                          {rearrangeIds.map((id,index)=>{ const m=visibleGalleryMedia.find((x)=>x.id===id); if(!m)return null; const move=(to)=>setRearrangeIds((prev)=>{const next=[...prev]; const [x]=next.splice(index,1); next.splice(Math.max(0,Math.min(next.length,to)),0,x); return next;}); return (
                            <div key={id} draggable onDragStart={()=>{dragMediaIdRef.current=id;}} onDragOver={(e)=>e.preventDefault()} onDrop={(e)=>{e.preventDefault(); const from=rearrangeIds.indexOf(dragMediaIdRef.current); if(from>=0&&from!==index){const next=[...rearrangeIds]; const [x]=next.splice(from,1); next.splice(index,0,x); setRearrangeIds(next);}}}
                              className="overflow-hidden rounded-[8px] bg-[var(--admin-surface)] ring-1 ring-[var(--admin-line)]">
                              {m.media_type==="video" ? <video src={videoThumbSrc(m)} poster={videoPoster(m)} muted playsInline preload="metadata" className="aspect-[3/4] w-full bg-[var(--admin-hover)] object-contain"/> :
                                (m.display_url||m.url) ? <img src={m.display_url||m.url} alt="" loading="lazy" decoding="async" className="aspect-[3/4] w-full bg-[var(--admin-hover)] object-contain"/> :
                                <div className="flex aspect-[3/4] items-center justify-center p-2 text-center text-[11px] text-[var(--ws-muted)]">{m.status}</div>}
                              <div className="flex items-center gap-1 p-1">
                                <span title={m.filename} className="min-w-0 flex-1 break-all text-[11px] font-semibold leading-tight text-[var(--admin-text)]">{m.filename}</span>
                                <button type="button" aria-label={`Move ${m.filename} earlier`} disabled={index===0} onClick={()=>move(index-1)} className="flex h-11 w-9 shrink-0 items-center justify-center rounded-[6px] bg-[var(--admin-soft)] text-lg font-bold text-[var(--admin-text)] hover:bg-[var(--admin-hover)] disabled:opacity-30">‹</button>
                                <button type="button" aria-label={`Move ${m.filename} later`} disabled={index===rearrangeIds.length-1} onClick={()=>move(index+1)} className="flex h-11 w-9 shrink-0 items-center justify-center rounded-[6px] bg-[var(--admin-soft)] text-lg font-bold text-[var(--admin-text)] hover:bg-[var(--admin-hover)] disabled:opacity-30">›</button>
                              </div>
                            </div>);})}
                        </div>
                      </section>
                    ) : detailTab === "insights" ? null : galleryLoading && galleryMedia.length === 0 ? (
                      <div aria-label="Loading photos" className="mt-3 grid grid-cols-3 gap-2 sm:grid-cols-5 lg:grid-cols-7">{[1.25,.75,1.4,1,.8,1.3,.9,1.2,.7,1.35,1,.85,1.25,.75].map((r,i)=><div key={i} className="reference-skeleton rounded-[8px]" style={{aspectRatio:`1 / ${r}`}}/>)}</div>
                    ) : (
                      <>
                        {addAlbumMenuOpen && activeFolderFilter === "All" && (
                          <div role="menu" aria-label="Choose album to add photos into"
                            className="mt-4 max-w-sm rounded-[14px] border border-[var(--ws-line)] bg-[var(--ws-card)] p-2 shadow-float">
                            <p className="px-2 py-1.5 text-[12px] font-bold">Add photos into…</p>
                            {["General", ...galleryFoldersPresent.filter((f) => f !== "General")].map((f) => (
                              <button key={f} type="button" role="menuitem"
                                className="flex min-h-[44px] w-full items-center rounded-[10px] px-2 text-left text-sm font-semibold hover:bg-[var(--ws-soft)]"
                                onClick={() => {
                                  setAddAlbumMenuOpen(false);
                                  setGalleryFolderFilter(f);
                                  showAdminToast(`Adding into ${f === "General" ? "General (unfiled)" : f} — pick your files.`);
                                  setTimeout(() => uploadInputRef.current?.click(), 80);
                                }}>
                                {f === "General" ? "General (unfiled)" : f}
                              </button>
                            ))}
                            <button type="button" className="flex min-h-[44px] w-full items-center px-2 text-sm text-[var(--ws-muted)]"
                              onClick={() => setAddAlbumMenuOpen(false)}>Cancel</button>
                          </div>
                        )}
                      {canEditGallery && duplicateReport && (duplicateReport.group_count > 0 || !duplicateReport.complete) && (
                        <div role="status" className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-[14px] border border-[var(--admin-line)] bg-[var(--admin-soft)] px-4 py-3 text-sm text-[var(--admin-text)]">
                          <span className="min-w-[min(100%,260px)] flex-1 break-words">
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
                              refreshDuplicateReport(selectedGalleryId);
                            }}
                            className="inline-flex min-h-[44px] items-center rounded-full bg-wine px-4 text-[12px] font-bold text-white"
                          >
                            Review duplicates
                          </button>
                        </div>
                      )}
                      {failedMedia.length > 0 && (
                        <div role="alert" className="relative mt-4 rounded-[14px] border border-[#E5B4B4] bg-[#FDF0F0] py-3 pl-4 pr-14 text-sm leading-relaxed text-[#7A1F1F]">
                          <strong>Please re-upload {failedMedia.length} photo{failedMedia.length === 1 ? "" : "s"}:</strong>{" "}
                          <span className="break-words">{failedMedia.map((m) => m.filename).join(", ")}</span>
                          {canEditGallery && (
                            <span className="mt-2 flex flex-wrap gap-2">
                              {failedMedia.map((entry, i) => {
                                const row = galleryMedia.find((m) =>
                                  m.status === "failed" &&
                                  m.filename === entry.filename &&
                                  (m.folder || "") === (entry.folder || ""));
                                return row ? (
                                  <button key={`${entry.filename}-${entry.folder}-${i}`}
                                    type="button"
                                    onClick={() => handleDeleteGalleryItem(row)}
                                    aria-label={`Delete failed photo ${entry.filename}`}
                                    className="min-h-[44px] rounded-full border border-[rgba(214,69,69,0.45)] bg-white px-3 text-[12px] font-bold text-[#B32626]">
                                    Delete {entry.filename}
                                  </button>
                                ) : null;
                              })}
                            </span>
                          )}
                          {canEditGallery && (
                            <button type="button" aria-label="Dismiss re-upload notice"
                              title="Dismiss re-upload notice"
                              disabled={reuploadDismissBusy}
                              onClick={dismissReuploadNotice}
                              className="absolute right-1 top-1 flex h-11 w-11 items-center justify-center rounded-full text-[#7A1F1F] transition hover:bg-[#F7DADA] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#B32626] disabled:opacity-50">
                              <IconX size={18} />
                            </button>
                          )}
                        </div>
                      )}
                      {mediaLoadProgress && !mediaLoadProgress.complete && (
                        <p role="status" className="mt-4 text-[12.5px] font-semibold text-[var(--ws-muted)]">
                          Loading photos… {mediaLoadProgress.loaded} of {mediaLoadProgress.total} — loaded photos are ready to open.
                        </p>
                      )}
                      {mediaLoadError && (
                        <div role="alert" className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-[14px] border border-[#E5B4B4] bg-[#FDF0F0] px-4 py-3 text-sm text-[#7A1F1F]">
                          <span className="min-w-[min(100%,260px)] flex-1">{mediaLoadError}</span>
                          <button type="button"
                            onClick={() => refreshGallery(selectedGalleryId)}
                            className="inline-flex min-h-[44px] items-center rounded-full bg-wine px-4 text-[12px] font-bold text-white">
                            Retry loading photos
                          </button>
                        </div>
                      )}
                      <MasonryGrid
                        animate={!galleryUploading}
                        breakpoints={[[1536, 7], [1280, 6], [1024, 5], [640, 4], [0, 2]]}
                        key={`grid-${diffuseNonce}`}
                        animateKey={`${selectedGalleryId || ""}|${activeFolderFilter}|${detailTab}|${mediaSort}|${diffuseNonce}`}
                        heights={[...(canEditGallery ? [1.25] : []), ...pagedGalleryMedia.map((m) => (m.status === "failed" || m.status === "processing" || m.status === "uploaded") && !(m.thumb_url || m.display_url || m.url) ? 1.25 : mediaHeightRatio(m, mediaRatios))]}
                        className={`mt-4 rounded-[18px] transition ${addDragOver ? "outline-dashed outline-2 outline-offset-4 outline-[var(--ws-accent)]" : ""}`}
                        onDragEnter={(e) => {
                          if (!canEditGallery || ![...(e.dataTransfer?.types || [])].includes("Files")) return;
                          e.preventDefault();
                          addDragDepthRef.current += 1;
                          setAddDragOver(true);
                        }}
                        onDragOver={(e) => {
                          if (!canEditGallery || ![...(e.dataTransfer?.types || [])].includes("Files")) return;
                          e.preventDefault();
                          e.dataTransfer.dropEffect = "copy";
                        }}
                        onDragLeave={() => {
                          addDragDepthRef.current = Math.max(0, addDragDepthRef.current - 1);
                          if (!addDragDepthRef.current) setAddDragOver(false);
                        }}
                        onDrop={(e) => {
                          if (!canEditGallery || !e.dataTransfer?.files?.length) return;
                          e.preventDefault();
                          addDragDepthRef.current = 0;
                          setAddDragOver(false);
                          handleGalleryFiles(e.dataTransfer.files);
                        }}
                      >
                        {canEditGallery && (
                        <button type="button"
                          aria-label={`Add photos or videos into ${uploadAlbumLabel}. Tap to browse, or drag and drop files here.`}
                          onClick={() => {
                            if (activeFolderFilter === "All" && galleryFoldersPresent.length > 0) {
                              setAddAlbumMenuOpen((v) => !v); return;
                            }
                            uploadInputRef.current?.click();
                          }}
                          className={`flex aspect-[4/5] w-full flex-col items-center justify-center gap-1.5 rounded-[10px] border border-dashed p-2 text-center transition sm:gap-2 sm:p-3 ${addDragOver ? "border-[var(--ws-accent)] bg-[var(--ws-soft)]" : "border-[var(--ws-line)] bg-[var(--ws-soft2)] hover:bg-[var(--ws-soft)]"}`}>
                          <IconPlus size={26}/>
                          <span className="text-[12px] font-bold sm:text-sm">{addDragOver ? "Drop to add" : "Add Photos"}</span>
                          <span className="whitespace-pre-line text-[10px] leading-snug text-[var(--ws-muted)] sm:text-[12px]">
                            {addDragOver ? `into ${uploadAlbumLabel}` : activeFolderFilter === "All" ? "Tap to choose an album first\n(drop goes to General)" : `Tap or drop photos & videos\ninto ${uploadAlbumLabel}`}
                          </span>
                        </button>
                        )}
                        {pagedGalleryMedia.map((m, mediaIdx) => (
                          <div
                            key={m.id}
                            className={`group relative overflow-hidden rounded-[10px] ${isWebKitLike() ? "" : "[contain-intrinsic-size:auto_280px] [content-visibility:auto]"}`}
                          >
                            {m.media_type !== "video" && ((m.status === "failed" && !(m.thumb_url || m.display_url || m.url)) || (!(m.thumb_url || m.display_url || m.url) && m.status !== "processing" && m.status !== "uploaded")) ? (
                              <div className="flex aspect-[4/5] w-full flex-col items-center justify-center gap-2 rounded-[10px] bg-[#FDF0F0] px-3 text-center">
                                <span className="text-sm font-bold text-[#B32626]">{m.needs_reupload ? "Please re-upload this photo" : "Preview failed"}</span>
                                <span className="max-w-full truncate text-xs" style={{ color: "var(--ws-muted)" }}>{m.filename}</span>
                                {m.processing_error && <span className="line-clamp-3 text-[11px] leading-snug text-[#8A4B4B]">{m.processing_error}</span>}
                                {canEditGallery && (
                                <span className="flex flex-wrap justify-center gap-2">
                                  <button type="button" disabled={reprocessingId === m.id} onClick={() => handleReprocess(m)}
                                    className="min-h-[44px] rounded-full bg-wine px-4 text-[13px] font-bold text-ivory disabled:opacity-50">
                                    {reprocessingId === m.id ? "Retrying…" : "Retry processing"}
                                  </button>
                                  <button type="button" onClick={() => handleDeleteGalleryItem(m)}
                                    aria-label={`Delete failed photo ${m.filename}`}
                                    className="min-h-[44px] rounded-full border border-[rgba(214,69,69,0.45)] bg-white px-4 text-[13px] font-bold text-[#B32626]">
                                    Delete
                                  </button>
                                </span>
                                )}
                              </div>
                            ) : (m.status === "processing" || m.status === "uploaded") && !(m.thumb_url || m.display_url || m.url) ? (
                              <div
                                className="flex aspect-[4/5] w-full flex-col items-center justify-center gap-1 rounded-[10px] px-3 text-center"
                                style={{ backgroundColor: "#FAF7F2" }}
                              >
                                <span className="max-w-full truncate text-xs" style={{ color: "var(--ws-muted)" }}>
                                  {m.filename}
                                </span>
                                <span className="text-[11px] font-bold uppercase tracking-wide text-wine">
                                  {m.status === "uploaded" ? "Uploaded · processing" : "Processing"}
                                </span>
                                {canEditGallery && (
                                  <button type="button"
                                    onClick={() => handleDeleteGalleryItem(m)}
                                    aria-label={`Delete processing photo ${m.filename}`}
                                    className="mt-1 min-h-[44px] rounded-full border border-[rgba(214,69,69,0.45)] bg-[#FDF1F1] px-4 text-[12px] font-bold text-[#B32626]">
                                    Delete
                                  </button>
                                )}
                              </div>
                            ) : m.media_type === "video" ? (
                              <video
                                tabIndex={0}
                                role="button"
                                aria-label={`${selectMode ? "Select" : "Open"} video ${m.filename}`}
                                onKeyDown={(e) => {
                                  if (e.key !== "Enter" && e.key !== " ") return;
                                  e.preventDefault();
                                  if (selectMode) setSelectedMedia((sel) => sel.includes(m.id) ? sel.filter((x) => x !== m.id) : [...sel, m.id]);
                                  else setViewerIndex(mediaIdx);
                                }}
                                onClick={() => selectMode
                                  ? setSelectedMedia((sel) => sel.includes(m.id) ? sel.filter((x) => x !== m.id) : [...sel, m.id])
                                  : setViewerIndex(mediaIdx)}
                                src={videoThumbSrc(m)}
                                poster={videoPoster(m)}
                                preload="metadata"
                                muted
                                playsInline
                                className="block aspect-[4/3] h-auto min-h-[80px] w-full cursor-pointer bg-[var(--admin-hover)] object-cover outline-none focus-visible:ring-4 focus-visible:ring-[var(--ws-accent)]"
                              />
                            ) : (
                              <ResponsivePhoto
                                item={brokenPreviewIds.has(m.id) && m.clean_url
                                  ? { thumb_url: m.clean_url }
                                  : m}
                                tabIndex={0}
                                role="button"
                                ariaLabel={`${selectMode ? "Select" : "Open"} photo ${m.filename}`}
                                ariaPressed={selectMode ? selectedMedia.includes(m.id) : undefined}
                                onKeyDown={(e) => {
                                  if (e.key !== "Enter" && e.key !== " ") return;
                                  e.preventDefault();
                                  if (selectMode) setSelectedMedia((sel) => sel.includes(m.id) ? sel.filter((x) => x !== m.id) : [...sel, m.id]);
                                  else setViewerIndex(mediaIdx);
                                }}
                                onClick={() => selectMode
                                  ? setSelectedMedia((sel) => sel.includes(m.id) ? sel.filter((x) => x !== m.id) : [...sel, m.id])
                                  : setViewerIndex(mediaIdx)}
                                alt={m.filename}
                                width={m.width || undefined}
                                height={m.height || undefined}
                                onLoad={(e) => learnMediaRatio(m, e)}
                                style={brokenPreviewIds.has(m.id) ? undefined : { aspectRatio: `1 / ${mediaHeightRatio(m, mediaRatios)}` }}
                                onError={() => handlePreviewError(m)}
                                className={`block w-full cursor-pointer bg-[var(--admin-hover)] object-contain outline-none focus-visible:ring-4 focus-visible:ring-[var(--ws-accent)] ${brokenPreviewIds.has(m.id) ? "aspect-[4/3] min-h-[80px]" : "h-auto min-h-[80px]"}`}
                              />
                            )}
                            {selectMode && (
                              <button type="button" aria-label={`Select ${m.filename}`}
                                onClick={() => setSelectedMedia((sel) => sel.includes(m.id) ? sel.filter((x) => x !== m.id) : [...sel, m.id])}
                                className="absolute left-3 top-3 z-10 flex h-11 w-11 items-center justify-center rounded-full text-sm font-bold text-white"
                                style={{ backgroundColor: selectedMedia.includes(m.id) ? "var(--ws-accent)" : "rgba(23,18,20,0.55)" }}>
                                {selectedMedia.includes(m.id) ? "✓" : ""}
                              </button>
                            )}
                            {m.media_type !== "video" && m.status === "failed" && !m.transient && (brokenPreviewIds.has(m.id) || m.preview_fallback === "original") && (
                              <span className="absolute bottom-2 left-2 z-20 flex max-w-[calc(100%-16px)] flex-wrap items-center gap-1.5">
                                <span className="max-w-full truncate rounded-full bg-[#B32626] px-2 py-0.5 text-[10px] font-bold text-white" title={m.processing_error || "Watermarked preview missing — showing original"}>
                                  {m.needs_reupload ? "Re-upload needed" : "Preview missing · original"}
                                </span>
                                {canEditGallery && (
                                <button type="button" disabled={reprocessingId === m.id} onClick={() => handleReprocess(m)}
                                  className="min-h-[44px] rounded-full bg-white px-3 text-[11px] font-bold text-wine shadow-float disabled:opacity-50">
                                  {reprocessingId === m.id ? "Retrying…" : "Retry"}
                                </button>
                                )}
                              </span>
                            )}
                            {canEditGallery && (m.local_preview ||
                              (m.status === "failed" &&
                               (m.thumb_url || m.display_url || m.url))) && (
                              <button type="button"
                                onClick={() => handleDeleteGalleryItem(m)}
                                aria-label={`Delete ${m.status} photo ${m.filename}`}
                                className="absolute bottom-2 right-2 z-20 min-h-[44px] rounded-full border border-[rgba(214,69,69,0.45)] bg-white px-3 text-[11px] font-bold text-[#B32626] shadow-float">
                                Delete
                              </button>
                            )}
                            {m.media_type === "video" && m.status !== "processing" && (
                              <span
                                aria-hidden="true"
                                className="absolute bottom-2 left-2 flex h-7 w-7 items-center justify-center rounded-full text-[11px] text-white"
                                style={{ backgroundColor: "rgba(23,18,20,0.72)" }}
                              >
                                ▶
                              </span>
                            )}
                            {m.id === selectedGallery.cover_media_id && (
                              <span
                                className="absolute bottom-10 left-2 z-20 rounded-full px-2 py-0.5 text-[11px] font-bold text-white shadow"
                                style={{ background: "var(--ws-btn)", color: "var(--ws-on-accent)" }}
                              >
                                Cover ✓
                              </span>
                            )}
                            <button
                              type="button"
                              onClick={() => setMenuItem(m)}
                              aria-label={`Settings for ${m.filename}`}
                              title="Photo settings"
                              className="absolute right-2 top-2 flex h-11 w-11 items-center justify-center rounded-full text-base font-bold leading-none text-white transition hover:opacity-90 focus-visible:opacity-100 sm:opacity-0 sm:group-hover:opacity-100"
                              style={{ backgroundColor: "rgba(23,18,20,0.72)" }}
                            >
                              ⋯
                            </button>
                          </div>
                        ))}
                      </MasonryGrid>
                      {visibleGalleryMedia.length > pagedGalleryMedia.length && (
                        <div className="mt-4 text-center">
                          <button type="button"
                            onClick={() => setGridShown((n) => n + 60)}
                            className="min-h-[44px] rounded-full border border-[var(--ws-line)] bg-[var(--ws-card)] px-5 text-sm font-bold">
                            Show more ({visibleGalleryMedia.length - pagedGalleryMedia.length} remaining)
                          </button>
                        </div>
                      )}
                      </>
                    )}
                    {detailTab !== "insights" && !galleryLoading && !mediaLoadError && !(mediaLoadProgress && !mediaLoadProgress.complete) && visibleGalleryMedia.length === 0 && (
                      <div className="py-6 text-center">
                        <p className="text-sm text-[var(--ws-muted)]">
                          {mediaSearch.trim()
                            ? `No photo or folder matches “${mediaSearch}”.`
                            : detailTab === "videos"
                              ? "No videos in this gallery yet."
                              : galleryMedia.length === 0
                                ? "Nothing here yet — tap Add Photos or drop files on it."
                                : `Album "${activeFolderFilter}" is empty${canEditGallery ? " — tap Add Photos or drop files on it" : ""}.`}
                        </p>
                        {mediaSearch.trim() && (
                          <button type="button" onClick={() => setMediaSearch("")}
                            className="mt-3 inline-flex min-h-[44px] items-center rounded-full border border-[var(--ws-line)] bg-[var(--ws-card)] px-4 text-sm font-semibold">
                            Clear search
                          </button>
                        )}
                      </div>
                    )}
                    <input ref={uploadInputRef} type="file" multiple accept={GALLERY_UPLOAD_ACCEPT} className="hidden"
                      aria-hidden="true" tabIndex={-1}
                      onChange={(e) => { handleGalleryFiles(e.target.files); e.target.value = ""; }} />
                    {detailTab !== "insights" && canEditGallery && (galleryUploading || galleryNote) && (
                    <div className="sticky bottom-3 z-30 mt-4 rounded-[20px] border border-[var(--ws-line)] bg-[var(--ws-card)] p-3 shadow-float backdrop-blur-xl sm:p-4">
                      {galleryUploading && galleryProgress && (() => {
                        const p = galleryProgress;
                        const frac = p.totalBytes > 0 ? p.loadedBytes / p.totalBytes : p.total > 0 ? p.done / p.total : 0;
                        const pct = Math.min(100, Math.round(frac * 100));
                        const R = 26, C = 2 * Math.PI * R;
                        return (
                          <div className="flex items-center gap-4 rounded-[18px] border border-[var(--ws-line)] bg-[var(--ws-soft2)] p-4" aria-live="polite">
                            <span className="relative h-[64px] w-[64px] shrink-0">
                              <svg viewBox="0 0 64 64" className="h-full w-full -rotate-90">
                                <circle cx="32" cy="32" r={R} fill="none" strokeWidth="6" style={{stroke:"var(--ws-soft)"}} />
                                <circle cx="32" cy="32" r={R} fill="none" strokeWidth="6" strokeLinecap="round"
                                  strokeDasharray={C} strokeDashoffset={C - (C * pct) / 100}
                                  className="transition-[stroke-dashoffset] duration-300 ease-out"
                                  style={{stroke:"var(--ws-accent)"}} />
                              </svg>
                              <span className="absolute inset-0 flex items-center justify-center font-serif text-[17px]" style={{color:"var(--ws-text)"}}>{pct}%</span>
                            </span>
                            <div className="min-w-0 flex-1">
                              <p className="text-sm font-bold" style={{ color: "var(--ws-text)" }}>
                                {p.done} of {p.total} files uploaded{queuedUploadCount ? ` · ${queuedUploadCount} queued` : ""}
                              </p>
                              {p.fileName && (
                                <p className="mt-0.5 truncate text-xs" style={{ color: "var(--ws-muted)" }}>{p.fileName}</p>
                              )}
                              <div className="mt-2.5 h-2 overflow-hidden rounded-full bg-[var(--ws-soft)]">
                                <div className="h-full rounded-full transition-[width] duration-300 ease-out"
                                  style={{ width: `${pct}%`, background: "var(--ws-btn)" }} />
                              </div>
                            </div>
                            <button type="button" onClick={cancelGalleryUpload}
                              className="min-h-[44px] shrink-0 rounded-full border border-[rgba(214,69,69,0.45)] bg-[#FDF1F1] px-4 text-[13px] font-bold text-[#B32626] transition hover:bg-[#FBE4E4]">
                              Cancel
                            </button>
                          </div>
                        );
                      })()}
                      {galleryNote && (
                        <div className="animate-rise mt-3 flex items-center gap-3 rounded-[18px] border border-[rgba(31,157,99,0.35)] bg-[linear-gradient(120deg,#E7F4EC,#F2F9F4)] px-4 py-3" role="status">
                          <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-[#1F9D63] text-white shadow-[0_6px_16px_-6px_rgba(31,157,99,0.8)]">
                            <IconCheck size={16} />
                          </span>
                          <p className="min-w-0 flex-1 text-sm font-semibold text-[#1E6B45]">{galleryNote}</p>
                          <button type="button" onClick={() => setGalleryNote("")} aria-label="Dismiss"
                            className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full text-[#1E6B45] transition hover:bg-[rgba(31,157,99,0.14)]">
                            <IconX size={15} />
                          </button>
                        </div>
                      )}
                    </div>
                    )}
                    {menuItem &&
                      createPortal(
                        <div
                          className="admin-portal fixed inset-0 z-[9998] flex items-end justify-center sm:items-center" data-admin-theme={adminTheme}
                          role="dialog"
                          aria-modal="true"
                          aria-label="Photo settings"
                          onClick={() => setMenuItem(null)}
                          style={{ backgroundColor: "rgba(23,18,20,0.45)" }}
                        >
                          <div
                            className="w-full max-w-[420px] overflow-hidden rounded-t-[24px] bg-ivory shadow-float sm:rounded-[24px]"
                            onClick={(e) => e.stopPropagation()}
                          >
                            <div className="flex items-center gap-3 px-5 pb-3 pt-5">
                              {menuItem.media_type === "video" && menuItem.url ? (
                                <video
                                  src={videoThumbSrc(menuItem)}
                                  poster={videoPoster(menuItem)}
                                  preload="metadata"
                                  muted
                                  playsInline
                                  className="h-12 w-12 shrink-0 rounded-[12px] object-cover"
                                />
                              ) : menuItem.media_type !== "video" &&
                                (menuItem.display_url || menuItem.url) ? (
                                <img
                                  src={menuItem.clean_url && (menuItem.status !== "ready" || brokenPreviewIds.has(menuItem.id)) ? menuItem.clean_url : (menuItem.display_url || menuItem.url)}
                                  alt=""
                                  className="h-12 w-12 shrink-0 rounded-[12px] object-cover"
                                />
                              ) : null}
                              <div className="min-w-0">
                                <p className="truncate text-sm font-bold" style={{ color: PAPER }}>
                                  {menuItem.filename}
                                </p>
                                <p className="text-xs" style={{ color: MUTED }}>
                                  {menuItem.media_type === "video" ? "Video" : "Photo"}
                                  {menuItem.id === selectedGallery.cover_media_id
                                    ? " · Current cover"
                                    : ""}
                                </p>
                              </div>
                              <button
                                type="button"
                                aria-label="Close settings"
                                onClick={() => setMenuItem(null)}
                                className="ml-auto flex h-11 w-11 shrink-0 items-center justify-center rounded-full text-lg leading-none"
                                style={{ backgroundColor: "rgba(23,18,20,0.06)", color: PAPER }}
                              >
                                ×
                              </button>
                            </div>
                            <div className="px-3 pb-3">
                              {canEditGallery && menuItem.id !== selectedGallery.cover_media_id &&
                                (menuItem.display_url || menuItem.url) && (
                                  <button
                                    type="button"
                                    disabled={coverSaving}
                                    onClick={() => {
                                      handleSetCover(menuItem.id);
                                      setMenuItem(null);
                                    }}
                                    className="flex w-full items-center gap-3 rounded-[16px] px-3 py-3.5 text-left transition hover:bg-[rgba(82,19,36,0.06)] disabled:opacity-50"
                                  >
                                    <span aria-hidden="true" className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full text-base" style={{ backgroundColor: "rgba(82,19,36,0.08)", color: TEAL }}>◉</span>
                                    <span>
                                      <span className="block text-sm font-bold" style={{ color: PAPER }}>Set as cover</span>
                                      <span className="block text-xs" style={{ color: MUTED }}>Shows in the WhatsApp link preview</span>
                                    </span>
                                  </button>
                                )}
                              {canEditGallery && menuItem.media_type !== "video" && (menuItem.status === "failed" || menuItem.status === "uploaded" || brokenPreviewIds.has(menuItem.id)) && (
                                <button type="button" disabled={reprocessingId === menuItem.id}
                                  onClick={() => { const it = menuItem; setMenuItem(null); handleReprocess(it); }}
                                  className="flex w-full items-center gap-3 rounded-[16px] px-3 py-3.5 text-left transition hover:bg-[rgba(82,19,36,0.06)] disabled:opacity-50">
                                  <span aria-hidden="true" className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full text-base" style={{ backgroundColor: "rgba(82,19,36,0.08)", color: TEAL }}>↻</span>
                                  <span>
                                    <span className="block text-sm font-bold" style={{ color: PAPER }}>{reprocessingId === menuItem.id ? "Retrying…" : "Retry processing"}</span>
                                    <span className="block text-xs" style={{ color: MUTED }}>{menuItem.processing_error || "Regenerate the watermarked preview from the original"}</span>
                                  </span>
                                </button>
                              )}
                              {canEditGallery && (<>
                              <div className="mx-3 my-1 border-t border-hairline" />
                              <button
                                type="button"
                                onClick={() => {
                                  const item = menuItem;
                                  setMenuItem(null);
                                  handleDeleteGalleryItem(item);
                                }}
                                className="flex w-full items-center gap-3 rounded-[16px] px-3 py-3.5 text-left transition hover:bg-[rgba(179,38,38,0.07)]"
                              >
                                <span aria-hidden="true" className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full text-base" style={{ backgroundColor: "rgba(179,38,38,0.08)", color: "#B32626" }}>🗑</span>
                                <span>
                                  <span className="block text-sm font-bold" style={{ color: "#B32626" }}>Delete</span>
                                  <span className="block text-xs" style={{ color: MUTED }}>Remove from this gallery</span>
                                </span>
                              </button>
                              </>)}
                              {!canEditGallery && (
                                <p className="px-3 py-3 text-sm" style={{ color: MUTED }}>
                                  View access — editing and deleting are disabled for this gallery.
                                </p>
                              )}
                            </div>
                          </div>
                        </div>,
                        document.body
                      )}
                    {viewerItem &&
                      createPortal(
                        <div
                          className="admin-lightbox fixed inset-0 z-[9999] flex h-[100dvh] w-full flex-col overflow-hidden" data-admin-theme="dark"
                          role="dialog"
                          aria-modal="true"
                        >
                          <div className="admin-scroll-fade flex items-center gap-1 overflow-x-auto px-3 pt-2" aria-label="Albums">
                            {galleryFoldersPresent.map((f)=>(<button key={f} type="button" aria-pressed={activeFolderFilter===f}
                              onClick={()=>{setGalleryFolderFilter(f);setViewerIndex(null);}}
                              className={`admin-lightbox-chip min-h-[44px] shrink-0 rounded-[7px] px-3 text-[11px] font-bold uppercase tracking-wide ${activeFolderFilter===f?"admin-lightbox-chip-active":""}`}>{f} <span className="admin-lightbox-count">{albumCount(f)}</span></button>))}
                            <span className="ml-auto hidden shrink-0 items-center gap-1 lg:flex">
                              {canEditGallery && viewerItem.media_type!=="video" && <button type="button" disabled={coverSaving||viewerItem.id===selectedGallery.cover_media_id} title={coverSaving ? "Saving cover…" : viewerItem.id===selectedGallery.cover_media_id ? "This photo is already the cover" : "Change cover to this photo"} onClick={()=>handleSetCover(viewerItem.id)} className="admin-lightbox-action admin-primary-action min-h-[44px] rounded-[7px] px-3 text-xs font-semibold">Change Cover</button>}
                              {(viewerItem.url||viewerItem.display_url)&&<a href={viewerItem.url||viewerItem.display_url} download={viewerItem.filename||""} className="admin-lightbox-action flex min-h-[44px] items-center rounded-[7px] px-3 text-xs font-semibold">Download</a>}
                              {canEditGallery&&<button type="button" onClick={()=>handleDeleteGalleryItem(viewerItem)} className="min-h-[44px] rounded-[7px] px-3 text-xs font-semibold text-[#FF9A94] hover:bg-[rgba(179,38,38,0.16)]">Delete</button>}
                            </span>
                          </div>
                          <div className="flex items-center justify-between gap-3 px-4 py-3">
                              <p className="min-w-0 flex-1 truncate text-sm" style={{ color: "rgba(255,255,255,0.9)" }}>
                              {viewerItem.filename} · {viewerIndex + 1} of{" "}
                              {visibleGalleryMedia.length}
                            </p>
                            <span className="relative shrink-0">
                              <button type="button" aria-label="Photo options" aria-haspopup="menu" aria-expanded={viewerMenuOpen}
                                onClick={() => setViewerMenuOpen(!viewerMenuOpen)}
                                className="flex h-11 w-11 items-center justify-center rounded-full text-white"
                                style={{ backgroundColor: "rgba(255,255,255,0.18)" }}>
                                <svg width="26" height="26" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><circle cx="5" cy="12" r="2.4"/><circle cx="12" cy="12" r="2.4"/><circle cx="19" cy="12" r="2.4"/></svg>
                              </button>
                              {viewerMenuOpen && (
                                <span role="menu" aria-label="Photo options" className="absolute right-0 top-full z-50 mt-2 block w-56 overflow-hidden rounded-[16px] bg-white py-1.5 text-ink shadow-float">
                                  {(viewerItem.url || viewerItem.display_url) && (
                                    <a role="menuitem" href={viewerItem.url || viewerItem.display_url}
                                      download={viewerItem.filename || ""}
                                      onClick={() => setViewerMenuOpen(false)}
                                      className="flex min-h-[48px] items-center px-4 text-sm font-semibold hover:bg-[rgba(82,19,36,0.06)]">
                                      Download
                                    </a>
                                  )}
                                  {canEditGallery && viewerItem.media_type !== "video" && (
                                    <button type="button" role="menuitem"
                                      onClick={() => { const it = viewerItem; setViewerMenuOpen(false); setViewerIndex(null); openWatermarkEditor(it); }}
                                      className="flex min-h-[48px] w-full items-center px-4 text-left text-sm font-semibold hover:bg-[rgba(82,19,36,0.06)]">
                                      Edit
                                    </button>
                                  )}
                                  {canEditGallery && viewerItem.media_type !== "video" && (
                                    <button type="button" role="menuitem"
                                      disabled={coverSaving || viewerItem.id === selectedGallery.cover_media_id}
                                      onClick={() => { setViewerMenuOpen(false); handleSetCover(viewerItem.id); }}
                                      className="flex min-h-[48px] w-full items-center px-4 text-left text-sm font-semibold hover:bg-[rgba(82,19,36,0.06)] disabled:opacity-50">
                                      {viewerItem.id === selectedGallery.cover_media_id ? "Current DP ✓" : "Set as DP"}
                                    </button>
                                  )}
                                  {canEditGallery && (<>
                                    <span className="mx-3 my-1 block border-t border-hairline" />
                                    <button type="button" role="menuitem"
                                      onClick={() => { const it = viewerItem; setViewerMenuOpen(false); handleDeleteGalleryItem(it); }}
                                      className="flex min-h-[48px] w-full items-center px-4 text-left text-sm font-semibold hover:bg-[rgba(179,38,38,0.07)]"
                                      style={{ color: "#B32626" }}>
                                      Delete
                                    </button>
                                  </>)}
                                </span>
                              )}
                            </span>
                            <button
                              type="button"
                              aria-label="Close viewer"
                              onClick={(e) => {
                                e.stopPropagation();
                                setViewerIndex(null);
                              }}
                              className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full text-2xl leading-none"
                              style={{
                                backgroundColor: "rgba(255,255,255,0.18)",
                                color: "#ffffff",
                              }}
                            >
                              ×
                            </button>
                          </div>
                          <div
                            className="relative flex min-h-0 flex-1 items-center justify-center overflow-hidden px-14 pb-2 max-sm:px-12"
                            onClick={(e) => e.stopPropagation()}
                            onTouchStart={(e) => { e.currentTarget.dataset.touchX = e.touches[0].clientX; }}
                            onTouchEnd={(e) => {
                              const startX = Number(e.currentTarget.dataset.touchX || 0);
                              const dx = e.changedTouches[0].clientX - startX;
                              if (Math.abs(dx) < 48) return;
                              if (dx < 0) setViewerIndex((i) => Math.min(visibleGalleryMedia.length - 1, (i ?? 0) + 1));
                              else setViewerIndex((i) => Math.max(0, (i ?? 0) - 1));
                            }}
                          >
                            <div className="flex h-full w-full max-h-full max-w-full items-center justify-center" style={{transform:`scale(${viewerZoom})`}}>
                            {viewerItem.media_type === "video" ? (
                              <video
                                key={viewerItem.id}
                                src={viewerItem.url}
                                poster={videoPoster(viewerItem)}
                                controls
                                autoPlay
                                playsInline
                                className="max-h-full w-auto max-w-full rounded-lg bg-black object-contain"
                              />
                            ) : (
                              <ViewerImage key={viewerItem.id} item={viewerItem}
                                fallbackSrc={brokenPreviewIds.has(viewerItem.id) ? viewerItem.clean_url : ""}
                                onError={() => handlePreviewError(viewerItem)} />
                            )}
                            </div>
                            <button
                              type="button"
                              aria-label="Previous"
                              disabled={viewerIndex <= 0}
                              onClick={() =>
                                setViewerIndex((i) => Math.max(0, i - 1))
                              }
                              className="absolute left-3 top-1/2 z-10 flex h-11 w-11 -translate-y-1/2 items-center justify-center rounded-full text-2xl disabled:opacity-30 max-sm:left-1"
                              style={{
                                backgroundColor: "rgba(255,255,255,0.18)",
                                color: "#ffffff",
                              }}
                            >
                              ‹
                            </button>
                            <button
                              type="button"
                              aria-label="Next"
                              disabled={
                                viewerIndex >= visibleGalleryMedia.length - 1
                              }
                              onClick={() =>
                                setViewerIndex((i) =>
                                  Math.min(
                                    visibleGalleryMedia.length - 1,
                                    i + 1
                                  )
                                )
                              }
                              className="absolute right-3 top-1/2 z-10 flex h-11 w-11 -translate-y-1/2 items-center justify-center rounded-full text-2xl disabled:opacity-30 max-sm:right-1"
                              style={{
                                backgroundColor: "rgba(255,255,255,0.18)",
                                color: "#ffffff",
                              }}
                            >
                              ›
                            </button>
                          </div>
                          <div className="admin-lightbox-meta flex items-center gap-3 px-3 pb-1 text-[11px]">
                            <span className="min-w-0 flex-1 truncate">{viewerItem.filename} · {viewerItem.folder||"General"}</span>
                            <span>{viewerIndex+1} / {visibleGalleryMedia.length}</span>
                            <label className="flex items-center gap-2">Zoom <input aria-label="Viewer zoom" type="range" min="1" max="2.5" step="0.1" value={viewerZoom} onChange={(e)=>setViewerZoom(Number(e.target.value))} className="viewer-zoom w-24 shrink"/></label>
                          </div>
                          <div className="admin-scroll-fade flex gap-1.5 overflow-x-auto px-3 pb-3" aria-label="Photo filmstrip">
                            {visibleGalleryMedia.slice(Math.max(0,viewerIndex-12),viewerIndex+13).map((m)=>{const idx=visibleGalleryMedia.indexOf(m);return <button key={m.id} type="button" aria-label={`Open ${m.filename}`} aria-current={idx===viewerIndex} onClick={()=>setViewerIndex(idx)} className={`h-12 w-16 shrink-0 overflow-hidden rounded-[5px] ${idx===viewerIndex?"ring-2 ring-[#FAF7F2]":"opacity-65 hover:opacity-100"}`}>{m.media_type==="video"?<video src={videoThumbSrc(m)} poster={videoPoster(m)} muted playsInline preload="metadata" className="h-full w-full object-cover"/>:(m.display_url||m.url)?<img src={m.display_url||m.url} alt="" loading="lazy" decoding="async" className="h-full w-full object-cover"/>:<span className="flex h-full items-center justify-center bg-[var(--admin-hover)] text-[9px]">{m.status}</span>}</button>;})}
                          </div>
                        </div>,
                        document.body
                      )}
                  </div>

                  {/* ve.ai circled menus: dialogs + album share + toast */}
                  <ShareSheet open={!!albumShare} onClose={() => setAlbumShare(null)}
                    title={albumShare ? `${selectedGallery.name} · ${albumShare}` : ""}
                    url={albumShare ? albumShareUrl(albumShare) : ""}
                    text={albumShare ? albumShareText(albumShare) : ""}
                    qrCaption={albumShare ? `Scan to open the ${albumShare} album` : undefined}
                    qrUrl={albumShare ? (() => {
                      try { return qrPngDataUrl(albumShareUrl(albumShare), 1024); }
                      catch { return ""; }
                    })() : ""} />
                  {(editDialog || albumDialog) && (
                    <div className="fixed inset-0 z-50 flex items-center justify-center bg-[rgba(23,18,20,0.72)] p-4"
                      role="dialog" aria-modal="true"
                      aria-label={editDialog ? `Edit gallery ${editDialog}` : `Album ${albumDialog}`}
                      onClick={() => !dialogBusy && (setEditDialog(null), setAlbumDialog(null))}>
                      <div className="max-h-[88vh] w-full max-w-lg overflow-y-auto rounded-[28px] bg-ivory p-6 shadow-float sm:p-7"
                        onClick={(e) => e.stopPropagation()}>
                        <div className="flex items-start justify-between gap-3">
                          <h3 className="font-serif text-[26px] leading-tight text-ink">
                            {editDialog === "rename" && "Rename Gallery"}
                            {editDialog === "date" && "Change Gallery Date"}
                            {editDialog === "expiry" && "Change Expiry Date"}
                            {editDialog === "cover" && "Change Gallery Cover"}
                            {editDialog === "style" && "Change Gallery Style"}
                            {albumDialog === "rename" && "Rename Album"}
                            {albumDialog === "cover" && "Album Cover"}
                            {albumDialog === "lightroom" && "Lightroom Copy List"}
                          </h3>
                          <button type="button" aria-label="Close dialog"
                            onClick={() => { setEditDialog(null); setAlbumDialog(null); }}
                            className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full bg-white text-xl shadow-soft">×</button>
                        </div>
                        {dialogError && (
                          <p className="mt-3 rounded-[12px] bg-[#FDF1F1] px-3 py-2 text-sm text-[#B32626]">{dialogError}</p>)}
                        {(editDialog === "rename" || albumDialog === "rename") && (
                          <form className="mt-4" onSubmit={(e) => { e.preventDefault();
                            if (albumDialog === "rename") handleAlbumRename();
                            else saveGalleryField({ name: dialogValue.trim() }, "Gallery renamed — link and QR stay the same."); }}>
                            <input autoFocus value={dialogValue} maxLength={120}
                              onChange={(e) => setDialogValue(e.target.value)}
                              aria-label={albumDialog ? "Album name" : "Gallery name"}
                              className={`${fieldCls} w-full`} style={{ color: PAPER }} />
                            <div className="mt-4 flex justify-end gap-2">
                              <button type="button" className={btnOutlineCls} onClick={() => { setEditDialog(null); setAlbumDialog(null); }}>Cancel</button>
                              <button type="submit" disabled={dialogBusy || !dialogValue.trim()}
                                className={btnTealCls} style={{ backgroundColor: TEAL, color: "var(--admin-on-primary)" }}>
                                {dialogBusy ? "Saving…" : "Save"}</button>
                            </div>
                          </form>
                        )}
                        {(editDialog === "date" || editDialog === "expiry") && (
                          <div className="mt-4">
                            <input type="date" autoFocus value={dialogValue}
                              aria-label={editDialog === "date" ? "Gallery date" : "Expiry date"}
                              onChange={(e) => setDialogValue(e.target.value)}
                              className={`${fieldCls} w-full`} style={{ color: PAPER }} />
                            <p className="mt-2 text-[13px]" style={{ color: MUTED }}>
                              {editDialog === "date"
                                ? "Shown to the couple in their gallery."
                                : dialogValue
                                  ? "Gallery goes offline automatically after this date."
                                  : "Leave blank and the gallery never expires."}
                            </p>
                            {editDialog === "expiry" && dialogValue &&
                              dialogValue < new Date().toISOString().slice(0, 10) && (
                              <p className="mt-3 rounded-[12px] bg-[#FDF1F1] px-3 py-2 text-sm font-semibold text-[#B32626]">
                                This date has passed — saving hides the gallery from guests now.
                              </p>)}
                            <div className="mt-4 flex flex-wrap justify-end gap-2">
                              {editDialog === "expiry" && selectedGallery.expiry_date && (
                                <button type="button" className={btnOutlineCls} disabled={dialogBusy}
                                  onClick={() => saveGalleryField({ expiry_date: "" }, "Expiry removed — gallery stays online.")}>
                                  Clear expiry</button>)}
                              <button type="button" className={btnOutlineCls} onClick={() => setEditDialog(null)}>Cancel</button>
                              <button type="button" disabled={dialogBusy || (editDialog === "date" && !dialogValue)}
                                className={btnTealCls} style={{ backgroundColor: TEAL, color: "var(--admin-on-primary)" }}
                                onClick={() => saveGalleryField(
                                  editDialog === "date" ? { gallery_date: dialogValue } : { expiry_date: dialogValue },
                                  editDialog === "date" ? "Gallery date updated." : "Expiry date updated.")}>
                                {dialogBusy ? "Saving…" : "Save"}</button>
                            </div>
                          </div>
                        )}
                        {(editDialog === "cover" || albumDialog === "cover") && (
                          <div className="mt-4">
                            <p className="text-[13px]" style={{ color: MUTED }}>
                              {editDialog === "cover"
                                ? "Pick the photo shown on the gallery and WhatsApp preview."
                                : `Pick the cover photo for "${activeFolderFilter}".`}
                            </p>
                            {dialogBusy && <p role="status" className="mt-2 text-[13px] font-semibold" style={{ color: MUTED }}>Saving cover…</p>}
                            <div className="mt-3 grid max-h-[46vh] grid-cols-3 gap-2 overflow-y-auto sm:grid-cols-4">
                              {(editDialog === "cover" ? galleryMedia : albumItems(activeFolderFilter))
                                .filter((m) => m.media_type !== "video" && (m.display_url || m.url))
                                .map((m) => {
                                  const coverList = (editDialog === "cover" ? galleryMedia : albumItems(activeFolderFilter))
                                    .filter((x) => x.media_type !== "video" && (x.display_url || x.url));
                                  const chosenCoverId = editDialog === "cover"
                                    ? selectedGallery.cover_media_id
                                    : albumMetaFor(activeFolderFilter).cover_media_id;
                                  const isCurrent = m.id === (chosenCoverId || coverList[0]?.id);
                                  const isAutoCover = isCurrent && !chosenCoverId;
                                  return (
                                    <button key={m.id} type="button" disabled={dialogBusy}
                                      aria-label={`Use ${m.filename} as cover`} aria-pressed={isCurrent}
                                      onClick={async () => {
                                        if (albumDialog === "cover") { handleAlbumCover(m.id); return; }
                                        setDialogBusy(true);
                                        try {
                                          if (demoAdmin) patchGalleryLocal(selectedGallery.id, { cover_media_id: m.id, cover_url: m.display_url || m.url });
                                          else await handleSetCover(m.id);
                                          setEditDialog(null); showAdminToast("Gallery cover updated.");
                                        } finally { setDialogBusy(false); }
                                      }}
                                      className={`relative aspect-square overflow-hidden rounded-[14px] ${isCurrent ? "ring-[3px] ring-wine" : "ring-1 ring-hairline"}`}>
                                      <CoverImage fit="contain" src={m.display_url || m.url} fallbackSrc={m.clean_url || null} />
                                      {isCurrent && <span className="absolute bottom-1.5 left-1.5 z-10 rounded-full bg-wine px-2 py-0.5 text-[10px] font-bold text-ivory">{isAutoCover ? "Current cover (auto)" : "Current cover ✓"}</span>}
                                    </button>
                                  );
                                })}
                            </div>
                            {(editDialog === "cover" ? galleryMedia : albumItems(activeFolderFilter))
                              .filter((m) => m.media_type !== "video").length === 0 && (
                              <p className="py-6 text-center text-sm" style={{ color: MUTED }}>No photos yet — upload photos first.</p>)}
                            <div className="mt-4 flex justify-end gap-2">
                              {albumDialog === "cover" && albumMetaFor(activeFolderFilter).cover_media_id && (
                                <button type="button" className={btnOutlineCls} disabled={dialogBusy}
                                  onClick={() => handleAlbumCover(null)}>Reset cover</button>)}
                              <button type="button" className={btnOutlineCls}
                                onClick={() => { setEditDialog(null); setAlbumDialog(null); }}>Cancel</button>
                            </div>
                          </div>
                        )}
                        {editDialog === "style" && (
                          <div className="mt-4 grid grid-cols-2 gap-2.5 sm:grid-cols-3" role="group" aria-label="Gallery style">
                            <button type="button" disabled={dialogBusy} aria-pressed={!selectedGallery.theme}
                              onClick={() => saveGalleryField({ theme: "" }, "Style: guest's choice.")}
                              className={`rounded-[16px] border bg-white p-2 text-left ${!selectedGallery.theme ? "border-wine ring-2 ring-[rgba(82,19,36,0.25)]" : "border-hairline"}`}>
                              <span className="block h-14 rounded-[10px] border border-hairline" style={{ background: "linear-gradient(135deg,#FAF7F2 50%,#E7DFD6 50%)" }} />
                              <span className="mt-2 block text-[13px] font-bold text-ink">Guest&apos;s choice</span>
                            </button>
                            {GALLERY_THEMES.map((t) => (
                              <button key={t.id} type="button" disabled={dialogBusy}
                                aria-pressed={selectedGallery.theme === t.id} title={t.name}
                                onClick={() => saveGalleryField({ theme: t.id }, `Style: ${t.name}.`)}
                                className={`rounded-[16px] border bg-white p-2 text-left ${selectedGallery.theme === t.id ? "border-wine ring-2 ring-[rgba(82,19,36,0.25)]" : "border-hairline"}`}>
                                <span className="block h-14 rounded-[10px]" style={{ background: t.gradient || t.ground }} />
                                <span className="mt-2 block text-[13px] font-bold text-ink">{t.name}{t.isGradient ? " ✦" : ""}</span>
                              </button>
                            ))}
                          </div>
                        )}
                        {albumDialog === "lightroom" && (
                          <div className="mt-4">
                            <p className="text-[13px]" style={{ color: MUTED }}>
                              Clipboard was blocked — copy this filename list for Lightroom.
                            </p>
                            <textarea readOnly value={dialogValue} rows={10}
                              aria-label="Lightroom filename list"
                              onFocus={(e) => e.target.select()}
                              className={`${fieldCls} mt-3 w-full font-mono text-[12.5px]`} style={{ color: PAPER }} />
                            <div className="mt-4 flex justify-end">
                              <button type="button" className={btnTealCls} style={{ backgroundColor: TEAL, color: "var(--admin-on-primary)" }}
                                onClick={() => setAlbumDialog(null)}>Done</button>
                            </div>
                          </div>
                        )}
                      </div>
                    </div>
                  )}
                  {adminToast && (
                    <div role="status" className="fixed bottom-5 left-1/2 z-[60] w-[calc(100%-2rem)] max-w-md -translate-x-1/2 rounded-full bg-ink px-5 py-3 text-center text-sm font-semibold text-ivory shadow-float">
                      {adminToast}
                    </div>
                  )}

                  {/* danger zone */}
                  {canEditGallery && (
                  <div className="mt-10 flex flex-wrap items-center justify-between gap-4 border-t border-hairline pt-6">
                    <div className="min-w-0 max-w-xl">
                      <h2 className="font-semibold" style={{ color: PAPER }}>Delete this gallery</h2>
                      <p className="mt-1 text-sm leading-relaxed" style={{ color: MUTED }}>
                        Removes the gallery, passcode and media list. The link
                        and QR stop working.
                      </p>
                    </div>
                    <button
                      type="button"
                      onClick={() => setDeleteGalleryConfirm({ busy: false, error: "", confirm: "" })}
                      className="min-h-[44px] shrink-0 rounded-full border border-[rgba(214,69,69,0.45)] bg-[#FDF1F1] px-5 py-2.5 text-sm font-semibold text-[#B32626] transition hover:bg-[#FBE4E4]"
                    >
                      Delete gallery
                    </button>
                  </div>
                  )}
                  {deleteGalleryConfirm && (
                    <div className="fixed inset-0 z-50 flex items-center justify-center bg-[rgba(23,18,20,0.72)] p-4"
                      role="dialog" aria-modal="true" aria-label="Delete gallery"
                      onClick={() => !deleteGalleryConfirm.busy && setDeleteGalleryConfirm(null)}>
                      <div className="w-full max-w-md rounded-[28px] bg-ivory p-7 text-center shadow-float"
                        onClick={(e) => e.stopPropagation()}>
                        <p className="mx-auto flex h-14 w-14 items-center justify-center rounded-full bg-[#FDF1F1] text-[#B32626]"><IconTrash size={24} /></p>
                        <p className="mt-4 font-serif text-2xl text-ink">Delete gallery?</p>
                        <p className="mt-2 text-sm leading-relaxed" style={{ color: MUTED }}>
                          Delete &quot;{selectedGallery.name}&quot; permanently? Its link, QR, PINs and photos will stop working / be removed. This cannot be undone. To confirm, type the gallery name exactly:
                        </p>
                        <p className="mt-3 inline-block max-w-full break-words rounded-full bg-wine-soft px-4 py-1.5 font-mono text-sm font-bold tracking-wide text-wine">{selectedGallery.name}</p>
                        <input autoFocus value={deleteGalleryConfirm.confirm || ""}
                          onChange={(e) => setDeleteGalleryConfirm((c) => ({ ...c, confirm: e.target.value, error: "" }))}
                          onKeyDown={(e) => { if (e.key === "Enter" && deleteGalleryConfirm.confirm === selectedGallery.name && !deleteGalleryConfirm.busy) handleDeleteGallery(); }}
                          placeholder={`Type ${selectedGallery.name} here`} maxLength={120}
                          aria-label="Type gallery name to confirm delete"
                          className={`${fieldCls} mt-4 w-full text-center`} />
                        <p className="mt-3 text-[12.5px] font-medium" style={{ color: deleteGalleryConfirm.confirm === selectedGallery.name ? "#1E6B45" : MUTED }}>
                          {deleteGalleryConfirm.confirm === selectedGallery.name
                            ? "✓ Name matches — you can delete now."
                            : "Delete button unlocks when the name matches."}
                        </p>
                        {deleteGalleryConfirm.error && (
                          <p className="mt-3 rounded-[12px] bg-[#FDF1F1] px-3 py-2 text-sm text-[#B32626]">{deleteGalleryConfirm.error}</p>
                        )}
                        <div className="mt-5 flex justify-center gap-2">
                          <button type="button" className={btnOutlineCls} disabled={deleteGalleryConfirm.busy}
                            onClick={() => setDeleteGalleryConfirm(null)}>Cancel</button>
                          <button type="button" disabled={deleteGalleryConfirm.busy || deleteGalleryConfirm.confirm !== selectedGallery.name}
                            onClick={handleDeleteGallery}
                            className="inline-flex min-h-[44px] items-center justify-center rounded-full bg-[#B3261E] px-6 py-2.5 text-sm font-semibold text-white disabled:opacity-40">
                            {deleteGalleryConfirm.busy ? "Deleting…" : "Delete gallery"}
                          </button>
                        </div>
                      </div>
                    </div>
                  )}
                </>
              )}
            </div>
            )}
          </div>
          )}

          {tab === "users" && (
            <>
            <div className="mt-6 rounded-[20px] p-6" style={panelStyle}>
              <h2 className="font-semibold" style={{ color: PAPER }}>Account settings</h2>
              <p className="mt-1 text-sm" style={{ color: MUTED }}>
                Default contact number for WhatsApp share messages. Used
                for every gallery unless that gallery has its own contact
                number in Gallery settings.
              </p>
              <form className="mt-3 flex flex-wrap gap-2"
                onSubmit={async (e) => {
                  e.preventDefault();
                  if (defaultContactSaving) return;
                  // Untouched field = saved value; never wipe it by accident.
                  const value = (defaultContactInput ?? me?.default_contact_number ?? "").trim();
                  if (value === (me?.default_contact_number || "")) {
                    setDefaultContactNote(value
                      ? `Already saved — WhatsApp messages include Contact: ${value}`
                      : "No default contact saved yet — type a number, then Save.");
                    return;
                  }
                  if (value && value.replace(/\D/g, "").length < 7) {
                    setDefaultContactNote("That number looks too short — check it and save again.");
                    return;
                  }
                  const doSave = async () => {
                    setDefaultContactSaving(true);
                    try {
                      const data = await updateMe(
                        { default_contact_number: value }, "moments");
                      setMe((m) => ({ ...m, ...data.user }));
                      setDefaultContactInput(null);
                      setDefaultContactNote(data.user.default_contact_number
                        ? `Saved — WhatsApp messages will include Contact: ${data.user.default_contact_number}`
                        : "Cleared — no contact number in WhatsApp messages.");
                    } catch (err) {
                      setDefaultContactNote(err.message);
                      setError(err.message);
                    } finally { setDefaultContactSaving(false); }
                  };
                  if (!value && me?.default_contact_number) {
                    setConfirmDialog({
                      title: "Clear the default contact number?",
                      body: `WhatsApp share messages will no longer include Contact: ${me.default_contact_number} (galleries with their own number keep it).`,
                      confirmLabel: "Clear number",
                      onConfirm: () => { setConfirmDialog(null); doSave(); },
                    });
                    return;
                  }
                  doSave();
                }}>
                <input type="tel" placeholder="+91 98765 43210" maxLength={20}
                  aria-label="Default contact number"
                  disabled={defaultContactSaving}
                  className={`${fieldCls} min-w-0 flex-1 sm:max-w-sm`}
                  value={defaultContactInput ?? me?.default_contact_number ?? ""}
                  onChange={(e) => setDefaultContactInput(e.target.value)} />
                <button type="submit" className={`${btnTealCls} px-4 py-2`}
                  disabled={defaultContactSaving}
                  style={{ backgroundColor: TEAL, color: "var(--admin-on-primary)" }}>
                  {defaultContactSaving ? "Saving…" : "Save"}
                </button>
              </form>
              {defaultContactNote && (
                <p className="mt-2 text-[13px]" style={{ color: TEAL_BRIGHT }}>{defaultContactNote}</p>)}
              {!me?.default_contact_number && !defaultContactNote && (
                <p className="mt-2 text-[13px] font-medium" style={{ color: "#8A5A12" }}>
                  Using seeded default {DEFAULT_CONTACT_NUMBER} — save a
                  different number above to change it.
                </p>)}
            </div>
            <div className="mt-6 rounded-[20px] p-6" style={panelStyle}>
              <div className="flex items-center justify-between">
                <h2 className="font-semibold" style={{ color: PAPER }}>User access control</h2>
                <button
                  onClick={refreshUsers}
                  className={`${btnOutlineCls} inline-flex items-center gap-1.5 px-3 py-1.5 text-xs`}
                  style={{ color: PAPER }}
                >
                  <IconRefresh size={13} /> Refresh
                </button>
              </div>
              <p className="mt-1 text-sm" style={{ color: MUTED }}>
                {me?.is_owner ? (
                  <>
                    As the main admin you can promote guests to{" "}
                    <span className="font-medium" style={{ color: TEAL_BRIGHT }}>admin</span>, remove admin
                    access, or grant/revoke sign-in access. Your own account
                    can&apos;t be changed by anyone.
                  </>
                ) : (
                  <>
                    You can promote guests to{" "}
                    <span className="font-medium" style={{ color: TEAL_BRIGHT }}>admin</span> so they can
                    manage galleries from their own accounts. Only the main admin can
                    remove access or revoke accounts.
                  </>
                )}
              </p>
              <div className="mt-4">
                {usersLoading ? (
                  <p className="py-8 text-center text-sm" style={{ color: MUTED }}>
                    Loading users…
                  </p>
                ) : users.length === 0 ? (
                  <p className="py-8 text-center text-sm" style={{ color: MUTED }}>
                    No users yet.
                  </p>
                ) : (
                  <div className="overflow-x-auto">
                    <table className="w-full text-left text-sm">
                      <thead>
                        <tr className="text-xs uppercase tracking-wide" style={{ color: MUTED }}>
                          <th className="pb-2 pr-4 font-medium">User</th>
                          <th className="pb-2 pr-4 font-medium">Role</th>
                          <th className="pb-2 pr-4 font-medium">Status</th>
                          <th className="pb-2 text-right font-medium">Actions</th>
                        </tr>
                      </thead>
                      <tbody>
                        {users.map((u) => (
                          <tr key={u.id} className="border-t border-hairline">
                            <td className="py-3 pr-4">
                              <p className="font-medium" style={{ color: PAPER }}>
                                {u.name}{" "}
                                {u.id === me?.id && (
                                  <span className="text-xs font-normal" style={{ color: MUTED }}>
                                    (you)
                                  </span>
                                )}
                              </p>
                              <p className="text-xs" style={{ color: MUTED }}>{u.email}</p>
                            </td>
                            <td className="py-3 pr-4">
                              <span className="inline-flex items-center gap-1.5 text-xs font-medium" style={{ color: PAPER }}>
                                <span className="h-1.5 w-1.5 rounded-full" style={{ backgroundColor: u.role === "admin" ? TEAL_BRIGHT : "#D8CEC0" }} />
                                {u.is_owner ? "Owner" : u.role === "admin" ? "Admin" : "Guest"}
                              </span>
                            </td>
                            <td className="py-3 pr-4">
                              <span className="inline-flex items-center gap-1.5 text-xs font-medium" style={{ color: PAPER }}>
                                <span className="h-1.5 w-1.5 rounded-full" style={{ backgroundColor: u.is_active ? "#1F9D63" : "#D64545" }} />
                                {u.is_active ? "Active" : "Disabled"}
                              </span>
                            </td>
                            <td className="py-3 text-right">
                              {u.id !== me?.id && !u.is_owner ? (
                                <div className="flex justify-end gap-2">
                                  {u.role !== "admin" ? (
                                    <button
                                      onClick={() => handleToggleRole(u)}
                                      className="inline-flex min-h-[44px] items-center rounded-full border border-[rgba(82,19,36,0.4)] px-4 py-1 text-xs font-semibold text-wine transition hover:bg-blush"
                                    >
                                      Make admin
                                    </button>
                                  ) : (
                                    me?.is_owner && (
                                      <button
                                        onClick={() => handleToggleRole(u)}
                                        className={`${btnOutlineCls} px-3 py-1 text-xs`}
                                        style={{ color: PAPER }}
                                      >
                                        Remove admin
                                      </button>
                                    )
                                  )}
                                  {me?.is_owner && (
                                    <button
                                      onClick={() => handleToggleActive(u)}
                                      className={`inline-flex min-h-[44px] items-center rounded-full border px-4 py-1 text-xs font-semibold transition ${
                                        u.is_active
                                          ? "border-[rgba(214,69,69,0.45)] text-[#B32626] hover:bg-[#FDF1F1]"
                                          : "border-[rgba(31,157,99,0.45)] text-[#1E6B45] hover:bg-sage"
                                      }`}
                                    >
                                      {u.is_active ? "Revoke access" : "Grant access"}
                                    </button>
                                  )}
                                </div>
                              ) : (
                                <span className="text-xs" style={{ color: MUTED }}>—</span>
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            </div>
            </>
          )}
          </main>
        </div>
        {/* Gallery settings window: opened from the left workspace
            panel (Manage > Gallery settings). Center modal on
            desktop, full-screen sheet on mobile. */}
        {settingsOpen && selectedGallery && createPortal(
          <div className="admin-portal fixed inset-0 z-[70] sm:flex sm:items-center sm:justify-center sm:p-6" data-admin-theme={adminTheme}>
            <button type="button" aria-label="Close gallery settings"
              onClick={closeGallerySettings}
              className="animate-fade absolute inset-0 h-full w-full cursor-default bg-[rgba(23,18,20,0.55)] backdrop-blur-[2px]" />
            <div ref={settingsPanelRef} role="dialog" aria-modal="true"
              aria-label={`Gallery settings for ${selectedGallery.name}`}
              className="animate-settings-window absolute inset-0 flex w-full flex-col bg-ivory shadow-float sm:relative sm:inset-auto sm:max-h-[min(88vh,920px)] sm:w-[min(760px,94vw)] sm:overflow-hidden sm:rounded-[28px] sm:border sm:border-hairline">
              <div className="flex items-start gap-3 border-b border-hairline bg-ivory px-5 pb-4 pt-[max(1rem,env(safe-area-inset-top))]">
                <div className="min-w-0 flex-1">
                  <p className="eyebrow">Control room</p>
                  <h2 className="mt-1 font-serif text-[28px] leading-tight text-ink">
                    Gallery <em className="text-[var(--admin-accent)]">settings</em>
                  </h2>
                  <p className="mt-0.5 break-words text-[13px] leading-snug text-[var(--admin-muted)]">
                    {selectedGallery.name} · PINs, downloads, insights &amp; team
                  </p>
                </div>
                <button ref={settingsCloseRef} type="button" onClick={closeGallerySettings}
                  aria-label="Close gallery settings"
                  className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full border border-hairline bg-white text-ink transition hover:border-[#CFC2B2]">
                  <IconX size={18} />
                </button>
              </div>
              <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 pb-[max(1.5rem,env(safe-area-inset-bottom))] pt-4 sm:px-5">
                <GallerySettings key={`${selectedGallery.id}-${settingsOpenCount}`}
                  inPanel
                  gallery={selectedGallery}
                  defaultContactNumber={me?.default_contact_number || DEFAULT_CONTACT_NUMBER}
                  folders={galleryFoldersPresent}
                  onChanged={(updated) => setGalleries((gs) => gs.map((g) => g.id === updated.id ? { ...g, ...updated } : g))}
                  onMediaChanged={() => refreshGallery(selectedGalleryId)}
                />
              </div>
            </div>
          </div>,
          document.body
        )}
        {logoOpen && createPortal(
          <div className="admin-portal fixed inset-0 z-[70] sm:flex sm:items-center sm:justify-center sm:p-6" data-admin-theme={adminTheme}>
            <button type="button" aria-label="Close logo settings"
              onClick={() => setLogoOpen(false)}
              className="animate-fade absolute inset-0 h-full w-full cursor-default bg-[rgba(23,18,20,0.55)] backdrop-blur-[2px]" />
            <div role="dialog" aria-modal="true" aria-label="Logo settings"
              className="animate-settings-window absolute inset-0 flex w-full flex-col bg-ivory shadow-float sm:relative sm:inset-auto sm:max-h-[min(88vh,920px)] sm:w-[min(760px,94vw)] sm:overflow-hidden sm:rounded-[28px] sm:border sm:border-hairline">
              <div className="flex items-start gap-3 border-b border-hairline bg-ivory px-5 pb-4 pt-[max(1rem,env(safe-area-inset-top))]">
                <div className="min-w-0 flex-1">
                  <p className="eyebrow">Manage</p>
                  <h2 className="mt-1 font-serif text-[28px] leading-tight text-ink">
                    Logo <em className="text-wine">settings</em>
                  </h2>
                  <p className="mt-0.5 text-[13px] text-warmgrey">
                    Site logo and the different logos printed on gallery photos
                  </p>
                </div>
                <button type="button" onClick={() => setLogoOpen(false)}
                  aria-label="Close logo settings"
                  className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full border border-hairline bg-white text-ink transition hover:border-[#CFC2B2]">
                  <IconX size={18} />
                </button>
              </div>
              <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 pb-[max(1.5rem,env(safe-area-inset-bottom))] pt-4 sm:px-5">
                <LogoSettings />
              </div>
            </div>
          </div>,
          document.body
        )}
        {/* Root-level confirm: User access actions must work even when
            the gallery workspace is not on screen. */}
        <ConfirmDialog dialog={confirmDialog} onClose={() => setConfirmDialog(null)} />
        <DuplicateReportDialog
          open={duplicateReportOpen}
          report={duplicateReport}
          loading={duplicateReportLoading}
          error={duplicateReportError}
          busyKey={duplicateBusyKey}
          onClose={() => setDuplicateReportOpen(false)}
          onRefresh={() => refreshDuplicateReport(selectedGalleryId)}
          onKeepBoth={handleKeepDuplicateGroup}
          onDeleteCopy={handleDeleteDuplicateCopy}
        />
        {downloadState && (
          <div role="status" className="fixed bottom-5 left-1/2 z-[65] flex w-[calc(100%-2rem)] max-w-md -translate-x-1/2 items-center gap-3 rounded-[20px] bg-ink px-5 py-3.5 text-ivory shadow-float">
            <div className="min-w-0 flex-1">
              <p className="text-sm font-bold">Downloading “{downloadState.album}” — {downloadState.done} of {downloadState.total}</p>
              <p className="mt-0.5 text-[12px] opacity-80">Keep this tab open. Your browser may ask to allow multiple downloads.</p>
              <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-[rgba(255,255,255,0.25)]">
                <div className="h-full rounded-full bg-[#7ED3A6] transition-[width] duration-300"
                  style={{ width: `${downloadState.total ? Math.round((downloadState.done / downloadState.total) * 100) : 0}%` }} />
              </div>
            </div>
            <button type="button" onClick={() => { downloadCancelRef.current = true; }}
              className="min-h-[44px] shrink-0 rounded-full border border-[rgba(255,255,255,0.4)] px-4 text-sm font-bold">
              Stop
            </button>
          </div>
        )}
      </div>
    </>
  );
}
