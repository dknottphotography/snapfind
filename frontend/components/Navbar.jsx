import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/router";
import { getUser, clearAuth } from "../lib/api";
import ProductToggle from "./ProductToggle";

// Fixed translucent ivory nav with a hairline bottom border; page
// content scrolls beneath it. One header, two separate products:
//   product="moments" -> Dknottai by Dknott Photography, CTA
//     "Open my gallery", photographer login at /login, studio /admin.
//   product="events"  -> Dknott Events by Dknott Photography, CTA
//     "Find my photos", photographer login at /events-login,
//     studio /events-admin.
// The Moments|Events pill toggle switches products on the same
// domain. Sessions are per product: the user shown (and the logout)
// here is only this product's session. On mobile the header wraps to
// two rows — brand + login + menu, then toggle + CTA — so the toggle
// stays visible and everything fits a 390px screen.
const PRODUCT = {
  moments: {
    brand: "Dknottai",
    home: "/",
    login: "/login",
    signup: "/signup",
    studio: "/admin",
    studioLabel: "Photographer studio",
    cta: "Open my gallery",
    ctaHref: "/couple-gallery",
    links: [
      { href: "/#solutions", label: "Solutions" },
      { href: "/#how-it-works", label: "How it works" },
      { href: "/#gallery-themes", label: "Gallery themes" },
      { href: "/#faq", label: "FAQ" },
    ],
  },
  events: {
    brand: "Dknott Events",
    home: "/events",
    login: "/events-login",
    signup: "/events-signup",
    studio: "/events-admin",
    studioLabel: "Events studio",
    cta: "Find my photos",
    ctaHref: "/event",
    links: [
      { href: "/events#solutions", label: "Solutions" },
      { href: "/events#how-it-works", label: "How it works" },
      { href: "/events#faq", label: "FAQ" },
    ],
  },
};

export default function Navbar({ product = "moments" }) {
  const cfg = PRODUCT[product] || PRODUCT.moments;
  const router = useRouter();
  const [user, setUser] = useState(null);
  const [menuOpen, setMenuOpen] = useState(false);

  useEffect(() => {
    setUser(getUser(product));
  }, [product]);

  useEffect(() => {
    setMenuOpen(false);
  }, [router.asPath]);

  const handleLogout = () => {
    // Only this product's session ends; the other product stays
    // signed in on this browser.
    clearAuth(product);
    setUser(null);
    setMenuOpen(false);
    router.push(cfg.home);
  };

  const isAdmin = user?.role === "admin";

  return (
    <>
      <nav className="fixed inset-x-0 top-0 z-40 border-b border-hairline bg-[rgba(250,247,242,0.92)] backdrop-blur-md">
        <div className="mx-auto flex w-full max-w-[1600px] flex-wrap items-center gap-x-3 gap-y-2.5 px-4 py-3 sm:px-6 lg:h-[76px] lg:flex-nowrap lg:gap-x-4 lg:px-6 lg:py-0 2xl:gap-x-5 2xl:px-8">
          {/* brand: logo + product name, by Dknott Photography */}
          <Link
            href={cfg.home}
            className="order-1 flex shrink-0 items-center gap-2.5"
            aria-label={`${cfg.brand} by Dknott Photography — home`}
          >
            <img
              src="/dknott-logo-round.svg"
              alt=""
              className="h-11 w-11 shrink-0 rounded-full border border-hairline object-cover lg:h-12 lg:w-12"
            />
            <span className="shrink-0 leading-none">
              <span className="block whitespace-nowrap font-serif text-[21px] leading-[1.05] text-ink lg:text-[23px]">
                {cfg.brand}
              </span>
              <span className="mt-0.5 block whitespace-nowrap text-[9px] font-bold uppercase tracking-[0.16em] text-warmgrey lg:text-[10px]">
                by Dknott Photography
              </span>
            </span>
          </Link>

          {/* login / studio + menu (first row on mobile) */}
          <div className="order-2 ml-auto flex shrink-0 items-center gap-2 lg:order-5 lg:ml-0 lg:gap-4">
            {user ? (
              <>
                <span className="hidden max-w-[120px] truncate text-sm text-warmgrey 2xl:block">
                  {user.name}
                </span>
                {isAdmin && (
                  <Link
                    href={cfg.studio}
                    className="inline-flex min-h-[44px] items-center whitespace-nowrap text-[15px] font-semibold text-wine transition hover:text-wine-deep"
                  >
                    <span className="2xl:hidden">Studio</span>
                    <span className="hidden 2xl:inline">{cfg.studioLabel}</span>
                  </Link>
                )}
                <button
                  type="button"
                  onClick={handleLogout}
                  className="hidden min-h-[44px] items-center text-[15px] font-medium text-ink transition hover:text-wine xl:inline-flex"
                >
                  Logout
                </button>
              </>
            ) : (
              <Link
                href={cfg.login}
                className="inline-flex min-h-[44px] items-center whitespace-nowrap text-[15px] font-medium text-ink transition hover:text-wine"
              >
                <span className="lg:hidden">Log in</span>
                <span className="hidden lg:inline">Photographer login</span>
              </Link>
            )}
            <button
              type="button"
              aria-label={menuOpen ? "Close menu" : "Open menu"}
              aria-expanded={menuOpen}
              onClick={() => setMenuOpen((v) => !v)}
              className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full border border-hairline bg-white text-ink 2xl:hidden"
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

          {/* product toggle (second row on mobile, centre on desktop) */}
          <ProductToggle product={product} className="order-3 shrink-0 lg:order-2 lg:mx-auto" />

          {/* section links, wide screens only */}
          <div className="order-4 hidden shrink-0 items-center gap-6 whitespace-nowrap text-[15px] font-medium text-ink 2xl:flex">
            {cfg.links.map((l) => (
              <Link key={l.href} href={l.href} className="transition hover:text-wine">
                {l.label}
              </Link>
            ))}
          </div>

          {/* product CTA */}
          <Link
            href={cfg.ctaHref}
            className="btn-primary order-4 ml-auto whitespace-nowrap !min-h-[44px] !px-4 !py-2.5 text-[13px] sm:!px-6 sm:text-sm lg:order-6 lg:ml-0"
          >
            {cfg.cta}
          </Link>
        </div>
      </nav>

      {/* Mobile / tablet full-screen ivory menu (header stays on top,
          so the product toggle remains visible and usable). */}
      {menuOpen && (
        <div className="fixed inset-0 z-30 flex flex-col overflow-y-auto bg-ivory px-6 pb-8 pt-[152px] lg:pt-24 2xl:hidden">
          {/* Centred 420px column so menu buttons stay a sane size on
              tablet/desktop instead of stretching the full screen.
              Compact: buttons sit directly below the links — no
              mt-auto pinning them to the bottom of the screen. */}
          <div className="mx-auto flex w-full max-w-[420px] flex-col">
            <div className="flex flex-col items-center gap-0.5 text-center">
              {cfg.links.map((l) => (
                <Link
                  key={l.href}
                  href={l.href}
                  className="flex min-h-[48px] items-center justify-center px-4 font-serif text-3xl leading-tight text-ink transition hover:text-wine sm:min-h-[52px] sm:text-4xl"
                >
                  {l.label}
                </Link>
              ))}
            </div>
            <div className="mt-8 flex flex-col gap-3">
              {!user ? (
                <>
                  <Link
                    href={cfg.login}
                    className="btn-secondary h-[52px] w-full !min-h-[52px] !py-0 text-[15px]"
                  >
                    Photographer login
                  </Link>
                  <Link
                    href={cfg.signup}
                    className="btn-secondary h-[52px] w-full !min-h-[52px] !py-0 text-[15px]"
                  >
                    Create account
                  </Link>
                </>
              ) : (
                <>
                  {isAdmin && (
                    <Link
                      href={cfg.studio}
                      className="btn-secondary h-[52px] w-full !min-h-[52px] !py-0 text-[15px]"
                    >
                      {cfg.studioLabel}
                    </Link>
                  )}
                  <button
                    type="button"
                    onClick={handleLogout}
                    className="btn-secondary h-[52px] w-full !min-h-[52px] !py-0 text-[15px]"
                  >
                    Logout
                  </button>
                </>
              )}
              <Link
                href={cfg.ctaHref}
                className="btn-primary h-[52px] w-full !min-h-[52px] !py-0 text-[15px]"
              >
                {cfg.cta}
              </Link>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
