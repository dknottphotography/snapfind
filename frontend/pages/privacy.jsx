import Head from "next/head";
import Link from "next/link";
import Navbar from "../components/Navbar";

const SECTIONS = [
  {
    title: "What Moments is",
    body: "Moments is a private photo and video gallery service by Dknott Photography. A photographer creates a gallery for a couple, uploads their photos and videos, protects the gallery with a 4-digit PIN, and shares a private link or QR code with the couple.",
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
    body: "Galleries are usually shared by sending the private link and PIN through WhatsApp. That message is sent by the photographer from their own WhatsApp; Moments does not read your WhatsApp chats or contacts. Anyone who has both the link and the PIN can open the gallery, so treat the PIN like a house key.",
  },
  {
    title: "Downloads and favourites",
    body: "The couple can download photos in Original or Optimized quality from inside the gallery. Favourites marked in the gallery are stored only on that device's browser, not on our servers. The gallery colour theme chosen on the Moments website is also remembered only on that device.",
  },
  {
    title: "Accounts",
    body: "Photographer accounts store the name, email and phone number given at signup, used only to sign in and manage galleries. Couples do not need an account to open their gallery. Account passwords are stored hashed, and gallery PINs are stored hashed — we cannot see or recover your PIN; your photographer can set a new one.",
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

export default function PrivacyPage() {
  return (
    <>
      <Head>
        <title>Dknottai — Privacy Policy</title>
        <meta
          name="description"
          content="How Moments by Dknott Photography handles PIN-private galleries, photos, WhatsApp sharing and downloads."
        />
      </Head>
      <div className="min-h-screen bg-ivory text-ink">
        <Navbar product="moments" />
        <main className="mx-auto max-w-[820px] px-5 pb-24 pt-44 sm:px-8 lg:pt-36">
          <p className="eyebrow">Legal</p>
          <h1 className="mt-4 font-serif text-[44px] leading-[1.08] sm:text-[56px]">
            Privacy <em className="text-wine">Policy</em>
          </h1>
          <p className="mt-4 text-[16px] leading-relaxed text-warmgrey">
            Moments private galleries and Dknott Events, by Dknott Photography.
            Last updated 20 December 2026.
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
            <Link href="/terms" className="btn-secondary">Terms of Service</Link>
            <Link href="/" className="btn-primary">Back to Moments</Link>
          </div>
        </main>
      </div>
    </>
  );
}
