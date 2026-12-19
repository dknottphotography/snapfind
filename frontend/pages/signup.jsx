import { useEffect, useState } from "react";
import Head from "next/head";
import Link from "next/link";
import { useRouter } from "next/router";
import { signup, saveAuth, getToken, getUser } from "../lib/api";

// Split screen: ivory form panel + warm wedding photo panel.
// Inline field errors under each input; auth flow unchanged.
const HERO_LINES = [
  "Private galleries for every couple.",
  "A PIN is the key — nothing else to remember.",
  "Share a link. Set a PIN. Done.",
];
const PHOTO =
  "https://res.cloudinary.com/ddcwf9ji/image/upload/c_fill,g_auto,ar_4:5,w_1200,q_auto,f_auto/v1788939964/DKN_2865.jpg";

export default function SignupPage() {
  const router = useRouter();
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [phone, setPhone] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState("");
  const [fieldErrors, setFieldErrors] = useState({});
  const [loading, setLoading] = useState(false);
  const [heroLine, setHeroLine] = useState(0);

  useEffect(() => {
    const t = setInterval(
      () => setHeroLine((i) => (i + 1) % HERO_LINES.length),
      4500
    );
    return () => clearInterval(t);
  }, []);

  useEffect(() => {
    const t = getToken();
    const u = getUser();
    if (t && u) {
      router.replace(u.role === "admin" ? "/admin" : "/couple-gallery");
    }
  }, [router]);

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
      const data = await signup(name.trim(), email.trim(), password, phone.trim());
      saveAuth(data.token, data.user);
      router.push(data.user.role === "admin" ? "/admin" : "/couple-gallery");
    } catch (err) {
      setError(err.message);
      setLoading(false);
    }
  };

  const inputCls = (bad) =>
    `mt-1.5 w-full rounded-[14px] border bg-white px-4 py-3.5 text-[15px] text-ink outline-none transition placeholder:text-[#B4AA9C] focus:border-wine focus:ring-2 focus:ring-[rgba(82,19,36,0.16)] ${
      bad ? "border-danger" : "border-hairline"
    }`;
  const clearErr = (key) => setFieldErrors((f) => ({ ...f, [key]: "" }));

  return (
    <>
      <Head>
        <title>Sign up for Moments</title>
      </Head>
      <div className="flex min-h-[100dvh] flex-col bg-ivory text-ink lg:flex-row">
        {/* ---- form panel ---- */}
        <div className="flex flex-1 flex-col px-6 py-6 sm:px-10 lg:max-w-[520px] lg:shrink-0">
          <Link href="/" className="flex items-center gap-2.5 self-start">
            <img src="/dknott-logo.svg" alt="DKNOTT Photography" className="h-14 w-auto object-contain" />
          </Link>

          <form
            onSubmit={handleSubmit}
            noValidate
            className="mx-auto flex w-full max-w-[400px] flex-1 flex-col justify-center py-12"
          >
            <p className="eyebrow">Photographer studio</p>
            <h1 className="mt-3 font-serif text-[44px] leading-[1.05]">
              Create your <em className="text-wine">account</em>
            </h1>
            <p className="mt-2.5 text-[15px] leading-relaxed text-warmgrey">
              One account for your studio — create private galleries for
              every couple you shoot.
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
                onChange={(e) => { setName(e.target.value); clearErr("name"); }}
                className={inputCls(fieldErrors.name)}
                placeholder="Your name"
                autoComplete="name"
              />
            </label>
            {fieldErrors.name && (
              <p className="mt-1.5 text-[13px] font-medium text-danger">{fieldErrors.name}</p>
            )}

            <label className="mt-5 block text-sm font-semibold text-ink">
              Email
              <input
                type="email"
                value={email}
                onChange={(e) => { setEmail(e.target.value); clearErr("email"); }}
                className={inputCls(fieldErrors.email)}
                placeholder="you@example.com"
                autoComplete="email"
              />
            </label>
            {fieldErrors.email && (
              <p className="mt-1.5 text-[13px] font-medium text-danger">{fieldErrors.email}</p>
            )}

            <label className="mt-5 block text-sm font-semibold text-ink">
              Phone number
              <input
                type="tel"
                value={phone}
                onChange={(e) => { setPhone(e.target.value); clearErr("phone"); }}
                className={inputCls(fieldErrors.phone)}
                placeholder="+91 98765 43210"
                autoComplete="tel"
              />
            </label>
            {fieldErrors.phone && (
              <p className="mt-1.5 text-[13px] font-medium text-danger">{fieldErrors.phone}</p>
            )}

            <label className="mt-5 block text-sm font-semibold text-ink">
              Password
              <div className="relative">
                <input
                  type={showPassword ? "text" : "password"}
                  value={password}
                  onChange={(e) => { setPassword(e.target.value); clearErr("password"); }}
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
            {fieldErrors.password && (
              <p className="mt-1.5 text-[13px] font-medium text-danger">{fieldErrors.password}</p>
            )}

            <button type="submit" disabled={loading} className="btn-primary mt-8 w-full">
              {loading ? "Creating account…" : "Create account"}
            </button>

            <p className="mt-6 text-center text-sm text-warmgrey">
              Already have one?{" "}
              <Link href="/login" className="font-semibold text-wine underline-offset-2 hover:underline">
                Log in
              </Link>
            </p>
            <p className="mt-10 text-center text-[12px] text-warmgrey">
              Moments · For photographers &amp; couples ·{" "}
              <Link href="/privacy" className="underline-offset-2 hover:underline">Privacy</Link>
              {" · "}
              <Link href="/terms" className="underline-offset-2 hover:underline">Terms</Link>
            </p>
          </form>
        </div>

        {/* ---- photo panel ---- */}
        <div className="relative flex aspect-[2/1] shrink-0 flex-col justify-end overflow-hidden lg:aspect-auto lg:h-auto lg:flex-1">
          <picture>
            <source
              media="(max-width: 1023px)"
              srcSet="https://res.cloudinary.com/ddcwf9ji/image/upload/c_fill,g_auto,ar_2:1,w_1200,q_auto,f_auto/v1788939964/DKN_2865.jpg"
            />
            <img
              src={PHOTO}
              alt="Wedding celebration"
              className="absolute inset-0 h-full w-full object-cover lg:object-top"
            />
          </picture>
          <div aria-hidden="true" className="absolute inset-0 bg-[rgba(23,18,20,0.38)]" />
          <div className="relative px-6 pb-10 sm:px-10 lg:pb-14">
            <p className="text-[11px] font-bold uppercase tracking-[0.18em] text-[rgba(250,247,242,0.85)]">
              Moments · For photographers &amp; couples
            </p>
            <h2 className="mt-3 max-w-md font-serif text-[34px] leading-[1.15] text-ivory lg:text-[42px]">
              {HERO_LINES[heroLine]}
            </h2>
            <p className="mt-3 hidden max-w-md text-[15px] leading-relaxed text-[rgba(250,247,242,0.85)] lg:block">
              Create a gallery from the couple&apos;s name, set a 4-digit PIN,
              and share the link or QR — the couple opens it, enters the PIN,
              and downloads their photos.
            </p>
            <div className="mt-6 flex gap-2">
              {HERO_LINES.map((_, i) => (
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
