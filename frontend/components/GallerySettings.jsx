import { useEffect, useState } from "react";
import {
  getGallerySettings, updateGallerySettings, setGalleryPasscode,
  deleteGalleryFolder,
} from "../lib/api";
import { GALLERY_THEMES } from "./galleryThemes";

// ve.ai-inspired gallery settings: client/guest PIN display, download
// controls, online/offline, dates/expiry, visitor form, CTA,
// collaborators, insights, folder delete (type-to-confirm).
const field =
  "min-h-[44px] w-full rounded-[14px] border border-hairline bg-white px-3.5 py-2.5 text-sm text-ink outline-none focus:border-wine";
const label = "text-[13px] font-medium text-[#6F6A64]";
const btn =
  "inline-flex min-h-[44px] items-center justify-center rounded-full bg-wine px-5 py-2.5 text-sm font-semibold text-ivory disabled:opacity-50";
const btnGhost =
  "inline-flex min-h-[44px] items-center justify-center rounded-full border border-hairline bg-white px-5 py-2.5 text-sm font-semibold text-ink disabled:opacity-50";

function Toggle({ checked, onChange, text }) {
  return (
    <label className="flex min-h-[44px] cursor-pointer items-center justify-between gap-3">
      <span className="text-sm text-ink">{text}</span>
      <button type="button" role="switch" aria-checked={checked}
        onClick={() => onChange(!checked)}
        className={`relative h-7 w-12 shrink-0 rounded-full transition ${checked ? "bg-wine" : "bg-[#D8CEC0]"}`}>
        <span className={`absolute top-1 h-5 w-5 rounded-full bg-white transition-all ${checked ? "left-6" : "left-1"}`} />
      </button>
    </label>
  );
}

export default function GallerySettings({ gallery, folders, onChanged, onMediaChanged }) {
  const [g, setG] = useState(gallery);
  const [visitors, setVisitors] = useState([]);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [guestPin, setGuestPin] = useState("");
  const [collabEmail, setCollabEmail] = useState("");
  const [collabRole, setCollabRole] = useState("view");
  const [folderToDelete, setFolderToDelete] = useState("");
  const [folderConfirm, setFolderConfirm] = useState("");
  const readOnly = g.access === "view";

  useEffect(() => { setG(gallery); }, [gallery]);
  useEffect(() => {
    let live = true;
    getGallerySettings(gallery.id)
      .then((d) => { if (live) { setG(d.gallery); setVisitors(d.visitors || []); } })
      .catch(() => {});
    return () => { live = false; };
  }, [gallery.id]);

  const apply = (data) => {
    if (data.gallery) { setG(data.gallery); onChanged && onChanged(data.gallery); }
  };
  const save = async (fields, msg = "Saved.") => {
    setBusy(true); setNote("");
    try { apply(await updateGallerySettings(g.id, fields)); setNote(msg); }
    catch (e) { setNote(e.message); }
    finally { setBusy(false); }
  };

  return (
    <div className="mt-6 space-y-6 border-t border-hairline pt-5">
      <div>
        <p className="font-serif text-xl text-ink">Gallery settings</p>
        {readOnly && <p className={label}>You have view access to this gallery.</p>}
        {note && <p className="mt-1 text-[13px] text-wine">{note}</p>}
      </div>

      {/* PIN display */}
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="rounded-[14px] border border-hairline bg-[#FAF7F2] p-3.5">
          <p className={label}>Client PIN</p>
          <p className="mt-1 text-lg font-bold tracking-[0.3em] text-ink">
            {g.pin_display || (g.has_passcode ? "••••" : "Not set")}
          </p>
          {g.has_passcode && !g.pin_display && (
            <p className={label}>Set the PIN once to display it here.</p>)}
        </div>
        <div className="rounded-[14px] border border-hairline bg-[#FAF7F2] p-3.5">
          <p className={label}>Guest PIN {g.guest_pin_enabled ? "(on)" : "(off)"}</p>
          <p className="mt-1 text-lg font-bold tracking-[0.3em] text-ink">
            {g.guest_pin_display || (g.has_guest_pin ? "••••" : "Not set")}
          </p>
          {!readOnly && (
            <div className="mt-2 flex gap-2">
              <input className={field} value={guestPin} inputMode="numeric" maxLength={4}
                placeholder="4-digit guest PIN" aria-label="Guest PIN"
                onChange={(e) => setGuestPin(e.target.value.replace(/\D/g, "").slice(0, 4))} />
              <button className={btn} disabled={busy || guestPin.length !== 4}
                onClick={async () => {
                  setBusy(true);
                  try {
                    apply(await setGalleryPasscode(g.id, undefined, { guest_passcode: guestPin }));
                    setGuestPin(""); setNote("Guest PIN set.");
                  } catch (e) { setNote(e.message); } finally { setBusy(false); }
                }}>Set</button>
              {g.guest_pin_enabled && (
                <button className={btnGhost} disabled={busy}
                  onClick={async () => {
                    try { apply(await setGalleryPasscode(g.id, undefined, { guest_pin_enabled: false })); }
                    catch (e) { setNote(e.message); }
                  }}>Off</button>)}
            </div>)}
        </div>
      </div>

      {/* Contact number for WhatsApp share text */}
      <label className="block max-w-sm"><span className={label}>
        Contact number (included in WhatsApp message)</span>
        <input className={field} type="tel" placeholder="+91 98765 43210"
          defaultValue={g.contact_number || ""} disabled={readOnly}
          key={g.contact_number || ""}
          onBlur={(e) => { if (e.target.value.trim() !== (g.contact_number || ""))
            save({ contact_number: e.target.value.trim() }, "Contact number saved."); }} />
      </label>

      {/* Online / dates */}
      <div className="grid gap-3 sm:grid-cols-3">
        <Toggle text={g.is_online ? "Gallery online" : "Gallery offline"}
          checked={!!g.is_online} onChange={(v) => !readOnly && save({ is_online: v })} />
        <label className="block"><span className={label}>Gallery date</span>
          <input type="date" className={field} value={g.gallery_date || ""} disabled={readOnly}
            onChange={(e) => save({ gallery_date: e.target.value })} /></label>
        <label className="block"><span className={label}>Expiry date (auto offline after)</span>
          <input type="date" className={field} value={g.expiry_date || ""} disabled={readOnly}
            onChange={(e) => save({ expiry_date: e.target.value })} /></label>
      </div>
      {!g.is_live && <p className="text-[13px] font-semibold text-wine">
        Guests cannot open this gallery right now (offline or expired). Admin preview still works.</p>}

      {/* Downloads */}
      <div className="grid gap-3 sm:grid-cols-2">
        {[["client_download", "Client downloads"], ["guest_download", "Guest downloads"]].map(([key, text]) => (
          <label key={key} className="block"><span className={label}>{text}</span>
            <select className={field} value={g[key] || "optimized"} disabled={readOnly}
              onChange={(e) => save({ [key]: e.target.value })}>
              <option value="optimized">Optimized (watermarked)</option>
              <option value="originals">Originals</option>
              <option value="off">Downloads off</option>
            </select></label>
        ))}
      </div>

      {/* Visitor form + CTA + theme */}
      <div className="grid gap-3 sm:grid-cols-2">
        <Toggle text="Visitor details form (name / email / phone)"
          checked={!!g.visitor_form_enabled}
          onChange={(v) => !readOnly && save({ visitor_form_enabled: v })} />
        <div className="sm:col-span-2">
          <span className={label}>Gallery style / theme — gradient themes match the couple's vibe</span>
          <div className="mt-2 grid grid-cols-3 gap-2 sm:grid-cols-5" role="group" aria-label="Gallery theme">
            <button type="button" disabled={readOnly || busy} aria-pressed={!g.theme}
              onClick={() => save({ theme: "" }, "Theme: guest's own choice.")}
              className={`min-h-[64px] rounded-[14px] border bg-white p-2 text-left transition disabled:opacity-50 ${!g.theme ? "border-wine ring-2 ring-[rgba(82,19,36,0.25)]" : "border-hairline"}`}>
              <span className="block h-7 rounded-[8px] border border-hairline"
                style={{ background: "linear-gradient(135deg,#FAF7F2 50%,#E7DFD6 50%)" }} />
              <span className="mt-1.5 block text-xs font-semibold text-ink">
                Guest's choice{!g.theme ? " ✓" : ""}</span>
            </button>
            {GALLERY_THEMES.map((t) => {
              const active = g.theme === t.id;
              return (
                <button key={t.id} type="button" disabled={readOnly || busy}
                  aria-pressed={active} title={t.name}
                  onClick={() => save({ theme: t.id }, `Theme: ${t.name}.`)}
                  className={`min-h-[64px] rounded-[14px] border bg-white p-2 text-left transition disabled:opacity-50 ${active ? "border-wine ring-2 ring-[rgba(82,19,36,0.25)]" : "border-hairline"}`}>
                  <span className="block h-7 rounded-[8px]"
                    style={{ background: t.gradient || t.ground }} />
                  <span className="mt-1.5 block truncate text-xs font-semibold text-ink">
                    {t.name}{t.isGradient ? " ✦" : ""}{active ? " ✓" : ""}</span>
                </button>
              );
            })}
          </div>
          <p className={label}>✦ gradient theme — paints the guest gallery background, hero and buttons.</p>
        </div>
      </div>
      <Toggle text="Call to action on gallery" checked={!!g.cta_enabled}
        onChange={(v) => !readOnly && save({ cta_enabled: v })} />
      {g.cta_enabled && (
        <div className="grid gap-3 sm:grid-cols-2">
          <input className={field} placeholder="CTA text, e.g. Book your date"
            defaultValue={g.cta_text || ""} disabled={readOnly}
            onBlur={(e) => save({ cta_text: e.target.value })} />
          <input className={field} placeholder="https://…" defaultValue={g.cta_url || ""}
            disabled={readOnly} onBlur={(e) => save({ cta_url: e.target.value })} />
        </div>)}

      {/* Insights + visitors */}
      <div>
        <p className={label}>Insights</p>
        <div className="mt-2 grid grid-cols-4 gap-2 text-center">
          {[["Views", g.insights?.views], ["PIN opens", g.insights?.pin_opens],
            ["Downloads", g.insights?.downloads], ["Visitors", g.insights?.visitors]]
            .map(([t, v]) => (
              <div key={t} className="rounded-[14px] border border-hairline bg-[#FAF7F2] p-3">
                <p className="text-lg font-bold text-ink">{v ?? 0}</p>
                <p className={label}>{t}</p>
              </div>))}
        </div>
        {visitors.length > 0 && (
          <ul className="mt-3 max-h-40 space-y-1 overflow-auto text-sm text-ink">
            {[...visitors].reverse().map((v, i) => (
              <li key={i}>{v.name} · {v.email || "—"} · {v.phone || "—"} ({v.role})</li>))}
          </ul>)}
      </div>

      {/* Collaborators (owner only) */}
      {g.access === "owner" && (
        <div>
          <p className={label}>Collaborators (existing Dknott admin accounts)</p>
          <ul className="mt-2 space-y-1 text-sm text-ink">
            {(g.collaborators || []).map((c) => (
              <li key={c.user_id} className="flex items-center justify-between gap-2">
                <span>{c.email} — {c.role}</span>
                <button className="text-wine underline" disabled={busy}
                  onClick={() => save({ collaborators: g.collaborators.filter((x) => x.user_id !== c.user_id) }, "Collaborator removed.")}>
                  Remove</button>
              </li>))}
          </ul>
          <div className="mt-2 flex flex-wrap gap-2">
            <input className={`${field} min-w-[220px] flex-1`} placeholder="Admin email"
              value={collabEmail} onChange={(e) => setCollabEmail(e.target.value)} />
            <select className={`${field} w-32`} value={collabRole}
              onChange={(e) => setCollabRole(e.target.value)}>
              <option value="view">View</option><option value="edit">Edit</option>
            </select>
            <button className={btn} disabled={busy || !collabEmail.trim()}
              onClick={() => save({ collaborators: [...(g.collaborators || []),
                { email: collabEmail.trim(), role: collabRole }] }, "Collaborator added.")
                .then(() => setCollabEmail(""))}>Add</button>
          </div>
        </div>)}

      {/* Folder delete type-to-confirm */}
      {!readOnly && folders?.length > 0 && (
        <div className="rounded-[14px] border border-[#E5C4C4] bg-[#FDF3F3] p-3.5">
          <p className="text-sm font-semibold text-ink">Delete a folder / album</p>
          <div className="mt-2 flex flex-wrap gap-2">
            <select className={`${field} w-44`} value={folderToDelete}
              onChange={(e) => { setFolderToDelete(e.target.value); setFolderConfirm(""); }}>
              <option value="">Choose folder…</option>
              {folders.map((f) => <option key={f} value={f}>{f}</option>)}
            </select>
            <input className={`${field} min-w-[200px] flex-1`}
              placeholder={folderToDelete ? `Type "${folderToDelete}" to confirm` : "Type folder name"}
              value={folderConfirm} onChange={(e) => setFolderConfirm(e.target.value)} />
            <button className="inline-flex min-h-[44px] items-center rounded-full bg-[#B3261E] px-5 text-sm font-semibold text-white disabled:opacity-50"
              disabled={busy || !folderToDelete || folderConfirm !== folderToDelete}
              onClick={async () => {
                setBusy(true);
                try {
                  const d = await deleteGalleryFolder(g.id, folderToDelete, folderConfirm);
                  setNote(`Deleted ${d.deleted} file(s) from ${d.folder}.`);
                  setFolderToDelete(""); setFolderConfirm("");
                  onMediaChanged && onMediaChanged();
                } catch (e) { setNote(e.message); } finally { setBusy(false); }
              }}>Delete folder</button>
          </div>
          <p className={label}>All photos in the folder are permanently deleted.</p>
        </div>)}
    </div>
  );
}
