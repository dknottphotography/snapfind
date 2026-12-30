import { useEffect, useRef, useState } from "react";
import {
  getGallerySettings, updateGallerySettings, setGalleryPasscode,
  resetGalleryLockout,
  isDemoMode, safeHttpsUrl,
} from "../lib/api";
import { GALLERY_THEMES } from "./galleryThemes";
import {
  IconLock, IconDownload, IconEye, IconPalette, IconUsers,
  IconChart, IconShield, IconPhone, IconCheck, IconChevronDown,
} from "./icons";

// Gallery settings — editorial section cards. Every change saves
// instantly (same API calls as before); the sticky bar above the
// sections always shows the gallery's live status + last saved note.
// (It sticks to the TOP of the scroll area: as a bottom bar it floated
// over the Downloads heading on first open.)
const field =
  "min-h-[48px] w-full rounded-[14px] border border-hairline bg-ivory px-3.5 py-2.5 text-base text-ink outline-none transition placeholder:text-[#B4AA9C] focus:border-wine focus:bg-white focus:ring-2 focus:ring-[rgba(82,19,36,0.14)] disabled:opacity-50 sm:text-sm";
const label = "text-sm font-semibold text-ink";
const help = "mt-0.5 break-words text-[13px] leading-relaxed text-warmgrey";
const btn =
  "inline-flex min-h-[48px] items-center justify-center gap-2 rounded-full bg-wine px-5 py-2.5 text-sm font-semibold text-ivory shadow-soft transition hover:bg-wine-deep disabled:opacity-40 disabled:shadow-none";
const btnGhost =
  "inline-flex min-h-[48px] items-center justify-center rounded-full border border-hairline bg-white px-5 py-2.5 text-sm font-semibold text-ink transition hover:border-[#CFC2B2] disabled:opacity-40";
const btnSmall =
  "inline-flex min-h-[48px] shrink-0 items-center justify-center rounded-full bg-wine px-4 py-2.5 text-sm font-semibold text-ivory shadow-soft transition hover:bg-wine-deep disabled:opacity-40 disabled:shadow-none";
const btnGhostSmall =
  "inline-flex min-h-[48px] shrink-0 items-center justify-center rounded-full border border-hairline bg-white px-4 py-2.5 text-sm font-semibold text-ink transition hover:border-[#CFC2B2] disabled:opacity-40";

function Section({ icon: Icon, title, sub, children, danger = false }) {
  const [open, setOpen] = useState(true);
  return (
    <section className={`min-w-0 scroll-mt-28 overflow-hidden rounded-[24px] border bg-white shadow-soft ${
      danger ? "border-[#EBC9C9]" : "border-hairline"}`}>
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}
        className="flex min-h-[64px] w-full min-w-0 items-start gap-3 p-4 text-left sm:gap-3.5 sm:p-6 sm:pb-0">
        <span className={`flex h-11 w-11 shrink-0 items-center justify-center rounded-full ${
          danger ? "bg-[#FDF1F1] text-[#B32626]" : "bg-wine-soft text-wine"}`}>
          <Icon size={20} />
        </span>
        <span className="min-w-0 flex-1">
          <span className="block break-words font-serif text-[22px] leading-tight text-ink">{title}</span>
          {sub && <span className={`block whitespace-normal ${help}`}>{sub}</span>}
        </span>
        <span aria-hidden="true" className={`mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-full border border-hairline bg-wine-soft text-wine transition-transform duration-300 ${open ? "rotate-180" : ""}`}>
          <IconChevronDown size={18} />
        </span>
      </button>
      {open && <div className="px-4 pb-5 pt-4 sm:px-6 sm:pb-6 sm:pt-5">{children}</div>}
    </section>
  );
}

function Toggle({ checked, onChange, text, sub, disabled }) {
  return (
    <div className="flex min-h-[56px] items-center justify-between gap-3 py-1">
      <div className="min-w-0 flex-1">
        <p className="text-[15px] font-semibold leading-snug text-ink">{text}</p>
        {sub && <p className={help}>{sub}</p>}
      </div>
      <button type="button" role="switch" aria-checked={checked} aria-label={text}
        disabled={disabled}
        onClick={() => onChange(!checked)}
        className="relative h-11 w-16 shrink-0 rounded-full transition disabled:opacity-40">
        <span aria-hidden="true" className={`absolute inset-x-1 top-1/2 h-8 -translate-y-1/2 rounded-full transition ${
          checked ? "bg-wine" : "bg-[#D8CEC0]"}`} />
        <span className={`absolute top-1/2 flex h-6 w-6 -translate-y-1/2 items-center justify-center rounded-full bg-white shadow transition-all ${
          checked ? "left-[32px]" : "left-2"}`}>
          {checked && <IconCheck size={12} className="text-wine" />}
        </span>
      </button>
    </div>
  );
}

function PinDigits({ pin, fallback }) {
  const shown = pin || fallback;
  if (!shown) return <p className="text-sm text-warmgrey">Not set yet</p>;
  return (
    <div className="flex max-w-[280px] gap-2" aria-label={`PIN ${shown}`}>
      {shown.split("").map((d, i) => (
        <span key={i} className="flex h-[52px] min-w-0 flex-1 items-center justify-center rounded-[12px] border border-hairline bg-white font-serif text-[24px] text-wine">
          {d}
        </span>
      ))}
    </div>
  );
}

const DOWNLOAD_OPTIONS = [
  ["optimized", "Optimized", "Watermarked, smaller files"],
  ["originals", "Originals", "Full quality, no watermark"],
  ["off", "Off", "No downloads allowed"],
];

function DownloadControl({ title, who, value, onChange, disabled }) {
  return (
    <div>
      <p className={label}>{title}</p>
      <p className={help}>{who}</p>
      <div className="mt-2.5 grid grid-cols-3 gap-1 rounded-[20px] border border-hairline bg-ivory p-1 sm:rounded-full"
        role="group" aria-label={title}>
        {DOWNLOAD_OPTIONS.map(([v, text]) => (
          <button key={v} type="button" disabled={disabled} aria-pressed={value === v}
            onClick={() => onChange(v)}
            className={`min-h-[48px] rounded-full px-1 text-[13px] font-semibold leading-tight transition disabled:opacity-40 sm:px-2 sm:text-sm ${
              value === v ? "bg-wine text-ivory shadow-soft" : "text-warmgrey hover:text-ink"}`}>
            {text}
          </button>
        ))}
      </div>
      <p className={`${help} mt-2 px-1`}>
        {DOWNLOAD_OPTIONS.find(([v]) => v === value)?.[2]}
      </p>
    </div>
  );
}


// Today in IST as YYYY-MM-DD (matches backend auto-fill).
function todayIST() {
  return new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Kolkata", year: "numeric", month: "2-digit", day: "2-digit",
  }).format(new Date());
}

export default function GallerySettings({ gallery, folders, onChanged, onMediaChanged, defaultContactNumber = "", inPanel = false }) {
  const [g, setG] = useState(gallery);
  const [visitors, setVisitors] = useState([]);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [guestPin, setGuestPin] = useState("");
  const [collabEmail, setCollabEmail] = useState("");
  const [collabRole, setCollabRole] = useState("view");
  const [noteError, setNoteError] = useState(false);
  const [confirmRemoveId, setConfirmRemoveId] = useState(null);
  const readOnly = g.access === "view";
  const dirtyRef = useRef(false);
  const [ctaText, setCtaText] = useState(gallery.cta_text || "");
  const [ctaUrl, setCtaUrl] = useState(gallery.cta_url || "");
  const [contact, setContact] = useState(gallery.contact_number || "");

  // Parent polls refresh the gallery prop; never overwrite edits the
  // photographer is making (or an in-flight save) with async defaults.
  useEffect(() => {
    if (gallery.id !== g.id) { dirtyRef.current = false; setG(gallery); return; }
    if (!dirtyRef.current && !busy) setG(gallery);
  }, [gallery]); // eslint-disable-line react-hooks/exhaustive-deps
  // Switching gallery must not leak the previous gallery's visitors,
  // PIN/collaborator inputs or notes into this one.
  useEffect(() => {
    setVisitors([]); setNote(""); setNoteError(false);
    setGuestPin(""); setCollabEmail(""); setConfirmRemoveId(null);
    if (isDemoMode()) return; // demo preview: sample data, no real API
    let live = true;
    getGallerySettings(gallery.id)
      .then((d) => { if (live) {
        setVisitors(d.visitors || []);
        if (!dirtyRef.current) {
          setG(d.gallery);
          setCtaText(d.gallery.cta_text || ""); setCtaUrl(d.gallery.cta_url || "");
          setContact(d.gallery.contact_number || "");
        } else {
          // Keep local edits; only refresh insights from the fetch.
          setG((prev) => ({ ...prev, insights: d.gallery.insights }));
        }
      } })
      .catch(() => {});
    return () => { live = false; };
  }, [gallery.id]);

  const apply = (data) => {
    if (data.gallery) { setG(data.gallery); onChanged && onChanged(data.gallery); }
  };
  const say = (msg, isError = false) => { setNote(msg); setNoteError(isError); };
  const save = async (fields, msg = "Saved.") => {
    dirtyRef.current = true;
    if (isDemoMode()) {
      say("Demo preview — settings changes are disabled and nothing was sent.");
      return false;
    }
    if (busy) { say("Still saving the last change — try again in a moment.", true); return false; }
    const galleryId = g.id;
    setBusy(true); say("");
    try {
      const data = await updateGallerySettings(galleryId, fields);
      if (galleryId !== gallery.id) return true; // switched away mid-save
      apply(data); say(msg); return true;
    } catch (e) { say(e.message, true); return false; }
    finally { setBusy(false); }
  };

  const livePill = (
    <span className={`inline-flex shrink-0 items-center gap-2 rounded-full px-3.5 py-1.5 text-[12.5px] font-bold ${
      g.is_live ? "bg-sage text-[#1E6B45]" : "bg-[#FDF1F1] text-[#B32626]"}`}>
      <span className={`h-2 w-2 rounded-full ${g.is_live ? "bg-success" : "bg-danger"}`} />
      {g.is_live ? "Live for guests" : "Hidden from guests"}
    </span>
  );

  // Sticky status bar — sticks to the top of the scroll area so it can
  // never float over a section heading (the old bottom bar covered the
  // Downloads heading on first open). Solid background: section text
  // passing underneath must not show through and fight the message.
  const statusBar = (
    <div className={`sticky top-2 z-20 mt-4 flex items-center gap-3 rounded-[20px] border px-4 py-2.5 shadow-float sm:rounded-full ${
      noteError ? "border-[rgba(214,69,69,0.45)] bg-[#FDF1F1]" : "border-hairline bg-ivory"}`}>
      <span className={`h-2.5 w-2.5 shrink-0 rounded-full ${busy ? "animate-pulse bg-gold" : noteError ? "bg-danger" : g.is_live ? "bg-success" : "bg-danger"}`} />
      <p className={`min-w-0 flex-1 break-words text-[13px] font-medium leading-snug ${noteError ? "text-[#B32626]" : "text-ink"}`}
        role={noteError ? "alert" : "status"}>
        {busy ? "Saving…" : note || (g.is_live
          ? "Gallery is live — every change saves instantly."
          : "Gallery is hidden from guests.")}
      </p>
      {note && !busy && (
        <button type="button" aria-label="Dismiss settings message"
          onClick={() => say("")}
          className="-my-1 flex h-10 w-10 shrink-0 items-center justify-center rounded-full text-warmgrey transition hover:bg-white">
          ×
        </button>)}
      <span className="hidden shrink-0 text-[12px] font-semibold text-warmgrey sm:block">
        PIN {g.pin_display || "••••"}{g.guest_pin_enabled ? ` · Guest ${g.guest_pin_display || "••••"}` : ""}
      </span>
    </div>
  );

  return (
    <div className={`${inPanel ? "min-w-0" : "mt-10 min-w-0"} [&_a]:scroll-mt-28 [&_button]:scroll-mt-28 [&_input]:scroll-mt-28`}>
      {inPanel ? (
        <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2">
          <p className={`${help} min-w-[min(100%,200px)] flex-1`}>Changes save instantly — no save button to hunt for.</p>
          {livePill}
        </div>
      ) : (
      <div className="flex flex-wrap items-end justify-between gap-x-3 gap-y-3">
        <div className="min-w-0 flex-1">
          <p className="eyebrow">Control room</p>
          <h2 className="mt-1 font-serif text-[30px] leading-tight text-ink sm:text-[28px]">
            Gallery <em className="text-wine">settings</em>
          </h2>
          <p className={help}>Changes save instantly — no save button to hunt for.</p>
        </div>
        {livePill}
      </div>
      )}
      {readOnly && (
        <p className="mt-3 rounded-[14px] bg-lavender px-4 py-3 text-sm text-ink">
          You have view access — settings are read-only for you.
        </p>
      )}

      {statusBar}

      <div className={inPanel ? "mt-3.5 grid grid-cols-[minmax(0,1fr)] gap-3.5" : "mt-4 grid grid-cols-[minmax(0,1fr)] gap-3.5 sm:gap-4 min-[1700px]:grid-cols-2"}>
        {/* Access / PINs */}
        <Section icon={IconLock} title="Who can open it"
          sub="The couple uses the client PIN. Family & friends can get a separate guest PIN.">
          <div className="grid gap-4 sm:grid-cols-2">
            <div className="rounded-[18px] bg-ivory p-4 sm:p-5">
              <p className="eyebrow-grey">Client PIN · couple</p>
              <div className="mt-2.5">
                <PinDigits pin={g.pin_display} fallback={g.has_passcode ? "••••" : ""} />
              </div>
              <p className={`${help} mt-2.5`}>
                {g.has_passcode && !g.pin_display
                  ? "Re-set the PIN once in the gallery header and it will show here."
                  : "Full access, including downloads you allow below."}
              </p>
            </div>
            <div className="rounded-[18px] bg-ivory p-4 sm:p-5">
              <p className="eyebrow-grey">
                Guest PIN · {g.guest_pin_enabled ? "on" : "off"}
              </p>
              <div className="mt-2.5">
                <PinDigits pin={g.guest_pin_display} fallback={g.has_guest_pin ? "••••" : ""} />
              </div>
              {!readOnly && (
                <div className="mt-3 flex flex-wrap gap-2">
                  <input className={`${field} min-w-0 flex-1 basis-[120px] text-center tracking-[0.35em]`}
                    type="password" autoComplete="off"
                    value={guestPin} inputMode="numeric" maxLength={4}
                    placeholder="4 digits" aria-label="Guest PIN"
                    onChange={(e) => setGuestPin(e.target.value.replace(/\D/g, "").slice(0, 4))} />
                  <button className={btnSmall} disabled={busy || guestPin.length !== 4}
                    onClick={async () => {
                      if (isDemoMode()) { say("Demo preview — settings changes are disabled and nothing was sent."); return; }
                      setBusy(true);
                      try {
                        apply(await setGalleryPasscode(g.id, undefined, { guest_passcode: guestPin }));
                        setGuestPin(""); say("Guest PIN set.");
                      } catch (e) { say(e.message, true); } finally { setBusy(false); }
                    }}>Set</button>
                  {guestPin.length > 0 && guestPin.length !== 4 && (
                    <span className="order-last w-full text-[12px] font-medium text-warmgrey">{4 - guestPin.length} more digit{guestPin.length === 3 ? "" : "s"}</span>)}
                  {g.guest_pin_enabled && (
                    <button className={btnGhostSmall} disabled={busy}
                      onClick={async () => {
                        if (isDemoMode()) { say("Demo preview — settings changes are disabled and nothing was sent."); return; }
                        setBusy(true);
                        try { apply(await setGalleryPasscode(g.id, undefined, { guest_pin_enabled: false })); say("Guest PIN turned off."); }
                        catch (e) { say(e.message, true); } finally { setBusy(false); }
                      }}>Off</button>)}
                </div>)}
            </div>
          </div>
          {!readOnly && (
            <button className={`${btnGhost} mt-4`} disabled={busy}
              onClick={async () => {
                if (isDemoMode()) { say("Demo preview — settings changes are disabled and nothing was sent."); return; }
                setBusy(true);
                try {
                  await resetGalleryLockout(g.id);
                  say("PIN lockout cleared — guests can try again.");
                } catch (e) { say(e.message, true); } finally { setBusy(false); }
              }}>Clear PIN lockout</button>)}
        </Section>

        {/* Downloads */}
        <Section icon={IconDownload} title="Downloads"
          sub="Choose what the couple and guests may save to their phones.">
          <div className="grid gap-5">
            <DownloadControl title="Couple can download" who="Client PIN"
              value={g.client_download || "optimized"} disabled={readOnly || busy}
              onChange={(v) => save({ client_download: v }, "Client downloads updated.")} />
            <DownloadControl title="Guests can download" who="Guest PIN"
              value={g.guest_download || "optimized"} disabled={readOnly || busy}
              onChange={(v) => save({ guest_download: v }, "Guest downloads updated.")} />
          </div>
        </Section>

        {/* Visibility & dates */}
        <Section icon={IconEye} title="Visibility & dates"
          sub="Take the gallery offline anytime — photos stay safe, guests just can't open it.">
          <Toggle text={g.is_online ? "Gallery is online" : "Gallery is offline"}
            sub={!g.is_live && g.is_online
              ? "Switch is on, but the expiry date has passed — guests still can't open it. Extend or clear the expiry below."
              : g.is_online ? "Anyone with the link + PIN can open it." : "Only you can preview it."}
            checked={!!g.is_online} disabled={readOnly || busy}
            onChange={(v) => !readOnly && save({ is_online: v })} />
          <div className="mt-4 grid gap-4 sm:grid-cols-2">
            <label className="block"><span className={label}>Event date</span>
              <input type="date" className={`${field} mt-1.5`} value={g.gallery_date || ""}
                disabled={readOnly || busy}
                onChange={(e) => save({ gallery_date: e.target.value },
                  e.target.value ? "Event date updated." : "Event date cleared.")} />
              <span className={help}>Auto-filled with the day this gallery was created — edit it if the event was on another day. Shown to the couple in their gallery.
                {!readOnly && g.gallery_date !== todayIST() && (
                  <button type="button" className="ml-2 font-bold text-wine underline underline-offset-2"
                    onClick={() => save({ gallery_date: todayIST() }, "Event date set to today.")}>
                    Use today</button>)}
                {!readOnly && g.gallery_date && (
                  <button type="button" className="ml-2 font-bold text-wine underline underline-offset-2"
                    onClick={() => save({ gallery_date: "" }, "Event date cleared.")}>
                    Clear date</button>)}
              </span></label>
            <label className="block"><span className={label}>Expiry date</span>
              <input type="date" className={`${field} mt-1.5`} value={g.expiry_date || ""}
                disabled={readOnly || busy}
                onChange={(e) => save({ expiry_date: e.target.value },
                  e.target.value && e.target.value < todayIST()
                    ? "Expiry saved — that date has passed, so guests can't open the gallery now."
                    : "Expiry date updated.")} />
              <span className={help}>{g.expiry_date && g.expiry_date < todayIST()
                ? "This date has passed — guests cannot open the gallery. Pick a future date or clear the expiry."
                : g.expiry_date
                  ? "Gallery goes offline automatically after this date."
                  : "Optional — leave blank and the gallery never expires."}
                {g.expiry_date && !readOnly && (
                  <button type="button" className="ml-2 font-bold text-wine underline underline-offset-2"
                    onClick={() => save({ expiry_date: "" }, "Expiry removed — gallery stays online.")}>
                    Clear expiry</button>)}
              </span>
            </label>
          </div>
          {!g.is_live && (
            <p className="mt-4 rounded-[14px] bg-[#FDF1F1] px-4 py-3 text-[13px] font-semibold text-[#B32626]">
              Guests cannot open this gallery right now (offline or expired). Your admin preview still works.
            </p>)}
        </Section>

        {/* Guest experience */}
        <Section icon={IconShield} title="Guest experience"
          sub="What guests see and do after entering the PIN.">
          <div className="divide-y divide-hairline">
            <Toggle text="Ask visitor details"
              sub="Name, email & phone before photos open — you see the list under Insights."
              checked={!!g.visitor_form_enabled} disabled={readOnly || busy}
              onChange={(v) => !readOnly && save({ visitor_form_enabled: v })} />
            <Toggle text="Show a call-to-action button"
              sub="A booking button inside the gallery, e.g. “Book your date”."
              checked={!!g.cta_enabled} disabled={readOnly || busy}
              onChange={(v) => !readOnly && save({ cta_enabled: v })} />
          </div>
          {g.cta_enabled && (
            <div className="mt-4 grid gap-3 sm:grid-cols-2">
              <label className="block"><span className={label}>Button text</span>
                <input className={`${field} mt-1.5`} placeholder="Book your date" maxLength={80}
                  value={ctaText} onChange={(e) => { dirtyRef.current = true; setCtaText(e.target.value); }}
                  disabled={readOnly || busy}
                  onBlur={(e) => {
                    const v = e.target.value.trim();
                    if (!v) {
                      setCtaText(g.cta_text || "");
                      say("Button text can't be blank while the button is on — not saved.", true);
                      return;
                    }
                    if (v !== (g.cta_text || "")) save({ cta_text: v }, "Button text saved.");
                  }} /></label>
              <label className="block"><span className={label}>Button link</span>
                <input className={`${field} mt-1.5`} placeholder="https://…" type="url" inputMode="url" maxLength={2048}
                  value={ctaUrl} onChange={(e) => { dirtyRef.current = true; setCtaUrl(e.target.value); }}
                  disabled={readOnly || busy}
                  onBlur={(e) => {
                    const raw = e.target.value.trim();
                    if (!raw) { save({ cta_url: "" }); return; }
                    const safe = safeHttpsUrl(raw);
                    if (!safe) {
                      setCtaUrl(g.cta_url || "");
                      say("Button link must be a full https:// address — not saved.", true);
                      return;
                    }
                    save({ cta_url: safe });
                  }} /></label>
            </div>)}
          <label className="mt-5 block">
            <span className={label}>
              <IconPhone size={15} className="mr-1.5 inline text-wine" />
              Contact number for WhatsApp message
            </span>
            <input className={`${field} mt-1.5 sm:max-w-sm`} type="tel" maxLength={20}
              placeholder="+91 98765 43210" value={contact}
              onChange={(e) => { dirtyRef.current = true; setContact(e.target.value); }}
              disabled={readOnly || busy}
              onBlur={(e) => {
                const v = e.target.value.trim();
                if (v === (g.contact_number || "")) return;
                if (v && v.replace(/\D/g, "").length < 7) {
                  setContact(g.contact_number || "");
                  say("That contact number looks too short — not saved.", true);
                  return;
                }
                save({ contact_number: v }, v ? "Contact number saved." : "Contact number cleared for this gallery.");
              }} />
            <span className={`${help} block`}>
              {g.contact_number
                ? "This gallery's number is added to the WhatsApp share message."
                : defaultContactNumber
                  ? `Blank = account default ${defaultContactNumber} is added to the WhatsApp message. Type a number to override for this gallery.`
                  : "No contact set — WhatsApp messages go without a contact number. Set one here, or an account default under User access → Account settings."}
            </span>
          </label>
        </Section>

        {/* Theme */}
        <Section icon={IconPalette} title="Gallery style"
          sub="Pick a colour mood for the couple's gallery. ✦ gradient themes paint the background, hero and buttons.">
          <div className="grid grid-cols-2 gap-2.5 min-[480px]:grid-cols-3 sm:grid-cols-4"
            role="group" aria-label="Gallery theme">
            <button type="button" disabled={readOnly || busy} aria-pressed={!g.theme}
              onClick={() => save({ theme: "" }, "Theme: guest's own choice.")}
              className={`group rounded-[16px] border bg-white p-2 text-left transition disabled:opacity-40 ${
                !g.theme ? "border-wine ring-2 ring-[rgba(82,19,36,0.25)]" : "border-hairline hover:border-[#CFC2B2]"}`}>
              <span className="relative block h-14 overflow-hidden rounded-[10px] border border-hairline"
                style={{ background: "linear-gradient(135deg,#FAF7F2 50%,#E7DFD6 50%)" }}>
                {!g.theme && (
                  <span className="absolute right-1.5 top-1.5 flex h-5 w-5 items-center justify-center rounded-full bg-wine text-ivory">
                    <IconCheck size={11} /></span>)}
              </span>
              <span className="mt-2 block text-[13px] font-bold leading-snug text-ink">Guest's choice</span>
              <span className="block text-xs text-warmgrey">They pick</span>
            </button>
            {GALLERY_THEMES.map((t) => {
              const active = g.theme === t.id;
              return (
                <button key={t.id} type="button" disabled={readOnly || busy}
                  aria-pressed={active} title={t.name}
                  onClick={() => save({ theme: t.id }, `Theme: ${t.name}.`)}
                  className={`group rounded-[16px] border bg-white p-2 text-left transition disabled:opacity-40 ${
                    active ? "border-wine ring-2 ring-[rgba(82,19,36,0.25)]" : "border-hairline hover:border-[#CFC2B2]"}`}>
                  <span className="relative block h-14 overflow-hidden rounded-[10px]"
                    style={{ background: t.gradient || t.ground }}>
                    {active && (
                      <span className="absolute right-1.5 top-1.5 flex h-5 w-5 items-center justify-center rounded-full bg-white text-wine shadow">
                        <IconCheck size={11} /></span>)}
                  </span>
                  <span className="mt-2 block text-[13px] font-bold leading-snug text-ink">
                    {t.name}{t.isGradient ? " ✦" : ""}</span>
                  <span className="block text-xs text-warmgrey">
                    {t.isGradient ? "Gradient" : t.dark ? "Dark" : "Light"}</span>
                </button>
              );
            })}
          </div>
        </Section>

        {/* Insights */}
        <Section icon={IconChart} title="Insights"
          sub="How this gallery is being enjoyed.">
          <div className={inPanel ? "grid grid-cols-2 gap-3" : "grid grid-cols-2 gap-3 min-[1700px]:grid-cols-4"}>
            {[["Views", g.insights?.views, "Gallery opened"],
              ["PIN opens", g.insights?.pin_opens, "Unlocked"],
              ["Downloads", g.insights?.downloads, "Photos saved"],
              ["Visitors", g.insights?.visitors, "Left details"]]
              .map(([t, v, sub]) => (
                <div key={t} className="rounded-[18px] bg-ivory px-3 py-4 text-center">
                  <p className="font-serif text-[34px] leading-none text-wine">{v ?? 0}</p>
                  <p className="mt-2 text-[12px] font-bold uppercase tracking-wide text-ink">{t}</p>
                  <p className="mt-0.5 text-xs text-warmgrey">{sub}</p>
                </div>))}
          </div>
          {visitors.length === 0 && (
            <p className={`${help} mt-3`}>No visitor details yet — they appear here when guests leave their name and contact.</p>)}
          {visitors.length > 0 && (
            <ul className="mt-4 max-h-48 divide-y divide-hairline overflow-auto">
              {[...visitors].reverse().map((v, i) => (
                <li key={i} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-3">
                  <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-wine-soft font-serif text-wine">
                    {(v.name || "?").charAt(0).toUpperCase()}
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-sm font-semibold text-ink">{v.name}</span>
                    <span className="block truncate text-[12.5px] text-warmgrey">
                      {v.email || "—"} · {v.phone || "—"}</span>
                  </span>
                  <span className="rounded-full bg-ivory px-2.5 py-1 text-[11px] font-bold capitalize text-warmgrey">
                    {v.role}</span>
                </li>))}
            </ul>)}
        </Section>

        {/* Collaborators */}
        {g.access === "owner" && (
          <Section icon={IconUsers} title="Team access"
            sub="Give another Dknott admin view or edit access to only this gallery.">
            {(g.collaborators || []).length === 0 && (
              <p className={help}>No collaborators yet — add a teammate below.</p>)}
            {(g.collaborators || []).length > 0 && (
              <ul className="divide-y divide-hairline">
                {(g.collaborators || []).map((c) => (
                  <li key={c.user_id} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-3">
                    <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-lavender font-serif text-ink">
                      {(c.email || "?").charAt(0).toUpperCase()}
                    </span>
                    <span className="min-w-0 flex-1 truncate text-sm font-medium text-ink">{c.email}</span>
                    <span className="rounded-full bg-ivory px-2.5 py-1 text-[11px] font-bold capitalize text-warmgrey">
                      {c.role}</span>
                    {confirmRemoveId === c.user_id ? (
                      <span className="inline-flex items-center gap-1">
                        <button className="min-h-[44px] px-2 text-sm font-bold text-[#B32626] underline underline-offset-2 disabled:opacity-40"
                          disabled={busy}
                          onClick={async () => {
                            if (await save({ collaborators: g.collaborators.filter((x) => x.user_id !== c.user_id) }, "Collaborator removed."))
                              setConfirmRemoveId(null);
                          }}>Confirm remove</button>
                        <button className="min-h-[44px] px-2 text-sm font-semibold text-warmgrey underline underline-offset-2"
                          onClick={() => setConfirmRemoveId(null)}>Keep</button>
                      </span>
                    ) : (
                      <button className="min-h-[44px] px-2 text-sm font-semibold text-[#B32626] underline underline-offset-2 disabled:opacity-40"
                        disabled={busy}
                        onClick={() => setConfirmRemoveId(c.user_id)}>
                        Remove</button>
                    )}
                  </li>))}
              </ul>)}
            <div className="mt-3 flex flex-wrap gap-2">
              <input className={`${field} min-w-0 flex-[1_1_100%] sm:flex-1`} placeholder="Teammate's admin email" type="email" maxLength={254}
                value={collabEmail} onChange={(e) => setCollabEmail(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key !== "Enter") return;
                  e.preventDefault();
                  document.getElementById(`collab-add-${g.id}`)?.click();
                }} />
              <div className="grid flex-1 grid-cols-2 gap-1 rounded-full border border-hairline bg-ivory p-1 sm:flex-none"
                role="group" aria-label="Collaborator role">
                {[["view", "View"], ["edit", "Edit"]].map(([v, text]) => (
                  <button key={v} type="button" aria-pressed={collabRole === v}
                    onClick={() => setCollabRole(v)}
                    className={`min-h-[44px] rounded-full px-4 text-sm font-semibold transition ${
                      collabRole === v ? "bg-wine text-ivory" : "text-warmgrey"}`}>{text}</button>
                ))}
              </div>
              <button id={`collab-add-${g.id}`} className={`${btn} flex-1 sm:flex-none`} disabled={busy || !collabEmail.trim()}
                onClick={async () => {
                  const email = collabEmail.trim();
                  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
                    say("Enter a valid email address for the collaborator.", true);
                    return;
                  }
                  if ((g.collaborators || []).some((c) => (c.email || "").toLowerCase() === email.toLowerCase())) {
                    say("That teammate already has access to this gallery.", true);
                    return;
                  }
                  if (await save({ collaborators: [...(g.collaborators || []),
                    { email, role: collabRole }] }, "Collaborator added."))
                    setCollabEmail("");
                }}>Add</button>
            </div>
            <p className={help}>{collabEmail.trim() ? "They must already have a Dknott admin account with this email." : "Type a teammate's email to enable Add. They must already have a Dknott admin account."}</p>
          </Section>)}

      </div>
    </div>
  );
}
