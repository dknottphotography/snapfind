// Cover / DP image that never cuts heads.
//
// Landscape photos dropped into square or short-wide cover slots used
// to lose faces: plain object-cover centre-crops the top and bottom
// (album strip) or the sides (square DP/avatar). Two safe modes:
//
//  fit="contain" (default) — the WHOLE photo is shown, letterboxed
//    over a blurred, scaled copy of itself, so a landscape frame in a
//    square/short slot stays complete with no cut heads or bodies.
//  fit="cover-top" — fills the slot but anchors the crop to the top
//    (object-position: center 18%), for round avatars and full-screen
//    heroes where letterboxing would look empty; heads stay in frame.
//
// onError / fallbackSrc keep the existing broken-preview behaviour:
// swap to the fallback once, otherwise hide (initials/gradient behind
// shows through).
export default function CoverImage({
  src,
  alt = "",
  fit = "cover-top",
  naturalClassName = "max-h-[72vh] max-w-[calc(100vw-40px)] sm:max-h-[78vh] sm:max-w-[min(1036px,calc(100vw-64px))]",
  fallbackSrc = null,
  className = "",
  onError = null,
}) {
  if (!src) return null;
  const handleError = (e) => {
    const img = e.currentTarget;
    if (fallbackSrc && img.dataset.fellBack !== "1" && img.src !== fallbackSrc) {
      img.dataset.fellBack = "1";
      img.src = fallbackSrc;
      // Point the blurred backdrop at the fallback too.
      const bg = img.parentElement?.querySelector("[data-cover-bg]");
      if (bg) bg.src = fallbackSrc;
      return;
    }
    if (onError) onError(e);
    else if (img.parentElement) img.parentElement.style.display = "none";
  };

  if (fit === "natural") {
    // Container shrink-wraps the photo: natural aspect, whole image,
    // no crop and no background bars. Height capped so a tall portrait
    // DP does not fill the whole screen; width follows the aspect.
    return (
      <img
        src={src}
        alt={alt}
        loading="lazy" decoding="async"
        onError={handleError}
        className={`block h-auto w-auto ${naturalClassName} ${className}`}
      />
    );
  }

  if (fit === "cover-top") {
    return (
      <img
        src={src}
        alt={alt}
        loading="lazy" decoding="async"
        onError={handleError}
        className={`absolute inset-0 h-full w-full object-cover object-[center_18%] ${className}`}
      />
    );
  }

  return (
    <span className={`absolute inset-0 block overflow-hidden ${className}`} aria-hidden={alt ? undefined : true}>
      {/* blurred fill so letterbox bars match the photo */}
      <img
        data-cover-bg=""
        src={src}
        alt=""
        aria-hidden="true"
        loading="lazy" decoding="async"
        onError={(e) => { e.currentTarget.style.display = "none"; }}
        className="absolute inset-0 h-full w-full scale-125 object-cover object-[center_18%] blur-xl"
      />
      <span aria-hidden="true" className="absolute inset-0 bg-[rgba(23,18,20,0.18)]" />
      <img
        src={src}
        alt={alt}
        loading="lazy" decoding="async"
        onError={handleError}
        className="absolute inset-0 h-full w-full object-contain object-center"
      />
    </span>
  );
}
