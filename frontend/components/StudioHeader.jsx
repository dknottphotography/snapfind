import Link from "next/link";
import InstallApp from "./InstallApp";
import BrandingLogo from "./BrandingLogo";

// Clean studio header for logged-in admin pages (/admin,
// /events-admin). No public navbar links, no product toggle —
// just Dknott logo, studio name and this product's own Logout.
export default function StudioHeader({ studioName, homeHref, onLogout, dark=false }) {
  return (
    <header className={`fixed inset-x-0 top-0 z-40 border-b backdrop-blur-md ${dark?"border-[var(--admin-line)] bg-[var(--admin-bg)]":"border-hairline bg-[rgba(250,247,242,0.94)]"}`}>
      <div className="mx-auto flex h-[56px] w-full max-w-[1920px] items-center gap-3 px-3 sm:px-5">
        <Link href={homeHref} className="flex min-h-[44px] min-w-0 items-center gap-2.5" aria-label={`${studioName} — home`}>
          <BrandingLogo  alt="" className="h-9 w-9 shrink-0 rounded-full border border-[rgba(250,247,242,0.18)] object-cover" />
          <span className="min-w-0 leading-none">
            <span className="block truncate text-[15px] font-bold leading-[1.05] sm:text-[16px]">{studioName}</span>
            <span className="mt-0.5 block text-[8px] font-bold uppercase tracking-[0.16em] opacity-60 sm:text-[9px]">
              by Dknott Photography
            </span>
          </span>
        </Link>
        <div className="ml-auto flex shrink-0 items-center gap-2">
          <InstallApp variant="header" dark={dark} />
          <button
            type="button"
            onClick={onLogout}
            className={`inline-flex min-h-[44px] shrink-0 items-center rounded-[8px] border px-3 py-2 text-sm font-semibold transition ${dark?"border-[var(--admin-line)] bg-[var(--admin-surface)] text-[var(--admin-text)] hover:bg-[var(--admin-hover)]":"border-hairline bg-white text-ink hover:border-[#CFC2B2]"}`}
          >
            Logout
          </button>
        </div>
      </div>
    </header>
  );
}
