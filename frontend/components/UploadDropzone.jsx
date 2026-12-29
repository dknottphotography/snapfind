import { useEffect, useRef, useState } from "react";
import { IconUpload, IconCheck } from "./icons";

// "Photo tray" dropzone: film-frame corner brackets, a wine medallion
// that lifts while dragging, and a release-to-add state. Themed via the
// workspace CSS variables (--ws-*) with wine/ivory fallbacks, so it
// recolours with the gallery style and still looks right in Events.
export default function UploadDropzone({
  onFiles,
  multiple = true,
  accept = ".jpg,.jpeg,.png,.webp,.gif,.mp4,.mov,.webm,.m4v",
  label = "Drop images here or click to browse",
  hint = "JPG, PNG, WebP, GIF, MP4, MOV, WebM or M4V",
  validateFiles = null,
  compact = false,
  folderName = "",
  uploading = false,
  disabled = false,
}) {
  const inputRef = useRef(null);
  const dragDepth = useRef(0);
  const [dragOver, setDragOver] = useState(false);
  const [files, setFiles] = useState([]);
  const [rejection, setRejection] = useState("");

  // Locked while a batch is in flight (or still listed): a second drop
  // must never look accepted and then silently vanish. Parents that
  // pass `uploading` auto-clear the list when the batch finishes;
  // parents that don't leave Clear as the explicit unlock.
  const locked = disabled || uploading || files.length > 0;
  const wasUploading = useRef(false);
  useEffect(() => {
    if (wasUploading.current && !uploading) {
      setFiles([]);
      if (inputRef.current) inputRef.current.value = "";
    }
    wasUploading.current = uploading;
  }, [uploading]);

  const pick = (list) => {
    if (locked) return;
    const picked = [...list];
    if (!picked.length) return;
    const filtered = validateFiles
      ? validateFiles(picked)
      : { accepted: picked, message: "" };
    const arr = filtered.accepted || [];
    setRejection(filtered.message || "");
    if (inputRef.current) inputRef.current.value = "";
    if (!arr.length) return;
    setFiles(multiple ? arr : [arr[0]]);
    onFiles(multiple ? arr : [arr[0]]);
  };

  const clear = () => {
    setFiles([]);
    setRejection("");
    if (inputRef.current) inputRef.current.value = "";
  };

  const corner = "pointer-events-none absolute h-5 w-5 transition-all duration-300";
  const cornerStyle = { borderColor: "var(--ws-accent,#521324)" };

  return (
    <div>
      <div
        data-upload-drop=""
        role="button"
        tabIndex={locked ? -1 : 0}
        aria-disabled={locked}
        aria-label={locked ? "Upload in progress — wait for it to finish before adding more" : label}
        onClick={() => { if (!locked) inputRef.current?.click(); }}
        onKeyDown={(e) => {
          if (locked) return;
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            inputRef.current?.click();
          }
        }}
        onDragEnter={(e) => {
          e.preventDefault();
          if (locked) return;
          dragDepth.current += 1;
          setDragOver(true);
        }}
        onDragOver={(e) => e.preventDefault()}
        onDragLeave={() => {
          dragDepth.current = Math.max(0, dragDepth.current - 1);
          if (!dragDepth.current) setDragOver(false);
        }}
        onDrop={(e) => {
          e.preventDefault();
          dragDepth.current = 0;
          setDragOver(false);
          pick(e.dataTransfer.files);
        }}
        className={`group relative flex flex-col items-center justify-center overflow-hidden rounded-[20px] text-center outline-none transition-all duration-300 focus-visible:ring-2 focus-visible:ring-[var(--ws-accent,#521324)] ${locked ? "cursor-not-allowed opacity-75" : "cursor-pointer"} ${
          compact ? "min-h-[248px] px-4 py-6 sm:py-7" : "px-5 py-10 sm:px-6 sm:py-12"
        } ${dragOver ? "scale-[1.01]" : ""}`}
        style={{
          background: dragOver
            ? "var(--ws-btn,linear-gradient(120deg,#521324,#A12B4C))"
            : "var(--ws-soft2,#FAF7F2)",
          boxShadow: dragOver
            ? "0 18px 44px -14px rgba(82,19,36,0.55)"
            : "inset 0 0 0 1px var(--ws-line,#E7DFD6)",
        }}
      >
        {/* film-frame corners */}
        <span aria-hidden="true" className={`${corner} left-3 top-3 border-l-2 border-t-2 ${dragOver ? "left-2 top-2 opacity-0" : "opacity-70"}`} style={cornerStyle} />
        <span aria-hidden="true" className={`${corner} right-3 top-3 border-r-2 border-t-2 ${dragOver ? "right-2 top-2 opacity-0" : "opacity-70"}`} style={cornerStyle} />
        <span aria-hidden="true" className={`${corner} bottom-3 left-3 border-b-2 border-l-2 ${dragOver ? "bottom-2 left-2 opacity-0" : "opacity-70"}`} style={cornerStyle} />
        <span aria-hidden="true" className={`${corner} bottom-3 right-3 border-b-2 border-r-2 ${dragOver ? "bottom-2 right-2 opacity-0" : "opacity-70"}`} style={cornerStyle} />

        {/* medallion */}
        <span
          aria-hidden="true"
          className={`relative flex items-center justify-center rounded-full transition-all duration-300 ${
            dragOver ? "-translate-y-1 scale-110" : "group-hover:-translate-y-0.5"
          } ${compact ? "h-14 w-14" : "h-16 w-16"}`}
          style={
            dragOver
              ? { background: "rgba(255,255,255,0.18)", color: "var(--ws-on-accent,#FAF7F2)", boxShadow: "0 0 0 10px rgba(255,255,255,0.12), 0 0 0 22px rgba(255,255,255,0.06)" }
              : { background: "var(--ws-btn,linear-gradient(120deg,#521324,#A12B4C))", color: "var(--ws-on-accent,#FAF7F2)", boxShadow: "0 10px 24px -8px rgba(82,19,36,0.5), 0 0 0 8px var(--ws-soft,#F7E8E4)" }
          }
        >
          <span className={uploading && !dragOver ? "animate-bounce" : ""}>
            <IconUpload size={compact ? 24 : 28} />
          </span>
        </span>

        <p
          className={`mt-4 font-serif leading-snug transition-colors ${compact ? "text-[21px]" : "text-[24px]"}`}
          style={{ color: dragOver ? "var(--ws-on-accent,#FAF7F2)" : "var(--ws-text,#171214)" }}
        >
          {locked && !dragOver
            ? uploading
              ? "Uploading — please wait"
              : "Batch selected — clear it to add more"
            : dragOver
              ? folderName
                ? `Release to add to ${folderName}`
                : "Release to add your photos"
              : label}
        </p>
        <p
          className="mt-1.5 max-w-md text-[12.5px] leading-relaxed transition-colors"
          style={{ color: dragOver ? "var(--ws-on-accent,#FAF7F2)" : "var(--ws-muted,#6F6A64)", opacity: dragOver ? 0.85 : 1 }}
        >
          {locked && !dragOver
            ? "Adding more is paused so no batch is lost. It unlocks when this batch finishes."
            : dragOver ? "They upload 10 at a time, logo printed automatically." : hint}
        </p>

        {!dragOver && (
          <span
            className="mt-4 inline-flex min-h-[44px] items-center rounded-full px-5 text-[13px] font-bold transition group-hover:opacity-90"
            style={{ background: "var(--ws-btn,linear-gradient(120deg,#521324,#A12B4C))", color: "var(--ws-on-accent,#FAF7F2)" }}
          >
            {locked ? "Please wait…" : "Browse files"}
          </span>
        )}
      </div>

      <input
        ref={inputRef}
        type="file"
        accept={accept}
        multiple={multiple}
        disabled={locked}
        className="hidden"
        onChange={(e) => pick(e.target.files)}
      />

      {rejection && (
        <p role="alert" className="mt-3 rounded-[14px] border border-[rgba(214,69,69,0.35)] bg-[#FDF1F1] px-4 py-3 text-sm font-medium text-[#B32626]">
          {rejection}
        </p>
      )}

      {files.length > 0 && (
        <div className="mt-3 rounded-[16px] border border-hairline bg-white p-4">
          <div className="mb-2 flex items-center justify-between">
            <p className="flex items-center gap-2 text-sm font-semibold text-ink">
              <span className="flex h-6 w-6 items-center justify-center rounded-full bg-[#1F9D63] text-white">
                <IconCheck size={13} />
              </span>
              {files.length} file{files.length > 1 ? "s" : ""} {uploading ? "uploading" : "selected"}
            </p>
            {!uploading && (
              <button
                type="button"
                onClick={clear}
                className="min-h-[44px] px-2 text-[13px] font-semibold text-wine underline-offset-2 hover:underline"
              >
                Clear
              </button>
            )}
          </div>
          <ul className="scrollbar-hide max-h-32 space-y-1 overflow-y-auto text-[13px] text-warmgrey">
            {files.map((f, i) => (
              <li key={i} className="truncate">
                {f.name} — {(f.size / 1024 / 1024).toFixed(2)} MB
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
