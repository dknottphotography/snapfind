import { Html, Head, Main, NextScript } from "next/document";

// Moments is ivory/wine light-theme only. Pin <html data-theme="light">
// before first paint so no visitor ever sees a dark flash.
const themeInit = `document.documentElement.dataset.theme="light";`;

export default function Document() {
  return (
    <Html lang="en" data-theme="light">
      <Head />
      <body>
        <script dangerouslySetInnerHTML={{ __html: themeInit }} />
        <Main />
        <NextScript />
      </body>
    </Html>
  );
}
