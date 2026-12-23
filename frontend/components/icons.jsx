// Moments icon set — clean 24px stroke icons. No emojis in the UI.
const base = {
  width: 24,
  height: 24,
  viewBox: "0 0 24 24",
  fill: "none",
  stroke: "currentColor",
  strokeWidth: 1.6,
  strokeLinecap: "round",
  strokeLinejoin: "round",
};

function wrap(paths) {
  return function Icon({ size = 18, className = "" }) {
    return (
      <svg {...base} width={size} height={size} className={className} aria-hidden>
        {paths}
      </svg>
    );
  };
}

export const IconCamera = wrap(
  <>
    <path d="M4 8h3l2-2.5h6L17 8h3a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V9a1 1 0 0 1 1-1z" />
    <circle cx="12" cy="13.5" r="3.4" />
  </>
);

export const IconQr = wrap(
  <>
    <rect x="3.5" y="3.5" width="7" height="7" rx="1" />
    <rect x="13.5" y="3.5" width="7" height="7" rx="1" />
    <rect x="3.5" y="13.5" width="7" height="7" rx="1" />
    <path d="M13.5 13.5h3v3h-3zM20.5 13.5v7M13.5 20.5h7" />
  </>
);

export const IconUpload = wrap(
  <>
    <path d="M12 16V4m0 0L7 9m5-5l5 5" />
    <path d="M4 17v2a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-2" />
  </>
);

export const IconCheck = wrap(<path d="M4.5 12.5l5 5 10-11" />);

export const IconX = wrap(<path d="M6 6l12 12M18 6L6 18" />);

export const IconImage = wrap(
  <>
    <rect x="3.5" y="4.5" width="17" height="15" rx="2" />
    <circle cx="9" cy="10" r="1.8" />
    <path d="M4.5 17.5l4.5-4.5 3.5 3.5 3-3 4 4" />
  </>
);

export const IconSearch = wrap(
  <>
    <circle cx="11" cy="11" r="6.5" />
    <path d="M16 16l4.5 4.5" />
  </>
);

export const IconRefresh = wrap(
  <>
    <path d="M20 12a8 8 0 1 1-2.34-5.66" />
    <path d="M20 3.5V8h-4.5" />
  </>
);

export const IconDownload = wrap(
  <>
    <path d="M12 4v12m0 0l-5-5m5 5l5-5" />
    <path d="M4 17v2a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-2" />
  </>
);

export const IconTrash = wrap(
  <>
    <path d="M4.5 6.5h15M9.5 6V4.5a1 1 0 0 1 1-1h3a1 1 0 0 1 1 1V6" />
    <path d="M6.5 6.5l1 13a1 1 0 0 0 1 1h7a1 1 0 0 0 1-1l1-13" />
    <path d="M10 10.5v6M14 10.5v6" />
  </>
);

export const IconCopy = wrap(
  <>
    <rect x="9" y="9" width="11.5" height="11.5" rx="2" />
    <path d="M5.5 15H4.5a1 1 0 0 1-1-1v-9a1 1 0 0 1 1-1h9a1 1 0 0 1 1 1v1" />
  </>
);

export const IconPlus = wrap(<path d="M12 5v14M5 12h14" />);

export const IconSpark = wrap(
  <path d="M12 3l1.9 5.7L19.5 10l-5.6 1.9L12 17.5l-1.9-5.6L4.5 10l5.6-1.3L12 3z" />
);

export const IconChevronDown = wrap(<path d="M5.5 9l6.5 6.5L18.5 9" />);

export const IconUsers = wrap(
  <>
    <circle cx="9" cy="8.5" r="3.2" />
    <path d="M3.5 19c.6-3 2.8-4.7 5.5-4.7s4.9 1.7 5.5 4.7" />
    <circle cx="16.5" cy="9.5" r="2.6" />
    <path d="M16 14.6c2.3.2 3.9 1.7 4.4 4" />
  </>
);

export const IconLock = wrap(
  <>
    <rect x="5" y="10.5" width="14" height="9.5" rx="2" />
    <path d="M8 10.5V8a4 4 0 0 1 8 0v2.5" />
    <path d="M12 14.5v2" />
  </>
);

export const IconHeart = wrap(
  <path d="M12 20s-7.5-4.6-9.3-9.2C1.4 7.4 3.6 4.5 6.8 4.5c2 0 3.9 1.1 5.2 3 1.3-1.9 3.2-3 5.2-3 3.2 0 5.4 2.9 4.1 6.3C19.5 15.4 12 20 12 20z" />
);

export const IconArrowRight = wrap(<path d="M4 12h15m0 0l-6-6m6 6l-6 6" />);

export const IconPlay = wrap(<path d="M8 5.5v13l11-6.5z" />);

export const IconEye = wrap(<><path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="3"/></>);
export const IconCalendar = wrap(<><rect x="3.5" y="5" width="17" height="16" rx="2"/><path d="M3.5 10h17M8 3v4M16 3v4"/></>);
export const IconShare = wrap(<><path d="M12 15V3.5m0 0L8 7.5m4-4l4 4"/><path d="M4.5 11v8.5a1 1 0 0 0 1 1h13a1 1 0 0 0 1-1V11"/></>);
export const IconPalette = wrap(<><path d="M12 3.5a8.5 8.5 0 1 0 0 17c1.2 0 1.8-.8 1.8-1.7 0-.8-.6-1.3-.6-2.1 0-.9.7-1.5 1.7-1.5H17a4.5 4.5 0 0 0 4.5-4.5C21.5 6.4 17.2 3.5 12 3.5z"/><circle cx="7.5" cy="10.5" r="1" fill="currentColor"/><circle cx="12" cy="7.5" r="1" fill="currentColor"/><circle cx="16.5" cy="10.5" r="1" fill="currentColor"/></>);
export const IconChart = wrap(<path d="M4 20V10M10 20V4M16 20v-8M21 20H3"/>);
export const IconPhone = wrap(<path d="M5 3.5h4l1.5 5L8 10.5a13 13 0 0 0 5.5 5.5l2-2.5 5 1.5v4a2 2 0 0 1-2.2 2A17.5 17.5 0 0 1 3 5.7 2 2 0 0 1 5 3.5z"/>);
export const IconShield = wrap(<><path d="M12 3l7 2.5v6c0 4.5-3 7.8-7 9.5-4-1.7-7-5-7-9.5v-6z"/><path d="M9 12l2 2 4-4.5"/></>);
export const IconLink = wrap(<><path d="M10 14a4 4 0 0 0 6 0l3-3a4.24 4.24 0 1 0-6-6l-1.5 1.5"/><path d="M14 10a4 4 0 0 0-6 0l-3 3a4.24 4.24 0 1 0 6 6l1.5-1.5"/></>);
export const IconSliders = wrap(<><path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2.2"/><circle cx="9" cy="17" r="2.2"/></>);
export const IconChevronRight = wrap(<path d="M9 5.5l6.5 6.5L9 18.5" />);
export const IconFolder = wrap(<><path d="M3.5 6.5a1 1 0 0 1 1-1h4l2 2.5h9a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1h-15a1 1 0 0 1-1-1z"/><path d="M3.5 10h17"/></>);
