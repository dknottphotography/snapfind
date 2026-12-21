import Link from "next/link";

// Dknottai | Events switcher, modelled on the AI Studio pill toggle:
// a bordered pill container with the active product filled in wine.
// Moments (couple galleries) lives at /, Dknott Events at /events —
// same domain, separate products, separate logins. On auth pages the
// caller passes login/signup hrefs so shifting product there goes
// straight to the other product's login/signup, not its home page.
const PRODUCTS = [
  { key: "moments", label: "Dknottai", href: "/" },
  { key: "events", label: "Events", href: "/events" },
];

export default function ProductToggle({
  product = "moments",
  className = "",
  hrefs = {},
}) {
  const active = product === "events" ? "events" : "moments";
  return (
    <div
      role="navigation"
      aria-label="Choose product"
      className={`inline-flex shrink-0 items-center rounded-full border border-hairline bg-white p-1 shadow-[0_1px_2px_rgba(23,18,20,0.06)] ${className}`}
    >
      {PRODUCTS.map((p) => {
        const isActive = p.key === active;
        return (
          <Link
            key={p.key}
            href={hrefs[p.key] || p.href}
            aria-current={isActive ? "page" : undefined}
            className={`inline-flex min-h-[40px] items-center justify-center rounded-full px-4 text-sm font-semibold transition sm:px-5 ${
              isActive
                ? "bg-wine text-ivory shadow-[0_4px_14px_-6px_rgba(82,19,36,0.7)]"
                : "text-ink hover:bg-ivory hover:text-wine"
            }`}
          >
            {p.label}
          </Link>
        );
      })}
    </div>
  );
}
