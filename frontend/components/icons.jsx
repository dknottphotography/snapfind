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

export const IconMenu = wrap(<path d="M4 7h16M4 12h16M4 17h16" />);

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
export const IconEyeOff = wrap(<><path d="M3 3l18 18"/><path d="M10.6 6.2A9.8 9.8 0 0 1 12 6c6 0 9.5 6 9.5 6a17.6 17.6 0 0 1-2.7 3.3M6.6 7.1A16.9 16.9 0 0 0 2.5 12s3.5 6 9.5 6c1.5 0 2.9-.4 4.1-1"/><path d="M9.9 9.9a3 3 0 0 0 4.2 4.2"/></>);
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

// WhatsApp brand glyph (phone handset in a speech bubble). Brand marks
// are filled shapes, so this one opts out of the stroke style above and
// paints with currentColor — callers control colour/contrast per theme.
export function IconWhatsApp({ size = 18, className = "" }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="currentColor"
      className={className} aria-hidden="true" focusable="false">
      <path d="M17.472 14.382c-.297-.149-1.758-.867-2.03-.967-.273-.099-.471-.148-.67.15-.197.297-.767.966-.94 1.164-.173.199-.347.223-.644.075-.297-.15-1.255-.463-2.39-1.475-.883-.788-1.48-1.761-1.653-2.059-.173-.297-.018-.458.13-.606.134-.133.298-.347.446-.52.149-.174.198-.298.298-.497.099-.198.05-.371-.025-.52-.075-.149-.669-1.612-.916-2.207-.242-.579-.487-.5-.669-.51-.173-.008-.371-.01-.57-.01-.198 0-.52.074-.792.372-.272.297-1.04 1.016-1.04 2.479 0 1.462 1.065 2.875 1.213 3.074.149.198 2.096 3.2 5.077 4.487.709.306 1.262.489 1.694.625.712.227 1.36.195 1.871.118.571-.085 1.758-.719 2.006-1.413.248-.694.248-1.289.173-1.413-.074-.124-.272-.198-.57-.347m-5.421 7.403h-.004a9.87 9.87 0 0 1-5.031-1.378l-.361-.214-3.741.982.998-3.648-.235-.374a9.86 9.86 0 0 1-1.51-5.26c.001-5.45 4.436-9.884 9.888-9.884 2.64 0 5.122 1.066 6.798 2.989a9.88 9.88 0 0 1 2.923 6.994c-.003 5.45-4.437 9.884-9.885 9.884m8.413-18.297A11.815 11.815 0 0 0 12.05 0C5.495 0 .16 5.335.157 11.892c0 2.096.547 4.142 1.588 5.945L.057 24l6.305-1.654a11.882 11.882 0 0 0 5.683 1.448h.005c6.554 0 11.89-5.335 11.893-11.893a11.821 11.821 0 0 0-3.48-8.413Z" />
    </svg>
  );
}
