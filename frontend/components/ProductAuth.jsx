import { useEffect, useState } from "react";
import Head from "next/head";
import Link from "next/link";
import { useRouter } from "next/router";
import {
  login,
  signup,
  saveAuth,
  clearAuth,
  getToken,
  getUser,
} from "../lib/api";
import ProductToggle from "./ProductToggle";

// Shared photographer login / signup design, one product at a time.
// Moments (/login, /signup) and Dknott Events (/events-login,
// /events-signup) look the same but are separate accounts with
// separate sessions: each form signs in with its own product, saves
// only that product's session, and lands in that product's studio
// (/admin for Moments, /events-admin for Dknott Events).
const CONFIG = {
  moments: {
    brand: "Moments",
    home: "/",
    login: "/login",
    signup: "/signup",
    studio: "/admin",
    guestHome: "/couple-gallery",
    otherLogin: "/events-login",
    otherBrand: "Dknott Events",
    loginTitle: "Dknottai — Log in to Moments",
    signupTitle: "Dknottai — Sign up for Moments",
    loginCopy: "Log in to your Moments photographer studio.",
    signupCopy:
      "One Moments account for your studio — create private galleries for every couple you shoot.",
    footer: "Moments by Dknott Photography · For photographers & couples",
    panelEyebrow: "Moments · For photographers & couples",
    loginPhoto:
      "https://res.cloudinary.com/ddcwf9ji/image/upload/c_fill,g_auto,ar_4:5,w_1200,q_auto,f_auto/v1789970665/img1.jpg",
    loginPhotoMobile:
      "https://res.cloudinary.com/ddcwf9ji/image/upload/c_fill,g_face,ar_4:3,w_1200,q_auto,f_auto/v1789970665/img1.jpg",
    signupPhoto:
      "https://res.cloudinary.com/ddcwf9ji/image/upload/c_fill,g_auto,ar_4:5,w_1200,q_auto,f_auto/v1788939964/DKN_2865.jpg",
    signupPhotoMobile:
      "https://res.cloudinary.com/ddcwf9ji/image/upload/c_fill,g_auto,ar_4:3,w_1200,q_auto,f_auto/v1788939964/DKN_2865.jpg",
    photoAlt: "Couple in traditional wedding attire",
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
    otherBrand: "Moments",
    loginTitle: "Dknottai — Log in to Dknott Events",
    signupTitle: "Dknottai — Sign up for Dknott Events",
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
    photoAlt: "Wedding celebration photograph by Dknott Photography",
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
      "Upload the event, share one QR code at the venue, and guests get back only the moments they appear in.",
    signupPanelCopy:
      "Create an event, upload its photos, and share the guest QR or join link — each guest checks in with one selfie and downloads only their photos.",
  },
};

function useHeroLine(lines) {
  const [heroLine, setHeroLine] = useState(0);
  useEffect(() => {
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
  `mt-1.5 w-full rounded-[14px] border bg-white px-4 py-3.5 text-[15px] text-ink outline-none transition placeholder:text-[#B4AA9C] focus:border-wine focus:ring-2 focus:ring-[rgba(82,19,36,0.16)] ${
    bad ? "border-danger" : "border-hairline"
  }`;

function FieldError({ children }) {
  if (!children) return null;
  return <p className="mt-1.5 text-[13px] font-medium text-danger">{children}</p>;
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
              <img
                src="/dknott-logo-round.svg"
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

          <p className="mx-auto w-full max-w-[400px] pb-2 text-center text-[12px] leading-relaxed text-warmgrey">
            {cfg.footer} ·{" "}
            <Link href="/privacy" className="underline-offset-2 hover:underline">
              Privacy
            </Link>
            {" · "}
            <Link href="/terms" className="underline-offset-2 hover:underline">
              Terms
            </Link>
            {" · "}
            <a
              href="https://www.dknottphotography.in"
              target="_blank"
              rel="noreferrer"
              className="underline-offset-2 hover:underline"
            >
              dknottphotography.in
            </a>
          </p>
        </div>

        {/* ---- photo panel (exact 4:3 on mobile, full height on desktop) ---- */}
        <div className="relative flex aspect-[4/3] shrink-0 flex-col justify-end overflow-hidden lg:aspect-auto lg:h-auto lg:flex-1">
          <picture>
            <source media="(max-width: 1023px)" srcSet={photoMobile} />
            <img
              src={photo}
              alt={cfg.photoAlt}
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
            <div className="mt-6 flex gap-2">
              {lines.map((_, i) => (
                <button
                  key={i}
                  type="button"
                  aria-label={`Show headline ${i + 1}`}
                  onClick={() => setHeroLine(i)}
                  className="flex h-11 items-center"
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
          />
        </label>
        <FieldError>{fieldErrors.email}</FieldError>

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
        <FieldError>{fieldErrors.password}</FieldError>

        <button type="submit" disabled={loading} className="btn-primary mt-8 w-full">
          {loading ? "Logging in…" : `Log in to ${cfg.brand}`}
        </button>

        <p className="mt-6 text-center text-sm text-warmgrey">
          New here?{" "}
          <Link
            href={cfg.signup}
            className="font-semibold text-wine underline-offset-2 hover:underline"
          >
            Create a {cfg.brand} account
          </Link>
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
  const cfg = CONFIG[product] || CONFIG.moments;
  const router = useExistingSession(product, cfg);
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [phone, setPhone] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState("");
  const [fieldErrors, setFieldErrors] = useState({});
  const [loading, setLoading] = useState(false);
  const clearErr = (key) => setFieldErrors((f) => ({ ...f, [key]: "" }));

  const handleSubmit = async (e) => {
    e.preventDefault();
    const errs = {};
    if (!name.trim()) errs.name = "Please enter your name.";
    if (!email.trim()) errs.email = "Please enter your email.";
    else if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim()))
      errs.email = "That email does not look complete.";
    if (!phone.trim()) errs.phone = "Please enter your phone number.";
    if (!password) errs.password = "Please choose a password.";
    else if (password.length < 6)
      errs.password = "Password needs at least 6 characters.";
    setFieldErrors(errs);
    if (Object.keys(errs).length) return;
    setError("");
    setLoading(true);
    try {
      const data = await signup(
        name.trim(),
        email.trim(),
        password,
        phone.trim(),
        product
      );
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
    <AuthShell product={product} cfg={cfg} mode="signup">
      <form
        onSubmit={handleSubmit}
        noValidate
        className="mx-auto flex w-full max-w-[400px] flex-1 flex-col justify-center py-12"
      >
        <p className="eyebrow">{cfg.brand} · Photographer studio</p>
        <h1 className="mt-3 font-serif text-[44px] leading-[1.05]">
          Create your <em className="text-wine">account</em>
        </h1>
        <p className="mt-2.5 text-[15px] leading-relaxed text-warmgrey">
          {cfg.signupCopy}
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
          Name
          <input
            type="text"
            value={name}
            onChange={(e) => {
              setName(e.target.value);
              clearErr("name");
            }}
            className={inputCls(fieldErrors.name)}
            placeholder="Your name"
            autoComplete="name"
          />
        </label>
        <FieldError>{fieldErrors.name}</FieldError>

        <label className="mt-5 block text-sm font-semibold text-ink">
          Email
          <input
            type="email"
            value={email}
            onChange={(e) => {
              setEmail(e.target.value);
              clearErr("email");
            }}
            className={inputCls(fieldErrors.email)}
            placeholder="you@example.com"
            autoComplete="email"
          />
        </label>
        <FieldError>{fieldErrors.email}</FieldError>

        <label className="mt-5 block text-sm font-semibold text-ink">
          Phone number
          <input
            type="tel"
            value={phone}
            onChange={(e) => {
              setPhone(e.target.value);
              clearErr("phone");
            }}
            className={inputCls(fieldErrors.phone)}
            placeholder="+91 98765 43210"
            autoComplete="tel"
          />
        </label>
        <FieldError>{fieldErrors.phone}</FieldError>

        <label className="mt-5 block text-sm font-semibold text-ink">
          Password
          <div className="relative">
            <input
              type={showPassword ? "text" : "password"}
              value={password}
              onChange={(e) => {
                setPassword(e.target.value);
                clearErr("password");
              }}
              className={inputCls(fieldErrors.password) + " pr-16"}
              placeholder="At least 6 characters"
              autoComplete="new-password"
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
        <FieldError>{fieldErrors.password}</FieldError>

        <button type="submit" disabled={loading} className="btn-primary mt-8 w-full">
          {loading ? "Creating account…" : `Create ${cfg.brand} account`}
        </button>

        <p className="mt-6 text-center text-sm text-warmgrey">
          Already have one?{" "}
          <Link
            href={cfg.login}
            className="font-semibold text-wine underline-offset-2 hover:underline"
          >
            Log in to {cfg.brand}
          </Link>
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
