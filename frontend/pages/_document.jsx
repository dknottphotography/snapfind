import { Html, Head, Main, NextScript } from "next/document";

// Moments is ivory/wine light-theme only: <html data-theme="light">
// is rendered server-side, so no inline theme script is needed and
// CSP can be script-src 'self' (audit M12).
export default function Document() {
  return (
    <Html lang="en" data-theme="light">
      <Head />
      <body>
        <script src="/admin-theme-init.js" />
        <Main />
        <NextScript />
      </body>
    </Html>
  );
}
