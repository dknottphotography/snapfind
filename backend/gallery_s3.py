"""Couple's gallery — permanent photo/video storage on Amazon S3.

Preferred gallery storage (2026-12-18): uploads go to the client's
PRIVATE S3 bucket (bucket `dknott-moments-media`, created in Sydney
ap-southeast-2 first; a Mumbai migration is planned later, so bucket and
region are env-driven — never hard-code them).

Layout inside the bucket:

    originals/galleries/<slug>/[<folder>/]<uuid>-<filename>
    previews/galleries/<slug>/[<folder>/]<uuid>-<stem>-preview.jpg
    previews/galleries/<slug>/[<folder>/]<uuid>-<stem>-full.jpg
    previews/galleries/<slug>/[<folder>/]<uuid>-<stem>-thumb.jpg  (400px grid)
    previews/galleries/<slug>/[<folder>/]<uuid>-<stem>-poster.jpg  (video)

The `originals/` prefix is deliberate: a lifecycle rule can move it to
S3 Glacier Instant Retrieval after ~30 days while `previews/` stays in
S3 Standard so galleries always open instantly.

Photos are delivered watermarked (DKNOTT logo, bottom-left — same policy
as the Cloudinary path): a max-900x900 display copy and a full-size
watermarked copy are generated at upload time with Pillow. The clean
original is stored but NEVER exposed in a URL. Videos are delivered as
the original file, with an ffmpeg poster frame as the preview when
ffmpeg is available.

Delivery is via presigned GET URLs (default 1 h; admin clean
originals 15 min). The bucket itself stays fully private
(Block Public Access on); nothing here makes an object public.

Config (env only, secrets never logged):
    AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY,
    AWS_REGION (default ap-southeast-2),
    S3_BUCKET (or MOMENTS_S3_BUCKET)

Pure AWS since 2026-12-18: in Lambda the execution role supplies
credentials; locally AWS_ACCESS_KEY_ID/AWS_SECRET_ACCESS_KEY may be set.
"""
import hashlib
import io
import json
import mimetypes
import os
import re
import shutil
import subprocess
import tempfile
import time
import uuid
from urllib.parse import quote

from observability import log_exception

IMAGE_EXTS = {"png", "jpg", "jpeg", "webp", "gif"}
VIDEO_EXTS = {"mp4", "mov", "webm", "m4v"}
WATERMARK_SIZE_DEFAULT = 9
WATERMARK_SIZE_MIN = 5
WATERMARK_SIZE_MAX = 25
WATERMARK_BRIGHT_THRESHOLD = 150
# Retained only for test-only logo visibility helpers; production
# processing performs no existing-logo detection.
LOGO_VERIFIED_SCORE = 0.44
LOGO_ADDED_VERIFY_SCORE = 0.30


def normalize_logo_state(has_logo=False, logo_score=0,
                         logo_needs_review=False):
    """Legacy logo-detection fields are compatibility-only.

    Existing-logo detection was removed: photographer choice alone
    decides printing (Apply ON/OFF, Add logo, Logo OFF). Old rows
    may carry has_logo/score/review values; payloads always report
    them cleared so no match/existing/needs-review label can show.
    Pure/read-only: no bulk migration or reprocess."""
    return {
        "has_logo": False,
        "logo_verified": False,
        "logo_stale": False,
        "logo_score": 0.0,
        "logo_needs_review": False,
    }


LOGO_STATE_VERSION = 1


def desired_watermark(media) -> bool:
    """Photographer choice only: manual force/none wins, else the
    upload Apply ON/OFF choice (legacy default ON)."""
    override = getattr(media, "logo_override", "") or ""
    if override == "force":
        return True
    if override == "none":
        return False
    return getattr(media, "wm_apply", True) is not False


def logo_repair_needed(media) -> bool:
    """True when Logo ON/OFF state cannot be trusted for the
    delivered derivative: legacy row (no printed-state metadata,
    derivative may have been detection-skipped) or desired choice
    differs from what generation last printed. No detection."""
    if (getattr(media, "media_type", "photo") or "photo") != "photo":
        return False
    if (getattr(media, "status", "ready") or "ready") != "ready":
        return False
    if int(getattr(media, "wm_state_version", 0) or 0) < LOGO_STATE_VERSION:
        return True
    return bool(getattr(media, "wm_printed", False)) != desired_watermark(media)


def _versioned_key(key, version):
    if not key:
        return key
    base = re.sub(r"-v\d+(\.[^./]+)$", r"\1", key)
    stem, dot, ext = base.rpartition(".")
    return f"{stem}-v{int(version)}{dot}{ext}" if dot else f"{base}-v{int(version)}"


def stamp_derivative_state(media, printed):
    """Record printed truth + bump derivative version, rotating
    preview/full/thumb keys so browsers/CDN can never serve the
    stale derivative under the old URL. Returns old keys to delete
    after the new objects are safely put."""
    version = int(getattr(media, "derivative_version", 0) or 0) + 1
    old = [getattr(media, "s3_preview_key", None),
           getattr(media, "s3_full_key", None),
           getattr(media, "s3_thumb_key", None),
           getattr(media, "s3_preview_webp_key", None),
           getattr(media, "s3_thumb_webp_key", None)]
    media.derivative_version = version
    media.wm_printed = bool(printed)
    media.wm_state_version = LOGO_STATE_VERSION
    if media.s3_preview_key:
        media.s3_preview_key = _versioned_key(media.s3_preview_key, version)
    if media.s3_full_key:
        media.s3_full_key = _versioned_key(media.s3_full_key, version)
    if getattr(media, "s3_thumb_key", None):
        media.s3_thumb_key = _versioned_key(media.s3_thumb_key, version)
    if getattr(media, "s3_preview_webp_key", None):
        media.s3_preview_webp_key = _versioned_key(
            media.s3_preview_webp_key, version)
    if getattr(media, "s3_thumb_webp_key", None):
        media.s3_thumb_webp_key = _versioned_key(
            media.s3_thumb_webp_key, version)
    return [k for k in old if k and k not in (
        media.s3_preview_key, media.s3_full_key,
        getattr(media, "s3_thumb_key", None),
        getattr(media, "s3_preview_webp_key", None),
        getattr(media, "s3_thumb_webp_key", None))]


def delete_keys_best_effort(keys):
    for key in keys or []:
        try:
            get_client().delete_object(Bucket=bucket_name(), Key=key)
        except Exception:
            pass


# Upload caps: photos are decoded in Lambda memory, so they get a far
# tighter cap than videos (streamed / poster-only). Env-tunable.
MAX_PHOTO_MB = int(os.environ.get("MAX_PHOTO_MB", "100"))
MAX_VIDEO_MB = int(os.environ.get("MAX_VIDEO_MB", "2048"))
# Decompression-bomb guard: reject before full decode above this many
# pixels (100 MP covers pro wedding bodies with headroom).
MAX_IMAGE_PIXELS = int(os.environ.get("MAX_IMAGE_PIXELS", "100000000"))
MAX_IMAGE_DIMENSION = int(os.environ.get("MAX_IMAGE_DIMENSION", "30000"))
# Extreme aspect ratios (e.g. 640x30000) blow up grid/loop processing
# long before the pixel cap bites; real panoramas are far below this.
MAX_IMAGE_ASPECT = float(os.environ.get("MAX_IMAGE_ASPECT", "100"))


def max_bytes_for(media_type: str) -> int:
    mb = MAX_VIDEO_MB if media_type == "video" else MAX_PHOTO_MB
    return mb * 1024 * 1024


def magic_matches(data: bytes, filename: str) -> bool:
    """Magic-byte check that file content matches its extension, so a
    polyglot/HTML/script payload cannot be stored as an image/video."""
    if not data:
        return False
    ext = os.path.splitext(filename or "")[1].lstrip(".").lower()
    head = bytes(data[:16])
    if ext in ("jpg", "jpeg"):
        return head.startswith(b"\xff\xd8\xff")
    if ext == "png":
        return head.startswith(b"\x89PNG\r\n\x1a\n")
    if ext == "gif":
        return head.startswith((b"GIF87a", b"GIF89a"))
    if ext == "webp":
        return head[:4] == b"RIFF" and head[8:12] == b"WEBP"
    if ext in ("mp4", "mov", "m4v"):
        return len(head) >= 8 and head[4:8] == b"ftyp"
    if ext == "webm":
        return head.startswith(b"\x1a\x45\xdf\xa3")
    return False


def check_image_pixels(img) -> None:
    """Raise GalleryStorageError if a Pillow image exceeds pixel /
    dimension caps. Call after Image.open (header only), before load."""
    try:
        w, h = img.size
    except Exception:
        return
    if w > MAX_IMAGE_DIMENSION or h > MAX_IMAGE_DIMENSION \
            or w * h > MAX_IMAGE_PIXELS \
            or max(w, h) > MAX_IMAGE_ASPECT * max(1, min(w, h)):
        raise GalleryStorageError(
            "This photo is too large to process "
            f"({w}x{h}); please export it at a smaller size.",
            error_code="too_large_pixels", permanent=True)


def open_image_checked(image_bytes: bytes, allow_truncated=False):
    """Image.open + pixel cap + load, with Pillow's own bomb guard set.

    allow_truncated salvages a JPEG whose final bytes are missing
    (interrupted camera/card export): Pillow fills the missing tail
    instead of failing the whole wedding photo. Header/pixel caps
    still apply before decode."""
    from PIL import Image, ImageFile
    Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
    img = Image.open(io.BytesIO(image_bytes))
    check_image_pixels(img)
    if allow_truncated and img.format == "JPEG":
        old = ImageFile.LOAD_TRUNCATED_IMAGES
        ImageFile.LOAD_TRUNCATED_IMAGES = True
        try:
            img.load()
        finally:
            ImageFile.LOAD_TRUNCATED_IMAGES = old
    else:
        img.load()
    return img


def valid_sha256(value) -> bool:
    return bool(re.fullmatch(r"[0-9a-f]{64}", str(value or "").lower()))


def valid_perceptual_hash(value) -> bool:
    return bool(re.fullmatch(r"[0-9a-f]{16}", str(value or "").lower()))


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data or b"").hexdigest()


def perceptual_hash_image(img) -> str:
    """64-bit dHash (9x8 grayscale gradient), hex encoded.

    Conservative duplicate/similar signal: resized/recompressed
    copies stay close; unrelated wedding poses normally differ by
    many bits. Orientation must already be normalized by caller."""
    try:
        from PIL import Image
        gray = img.convert("L").resize((9, 8), Image.LANCZOS)
        px = list(gray.getdata())
        bits = 0
        for row in range(8):
            base = row * 9
            for col in range(8):
                bits = (bits << 1) | (1 if px[base + col] > px[base + col + 1] else 0)
        return f"{bits:016x}"
    except Exception:
        return ""


def perceptual_hash_bytes(data: bytes) -> str:
    try:
        from PIL import ImageOps
        img = ImageOps.exif_transpose(
            open_image_checked(data, allow_truncated=True))
        return perceptual_hash_image(img)
    except Exception:
        return ""


def perceptual_distance(a: str, b: str):
    if not valid_perceptual_hash(a) or not valid_perceptual_hash(b):
        return None
    return bin(int(a, 16) ^ int(b, 16)).count("1")


def object_sha256(key: str) -> str:
    """Streaming SHA-256 of an S3 object; '' on any failure."""
    if not key or not configured():
        return ""
    try:
        body = get_client().get_object(
            Bucket=bucket_name(), Key=key)["Body"]
        digest = hashlib.sha256()
        chunks = body.iter_chunks(1024 * 1024) \
            if hasattr(body, "iter_chunks") else None
        if chunks is not None:
            for chunk in chunks:
                if chunk:
                    digest.update(chunk)
        else:
            while True:
                chunk = body.read(1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
        return digest.hexdigest()
    except Exception:
        return ""


def file_sha256(path: str) -> str:
    try:
        digest = hashlib.sha256()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except Exception:
        return ""


def stored_object_hashes(key: str, media_type: str):
    """Actual hashes from stored bytes. Photos return SHA+dHash;
    videos return streaming SHA only."""
    if media_type == "photo":
        try:
            data = get_client().get_object(
                Bucket=bucket_name(), Key=key)["Body"].read()
        except Exception:
            return "", ""
        return sha256_bytes(data), perceptual_hash_bytes(data)
    return object_sha256(key), ""


class GalleryStorageError(Exception):
    """Raised when a gallery upload/delete cannot be completed.

    ``permanent`` is True only when retrying can never help
    (corrupt bytes, oversize, wrong type, missing original).
    Transient failures (MemoryError, OSError, S3 5xx/throttling)
    must stay retryable and must NEVER trigger deletion of the
    original (audit C-01/P-02, 28 Dec 2026)."""

    def __init__(self, message, error_code=None, permanent=False):
        super().__init__(message)
        self.error_code = error_code
        self.permanent = bool(permanent)


def corner_variant(image_bytes: bytes = b"", position: str = "left", img=None) -> str:
    """Watermark colour from the photo's bottom-left corner.

    Black logo on a bright corner, white on a dark one; white on any
    decode failure. (Moved here from the retired Cloudinary module.)
    """
    try:
        if img is None:
            img = open_image_checked(image_bytes, allow_truncated=True)
        w, h = img.size
        side = max(8, int(w * 0.16))
        x0 = max(0, w - side) if position == "right" else 0
        # Crop the corner BEFORE resizing: copying + thumbnailing a
        # 45-100MP frame just to average 24x24 pixels wasted
        # 0.1-0.3s and a full-frame copy per photo.
        patch = img.crop((x0, h - min(h, side), min(w, x0 + side), h))
        patch = patch.convert("L").resize((24, 24))
        mean = sum(patch.getdata()) / (24 * 24)
        return "black" if mean >= WATERMARK_BRIGHT_THRESHOLD else "white"
    except Exception:
        return "white"

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ASSETS_DIR = os.path.join(BASE_DIR, "assets")
LOGO_FILES = {
    "white": os.path.join(ASSETS_DIR, "dknott-logo-white.png"),
    "black": os.path.join(ASSETS_DIR, "dknott-logo-black.png"),
}

DEFAULT_REGION = "ap-southeast-2"
PRESIGN_EXPIRY_SECONDS = 60 * 60  # 1 h guest/admin; clean_url uses 15 min
PREVIEW_MAX = (900, 900)
THUMB_MAX = (400, 400)  # masonry grid tile; preview stays 900px
THUMB_QUALITY = 80
JPEG_QUALITY = 88
WEBP_PREVIEW_QUALITY = 82
WEBP_THUMB_QUALITY = 80
WATERMARK_OPACITY = 0.85  # legacy/default when no per-photo opacity
WATERMARK_OPACITY_MIN = 0.10
WATERMARK_OPACITY_MAX = 1.0

# Test hook: tests inject a fake client here instead of talking to AWS.
_client_override = None
_client_cache = None
_client_cache_key = None


# ------------------------------------------------------------------ config
def bucket_name() -> str:
    return (
        os.environ.get("S3_BUCKET")
        or os.environ.get("MOMENTS_S3_BUCKET")
        or ""
    ).strip()


def region() -> str:
    return (os.environ.get("AWS_REGION") or DEFAULT_REGION).strip() or DEFAULT_REGION


def configured() -> bool:
    """True when a bucket is set and credentials can be resolved.

    Lambda injects AWS_ACCESS_KEY_ID/SECRET (execution role) into the
    environment; locally they may be set explicitly. A test client
    override also counts.
    """
    if not bucket_name():
        return False
    if _client_override is not None:
        return True
    return bool(
        (os.environ.get("AWS_ACCESS_KEY_ID") or "").strip()
        or os.environ.get("AWS_LAMBDA_FUNCTION_NAME")
    )


def storage_info() -> dict:
    """Non-secret storage info for /api/health. Never includes keys."""
    return {"s3_bucket": bucket_name() or None, "s3_region": region()}


def health_check() -> bool:
    """Cheap readiness probe using existing ListBucket permission.

    Lists at most one key under branding/ (an allowed prefix in the
    Lambda policy). This proves bucket reachability + credentials
    without HeadBucket/Describe permissions or reading photo data.
    """
    if not configured():
        return False
    client = get_client()
    list_objects = getattr(client, "list_objects_v2", None)
    if list_objects is None:
        # Injected test doubles may model only object operations.
        return _client_override is not None
    list_objects(Bucket=bucket_name(), Prefix="branding/", MaxKeys=1)
    return True


def set_client_for_tests(client) -> None:
    """Inject a fake boto3 S3 client (tests only); pass None to clear."""
    global _client_override
    _client_override = client


def get_client():
    """Return a boto3 S3 client built from env (cached per config)."""
    global _client_cache, _client_cache_key
    if _client_override is not None:
        return _client_override
    if not configured():
        raise GalleryStorageError(
            "S3 is not configured. Set S3_BUCKET (and AWS credentials "
            "locally; in Lambda the execution role supplies them)."
        )
    key = (
        os.environ.get("AWS_ACCESS_KEY_ID", ""),
        region(),
        bucket_name(),
    )
    if _client_cache is None or _client_cache_key != key:
        import boto3
        from botocore.config import Config as BotoConfig

        creds = {}
        if (os.environ.get("AWS_ACCESS_KEY_ID") or "").strip() and \
                (os.environ.get("AWS_SECRET_ACCESS_KEY") or "").strip() and \
                not os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
            # Local/dev explicit keys. In Lambda, use the execution
            # role credentials from the default chain instead.
            creds = {
                "aws_access_key_id": os.environ["AWS_ACCESS_KEY_ID"].strip(),
                "aws_secret_access_key": os.environ["AWS_SECRET_ACCESS_KEY"].strip(),
            }
        _client_cache = boto3.client(
            "s3",
            region_name=region(),
            **creds,
            # SigV4 presigned URLs are required in newer regions and are
            # the safe default everywhere.
            config=BotoConfig(
                signature_version="s3v4", connect_timeout=3,
                read_timeout=10,
                retries={"max_attempts": 3, "mode": "standard"}),
        )
        _client_cache_key = key
    return _client_cache


# ------------------------------------------------------------------ helpers
def _safe_filename(filename: str) -> str:
    name = os.path.basename((filename or "file").strip()) or "file"
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-.")
    return name[:120] or "file"


def _safe_segment(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (value or "").lower()).strip("-")[:60]


# Server-side upload allowlist: extension -> the ONLY Content-Type a
# presigned PUT for that extension may carry (client-supplied types
# are ignored, so text/html can never be stored under a .jpg name).
# Matches IMAGE_EXTS/VIDEO_EXTS + event JPEG/PNG. HEIC is not listed:
# Pillow here cannot decode it, so it was never a supported upload.
UPLOAD_CONTENT_TYPES = {
    "jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png",
    "webp": "image/webp", "gif": "image/gif",
    "mp4": "video/mp4", "mov": "video/quicktime",
    "webm": "video/webm", "m4v": "video/x-m4v",
}


def content_type_for(filename: str):
    """Allowlisted Content-Type for an upload filename, else None."""
    ext = os.path.splitext(filename or "")[1].lstrip(".").lower()
    return UPLOAD_CONTENT_TYPES.get(ext)


def _content_type(filename: str, default="application/octet-stream") -> str:
    return content_type_for(filename) or \
        mimetypes.guess_type(filename)[0] or default


def clamp_opacity(opacity) -> float:
    """Per-photo watermark opacity fraction; None/invalid = default."""
    try:
        value = float(opacity) if opacity is not None else WATERMARK_OPACITY
    except (TypeError, ValueError):
        value = WATERMARK_OPACITY
    if value != value:  # NaN
        value = WATERMARK_OPACITY
    return max(WATERMARK_OPACITY_MIN, min(WATERMARK_OPACITY_MAX, value))


def _clamp_size(size) -> float:
    try:
        pct = float(size) if size is not None else WATERMARK_SIZE_DEFAULT
    except (TypeError, ValueError):
        pct = WATERMARK_SIZE_DEFAULT
    return max(WATERMARK_SIZE_MIN, min(WATERMARK_SIZE_MAX, pct))


def _put_bytes(client, key: str, data: bytes, content_type: str,
               tier: str = "") -> None:
    # Tier tag lets a lifecycle rule treat previews (stay Standard),
    # full-size copies and originals (Glacier Instant after ~30 days)
    # differently even though they share the previews/ prefix.
    kwargs = {}
    if tier:
        kwargs["Tagging"] = f"moments-tier={tier}"
    # Versioned derivative keys are immutable by construction (a
    # regeneration rotates -vN), so browsers/CDN may cache them for
    # a year. Unversioned legacy/regenerate-in-place keys keep the
    # short presigned response cache only.
    if tier in ("preview", "full") and "-v" in key:
        kwargs["CacheControl"] = "private, max-age=31536000, immutable"
    client.put_object(
        Bucket=bucket_name(), Key=key, Body=data,
        ContentType=content_type, **kwargs,
    )


def _delete_keys_best_effort(client, keys) -> None:
    for key in keys:
        if not key:
            continue
        try:
            client.delete_object(Bucket=bucket_name(), Key=key)
        except Exception:
            pass


# ------------------------------------------------------------- watermarking
_LOGO_IMAGE_CACHE = {}


def _load_logo(variant: str, custom_bytes=None):
    """Logo image, cached: full-frame detection asks for many mask
    sizes and reopening the PNG each time is slow and can stall on
    unclosed file handles. Callers resize before mutating."""
    import hashlib
    import io

    from PIL import Image

    key = (variant, hashlib.sha256(custom_bytes).hexdigest()[:16]
           if custom_bytes else "")
    hit = _LOGO_IMAGE_CACHE.get(key)
    if hit is not None:
        return hit
    logo = None
    if custom_bytes:
        try:
            with Image.open(io.BytesIO(custom_bytes)) as im:
                logo = im.convert("RGBA")
        except Exception:
            logo = None  # fall through to built-in logo
    if logo is None:
        path = LOGO_FILES.get(variant) or LOGO_FILES["white"]
        if os.path.exists(path):
            with Image.open(path) as im:
                logo = im.convert("RGBA")
        else:
            # Deployed zip may not carry the PNG files (binary
            # assets); logos are embedded base64 in logo_assets.py.
            import base64

            import logo_assets

            b64 = (logo_assets.BLACK_LOGO_PNG_B64 if variant == "black"
                   else logo_assets.WHITE_LOGO_PNG_B64)
            with Image.open(io.BytesIO(base64.b64decode(b64))) as im:
                logo = im.convert("RGBA")
    if len(_LOGO_IMAGE_CACHE) < 16:
        _LOGO_IMAGE_CACHE[key] = logo
    return logo


def _apply_watermark(img, variant: str, size=None, position="left", logo_bytes=None, opacity=None):
    """Paste the DKNOTT logo bottom-left on an RGB Pillow image (in place)."""
    from PIL import Image

    w, h = img.size
    pct = _clamp_size(size)
    logo_w = max(1, int(round(w * pct / 100.0)))
    logo = _load_logo(variant, logo_bytes)
    logo_h = max(1, int(round(logo.height * logo_w / logo.width)))
    logo = logo.resize((logo_w, logo_h), Image.LANCZOS)
    alpha_scale = clamp_opacity(opacity)
    if alpha_scale < 1:
        alpha = logo.getchannel("A").point(
            lambda a: int(a * alpha_scale)
        )
        logo.putalpha(alpha)
    # ~18 px margin on a ~1200 px-wide image, scaled with width so the
    # logo keeps the same visual inset at preview and full size.
    margin = max(10, int(round(w * 0.015)))
    x = max(0, w - logo_w - margin) if position == "right" else margin
    y = max(0, h - logo_h - margin)
    img.paste(logo, (x, y), logo)
    return img


def _to_rgb(img):
    from PIL import Image

    if img.mode in ("RGBA", "LA", "P"):
        img = img.convert("RGBA")
        background = Image.new("RGB", img.size, (255, 255, 255))
        background.paste(img, mask=img.getchannel("A"))
        return background
    return img if img.mode == "RGB" else img.convert("RGB")


EDIT_ASPECTS = {"free": None, "1:1": 1.0, "4:3": 4/3, "3:2": 3/2, "16:9": 16/9}
FILTER_PRESETS = ("original", "vivid", "warm", "cool", "bw", "sepia",
                  "fade", "golden", "rose", "moody")


def normalize_edit(edit) -> dict:
    """Validate/clamp edit params; {} = no edit."""
    if not isinstance(edit, dict) or not edit:
        return {}
    aspect = edit.get("aspect") if edit.get("aspect") in EDIT_ASPECTS else "free"
    def clamp(key, default, lo, hi):
        try:
            return max(lo, min(hi, float(edit.get(key, default))))
        except (TypeError, ValueError):
            return default
    try:
        rotate = int(edit.get("rotate") or 0) % 360 \
            if not isinstance(edit.get("rotate"), bool) else 0
    except (TypeError, ValueError):
        rotate = 0
    if rotate not in (0, 90, 180, 270):
        rotate = 0
    crop = None
    raw_crop = edit.get("crop")
    if isinstance(raw_crop, dict):
        try:
            cx = max(0.0, min(0.98, float(raw_crop.get("x", 0))))
            cy = max(0.0, min(0.98, float(raw_crop.get("y", 0))))
            cw = max(0.02, min(1.0 - cx, float(raw_crop.get("w", 1))))
            ch = max(0.02, min(1.0 - cy, float(raw_crop.get("h", 1))))
            if not (cx <= 0.001 and cy <= 0.001 and cw >= 0.999 and ch >= 0.999):
                crop = {"x": round(cx, 6), "y": round(cy, 6),
                        "w": round(cw, 6), "h": round(ch, 6)}
        except (TypeError, ValueError):
            crop = None
    out = {
        "crop": crop,
        "filter": edit.get("filter") if edit.get("filter") in FILTER_PRESETS else "original",
        "aspect": aspect,
        "zoom": clamp("zoom", 1.0, 1.0, 3.0),
        "pan_x": clamp("pan_x", 0.0, -1.0, 1.0),
        "pan_y": clamp("pan_y", 0.0, -1.0, 1.0),
        "rotate": rotate,
        "brightness": clamp("brightness", 1.0, 0.5, 1.5),
        "contrast": clamp("contrast", 1.0, 0.5, 1.5),
        "saturation": clamp("saturation", 1.0, 0.0, 2.0),
    }
    if (not crop and aspect == "free" and out["zoom"] == 1.0 and rotate == 0
            and out["filter"] == "original"
            and out["brightness"] == out["contrast"] == out["saturation"] == 1.0):
        return {}
    return out


def apply_filter_preset(img, name):
    """Photo filter presets (derivatives only). Channel gains/tints via
    point/split-merge; no numpy needed."""
    if name not in FILTER_PRESETS or name == "original":
        return img
    from PIL import Image, ImageEnhance, ImageOps
    if name == "bw":
        return ImageOps.autocontrast(img.convert("L")).convert("RGB")
    if name == "sepia":
        gray = ImageOps.autocontrast(img.convert("L"))
        return Image.merge("RGB", (
            gray.point(lambda v: min(255, int(v * 1.07))),
            gray.point(lambda v: int(v * 0.88)),
            gray.point(lambda v: int(v * 0.62))))
    gains = {  # (r, g, b, saturation, contrast, brightness)
        "vivid": (1.03, 1.0, 1.03, 1.45, 1.12, 1.02),
        "warm": (1.12, 1.0, 0.86, 1.08, 1.02, 1.02),
        "cool": (0.88, 1.0, 1.14, 1.05, 1.02, 1.0),
        "fade": (1.02, 1.0, 0.98, 0.72, 0.82, 1.08),
        "golden": (1.16, 1.02, 0.74, 1.18, 1.05, 1.04),
        "rose": (1.12, 0.92, 1.0, 1.12, 1.0, 1.03),
        "moody": (0.96, 0.98, 1.04, 0.82, 1.22, 0.88),
    }[name]
    r, g, b = img.split()
    img = Image.merge("RGB", (
        r.point(lambda v: min(255, int(v * gains[0]))),
        g.point(lambda v: min(255, int(v * gains[1]))),
        b.point(lambda v: min(255, int(v * gains[2])))))
    img = ImageEnhance.Color(img).enhance(gains[3])
    img = ImageEnhance.Contrast(img).enhance(gains[4])
    return ImageEnhance.Brightness(img).enhance(gains[5])


def apply_image_edit(img, edit):
    """Crop/zoom/pan/rotate/adjust a PIL image. Original untouched
    (derivatives only). Pan -1..1 shifts crop window within bounds."""
    edit = normalize_edit(edit)
    if not edit:
        return img
    from PIL import Image, ImageEnhance
    # Free phone-gallery crop: normalized rectangle in the
    # EXIF-oriented original. Legacy aspect/zoom/pan edits below
    # remain supported for already-saved photos.
    if edit.get("crop"):
        c = edit["crop"]; w0, h0 = img.size
        left = max(0, min(w0 - 16, int(round(c["x"] * w0))))
        top = max(0, min(h0 - 16, int(round(c["y"] * h0))))
        right = max(left + 16, min(w0, int(round((c["x"] + c["w"]) * w0))))
        bottom = max(top + 16, min(h0, int(round((c["y"] + c["h"]) * h0))))
        img = img.crop((left, top, right, bottom))
    rotate = edit["rotate"]
    if rotate:
        img = img.transpose({90: Image.ROTATE_270, 180: Image.ROTATE_180,
                             270: Image.ROTATE_90}[rotate])
    w, h = img.size
    ratio = EDIT_ASPECTS[edit["aspect"]]
    if ratio:
        if w / h > ratio:
            crop_w, crop_h = int(h * ratio), h
        else:
            crop_w, crop_h = w, int(w / ratio)
    else:
        crop_w, crop_h = w, h
    zoom = edit["zoom"]
    crop_w = max(16, int(crop_w / zoom))
    crop_h = max(16, int(crop_h / zoom))
    max_x, max_y = max(0, w - crop_w), max(0, h - crop_h)
    x = int(max_x * (0.5 + edit["pan_x"] / 2))
    y = int(max_y * (0.5 + edit["pan_y"] / 2))
    img = img.crop((x, y, x + crop_w, y + crop_h))
    img = apply_filter_preset(img, edit.get("filter", "original"))
    if edit["brightness"] != 1.0:
        img = ImageEnhance.Brightness(img).enhance(edit["brightness"])
    if edit["contrast"] != 1.0:
        img = ImageEnhance.Contrast(img).enhance(edit["contrast"])
    if edit["saturation"] != 1.0:
        img = ImageEnhance.Color(img).enhance(edit["saturation"])
    return img


_LOGO_MASK_PTS_CACHE = {}


def _logo_mask_pts(variant, lw, custom_bytes=None, target=170):
    """Sampled (x, y, is_logo) points for a logo mask at width lw,
    cached across invocations in a warm Lambda container."""
    import hashlib
    key = (variant, lw, target,
           hashlib.sha256(custom_bytes).hexdigest()[:16]
           if custom_bytes else "")
    hit = _LOGO_MASK_PTS_CACHE.get(key)
    if hit is not None:
        return hit
    from PIL import Image
    logo = _load_logo(variant, custom_bytes)
    alpha = logo.getchannel("A")
    bbox = alpha.getbbox()
    if not bbox:
        return None
    alpha = alpha.crop(bbox)
    lh = max(6, int(alpha.height * lw / alpha.width))
    mask = alpha.resize((lw, lh), Image.LANCZOS)
    mp = mask.load()
    step = max(1, int((lw * lh / target) ** 0.5))
    pts = [(x, y, mp[x, y] > 220)
           for y in range(0, lh, step) for x in range(0, lw, step)
           if mp[x, y] > 220 or mp[x, y] < 10]
    n_logo = sum(1 for _, _, m in pts if m)
    out = (lh, pts, n_logo) if 8 <= n_logo < len(pts) else None
    if len(_LOGO_MASK_PTS_CACHE) < 128:
        _LOGO_MASK_PTS_CACHE[key] = out
    return out


def _integral(rows, width, height, threshold=None):
    """Summed-area table; threshold=None sums values, else counts
    values above threshold. Lets the full-frame scan score every
    candidate window in O(1) instead of rescanning pixels."""
    table = [[0] * (width + 1)]
    for y in range(height):
        row = rows[y]
        prev = table[y]
        cur = [0] * (width + 1)
        running = 0
        if threshold is None:
            for x in range(width):
                running += row[x]
                cur[x + 1] = prev[x + 1] + running
        else:
            for x in range(width):
                if row[x] > threshold:
                    running += 1
                cur[x + 1] = prev[x + 1] + running
        table.append(cur)
    return table


def _rect_sum(table, x0, y0, x1, y1):
    return (table[y1][x1] - table[y0][x1]
            - table[y1][x0] + table[y0][x0])


def detect_existing_logo(img, logo_bytes_by_variant=None):
    """(detected, score, position) — see detailed variant."""
    d = detect_existing_logo_detailed(img, logo_bytes_by_variant)
    return (d["detected"], d["score"], d["position"])


def detect_existing_logo_detailed(img, logo_bytes_by_variant=None):
    """Full-frame DKNOTT-logo detection, anywhere in the photo.

    New logic (31 Dec 2026): scan the WHOLE image inch by inch —
    top, bottom, sides and centre, at logo widths 4-25% — not only
    the bottom corners/margins the old logic searched. If a logo is
    found the caller skips watermarking and the existing logo is
    preserved exactly; if none is found the caller attaches the
    watermark (dark photo -> light logo, light photo -> dark logo).

    Efficient enough for bulk uploads: the frame is downscaled to
    at most 448x672, colour-aware feature channels are built once
    (white logo = min(R,G,B); black logo = 255-max(R,G,B)), an
    integral image scores every position/scale window in O(1) by
    near-logo-colour density vs its surrounding ring, and only the
    best candidates get exact sampled-template correlation with
    colour/contrast gates. Built-in logos and any custom Logo
    settings logos are both scanned.
    Returns dict {detected, score, position, variant, box} where
    box is relative {x,y,w,h} of the best candidate (or None).
    """
    from PIL import Image
    _miss = {"detected": False, "score": 0.0, "position": None,
             "variant": None, "box": None}
    if img is None:
        return dict(_miss)
    try:
        work = _to_rgb(img)
        scale = min(1.0, 448 / work.width, 672 / work.height)
        if scale < 1.0:
            work = work.resize(
                (max(1, round(work.width * scale)),
                 max(1, round(work.height * scale))),
                Image.LANCZOS, reducing_gap=3.0)
        W, H = work.size
        if W < 40 or H < 40:
            return dict(_miss)
        from PIL import ImageChops
        r_ch, g_ch, b_ch = work.split()[:3]
        channels = {
            "white": ImageChops.darker(ImageChops.darker(r_ch, g_ch), b_ch),
            "black": ImageChops.invert(
                ImageChops.lighter(ImageChops.lighter(r_ch, g_ch), b_ch)),
        }
        feat, hi_tables = {}, {}
        for variant, ch in channels.items():
            data = ch.tobytes()
            rows = [data[y * W:(y + 1) * W] for y in range(H)]
            feat[variant] = rows
            hi_tables[variant] = _integral(rows, W, H, threshold=165)

        templates = []
        for variant in ("white", "black"):
            templates.append((variant, None))
            custom = (logo_bytes_by_variant or {}).get(variant)
            if custom:
                templates.append((variant, custom))

        # ---- candidate windows over the full frame, every scale
        candidates = []  # (quick_score, variant, custom, lw, lh, ox, oy, step)
        for variant, custom in templates:
            table = hi_tables[variant]
            for pct in (4, 5, 6, 7, 8, 9, 10, 11, 13, 15, 17, 20, 23, 25):
                lw = max(14, int(W * pct / 100))
                cached = _logo_mask_pts(variant, lw, custom)
                if not cached:
                    continue
                lh, _pts, _n = cached
                if lw >= W or lh >= H or lh > H * 0.65:
                    continue
                step = max(3, round(lw / 6))
                ring = max(3, lw // 6)
                found = []
                xs = list(range(0, W - lw + 1, step))
                if xs[-1] != W - lw:
                    xs.append(W - lw)
                ys = list(range(0, H - lh + 1, step))
                if ys[-1] != H - lh:
                    ys.append(H - lh)
                area = lw * lh
                for oy in ys:
                    for ox in xs:
                        hi = _rect_sum(table, ox, oy, ox + lw, oy + lh)
                        density = hi / area
                        if density < 0.11:
                            continue
                        rx0, ry0 = max(0, ox - ring), max(0, oy - ring)
                        rx1, ry1 = min(W, ox + lw + ring), min(H, oy + lh + ring)
                        ring_area = (rx1 - rx0) * (ry1 - ry0) - area
                        ring_density = (
                            (_rect_sum(table, rx0, ry0, rx1, ry1) - hi)
                            / ring_area) if ring_area > 0 else 0.0
                        quick = (density - ring_density) + 0.15 * density
                        if quick > 0.045:
                            found.append((quick, ox, oy))
                # Non-max suppression: keep the strongest windows,
                # spaced apart, per template/scale.
                found.sort(reverse=True)
                kept = []
                for quick, ox, oy in found:
                    if any(abs(ox - kx) < lw // 2 and abs(oy - ky) < lh // 2
                           for _q, kx, ky in kept):
                        continue
                    kept.append((quick, ox, oy))
                    if len(kept) >= 4:
                        break
                for quick, ox, oy in kept:
                    candidates.append(
                        (quick, variant, custom, lw, lh, ox, oy, step))
        candidates.sort(key=lambda c: c[0], reverse=True)
        # Cap per variant so a uniformly bright/dark frame cannot
        # crowd out the opposite variant's real logo candidates.
        capped, per_variant = [], {}
        for cand in candidates:
            n = per_variant.get(cand[1], 0)
            if n >= 22:
                continue
            per_variant[cand[1]] = n + 1
            capped.append(cand)
            if len(capped) >= 44:
                break
        candidates = capped

        # ---- exact sampled-template correlation on candidates
        best = (0.0, None, None, None)  # score, position, variant, box

        def exact_score(variant, custom, tw, x0, y0, target=170):
            cached = _logo_mask_pts(variant, tw, custom, target)
            if not cached:
                return 0.0, 0, 0
            th, pts, n_logo = cached
            if tw >= W or th >= H:
                return 0.0, th, n_logo
            x0 = min(max(0, x0), W - tw)
            y0 = min(max(0, y0), H - th)
            grid = feat[variant]
            logo_sum = bg_sum = sumsq = logo_hi = 0
            for x, y, m in pts:
                v = grid[y0 + y][x0 + x]
                sumsq += v * v
                if m:
                    logo_sum += v
                    if v > 165:
                        logo_hi += 1
                else:
                    bg_sum += v
            n_bg = len(pts) - n_logo
            color_frac = logo_hi / n_logo
            diff = logo_sum / n_logo - bg_sum / n_bg
            if color_frac < 0.52 or diff < 28:
                return 0.0, th, n_logo
            mean = (logo_sum + bg_sum) / len(pts)
            var = sumsq / len(pts) - mean * mean
            if var <= 0:
                return 0.0, th, n_logo
            p_frac = n_logo / len(pts)
            corr = diff / (var ** 0.5) * (p_frac * (1 - p_frac)) ** 0.5
            return min(1.0, corr) * color_frac, th, n_logo

        dense_done = 0
        for _quick, variant, custom, lw, _lh, ox, oy, step in candidates:
            local = (0.0, lw, ox, oy, _lh)
            penalized = False
            for factor in (1.0,):
                tw = max(12, round(lw * factor))
                refine = max(1, step // 2)
                for dy in range(-step, step + 1, refine):
                    for dx in range(-step, step + 1, refine):
                        score, th, _n = exact_score(
                            variant, custom, tw, ox + dx, oy + dy)
                        if score > local[0]:
                            local = (score, tw, ox + dx, oy + dy, th)
            # Hill-climb at 1px around the coarse winner: thin logo
            # strokes lose correlation fast when offset by 2px.
            # Only for promising candidates (bounded work in bulk).
            _s, tw, bx, by, _th = local
            for tw2 in ((round(tw*.85), round(tw*.92), tw-2, tw-1, tw, tw+1, tw+2, round(tw*1.08), round(tw*1.16))
                        if local[0] > 0.15 else ()):
                if tw2 < 12:
                    continue
                for dy in range(-2, 3):
                    for dx in range(-2, 3):
                        score, th, _n = exact_score(
                            variant, custom, tw2, bx + dx, by + dy)
                        if score > local[0]:
                            local = (score, tw2, bx + dx, by + dy, th)
            # Dense rescore of promising candidates: coarse sampling
            # scores swing with scale; 420-point template is stable.
            if local[0] > 0.34 and dense_done < 6:
                dense_done += 1
                _s, tw, bx, by, _th = local
                dense = (0.0, tw, bx, by, _th)
                for tw2 in (round(tw * f) for f in (0.94, 1.0, 1.06)):
                    if tw2 < 12:
                        continue
                    for dy in range(-1, 2):
                        for dx in range(-1, 2):
                            score, th, _n = exact_score(
                                variant, custom, tw2, bx + dx, by + dy,
                                target=420)
                            if score > dense[0]:
                                dense = (score, tw2, bx + dx, by + dy, th)
                if dense[0] > 0:
                    # Peak-sharpness penalty: a real logo score drops
                    # when the template shifts by a third of its
                    # width; a busy bright/dark blob scores similarly
                    # shifted. This separates true logos from busy
                    # backgrounds that happen to correlate.
                    _s, tw, bx, by, th = dense
                    shift = max(4, tw // 3)
                    shifted = 0.0
                    for dx, dy in ((shift, 0), (-shift, 0),
                                   (0, shift), (0, -shift)):
                        sc, _t, _n = exact_score(
                            variant, custom, tw, bx + dx, by + dy,
                            target=420)
                        shifted = max(shifted, sc)
                    local = (dense[0] - 0.30 * shifted,
                             tw, bx, by, th)
                    penalized = True
            score, tw, bx, by, th = local
            if score > best[0]:
                cx = (min(max(0, bx), W - tw) + tw / 2) / W
                cy = (min(max(0, by), H - th) + th / 2) / H
                if cy > 0.66:
                    pos = "left" if cx < 0.5 else "right"
                elif cy < 0.33:
                    pos = "top-left" if cx < 0.5 else "top-right"
                else:
                    pos = "center-left" if cx < 0.5 else "center-right"
                # No early accept: a busy bright/dark blob can score
                # >=0.60 before the dense peak-sharpness penalty and
                # was reported as "already has logo" while the
                # delivered preview showed none. Every candidate
                # must survive the same gates.
                bx_c = min(max(0, bx), W - tw)
                by_c = min(max(0, by), H - th)
                best = (score, pos, variant,
                        {"x": round(bx_c / W, 4), "y": round(by_c / H, 4),
                         "w": round(tw / W, 4), "h": round(th / H, 4)})
                # Safe early exit only AFTER the dense peak-sharpness
                # penalty: a penalized score this high is a real
                # logo, remaining candidates cannot change the call.
                if penalized and best[0] >= 0.72:
                    break
        return {"detected": best[0] >= LOGO_VERIFIED_SCORE,
                "score": round(best[0], 3), "position": best[1],
                "variant": best[2], "box": best[3]}
    except Exception:
        return dict(_miss)


_DETECT_CACHE = {}


def _detect_cache_key(content_sha, logo_bytes_by_variant):
    import hashlib
    parts = [content_sha or ""]
    for v in ("white", "black"):
        custom = (logo_bytes_by_variant or {}).get(v)
        parts.append(hashlib.sha256(custom).hexdigest()[:12]
                     if custom else "")
    return tuple(parts)


def detect_cached(img, content_sha, logo_bytes_by_variant=None):
    """Full-frame scan with a bounded warm-Lambda cache: manual
    toggle/crop reprocess of the same photo must not rescan.
    Keyed by content hash + custom-logo hashes, so a changed logo
    or photo can never hit a stale verdict."""
    if not content_sha:
        return detect_existing_logo_detailed(img, logo_bytes_by_variant)
    key = _detect_cache_key(content_sha, logo_bytes_by_variant)
    hit = _DETECT_CACHE.get(key)
    if hit is not None:
        return dict(hit)
    result = detect_existing_logo_detailed(img, logo_bytes_by_variant)
    if len(_DETECT_CACHE) >= 128:
        _DETECT_CACHE.clear()
    _DETECT_CACHE[key] = dict(result)
    return result


def verify_logo_at_box(img, variant, box, logo_bytes_by_variant=None,
                       min_score=LOGO_ADDED_VERIFY_SCORE):
    """Targeted visibility check at a KNOWN logo box on the
    delivered preview. One template, no full-frame scan — this is
    the fast path that replaces a second scan per photo. Gates are
    relaxed vs detection (no near-white colour fraction) so a
    deliberately faint chosen opacity (e.g. 40%) still verifies,
    while a cropped-out / washed-out / false-positive logo does
    not. Returns detailed dict; never raises."""
    miss = {"detected": False, "score": 0.0, "position": None,
            "variant": variant, "box": box}
    try:
        if img is None or not box or variant not in ("white", "black"):
            return miss
        from PIL import ImageChops
        work = _to_rgb(img)
        W, H = work.size
        lw = max(14, int(round(box["w"] * W)))
        custom = (logo_bytes_by_variant or {}).get(variant)
        cached = _logo_mask_pts(variant, lw, custom, target=420)
        if not cached:
            return miss
        lh, pts, n_logo = cached
        if lw >= W or lh >= H:
            return miss
        r_ch, g_ch, b_ch = work.split()[:3]
        ch = (ImageChops.darker(ImageChops.darker(r_ch, g_ch), b_ch)
              if variant == "white" else ImageChops.invert(
                  ImageChops.lighter(ImageChops.lighter(r_ch, g_ch), b_ch)))
        data = ch.tobytes()
        rows = [data[y * W:(y + 1) * W] for y in range(H)]
        # Small local search: derivative resize/edit can shift a
        # few px from the original detection box.
        best = 0.0
        x0 = int(round(box["x"] * W))
        y0 = int(round(box["y"] * H))
        search = max(2, lw // 12)
        for oy in range(y0 - search, y0 + search + 1, max(1, search // 2)):
            for ox in range(x0 - search, x0 + search + 1,
                            max(1, search // 2)):
                ox_c = min(max(0, ox), W - lw)
                oy_c = min(max(0, oy), H - lh)
                logo_sum = bg_sum = sumsq = 0
                for x, y, m in pts:
                    v = rows[oy_c + y][ox_c + x]
                    sumsq += v * v
                    if m:
                        logo_sum += v
                    else:
                        bg_sum += v
                n_bg = len(pts) - n_logo
                if not n_logo or not n_bg:
                    continue
                diff = logo_sum / n_logo - bg_sum / n_bg
                if diff < 10:
                    continue
                mean = (logo_sum + bg_sum) / len(pts)
                var = sumsq / len(pts) - mean * mean
                if var <= 0:
                    continue
                p_frac = n_logo / len(pts)
                corr = diff / (var ** 0.5) * (p_frac * (1 - p_frac)) ** 0.5
                score = min(1.0, corr) * min(1.0, diff / 55.0)
                best = max(best, score)
        return {"detected": best >= min_score, "score": round(best, 3),
                "position": None, "variant": variant, "box": box}
    except Exception:
        return dict(miss, verify_error=True)


def added_logo_box(img_size, variant, size, position, logo_bytes=None):
    """Relative box where _apply_watermark prints on an image of
    img_size — for targeted verification of a just-added logo."""
    try:
        w, h = img_size
        pct = _clamp_size(size)
        logo_w = max(1, int(round(w * pct / 100.0)))
        logo = _load_logo(variant, logo_bytes)
        # _apply_watermark pastes the full logo canvas (with its
        # transparent margins); detection templates use the alpha
        # bbox, so report the bbox inside the pasted canvas.
        alpha = logo.getchannel("A")
        bbox = alpha.getbbox() or (0, 0, logo.width, logo.height)
        logo_h = max(1, int(round(logo.height * logo_w / logo.width)))
        margin = max(10, int(round(w * 0.015)))
        x = max(0, w - logo_w - margin) if position == "right" else margin
        y = max(0, h - logo_h - margin)
        sx = logo_w / logo.width
        sy = logo_h / logo.height
        return {"x": (x + bbox[0] * sx) / w, "y": (y + bbox[1] * sy) / h,
                "w": (bbox[2] - bbox[0]) * sx / w,
                "h": (bbox[3] - bbox[1]) * sy / h}
    except Exception:
        return None


def verify_delivered_logo(preview_img, det, skip_watermark, variant,
                          size, position, logo_bytes=None,
                          logo_bytes_by_variant=None, edit_present=False):
    """Fast delivered-preview verification. Known-box targeted
    check in the common paths; a full scan only when an edit may
    have moved (not removed) an existing logo. Never raises."""
    miss = {"detected": False, "score": 0.0, "position": None,
            "variant": None, "box": None}
    try:
        if preview_img is None:
            return miss
        if det and det.get("detected") and skip_watermark:
            # Existing-logo skip needs the full verified gate on the
            # delivered pixels too — a weak 0.30 correlation on a
            # busy photo is not a visible logo.
            got = verify_logo_at_box(
                preview_img, det.get("variant"), det.get("box"),
                logo_bytes_by_variant, min_score=LOGO_VERIFIED_SCORE)
            if got["detected"]:
                got["position"] = det.get("position")
                return got
            if edit_present:
                full = verify_logo_visible(
                    preview_img, None, logo_bytes_by_variant)
                if full["detected"]:
                    return full
            return got
        if not skip_watermark:
            box = added_logo_box(preview_img.size, variant, size,
                                 position, logo_bytes)
            return verify_logo_at_box(
                preview_img, variant, box, logo_bytes_by_variant)
        return miss
    except Exception:
        return dict(miss, verify_error=True)


def verify_logo_visible(preview_img, full_img, logo_bytes_by_variant=None):
    """Is a logo actually visible in the DELIVERED derivative?

    Detection on the original is not enough: a crop/edit can cut
    the existing logo out, a filter/resize/JPEG can wash a faint
    logo away, and a false positive never had one. Check the
    preview (what the gallery shows). Bounded work: one scan of
    the 900px preview, never the full-size frame; the full copy is
    only checked when there is no preview. Never raises — a verify
    failure must not block processing (caller flags needs-review).
    Returns the detailed detection dict."""
    try:
        if preview_img is not None:
            return detect_existing_logo_detailed(
                preview_img, logo_bytes_by_variant)
        return detect_existing_logo_detailed(full_img, logo_bytes_by_variant)
    except Exception:
        return {"detected": False, "score": 0.0, "position": None,
                "variant": None, "box": None, "verify_error": True}

def make_photo_derivatives(image_bytes: bytes, variant: str, size=None, position="left", edit=None, skip_watermark=False, logo_bytes=None, decoded_img=None, opacity=None, return_images=False):
    """Return (preview_jpeg_bytes, full_jpeg_bytes), both watermarked.

    EXIF orientation is respected. Raises GalleryStorageError when the
    bytes cannot be decoded as an image — callers generate derivatives
    BEFORE uploading anything, so a corrupt photo leaves no orphans.
    """
    from PIL import Image, ImageOps

    if len(image_bytes) > max_bytes_for("photo"):
        raise GalleryStorageError(
            f"This photo is over the {MAX_PHOTO_MB} MB limit.",
            error_code="oversize", permanent=True)
    fmt = img_size = None
    try:
        if decoded_img is not None:
            # Already decoded + EXIF-transposed by caller
            # (generate_derivatives decodes once for corner +
            # logo-detect + derivatives instead of 3x).
            img = decoded_img  # caller does not reuse it after this
        else:
            Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
            img = Image.open(io.BytesIO(image_bytes))
            fmt, img_size = img.format, img.size
            check_image_pixels(img)  # before any full decode
            img.close()
            img = ImageOps.exif_transpose(
                open_image_checked(image_bytes, allow_truncated=True))
    except GalleryStorageError:
        raise
    except Exception as exc:
        # P-02: only genuinely undecodable bytes are permanent.
        # MemoryError/OSError/runtime bugs are transient: wrapping
        # them in the permanent "could not read" message used to
        # skip retries and delete the original.
        from PIL import Image as _Image
        log_exception("photo_decode_failed", exc, format=fmt,
                      image_size=str(img_size), bytes=len(image_bytes),
                      error_class=type(exc).__name__)
        if isinstance(exc, (_Image.UnidentifiedImageError,
                            _Image.DecompressionBombError)):
            raise GalleryStorageError(
                "Could not read this photo to create its "
                "watermarked copies.",
                error_code="decode_failed", permanent=True) from exc
        raise GalleryStorageError(
            "Preview processing hit a temporary problem — "
            "please retry.",
            error_code="transient_decode", permanent=False) from exc
    variant = variant if variant in LOGO_FILES else "white"
    img = apply_image_edit(_to_rgb(img), edit)
    # Derivatives are re-encoded JPEGs: drop any source metadata
    # (EXIF/GPS/JPEG comment) so it can never ride along.
    img.info.clear()

    # Preview first (resize, not copy+thumbnail), then watermark
    # the full frame in place: at 45-100MP each avoided full-frame
    # copy is 135-300MB and ~0.1s. optimize=True costs a second
    # Huffman pass (~3x encode time) for ~3% smaller files; skip
    # it on the full copy, keep quality identical.
    scale = min(1.0, PREVIEW_MAX[0] / img.width, PREVIEW_MAX[1] / img.height)
    preview = img.resize(
        (max(1, round(img.width * scale)), max(1, round(img.height * scale))),
        Image.LANCZOS, reducing_gap=3.0) if scale < 1.0 else img.copy()
    if not skip_watermark:
        preview = _apply_watermark(preview, variant, size, position, logo_bytes, opacity)
    preview_buf = io.BytesIO()
    preview.save(preview_buf, format="JPEG", quality=JPEG_QUALITY, optimize=True)
    full = img if skip_watermark else _apply_watermark(img, variant, size, position, logo_bytes, opacity)
    full_buf = io.BytesIO()
    full.save(full_buf, format="JPEG", quality=JPEG_QUALITY, optimize=False)
    if return_images:
        # Caller verifies logo visibility on the exact delivered
        # pixels (preview + full), not on the original.
        return preview_buf.getvalue(), full_buf.getvalue(), preview, full
    return preview_buf.getvalue(), full_buf.getvalue()


def thumb_key_for_preview(preview_key):
    """Deterministic thumb key beside a preview key, else None.

    Preview keys embed the media id, so the derived thumb key is
    unique per photo (legacy rows without s3_thumb_key included)."""
    if not preview_key:
        return None
    if preview_key.endswith("-preview.jpg"):
        return preview_key[:-len("-preview.jpg")] + "-thumb.jpg"
    if preview_key.endswith(".jpg"):
        return preview_key[:-len(".jpg")] + "-thumb.jpg"
    return None


def make_thumb_derivative(preview_bytes: bytes) -> bytes:
    """400px grid thumb (q80) from the watermarked 900px preview.

    Deriving from the preview (not the original) keeps this cheap
    and the watermark at the same relative size/position."""
    from PIL import Image

    img = _to_rgb(Image.open(io.BytesIO(preview_bytes)))
    img.info.clear()
    img.thumbnail(THUMB_MAX, Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=THUMB_QUALITY, optimize=True)
    return buf.getvalue()


def _put_thumb_best_effort(client, thumb_key, preview_bytes):
    """Write the grid thumb; return thumb_key, or None on failure.

    Best-effort: a thumb failure must never fail an otherwise-ready
    photo — the payload falls back to the preview URL. Returning
    None (instead of a dangling key) keeps s3_thumb_key honest."""
    if not thumb_key:
        return None
    try:
        _put_bytes(client, thumb_key, make_thumb_derivative(preview_bytes),
                   "image/jpeg", tier="preview")
        return thumb_key
    except Exception as exc:
        log_exception("thumb_derivative_failed", exc)
        return None


def webp_key_for_jpeg(key):
    """Deterministic WebP sibling key for a JPEG derivative key."""
    if not key:
        return None
    if key.lower().endswith(".jpg"):
        return key[:-4] + ".webp"
    if key.lower().endswith(".jpeg"):
        return key[:-5] + ".webp"
    return None


def make_webp_derivative(image_bytes: bytes, quality: int,
                         max_size=None) -> bytes:
    """WebP display copy from a watermarked JPEG derivative.

    Encoding from the already-watermarked preview guarantees the
    WebP and JPEG fallbacks show identical logo/edit state.
    """
    from PIL import Image

    img = _to_rgb(Image.open(io.BytesIO(image_bytes)))
    img.info.clear()
    if max_size:
        img.thumbnail(max_size, Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="WEBP", quality=quality, method=4)
    return buf.getvalue()


def _put_webp_best_effort(client, key, image_bytes, quality,
                          max_size=None):
    """Write one WebP copy; return key or None. Best-effort: WebP
    is a speed optimisation, never a reason to fail a ready photo
    whose JPEG derivatives are already safely stored."""
    if not key:
        return None
    try:
        _put_bytes(
            client, key,
            make_webp_derivative(image_bytes, quality, max_size),
            "image/webp", tier="preview")
        return key
    except Exception as exc:
        log_exception("webp_derivative_failed", exc)
        return None


def put_webp_variants(client, media, preview_bytes) -> None:
    """Write preview+thumb WebP siblings and stamp their keys.

    Keys derive from the current (versioned) JPEG keys, so a
    regeneration rotates WebP URLs together with JPEG URLs.
    """
    media.s3_preview_webp_key = _put_webp_best_effort(
        client, webp_key_for_jpeg(getattr(media, "s3_preview_key", None)),
        preview_bytes, WEBP_PREVIEW_QUALITY)
    thumb_jpeg_key = getattr(media, "s3_thumb_key", None) or \
        thumb_key_for_preview(getattr(media, "s3_preview_key", None))
    media.s3_thumb_webp_key = _put_webp_best_effort(
        client, webp_key_for_jpeg(thumb_jpeg_key), preview_bytes,
        WEBP_THUMB_QUALITY, THUMB_MAX)


def _jpeg_size(data: bytes):
    try:
        from PIL import Image
        with Image.open(io.BytesIO(data)) as img:
            return int(img.width), int(img.height)
    except Exception:
        return 0, 0


def extract_video_poster(video_path: str):
    """Extract a poster JPEG (max 900 wide) with ffmpeg, or return None.

    Best effort by design: a missing/failing ffmpeg must never fail the
    video upload itself.
    """
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return None
    out_path = None
    try:
        fd, out_path = tempfile.mkstemp(suffix=".jpg")
        os.close(fd)
        for seek in ("1", "0"):
            result = subprocess.run(
                [
                    ffmpeg, "-y", "-v", "error", "-nostdin",
                    "-ss", seek, "-i", video_path,
                    "-frames:v", "1", "-an", "-threads", "2",
                    "-vf", "scale='min(900,iw)':-2",
                    "-q:v", "3", out_path,
                ],
                capture_output=True, timeout=60,
            )
            if result.returncode == 0 and os.path.getsize(out_path) > 0:
                with open(out_path, "rb") as fh:
                    return fh.read()
        return None
    except Exception:
        return None
    finally:
        if out_path:
            try:
                os.unlink(out_path)
            except OSError:
                pass


# ------------------------------------------------------------------- upload
def upload_media(file_storage, media_type: str, gallery_slug: str,
                 folder_sub: str = "", filename: str = "",
                 wm_variant: str = None, wm_size=None, wm_position="left",
                 logo_bytes=None, media_id: str = None,
                 wm_apply=True, wm_opacity=None,
                 logo_bytes_by_variant=None) -> dict:
    """Upload one photo/video (plus derivatives) to the private bucket.

    `file_storage` is a Flask/Werkzeug FileStorage. Returns
    {"s3_key", "s3_preview_key", "s3_full_key", "wm_variant"} where the
    preview/full keys are None when not applicable (video without a
    poster has no preview; videos have no full copy — the original is
    delivered). Raises GalleryStorageError on failure, after best-effort
    cleanup of anything already uploaded for this file.
    """
    client = get_client()
    safe_name = _safe_filename(filename or getattr(file_storage, "filename", ""))
    stem = os.path.splitext(safe_name)[0] or "file"
    uid = media_id or uuid.uuid4().hex
    slug = _safe_segment(gallery_slug) or "gallery"
    sub = _safe_segment(folder_sub)
    middle = f"galleries/{slug}/" + (f"{sub}/" if sub else "")
    original_key = f"originals/{middle}{uid}-{safe_name}"
    preview_key = f"previews/{middle}{uid}-{stem}-preview-v1.jpg"
    full_key = f"previews/{middle}{uid}-{stem}-full-v1.jpg"
    thumb_key = f"previews/{middle}{uid}-{stem}-thumb-v1.jpg"
    poster_key = f"previews/{middle}{uid}-{stem}-poster.jpg"

    stream = file_storage.stream
    uploaded = []
    try:
        if media_type == "photo":
            stream.seek(0)
            data = stream.read(max_bytes_for("photo") + 1)
            if len(data) > max_bytes_for("photo"):
                raise GalleryStorageError(
                    f"{safe_name}: photo is over the {MAX_PHOTO_MB} MB limit.")
            if not magic_matches(data, safe_name):
                raise GalleryStorageError(
                    f"{safe_name}: file content does not match its type.")
            variant = wm_variant if wm_variant in LOGO_FILES else corner_variant(data, wm_position)
            # Simple photographer-choice logic only: Apply ON adds
            # the watermark, Apply OFF adds none. No existing-logo
            # scan/detection/skip.
            skip_watermark = wm_apply is False
            (preview_bytes, full_bytes,
             preview_img, full_img) = make_photo_derivatives(
                data, variant, wm_size, wm_position, logo_bytes=logo_bytes,
                skip_watermark=skip_watermark,
                opacity=wm_opacity, return_images=True
            )
            logo_needs_review = False
            has_logo = False
            _put_bytes(client, original_key, data,
                       _content_type(safe_name, "image/jpeg"), tier="original")
            uploaded.append(original_key)
            _put_bytes(client, preview_key, preview_bytes, "image/jpeg", tier="preview")
            uploaded.append(preview_key)
            _put_bytes(client, full_key, full_bytes, "image/jpeg", tier="full")
            uploaded.append(full_key)
            thumb_key = _put_thumb_best_effort(
                client, thumb_key, preview_bytes)
            if thumb_key:
                uploaded.append(thumb_key)
            from types import SimpleNamespace
            _webp_media = SimpleNamespace(
                s3_preview_key=preview_key, s3_thumb_key=thumb_key)
            put_webp_variants(client, _webp_media, preview_bytes)
            for _k in (_webp_media.s3_preview_webp_key,
                       _webp_media.s3_thumb_webp_key):
                if _k:
                    uploaded.append(_k)
            pw, ph = _jpeg_size(preview_bytes)
            return {
                "s3_key": original_key,
                "s3_preview_key": preview_key,
                "s3_full_key": full_key,
                "s3_thumb_key": thumb_key,
                "s3_preview_webp_key": _webp_media.s3_preview_webp_key,
                "s3_thumb_webp_key": _webp_media.s3_thumb_webp_key,
                "wm_variant": variant,
                "has_logo": has_logo,
                "logo_score": 0.0,
                "logo_position": "",
                "logo_needs_review": logo_needs_review,
                "wm_printed": not skip_watermark,
                "wm_state_version": LOGO_STATE_VERSION,
                "derivative_version": 1,
                "width": pw,
                "height": ph,
            }

        # Video: stream the original via a temp file so ffmpeg can read
        # it for the poster without holding the whole video in memory.
        suffix = os.path.splitext(safe_name)[1] or ".mp4"
        tmp_path = None
        try:
            fd, tmp_path = tempfile.mkstemp(suffix=suffix)
            with os.fdopen(fd, "wb") as tmp:
                stream.seek(0)
                shutil.copyfileobj(stream, tmp, length=1024 * 1024)
            if os.path.getsize(tmp_path) > max_bytes_for("video"):
                raise GalleryStorageError(
                    f"{safe_name}: video is over the {MAX_VIDEO_MB} MB limit.")
            with open(tmp_path, "rb") as fh:
                if not magic_matches(fh.read(16), safe_name):
                    raise GalleryStorageError(
                        f"{safe_name}: file content does not match its type.")
            with open(tmp_path, "rb") as fh:
                client.upload_fileobj(
                    fh, bucket_name(), original_key,
                    ExtraArgs={"ContentType": _content_type(safe_name, "video/mp4"),
                               "Tagging": "moments-tier=original"},
                )
            uploaded.append(original_key)
            poster = extract_video_poster(tmp_path)
        finally:
            if tmp_path:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
        result_preview_key = None
        if poster:
            try:
                _put_bytes(client, poster_key, poster, "image/jpeg", tier="preview")
                uploaded.append(poster_key)
                result_preview_key = poster_key
            except Exception:
                # Poster is a nicety; the video itself is already stored.
                result_preview_key = None
        return {
            "s3_key": original_key,
            "s3_preview_key": result_preview_key,
            "s3_full_key": None,
            "s3_thumb_key": None,
            "s3_preview_webp_key": None,
            "s3_thumb_webp_key": None,
            "wm_variant": None,
            "poster_status": "ready" if result_preview_key else "none",
        }
    except GalleryStorageError:
        _delete_keys_best_effort(client, uploaded)
        raise
    except Exception as exc:
        _delete_keys_best_effort(client, uploaded)
        log_exception("s3_upload_failed", exc)
        raise GalleryStorageError(
            "Upload failed. Please try again; if it keeps failing, "
            "check the storage configuration."
        ) from exc


def regenerate_derivatives(original_key: str, preview_key: str,
                           full_key: str, variant: str = None,
                           size=None, thumb_key: str = None) -> str:
    """Re-create preview+full watermarked copies at a new logo size.

    Downloads the stored original, re-watermarks, and re-uploads to the
    SAME preview/full keys. Returns the variant used. Raises
    GalleryStorageError on failure; the caller must not persist the new
    size unless this succeeds.
    """
    if not original_key or not preview_key or not full_key:
        raise GalleryStorageError(
            "This photo has no S3 original/preview keys to regenerate from."
        )
    client = get_client()
    try:
        body = client.get_object(Bucket=bucket_name(), Key=original_key)["Body"]
        data = body.read()
    except Exception as exc:
        raise GalleryStorageError(
            "Could not download the original photo from S3 to resize the logo."
        ) from exc
    variant = variant if variant in LOGO_FILES else corner_variant(data)
    preview_bytes, full_bytes = make_photo_derivatives(data, variant, size)
    try:
        _put_bytes(client, preview_key, preview_bytes, "image/jpeg", tier="preview")
        _put_bytes(client, full_key, full_bytes, "image/jpeg", tier="full")
        _thumb_key = _put_thumb_best_effort(
            client, thumb_key or thumb_key_for_preview(preview_key),
            preview_bytes)
        from types import SimpleNamespace
        put_webp_variants(client, SimpleNamespace(
            s3_preview_key=preview_key, s3_thumb_key=_thumb_key),
            preview_bytes)
    except Exception as exc:
        raise GalleryStorageError(
            "Could not upload the resized watermark copies to S3."
        ) from exc
    return variant


# ------------------------------------------------------------------- delete
def delete_media(keys) -> bool:
    """Best-effort delete of S3 objects, including all stored versions.

    The bucket has versioning enabled, so a plain delete would only add
    a delete marker and keep (and keep billing) every version of a
    couple's deleted photo. Purge versions when the credentials allow
    it; fall back to a plain delete otherwise.
    """
    keys = [k for k in (keys or []) if k]
    if not keys or not configured():
        return False
    try:
        client = get_client()
    except Exception:
        return False
    ok = True
    for key in keys:
        try:
            versions = []
            paginator = client.get_paginator("list_object_versions")
            for page in paginator.paginate(Bucket=bucket_name(), Prefix=key):
                for entry in (page.get("Versions") or []) + (
                    page.get("DeleteMarkers") or []
                ):
                    if entry.get("Key") == key and entry.get("VersionId"):
                        versions.append(
                            {"Key": key, "VersionId": entry["VersionId"]}
                        )
            if versions:
                # DeleteObjects caps at 1000 keys per call; chunk so
                # heavily-versioned objects are fully purged, and
                # surface per-object errors instead of claiming ok.
                for start in range(0, len(versions), 1000):
                    resp = client.delete_objects(
                        Bucket=bucket_name(),
                        Delete={"Objects": versions[start:start + 1000],
                                "Quiet": True},
                    )
                    if resp.get("Errors"):
                        ok = False
            else:
                client.delete_object(Bucket=bucket_name(), Key=key)
        except Exception:
            try:
                client.delete_object(Bucket=bucket_name(), Key=key)
            except Exception:
                ok = False
    return ok


def _delete_version_entries(client, entries, workers=16) -> bool:
    """DeleteObjects in 1000-entry chunks, chunks in parallel.
    entries: [{"Key": k, "VersionId": v}, ...]. True only when S3
    reports no per-object errors."""
    if not entries:
        return True
    chunks = [entries[i:i + 1000] for i in range(0, len(entries), 1000)]

    def _send(chunk):
        resp = client.delete_objects(
            Bucket=bucket_name(),
            Delete={"Objects": chunk, "Quiet": True})
        return not resp.get("Errors")

    try:
        if len(chunks) == 1:
            return _send(chunks[0])
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=min(workers, len(chunks))) as pool:
            return all(pool.map(_send, chunks))
    except Exception:
        return False


def delete_media_parallel(keys, workers=16) -> bool:
    """Fast version-purging delete for thousands of keys.

    delete_media() lists versions key-by-key sequentially: a
    1,000-photo gallery is ~4,000 keys = ~4,000 list calls before
    any delete, which timed out the 29 s API Lambda. Here version
    listing runs `workers`-wide and deletes go out as parallel
    1000-object DeleteObjects batches. Same guarantee: every
    version + delete marker purged, False on any failure so the
    caller keeps the tombstone row and retries (idempotent)."""
    keys = sorted({k for k in (keys or []) if k})
    if not keys:
        return True
    if not configured():
        return False
    try:
        client = get_client()
    except Exception:
        return False

    def _versions_for(key):
        found = []
        paginator = client.get_paginator("list_object_versions")
        for page in paginator.paginate(Bucket=bucket_name(), Prefix=key):
            for entry in (page.get("Versions") or []) + \
                    (page.get("DeleteMarkers") or []):
                if entry.get("Key") == key and entry.get("VersionId"):
                    found.append({"Key": key,
                                  "VersionId": entry["VersionId"]})
        return found

    entries, ok = [], True
    try:
        if len(keys) == 1:
            entries = _versions_for(keys[0])
        else:
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(
                    max_workers=min(workers, len(keys))) as pool:
                for found in pool.map(_versions_for, keys):
                    entries.extend(found)
    except Exception:
        ok = False
    if entries and not _delete_version_entries(client, entries, workers):
        ok = False
    # Keys with no version rows (unversioned/local fakes): plain
    # delete so nothing is left behind; already-gone is fine.
    versioned = {e["Key"] for e in entries}
    plain = [k for k in keys if k not in versioned]
    if plain:
        def _plain(key):
            client.delete_object(Bucket=bucket_name(), Key=key)
            return True
        try:
            if len(plain) == 1:
                _plain(plain[0])
            else:
                from concurrent.futures import ThreadPoolExecutor
                with ThreadPoolExecutor(
                        max_workers=min(workers, len(plain))) as pool:
                    list(pool.map(_plain, plain))
        except Exception:
            ok = False
    return ok


def delete_prefix_versions(prefix, workers=16):
    """Purge EVERY version/marker under a prefix in paginated
    1000-object batches. Returns (objects_purged, ok). This is the
    gallery/event fast path: one paginated listing per prefix
    instead of one list call per photo key, and it also sweeps
    orphans (failed derivatives, ZIP exports) with no media row."""
    if not prefix:
        return 0, True
    if not configured():
        return 0, False
    try:
        client = get_client()
    except Exception:
        return 0, False
    entries = []
    try:
        paginator = client.get_paginator("list_object_versions")
        for page in paginator.paginate(Bucket=bucket_name(), Prefix=prefix):
            for entry in (page.get("Versions") or []) + \
                    (page.get("DeleteMarkers") or []):
                if entry.get("Key") and entry.get("VersionId"):
                    entries.append({"Key": entry["Key"],
                                    "VersionId": entry["VersionId"]})
    except Exception:
        return 0, False
    if not entries:
        # No versions visible (unversioned bucket / local fake):
        # fall back to listing current objects and deleting them.
        try:
            keys, token = [], None
            while True:
                kwargs = {"Bucket": bucket_name(), "Prefix": prefix}
                if token:
                    kwargs["ContinuationToken"] = token
                resp = client.list_objects_v2(**kwargs)
                keys.extend(o["Key"] for o in resp.get("Contents") or [])
                if not resp.get("IsTruncated"):
                    break
                token = resp.get("NextContinuationToken")
        except Exception:
            # Version listing already succeeded and was empty: in a
            # versioned bucket that proves nothing is stored here.
            return 0, True
        if not keys:
            return 0, True
        return len(keys), delete_media_parallel(keys, workers)
    ok = _delete_version_entries(client, entries, workers)
    return len({e["Key"] for e in entries}), ok


# ------------------------------------------------------- share preview image
# Custom-logo bytes cached per warm container, keyed by S3 key.
# Logo keys are versioned (branding/<uid>/<kind>-v<N>.png), so a
# replaced logo gets a new key and never serves stale bytes; this
# turns a per-photo S3 GET (thousands per wedding upload) into one
# GET per logo per container. Bounded FIFO; failures are not cached.
_logo_bytes_cache = {}
_LOGO_CACHE_MAX = 32


def get_custom_logo_bytes(key):
    """Cached get_object_bytes for branding/logo keys."""
    if not key:
        return None
    if key in _logo_bytes_cache:
        return _logo_bytes_cache[key]
    data = get_object_bytes(key)
    if data:
        if len(_logo_bytes_cache) >= _LOGO_CACHE_MAX:
            _logo_bytes_cache.pop(next(iter(_logo_bytes_cache)), None)
        _logo_bytes_cache[key] = data
    return data


def get_object_bytes(key):
    """Raw bytes of one S3 object, or None (missing/unconfigured)."""
    if not key or not configured():
        return None
    try:
        return get_client().get_object(
            Bucket=bucket_name(), Key=key)["Body"].read()
    except Exception:
        return None


def apply_square_crop(img, crop):
    """Square WhatsApp-DP crop: zoom 1-3, pan_x/pan_y -1..1.
    zoom=1 crops the largest centred square; pan moves the square
    within the leftover space (same maths as the admin crop frame)."""
    if not isinstance(crop, dict) or crop.get("mode") == "full":
        # Full size image: whole photo, natural aspect, no crop.
        return img
    try:
        zoom = min(3.0, max(1.0, float(crop.get("zoom", 1))))
        pan_x = min(1.0, max(-1.0, float(crop.get("pan_x", 0))))
        pan_y = min(1.0, max(-1.0, float(crop.get("pan_y", 0))))
    except (TypeError, ValueError):
        return img
    w, h = img.size
    side = max(1, int(min(w, h) / zoom))
    cx = w / 2 + pan_x * max(0, (w - side) / 2)
    cy = h / 2 + pan_y * max(0, (h - side) / 2)
    left = min(max(0, int(round(cx - side / 2))), w - side)
    top = min(max(0, int(round(cy - side / 2))), h - side)
    return img.crop((left, top, left + side, top + side))


def share_image_jpeg(image_bytes=None, crop=None, logo_bytes=None) -> bytes:
    """Stable WhatsApp/OG preview JPEG, always <300KB.

    Cover preview (already watermarked) resized to max 1200px; quality
    stepped down until under the WhatsApp limit. No cover / undecodable
    -> branded wine card with the white logo (never an SVG, which
    WhatsApp ignores).
    """
    from PIL import Image, ImageOps

    img = None
    if image_bytes:
        try:
            img = ImageOps.exif_transpose(open_image_checked(image_bytes))
            img = apply_square_crop(_to_rgb(img), crop)
        except Exception:
            img = None
    if img is None:
        img = Image.new("RGB", (1200, 630), (82, 19, 36))
        try:
            logo = _load_logo("white", logo_bytes)
            logo.thumbnail((520, 520), Image.LANCZOS)
            img.paste(logo, ((1200 - logo.width) // 2,
                             (630 - logo.height) // 2), logo)
        except Exception:
            pass
    img.info.clear()  # no source EXIF/comment in the public share image
    img.thumbnail((1200, 1200), Image.LANCZOS)
    for quality in (82, 72, 62, 52, 42):
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality, optimize=True)
        if buf.tell() < 300_000:
            return buf.getvalue()
    img.thumbnail((800, 800), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=42, optimize=True)
    return buf.getvalue()


# ------------------------------------------------------------- branding logos
MAX_LOGO_BYTES = 2 * 1024 * 1024
LOGO_KINDS = ("site", "wm-white", "wm-black")


def normalize_logo_png(data: bytes, filename: str = "") -> bytes:
    """Validate an uploaded logo and return a normalized PNG.

    PNG/JPG/WebP only (magic bytes + real decode), <=2MB, <=2048px a
    side, transparency preserved, resized to max 1024px, metadata
    stripped. SVG is rejected (script-bearing format)."""
    if not data or len(data) > MAX_LOGO_BYTES:
        raise GalleryStorageError("Logo must be under 2 MB.")
    ext = os.path.splitext(filename or "")[1].lstrip(".").lower()
    if ext not in ("png", "jpg", "jpeg", "webp") or not magic_matches(data, filename):
        raise GalleryStorageError("Logo must be a PNG, JPG or WebP image.")
    try:
        img = open_image_checked(data)
    except Exception:
        raise GalleryStorageError("Could not read that logo image.")
    if img.width > 2048 or img.height > 2048 or img.width < 16 or img.height < 16:
        raise GalleryStorageError("Logo must be between 16 and 2048 pixels a side.")
    from PIL import Image
    img = img.convert("RGBA")
    img.thumbnail((1024, 1024), Image.LANCZOS)
    img.info.clear()
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def put_branding_logo(user_id: str, kind: str, png_bytes: bytes, version: int) -> str:
    if kind not in LOGO_KINDS or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", str(user_id or "")):
        raise GalleryStorageError("Invalid logo request.")
    key = f"branding/{user_id}/{kind}-v{int(version)}.png"
    _put_bytes(get_client(), key, png_bytes, "image/png", tier="preview")
    _logo_bytes_cache[key] = png_bytes
    return key


def delete_branding_logo(key) -> None:
    _logo_bytes_cache.pop(key, None)
    if key and str(key).startswith("branding/"):
        delete_media([key])


# ------------------------------------------------------------------ delivery
def presigned_url(key: str, download_filename: str = None,
                  expires: int = PRESIGN_EXPIRY_SECONDS):
    """Presigned GET URL for one object, or None when unavailable.

    With `download_filename`, the URL forces a download
    (Content-Disposition: attachment) under that filename.
    """
    if not key or not configured():
        return None
    params = {"Bucket": bucket_name(), "Key": key}
    # Pin the served type to the allowlist for the key's extension so
    # stored content can never be sniffed/served as HTML; private
    # cache only (presigned URLs are per-guest credentials).
    ctype = content_type_for(key)
    if ctype:
        params["ResponseContentType"] = ctype
    params["ResponseCacheControl"] = "private, max-age=3600, immutable"
    if download_filename:
        safe = _safe_filename(download_filename)
        params["ResponseContentDisposition"] = (
            f'attachment; filename="{safe}"; '
            f"filename*=UTF-8''{quote(safe)}"
        )
    try:
        return get_client().generate_presigned_url(
            "get_object", Params=params, ExpiresIn=int(expires)
        )
    except Exception:
        return None


# ------------------------------------------------- direct-to-S3 uploads
def build_keys(media_id: str, filename: str, media_type: str,
               gallery_slug: str, folder_sub: str = "") -> dict:
    """Deterministic keys for one media record.

    The media id is embedded in every key so the derivative Lambda can
    find the DynamoDB record from an S3 event alone.
    """
    safe_name = _safe_filename(filename)
    stem = os.path.splitext(safe_name)[0] or "file"
    slug = _safe_segment(gallery_slug) or "gallery"
    sub = _safe_segment(folder_sub)
    middle = f"galleries/{slug}/" + (f"{sub}/" if sub else "")
    keys = {
        "s3_key": f"originals/{middle}{media_id}-{safe_name}",
        "s3_preview_key": None,
        "s3_full_key": None,
        "s3_thumb_key": None,
        "s3_preview_webp_key": None,
        "s3_thumb_webp_key": None,
    }
    if media_type == "photo":
        keys["s3_preview_key"] = f"previews/{middle}{media_id}-{stem}-preview.jpg"
        keys["s3_full_key"] = f"previews/{middle}{media_id}-{stem}-full.jpg"
        keys["s3_thumb_key"] = f"previews/{middle}{media_id}-{stem}-thumb.jpg"
        keys["s3_preview_webp_key"] = webp_key_for_jpeg(keys["s3_preview_key"])
        keys["s3_thumb_webp_key"] = webp_key_for_jpeg(keys["s3_thumb_key"])
    else:
        keys["s3_preview_key"] = f"previews/{middle}{media_id}-{stem}-poster.jpg"
    return keys


def media_id_from_key(key: str):
    """Extract the media id embedded by build_keys, or None."""
    name = os.path.basename(key or "")
    head = name.split("-", 1)[0]
    return head if re.fullmatch(r"[0-9a-f]{32}", head or "") else None


def presigned_put_url(key: str, content_type: str, expires: int = 3600,
                      content_length: int = None):
    """Presigned PUT URL for browser-direct upload to the private bucket.

    The browser must send exactly this Content-Type header, and when
    content_length is given the signed Content-Length must match the
    actual file size (the browser sets it from the File; it cannot be
    spoofed larger), so an upload cannot exceed its declared size.
    Tagging is applied by the derivative step / complete step, not the
    browser (a Tagging header in the presign would force the browser
    to send it). The signed If-None-Match: * header IS sent by the
    browser (it is in the presign response headers) and makes the
    URL single-use. Bucket CORS must allow the if-none-match header.
    """
    if not key or not configured():
        return None
    params = {
        "Bucket": bucket_name(),
        "Key": key,
        "ContentType": content_type or "application/octet-stream",
        # Single-use: S3 conditional write. A leaked/replayed URL
        # cannot overwrite (substitute) an object that already
        # landed; the browser must send If-None-Match: * (returned
        # in the presign response headers). Retry of a PUT that
        # never landed still works; retry after success gets 412
        # and the complete step registers the stored object.
        "IfNoneMatch": "*",
    }
    if content_length:
        params["ContentLength"] = int(content_length)
    try:
        return get_client().generate_presigned_url(
            "put_object", Params=params, ExpiresIn=int(expires))
    except Exception:
        return None


def _is_not_found(exc) -> bool:
    """True only for a definitive S3 404/NoSuchKey/NotFound."""
    resp = getattr(exc, "response", None) or {}
    code = str((resp.get("Error") or {}).get("Code") or "")
    status = (resp.get("ResponseMetadata") or {}).get("HTTPStatusCode")
    # NoSuchBucket (also HTTP 404) is a bucket-config error, not a
    # missing photo: never treat it as not-found, it must re-raise.
    if code == "NoSuchBucket":
        return False
    if code in ("404", "NoSuchKey", "NotFound") \
            or status == 404:
        return True
    msg = str(exc)
    return "NoSuchKey" in msg or msg.startswith("404")


def object_exists(key: str) -> bool:
    """True/False for present/definitively-missing objects.

    P-04: transient S3 errors (503 SlowDown, timeouts, network,
    permissions) RE-RAISE. Swallowing them as False made callers
    treat a healthy original as missing and delete it."""
    if not key or not configured():
        return False
    try:
        get_client().head_object(Bucket=bucket_name(), Key=key)
        return True
    except Exception as exc:
        if _is_not_found(exc):
            return False
        raise


def object_size(key: str):
    """Stored object size in bytes, or None when missing/unconfigured."""
    if not key or not configured():
        return None
    try:
        resp = get_client().head_object(Bucket=bucket_name(), Key=key)
        size = resp.get("ContentLength")
        return int(size) if size is not None else None
    except Exception:
        return None


def object_head_bytes(key: str, count: int = 16) -> bytes:
    """First bytes of an object (Range GET), b"" on failure."""
    if not key or not configured():
        return b""
    client = get_client()
    try:
        body = client.get_object(
            Bucket=bucket_name(), Key=key,
            Range=f"bytes=0-{count - 1}")["Body"]
        return body.read(count) or b""
    except TypeError:
        # Test fakes without Range support.
        try:
            return client.get_object(
                Bucket=bucket_name(), Key=key)["Body"].read(count) or b""
        except Exception:
            return b""
    except Exception:
        return b""


def validate_stored_object(key: str, filename: str, media_type: str):
    """(ok, error) — size cap + magic bytes for a browser-uploaded
    object, checked at complete time before it can be delivered.
    HEAD is retried: S3 read-after-write is strong, but a just-PUT
    object can still race a slow complete call / transient 5xx."""
    size = None
    for attempt in range(3):
        size = object_size(key)
        if size is not None:
            break
        if attempt < 2:
            time.sleep(0.4 * (attempt + 1))
    if size is None:
        return False, "upload not found in storage yet."
    cap = max_bytes_for(media_type)
    if size <= 0 or size > cap:
        mb = MAX_VIDEO_MB if media_type == "video" else MAX_PHOTO_MB
        return False, f"file is empty or over the {mb} MB limit."
    if not magic_matches(object_head_bytes(key), filename):
        return False, "file content does not match its type."
    return True, None


def tag_original(key: str) -> None:
    """Best-effort lifecycle tier tag on a browser-uploaded original."""
    try:
        get_client().put_object_tagging(
            Bucket=bucket_name(), Key=key,
            Tagging={"TagSet": [{"Key": "moments-tier", "Value": "original"}]},
        )
    except Exception:
        pass


PERMANENT_ERROR_MARKERS = (
    "could not read this photo", "too large to process",
    "content does not match", "mb limit", "gb limit",
    "upload rejected",
    "original photo is missing", "original is missing",
    "original file is missing", "missing from storage",
    "no s3 original", "file is empty",
)

_PERMANENT_ERROR_CODES = {
    "decode_failed", "too_large_pixels", "oversize",
    "invalid_type", "missing_original", "upload_rejected",
}


def error_code_for(exc) -> str:
    """Structured code for a processing failure (bounded, safe)."""
    code = getattr(exc, "error_code", None)
    if code:
        return str(code)[:64]
    msg = str(exc or "").lower()
    if "missing" in msg or "no s3 original" in msg:
        return "missing_original"
    if "could not read this photo" in msg:
        return "decode_failed"
    if "too large to process" in msg:
        return "too_large_pixels"
    if "content does not match" in msg:
        return "invalid_type"
    if "mb limit" in msg or "gb limit" in msg:
        return "oversize"
    if "upload rejected" in msg:
        return "upload_rejected"
    return "transient"


def is_permanent_error(exc) -> bool:
    """True when retrying can never help (corrupt/oversize/missing).
    Everything else (S3/DynamoDB throttling, 5xx, timeouts, OOM
    neighbours) is transient: retry invisibly, never delete."""
    permanent = getattr(exc, "permanent", None)
    if permanent is not None:
        return bool(permanent)
    if error_code_for(exc) in _PERMANENT_ERROR_CODES:
        return True
    msg = str(exc or "").lower()
    return any(m in msg for m in PERMANENT_ERROR_MARKERS)


def generate_derivatives(media, logo_bytes_by_variant=None) -> str:
    """Create preview/full (photo) or poster (video) from the S3 original.

    `media` is a store.GalleryMedia-like record with s3_* keys set.
    Returns the watermark variant used (photos) or None. Raises
    GalleryStorageError when the original cannot be read/decoded, or
    a video's magic bytes do not match its type (fail closed: an
    unvalidated object is never marked ready/deliverable). Video
    poster failure sets media.poster_status="none" (retryable via
    reprocess) but does not fail a validated video.
    """
    client = get_client()
    if media.media_type == "photo":
        size = object_size(media.s3_key)
        if size is not None and size > max_bytes_for("photo"):
            raise GalleryStorageError(
                f"This photo is over the {MAX_PHOTO_MB} MB limit.",
                error_code="oversize", permanent=True)
        try:
            data = client.get_object(
                Bucket=bucket_name(), Key=media.s3_key)["Body"].read()
        except Exception as exc:
            raise GalleryStorageError(
                "Could not download the original photo from S3."
            ) from exc
        if not magic_matches(data, media.filename or media.s3_key):
            raise GalleryStorageError(
                "This file's content does not match its photo type.",
                error_code="invalid_type", permanent=True)
        claimed_sha = str(getattr(media, "content_sha256", "") or "").lower()
        media.content_sha256 = sha256_bytes(data)
        if valid_sha256(claimed_sha) and claimed_sha != media.content_sha256:
            raise GalleryStorageError(
                "This file's content hash does not match the upload check.",
                error_code="invalid_type", permanent=True)
        position = getattr(media, "wm_position", None) or "left"
        # Decode ONCE (was 3 full decodes: corner, detect,
        # derivatives — seconds per large photo).
        decoded = None
        try:
            from PIL import ImageOps as _Ops
            decoded = _Ops.exif_transpose(open_image_checked(data, allow_truncated=True))
        except Exception:
            decoded = None  # make_photo_derivatives raises curated error
        if decoded is not None:
            media.perceptual_hash = perceptual_hash_image(decoded)
        variant = corner_variant(data, position, img=decoded)
        # Simple photographer-choice logic only: manual Add logo
        # (force) adds, Logo OFF (none) removes/skips, otherwise
        # upload Apply ON adds and Apply OFF adds none. No
        # existing-logo scan/detection/skip/verification.
        skip_watermark = not desired_watermark(media)
        media.has_logo = False
        media.logo_score = 0.0
        media.logo_position = ""
        media.logo_needs_review = False
        try:
            edit = json.loads(getattr(media, "edit_json", "{}") or "{}")
        except Exception:
            edit = {}
        custom = (logo_bytes_by_variant or {}).get(variant)
        opacity = getattr(media, "wm_opacity", None)
        (preview_bytes, full_bytes,
         preview_img, full_img) = make_photo_derivatives(
            data, variant, media.wm_size, position, edit=edit,
            skip_watermark=skip_watermark, logo_bytes=custom,
            decoded_img=decoded, opacity=opacity, return_images=True)
        # Stamp truth + rotate keys BEFORE putting: new URLs are
        # cache-busted by construction, old objects deleted after.
        _old_keys = stamp_derivative_state(media, not skip_watermark)
        _put_bytes(client, media.s3_preview_key, preview_bytes,
                   "image/jpeg", tier="preview")
        _put_bytes(client, media.s3_full_key, full_bytes,
                   "image/jpeg", tier="full")
        # Grid thumb alongside preview/full. Legacy rows have no
        # s3_thumb_key yet: derive it from the preview key and set
        # it on the record for the caller to persist (media update).
        media.s3_thumb_key = _put_thumb_best_effort(
            client,
            getattr(media, "s3_thumb_key", None)
            or thumb_key_for_preview(media.s3_preview_key),
            preview_bytes)
        put_webp_variants(client, media, preview_bytes)
        delete_keys_best_effort(_old_keys)
        media.width, media.height = _jpeg_size(preview_bytes)
        return variant

    # Video: validate magic bytes BEFORE anything is deliverable
    # (the S3 trigger path bypasses the /complete validation).
    size = object_size(media.s3_key)
    if size is None:
        raise GalleryStorageError(
            "Could not read the original video from S3.")
    if size <= 0 or size > max_bytes_for("video"):
        raise GalleryStorageError(
            f"This video is over the {MAX_VIDEO_MB} MB limit.",
            error_code="oversize", permanent=True)
    if not magic_matches(object_head_bytes(media.s3_key, 16),
                         media.filename or media.s3_key or ""):
        raise GalleryStorageError(
            "This file's content does not match its video type.",
            error_code="invalid_type", permanent=True)
    # Poster: download to /tmp (Lambda-writable), ffmpeg if present.
    suffix = os.path.splitext(media.s3_key or "")[1] or ".mp4"
    tmp_path = None
    try:
        fd, tmp_path = tempfile.mkstemp(suffix=suffix)
        os.close(fd)
        client.download_file(bucket_name(), media.s3_key, tmp_path)
        claimed_sha = str(getattr(media, "content_sha256", "") or "").lower()
        media.content_sha256 = file_sha256(tmp_path)
        if valid_sha256(claimed_sha) and media.content_sha256 and \
                claimed_sha != media.content_sha256:
            raise GalleryStorageError(
                "This file's content hash does not match the upload check.",
                error_code="invalid_type", permanent=True)
        poster = extract_video_poster(tmp_path)
    except Exception:
        poster = None
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
    media.poster_status = "none"
    if poster and media.s3_preview_key:
        try:
            _put_bytes(client, media.s3_preview_key, poster,
                       "image/jpeg", tier="preview")
            media.poster_status = "ready"
        except Exception:
            pass
    return None
