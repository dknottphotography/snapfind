/** @type {import('next').NextConfig} */

// Production builds must talk to the API/site over https only
// (audit 23 Dec 2026). A local-dev http API URL in .env.local is
// fine for `next dev`; it must never ship in a production build.
for (const name of ["NEXT_PUBLIC_API_URL", "NEXT_PUBLIC_SITE_URL"]) {
  const value = process.env[name] || "";
  if (
    process.env.NODE_ENV === "production" &&
    value &&
    !value.startsWith("https://")
  ) {
    throw new Error(`${name} must start with https:// in production builds`);
  }
}

const nextConfig = {
  reactStrictMode: true,
  // Static export so the whole app (site + API + AI) ships as ONE container.
  // `next dev` still works normally for local development.
  output: "export",
};

module.exports = nextConfig;
