import { useEffect, useState } from "react";
import { API_URL, isDemoMode, resolveUrl } from "../lib/api";

// Site logo: client's uploaded logo (Logo settings) when set, else the
// built-in Dknott round logo. `src` overrides (guest gallery owner's
// logo from the gallery payload). One shared fetch per page load.
let brandingPromise = null;

export function fetchSiteLogoUrl() {
  if (isDemoMode()) return Promise.resolve("");
  if (!brandingPromise) {
    brandingPromise = fetch(`${API_URL}/api/branding`)
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => resolveUrl(d?.site_logo_url || ""))
      .catch(() => "");
  }
  return brandingPromise;
}

export default function BrandingLogo({ src = "", alt = "", className = "", style }) {
  const [custom, setCustom] = useState(src ? resolveUrl(src) : "");
  useEffect(() => {
    if (src) { setCustom(resolveUrl(src)); return; }
    let live = true;
    fetchSiteLogoUrl().then((u) => { if (live && u) setCustom(u); });
    return () => { live = false; };
  }, [src]);
  return (
    <img
      src={custom || "/dknott-logo-round.svg"}
      alt={alt}
      className={className}
      style={{ ...(style || {}), ...(custom ? { objectFit: "contain", backgroundColor: "#fff" } : {}) }}
      onError={() => setCustom("")}
    />
  );
}
