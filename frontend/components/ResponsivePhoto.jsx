// Responsive derivative image: WebP first, JPEG fallback.
//
// New/reprocessed photos carry 400px thumb + 900px preview in both
// formats. <picture> lets WebP-capable browsers take the smaller
// copy while older browsers keep the exact JPEG they use today.
// srcSet/sizes let the browser pick thumb vs preview for the tile
// width/DPR instead of always downloading the 900px preview.
export default function ResponsivePhoto({
  item,
  alt = "",
  className = "",
  pictureClassName = "block",
  sizes = "(max-width: 640px) 50vw, (max-width: 1024px) 33vw, 400px",
  priority = false,
  width,
  height,
  style,
  onLoad,
  onError,
  onClick,
  onKeyDown,
  tabIndex,
  role,
  ariaLabel,
  ariaPressed,
}) {
  const thumb = item?.thumb_url || "";
  const display = item?.display_url || item?.preview_url || "";
  const src = thumb || display || item?.url || "";
  if (!src) return null;
  const jpegSrcSet = [
    thumb ? `${thumb} 400w` : "",
    display && display !== thumb ? `${display} 900w` : "",
  ].filter(Boolean).join(", ");
  const webpSrcSet = [
    item?.thumb_webp_url ? `${item.thumb_webp_url} 400w` : "",
    item?.display_webp_url ? `${item.display_webp_url} 900w` : "",
  ].filter(Boolean).join(", ");
  return (
    <picture className={pictureClassName}>
      {webpSrcSet ? (
        <source type="image/webp" srcSet={webpSrcSet} sizes={sizes} />
      ) : null}
      <img
        src={src}
        srcSet={jpegSrcSet || undefined}
        sizes={jpegSrcSet ? sizes : undefined}
        alt={alt}
        width={width}
        height={height}
        style={style}
        onLoad={onLoad}
        onError={onError}
        onClick={onClick}
        onKeyDown={onKeyDown}
        tabIndex={tabIndex}
        role={role}
        aria-label={ariaLabel}
        aria-pressed={ariaPressed}
        className={className}
        loading={priority ? "eager" : "lazy"}
        fetchPriority={priority ? "high" : "auto"}
        decoding="async"
      />
    </picture>
  );
}
