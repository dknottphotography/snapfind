import Link from "next/link";
import InstallApp from "./InstallApp";
import BrandingLogo from "./BrandingLogo";

// Clean studio header for logged-in admin pages (/admin,
// /events-admin). No public navbar links, no product toggle —
// just Dknott logo, studio name and this product's own Logout.
export default function StudioHeader({ studioName, homeHref, onLogout }) {
  return (
    <header className="fixed inset-x-0 top-0 z-40 border-b border-hairline bg-[rgba(250,247,242,0.94)] backdrop-blur-md">
      <div className="mx-auto flex h-[68px] w-full max-w-[1600px] items-center gap-3 px-4 sm:px-8">
        <Link href={homeHref} className="flex min-h-[44px] min-w-0 items-center gap-2.5" aria-label={`${studioName} — home`}>
          <BrandingLogo  alt="" className="h-10 w-10 shrink-0 rounded-full border border-hairline object-cover" />
          <span className="min-w-0 leading-none">
            <span className="block truncate font-serif text-[17px] leading-[1.05] text-ink sm:text-[20px]">{studioName}</span>
            <span className="mt-0.5 block text-[8px] font-bold uppercase tracking-[0.16em] text-warmgrey sm:text-[9px]">
              by Dknott Photography
            </span>
          </span>
        </Link>
        <div className="ml-auto flex shrink-0 items-center gap-2">
          <InstallApp variant="header" />
          <button
            type="button"
            onClick={onLogout}
            className="inline-flex min-h-[44px] shrink-0 items-center rounded-full border border-hairline bg-white px-4 py-2 text-sm font-semibold text-ink transition hover:border-[#CFC2B2]"
          >
            Logout
          </button>
        </div>
      </div>
    </header>
  );
}
