"""Couple's gallery — permanent photo/video storage on Cloudinary.

The couple's photos and videos must stay forever. Local disk on a free host
is wiped on restart, so gallery uploads go to the CLIENT's Cloudinary
account via an UNSIGNED upload preset:

  * No API key / API secret anywhere in code or env.
  * The client creates the preset (Settings -> Upload -> Add upload preset,
    Signing mode: Unsigned) and sets CLOUDINARY_CLOUD_NAME +
    CLOUDINARY_UPLOAD_PRESET on the backend.
  * Photos upload as image resources, videos as video resources.

If Cloudinary is not configured, uploads are rejected with a clear error —
gallery media is never silently stored on local disk (permanence is the
whole point of the gallery).
"""
import cloudinary
import cloudinary.uploader
import cloudinary.utils

IMAGE_EXTS = {"png", "jpg", "jpeg", "webp", "gif"}
VIDEO_EXTS = {"mp4", "mov", "webm", "m4v"}

# Max single-file size for gallery uploads (MB). Cloudinary's free plan
# caps uploads well above this; the request is also bounded by
# MAX_CONTENT_LENGTH in config.
MAX_GALLERY_FILE_MB = 100


class GalleryStorageError(Exception):
    """Raised when a gallery upload/delete cannot be completed."""


def _cloud_name() -> str:
    return (cloudinary.config().cloud_name or "").strip()


def configured(cloud_name: str = "", upload_preset: str = "") -> bool:
    """True when the unsigned-preset upload path is usable."""
    return bool((cloud_name or "").strip() and (upload_preset or "").strip())


def init(cloud_name: str, upload_preset: str) -> None:
    """Point the SDK at the client's cloud (no secret — unsigned uploads)."""
    cloudinary.config(cloud_name=(cloud_name or "").strip())


def upload_media(file_storage, media_type: str, folder: str,
                 upload_preset: str) -> dict:
    """Upload one photo/video to Cloudinary via the unsigned preset.

    `file_storage` is a Flask/Werkzeug FileStorage. Returns
    {"url": secure_url, "public_id": public_id}.
    Raises GalleryStorageError with a human-readable message on failure.
    """
    resource_type = "video" if media_type == "video" else "image"
    try:
        # unsigned_upload: no api_key / api_secret needed — the preset alone
        # authorizes the upload. (Plain uploader.upload() is the SIGNED
        # path and raises "Must supply api_key".)
        result = cloudinary.uploader.unsigned_upload(
            file_storage,
            upload_preset,
            resource_type=resource_type,
            folder=folder or None,
        )
    except Exception as exc:  # Cloudinary API errors, network errors, ...
        msg = str(exc)
        raise GalleryStorageError(
            "Cloudinary upload failed: " + (msg or "unknown error")
            + ". Check the upload preset in the client's Cloudinary account."
        ) from exc
    url = result.get("secure_url")
    public_id = result.get("public_id")
    if not url or not public_id:
        raise GalleryStorageError(
            "Cloudinary upload failed: unexpected response from Cloudinary."
        )
    return {"url": url, "public_id": public_id}


def delete_media(public_id: str, media_type: str) -> bool:
    """Best-effort delete of one Cloudinary asset. Returns True on success."""
    if not public_id:
        return False
    try:
        result = cloudinary.uploader.destroy(
            public_id,
            resource_type="video" if media_type == "video" else "image",
            invalidate=True,
        )
        return result.get("result") in ("ok", "not found")
    except Exception:
        return False


# ------------------------------------------------------------- watermark
# Small DKNOTT logo in the bottom-left corner of every delivered photo
# (approved by the owner 2026-11-10; moved from top-left to bottom-left
# 2026-11-11). Two transparent variants of the logo live in this same
# cloud; the backend picks per photo by the brightness of the corner the
# logo will sit on: white logo on a dark corner, black logo on a bright
# one. The stored originals are never modified — the overlay exists only
# in delivery URLs.
WATERMARK_LOGOS = {
    "white": "snapfind:branding:dknott-logo-white",
    "black": "snapfind:branding:dknott-logo-black",
}
# Mean luminance (0-255) of the bottom-left corner at/above which the
# black logo reads better than the white one.
WATERMARK_BRIGHT_THRESHOLD = 150
# Logo width as a percent of the photo width. The admin can resize the
# logo per photo (or for a whole gallery) between MIN and MAX; NULL in
# the database means the standard size.
WATERMARK_SIZE_DEFAULT = 9
WATERMARK_SIZE_MIN = 5
WATERMARK_SIZE_MAX = 25


def _watermark_steps(variant: str, size=None) -> list:
    """Overlay transformation steps for one watermark variant (or none)."""
    logo = WATERMARK_LOGOS.get(variant or "")
    if not logo:
        return []
    try:
        pct = float(size) if size is not None else WATERMARK_SIZE_DEFAULT
    except (TypeError, ValueError):
        pct = WATERMARK_SIZE_DEFAULT
    pct = max(WATERMARK_SIZE_MIN, min(WATERMARK_SIZE_MAX, pct))
    return [
        {"overlay": logo, "width": pct / 100, "flags": "relative", "opacity": 85},
        {"flags": "layer_apply", "gravity": "south_west", "x": 18, "y": 18},
    ]


def corner_variant(image_bytes: bytes) -> str:
    """Pick the watermark colour for a photo from its raw bytes.

    Looks at the bottom-left patch where the logo will sit and returns
    "black" when that patch is bright, "white" when it is dark.
    Falls back to "white" if the bytes cannot be decoded.
    """
    try:
        import io

        from PIL import Image

        img = Image.open(io.BytesIO(image_bytes)).convert("L")
        w, h = img.size
        side = max(8, int(w * 0.16))
        patch = img.crop((0, h - min(h, side), min(w, side), h)).resize((24, 24))
        mean = sum(patch.getdata()) / (24 * 24)
        return "black" if mean >= WATERMARK_BRIGHT_THRESHOLD else "white"
    except Exception:
        return "white"


def variant_for_public_id(public_id: str) -> str:
    """Pick the watermark colour for an already-uploaded photo.

    Fetches a tiny derivative of the stored image and inspects its
    corner. Raises on network/decode failure so the caller can leave
    the photo's stored variant unset and retry later.
    """
    import urllib.request

    url, _ = cloudinary.utils.cloudinary_url(
        public_id, resource_type="image", format="jpg", secure=True,
        transformation=[{"width": 200, "crop": "scale"}],
    )
    with urllib.request.urlopen(url, timeout=10) as resp:  # noqa: S310
        data = resp.read()
    variant = corner_variant(data)
    # corner_variant swallows decode errors and answers "white"; make
    # sure the bytes really were an image before trusting the answer.
    import io

    from PIL import Image

    Image.open(io.BytesIO(data)).verify()
    return variant


def display_url(public_id: str, media_type: str, variant: str = None,
                size=None) -> str:
    """Grid-friendly URL: a resized image, or the video's first-frame poster."""
    if media_type == "video":
        url, _ = cloudinary.utils.cloudinary_url(
            public_id, resource_type="video", format="jpg", secure=True,
        )
        return url
    steps = [{"width": 900, "height": 900, "crop": "limit"}]
    steps += _watermark_steps(variant, size)
    url, _ = cloudinary.utils.cloudinary_url(
        public_id, resource_type="image", secure=True, transformation=steps,
    )
    return url


def full_url(public_id: str, variant: str = None, size=None) -> str:
    """Full-size image URL (lightbox / original view), watermarked."""
    steps = _watermark_steps(variant, size)
    kwargs = {"resource_type": "image", "secure": True}
    if steps:
        kwargs["transformation"] = steps
    url, _ = cloudinary.utils.cloudinary_url(public_id, **kwargs)
    return url


def download_url(public_id: str, media_type: str, variant: str = None,
                 size=None) -> str:
    """URL that forces a download (fl_attachment) instead of opening inline."""
    kwargs = {
        "resource_type": "video" if media_type == "video" else "image",
        "flags": "attachment",
        "secure": True,
    }
    if media_type != "video":
        steps = _watermark_steps(variant, size)
        if steps:
            kwargs["transformation"] = steps
    url, _ = cloudinary.utils.cloudinary_url(public_id, **kwargs)
    return url
