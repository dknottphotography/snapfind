// Gallery colour themes for the couple gallery. The landing palette
// picker saves the chosen theme to localStorage; the couple gallery
// reads it on load and recolours its ground + accent. Purely visual —
// it never touches gallery data, PINs or access.
export const GALLERY_THEMES = [
  { id: "ivory", name: "Ivory", ground: "#FAF7F2", card: "#FFFFFF", accent: "#521324", text: "#171214", muted: "#6F6A64", line: "#E7DFD6", dark: false },
  { id: "wine", name: "Wine", ground: "#521324", card: "#5E1A2E", accent: "#F6E7DA", text: "#FAF7F2", muted: "#D8BFC6", line: "rgba(250,247,242,0.22)", dark: true },
  { id: "blush", name: "Blush", ground: "#F7E8E4", card: "#FFF9F6", accent: "#521324", text: "#2A1A1E", muted: "#7A6560", line: "#EBD5CC", dark: false },
  { id: "sage", name: "Sage", ground: "#E7EDE4", card: "#F7FAF4", accent: "#2E4A34", text: "#1C261E", muted: "#5F6E60", line: "#D3DECF", dark: false },
  { id: "forest", name: "Forest", ground: "#1E3A34", card: "#26463F", accent: "#E7EDE4", text: "#F4F7F2", muted: "#B9C9BE", line: "rgba(244,247,242,0.22)", dark: true },
  { id: "charcoal", name: "Charcoal", ground: "#232022", card: "#2D292B", accent: "#F6E7DA", text: "#FAF7F2", muted: "#B8B0AC", line: "rgba(250,247,242,0.2)", dark: true },
  { id: "midnight", name: "Midnight", ground: "#171B2E", card: "#20263F", accent: "#E9E4F2", text: "#F4F2FA", muted: "#B4B8CC", line: "rgba(244,242,250,0.2)", dark: true },
  { id: "espresso", name: "Espresso", ground: "#2B1D16", card: "#38271D", accent: "#F6E7DA", text: "#FAF3EC", muted: "#C9B4A4", line: "rgba(250,243,236,0.2)", dark: true },
  { id: "sand", name: "Sand", ground: "#F1E7D7", card: "#FBF6EC", accent: "#6B4423", text: "#2A2018", muted: "#7A6A58", line: "#E2D3BC", dark: false },
  { id: "linen", name: "Linen", ground: "#F4F1EA", card: "#FFFFFF", accent: "#171214", text: "#171214", muted: "#6F6A64", line: "#E3DDD2", dark: false },
];

export const GALLERY_THEME_KEY = "moments:gallery-theme";

export function readGalleryTheme() {
  try {
    const id = window.localStorage.getItem(GALLERY_THEME_KEY);
    return GALLERY_THEMES.find((t) => t.id === id) || GALLERY_THEMES[0];
  } catch {
    return GALLERY_THEMES[0];
  }
}

export function saveGalleryTheme(id) {
  try {
    window.localStorage.setItem(GALLERY_THEME_KEY, id);
  } catch {
    /* private mode — preview still recolours for this visit */
  }
}
