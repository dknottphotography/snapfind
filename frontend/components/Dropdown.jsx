import { useEffect, useRef, useState } from "react";
import { IconCheck, IconChevronDown } from "./icons";

// Custom wine/ivory dropdown replacing every native <select>.
// Keyboard: ↑/↓ move, Enter/Space choose, Esc close, Home/End,
// type-ahead by first letters, Tab closes. Options may be strings
// or { value, label }; `dividerBefore` draws a hairline above that value.
export default function Dropdown({
  value,
  options,
  onChange,
  placeholder = "Choose…",
  ariaLabel,
  id,
  disabled = false,
  className = "",
  buttonClassName = "",
  dividerBefore,
  align = "left",
}) {
  const opts = options.map((o) =>
    typeof o === "string" ? { value: o, label: o } : o
  );
  const [open, setOpen] = useState(false);
  const [flipUp, setFlipUp] = useState(false);
  const [focusIdx, setFocusIdx] = useState(0);
  const wrapRef = useRef(null);
  const buttonRef = useRef(null);
  const itemRefs = useRef([]);
  const typeRef = useRef({ text: "", at: 0 });

  const selected = opts.find((o) => o.value === value);

  useEffect(() => {
    if (!open) return;
    const onDown = (e) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target)) setOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("touchstart", onDown);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("touchstart", onDown);
    };
  }, [open]);

  useEffect(() => {
    if (open) itemRefs.current[focusIdx]?.focus();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const openMenu = (idx) => {
    if (disabled || !opts.length) return;
    const cur = opts.findIndex((o) => o.value === value);
    setFocusIdx(idx ?? (cur >= 0 ? cur : 0));
    // Flip upward when the menu would run off the bottom of the screen.
    const rect = buttonRef.current?.getBoundingClientRect();
    if (rect) {
      const menuH = Math.min(288, opts.length * 46 + 12);
      const below = window.innerHeight - rect.bottom;
      setFlipUp(below < menuH && rect.top > below);
    }
    setOpen(true);
  };
  const choose = (opt) => {
    onChange(opt.value);
    setOpen(false);
    buttonRef.current?.focus();
  };
  const move = (idx) => {
    const next = (idx + opts.length) % opts.length;
    setFocusIdx(next);
    itemRefs.current[next]?.focus();
  };
  const typeAhead = (key) => {
    const now = Date.now();
    const t = typeRef.current;
    t.text = now - t.at > 700 ? key : t.text + key;
    t.at = now;
    const idx = opts.findIndex((o) =>
      o.label.toLowerCase().startsWith(t.text.toLowerCase())
    );
    if (idx >= 0) move(idx);
  };

  const onButtonKeyDown = (e) => {
    if (["ArrowDown", "Enter", " "].includes(e.key)) {
      e.preventDefault();
      open ? setOpen(false) : openMenu(e.key === "ArrowDown" ? undefined : undefined);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      openMenu(opts.length - 1);
    }
  };
  const onItemKeyDown = (e, idx) => {
    if (e.key === "ArrowDown") { e.preventDefault(); move(idx + 1); }
    else if (e.key === "ArrowUp") { e.preventDefault(); move(idx - 1); }
    else if (e.key === "Home") { e.preventDefault(); move(0); }
    else if (e.key === "End") { e.preventDefault(); move(opts.length - 1); }
    else if (e.key === "Enter" || e.key === " ") { e.preventDefault(); choose(opts[idx]); }
    else if (e.key === "Escape") { e.preventDefault(); setOpen(false); buttonRef.current?.focus(); }
    else if (e.key === "Tab") setOpen(false);
    else if (e.key.length === 1) typeAhead(e.key);
  };

  return (
    <div ref={wrapRef} className={`relative ${className}`}>
      <button
        type="button"
        ref={buttonRef}
        id={id}
        disabled={disabled}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-label={ariaLabel}
        onClick={() => (open ? setOpen(false) : openMenu())}
        onKeyDown={onButtonKeyDown}
        className={`flex min-h-[44px] w-full items-center justify-between gap-2 rounded-[10px] border bg-[var(--admin-surface,#FFFFFF)] px-3 py-2 text-left text-sm shadow-none outline-none transition disabled:opacity-50 ${
          open
            ? "border-wine ring-4 ring-[rgba(82,19,36,0.12)]"
            : "border-[var(--admin-line,#E7DFD6)] hover:border-[#CFC2B2]"
        } ${buttonClassName}`}
      >
        <span className={`truncate ${selected ? "font-semibold text-[var(--admin-text,#171214)]" : "text-[#B4AA9C]"}`}>
          {selected ? selected.label : placeholder}
        </span>
        <span
          aria-hidden="true"
          className={`flex h-6 w-6 shrink-0 items-center justify-center rounded-[6px] bg-[var(--admin-soft,#F3E4E7)] text-[var(--admin-accent,#521324)] transition-transform duration-200 ${open ? "rotate-180" : ""}`}
        >
          <IconChevronDown size={15} />
        </span>
      </button>
      {open && (
        <ul
          role="listbox"
          aria-label={ariaLabel || placeholder}
          className={`absolute ${align === "right" ? "right-0" : "left-0"} ${flipUp ? "bottom-full mb-2" : "top-full mt-2"} z-50 max-h-[min(18rem,70vh)] w-full min-w-[min(13rem,calc(100vw-2rem))] overflow-auto rounded-[10px] border border-[var(--admin-line,#E7DFD6)] bg-[var(--admin-surface,#FFFFFF)] p-1.5 shadow-float`}
        >
          {opts.map((opt, idx) => {
            const isSel = opt.value === value;
            return (
              <li
                key={opt.value}
                role="presentation"
                className={dividerBefore && opt.value === dividerBefore ? "mt-1.5 border-t border-[var(--admin-line,#E7DFD6)] pt-1.5" : ""}
              >
                <button
                  type="button"
                  role="option"
                  aria-selected={isSel}
                  ref={(el) => (itemRefs.current[idx] = el)}
                  onClick={() => choose(opt)}
                  onKeyDown={(e) => onItemKeyDown(e, idx)}
                  onMouseEnter={() => setFocusIdx(idx)}
                  className={`flex min-h-[44px] w-full items-center justify-between gap-3 rounded-[8px] px-3 py-2 text-left text-sm outline-none transition ${
                    isSel
                      ? "bg-wine font-semibold text-ivory"
                      : focusIdx === idx
                        ? "bg-wine-soft text-[var(--admin-text,#171214)]"
                        : "text-[var(--admin-text,#171214)]"
                  }`}
                >
                  <span className="truncate">{opt.label}</span>
                  {isSel && <IconCheck size={15} className="shrink-0" />}
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
