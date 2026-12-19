import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/router";
import { getUser, clearAuth } from "../lib/api";

// Fixed translucent ivory nav with a hairline bottom border; page
// content scrolls beneath it. Wordmark in Instrument Serif wine.
const LINKS = [
  { href: "/#solutions", label: "Solutions" },
  { href: "/#how-it-works", label: "How it works" },
  { href: "/#gallery-themes", label: "Gallery themes" },
  { href: "/#faq", label: "FAQ" },
];

export default function Navbar() {
  const router = useRouter();
  const [user, setUser] = useState(null);
  const [menuOpen, setMenuOpen] = useState(false);

  useEffect(() => {
    setUser(getUser());
  }, []);

  useEffect(() => {
    setMenuOpen(false);
  }, [router.asPath]);

  const handleLogout = () => {
    clearAuth();
    setUser(null);
    router.push("/");
  };

  // Admins don't use the couple's gallery, so their pill goes to the studio.
  const isAdmin = user?.role === "admin";

  return (
    <>
      <nav className="fixed inset-x-0 top-0 z-40 border-b border-hairline bg-[rgba(250,247,242,0.88)] backdrop-blur-md">
        <div className="mx-auto flex h-[68px] max-w-site items-center justify-between gap-4 px-5 sm:px-8">
          <Link href="/" className="flex min-w-0 items-baseline gap-2.5">
            <img src="/dknott-logo.svg" alt="DKNOTT Photography" className="h-12 w-auto shrink-0 object-contain" />
          </Link>

          <div className="hidden items-center gap-8 whitespace-nowrap text-[15px] font-medium text-ink lg:flex">
            {LINKS.map((l) => (
              <Link key={l.href} href={l.href} className="transition hover:text-wine">
                {l.label}
              </Link>
            ))}
          </div>

          <div className="flex shrink-0 items-center gap-3 sm:gap-5">
            {user ? (
              <>
                <span className="hidden max-w-[140px] truncate text-sm text-warmgrey sm:block">
                  {user.name}
                </span>
                <button
                  onClick={handleLogout}
                  className="btn-secondary hidden !min-h-[44px] !px-5 !py-2 text-sm sm:inline-flex"
                >
                  Logout
                </button>
              </>
            ) : (
              <Link
                href="/login"
                className="hidden text-[15px] font-medium text-ink transition hover:text-wine sm:block"
              >
                Photographer login
              </Link>
            )}
            {isAdmin ? (
              <Link href="/admin" className="btn-primary whitespace-nowrap !min-h-[44px] !px-4 !py-2.5 text-[13px] sm:!px-6 sm:text-sm">
                <span className="hidden sm:inline">Photographer&nbsp;</span>Studio
              </Link>
            ) : (
              <Link href="/couple-gallery" className="btn-primary whitespace-nowrap !min-h-[44px] !px-4 !py-2.5 text-[13px] sm:!px-6 sm:text-sm">
                Open my gallery
              </Link>
            )}
            <button
              type="button"
              aria-label={menuOpen ? "Close menu" : "Open menu"}
              aria-expanded={menuOpen}
              onClick={() => setMenuOpen((v) => !v)}
              className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full border border-hairline bg-white text-ink lg:hidden"
            >
              <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" aria-hidden="true">
                {menuOpen ? (
                  <path d="M6 6l12 12M18 6L6 18" />
                ) : (
                  <path d="M4 7h16M4 12h16M4 17h16" />
                )}
              </svg>
            </button>
          </div>
        </div>
      </nav>

      {/* Mobile full-screen ivory menu */}
      {menuOpen && (
        <div className="fixed inset-0 z-30 flex flex-col bg-ivory px-6 pb-10 pt-24 lg:hidden">
          <div className="flex flex-col items-center gap-2 text-center">
            {LINKS.map((l) => (
              <Link
                key={l.href}
                href={l.href}
                className="flex min-h-[56px] items-center font-serif text-4xl text-ink"
              >
                {l.label}
              </Link>
            ))}
          </div>
          <div className="mt-auto flex flex-col gap-3">
            {!user ? (
              <Link href="/login" className="btn-secondary w-full">
                Photographer login
              </Link>
            ) : (
              <button type="button" onClick={handleLogout} className="btn-secondary w-full">
                Logout
              </button>
            )}
            {isAdmin ? (
              <Link href="/admin" className="btn-primary w-full">
                Photographer studio
              </Link>
            ) : (
              <Link href="/couple-gallery" className="btn-primary w-full">
                Open my gallery
              </Link>
            )}
          </div>
        </div>
      )}
    </>
  );
}
