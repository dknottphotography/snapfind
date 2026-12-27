import { useEffect } from "react";
import Head from "next/head";
import { useRouter } from "next/router";
import "../styles/globals.css";
import ErrorBoundary from "../components/ErrorBoundary";
import { installGlobalErrorReporting } from "../lib/errorReporting";

// Guest pages (couple gallery / event selfie): no service worker
// registration and no install manifest — guests must not be offered
// the photographer app, and guest devices should not keep our SW.
const GUEST_ROUTES = new Set(["/couple-gallery", "/event"]);

export default function App({ Component, pageProps }) {
  const router = useRouter();
  const isGuestRoute = GUEST_ROUTES.has(router.pathname);
  // PWA install support (Davood's Mac Dock app). The service worker
  // caches only the offline page, manifest and app icons — never API,
  // auth, gallery or photo responses (see public/sw.js).
  useEffect(() => {
    installGlobalErrorReporting();
  }, []);

  useEffect(() => {
    if (isGuestRoute) return;
    if (!("serviceWorker" in navigator)) return;
    const register = () => {
      navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(() => {
        /* install support is progressive enhancement — site works without it */
      });
    };
    if (document.readyState === "complete") register();
    else {
      window.addEventListener("load", register, { once: true });
      return () => window.removeEventListener("load", register);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isGuestRoute]);

  return (
    <>
      <Head>
        <title>Dknott</title>
        <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover" />
        <link rel="icon" type="image/svg+xml" href="/favicon.svg?v=2" />
        {!isGuestRoute && (
          <link rel="manifest" href="/manifest.webmanifest" />
        )}
        <link rel="apple-touch-icon" href="/apple-touch-icon.png" />
        <meta name="theme-color" content="#FAF7F2" />
        <meta name="mobile-web-app-capable" content="yes" />
        <meta name="apple-mobile-web-app-capable" content="yes" />
        <meta name="apple-mobile-web-app-status-bar-style" content="default" />
        <meta name="apple-mobile-web-app-title" content="Dknott" />
        <meta name="application-name" content="Dknott" />
        <link rel="preconnect" href="https://fonts.googleapis.com" />
        <link
          rel="preconnect"
          href="https://fonts.gstatic.com"
          crossOrigin="anonymous"
        />
        <link
          href="https://fonts.googleapis.com/css2?family=Instrument+Serif:ital@0;1&family=Manrope:wght@400;500;600;700;800&display=swap"
          rel="stylesheet"
        />
      </Head>
      <ErrorBoundary key={router.pathname}>
        <Component {...pageProps} />
      </ErrorBoundary>
    </>
  );
}
