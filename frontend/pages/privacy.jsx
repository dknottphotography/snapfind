import Head from "next/head";
import Link from "next/link";
import { useRouter } from "next/router";
import Navbar from "../components/Navbar";
import BrandingLogo from "../components/BrandingLogo";

const SECTIONS = [
  {
    title: "What Dknott is",
    body: "Dknott is a private photo and video gallery service by Dknott Photography. A photographer creates a gallery for a couple, uploads their photos and videos, protects the gallery with a 4-digit PIN, and shares a private link or QR code with the couple.",
  },
  {
    title: "PIN-private galleries",
    body: "Every gallery is protected by a 4-digit PIN chosen by the photographer. Before the correct PIN is entered, only the gallery cover and the couple's name are shown — no photos, videos, counts or thumbnails. Changing the PIN signs the couple out immediately, so an old PIN stops working straight away. Please keep your PIN private and share it only with people you trust.",
  },
  {
    title: "Your photos stay yours",
    body: "Photos and videos in a gallery belong to the photographer and the couple. Dknott Photography does not sell gallery photos, use them for advertising, or share them with third parties. Photos are delivered with the studio's logo watermark as set by the photographer.",
  },
  {
    title: "Dknott Events and guest selfies",
    body: "Dknott Events lets event guests find only the photos they appear in: the guest scans the event QR code and takes one selfie, which is matched against the event photos at a strict similarity threshold. The selfie is held in memory for that one search only — it is never stored, logged or used for anything else, and guests need no account. Face-matching data for an event is deleted when the photographer deletes the event or its retention period ends (60 days by default), together with the event photos. Guests are shown only watermarked copies of photos they appear in, never the full album or anyone else's photos.",
  },
  {
    title: "Sharing on WhatsApp",
    body: "Galleries are usually shared by sending the private link and PIN through WhatsApp. That message is sent by the photographer from their own WhatsApp; Dknott does not read your WhatsApp chats or contacts. Anyone who has both the link and the PIN can open the gallery, so treat the PIN like a house key.",
  },
  {
    title: "Downloads and favourites",
    body: "The couple can download photos in Original or Optimized quality from inside the gallery. Favourites marked in the gallery are stored only on that device's browser, not on our servers. The gallery colour theme chosen on the Dknott website is also remembered only on that device.",
  },
  {
    title: "Accounts",
    body: "Photographer accounts store the name, email and phone number given at signup, used only to sign in and manage galleries. Couples do not need an account to open their gallery. Account passwords are stored hashed and cannot be read back. Gallery PINs are stored encrypted, so the photographer who set a gallery\u2019s PIN can view it in their studio to reshare it with the couple; PINs are never shown to couples, guests or the public, and your photographer can change the PIN at any time.",
  },
  {
    title: "Storage",
    body: "Gallery photos and videos are kept in private cloud storage so the gallery stays available as long as the photographer keeps it. When a gallery is deleted by the photographer, its link and QR code stop working.",
  },
  {
    title: "Contact",
    body: "Questions about privacy or your gallery: contact Dknott Photography on Instagram (@dknottphotography) or YouTube (@dknottphotography), or ask the photographer who shared your gallery.",
  },
];


// Legal pages are shared by both products: ?from=events (set by the
// Events pages and Events login) keeps the Events nav, back link and
// footer instead of always showing the Moments chrome.
function LegalFooter({ product }) {
  const events = product === "events";
  const links = [
    [events ? "/events" : "/", events ? "Dknott Events home" : "Dknott home"],
    [events ? "/events-login" : "/login", "Photographer login"],
    [events ? "/" : "/events", events ? "Dknott galleries" : "Dknott Events"],
    [events ? "/privacy?from=events" : "/privacy", "Privacy Policy"],
    [events ? "/terms?from=events" : "/terms", "Terms of Service"],
    ["https://www.instagram.com/dknottphotography", "Instagram"],
    ["https://www.dknottphotography.in", "dknottphotography.in"],
  ];
  return (
    <footer className="border-t border-hairline px-5 pb-10 pt-10 sm:px-8">
      <div className="mx-auto flex max-w-[820px] flex-col gap-4">
        <p className="flex items-center gap-2.5">
          <BrandingLogo  alt="" className="h-10 w-10 rounded-full border border-hairline object-cover" />
          <span className="font-serif text-[19px] text-ink">
            {events ? "Dknott Events" : "Dknott"}{" "}
            <span className="text-[13px] font-sans font-medium text-warmgrey">by Dknott Photography</span>
          </span>
        </p>
        <nav aria-label="Legal and product links" className="flex flex-wrap gap-x-5">
          {links.map(([href, label]) =>
            href.startsWith("http") ? (
              <a key={label} href={href} target="_blank" rel="noreferrer" className="inline-flex min-h-[44px] items-center text-[14px] font-medium text-ink transition hover:text-wine">
                {label}
              </a>
            ) : (
              <Link key={label} href={href} className="inline-flex min-h-[44px] items-center text-[14px] font-medium text-ink transition hover:text-wine">
                {label}
              </Link>
            )
          )}
        </nav>
        <p className="text-[13px] text-warmgrey">
          © {new Date().getFullYear()} Dknott Photography ·{" "}
          {events ? "Only your photos. Your selfie is never stored." : "Private galleries. Your photos stay yours."}
        </p>
      </div>
    </footer>
  );
}

export default function PrivacyPage() {
  const router = useRouter();
  const product = router.query.from === "events" ? "events" : "moments";
  return (
    <>
      <Head>
        <title>Dknott</title>
        <meta
          name="description"
          content="How Dknott by Dknott Photography handles PIN-private galleries, photos, WhatsApp sharing and downloads."
        />
      </Head>
      <div className="min-h-screen bg-ivory text-ink">
        <Navbar product={product} />
        <main className="mx-auto max-w-[820px] px-5 pb-24 pt-56 min-[380px]:pt-44 sm:px-8 md:pt-32">
          <p className="eyebrow">Legal</p>
          <h1 className="mt-4 font-serif text-[44px] leading-[1.08] sm:text-[56px]">
            Privacy <em className="text-wine">Policy</em>
          </h1>
          <p className="mt-4 text-[16px] leading-relaxed text-warmgrey">
            Dknott private galleries and Dknott Events, by Dknott Photography.
            Last updated 24 December 2026.
          </p>
          <div className="mt-12 space-y-10">
            {SECTIONS.map((s) => (
              <section key={s.title}>
                <h2 className="font-serif text-[28px] leading-tight">{s.title}</h2>
                <p className="mt-2.5 text-[16px] leading-relaxed text-warmgrey">{s.body}</p>
              </section>
            ))}
          </div>
          <div className="mt-16 flex flex-wrap gap-3.5 border-t border-hairline pt-10">
            <Link href={product === "events" ? "/terms?from=events" : "/terms"} className="btn-secondary">Terms of Service</Link>
            <Link href={product === "events" ? "/events" : "/"} className="btn-primary">
              {product === "events" ? "Back to Dknott Events" : "Back to Dknott"}
            </Link>
          </div>
        </main>
        <LegalFooter product={product} />
      </div>
    </>
  );
}
