import { useEffect, useState } from "react";
import Head from "next/head";
import Link from "next/link";
import { useRouter } from "next/router";
import StudioHeader from "../components/StudioHeader";
import { useAdminTheme, AdminThemeToggle } from "../components/AdminTheme";
import AdminEvents from "../components/AdminEvents";
import { getToken, clearAuth, fetchMe } from "../lib/api";

// Dknott Events studio — its own admin page, separate from the
// Moments gallery studio at /admin. Guarded by the Events session
// only: a Moments login does not open this page, and logging out
// here leaves any Moments session untouched. Demo preview with
// ?demo=1 shows sample events with no login (nothing is sent).
const serif = { fontFamily: "'Instrument Serif', Georgia, 'Times New Roman', serif" };

export default function EventsAdminPage() {
  const router = useRouter();
  const [adminTheme, setAdminTheme] = useAdminTheme();
  const [me, setMe] = useState(null);
  const [authChecked, setAuthChecked] = useState(false);
  const [notAdmin, setNotAdmin] = useState(false);
  const [demoAdmin, setDemoAdmin] = useState(false);

  useEffect(() => {
    if (!router.isReady) return;
    if (router.query.demo === "1") {
      setDemoAdmin(true);
      setMe({ name: "Dknott", email: "demo preview", role: "admin", product: "events" });
      setAuthChecked(true);
      return;
    }
    const t = getToken("events");
    if (!t) {
      router.replace("/events-login");
      return;
    }
    fetchMe("events")
      .then((data) => {
        const user = data.user;
        if (user.product && user.product !== "events") {
          // A Moments account's session is not an Events session.
          clearAuth("events");
          router.replace("/events-login");
          return;
        }
        if (user.role !== "admin") {
          setNotAdmin(true);
        } else {
          setMe(user);
        }
        setAuthChecked(true);
      })
      .catch(() => {
        clearAuth("events");
        router.replace("/events-login");
      });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [router.isReady]);

  const handleLogout = () => {
    clearAuth("events");
    router.push("/events");
  };

  if (!authChecked) {
    return (
      <div className="flex min-h-screen items-center justify-center reference-admin text-[var(--admin-muted)]">
        Loading…
      </div>
    );
  }

  if (notAdmin) {
    return (
      <div className="reference-admin min-h-screen" data-admin-theme={adminTheme}>
        <StudioHeader dark={adminTheme==="dark"} studioName="Dknott Events Studio" homeHref="/events" onLogout={handleLogout} />
        <div className="mx-auto max-w-xl px-5 pb-24 pt-32 text-center sm:px-8">
          <h1 style={serif} className="text-4xl font-normal">
            Admins only
          </h1>
          <p className="mt-3 text-sm leading-relaxed text-warmgrey">
            The Dknott Events studio is for photographer accounts. Guests
            can find their photos with one selfie instead.
          </p>
          <div className="mt-6 flex flex-wrap justify-center gap-3.5">
            <Link href="/event" className="btn-primary">
              Find my photos
            </Link>
            <button type="button" onClick={handleLogout} className="btn-secondary">
              Logout
            </button>
          </div>
        </div>
      </div>
    );
  }

  return (
    <>
      <Head>
        <title>Dknott</title>
      </Head>
      <div className="reference-admin min-h-screen" data-admin-theme={adminTheme}>
        <StudioHeader dark={adminTheme==="dark"} studioName="Dknott Events Studio" homeHref="/events" onLogout={handleLogout} />

        <main className="mx-auto w-full max-w-[1600px] px-3 pb-12 pt-[76px] sm:px-5">
          {/* ------- Events studio header (own logout) ------- */}
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="min-w-0">
              <p className="eyebrow eyebrow-grey">
                Dknott Events · Photographer studio
              </p>
              <h1
                style={serif}
                className="mt-1 text-[22px] font-semibold leading-tight"
              >
                {(() => {
                  const h = new Date().getHours();
                  const greet =
                    h < 12 ? "Good morning" : h < 17 ? "Good afternoon" : "Good evening";
                  return (
                    <>
                      {greet},{" "}
                      <em className="text-wine">{me?.name?.split(" ")[0] || "Dknott"}.</em>
                    </>
                  );
                })()}
              </h1>
              <p className="mt-1 text-[13px] text-warmgrey">
                Create events, upload photos and share the guest QR — guests
                find only their own photos.
                {demoAdmin && (
                  <span className="ml-2.5 rounded-full bg-peach px-2.5 py-0.5 align-middle text-[11px] font-bold uppercase tracking-[0.14em] text-wine">
                    Demo preview
                  </span>
                )}
              </p>
              {me?.email && (
                <p className="mt-1 truncate text-[13px] text-warmgrey">
                  {me.name} · {me.email}
                </p>
              )}
            </div>
            <div className="flex shrink-0 flex-wrap gap-3">
              <button
                type="button"
                onClick={() => {
                  const el = document.getElementById("event-name");
                  el?.scrollIntoView({ behavior: "smooth", block: "center" });
                  el?.focus();
                }}
                className="reference-primary min-h-[44px] rounded-[10px] px-3.5 text-sm font-bold"
              >
                + New event
              </button>
            </div>
          </div>

          <AdminEvents adminTheme={adminTheme} onAdminTheme={setAdminTheme} demoMode={demoAdmin} />
        </main>
      </div>
    </>
  );
}
