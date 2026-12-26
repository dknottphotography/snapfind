import React from "react";
import { reportClientError } from "../lib/errorReporting";

// Last-resort UI for a render crash: a blank white page helps nobody.
// The error is reported (sanitised) to /api/client-errors; the user
// gets a reload that usually recovers from a stale chunk / bad state.
export default class ErrorBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { failed: false };
  }

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidCatch(error, info) {
    reportClientError({
      type: "react_render_error",
      message: error?.message || "React render error",
      stack: error?.stack || "",
      component: info?.componentStack || "",
    });
  }

  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <main className="flex min-h-[100dvh] items-center justify-center bg-[#FAF7F2] px-5 py-10 text-[#171214]">
        <section className="w-full max-w-md rounded-[28px] border border-[#E7DFD6] bg-white/80 p-7 text-center shadow-[0_24px_70px_rgba(82,19,36,0.12)] sm:p-9">
          <div className="mx-auto mb-5 flex h-14 w-14 items-center justify-center rounded-full bg-[#521324] font-serif text-2xl text-[#FAF7F2]">
            D
          </div>
          <p className="mb-2 text-[11px] font-extrabold uppercase tracking-[0.22em] text-[#8A6D5C]">
            Dknott
          </p>
          <h1 className="font-serif text-3xl leading-tight sm:text-4xl">
            Something went wrong
          </h1>
          <p className="mx-auto mt-3 max-w-sm text-sm leading-6 text-[#6F625B]">
            This page could not be shown. Reload once — your galleries and
            photos are safe.
          </p>
          <div className="mt-7 flex flex-col gap-3 sm:flex-row sm:justify-center">
            <button
              type="button"
              onClick={() => window.location.reload()}
              className="min-h-12 rounded-full bg-[#521324] px-6 py-3 text-sm font-extrabold text-white transition hover:bg-[#67182E] focus:outline-none focus:ring-4 focus:ring-[#521324]/20"
            >
              Reload page
            </button>
            <a
              href="/"
              className="inline-flex min-h-12 items-center justify-center rounded-full border border-[#D8CFC4] bg-white px-6 py-3 text-sm font-extrabold text-[#521324] transition hover:border-[#521324]/40 focus:outline-none focus:ring-4 focus:ring-[#521324]/15"
            >
              Go home
            </a>
          </div>
        </section>
      </main>
    );
  }
}
