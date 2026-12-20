import Head from "next/head";
import Link from "next/link";
import Navbar from "../components/Navbar";

const SECTIONS = [
  {
    title: "The service",
    body: "Moments, by Dknott Photography, lets a photographer create a private gallery for a couple, organise photos and videos into ceremony folders, protect the gallery with a 4-digit PIN, and share it by private link, QR code or WhatsApp. The couple opens the gallery with the PIN — no account or app is needed.",
  },
  {
    title: "Dknott Events",
    body: "Dknott Events lets a photographer create an event, upload its photos, and share a guest QR code or join link. Guests take one selfie to find only the photos they appear in; the selfie is used for that search only and is never stored. Event photos and face-matching data are deleted when the photographer deletes the event or its retention period ends (60 days by default), after which guests can no longer search. Guests may download their matched photos for personal use; downloads are watermarked copies, not clean originals.",
  },
  {
    title: "Acceptable use",
    body: "Use Moments only for galleries you have the right to share. Do not upload content that is unlawful, that infringes someone else's rights, or that you do not have permission to distribute. Do not try to open a gallery that is not yours, guess another couple's PIN, or interfere with the service. Accounts that misuse the service may be disabled by the studio.",
  },
  {
    title: "PINs and sharing",
    body: "The photographer sets the gallery PIN and is responsible for sharing the link and PIN only with the couple. Anyone holding both the link and the PIN can view and download the gallery. If a PIN is shared too widely, the photographer can change it — changing the PIN signs the couple out immediately.",
  },
  {
    title: "Downloads",
    body: "Couples may download their photos in Original or Optimized quality for personal use — printing, framing and sharing with family. Downloads carry the studio logo watermark as set by the photographer. Commercial use of the photographs requires the photographer's written permission.",
  },
  {
    title: "Gallery availability",
    body: "Galleries are kept in private cloud storage and are intended to stay available as long as the photographer keeps them. We work to keep the service running, but availability can be interrupted by maintenance or events outside our control, and a gallery can be removed by its photographer at any time. Please download and keep your own copy of photos that matter to you.",
  },
  {
    title: "Ownership",
    body: "Photographs and videos remain the property of the photographer and the couple, as agreed between them. Moments and Dknott Photography claim no ownership of gallery content.",
  },
  {
    title: "Changes",
    body: "These terms may be updated as the service grows. The version published on this page is the one that applies. Continuing to use Moments after an update means you accept the updated terms.",
  },
  {
    title: "Contact",
    body: "Questions about these terms or your gallery: contact Dknott Photography on Instagram (@dknottphotography) or YouTube (@dknottphotography), or ask the photographer who shared your gallery.",
  },
];

export default function TermsPage() {
  return (
    <>
      <Head>
        <title>Dknottai — Terms of Service</title>
        <meta
          name="description"
          content="Terms for Moments private galleries by Dknott Photography: PIN sharing, downloads, gallery availability and acceptable use."
        />
      </Head>
      <div className="min-h-screen bg-ivory text-ink">
        <Navbar product="moments" />
        <main className="mx-auto max-w-[820px] px-5 pb-24 pt-44 sm:px-8 lg:pt-36">
          <p className="eyebrow">Legal</p>
          <h1 className="mt-4 font-serif text-[44px] leading-[1.08] sm:text-[56px]">
            Terms of <em className="text-wine">Service</em>
          </h1>
          <p className="mt-4 text-[16px] leading-relaxed text-warmgrey">
            Moments private galleries, by Dknott Photography. Last updated
            19 December 2026.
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
            <Link href="/privacy" className="btn-secondary">Privacy Policy</Link>
            <Link href="/" className="btn-primary">Back to Moments</Link>
          </div>
        </main>
      </div>
    </>
  );
}
