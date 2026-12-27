import { useEffect, useState } from "react";
import Head from "next/head";
import Link from "next/link";
import { useRouter } from "next/router";
import {
  login,
  saveAuth,
  clearAuth,
  getToken,
  getUser,
} from "../lib/api";
import ProductToggle from "./ProductToggle";
import BrandingLogo from "./BrandingLogo";

// Shared photographer login / signup design, one product at a time.
// Moments (/login, /signup) and Dknott Events (/events-login,
// /events-signup) look the same but are separate accounts with
// separate sessions: each form signs in with its own product, saves
// only that product's session, and lands in that product's studio
// (/admin for Moments, /events-admin for Dknott Events).
const CONFIG = {
  moments: {
    brand: "Dknott",
    home: "/",
    login: "/login",
    signup: "/signup",
    studio: "/admin",
    guestHome: "/couple-gallery",
    otherLogin: "/events-login",
    otherSignup: "/events-signup",
    otherBrand: "Dknott Events",
    loginTitle: "Dknott",
    signupTitle: "Dknott",
    loginCopy: "Log in to your Dknott photographer studio.",
    signupCopy:
      "One Dknott account for your studio — create private galleries for every couple you shoot.",
    footer: "Dknott by Dknott Photography · For photographers & couples",
    panelEyebrow: "Dknott · For photographers & couples",
    loginPhoto:
      "https://res.cloudinary.com/ddcwf9ji/image/upload/c_fill,g_auto,ar_4:5,w_1200,q_auto,f_auto/v1789970665/img1.jpg",
    loginPhotoMobile:
      "https://res.cloudinary.com/ddcwf9ji/image/upload/c_fill,g_face,ar_4:3,w_1200,q_auto,f_auto/v1789970665/img1.jpg",
    signupPhoto:
      "https://res.cloudinary.com/ddcwf9ji/image/upload/c_fill,g_auto,ar_4:5,w_1200,q_auto,f_auto/v1788939964/DKN_2865.jpg",
    signupPhotoMobile:
      "https://res.cloudinary.com/ddcwf9ji/image/upload/c_fill,g_auto,ar_4:3,w_1200,q_auto,f_auto/v1788939964/DKN_2865.jpg",
    loginHero: [
      "Every couple gets a private gallery.",
      "A 4-digit PIN is the key to the gallery.",
      "Private by design — yours only.",
    ],
    signupHero: [
      "Private galleries for every couple.",
      "A PIN is the key — nothing else to remember.",
      "Share a link. Set a PIN. Done.",
    ],
    loginPanelCopy:
      "Private galleries by PIN, ceremony folders and watermarking — no app, no accounts for the couple.",
    signupPanelCopy:
      "Create a gallery from the couple's name, set a 4-digit PIN, and share the link or QR — the couple opens it, enters the PIN, and downloads their photos.",
  },
  events: {
    brand: "Dknott Events",
    home: "/events",
    login: "/events-login",
    signup: "/events-signup",
    studio: "/events-admin",
    guestHome: "/event",
    otherLogin: "/login",
    otherSignup: "/signup",
    otherBrand: "Dknott",
    loginTitle: "Dknott",
    signupTitle: "Dknott",
    loginCopy: "Log in to your Dknott Events photographer studio.",
    signupCopy:
      "One Dknott Events account for your studio — create events and let every guest find only their photos.",
    footer: "Dknott Events by Dknott Photography · For photographers & guests",
    panelEyebrow: "Dknott Events · For photographers & guests",
    loginPhoto:
      "https://res.cloudinary.com/ddcwf9ji/image/upload/c_fill,g_auto,ar_4:5,w_1200,q_auto,f_auto/v1788940083/DKN_6954.jpg",
    loginPhotoMobile:
      "https://res.cloudinary.com/ddcwf9ji/image/upload/c_fill,g_face,ar_4:3,w_1200,q_auto,f_auto/v1788940083/DKN_6954.jpg",
    signupPhoto:
      "https://res.cloudinary.com/ddcwf9ji/image/upload/c_fill,g_auto,ar_4:5,w_1200,q_auto,f_auto/v1790154903/1.jpg.jpg",
    signupPhotoMobile:
      "https://res.cloudinary.com/ddcwf9ji/image/upload/c_fill,g_face,ar_4:3,w_1200,q_auto,f_auto/v1790154903/1.jpg.jpg",
    loginHero: [
      "Every guest finds their photos.",
      "One selfie is the key — never stored.",
      "Only your photos, nobody else's.",
    ],
    signupHero: [
      "One QR code for the whole event.",
      "Guests find only the photos they are in.",
      "No app, no signup for guests.",
    ],
    loginPanelCopy:
      "Upload the event, share one QR code at the venue, and guests get back only the photos they appear in.",
    signupPanelCopy:
      "Create an event, upload its photos, and share the guest QR or join link — each guest checks in with one selfie and downloads only their photos.",
  },
};

function useHeroLine(lines) {
  const [heroLine, setHeroLine] = useState(0);
  useEffect(() => {
    if (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) return;
    const t = setInterval(() => setHeroLine((i) => (i + 1) % lines.length), 4500);
    return () => clearInterval(t);
  }, [lines.length]);
  return [heroLine, setHeroLine];
}

// If this product already has a session, skip the form and go to its
// studio (admins) or guest page. A stored user for the other product
// is not a session for this one — drop it and stay on the form.
function useExistingSession(product, cfg) {
  const router = useRouter();
  useEffect(() => {
    const t = getToken(product);
    const u = getUser(product);
    if (!t || !u) return;
    if (u.product && u.product !== product) {
      clearAuth(product);
      return;
    }
    router.replace(u.role === "admin" ? cfg.studio : cfg.guestHome);
  }, [router, product, cfg]);
  return router;
}

const inputCls = (bad) =>
  `mt-1.5 w-full rounded-[14px] border bg-white px-4 py-3.5 text-[16px] text-ink outline-none transition placeholder:text-[#B4AA9C] focus:border-wine focus:ring-2 focus:ring-[rgba(82,19,36,0.16)] ${
    bad ? "border-danger" : "border-hairline"
  }`;

function FieldError({ id, children }) {
  if (!children) return null;
  return (
    <p id={id} role="alert" className="mt-1.5 text-[13px] font-medium text-danger">
      {children}
    </p>
  );
}

// Contact path for invite-only access and forgotten passwords: there
// is no self-serve reset — the studio admin resets passwords, so
// point people at the studio's public channels. Never ask anyone to
// share their password or PIN.
function StudioContactLinks() {
  return (
    <>
      <a
        href="https://www.instagram.com/dknottphotography"
        target="_blank"
        rel="noreferrer"
        className="font-semibold text-wine underline-offset-2 hover:underline"
      >
        Instagram (@dknottphotography)
      </a>{" "}
      or via{" "}
      <a
        href="https://www.dknottphotography.in"
        target="_blank"
        rel="noreferrer"
        className="font-semibold text-wine underline-offset-2 hover:underline"
      >
        dknottphotography.in
      </a>
    </>
  );
}

// ---- Install card: copy follows the visitor's actual platform ----
// The installed app is the Dknott PWA: it opens the couple-gallery
// studio (/admin) and carries the Events studio on its icon shortcut
// menu, so the Events login says that plainly instead of promising
// an Events app. Button uses the native install prompt when the
// browser offers one, otherwise expands the steps for this platform.
function detectInstallPlatform() {
  if (typeof navigator === "undefined") return "other";
  const ua = navigator.userAgent || "";
  const isIOS =
    /iPhone|iPad|iPod/.test(ua) ||
    (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  if (isIOS) return "ios";
  if (/Android/.test(ua)) return "android";
  const isSafari =
    /Safari/.test(ua) && !/Chrome|Chromium|CriOS|Edg|OPR|Firefox/.test(ua);
  if (isSafari && /Mac/.test(ua)) return "safari-mac";
  if (/Chrome|Chromium|Edg/.test(ua)) return "chromium";
  return "other";
}

const INSTALL_COPY = {
  ios: {
    title: "Dknott on your Home Screen",
    body: "Add it to your Home Screen and open your studio full-screen, like a direct app.",
    steps: [
      "Tap the Share button in Safari.",
      "Choose \u201cAdd to Home Screen\u201d.",
      "Keep the name Dknott and tap Add.",
    ],
  },
  android: {
    title: "Dknott on your phone",
    body: "Install it on your Home Screen and open your studio like a direct app.",
    steps: [
      "Open the Chrome menu (\u22ee).",
      "Choose \u201cInstall app\u201d or \u201cAdd to Home screen\u201d.",
      "Confirm, and Dknott lands on your Home Screen.",
    ],
  },
  "safari-mac": {
    title: "Dknott on your Mac",
    body: "Add it to your Dock and open your studio like a direct app.",
    steps: [
      "Open the File menu at the top of the screen.",
      "Choose \u201cAdd to Dock\u2026\u201d.",
      "Keep the name Dknott and click Add.",
    ],
  },
  chromium: {
    title: "Dknott on your computer",
    body: "Install it and open your studio in its own window, from your Dock or taskbar.",
    steps: [
      "Click the install icon at the right end of the address bar.",
      "Choose \u201cInstall\u201d.",
      "Dknott opens in its own window and stays in your Dock / taskbar.",
    ],
  },
  other: {
    title: "Install Dknott as an app",
    body: "Add Dknott to your Dock, taskbar or Home Screen and open your studio like a direct app.",
    steps: [
      "Open your browser menu.",
      "Choose \u201cInstall app\u201d or \u201cAdd to Home Screen / Dock\u201d.",
      "Confirm, and Dknott opens in its own window.",
    ],
  },
};

function InstallCard({ product }) {
  const [platform, setPlatform] = useState("other");
  const [installed, setInstalled] = useState(false);
  const [promptEvent, setPromptEvent] = useState(null);
  const [showSteps, setShowSteps] = useState(false);

  useEffect(() => {
    setPlatform(detectInstallPlatform());
    const standalone = () =>
      window.matchMedia?.("(display-mode: standalone)").matches ||
      window.navigator.standalone === true;
    setInstalled(standalone());
    const onBeforeInstall = (e) => {
      e.preventDefault();
      setPromptEvent(e);
    };
    const onInstalled = () => {
      setInstalled(true);
      setPromptEvent(null);
      setShowSteps(false);
    };
    window.addEventListener("beforeinstallprompt", onBeforeInstall);
    window.addEventListener("appinstalled", onInstalled);
    return () => {
      window.removeEventListener("beforeinstallprompt", onBeforeInstall);
      window.removeEventListener("appinstalled", onInstalled);
    };
  }, []);

  if (installed) return null;
  const copy = INSTALL_COPY[platform] || INSTALL_COPY.other;
  const note =
    product === "events"
      ? "The installed app opens the Dknott couple-gallery studio; the Events studio is on the app icon\u2019s shortcut menu (right-click or long-press the icon)."
      : "Log in once inside it and your studio is one tap away.";

  const handleClick = async () => {
    if (promptEvent) {
      try {
        await promptEvent.prompt();
        const choice = await promptEvent.userChoice;
        if (choice?.outcome === "accepted") setInstalled(true);
      } catch {
        /* prompt dismissed — keep the button for another try */
      }
      setPromptEvent(null);
      return;
    }
    setShowSteps((v) => !v);
  };

  return (
    <div className="mx-auto mb-5 flex w-full max-w-[400px] flex-wrap items-center gap-3.5 rounded-[18px] border border-hairline bg-white px-4 py-3.5">
      <img
        src="/icons/icon-192.png"
        alt=""
        className="h-11 w-11 shrink-0 rounded-[10px] border border-hairline object-cover"
      />
      <div className="min-w-[150px] flex-1">
        <p className="font-serif text-[18px] leading-[1.1] text-ink">{copy.title}</p>
        <p className="mt-0.5 text-[12.5px] leading-snug text-warmgrey">
          {copy.body} {note}
        </p>
      </div>
      <button
        type="button"
        onClick={handleClick}
        aria-expanded={promptEvent ? undefined : showSteps}
        className="inline-flex min-h-[44px] w-full shrink-0 items-center justify-center gap-1.5 rounded-full bg-wine px-4 py-2 text-sm font-semibold text-ivory transition hover:bg-wine-deep sm:w-auto"
      >
        {showSteps && !promptEvent ? "Hide steps" : "Install app"}
      </button>
      {showSteps && !promptEvent && (
        <ol className="w-full space-y-2 border-t border-hairline pt-3">
          {copy.steps.map((step, i) => (
            <li key={step} className="flex items-start gap-2.5 text-[13px] leading-relaxed text-ink">
              <span className="mt-0.5 inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-wine text-[11px] font-bold text-ivory">
                {i + 1}
              </span>
              <span>{step}</span>
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}

function AuthShell({ product, cfg, mode, children }) {
  const lines = mode === "signup" ? cfg.signupHero : cfg.loginHero;
  const [heroLine, setHeroLine] = useHeroLine(lines);
  const photo = mode === "signup" ? cfg.signupPhoto : cfg.loginPhoto;
  const photoMobile =
    mode === "signup" ? cfg.signupPhotoMobile : cfg.loginPhotoMobile;

  return (
    <>
      <Head>
        <title>{mode === "signup" ? cfg.signupTitle : cfg.loginTitle}</title>
      </Head>
      <div className="flex min-h-[100dvh] flex-col bg-ivory text-ink lg:flex-row">
        {/* ---- form panel ---- */}
        <div className="flex flex-1 flex-col px-6 py-6 sm:px-10 lg:max-w-[560px] lg:shrink-0">
          <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-3">
            <Link
              href={cfg.home}
              className="flex min-w-0 items-center gap-2.5"
              aria-label={`${cfg.brand} by Dknott Photography — home`}
            >
              <BrandingLogo
                
                alt=""
                className="h-12 w-12 shrink-0 rounded-full border border-hairline object-cover"
              />
              <span className="min-w-0 leading-none">
                <span className="block truncate font-serif text-[22px] leading-[1.05]">
                  {cfg.brand}
                </span>
                <span className="mt-0.5 block text-[9px] font-bold uppercase tracking-[0.16em] text-warmgrey">
                  by Dknott Photography
                </span>
              </span>
            </Link>
            <ProductToggle
              product={product}
              hrefs={
                mode === "signup"
                  ? { moments: "/signup", events: "/events-signup" }
                  : { moments: "/login", events: "/events-login" }
              }
            />
          </div>

          {children}

          <InstallCard product={product} />

          <p className="mx-auto w-full max-w-[400px] pb-2 text-center text-[12px] leading-relaxed text-warmgrey">
            {cfg.footer}
            <span className="mt-1 flex flex-wrap items-center justify-center gap-x-2">
              <Link
                href={product === "events" ? "/privacy?from=events" : "/privacy"}
                className="inline-flex min-h-[44px] items-center px-1 underline-offset-2 hover:underline"
              >
                Privacy
              </Link>
              ·
              <Link
                href={product === "events" ? "/terms?from=events" : "/terms"}
                className="inline-flex min-h-[44px] items-center px-1 underline-offset-2 hover:underline"
              >
                Terms
              </Link>
              ·
              <a
                href="https://www.dknottphotography.in"
                target="_blank"
                rel="noreferrer"
                className="inline-flex min-h-[44px] items-center px-1 underline-offset-2 hover:underline"
              >
                dknottphotography.in
              </a>
            </span>
          </p>
        </div>

        {/* ---- photo panel (exact 4:3 on mobile, full height on desktop) ---- */}
        <div className="relative flex aspect-[4/3] shrink-0 flex-col justify-end overflow-hidden bg-[linear-gradient(150deg,#521324,#8a3b52_55%,#d9a7a0)] lg:aspect-auto lg:h-auto lg:flex-1">
          <picture>
            <source media="(max-width: 1023px)" srcSet={photoMobile} />
            <img
              src={photo}
              alt=""
              onError={(e) => { e.currentTarget.style.display = "none"; }}
              className="absolute inset-0 h-full w-full object-cover"
            />
          </picture>
          <div aria-hidden="true" className="absolute inset-0 bg-[rgba(23,18,20,0.38)]" />
          <div className="relative px-6 pb-10 sm:px-10 lg:pb-14">
            <p className="text-[11px] font-bold uppercase tracking-[0.18em] text-[rgba(250,247,242,0.85)]">
              {cfg.panelEyebrow}
            </p>
            <h2 className="mt-3 max-w-md font-serif text-[34px] leading-[1.15] text-ivory lg:text-[42px]">
              {lines[heroLine]}
            </h2>
            <p className="mt-3 hidden max-w-md text-[15px] leading-relaxed text-[rgba(250,247,242,0.85)] lg:block">
              {mode === "signup" ? cfg.signupPanelCopy : cfg.loginPanelCopy}
            </p>
            <div className="mt-6 flex">
              {lines.map((_, i) => (
                <button
                  key={i}
                  type="button"
                  aria-label={`Show headline ${i + 1}`}
                  onClick={() => setHeroLine(i)}
                  className="flex h-11 w-11 items-center justify-center"
                >
                  <span
                    className={`block h-1.5 rounded-full transition-all ${
                      i === heroLine ? "w-8 bg-ivory" : "w-2 bg-[rgba(250,247,242,0.45)]"
                    }`}
                  />
                </button>
              ))}
            </div>
          </div>
        </div>
      </div>
    </>
  );
}

function wrongProductMessage(cfg) {
  return `This account belongs to ${cfg.otherBrand}. Please use the ${cfg.otherBrand} login instead.`;
}

export function ProductLogin({ product = "moments" }) {
  const cfg = CONFIG[product] || CONFIG.moments;
  const router = useExistingSession(product, cfg);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState("");
  const [fieldErrors, setFieldErrors] = useState({});
  const [loading, setLoading] = useState(false);
  const [showForgot, setShowForgot] = useState(false);

  const handleSubmit = async (e) => {
    e.preventDefault();
    const errs = {};
    if (!email.trim()) errs.email = "Please enter your email.";
    else if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim()))
      errs.email = "That email does not look complete.";
    if (!password) errs.password = "Please enter your password.";
    setFieldErrors(errs);
    if (Object.keys(errs).length) return;
    setError("");
    setLoading(true);
    try {
      const data = await login(email.trim(), password, product);
      if (data.user?.product && data.user.product !== product) {
        setError(wrongProductMessage(cfg));
        setLoading(false);
        return;
      }
      saveAuth(data.token, data.user, product);
      router.push(data.user.role === "admin" ? cfg.studio : cfg.guestHome);
    } catch (err) {
      setError(err.message);
      setLoading(false);
    }
  };

  return (
    <AuthShell product={product} cfg={cfg} mode="login">
      <form
        onSubmit={handleSubmit}
        noValidate
        className="mx-auto flex w-full max-w-[400px] flex-1 flex-col justify-center py-12"
      >
        <p className="eyebrow">{cfg.brand} · Photographer studio</p>
        <h1 className="mt-3 font-serif text-[44px] leading-[1.05]">
          Welcome <em className="text-wine">back</em>
        </h1>
        <p className="mt-2.5 text-[15px] leading-relaxed text-warmgrey">
          {cfg.loginCopy}
        </p>

        {error && (
          <div
            role="alert"
            className="mt-5 rounded-[14px] border border-[rgba(214,69,69,0.4)] bg-[#FDF1F1] px-4 py-3 text-sm font-medium text-[#B32626]"
          >
            {error}
          </div>
        )}

        <label className="mt-8 block text-sm font-semibold text-ink">
          Email
          <input
            type="email"
            value={email}
            onChange={(e) => {
              setEmail(e.target.value);
              setFieldErrors((f) => ({ ...f, email: "" }));
            }}
            className={inputCls(fieldErrors.email)}
            placeholder="you@example.com"
            autoComplete="email"
            inputMode="email"
            aria-invalid={fieldErrors.email ? true : undefined}
            aria-describedby={fieldErrors.email ? "login-email-error" : undefined}
            maxLength={254}
          />
        </label>
        <FieldError id="login-email-error">{fieldErrors.email}</FieldError>

        <label className="mt-5 block text-sm font-semibold text-ink">
          Password
          <div className="relative">
            <input
              type={showPassword ? "text" : "password"}
              value={password}
              onChange={(e) => {
                setPassword(e.target.value);
                setFieldErrors((f) => ({ ...f, password: "" }));
              }}
              className={inputCls(fieldErrors.password) + " pr-16"}
              placeholder="••••••••"
              autoComplete="current-password"
              aria-invalid={fieldErrors.password ? true : undefined}
              aria-describedby={fieldErrors.password ? "login-password-error" : undefined}
              maxLength={256}
            />
            <button
              type="button"
              onClick={() => setShowPassword((v) => !v)}
              className="absolute inset-y-0 right-0 min-h-[44px] px-4 text-sm font-semibold text-wine"
              aria-label={showPassword ? "Hide password" : "Show password"}
            >
              {showPassword ? "Hide" : "Show"}
            </button>
          </div>
        </label>
        <FieldError id="login-password-error">{fieldErrors.password}</FieldError>

        <div className="mt-2 text-right">
          <button
            type="button"
            aria-expanded={showForgot}
            aria-controls="forgot-password-help"
            onClick={() => setShowForgot((v) => !v)}
            className="inline-flex min-h-[44px] items-center px-1 text-sm font-semibold text-wine underline-offset-2 hover:underline"
          >
            Forgot password?
          </button>
        </div>
        {showForgot && (
          <div
            id="forgot-password-help"
            className="rounded-[14px] border border-hairline bg-white px-4 py-3.5 text-sm leading-relaxed text-warmgrey"
          >
            Passwords are reset by the studio admin — there is no reset
            link. Message Dknott Photography on <StudioContactLinks />{" "}
            and ask for a password reset for your {cfg.brand} login.
            Never share your password or gallery PIN with anyone.
          </div>
        )}

        <button type="submit" disabled={loading} className="btn-primary mt-6 w-full">
          {loading ? "Logging in…" : `Log in to ${cfg.brand}`}
        </button>

        <p className="mt-6 text-center text-sm leading-relaxed text-warmgrey">
          Accounts are invite-only — for access, contact Dknott
          Photography on <StudioContactLinks />.
        </p>
        <p className="mt-3 text-center text-sm text-warmgrey">
          Looking for {cfg.otherBrand}?{" "}
          <Link
            href={cfg.otherLogin}
            className="font-semibold text-wine underline-offset-2 hover:underline"
          >
            Log in there
          </Link>
        </p>
      </form>
    </AuthShell>
  );
}

export function ProductSignup({ product = "moments" }) {
  // Public signup is closed (invite-only studio). The route stays so
  // old links land on an explanation instead of a dead form; the
  // backend also rejects signup with 403.
  const cfg = CONFIG[product] || CONFIG.moments;
  return (
    <AuthShell product={product} cfg={cfg} mode="signup">
      <div className="mx-auto flex w-full max-w-[400px] flex-1 flex-col justify-center py-12">
        <p className="eyebrow">{cfg.brand} · Photographer studio</p>
        <h1 className="mt-3 font-serif text-[44px] leading-[1.05]">
          Invite <em className="text-wine">only</em>
        </h1>
        <p className="mt-4 text-[15px] leading-relaxed text-warmgrey">
          {cfg.brand} accounts are created by invitation only. If you
          shoot with Dknott Photography, ask the studio to set up your
          login — message Dknott Photography on <StudioContactLinks />{" "}
          — then sign in below.
        </p>
        <Link href={cfg.login} className="btn-primary mt-8 w-full text-center">
          Log in to {cfg.brand}
        </Link>
        <p className="mt-6 text-center text-sm text-warmgrey">
          Looking for {cfg.otherBrand}?{" "}
          <Link
            href={cfg.otherSignup}
            className="font-semibold text-wine underline-offset-2 hover:underline"
          >
            See how access works there
          </Link>
        </p>
      </div>
    </AuthShell>
  );
}
