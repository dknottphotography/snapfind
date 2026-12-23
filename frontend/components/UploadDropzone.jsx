import { useRef, useState } from "react";
import { IconUpload } from "./icons";

export default function UploadDropzone({
  onFiles,
  multiple = true,
  accept = "image/*",
  label = "Drop images here or click to browse",
  hint = "PNG, JPG, JPEG, WEBP",
  compact = false,
}) {
  const inputRef = useRef(null);
  const [dragOver, setDragOver] = useState(false);
  const [files, setFiles] = useState([]);

  const pick = (list) => {
    const arr = [...list];
    if (!arr.length) return;
    setFiles(multiple ? arr : [arr[0]]);
    onFiles(multiple ? arr : [arr[0]]);
  };

  const clear = () => {
    setFiles([]);
    if (inputRef.current) inputRef.current.value = "";
  };

  return (
    <div>
      <div
        data-upload-drop=""
        onClick={() => inputRef.current?.click()}
        onDragOver={(e) => {
          e.preventDefault();
          setDragOver(true);
        }}
        onDragLeave={() => setDragOver(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragOver(false);
          pick(e.dataTransfer.files);
        }}
        className={`flex min-h-[44px] cursor-pointer items-center justify-center gap-2 rounded-[16px] border border-dashed text-center transition ${compact ? "flex-row px-4 py-3.5" : "flex-col px-5 py-8 sm:px-6 sm:py-10"} ${
          dragOver
            ? "border-[var(--ws-accent,#521324)] bg-[var(--ws-soft,#F7E8E4)]"
            : "border-[var(--ws-line,#D8CEC0)] bg-[var(--ws-soft2,#FAF7F2)] hover:border-[var(--ws-accent,#521324)]"
        }`}
      >
        <span className="text-[var(--ws-accent,#521324)]">
          <IconUpload size={32} />
        </span>
        <p className="text-[15px] font-semibold leading-snug">{label}</p>
        <p className="text-[13px] leading-relaxed opacity-70">{hint}</p>
      </div>

      <input
        ref={inputRef}
        type="file"
        accept={accept}
        multiple={multiple}
        className="hidden"
        onChange={(e) => pick(e.target.files)}
      />

      {files.length > 0 && (
        <div className="mt-3 rounded-[16px] border border-hairline bg-white p-4">
          <div className="mb-2 flex items-center justify-between">
            <p className="text-sm font-semibold text-ink">
              {files.length} file{files.length > 1 ? "s" : ""} selected
            </p>
            <button
              onClick={clear}
              className="min-h-[44px] px-2 text-[13px] font-semibold text-wine underline-offset-2 hover:underline"
            >
              Clear
            </button>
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
