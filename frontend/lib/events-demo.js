// DEMO / MOCK DATA for the Events pages — preview only.
//
// Used when the guest flow is opened with ?slug=demo or ?demo=1, when
// the admin studio is opened with ?demo=1, or as a fallback when the
// Events API is unreachable (backend not deployed yet), so local
// previews show the full flow. Pages show a small "Demo preview"
// badge whenever this data is on screen; nothing here is presented as
// a real event, real guest or real statistic.
//
// Photos are real Dknott Photography photos (dknottphotography.in
// Cloudinary, cloud ddcwf9ji), one photo per couple, with the
// Cloudinary ar_ crop matching each slot's CSS aspect ratio.

import { API_URL } from "./api";

const u = (path, w = 900, ar = "3:2") =>
  `https://res.cloudinary.com/ddcwf9ji/image/upload/c_fill,g_auto,ar_${ar},w_${w},q_auto,f_auto/${path}`;

// Demo PIN, only used when the demo event is opened with &pin=1 so the
// PIN gate can be previewed. Any other PIN shows the wrong-PIN error.
export const DEMO_PIN = "1234";

export const DEMO_EVENT = {
  id: "demo",
  slug: "demo",
  name: "Ananya & Rohan — Reception",
  date: null,
  cover_url: u("v1790328883/RSR_3555_1.jpg", 1200, "4:3"),
  photo_count: 248,
  pin_required: false,
  retention_days: 60,
  expires_at: null,
  searches: null,
  search_cap: 2000,
  photos_indexed: null,
  faces: null,
  status: null,
};

// Sample "photos of you" for the demo search result. Grid slots are
// square (ar_1:1); the fullscreen viewer uses the ar_3:2 full_url.
const DEMO_MATCH_PATHS = [
  ["v1788939964/DKN_2865.jpg", "Wedding celebration photograph by Dknott Photography"],
  ["v1790350983/_ANV9169_1.jpg", "Couple portrait by Dknott Photography"],
  ["v1788940203/RAM00727.jpg", "Event photograph by Dknott Photography"],
  ["v1790147838/DKN_13.jpg_1.jpg", "Couple photograph by Dknott Photography"],
  ["v1788939945/DSC_5153.jpg", "Celebration photograph by Dknott Photography"],
  ["v1788939889/DKN_6119.jpg", "Couple in red traditional wedding attire"],
  ["v1788939947/DSC_5088.jpg", "Couple on a marigold-decorated swing"],
  ["v1788940205/RAM00733.jpg", "Wedding ceremony celebration"],
];

export const DEMO_MATCHES = DEMO_MATCH_PATHS.map(([path, alt], i) => ({
  id: `demo-photo-${i + 1}`,
  url: u(path, 600, "1:1"),
  full_url: u(path, 1400, "3:2"),
  filename: `demo-photo-${i + 1}.jpg`,
  score: null,
  alt,
}));

// Demo admin list so the Events studio section previews populated.
export const DEMO_ADMIN_EVENTS = [
  {
    ...DEMO_EVENT,
    date: "2026-12-14",
    photo_count: 248,
    searches: 96,
    photos_indexed: 246,
    faces: 812,
    status: "active",
  },
  {
    id: "demo-sangeet",
    slug: "demo-sangeet",
    name: "Priya & Arjun — Sangeet",
    date: "2026-12-06",
    cover_url: u("v1790154903/1.jpg.jpg", 600, "4:3"),
    photo_count: 132,
    pin_required: true,
    retention_days: 60,
    expires_at: null,
    searches: 58,
    photos_indexed: 130,
    faces: 402,
    status: "active",
  },
];

/** True when the URL explicitly asks for the demo preview. */
export function isDemoRequest(query) {
  return query?.demo === "1" || query?.slug === "demo";
}

/**
 * True when an API error means "backend unreachable" (network failure,
 * 5xx, or — with no API base URL configured for local preview — the
 * static host's 404), as opposed to a real answer like "event not
 * found" (404 from a configured API) or "wrong PIN" (401/403).
 * Only unreachable errors may fall back to demo data.
 */
export function isApiUnreachable(err) {
  if (!err) return false;
  if (err instanceof TypeError) return true; // fetch network failure
  if (err.status >= 500) return true;
  if (!API_URL && err.status === 404) return true;
  return false;
}

// Demo uploaded-photos grid for the Events studio (?demo=1).
export const DEMO_ADMIN_MEDIA = {
  demo: DEMO_MATCHES.map((m, i) => ({
    id: `demo-media-${i + 1}`,
    url: m.url,
    full_url: m.full_url,
    filename: m.filename,
    status: "ready",
    index_status: i === 7 ? "no_faces" : "indexed",
    face_count: [2, 2, 5, 2, 3, 2, 2, 0][i],
  })),
  "demo-sangeet": DEMO_MATCHES.slice(0, 4).map((m, i) => ({
    id: `demo-sangeet-media-${i + 1}`,
    url: m.url,
    full_url: m.full_url,
    filename: `sangeet-${i + 1}.jpg`,
    status: "ready",
    index_status: "indexed",
    face_count: 3,
  })),
};
