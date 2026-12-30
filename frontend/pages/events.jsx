import { useState } from "react";
import Head from "next/head";
import Link from "next/link";
import Navbar from "../components/Navbar";
import {
  IconArrowRight,
  IconCheck,
  IconDownload,
  IconLock,
  IconQr,
} from "../components/icons";
import BrandingLogo from "../components/BrandingLogo";

// Dknott Events landing — guest photo finder by Dknott Photography,
// a separate product from Moments couple galleries, in the
// same wine / ivory editorial system as Moments. Adapted from the
// Events design prototype: Dknott logo only, no other branding, no
// pricing / testimonials / invented metrics.
// Real Dknott Photography photos (dknottphotography.in Cloudinary).
// One photo per couple on this page, mockup grids included.
// ar matches the slot's CSS aspect ratio (cards 4:3, wide slots 3:2,
// grid thumbs 1:1 — no panoramic strips); g_auto keeps faces in frame.
const u = (path, w = 900, ar = "3:2") =>
  `https://res.cloudinary.com/ddcwf9ji/image/upload/c_fill,g_auto,ar_${ar},w_${w},q_auto,f_auto/${path}`;

const PHOTOS = {
  heroCeremony: u("v1790328883/RSR_3555_1.jpg", 1200, "3:2"),
  heroGrid1: u("v1788939964/DKN_2865.jpg", 500, "1:1"),
  heroGrid2: u("v1790350983/_ANV9169_1.jpg", 500, "1:1"),
  heroGrid3: u("v1788940203/RAM00727.jpg", 500, "1:1"),
  heroGrid4: u("v1790147838/DKN_13.jpg_1.jpg", 500, "1:1"),
  solFinder: u("v1790154903/1.jpg.jpg", 900, "4:3"),
  solStudio: u("v1790154790/DKN_1893.JPG.jpg", 900, "4:3"),
  solPrivate: u("v1789971239/10490ea6-69c3-4a15-b437-a4d6c77a67a9.jpg", 900, "4:3"),
  occWeddings: u("v1788932379/DKN_5330.jpg", 900, "3:2"),
  occReceptions: u("v1790154907/3.jpg.jpg", 900, "3:2"),
  occEngagements: u("v1790349408/RSR_5653-2_1.jpg", 900, "3:2"),
  pillBouquet: u("v1789971616/fae2dea5-aabc-4277-a694-eb13901af76b.jpg", 400, "3:2"),
  pillHands: u("v1790154845/DKN_4.jpg_1.jpg", 400, "3:2"),
  pillPortrait: u("v1790154924/4.jpg.jpg", 400, "3:2"),
  updUpload: u("v1789970943/5aba0073-ade2-4b46-98d4-b5d85deec02c.jpg", 900, "3:2"),
  updMatch: u("v1788939947/DSC_5088.jpg", 900, "3:2"),
  updDeliver: u("v1788941778/gallery_5.jpg", 900, "3:2"),
  selfie: u("v1788940079/DKN_6907.jpg", 300, "1:1"),
  matchGrid1: u("v1789971661/2d2d7117-57b0-4cfd-a2df-393d0e57a508.jpg", 500, "1:1"),
  matchGrid2: u("v1790154841/DKN_2.jpg.jpg", 500, "1:1"),
  matchGrid3: u("v1790154897/DKN_3.jpg.jpg", 500, "1:1"),
  matchGrid4: u("v1788939980/5.jpg", 500, "1:1"),
  matchGrid5: u("v1788940083/DKN_6954.jpg", 500, "1:1"),
  matchGrid6: u("v1789970665/img1.jpg", 500, "1:1"),
  whatsappCouple: u("v1788939963/DKN_2843.jpg", 800, "4:3"),
  matchedPhoto: u("v1788939889/DKN_6119.jpg", 1000, "3:2"),
};

const SOLUTIONS = [
  {
    img: PHOTOS.solFinder,
    alt: "Couple dancing under reception stage lights",
    title: "Guest photo finder",
    copy: "Guests scan the event QR, take one selfie, and see only the photos they appear in.",
    href: "/event",
    cta: "Find my photos",
  },
  {
    img: PHOTOS.solStudio,
    alt: "Couple in a dramatic gown portrait by Dknott Photography",
    title: "Photographer studio",
    copy: "Create an event, upload the photos, and share one QR code at the venue.",
    href: "/events-login",
    cta: "Photographer login",
  },
  {
    img: PHOTOS.solPrivate,
    alt: "Couple laughing together at their celebration",
    title: "Sharing that stays private",
    copy: "Nobody browses anyone else's photos. Each guest gets their own photos, ready to download.",
    href: "/events#how-it-works",
    cta: "See how it works",
  },
];

const OCCASIONS = [
  { img: PHOTOS.occWeddings, alt: "Couple laughing together in traditional attire", title: "Weddings", copy: "Every guest finds their photos" },
  { img: PHOTOS.occReceptions, alt: "Groom portrait at the reception", title: "Receptions", copy: "One QR code at the venue" },
  { img: PHOTOS.occEngagements, alt: "Couple walking together by the sea", title: "Engagements", copy: "One selfie in, only your photos out" },
];

const ADVANTAGES = [
  "QR guest joining",
  "Selfie face matching",
  "Only-my-photos privacy",
  "Group shots included",
  "WhatsApp sharing",
  "Downloads for every guest",
  "No app to install",
  "No guest signup",
  "Face data deleted with the event",
];

const COMPARISON = [
  ["Finding your photos", "Scroll through every photo in the folder", "Search a long chat, photo by photo", "One selfie, only your photos appear"],
  ["Privacy", "Anyone with the link sees everything", "The whole group sees every photo", "Guests see only photos they are in"],
  ["New photos during the event", "Wait for a fresh link or ZIP", "More messages to scroll past", "Search again, new matches appear"],
  ["Downloads", "Download the whole folder to keep a few", "Compressed copies, saved one by one", "Download your photos, one or all"],
  ["Guest experience", "Accounts, folders and large files", "Notifications for everyone else's photos", "Scan, selfie, done — in the browser"],
];

const STEPS = [
  {
    n: "01",
    title: "Photographer uploads",
    copy: "The event photos go into the studio, and each event gets its own join link and QR code.",
  },
  {
    n: "02",
    title: "QR to join",
    copy: "Guests point their camera at the QR code at the venue — or type the event code. No app, no signup.",
  },
  {
    n: "03",
    title: "Selfie is the key",
    copy: "One front-camera selfie, taken right inside the page, so we can find only your photos. The selfie itself is never stored.",
  },
  {
    n: "04",
    title: "Gallery finds you",
    copy: "Your face is matched across every photo, group shots included, and your photos are assembled for download.",
  },
];

const FAQS = [
  {
    q: "Do guests need to install an app or sign up?",
    a: "No. Dknott Events runs in the browser guests already have. They scan the QR code, take a selfie, and their photos appear — no app, no account.",
  },
  {
    q: "Is the selfie stored?",
    a: "No. The selfie is used in memory only to find the guest's photos and is never saved. Face-matching data for an event is deleted when the photographer deletes the event or its retention period ends.",
  },
  {
    q: "Who can see the event photos?",
    a: "Each guest sees only the photos they appear in. Guests cannot browse the full event album or anyone else's photos. The photographer can also protect an event with a PIN.",
  },
  {
    q: "How accurate is the matching?",
    a: "Matching uses a strict similarity threshold, so a photo is shown only when the face match is confident. If a guest finds no photos, the photographer may still be uploading — searching again a little later, or with a clearer front-facing selfie, usually helps.",
  },
  {
    q: "How long are event photos kept?",
    a: "Each event has a retention period set by the photographer (60 days by default). When it ends — or when the photographer deletes the event — the photos and face-matching data are removed.",
  },
  {
    q: "Can guests download their photos?",
    a: "Yes. Every matched photo can be downloaded on its own, or all of them together from the results page.",
  },
];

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

function CheckList({ items }) {
  return (
    <ul className="mt-6 space-y-3">
      {items.map((item) => (
        <li key={item} className="flex items-start gap-3 text-[15px] text-ink">
          <span className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-sage text-success">
            <IconCheck size={13} />
          </span>
          {item}
        </li>
      ))}
    </ul>
  );
}

export default function EventsPage() {
  const [openFaq, setOpenFaq] = useState(0);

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
    document.getElementById(`events-faq-button-${next}`)?.focus();
  };

  return (
    <>
      <Head>
        <title>Dknott</title>
        <meta
          name="description"
          content="Dknott Events by Dknott Photography. Guests scan a QR code, check in with one selfie, and get only the photos they appear in — no app, no signup. The selfie is never stored."
        />
      </Head>

      <div className="min-h-screen bg-ivory text-ink">
        <Navbar product="events" />

        {/* ---------------- HERO ---------------- */}
        <section className="relative overflow-hidden px-5 pb-16 pt-52 min-[380px]:pt-40 sm:px-8 lg:pt-44">
          <div aria-hidden="true" className="glow-peach -left-40 top-10 h-[420px] w-[420px]" />
          <div aria-hidden="true" className="glow-lavender -right-40 top-24 h-[420px] w-[420px]" />
          <div className="relative mx-auto max-w-[760px] text-center">
            <p className="mx-auto w-fit rounded-full border border-hairline bg-white px-4 py-1.5 text-[11px] font-bold uppercase tracking-[0.18em] text-wine">
              Dknott Events by Dknott Photography · Guest photo finder
            </p>
            <h1 className="mt-7 font-serif text-[46px] leading-[1.06] sm:text-[72px]">
              Every guest finds <em className="text-wine">their</em> photos.
            </h1>
            <p className="mx-auto mt-6 max-w-[560px] text-[17px] leading-relaxed text-warmgrey">
              The photographer uploads the event. Guests scan a QR code, take
              one selfie, and get back only the photos they are in — group
              shots included, nothing to install.
            </p>
            <div className="mt-9 flex flex-wrap items-center justify-center gap-3.5">
              <Link href="/event" className="btn-primary">
                Find my photos <IconArrowRight size={16} />
              </Link>
              <Link href="/events#how-it-works" className="btn-secondary">
                How it works
              </Link>
            </div>
            <p className="mx-auto mt-6 flex max-w-[520px] items-start justify-center gap-2 text-[13px] font-medium leading-relaxed text-warmgrey">
              <span className="mt-0.5 shrink-0 text-wine">
                <IconLock size={14} />
              </span>
              Your selfie is used only to find your photos and is never
              stored. Guests see only their own photos.
            </p>
          </div>
        </section>

        {/* ---------------- PRODUCT FRAME ---------------- */}
        <section className="px-5 sm:px-8">
          <div className="mx-auto max-w-site overflow-hidden rounded-frame border border-hairline bg-white shadow-float">
            <div className="flex items-center gap-2 border-b border-hairline px-5 py-3">
              <span aria-hidden="true" className="h-2.5 w-2.5 rounded-full bg-blush ring-1 ring-hairline" />
              <span aria-hidden="true" className="h-2.5 w-2.5 rounded-full bg-peach ring-1 ring-hairline" />
              <span aria-hidden="true" className="h-2.5 w-2.5 rounded-full bg-sage ring-1 ring-hairline" />
              <span className="ml-3 hidden text-xs font-medium text-warmgrey sm:block">
                Photographer studio · Dknott Events
              </span>
              <span className="ml-auto inline-flex items-center gap-1.5 rounded-full bg-sage px-3 py-1 text-[11px] font-bold uppercase tracking-[0.12em] text-ink">
                <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-success" />
                Live · Reception
              </span>
            </div>
            <div className="grid md:grid-cols-[1.5fr_1fr]">
              <div className="p-5 sm:p-7">
                <p className="eyebrow eyebrow-grey">Photographer studio</p>
                <p className="mt-2 font-serif text-[34px] leading-tight">
                  Good evening, <em className="text-wine">Dknott.</em>
                </p>
                <img
                  src={PHOTOS.heroCeremony}
                  alt="Wedding ceremony with family and guests"
                  className="mt-5 aspect-[3/2] w-full rounded-[18px] object-cover"
                />
                <div className="mt-4 flex items-center justify-between gap-3">
                  <div className="min-w-0">
                    <p className="truncate font-serif text-[22px] leading-tight">
                      Ananya &amp; Rohan — Reception
                    </p>
                    <p className="text-[13px] text-warmgrey">
                      Guests are finding their photos
                    </p>
                  </div>
                  <Link href="/events-login" className="btn-primary shrink-0 !min-h-[44px] !px-5 !py-2 text-sm">
                    + New event
                  </Link>
                </div>
              </div>
              {/* miniature phone: one guest's matched photos */}
              <div className="flex items-center justify-center bg-blush px-6 py-8">
                <div className="w-[218px] rounded-[36px] border-[6px] border-ink bg-ivory p-3 shadow-soft">
                  <div aria-hidden="true" className="mx-auto mb-3 h-1.5 w-14 rounded-full bg-hairline" />
                  <div className="flex items-center justify-between gap-2">
                    <p className="font-serif text-[19px] leading-tight">
                      Photos of <em className="text-wine">you</em>
                    </p>
                    <span className="inline-flex items-center gap-1 rounded-full bg-sage px-2 py-0.5 text-[9px] font-bold uppercase tracking-[0.12em] text-ink">
                      <IconLock size={9} /> Private
                    </span>
                  </div>
                  <div className="mt-3 grid grid-cols-2 gap-2">
                    {[PHOTOS.heroGrid1, PHOTOS.heroGrid2, PHOTOS.heroGrid3, PHOTOS.heroGrid4].map(
                      (src, i) => (
                        <span key={i} className="relative block overflow-hidden rounded-[12px]">
                          <img src={src} alt="" className="aspect-square w-full object-cover" loading="lazy" decoding="async" />
                          <span className="absolute bottom-1.5 right-1.5 flex h-5 w-5 items-center justify-center rounded-full bg-success text-white">
                            <IconCheck size={11} />
                          </span>
                        </span>
                      )
                    )}
                  </div>
                  <Link href="/event" aria-label="Find my photos to download them all" className="btn-primary mt-4 w-full !min-h-[44px] !px-4 !py-2 text-sm">
                    <IconDownload size={14} /> Download all
                  </Link>
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* ---------------- SOLUTIONS ---------------- */}
        <section id="solutions" className="scroll-mt-[196px] min-[380px]:scroll-mt-40 md:scroll-mt-24 px-5 py-[100px] sm:px-8">
          <div className="mx-auto max-w-site">
            <Eyebrow center>Solutions</Eyebrow>
            <h2 className="mx-auto mt-4 max-w-[640px] text-center font-serif text-[40px] leading-[1.1] sm:text-[52px]">
              One event, <em className="text-wine">every guest</em> looked after.
            </h2>
            <div className="mt-12 grid gap-6 md:grid-cols-3">
              {SOLUTIONS.map((s) => (
                <article key={s.title} className="card group overflow-hidden">
                  <img
                    src={s.img}
                    alt={s.alt}
                    className="aspect-[4/3] w-full object-cover transition duration-500 group-hover:scale-[1.03]"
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

        {/* ---------------- STATEMENT ---------------- */}
        <section className="px-5 pb-[100px] sm:px-8">
          <p className="mx-auto max-w-[900px] text-center font-serif text-[34px] leading-[1.35] sm:text-[48px]">
            Shoot the celebration{" "}
            <img src={PHOTOS.pillBouquet} alt="" className="mx-1 inline-block h-[1em] w-[1.5em] rounded-full object-cover align-[-0.22em]" loading="lazy" decoding="async" />
            , upload once{" "}
            <img src={PHOTOS.pillHands} alt="" className="mx-1 inline-block h-[1em] w-[1.5em] rounded-full object-cover align-[-0.22em]" loading="lazy" decoding="async" />
            , and every guest gets <em className="text-wine">only their</em> photos{" "}
            <img src={PHOTOS.pillPortrait} alt="" className="mx-1 inline-block h-[1em] w-[1.5em] rounded-full object-cover align-[-0.22em]" loading="lazy" decoding="async" />{" "}
            in minutes.
          </p>
        </section>

        {/* ---------------- DARK PANEL ---------------- */}
        <section className="px-5 sm:px-8">
          <div className="mx-auto max-w-site rounded-frame bg-ink px-6 py-14 text-ivory sm:px-12 sm:py-16">
            <Eyebrow light>Live at the venue</Eyebrow>
            <h2 className="mt-4 max-w-[620px] font-serif text-[38px] leading-[1.1] sm:text-[50px]">
              Upload. Match. <em className="text-[#E8CFC9]">Deliver.</em>
            </h2>
            <div className="mt-12 grid gap-10 md:grid-cols-3">
              {[
                {
                  img: PHOTOS.updUpload,
                  alt: "Couple seated together in traditional attire",
                  title: "Upload",
                  copy: "Event photos go into the studio as the celebration unfolds.",
                  note: "Photos arriving from the venue",
                },
                {
                  img: PHOTOS.updMatch,
                  alt: "Couple on a marigold-decorated swing",
                  title: "Match",
                  copy: "Each guest's selfie is matched across every photo, group shots included, at a strict similarity threshold.",
                  note: "Faces matched, guest by guest",
                },
                {
                  img: PHOTOS.updDeliver,
                  alt: "Couple embracing in a field at sunset",
                  title: "Deliver",
                  copy: "Guests download only their own photos, straight to their phone.",
                  note: "Only-my-photos, ready to keep",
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
            {/* QR standee */}
            <div className="grid items-center gap-10 py-[80px] lg:grid-cols-2 lg:gap-20">
              <div>
                <Eyebrow>QR to join</Eyebrow>
                <h2 className="mt-4 font-serif text-[38px] leading-[1.12] sm:text-[48px]">
                  One QR code at the venue, <em className="text-wine">every guest</em> inside.
                </h2>
                <p className="mt-4 max-w-[480px] text-[16px] leading-relaxed text-warmgrey">
                  Every event gets its own QR code and join link. Print the
                  poster, place it at the entrance, and guests are in with a
                  single scan.
                </p>
                <CheckList
                  items={[
                    "A QR poster ready to print",
                    "Join link for WhatsApp sharing",
                    "Event code you can type instead",
                  ]}
                />
                <Link href="/events-login" className="link-arrow mt-7">
                  Create your event <span aria-hidden="true">→</span>
                </Link>
              </div>
              <div className="flex justify-center">
                <div className="card w-full max-w-[340px] p-7 text-center shadow-soft">
                  <BrandingLogo
                    
                    alt="Dknott Photography"
                    className="mx-auto h-12 w-12 rounded-full border border-hairline object-cover"
                  />
                  <p className="mt-3 font-serif text-[28px] leading-tight">
                    Scan here, get <em className="text-wine">your photos</em>
                  </p>
                  <img
                    src="/sample-qr.svg"
                    alt="Sample event QR code"
                    className="mx-auto mt-5 h-44 w-44 rounded-[16px] bg-white p-2 ring-1 ring-hairline"
                    loading="lazy" decoding="async"
                  />
                  <p className="mt-4 font-serif text-[20px]">Ananya &amp; Rohan — Reception</p>
                  <p className="mt-1 text-[12px] font-semibold uppercase tracking-[0.16em] text-warmgrey">
                    by Dknott Photography
                  </p>
                </div>
              </div>
            </div>

            {/* Selfie match */}
            <div className="grid items-center gap-10 py-[80px] lg:grid-cols-2 lg:gap-20">
              <div className="order-2 flex justify-center lg:order-1">
                <div className="card w-full max-w-[380px] p-6 shadow-soft">
                  <div className="flex items-center gap-4">
                    <img
                      src={PHOTOS.selfie}
                      alt="Guest selfie"
                      className="h-16 w-16 rounded-full object-cover ring-2 ring-blush"
                      loading="lazy" decoding="async"
                    />
                    <div>
                      <p className="font-serif text-[22px] leading-tight">Photos of you</p>
                      <span className="mt-1 inline-flex items-center gap-1 rounded-full bg-sage px-2.5 py-0.5 text-[10px] font-bold uppercase tracking-[0.12em] text-ink">
                        <IconLock size={10} /> Private
                      </span>
                    </div>
                  </div>
                  <div className="mt-5 grid grid-cols-3 gap-2">
                    {[
                      PHOTOS.matchGrid1,
                      PHOTOS.matchGrid2,
                      PHOTOS.matchGrid3,
                      PHOTOS.matchGrid4,
                      PHOTOS.matchGrid5,
                      PHOTOS.matchGrid6,
                    ].map((src, i) => (
                      <span key={i} className="relative block overflow-hidden rounded-[12px]">
                        <img src={src} alt="" className="aspect-square w-full object-cover" loading="lazy" decoding="async" />
                        <span className="absolute bottom-1.5 right-1.5 flex h-5 w-5 items-center justify-center rounded-full bg-success text-white">
                          <IconCheck size={11} />
                        </span>
                      </span>
                    ))}
                  </div>
                  <p className="mt-4 text-center text-[13px] text-warmgrey">
                    Matched from one selfie — group shots included.
                  </p>
                </div>
              </div>
              <div className="order-1 lg:order-2">
                <Eyebrow>Selfie face match</Eyebrow>
                <h2 className="mt-4 font-serif text-[38px] leading-[1.12] sm:text-[48px]">
                  Your selfie is <em className="text-wine">the key.</em>
                </h2>
                <p className="mt-4 max-w-[480px] text-[16px] leading-relaxed text-warmgrey">
                  One front-camera selfie, taken right inside the page. Your
                  face is matched across the whole event at a strict
                  similarity threshold, and only the photos you appear in
                  come back.
                </p>
                <CheckList
                  items={[
                    "Live in-page camera, or choose a photo",
                    "Guests see only their own matches",
                    "The selfie is never stored",
                  ]}
                />
                <Link href="/event" className="link-arrow mt-7">
                  Find my photos <span aria-hidden="true">→</span>
                </Link>
              </div>
            </div>

            {/* WhatsApp sharing */}
            <div className="grid items-center gap-10 py-[80px] lg:grid-cols-2 lg:gap-20">
              <div>
                <Eyebrow>WhatsApp sharing</Eyebrow>
                <h2 className="mt-4 font-serif text-[38px] leading-[1.12] sm:text-[48px]">
                  Send the join link where guests <em className="text-wine">already are.</em>
                </h2>
                <p className="mt-4 max-w-[480px] text-[16px] leading-relaxed text-warmgrey">
                  Copy the event join link from the studio and share it on
                  WhatsApp. Guests open it, check in with a selfie, and their
                  photos are waiting.
                </p>
                <CheckList
                  items={[
                    "One link per event",
                    "Works for guests who missed the QR",
                    "No account maze for guests",
                  ]}
                />
                <Link href="/events-login" className="link-arrow mt-7">
                  Photographer login <span aria-hidden="true">→</span>
                </Link>
              </div>
              <div className="flex justify-center">
                <div className="w-[280px] rounded-[36px] border-[6px] border-ink bg-[#E9E2D8] p-3 shadow-soft">
                  <div aria-hidden="true" className="mx-auto mb-3 h-1.5 w-14 rounded-full bg-[rgba(23,18,20,0.18)]" />
                  <p className="px-1 text-[12px] font-bold text-ink">Dknott Photography</p>
                  <div className="mt-3 rounded-[14px] rounded-tl-[4px] bg-white p-3 shadow-sm">
                    <img
                      src={PHOTOS.whatsappCouple}
                      alt="Couple photograph shared with the event link"
                      className="aspect-[4/3] w-full rounded-[10px] object-cover"
                      loading="lazy" decoding="async"
                    />
                    <p className="mt-2.5 text-[13px] leading-relaxed text-ink">
                      Your reception photos are ready. Open your event link,
                      take one selfie, and get only the photos you are in.
                    </p>
                    <Link href="/event" className="mt-1.5 inline-flex min-h-[44px] items-center text-[13px] font-semibold text-wine underline-offset-2 hover:underline">
                      Open my event photos
                    </Link>
                    <p className="mt-1 text-right text-[11px] font-semibold text-success">
                      Delivered ✓✓
                    </p>
                  </div>
                </div>
              </div>
            </div>

            {/* Downloads */}
            <div className="grid items-center gap-10 py-[80px] lg:grid-cols-2 lg:gap-20">
              <div className="order-2 flex justify-center lg:order-1">
                <div className="card w-full max-w-[380px] overflow-hidden shadow-soft">
                  <img
                    src={PHOTOS.matchedPhoto}
                    alt="Matched wedding photo of a couple in red traditional attire"
                    className="aspect-[3/2] w-full object-cover"
                    loading="lazy" decoding="async"
                  />
                  <div className="p-6">
                    <div className="flex items-center justify-between gap-3">
                      <p className="truncate text-[13px] font-medium text-warmgrey">
                        One of your matched photos
                      </p>
                      <span className="inline-flex shrink-0 items-center gap-1 rounded-full bg-sage px-3 py-1 text-[11px] font-bold text-[#2E4A34]">
                        <IconCheck size={11} /> Match
                      </span>
                    </div>
                    <div className="mt-4 flex flex-col gap-2.5 sm:flex-row">
                      <Link href="/event" aria-label="Find my photos to download one" className="btn-primary flex-1 !min-h-[46px]">
                        <IconDownload size={15} /> Download
                      </Link>
                      <Link href="/event" aria-label="Find my photos to download them all" className="btn-secondary flex-1 !min-h-[46px]">Download all</Link>
                    </div>
                  </div>
                </div>
              </div>
              <div className="order-1 lg:order-2">
                <Eyebrow>Instant downloads</Eyebrow>
                <h2 className="mt-4 font-serif text-[38px] leading-[1.12] sm:text-[48px]">
                  Keep the photos, <em className="text-wine">not the folder.</em>
                </h2>
                <p className="mt-4 max-w-[480px] text-[16px] leading-relaxed text-warmgrey">
                  Guests download a single favourite or every matched photo
                  at once — no ZIP files, no sorting through thousands of
                  photos that are not theirs.
                </p>
                <CheckList
                  items={[
                    "Download one photo or all matches",
                    "Share straight from the results",
                    "Available until the event's retention ends",
                  ]}
                />
                <Link href="/event" className="link-arrow mt-7">
                  Find my photos <span aria-hidden="true">→</span>
                </Link>
              </div>
            </div>
          </div>
        </section>

        {/* ---------------- ADVANTAGES ---------------- */}
        <section className="px-5 py-[100px] sm:px-8">
          <div className="mx-auto max-w-site">
            <Eyebrow>Advantages</Eyebrow>
            <h2 className="mt-4 max-w-[620px] font-serif text-[40px] leading-[1.1] sm:text-[52px]">
              Private by design, <em className="text-wine">simple</em> for guests.
            </h2>
            <ul className="mt-12 grid gap-x-10 gap-y-5 sm:grid-cols-2 lg:grid-cols-3">
              {ADVANTAGES.map((a) => (
                <li key={a} className="flex items-start gap-3 text-[15px]">
                  <span
                    aria-hidden="true"
                    className="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-sage text-[11px] font-bold text-[#2E4A34]"
                  >
                    ✓
                  </span>
                  <span className="font-medium text-ink">{a}</span>
                </li>
              ))}
            </ul>
          </div>
        </section>

        {/* ---------------- COMPARISON ---------------- */}
        <section className="px-5 pb-[100px] sm:px-8">
          <div className="mx-auto max-w-site">
            <Eyebrow>Compare</Eyebrow>
            <h2 className="mt-4 max-w-[680px] font-serif text-[40px] leading-[1.1] sm:text-[52px]">
              Kinder than a <em className="text-wine">folder link.</em>
            </h2>
            <div className="card scrollbar-hide mt-12 overflow-x-auto">
              <table className="w-full min-w-[760px] text-left text-[15px]">
                <thead>
                  <tr className="border-b border-hairline text-[11px] font-bold uppercase tracking-[0.16em] text-warmgrey">
                    <th className="sticky left-0 bg-white px-6 py-4 font-bold"> </th>
                    <th className="px-6 py-4 font-bold">Drive / ZIP link</th>
                    <th className="px-6 py-4 font-bold">WhatsApp group dump</th>
                    <th className="bg-sage px-6 py-4 font-bold text-[#2E4A34]">
                      Dknott Events
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {COMPARISON.map(([label, drive, wa, events]) => (
                    <tr key={label} className="border-b border-hairline last:border-0">
                      <th className="sticky left-0 bg-white px-6 py-4 font-semibold text-ink">
                        {label}
                      </th>
                      <td className="px-6 py-4 text-warmgrey">{drive}</td>
                      <td className="px-6 py-4 text-warmgrey">{wa}</td>
                      <td className="bg-sage px-6 py-4 font-semibold text-ink">{events}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </section>

        {/* ---------------- HOW IT WORKS ---------------- */}
        <section id="how-it-works" className="scroll-mt-[196px] min-[380px]:scroll-mt-40 md:scroll-mt-24 px-5 pb-[100px] sm:px-8">
          <div className="mx-auto max-w-site">
            <Eyebrow>How it works</Eyebrow>
            <h2 className="mt-4 max-w-[680px] font-serif text-[40px] leading-[1.1] sm:text-[52px]">
              From QR to <em className="text-wine">only yours</em> in four steps.
            </h2>
            <div className="mt-14 grid gap-12 sm:grid-cols-2 lg:grid-cols-4">
              {STEPS.map((s) => (
                <div key={s.n}>
                  <p className="font-serif text-[56px] leading-none text-stone2">{s.n}</p>
                  <h3 className="mt-4 font-serif text-[24px] leading-snug">{s.title}</h3>
                  <p className="mt-2.5 text-[15px] leading-relaxed text-warmgrey">{s.copy}</p>
                  {s.n === "02" && (
                    <div className="mt-5 flex items-center gap-3">
                      <img
                        src="/sample-qr.svg"
                        alt="Sample event QR code"
                        className="h-16 w-16 shrink-0 rounded-[12px] bg-white p-1 ring-1 ring-hairline"
                        loading="lazy" decoding="async"
                      />
                      <p className="inline-flex items-start gap-1.5 text-[13px] leading-relaxed text-warmgrey">
                        <span className="mt-0.5 shrink-0 text-wine">
                          <IconQr size={14} />
                        </span>
                        Sample event QR — the real one is printed for your venue.
                      </p>
                    </div>
                  )}
                </div>
              ))}
            </div>
            <p className="mt-12 flex max-w-[760px] items-start gap-2.5 rounded-[16px] bg-blush px-5 py-4 text-[14px] font-medium leading-relaxed text-ink">
              <span className="mt-0.5 shrink-0 text-wine">
                <IconLock size={16} />
              </span>
              Privacy, plainly: your selfie is matched in memory and never
              stored; only confident face matches are shown; and each
              event's photos and face data are deleted when its retention
              period ends (60 days by default) or the photographer deletes
              the event.
            </p>
          </div>
        </section>

        {/* ---------------- FAQ ---------------- */}
        <section id="faq" className="scroll-mt-[196px] min-[380px]:scroll-mt-40 md:scroll-mt-24 px-5 pb-[110px] sm:px-8">
          <div className="mx-auto max-w-[820px]">
            <Eyebrow>Questions</Eyebrow>
            <h2 className="mt-4 font-serif text-[40px] leading-[1.1] sm:text-[52px]">
              Asked at every <em className="text-wine">celebration.</em>
            </h2>
            <div className="mt-10">
              {FAQS.map((f, i) => {
                const open = openFaq === i;
                return (
                  <div key={f.q} className="border-b border-hairline first:border-t">
                    <button
                      type="button"
                      id={`events-faq-button-${i}`}
                      aria-expanded={open}
                      aria-controls={`events-faq-panel-${i}`}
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
                        id={`events-faq-panel-${i}`}
                        role="region"
                        aria-labelledby={`events-faq-button-${i}`}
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
            <Eyebrow center>Dknott Events</Eyebrow>
            <h2 className="mt-5 font-serif text-[44px] leading-[1.08] sm:text-[64px]">
              Your photos are waiting. <em className="text-wine">Go find them.</em>
            </h2>
            <p className="mx-auto mt-5 max-w-[560px] text-[16px] leading-relaxed text-warmgrey">
              Got an event QR or code from your photographer? Open it, take
              one selfie, and see only your photos.
            </p>
            <div className="mt-9 flex flex-wrap items-center justify-center gap-3.5">
              <Link href="/event" className="btn-primary">
                Find my photos
              </Link>
              <Link href="/events-login" className="btn-secondary">
                Photographer login
              </Link>
            </div>
            <p className="mt-6 text-[13px] font-medium text-warmgrey">
              No app to install · No signup · Selfie never stored
            </p>
          </div>
        </section>

        {/* ---------------- FOOTER ---------------- */}
        <footer className="border-t border-hairline px-5 pb-10 pt-16 sm:px-8">
          <div className="mx-auto max-w-site">
            <div className="grid gap-12 md:grid-cols-[1.4fr_1fr_1fr_1fr_1fr]">
              <div>
                <BrandingLogo
                  
                  alt="Dknott Photography"
                  className="h-16 w-16 rounded-full border border-hairline object-cover"
                />
                <p className="mt-4 max-w-[300px] text-[14px] leading-relaxed text-warmgrey">
                  Dknott Events by Dknott Photography: every guest finds
                  only their photos. Your selfie is never stored.
                </p>
              </div>
              {[
                {
                  head: "Guests",
                  links: [
                    ["/event", "Find my photos"],
                    ["/events#how-it-works", "How it works"],
                    ["/events#faq", "FAQ"],
                  ],
                },
                {
                  head: "Photographer",
                  links: [
                    ["/events-login", "Photographer login"],
                    ["/events-admin", "Events studio"],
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
                    ["/privacy?from=events", "Privacy Policy"],
                    ["/terms?from=events", "Terms of Service"],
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
              <p>© {new Date().getFullYear()} Dknott Photography · Dknott Events</p>
              <p>Only your photos. Your selfie is never stored.</p>
            </div>
          </div>
        </footer>
      </div>
    </>
  );
}
