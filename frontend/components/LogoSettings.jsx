import { useEffect, useRef, useState } from "react";
import {
  getLogoSettings, uploadLogo, resetLogo, updateLogoDefaults,
  resolveUrl, isDemoMode,
} from "../lib/api";
import { IconUpload, IconRefresh, IconCheck } from "./icons";

const KINDS = [
  {
    kind: "site", field: "site_logo_url", title: "Site logo",
    desc: "Shown in the header, login pages, guest gallery and share preview fallback.",
    previewBg: "linear-gradient(135deg,#FAF7F2,#F3E4E7)", dark: false,
  },
  {
    kind: "wm-white", field: "wm_white_url", title: "Gallery logo — light",
    desc: "White / light logo printed on dark photos.",
    previewBg: "linear-gradient(135deg,#2b1a20,#521324)", dark: true,
  },
  {
    kind: "wm-black", field: "wm_black_url", title: "Gallery logo — dark",
    desc: "Black / dark logo printed on bright photos.",
    previewBg: "linear-gradient(135deg,#f6ead9,#e8d5c4)", dark: false,
  },
];

export default function LogoSettings() {
  const [settings, setSettings] = useState(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const [localPreview, setLocalPreview] = useState({});
  const inputs = useRef({});

  useEffect(() => {
    if (isDemoMode()) {
      setSettings({ site_logo_url: "", wm_white_url: "", wm_black_url: "",
        wm_default_size: 9, wm_default_position: "left" });
      return;
    }
    getLogoSettings()
      .then((d) => setSettings(d.settings))
      .catch((e) => setError(e.message));
  }, []);

  const onFile = async (kind, file) => {
    if (!file) return;
    setError(""); setNote("");
    if (file.size > 2 * 1024 * 1024) { setError("Logo must be under 2 MB."); return; }
    if (!/\.(png|jpe?g|webp)$/i.test(file.name)) {
      setError("Logo must be a PNG, JPG or WebP image."); return;
    }
    setLocalPreview((p) => ({ ...p, [kind]: URL.createObjectURL(file) }));
    if (isDemoMode()) { setNote("Demo preview only — nothing was uploaded."); return; }
    setBusy(kind);
    try {
      const d = await uploadLogo(kind, file);
      setSettings(d.settings);
      setNote("Logo saved. New photos will use it; re-apply logo on old photos to update them.");
    } catch (e) { setError(e.message); }
    finally { setBusy(""); }
  };

  const onReset = async (kind) => {
    setError(""); setNote("");
    setLocalPreview((p) => ({ ...p, [kind]: "" }));
    if (isDemoMode()) return;
    setBusy(kind);
    try {
      const d = await resetLogo(kind);
      setSettings(d.settings);
      setNote("Reset to the default Dknott logo.");
    } catch (e) { setError(e.message); }
    finally { setBusy(""); }
  };

  const saveDefaults = async (patch) => {
    const next = { ...settings, ...patch };
    setSettings(next);
    if (isDemoMode()) return;
    try {
      const d = await updateLogoDefaults({
        wm_default_size: next.wm_default_size,
        wm_default_position: next.wm_default_position,
      });
      setSettings(d.settings);
    } catch (e) { setError(e.message); }
  };

  if (!settings) return <p className="py-8 text-center text-sm text-warmgrey">Loading logo settings…</p>;

  return (
    <div className="space-y-4">
      {error && <p role="alert" className="rounded-[14px] border border-[rgba(214,69,69,0.4)] bg-[#FDF1F1] px-4 py-3 text-sm font-medium text-[#B32626]">{error}</p>}
      {note && <p role="status" className="flex items-center gap-2 rounded-[14px] bg-sage px-4 py-3 text-sm font-medium text-ink"><IconCheck size={16} />{note}</p>}

      {KINDS.map(({ kind, field, title, desc, previewBg, dark }) => {
        const url = localPreview[kind] || resolveUrl(settings[field] || "");
        const isCustom = Boolean(url);
        return (
          <section key={kind} className="rounded-[20px] border border-hairline bg-white p-4 sm:p-5">
            <div className="flex flex-wrap items-start gap-4">
              <div className="relative flex h-28 w-full shrink-0 items-end overflow-hidden rounded-[16px] border border-hairline sm:w-52"
                style={{ background: previewBg }}>
                {kind === "site" ? (
                  <img src={url || "/dknott-logo-round.svg"} alt={`${title} preview`}
                    className="absolute left-1/2 top-1/2 max-h-20 max-w-[70%] -translate-x-1/2 -translate-y-1/2 object-contain" />
                ) : (
                  <img src={url || "/dknott-logo.svg"} alt={`${title} preview`}
                    className="absolute bottom-[6%] max-h-16 object-contain"
                    style={{
                      width: `${Math.max(18, settings.wm_default_size * 2.2)}%`,
                      [settings.wm_default_position === "right" ? "right" : "left"]: "5%",
                      filter: url ? "drop-shadow(0 1px 6px rgba(0,0,0,0.45))"
                        : dark ? "invert(1) drop-shadow(0 1px 6px rgba(0,0,0,0.65))"
                        : "drop-shadow(0 1px 4px rgba(0,0,0,0.25))",
                    }} />
                )}
                <span className={`absolute right-2 top-2 rounded-full px-2 py-0.5 text-[10px] font-bold uppercase tracking-[0.12em] ${dark ? "bg-[rgba(255,255,255,0.18)] text-white" : "bg-white/80 text-wine"}`}>
                  {isCustom ? "Custom" : "Default"}
                </span>
              </div>
              <div className="min-w-0 flex-1">
                <h3 className="font-serif text-[20px] leading-tight text-ink">{title}</h3>
                <p className="mt-1 text-[13.5px] leading-relaxed text-warmgrey">{desc}</p>
                <p className="mt-1 text-[12px] text-warmgrey">PNG with transparent background works best. JPG/WebP also accepted, max 2 MB.</p>
                <div className="mt-3 flex flex-wrap gap-2">
                  <input ref={(el) => { inputs.current[kind] = el; }} type="file"
                    accept="image/png,image/jpeg,image/webp" className="hidden"
                    aria-label={`Upload ${title}`}
                    onChange={(e) => { onFile(kind, e.target.files?.[0]); e.target.value = ""; }} />
                  <button type="button" disabled={busy === kind}
                    onClick={() => inputs.current[kind]?.click()}
                    className="inline-flex min-h-[44px] items-center gap-2 rounded-full bg-wine px-4 py-2 text-sm font-semibold text-ivory transition hover:opacity-90 disabled:opacity-50">
                    <IconUpload size={16} />{busy === kind ? "Saving…" : isCustom ? "Change logo" : "Upload logo"}
                  </button>
                  {isCustom && (
                    <button type="button" disabled={busy === kind} onClick={() => onReset(kind)}
                      className="inline-flex min-h-[44px] items-center gap-2 rounded-full border border-hairline bg-white px-4 py-2 text-sm font-semibold text-ink transition hover:border-[#CFC2B2] disabled:opacity-50">
                      <IconRefresh size={15} />Reset to default
                    </button>
                  )}
                </div>
              </div>
            </div>
          </section>
        );
      })}

      <section className="rounded-[20px] border border-hairline bg-white p-4 sm:p-5">
        <h3 className="font-serif text-[20px] leading-tight text-ink">Gallery logo size &amp; position</h3>
        <p className="mt-1 text-[13.5px] leading-relaxed text-warmgrey">
          Default for new uploads. Existing photos keep their own size/position —
          use “Apply logo to all photos” in a photo&apos;s editor to update them.
        </p>
        <label className="mt-4 block text-sm font-semibold text-ink">
          Size — {settings.wm_default_size}% of photo width
          <input type="range" min="5" max="25" step="0.5" value={settings.wm_default_size}
            aria-label="Gallery logo size"
            onChange={(e) => setSettings((s) => ({ ...s, wm_default_size: Number(e.target.value) }))}
            onPointerUp={(e) => saveDefaults({ wm_default_size: Number(e.target.value) })}
            onKeyUp={(e) => saveDefaults({ wm_default_size: Number(e.target.value) })}
            className="mt-2 w-full accent-[#521324]" />
        </label>
        <div className="mt-3 flex gap-2" role="group" aria-label="Gallery logo position">
          {[["left", "Bottom left"], ["right", "Bottom right"]].map(([value, label]) => (
            <button key={value} type="button" aria-pressed={settings.wm_default_position === value}
              onClick={() => saveDefaults({ wm_default_position: value })}
              className={`min-h-[44px] rounded-full px-4 py-2 text-sm font-semibold transition ${settings.wm_default_position === value ? "bg-wine text-ivory" : "border border-hairline bg-white text-ink hover:border-[#CFC2B2]"}`}>
              {label}
            </button>
          ))}
        </div>
      </section>
    </div>
  );
}
