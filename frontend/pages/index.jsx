import { useEffect, useState } from "react";
import Head from "next/head";
import Link from "next/link";
import Navbar from "../components/Navbar";
import {
  GALLERY_THEMES,
  readGalleryTheme,
  saveGalleryTheme,
} from "../components/galleryThemes";
import BrandingLogo from "../components/BrandingLogo";

// Moments — private PIN galleries for couples, by Dknott Photography.
// Wine & ivory editorial landing: Instrument Serif headlines with
// italic wine accents, Manrope body, pill buttons, hairlines.
// Real Dknott Photography photos (dknottphotography.in Cloudinary).
// One photo per couple: every slot below is a different couple/subject.
// ar matches the slot's CSS aspect ratio; g_auto keeps faces in frame.
const U = (path, w = 1200, ar = "3:2") =>
  `https://res.cloudinary.com/ddcwf9ji/image/upload/c_fill,g_auto,ar_${ar},w_${w},q_auto,f_auto/${path}`;
// g_face variant for wide banners where g_auto centred on torsos, not heads.
const UF = (path, w = 1200, ar = "3:2") =>
  `https://res.cloudinary.com/ddcwf9ji/image/upload/c_fill,g_face,ar_${ar},w_${w},q_auto,f_auto/${path}`;

const PHOTOS = {
  heroThumb: U("v1788932379/DKN_5330.jpg", 400, "5:4"),
  phoneCeremony: U("v1788939947/DSC_5088.jpg", 700, "3:2"),
  featureCouple: U("v1788939889/DKN_6119.jpg", 1000, "4:3"),
  whatsappCouple: U("v1789971239/10490ea6-69c3-4a15-b437-a4d6c77a67a9.jpg", 800, "4:3"),
  downloadsCouple: U("v1788939963/DKN_2843.jpg", 1000, "4:3"),
  solGalleries: U("v1788940079/DKN_6907.jpg", 900, "3:2"),
  solFolders: U("v1788940205/RAM00733.jpg", 900, "3:2"),
  solStudio: U("v1789971661/2d2d7117-57b0-4cfd-a2df-393d0e57a508.jpg", 900, "3:2"),
  occWeddings: U("v1790328883/RSR_3555_1.jpg", 900, "3:2"),
  occReceptions: U("v1790154903/1.jpg.jpg", 900, "3:2"),
  occEngagements: U("v1790349408/RSR_5653-2_1.jpg", 900, "3:2"),
  pillHands: U("v1789971616/fae2dea5-aabc-4277-a694-eb13901af76b.jpg", 400, "16:9"),
  pillRings: U("v1790154845/DKN_4.jpg_1.jpg", 400, "16:9"),
  pillLights: U("v1790154924/4.jpg.jpg", 400, "16:9"),
  updUpload: U("v1790350983/_ANV9169_1.jpg", 900, "3:2"),
  updProtect: U("v1790154841/DKN_2.jpg.jpg", 900, "3:2"),
  updDeliver: U("v1788941778/gallery_5.jpg", 900, "3:2"),
  pinBg: U("v1790154790/DKN_1893.JPG.jpg", 1600, "16:9"),
  pinCover: U("v1790147838/DKN_13.jpg_1.jpg", 1200, "4:3"),
  pinGrid1: U("v1788939980/5.jpg", 500, "3:2"),
  pinGrid2: U("v1789970943/5aba0073-ade2-4b46-98d4-b5d85deec02c.jpg", 500, "3:2"),
  pinGrid3: U("v1790154907/3.jpg.jpg", 500, "3:2"),
  pinPhone: U("v1790154897/DKN_3.jpg.jpg", 800, "3:2"),
  // Events section — a couple not used anywhere else on this page.
  eventsGuest: U("v1788939964/DKN_2865.jpg", 1000, "4:3"),
};

function Eyebrow({ children, center = false, light = false }) {
  return (
    <p
      className={`eyebrow ${center ? "text-center" : ""}`}
      style={light ? { color: "#E8CFC9" } : undefined}
    >
      {children}
    </p>
  );
}

function Check({ children, light = false }) {
  return (
    <li className="flex items-start gap-3 text-[15px] leading-relaxed">
      <span
        aria-hidden="true"
        className={`mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-[11px] font-bold ${
          light ? "bg-[rgba(250,247,242,0.16)] text-ivory" : "bg-sage text-[#2E4A34]"
        }`}
      >
        ✓
      </span>
      <span className={light ? "text-[rgba(250,247,242,0.85)]" : "text-warmgrey"}>
        {children}
      </span>
    </li>
  );
}

/* ---------- miniature product frame (hero) ---------- */
function ProductFrame() {
  return (
    <div className="relative mx-auto mt-16 max-w-[1040px] rounded-frame border border-hairline bg-white p-3 shadow-float sm:p-4">
      <div className="grid overflow-hidden rounded-[18px] border border-hairline bg-ivory lg:grid-cols-[1.55fr_1fr]">
        {/* photographer dashboard miniature */}
        <div className="hidden p-6 text-left sm:block">
          <div className="flex items-center justify-between">
            <p className="eyebrow eyebrow-grey">Photographer studio</p>
            <span className="rounded-full bg-sage px-3 py-1 text-[11px] font-bold text-[#2E4A34]">
              Live · Reception
            </span>
          </div>
          <p className="mt-3 font-serif text-[34px] leading-tight text-ink">
            Good evening, <em className="text-wine">Dknott.</em>
          </p>
          <div className="mt-5 grid grid-cols-3 gap-3">
            {[
              ["12", "Galleries"],
              ["1,840", "Photos delivered"],
              ["9", "PINs set"],
            ].map(([n, label]) => (
              <div key={label} className="rounded-[16px] border border-hairline bg-white p-4">
                <p className="font-serif text-[30px] leading-none text-ink">{n}</p>
                <p className="mt-1.5 text-[12px] font-medium text-warmgrey">{label}</p>
              </div>
            ))}
          </div>
          <div className="mt-3 flex items-center gap-4 rounded-[16px] border border-hairline bg-white p-3">
            <img
              src={PHOTOS.heroThumb}
              alt="Couple portrait in their private gallery"
              className="h-16 w-20 shrink-0 rounded-[12px] object-cover"
              loading="lazy" decoding="async"
            />
            <div className="min-w-0">
              <p className="truncate font-serif text-[20px] leading-tight text-ink">
                Ananya &amp; Rohan
              </p>
              <p className="text-[13px] text-warmgrey">
                Reception folder · PIN set · shared on WhatsApp
              </p>
            </div>
            <Link href="/login" className="ml-auto hidden min-h-[44px] shrink-0 items-center rounded-full bg-wine px-4 py-2 text-[12px] font-semibold text-ivory md:inline-flex">
              + New gallery
            </Link>
          </div>
        </div>
        {/* couple phone miniature */}
        <div className="flex justify-center bg-blush px-6 py-8">
          <div className="w-[218px] rounded-[36px] border-[6px] border-ink bg-ivory p-3 shadow-soft">
            <div className="mx-auto mb-3 h-1.5 w-14 rounded-full bg-hairline" aria-hidden="true" />
            <p className="text-center text-[10px] font-bold uppercase tracking-[0.18em] text-warmgrey">
              Private gallery
            </p>
            <p className="mt-1 text-center font-serif text-[21px] leading-tight text-ink">
              Ananya &amp; Rohan
            </p>
            <img
              src={PHOTOS.phoneCeremony}
              alt="Couple on a marigold-decorated swing"
              className="mt-3 aspect-[3/2] w-full rounded-[14px] object-cover"
              loading="lazy" decoding="async"
            />
            <div className="mt-3 flex flex-wrap justify-center gap-1.5">
              {["Haldi", "Wedding", "Reception"].map((f, i) => (
                <span
                  key={f}
                  className={`rounded-full px-2.5 py-1 text-[10px] font-semibold ${
                    i === 1
                      ? "bg-wine text-ivory"
                      : "border border-hairline bg-white text-warmgrey"
                  }`}
                >
                  {f}
                </span>
              ))}
            </div>
            <p className="mt-3 text-center text-[11px] font-medium text-warmgrey">
              Opened with a 4-digit PIN
            </p>
          </div>
        </div>
      </div>
    </div>
  );
}

/* ---------- feature-row mini UI cards ---------- */
function PinGateCard() {
  return (
    <div className="card overflow-hidden shadow-soft">
      <div className="relative">
        <img
          src={PHOTOS.featureCouple}
          alt="Couple in red traditional wedding attire"
          className="aspect-[4/3] w-full object-cover"
          loading="lazy" decoding="async"
        />
        <span className="absolute left-4 top-4 rounded-full bg-ink px-3 py-1 text-[10px] font-bold uppercase tracking-[0.16em] text-ivory">
          Private gallery
        </span>
      </div>
      <div className="px-6 py-6 text-center">
        <p className="font-serif text-[28px] leading-tight text-ink">Ananya &amp; Rohan</p>
        <p className="mt-1 text-[13px] text-warmgrey">by Dknott Photography</p>
        <div className="mt-5 flex justify-center gap-2.5" aria-hidden="true">
          {["2", "0", "", ""].map((d, i) => (
            <span
              key={i}
              className={`flex h-12 w-11 items-center justify-center rounded-[12px] border text-lg font-semibold ${
                i === 2
                  ? "border-wine bg-white text-ink ring-2 ring-[rgba(82,19,36,0.18)]"
                  : "border-hairline bg-ivory text-ink"
              }`}
            >
              {d}
            </span>
          ))}
        </div>
        <Link href="/couple-gallery" className="btn-primary mt-5 !min-h-[44px] w-full max-w-[260px]">Open gallery</Link>
      </div>
    </div>
  );
}

function FoldersCard() {
  return (
    <div className="card p-6 shadow-soft">
      <p className="eyebrow eyebrow-grey">Ceremony folders</p>
      <div className="mt-4 flex flex-wrap gap-2">
        {[
          ["General", 12],
          ["Haldi", 18],
          ["Mehndi", 14],
          ["Wedding", 42],
          ["Reception", 26],
          ["Wedding Videos", 2],
        ].map(([f, n], i) => (
          <span
            key={f}
            className={`rounded-full px-3.5 py-2 text-[13px] font-semibold ${
              i === 3
                ? "bg-wine text-ivory"
                : "border border-hairline bg-ivory text-ink"
            }`}
          >
            {f} <span className="opacity-60">({n})</span>
          </span>
        ))}
      </div>
      <div className="mt-6 rounded-[16px] border border-hairline bg-ivory p-4">
        <div className="flex items-center justify-between">
          <p className="text-[13px] font-semibold text-ink">Studio logo on photos</p>
          <p className="font-serif text-[20px] leading-none text-wine">9%</p>
        </div>
        <div className="relative mt-3 h-1.5 rounded-full bg-hairline" aria-hidden="true">
          <span className="absolute left-0 top-0 h-full w-[20%] rounded-full bg-wine" />
          <span className="absolute left-[20%] top-1/2 h-4 w-4 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-wine bg-white" />
        </div>
        <div className="mt-2 flex justify-between text-[11px] text-warmgrey">
          <span>5% subtle</span>
          <span>Standard 9%</span>
          <span>25% bold</span>
        </div>
        <p className="mt-4 text-[12px] font-medium text-warmgrey">
          Watermark position: <span className="font-semibold text-ink">bottom left</span> or bottom right — set per gallery in the studio.
        </p>
      </div>
    </div>
  );
}

function QrCard() {
  return (
    <div className="card mx-auto max-w-[340px] p-7 text-center shadow-soft">
      <p className="eyebrow">Private gallery</p>
      <p className="mt-2 font-serif text-[30px] leading-tight text-ink">
        Scan here, see <em className="text-wine">your</em> photos
      </p>
      <div className="mx-auto mt-5 w-fit rounded-[18px] border border-hairline bg-white p-3">
        <img src="/sample-qr.svg" alt="Sample gallery QR code" className="h-36 w-36" loading="lazy" decoding="async" />
      </div>
      <p className="mt-4 font-serif text-[20px] text-ink">Ananya &amp; Rohan</p>
      <p className="text-[12px] font-semibold uppercase tracking-[0.16em] text-warmgrey">
        Dknott Photography
      </p>
    </div>
  );
}

function WhatsAppCard() {
  return (
    <div className="mx-auto w-[280px] rounded-[36px] border-[6px] border-ink bg-[#E9E2D8] p-3 shadow-soft">
      <div className="mx-auto mb-3 h-1.5 w-14 rounded-full bg-[rgba(23,18,20,0.18)]" aria-hidden="true" />
      <p className="px-1 text-[12px] font-bold text-ink">Dknott Photography</p>
      <div className="mt-3 rounded-[14px] rounded-tl-[4px] bg-white p-3 shadow-sm">
        <img
          src={PHOTOS.whatsappCouple}
          alt="Couple photograph shared with the gallery link"
          className="aspect-[4/3] w-full rounded-[10px] object-cover"
          loading="lazy" decoding="async"
        />
        <p className="mt-2.5 text-[13px] leading-relaxed text-ink">
          Hi! Your private photo gallery is ready. Open the link and enter
          your PIN to see your photos and videos.
        </p>
        <p className="mt-1.5 text-[13px] font-semibold text-wine">Gallery PIN: ••••</p>
        <p className="mt-1 text-right text-[11px] font-semibold text-success">Delivered ✓✓</p>
      </div>
    </div>
  );
}

function DownloadsCard() {
  return (
    <div className="card overflow-hidden shadow-soft">
      <img
        src={PHOTOS.downloadsCouple}
        alt="Couple portrait ready to download"
        className="aspect-[4/3] w-full object-cover"
        loading="lazy" decoding="async"
      />
      <div className="p-6">
        <div className="flex items-center justify-between gap-3">
          <p className="truncate text-[13px] font-medium text-warmgrey">IMG_2041.jpg · 12 / 65</p>
          <span className="shrink-0 rounded-full bg-sage px-3 py-1 text-[11px] font-bold text-[#2E4A34]">
            Yours to keep
          </span>
        </div>
        <div className="mt-4 flex flex-col gap-2.5 sm:flex-row">
          <Link href="/couple-gallery" aria-label="Open my gallery to download the original" className="btn-primary flex-1 !min-h-[46px]">Download Original</Link>
          <Link href="/couple-gallery" aria-label="Open my gallery to download an optimized copy" className="btn-secondary flex-1 !min-h-[46px]">Download Optimized</Link>
        </div>
      </div>
    </div>
  );
}

const FEATURES = [
  {
    eyebrow: "Private by PIN",
    title: (
      <>
        Nothing shows before the <em className="text-wine">right PIN.</em>
      </>
    ),
    copy: "The gallery link opens to a cover and four PIN boxes — no photos, no counts, no thumbnails until the couple enters their 4-digit PIN. Change the PIN and the couple is signed out immediately.",
    checks: [
      "One 4-digit PIN protects the whole gallery",
      "No account or signup for the couple",
      "Lock the gallery again in one tap",
    ],
    visual: <PinGateCard />,
  },
  {
    eyebrow: "Ceremony folders · Watermark",
    title: (
      <>
        Every ceremony, <em className="text-wine">beautifully filed.</em>
      </>
    ),
    copy: "Upload into General, Pre-Wedding, Engagement, Haldi, Mehndi, Sangeet, Wedding, Reception or Wedding Videos — or name a custom folder. Videos sent to General file themselves under Wedding Videos.",
    checks: [
      "Folder counts the couple can browse like albums",
      "Studio logo watermark, 5–25%, standard 9%",
      "Bottom-left or bottom-right, one photo or all",
    ],
    visual: <FoldersCard />,
  },
  {
    eyebrow: "QR sharing",
    title: (
      <>
        A QR code for the <em className="text-wine">fridge door.</em>
      </>
    ),
    copy: "Every gallery gets its own private link and a printable QR code. The couple scans it instead of typing a long link — and the PIN still guards the door.",
    checks: [
      "Private link plus QR for every gallery",
      "Download the QR and print or share it",
      "Rename the couple without changing the link",
    ],
    visual: <QrCard />,
  },
  {
    eyebrow: "WhatsApp delivery",
    title: (
      <>
        Delivered where the family <em className="text-wine">already is.</em>
      </>
    ),
    copy: "Send the gallery on WhatsApp with the link, the PIN and your studio's Instagram and YouTube in one ready-made message. Pick the preview photo that shows in the link preview.",
    checks: [
      "One-tap WhatsApp message with link and PIN",
      "Choose the WhatsApp preview photo per gallery",
      "Preview the gallery exactly as the couple sees it",
    ],
    visual: <WhatsAppCard />,
  },
  {
    eyebrow: "Instant downloads",
    title: (
      <>
        Originals, <em className="text-wine">in one tap.</em>
      </>
    ),
    copy: "In the lightbox the couple downloads the full Original or a lighter Optimized copy for sharing. Favourites are kept on their device, and Download all gathers everything.",
    checks: [
      "Download Original or Optimized per photo",
      "Fullscreen viewer with arrows and position count",
      "Favourites and download-all built in",
    ],
    visual: <DownloadsCard />,
  },
];

const SOLUTIONS = [
  {
    img: PHOTOS.solGalleries,
    alt: "Couple in traditional wedding attire",
    title: "Private couple galleries",
    copy: "A PIN-protected gallery made from the couple's name — link, QR and WhatsApp delivery included.",
    href: "/couple-gallery",
    cta: "Open my gallery",
  },
  {
    img: PHOTOS.solFolders,
    alt: "Wedding ceremony celebration",
    title: "Ceremony folders",
    copy: "Haldi to Reception, each ceremony in its own folder with counts — albums, not one endless grid.",
    href: "/#how-it-works",
    cta: "See how it works",
  },
  {
    img: PHOTOS.solStudio,
    alt: "Bride in purple and gold traditional attire",
    title: "Photographer studio",
    copy: "Create galleries, upload ten files at a time, watermark with your logo and manage user access.",
    href: "/login",
    cta: "Photographer login",
  },
];

const OCCASIONS = [
  { img: PHOTOS.occWeddings, alt: "Wedding ceremony with family and guests", title: "Weddings", copy: "A private PIN gallery for the couple" },
  { img: PHOTOS.occReceptions, alt: "Couple dancing under reception stage lights", title: "Receptions", copy: "A folder for every ceremony" },
  { img: PHOTOS.occEngagements, alt: "Couple walking together by the sea", title: "Engagements", copy: "Shared by link, QR or WhatsApp" },
];

const ADVANTAGES = [
  "PIN-private galleries",
  "Ceremony folders with counts",
  "Studio logo watermark",
  "QR code sharing",
  "WhatsApp delivery message",
  "Original downloads",
  "Optimized downloads",
  "No app to install",
  "No account for the couple",
];

const COMPARISON = [
  ["Privacy", "Anyone with the link can open it", "Forwarded to anyone, forever", "4-digit PIN before anything shows"],
  ["Finding photos", "One long file list to scroll", "Buried in chat history", "Ceremony folders with counts"],
  ["Presentation", "File names and thumbnails", "Compressed, out of order", "Editorial gallery with your cover photo"],
  ["Watermark", "None — clean files exposed", "None", "Studio logo on every photo"],
  ["Downloads", "ZIP files and storage warnings", "Quality lost in forwarding", "Original or Optimized, one tap"],
  ["Couple's experience", "Drive account and app prompts", "Save each photo by hand", "Open link, enter PIN, enjoy"],
];

const FACTS = [
  ["4", "digit PIN on every gallery"],
  ["9", "folder types, plus your own custom folders"],
  ["10", "parallel uploads with progress and cancel"],
  ["0", "apps for the couple to install"],
];

const STEPS = [
  {
    n: "01",
    title: "Photographer creates the gallery",
    desc: "All it needs is the couple's name — Ananya & Rohan, and the gallery exists. Photos and videos go in, organised into ceremony folders.",
  },
  {
    n: "02",
    title: "Set a 4-digit PIN",
    desc: "One PIN protects the whole gallery. Change it any time — the couple is signed out immediately. Send the PIN in a separate message from the link.",
  },
  {
    n: "03",
    title: "Share the link or QR",
    desc: "Every gallery gets its own private link and QR code. Send it on WhatsApp or print the QR — the couple scans it and they're at the door.",
  },
  {
    n: "04",
    title: "Couple opens, enters PIN, downloads",
    desc: "No account, no app, no signup. The couple opens the link, types the PIN, and views or downloads their photos and videos — originals included.",
  },
];

const FAQS = [
  {
    q: "Does the couple need an account?",
    a: "No. The couple opens the private link (or scans the QR), enters the 4-digit PIN, and they're in. No signup, no app to install.",
  },
  {
    q: "What can someone see before entering the PIN?",
    a: "Only the gallery cover and the couple's name. No photos, videos, counts or thumbnails are revealed until the correct PIN is entered.",
  },
  {
    q: "Can I change the PIN later?",
    a: "Yes, any time from the Photographer Studio. Changing the PIN signs the couple out immediately, so the old PIN stops working straight away.",
  },
  {
    q: "How are photos organised?",
    a: "Into ceremony folders — General, Pre-Wedding, Engagement, Haldi, Mehndi, Sangeet, Wedding, Reception and Wedding Videos — or a custom folder you name. Videos uploaded into General move to Wedding Videos automatically.",
  },
  {
    q: "Can the couple download originals?",
    a: "Yes. Every photo offers Download Original for the full file and Download Optimized for a lighter copy that's easy to share. There's also a download-all option in the gallery.",
  },
  {
    q: "How do I send the gallery to the couple?",
    a: "From the studio, one tap opens WhatsApp with a ready message containing the gallery link, the PIN, and Dknott Photography's Instagram and YouTube. You can also copy the link or download the QR code to print.",
  },
];

export default function Home() {
  const [theme, setTheme] = useState(GALLERY_THEMES[0]);
  const [openFaq, setOpenFaq] = useState(0);

  useEffect(() => {
    setTheme(readGalleryTheme());
  }, []);

  const pickTheme = (t) => {
    setTheme(t);
    saveGalleryTheme(t.id);
  };

  // Radio-group keyboard pattern for the palette picker: arrows move
  // and select, Home/End jump to the ends.
  const onThemeKeyDown = (e, index) => {
    const last = GALLERY_THEMES.length - 1;
    let next = null;
    if (e.key === "ArrowRight" || e.key === "ArrowDown") next = index === last ? 0 : index + 1;
    else if (e.key === "ArrowLeft" || e.key === "ArrowUp") next = index === 0 ? last : index - 1;
    else if (e.key === "Home") next = 0;
    else if (e.key === "End") next = last;
    if (next === null) return;
    e.preventDefault();
    pickTheme(GALLERY_THEMES[next]);
    document.getElementById(`theme-option-${GALLERY_THEMES[next].id}`)?.focus();
  };

  // FAQ accordion: arrows move between questions, Home/End jump.
  const onFaqKeyDown = (e, index) => {
    const last = FAQS.length - 1;
    let next = null;
    if (e.key === "ArrowDown") next = index === last ? 0 : index + 1;
    else if (e.key === "ArrowUp") next = index === 0 ? last : index - 1;
    else if (e.key === "Home") next = 0;
    else if (e.key === "End") next = last;
    if (next === null) return;
    e.preventDefault();
    document.getElementById(`faq-button-${next}`)?.focus();
  };

  return (
    <>
      <Head>
        <title>Dknott</title>
        <meta
          name="description"
          content="Dknott by Dknott Photography: private PIN-protected photo galleries for couples. No app, no account for the couple — open the link, enter the PIN, download your photos."
        />
      </Head>

      <div className="min-h-screen bg-ivory text-ink">
        <Navbar product="moments" />

        {/* ---------------- HERO ---------------- */}
        <section className="relative overflow-hidden px-5 pb-20 pt-52 sm:px-8 lg:pt-44">
          <div aria-hidden="true" className="glow-peach -left-40 top-10 h-[420px] w-[420px]" />
          <div aria-hidden="true" className="glow-lavender -right-40 top-24 h-[420px] w-[420px]" />
          <div className="relative mx-auto max-w-site text-center">
            <p className="mx-auto w-fit rounded-full border border-hairline bg-white px-4 py-1.5 text-[11px] font-bold uppercase tracking-[0.18em] text-wine">
              Dknott by Dknott Photography · Private galleries
            </p>
            <h1 className="mx-auto mt-7 max-w-[820px] font-serif text-[46px] leading-[1.06] sm:text-[72px]">
              Every couple keeps their photos{" "}
              <em className="text-wine">private,</em> and{" "}
              <em className="text-wine">beautifully</em> kept.
            </h1>
            <p className="mx-auto mt-6 max-w-[620px] text-[17px] leading-relaxed text-warmgrey">
              The photographer creates a gallery from the couple&apos;s name,
              sets a 4-digit PIN, and shares a link. The couple opens it,
              enters the PIN, and downloads their photos — no app, no account.
            </p>
            <div className="mt-9 flex flex-wrap items-center justify-center gap-3.5">
              <Link href="/couple-gallery" className="btn-primary">
                Open my gallery
              </Link>
              <Link href="/login" className="btn-secondary">
                Photographer login
              </Link>
            </div>
            <p className="mt-6 text-[13px] font-medium text-warmgrey">
              Dknott by Dknott Photography, for weddings, receptions and celebrations.
            </p>
            <ProductFrame />
          </div>
        </section>

        {/* ---------------- SOLUTIONS ---------------- */}
        <section id="solutions" className="scroll-mt-[196px] min-[380px]:scroll-mt-40 md:scroll-mt-24 px-5 py-[100px] sm:px-8">
          <div className="mx-auto max-w-site">
            <Eyebrow>Solutions</Eyebrow>
            <h2 className="mt-4 max-w-[640px] font-serif text-[40px] leading-[1.1] sm:text-[52px]">
              One studio, <em className="text-wine">every celebration.</em>
            </h2>
            <div className="mt-12 grid gap-6 md:grid-cols-3">
              {SOLUTIONS.map((s) => (
                <article key={s.title} className="card group overflow-hidden">
                  <img
                    src={s.img}
                    alt={s.alt}
                    className="aspect-[3/2] w-full object-cover transition duration-500 group-hover:scale-[1.03]"
                    loading="lazy" decoding="async"
                  />
                  <div className="p-6">
                    <h3 className="font-serif text-[26px] leading-tight">{s.title}</h3>
                    <p className="mt-2 text-[15px] leading-relaxed text-warmgrey">{s.copy}</p>
                    <Link href={s.href} className="link-arrow mt-4">
                      {s.cta} <span aria-hidden="true">→</span>
                    </Link>
                  </div>
                </article>
              ))}
            </div>
            <div className="scrollbar-hide mt-6 flex gap-6 overflow-x-auto pb-2 md:grid md:grid-cols-3 md:overflow-visible">
              {OCCASIONS.map((o) => (
                <figure
                  key={o.title}
                  className="relative m-0 block w-[260px] shrink-0 overflow-hidden rounded-[18px] md:w-auto"
                >
                  <img
                    src={o.img}
                    alt={o.alt}
                    className="aspect-[3/2] w-full object-cover"
                    loading="lazy" decoding="async"
                  />
                  <figcaption className="absolute bottom-4 left-4 rounded-[16px] bg-white px-4 py-2.5 text-ink">
                    <span className="block font-serif text-[18px] leading-tight">{o.title}</span>
                    <span className="block text-[12px] font-medium text-warmgrey">{o.copy}</span>
                  </figcaption>
                </figure>
              ))}
            </div>
          </div>
        </section>


        {/* ---- Dknott Events: separate product, one entry section ---- */}
        <section id="events" className="scroll-mt-[196px] min-[380px]:scroll-mt-40 md:scroll-mt-24 px-5 pb-[100px] sm:px-8">
          <div className="mx-auto grid max-w-site items-center gap-10 lg:grid-cols-2 lg:gap-20">
            <div>
              <Eyebrow>Dknott Events · Guest photo finder</Eyebrow>
              <h2 className="mt-4 font-serif text-[40px] leading-[1.1] sm:text-[52px]">
                Every guest finds <em className="text-wine">their</em> photos.
              </h2>
              <p className="mt-4 max-w-[480px] text-[16px] leading-relaxed text-warmgrey">
                Dknott Events is our separate guest photo finder — not part
                of your couple gallery. Every guest finds only the photos
                they appear in: scan the QR code at the venue, take one
                selfie, and your photos are ready to download. No app, no
                signup. Use the Dknott | Events switch at the top any time.
              </p>
              <ul className="mt-6 space-y-3">
                <Check>QR code at the venue, or a join link on WhatsApp</Check>
                <Check>One selfie finds only your photos, group shots included</Check>
                <Check>Your selfie is never stored; guests see only their own photos</Check>
              </ul>
              <div className="mt-8 flex flex-wrap gap-3.5">
                <Link href="/events" className="btn-primary">
                  Explore Dknott Events
                </Link>
                <Link href="/event" className="btn-secondary">
                  Find my photos
                </Link>
              </div>
            </div>
            <div className="card overflow-hidden shadow-soft">
              <img
                src={PHOTOS.eventsGuest}
                alt="Wedding celebration photograph by Dknott Photography"
                className="aspect-[4/3] w-full object-cover"
                loading="lazy" decoding="async"
              />
              <div className="flex flex-wrap items-center justify-between gap-3 p-6">
                <div>
                  <p className="font-serif text-[24px] leading-tight">Photos of you</p>
                  <p className="text-[13px] text-warmgrey">
                    Matched from one selfie at the event
                  </p>
                </div>
                <span className="rounded-full bg-sage px-3.5 py-1.5 text-[11px] font-bold uppercase tracking-[0.14em] text-ink">
                  Private
                </span>
              </div>
            </div>
          </div>
        </section>

        {/* ---------------- STATEMENT ---------------- */}
        <section className="px-5 py-[100px] sm:px-8">
          <p className="mx-auto max-w-[900px] text-center font-serif text-[34px] leading-[1.35] sm:text-[48px]">
            Shoot the celebration{" "}
            <img src={PHOTOS.pillHands} alt="" className="mx-1 inline-block h-[0.95em] w-[1.7em] rounded-full object-cover align-[-0.18em]" loading="lazy" decoding="async" />
            , upload once{" "}
            <img src={PHOTOS.pillRings} alt="" className="mx-1 inline-block h-[0.95em] w-[1.7em] rounded-full object-cover align-[-0.18em]" loading="lazy" decoding="async" />
            , and the couple opens <em className="text-wine">only their</em> gallery{" "}
            <img src={PHOTOS.pillLights} alt="" className="mx-1 inline-block h-[0.95em] w-[1.7em] rounded-full object-cover align-[-0.18em]" loading="lazy" decoding="async" />{" "}
            with a PIN.
          </p>
        </section>

        {/* ---------------- DARK PANEL ---------------- */}
        <section className="px-5 sm:px-8">
          <div className="mx-auto max-w-site rounded-frame bg-ink px-6 py-14 text-ivory sm:px-12 sm:py-16">
            <Eyebrow light>How a gallery comes to life</Eyebrow>
            <h2 className="mt-4 max-w-[620px] font-serif text-[38px] leading-[1.1] sm:text-[50px]">
              Upload. Protect. <em className="text-[#E8CFC9]">Deliver.</em>
            </h2>
            <div className="mt-12 grid gap-10 md:grid-cols-3">
              {[
                {
                  img: PHOTOS.updUpload,
                  alt: "Couple on a swing decorated with marigold garlands",
                  title: "Upload",
                  copy: "Drop photos and videos into ceremony folders — ten files at a time, with progress and cancel.",
                  note: "10 parallel uploads",
                },
                {
                  img: PHOTOS.updProtect,
                  alt: "Woman in an orange saree in a garden",
                  title: "Protect",
                  copy: "Set the 4-digit PIN and the studio logo watermark. Nothing is visible before the PIN.",
                  note: "PIN set · logo at 9%",
                },
                {
                  img: PHOTOS.updDeliver,
                  alt: "Couple embracing in a field at sunset",
                  title: "Deliver",
                  copy: "Share the private link or QR on WhatsApp. The couple opens, enters the PIN and downloads.",
                  note: "Link + PIN on WhatsApp",
                },
              ].map((c) => (
                <div key={c.title}>
                  <img
                    src={c.img}
                    alt={c.alt}
                    className="aspect-[3/2] w-full rounded-[18px] object-cover"
                    loading="lazy" decoding="async"
                  />
                  <h3 className="mt-5 font-serif text-[28px]">{c.title}</h3>
                  <p className="mt-2 text-[15px] leading-relaxed text-[rgba(250,247,242,0.72)]">
                    {c.copy}
                  </p>
                  <p className="mt-3 flex items-center gap-2 text-[12px] font-bold uppercase tracking-[0.14em] text-[#E8CFC9]">
                    <span aria-hidden="true" className="h-2 w-2 rounded-full bg-danger" />
                    {c.note}
                  </p>
                </div>
              ))}
            </div>
          </div>
        </section>

        {/* ---------------- FEATURE ROWS ---------------- */}
        <section className="px-5 sm:px-8">
          <div className="mx-auto max-w-site">
            {FEATURES.map((f, i) => (
              <div
                key={f.eyebrow}
                className="grid items-center gap-10 py-[80px] lg:grid-cols-2 lg:gap-20"
              >
                <div className={i % 2 === 1 ? "lg:order-2" : ""}>
                  <Eyebrow>{f.eyebrow}</Eyebrow>
                  <h2 className="mt-4 font-serif text-[38px] leading-[1.12] sm:text-[48px]">
                    {f.title}
                  </h2>
                  <p className="mt-4 max-w-[480px] text-[16px] leading-relaxed text-warmgrey">
                    {f.copy}
                  </p>
                  <ul className="mt-6 space-y-3">
                    {f.checks.map((c) => (
                      <Check key={c}>{c}</Check>
                    ))}
                  </ul>
                </div>
                <div className={i % 2 === 1 ? "lg:order-1" : ""}>{f.visual}</div>
              </div>
            ))}
          </div>
        </section>

        {/* ---------------- GALLERY THEMES / PALETTE PICKER ---------------- */}
        <section id="gallery-themes" className="relative scroll-mt-[196px] min-[380px]:scroll-mt-40 md:scroll-mt-24 overflow-hidden py-[110px]">
          <img
            src={PHOTOS.pinBg}
            alt=""
            aria-hidden="true"
            className="absolute inset-0 h-full w-full scale-110 object-cover blur-2xl"
            loading="lazy" decoding="async"
          />
          <div aria-hidden="true" className="absolute inset-0 bg-[rgba(250,247,242,0.72)]" />
          <div className="relative mx-auto max-w-site px-5 sm:px-8">
            <Eyebrow center>Gallery themes</Eyebrow>
            <h2 className="mx-auto mt-4 max-w-[680px] text-center font-serif text-[40px] leading-[1.1] sm:text-[52px]">
              Dress the gallery in <em className="text-wine">their</em> colours.
            </h2>
            <p className="mx-auto mt-4 max-w-[560px] text-center text-[16px] leading-relaxed text-warmgrey">
              Pick a palette and watch the couple&apos;s gallery recolour live.
              Your choice is remembered on this device and applied when the
              gallery opens here.
            </p>

            <div className="relative mx-auto mt-14 max-w-[860px]">
              {/* desktop gallery preview */}
              <div
                className="rounded-frame border p-5 shadow-float transition-colors duration-500 sm:p-8"
                style={{ backgroundColor: theme.ground, borderColor: theme.line, color: theme.text }}
              >
                <div className="flex items-baseline justify-between gap-4">
                  <p className="font-serif text-[20px]" style={{ color: theme.accent }}>
                    Dknott Photography
                  </p>
                  <p
                    className="text-[11px] font-bold uppercase tracking-[0.16em]"
                    style={{ color: theme.muted }}
                  >
                    65 photos · 2 videos
                  </p>
                </div>
                <img
                  src={PHOTOS.pinCover}
                  alt="Couple gallery cover photograph"
                  className="mt-5 aspect-[4/3] w-full rounded-[18px] object-cover"
                  loading="lazy" decoding="async"
                />
                <p className="mt-6 text-center text-[11px] font-bold uppercase tracking-[0.2em]" style={{ color: theme.muted }}>
                  Gallery by Dknott Photography
                </p>
                <p className="mt-1 text-center font-serif text-[36px] leading-tight sm:text-[44px]">
                  Ananya &amp; Rohan
                </p>
                <div className="mt-5 flex flex-wrap justify-center gap-x-7 gap-y-2 text-[14px] font-semibold">
                  {["All", "Haldi", "Wedding", "Reception", "Wedding Videos"].map((t, i) => (
                    <span
                      key={t}
                      className="pb-1"
                      style={
                        i === 2
                          ? { color: theme.accent, borderBottom: `2px solid ${theme.accent}` }
                          : { color: theme.muted }
                      }
                    >
                      {t}
                    </span>
                  ))}
                </div>
                <div className="mt-6 grid grid-cols-3 gap-3">
                  {[PHOTOS.pinGrid1, PHOTOS.pinGrid2, PHOTOS.pinGrid3].map((src, i) => (
                    <img
                      key={i}
                      src={src}
                      alt=""
                      className="aspect-[3/2] w-full rounded-[14px] object-cover"
                      loading="lazy" decoding="async"
                    />
                  ))}
                </div>
              </div>

              {/* phone preview, below the desktop preview */}
              <div className="relative mx-auto mt-14 w-[300px] max-w-full" aria-hidden="true">
                {/* side buttons */}
                <span className="absolute -left-[3px] top-32 h-14 w-[3px] rounded-full bg-ink" />
                <span className="absolute -left-[3px] top-52 h-10 w-[3px] rounded-full bg-ink" />
                <span className="absolute -right-[3px] top-36 h-20 w-[3px] rounded-full bg-ink" />
                <div className="rounded-[48px] border-[10px] border-ink bg-ink shadow-float">
                  <div
                    className="relative overflow-hidden rounded-[38px] transition-colors duration-500"
                    style={{ backgroundColor: theme.ground, color: theme.text }}
                  >
                    {/* status bar + dynamic island */}
                    <div className="relative flex items-center justify-between px-7 pt-3.5 text-[11px] font-bold">
                      <span>9:41</span>
                      <span className="absolute left-1/2 top-2.5 h-[22px] w-[88px] -translate-x-1/2 rounded-full bg-ink" />
                      <span className="flex items-end gap-1" aria-hidden="true">
                        <span className="flex items-end gap-[2px]">
                          {[4, 6, 8, 10].map((h) => (
                            <span key={h} className="w-[3px] rounded-sm" style={{ height: h, backgroundColor: theme.text }} />
                          ))}
                        </span>
                        <span
                          className="ml-1 inline-block h-[10px] w-[20px] rounded-[3px] border"
                          style={{ borderColor: theme.muted }}
                        >
                          <span className="block h-full w-3/4 rounded-[2px]" style={{ backgroundColor: theme.text }} />
                        </span>
                      </span>
                    </div>
                    <div className="px-5 pb-5 pt-5 text-center">
                      <BrandingLogo
                        
                        alt=""
                        className="mx-auto h-11 w-11 rounded-full border object-cover"
                        style={{ borderColor: theme.line }}
                        loading="lazy" decoding="async"
                      />
                      <p className="mt-2 font-serif text-[20px] leading-tight" style={{ color: theme.accent }}>
                        Dknott
                      </p>
                      <img
                        src={PHOTOS.pinPhone}
                        alt=""
                        className="mt-4 aspect-[3/2] w-full rounded-[20px] object-cover"
                        loading="lazy" decoding="async"
                      />
                      <p className="mt-4 font-serif text-[26px] leading-tight">
                        Ananya &amp; Rohan
                      </p>
                      <p className="mt-1 text-[12px] font-semibold" style={{ color: theme.muted }}>
                        Private gallery
                      </p>
                      <div className="mt-4 flex flex-wrap justify-center gap-1.5">
                        {["Haldi", "Wedding", "Reception"].map((f, i) => (
                          <span
                            key={f}
                            className="rounded-full px-3 py-1.5 text-[11px] font-semibold"
                            style={
                              i === 1
                                ? { backgroundColor: theme.accent, color: theme.ground }
                                : { border: `1px solid ${theme.line}`, color: theme.muted }
                            }
                          >
                            {f}
                          </span>
                        ))}
                      </div>
                      <p className="mt-4 text-[11px] font-medium" style={{ color: theme.muted }}>
                        Opened with a 4-digit PIN
                      </p>
                      <span
                        className="mx-auto mt-5 block h-1 w-24 rounded-full opacity-60"
                        style={{ backgroundColor: theme.muted }}
                      />
                    </div>
                  </div>
                </div>
              </div>
            </div>

            {/* palette picker */}
            <div className="card mx-auto mt-14 max-w-[640px] p-6 shadow-soft">
              <div className="flex items-center justify-between gap-4">
                <p className="text-[13px] font-bold uppercase tracking-[0.14em] text-warmgrey">
                  Gallery palette
                </p>
                <p className="font-serif text-[20px] text-wine">{theme.name}</p>
              </div>
              <div className="mt-4 flex flex-wrap gap-3" role="radiogroup" aria-label="Gallery colour theme">
                {GALLERY_THEMES.map((t, ti) => (
                  <button
                    key={t.id}
                    id={`theme-option-${t.id}`}
                    type="button"
                    role="radio"
                    aria-checked={theme.id === t.id}
                    aria-label={`${t.name} theme`}
                    title={t.name}
                    tabIndex={theme.id === t.id ? 0 : -1}
                    onKeyDown={(e) => onThemeKeyDown(e, ti)}
                    onClick={() => pickTheme(t)}
                    className={`h-11 w-11 shrink-0 rounded-full border transition ${
                      theme.id === t.id
                        ? "ring-2 ring-wine ring-offset-2 ring-offset-white"
                        : "border-hairline hover:scale-105"
                    }`}
                    style={{
                      background: `linear-gradient(135deg, ${t.ground} 50%, ${t.accent} 50%)`,
                    }}
                  />
                ))}
              </div>
              <p className="mt-4 text-[13px] leading-relaxed text-warmgrey">
                The chosen palette is saved on this device and colours the
                couple gallery when it opens here.
              </p>
            </div>
          </div>
        </section>

        {/* ---------------- ADVANTAGES ---------------- */}
        <section className="px-5 py-[100px] sm:px-8">
          <div className="mx-auto max-w-site">
            <Eyebrow>Advantages</Eyebrow>
            <h2 className="mt-4 max-w-[620px] font-serif text-[40px] leading-[1.1] sm:text-[52px]">
              Everything a gallery needs, <em className="text-wine">nothing it doesn&apos;t.</em>
            </h2>
            <ul className="mt-12 grid gap-x-10 gap-y-5 sm:grid-cols-2 lg:grid-cols-3">
              {ADVANTAGES.map((a) => (
                <Check key={a}>
                  <span className="font-medium text-ink">{a}</span>
                </Check>
              ))}
            </ul>
          </div>
        </section>

        {/* ---------------- COMPARISON ---------------- */}
        <section className="px-5 pb-[100px] sm:px-8">
          <div className="mx-auto max-w-site">
            <Eyebrow>Compare</Eyebrow>
            <h2 className="mt-4 max-w-[680px] font-serif text-[40px] leading-[1.1] sm:text-[52px]">
              Kinder than a <em className="text-wine">Drive link.</em>
            </h2>
            <div className="card scrollbar-hide mt-12 overflow-x-auto">
              <table className="w-full min-w-[760px] text-left text-[15px]">
                <thead>
                  <tr className="border-b border-hairline text-[11px] font-bold uppercase tracking-[0.16em] text-warmgrey">
                    <th className="sticky left-0 bg-white px-6 py-4 font-bold"> </th>
                    <th className="px-6 py-4 font-bold">Google Drive / ZIP link</th>
                    <th className="px-6 py-4 font-bold">WhatsApp group dump</th>
                    <th className="bg-sage px-6 py-4 font-bold text-[#2E4A34]">Dknott</th>
                  </tr>
                </thead>
                <tbody>
                  {COMPARISON.map(([label, drive, wa, moments]) => (
                    <tr key={label} className="border-b border-hairline last:border-0">
                      <th className="sticky left-0 bg-white px-6 py-4 font-semibold text-ink">
                        {label}
                      </th>
                      <td className="px-6 py-4 text-warmgrey">{drive}</td>
                      <td className="px-6 py-4 text-warmgrey">{wa}</td>
                      <td className="bg-sage px-6 py-4 font-semibold text-ink">{moments}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="mt-10 text-center">
              <Link href="/login" className="btn-primary">
                Photographer login
              </Link>
            </div>
          </div>
        </section>

        {/* ---------------- FACTS ---------------- */}
        <section className="px-5 sm:px-8">
          <div className="mx-auto grid max-w-site grid-cols-2 gap-y-10 border-t border-hairline py-14 lg:grid-cols-4">
            {FACTS.map(([n, label]) => (
              <div key={label} className="px-2 text-center sm:px-6">
                <p className="font-serif text-[56px] leading-none text-wine sm:text-[68px]">{n}</p>
                <p className="mx-auto mt-2 max-w-[200px] text-[13px] font-medium leading-relaxed text-warmgrey">
                  {label}
                </p>
              </div>
            ))}
          </div>
        </section>

        {/* ---------------- HOW IT WORKS ---------------- */}
        <section id="how-it-works" className="scroll-mt-[196px] min-[380px]:scroll-mt-40 md:scroll-mt-24 px-5 py-[100px] sm:px-8">
          <div className="mx-auto max-w-site">
            <Eyebrow>How it works</Eyebrow>
            <h2 className="mt-4 max-w-[680px] font-serif text-[40px] leading-[1.1] sm:text-[52px]">
              From shoot to the couple&apos;s hands in <em className="text-wine">four steps.</em>
            </h2>
            <div className="mt-14 grid gap-12 sm:grid-cols-2 lg:grid-cols-4">
              {STEPS.map((s) => (
                <div key={s.n}>
                  <p className="font-serif text-[56px] leading-none text-stone2">{s.n}</p>
                  <h3 className="mt-4 font-serif text-[24px] leading-snug">{s.title}</h3>
                  <p className="mt-2.5 text-[15px] leading-relaxed text-warmgrey">{s.desc}</p>
                </div>
              ))}
            </div>
          </div>
        </section>

        {/* ---------------- FAQ ---------------- */}
        <section id="faq" className="scroll-mt-[196px] min-[380px]:scroll-mt-40 md:scroll-mt-24 px-5 pb-[110px] sm:px-8">
          <div className="mx-auto max-w-[820px]">
            <Eyebrow>Questions</Eyebrow>
            <h2 className="mt-4 font-serif text-[40px] leading-[1.1] sm:text-[52px]">
              Asked, <em className="text-wine">answered.</em>
            </h2>
            <div className="mt-10">
              {FAQS.map((f, i) => {
                const open = openFaq === i;
                return (
                  <div key={f.q} className="border-b border-hairline first:border-t">
                    <button
                      type="button"
                      id={`faq-button-${i}`}
                      aria-expanded={open}
                      aria-controls={`faq-panel-${i}`}
                      onKeyDown={(e) => onFaqKeyDown(e, i)}
                      onClick={() => setOpenFaq(open ? -1 : i)}
                      className="flex min-h-[64px] w-full items-center justify-between gap-6 py-4 text-left"
                    >
                      <span className="font-serif text-[22px] leading-snug text-ink">{f.q}</span>
                      <span
                        aria-hidden="true"
                        className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-full border border-hairline bg-white text-lg text-wine transition-transform duration-300 ${
                          open ? "rotate-45" : ""
                        }`}
                      >
                        +
                      </span>
                    </button>
                    {open && (
                      <div
                        id={`faq-panel-${i}`}
                        role="region"
                        aria-labelledby={`faq-button-${i}`}
                      >
                        <p className="max-w-[680px] pb-6 text-[15px] leading-relaxed text-warmgrey">
                          {f.a}
                        </p>
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          </div>
        </section>

        {/* ---------------- FINAL CTA ---------------- */}
        <section className="relative overflow-hidden px-5 pb-[120px] pt-[40px] sm:px-8">
          <div aria-hidden="true" className="glow-peach -left-40 bottom-0 h-[420px] w-[420px]" />
          <div aria-hidden="true" className="glow-lavender -right-40 bottom-10 h-[420px] w-[420px]" />
          <div className="relative mx-auto max-w-[760px] text-center">
            <Eyebrow center>Private galleries</Eyebrow>
            <h2 className="mt-5 font-serif text-[44px] leading-[1.08] sm:text-[64px]">
              Your photos, <em className="text-wine">beautifully kept.</em>
            </h2>
            <p className="mx-auto mt-5 max-w-[560px] text-[16px] leading-relaxed text-warmgrey">
              Got a gallery link from your photographer? Open it and enter your
              PIN. Shooting a wedding? Log in and create your first gallery.
            </p>
            <div className="mt-9 flex flex-wrap items-center justify-center gap-3.5">
              <Link href="/couple-gallery" className="btn-primary">
                Open my gallery
              </Link>
              <Link href="/login" className="btn-secondary">
                Photographer login
              </Link>
            </div>
            <p className="mt-6 text-[13px] font-medium text-warmgrey">
              No app to install · Private by design
            </p>
          </div>
        </section>

        {/* ---------------- FOOTER ---------------- */}
        <footer className="border-t border-hairline px-5 pb-10 pt-16 sm:px-8">
          <div className="mx-auto max-w-site">
            <div className="grid gap-12 md:grid-cols-[1.4fr_1fr_1fr_1fr_1fr]">
              <div>
                <p className="flex items-center gap-2.5">
                  <BrandingLogo  alt="Dknott Photography" className="h-16 w-16 rounded-full border border-hairline object-cover" />
                </p>
                <p className="mt-4 max-w-[300px] text-[14px] leading-relaxed text-warmgrey">
                  Dknott: private PIN galleries for couples, by Dknott Photography.
                  Your photos stay yours.
                </p>
              </div>
              {[
                {
                  head: "Product",
                  links: [
                    ["/couple-gallery", "Open my gallery"],
                    ["/login", "Photographer login"],
                  ],
                },
                {
                  head: "Solutions",
                  links: [
                    ["/#solutions", "Private couple galleries"],
                    ["/events", "Dknott Events"],
                    ["/#gallery-themes", "Gallery themes"],
                    ["/#how-it-works", "How it works"],
                    ["/#faq", "FAQ"],
                  ],
                },
                {
                  head: "Company",
                  links: [
                    ["https://www.dknottphotography.in", "dknottphotography.in"],
                    ["https://www.instagram.com/dknottphotography", "Instagram"],
                    ["https://m.youtube.com/@dknottphotography", "YouTube"],
                  ],
                },
                {
                  head: "Legal",
                  links: [
                    ["/privacy", "Privacy Policy"],
                    ["/terms", "Terms of Service"],
                  ],
                },
              ].map((col) => (
                <nav key={col.head} aria-label={col.head}>
                  <p className="text-[11px] font-bold uppercase tracking-[0.18em] text-warmgrey">
                    {col.head}
                  </p>
                  <ul className="mt-4 space-y-1">
                    {col.links.map(([href, label]) =>
                      href.startsWith("http") ? (
                        <li key={label}>
                          <a
                            href={href}
                            target="_blank"
                            rel="noreferrer"
                            className="inline-flex min-h-[44px] items-center text-[15px] text-ink transition hover:text-wine"
                          >
                            {label}
                          </a>
                        </li>
                      ) : (
                        <li key={label}>
                          <Link
                            href={href}
                            className="inline-flex min-h-[44px] items-center text-[15px] text-ink transition hover:text-wine"
                          >
                            {label}
                          </Link>
                        </li>
                      )
                    )}
                  </ul>
                </nav>
              ))}
            </div>
            <div className="mt-14 flex flex-col items-center justify-between gap-3 border-t border-hairline pt-7 text-[13px] text-warmgrey sm:flex-row">
              <p>© {new Date().getFullYear()} Dknott Photography · Dknott</p>
              <p>Private galleries. Your photos stay yours.</p>
            </div>
          </div>
        </footer>
      </div>
    </>
  );
}
