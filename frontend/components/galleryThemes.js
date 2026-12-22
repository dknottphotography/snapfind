// Gallery colour themes for the couple gallery. The landing palette
// picker saves the chosen theme to localStorage; the couple gallery
// reads it on load and recolours its ground + accent. Purely visual —
// it never touches gallery data, PINs or access.
export const GALLERY_THEMES = [
  { id: "ivory", name: "Ivory", ground: "#FAF7F2", card: "#FFFFFF", accent: "#521324", text: "#171214", muted: "#6F6A64", line: "#E7DFD6", dark: false, gradient: "linear-gradient(135deg, #FAF7F2, #FFFFFF)" },
  { id: "wine", name: "Wine", ground: "#521324", card: "#5E1A2E", accent: "#F6E7DA", text: "#FAF7F2", muted: "#D8BFC6", line: "rgba(250,247,242,0.22)", dark: true, gradient: "linear-gradient(135deg, #521324, #5E1A2E)" },
  { id: "blush", name: "Blush", ground: "#F7E8E4", card: "#FFF9F6", accent: "#521324", text: "#2A1A1E", muted: "#7A6560", line: "#EBD5CC", dark: false, gradient: "linear-gradient(135deg, #F7E8E4, #FFF9F6)" },
  { id: "sage", name: "Sage", ground: "#E7EDE4", card: "#F7FAF4", accent: "#2E4A34", text: "#1C261E", muted: "#5F6E60", line: "#D3DECF", dark: false, gradient: "linear-gradient(135deg, #E7EDE4, #F7FAF4)" },
  { id: "forest", name: "Forest", ground: "#1E3A34", card: "#26463F", accent: "#E7EDE4", text: "#F4F7F2", muted: "#B9C9BE", line: "rgba(244,247,242,0.22)", dark: true, gradient: "linear-gradient(135deg, #1E3A34, #26463F)" },
  { id: "charcoal", name: "Charcoal", ground: "#232022", card: "#2D292B", accent: "#F6E7DA", text: "#FAF7F2", muted: "#B8B0AC", line: "rgba(250,247,242,0.2)", dark: true, gradient: "linear-gradient(135deg, #232022, #2D292B)" },
  { id: "midnight", name: "Midnight", ground: "#171B2E", card: "#20263F", accent: "#E9E4F2", text: "#F4F2FA", muted: "#B4B8CC", line: "rgba(244,242,250,0.2)", dark: true, gradient: "linear-gradient(135deg, #171B2E, #20263F)" },
  { id: "espresso", name: "Espresso", ground: "#2B1D16", card: "#38271D", accent: "#F6E7DA", text: "#FAF3EC", muted: "#C9B4A4", line: "rgba(250,243,236,0.2)", dark: true, gradient: "linear-gradient(135deg, #2B1D16, #38271D)" },
  { id: "sand", name: "Sand", ground: "#F1E7D7", card: "#FBF6EC", accent: "#6B4423", text: "#2A2018", muted: "#7A6A58", line: "#E2D3BC", dark: false, gradient: "linear-gradient(135deg, #F1E7D7, #FBF6EC)" },
  { id: "linen", name: "Linen", ground: "#F4F1EA", card: "#FFFFFF", accent: "#171214", text: "#171214", muted: "#6F6A64", line: "#E3DDD2", dark: false, gradient: "linear-gradient(135deg, #F4F1EA, #FFFFFF)" },
  // Gradient wedding-vibe themes: gradient paints the guest gallery
  // background/hero, buttonGradient the primary buttons. accent stays
  // the solid fallback; onAccent is readable text on the gradient.
  { id: "wine-rose", name: "Wine Rose", ground: "#3A0F1E", card: "rgba(255,244,246,0.10)", accent: "#8E2440", onAccent: "#FFF4F6", text: "#FFF4F6", muted: "#E3B7C2", line: "rgba(255,244,246,0.24)", dark: true, isGradient: true,
    gradient: "linear-gradient(160deg, #2A0A16 0%, #521324 45%, #8E2440 78%, #C65D7B 100%)",
    buttonGradient: "linear-gradient(120deg, #521324, #A12B4C)" },
  { id: "peach-gold", name: "Peach Gold", ground: "#FDF0E2", card: "rgba(255,255,255,0.72)", accent: "#9A5B13", onAccent: "#FFF9F0", text: "#33200F", muted: "#7A5F45", line: "rgba(154,91,19,0.25)", dark: false, isGradient: true,
    gradient: "linear-gradient(160deg, #FFF6E9 0%, #FBE3C2 45%, #F6C89F 78%, #E8A87C 100%)",
    buttonGradient: "linear-gradient(120deg, #B97A1E, #D99A3D)" },
  { id: "lavender-dream", name: "Lavender Dream", ground: "#EFEAF8", card: "rgba(255,255,255,0.72)", accent: "#5B4A8A", onAccent: "#F7F3FF", text: "#26203C", muted: "#6B6288", line: "rgba(91,74,138,0.25)", dark: false, isGradient: true,
    gradient: "linear-gradient(160deg, #F7F3FF 0%, #E4DBF5 48%, #C9B8E8 80%, #A98FD1 100%)",
    buttonGradient: "linear-gradient(120deg, #5B4A8A, #8268B8)" },
  { id: "sage-gradient", name: "Sage Garden", ground: "#EAF0E4", card: "rgba(255,255,255,0.72)", accent: "#2E4A34", onAccent: "#F2F7EE", text: "#1C261E", muted: "#55654F", line: "rgba(46,74,52,0.25)", dark: false, isGradient: true,
    gradient: "linear-gradient(160deg, #F4F8EE 0%, #DDE8D2 48%, #B9CFA8 80%, #8FAE82 100%)",
    buttonGradient: "linear-gradient(120deg, #2E4A34, #4C7355)" },
  { id: "royal-navy-gold", name: "Royal Navy Gold", ground: "#101A33", card: "rgba(244,240,230,0.09)", accent: "#C9A227", onAccent: "#141B30", text: "#F4F0E6", muted: "#B9C0D4", line: "rgba(201,162,39,0.35)", dark: true, isGradient: true,
    gradient: "linear-gradient(160deg, #0A1122 0%, #14234A 52%, #1E3A6E 82%, #8A6D1F 130%)",
    buttonGradient: "linear-gradient(120deg, #A8841C, #D9B84A)" },
  { id: "blush-gradient", name: "Blush Romance", ground: "#FBEDEF", card: "rgba(255,255,255,0.74)", accent: "#9C3D54", onAccent: "#FFF5F7", text: "#33191F", muted: "#7D5A62", line: "rgba(156,61,84,0.25)", dark: false, isGradient: true,
    gradient: "linear-gradient(160deg, #FFF7F8 0%, #F9DEE3 48%, #F2BEC9 80%, #E293A8 100%)",
    buttonGradient: "linear-gradient(120deg, #9C3D54, #C45D78)" },
  { id: "emerald", name: "Emerald", ground: "#0C2B23", card: "rgba(240,248,243,0.09)", accent: "#2E7D5B", onAccent: "#EFF8F2", text: "#EFF8F2", muted: "#A9C6B6", line: "rgba(239,248,242,0.24)", dark: true, isGradient: true,
    gradient: "linear-gradient(160deg, #06231B 0%, #0C3B2E 50%, #14604A 82%, #2E8B6A 115%)",
    buttonGradient: "linear-gradient(120deg, #0E4D3A, #1E7A5C)" },
  { id: "sunset", name: "Sunset", ground: "#33152B", card: "rgba(255,240,235,0.10)", accent: "#C7502B", onAccent: "#FFF3EC", text: "#FFF3EC", muted: "#E3BBAE", line: "rgba(255,243,236,0.26)", dark: true, isGradient: true,
    gradient: "linear-gradient(165deg, #2B1030 0%, #6E1F3C 42%, #B83A3A 72%, #E8793A 100%)",
    buttonGradient: "linear-gradient(120deg, #A83A2E, #E06A35)" },
  { id: "monochrome", name: "Monochrome", ground: "#171717", card: "rgba(250,250,250,0.08)", accent: "#E8E8E8", onAccent: "#171717", text: "#FAFAFA", muted: "#B5B5B5", line: "rgba(250,250,250,0.22)", dark: true, isGradient: true,
    gradient: "linear-gradient(160deg, #0A0A0A 0%, #262626 52%, #454545 85%, #6B6B6B 120%)",
    buttonGradient: "linear-gradient(120deg, #2B2B2B, #555555)" },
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

export function resolveGalleryTheme(id) {
  return GALLERY_THEMES.find((t) => t.id === id) || null;
}
