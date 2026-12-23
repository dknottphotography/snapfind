"""Moments backend — Flask API on AWS Lambda (pure AWS, 2026-12-18).

Frontend lives on Vercel; this API runs behind API Gateway (HTTP API)
via lambda_handler.py, data in DynamoDB (store.py), media in the
private S3 bucket (gallery_s3.py). No Render, no Cloudinary, no Neon.

Private galleries for couples: the photographer creates a gallery from
the couple's name, sets a 4-digit PIN, and shares the link or QR.
Admin uploads go browser-direct to S3 with presigned PUT URLs (API
Gateway's 10 MB payload limit makes proxied uploads impossible for
videos); a derivative Lambda then builds watermarked previews.

Local run:
    MOMENTS_DB=memory S3_BUCKET=... python app.py  # http://localhost:5000
"""
import io
import json
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from functools import wraps

import jwt
import qrcode
from flask import Flask, request, jsonify, send_file, abort
from flask_cors import CORS
from werkzeug.utils import secure_filename

import events_service
import gallery_s3
from events_service import EventServiceError, SelfieError
from gallery_s3 import GalleryStorageError
from config import Config
from store import (
    PRODUCTS, CoupleGallery, Event, EventMedia, GalleryMedia, User,
    get_store, normalize_product, user_product,
)

app = Flask(__name__)
app.config.from_object(Config)
# Defense in depth behind API Gateway's CORS: only our own origins.
CORS(app, resources={r"/api/*": {"origins": [
    "https://dknott.dknottphotography.in",
    "https://dknottai.dknottphotography.in",
    "http://localhost:3000",
]}})


def store():
    return get_store()


# Event/gallery date: auto-filled with the creation day in IST
# (photographer + clients are in India; Lambda runs UTC, so a plain
# UTC date would be yesterday between 00:00-05:30 IST). Stored
# values: "YYYY-MM-DD" = set, "" = admin explicitly cleared it,
# None = legacy record created before auto-fill (payloads fall back
# to the creation day so old galleries/events also show a date).
IST = timezone(timedelta(hours=5, minutes=30))


def _today_ist() -> str:
    return datetime.now(IST).date().isoformat()


def _created_date_ist(created_at) -> str:
    try:
        created = datetime.fromisoformat(str(created_at))
        if created.tzinfo is None:  # store writes naive UTC
            created = created.replace(tzinfo=timezone.utc)
        return created.astimezone(IST).date().isoformat()
    except (TypeError, ValueError):
        return _today_ist()


def _effective_date(value, created_at):
    """Date to show: stored date, creation day for legacy None,
    None when the admin cleared it ("")."""
    if value is None:
        return _created_date_ist(created_at)
    return value or None


def _parse_date_field(value, field, default_today=False):
    """(stored_value, error). None/absent -> today if default_today
    else None; "" -> "" (explicitly cleared, stays cleared)."""
    if value is None:
        return (_today_ist() if default_today else None), None
    if not isinstance(value, str):
        return None, f"{field} must be YYYY-MM-DD."
    value = value.strip()
    if not value:
        return "", None
    try:
        parsed = datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        return None, f"{field} must be a valid YYYY-MM-DD date."
    return parsed.isoformat(), None


# ---------------------------------------------------------------- auth helpers
# Moments and Events are separate products on one domain/backend: each
# account belongs to one product, tokens carry that product scope, and
# admin endpoints accept only their own product's admin scope. The same
# email may hold one account per product (separate passwords). Legacy
# accounts/tokens without a product are Moments.
def parse_product(data):
    """Product from a signup/login body; missing/empty = moments (legacy
    clients), anything else invalid = None (caller returns 400)."""
    value = (data or {}).get("product")
    if value is None or (isinstance(value, str) and not value.strip()):
        return "moments"
    return normalize_product(value)


def _product_error():
    return jsonify({
        "error": "Product must be 'moments' or 'events'.",
    }), 400


def make_token(user) -> str:
    product = user_product(user)
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user.id),
        "role": user.role,
        "product": product,
        "scope": f"{product}:{user.role}",
        # Revocation: checked against user.token_version on every
        # request; bumped on password/role/active changes.
        "tv": int(getattr(user, "token_version", 0) or 0),
        "iat": now,
        "exp": now + timedelta(hours=24),
    }
    return jwt.encode(payload, app.config["JWT_SECRET"], algorithm="HS256")


def get_current_auth():
    """(user, product, scope) for a valid account token, else None.

    A token whose product claim is invalid or does not match the
    account's product is invalid (401), as are guest gallery/event
    tokens. Legacy tokens without product/scope claims are Moments.
    """
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        return None
    try:
        data = jwt.decode(auth[7:], app.config["JWT_SECRET"], algorithms=["HS256"])
        if data.get("type") in ("gallery", "event"):
            return None
        user = store().get_user(str(data["sub"]))
    except Exception:
        return None
    if user is None:
        return None
    if "product" in data:
        product = normalize_product(data.get("product"))
        if product is None:
            return None
    else:
        product = "moments"  # legacy token
    if product != user_product(user):
        return None
    scope = data.get("scope")
    if scope is not None and not (
            isinstance(scope, str) and scope.startswith(f"{product}:")):
        return None
    # Token revocation. Legacy tokens carry no "tv" claim and are
    # accepted only while the account's version is still 0; any
    # password/role/active change bumps it and forces re-login.
    try:
        token_version = int(data.get("tv", 0))
    except (TypeError, ValueError):
        return None
    if token_version != int(getattr(user, "token_version", 0) or 0):
        return None
    return user, product, scope or f"{product}:{user.role}"


def get_current_user():
    auth = get_current_auth()
    return auth[0] if auth else None


def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        auth = get_current_auth()
        if not auth:
            return jsonify({"error": "Authentication required"}), 401
        user, product, scope = auth
        if not user.is_active:
            return jsonify({"error": "This account has been disabled."}), 401
        request.current_user = user
        request.current_product = product
        request.current_scope = scope
        return fn(*args, **kwargs)
    return wrapper


def admin_required(product):
    """Admin of one product only: a valid login for the other product
    (or a non-admin) gets 403; no/invalid token gets 401."""
    product = normalize_product(product)
    if product is None:
        raise ValueError(f"admin_required product must be one of {PRODUCTS}")

    def decorator(fn):
        @wraps(fn)
        @login_required
        def wrapper(*args, **kwargs):
            if request.current_user.role != "admin":
                return jsonify({"error": "Admin only"}), 403
            if request.current_product != product:
                return jsonify({
                    "error": "This admin login is for "
                             f"{request.current_product}, not {product}.",
                    "product": request.current_product,
                    "required_product": product,
                }), 403
            return fn(*args, **kwargs)
        return wrapper
    return decorator


def is_owner(user, product=None) -> bool:
    """The main admin of a product: its seeded ADMIN_EMAIL account.

    Each product has its own seeded record, so the Moments owner and
    the Events owner are different accounts. With no product given,
    either product's seeded admin counts as an owner.
    """
    if (user.email or "").strip().lower() != (
            app.config.get("ADMIN_EMAIL") or "").strip().lower():
        return False
    if product is None:
        return True
    return user_product(user) == normalize_product(product)


# ------------------------------------------------- rate limiting / lockout
# Fixed-window counters in DynamoDB (moments-rate-limits, TTL) with an
# in-memory fallback for local/tests (store.py). Keys are hashed in
# the store, so raw IPs/emails are never persisted.
FAIL_LIMIT = 5            # wrong PIN/password attempts…
FAIL_WINDOW_SECONDS = 15 * 60   # …per 15 minutes, then locked out
SEARCH_LIMIT = 10         # guest selfie searches…
SEARCH_WINDOW_SECONDS = 60 * 60  # …per hour per IP per event


def _client_ip() -> str:
    # serverless-wsgi sets REMOTE_ADDR from API Gateway's sourceIp.
    ip = (request.remote_addr or "").strip()
    if not ip:
        ip = (request.headers.get("X-Forwarded-For") or "") \
            .split(",")[0].strip()
    return ip or "unknown"


def _rate_key(kind: str, ident: str) -> str:
    return f"{kind}:{ident}:{_client_ip()}"


def _too_many(retry_after: int):
    minutes = max(1, -(-int(retry_after) // 60))
    resp = jsonify({
        "error": "Too many incorrect attempts. Please try again in "
                 f"{minutes} minute{'s' if minutes != 1 else ''}.",
        "retry_after": retry_after,
        "locked": True,
    })
    resp.status_code = 429
    resp.headers["Retry-After"] = str(retry_after)
    return resp


def _lockout_response(key: str):
    """429 response if this key is locked out, else None."""
    try:
        retry = store().rate_limit_retry_after(key, FAIL_LIMIT)
    except Exception:
        return None  # limiter down must not lock everyone out
    return _too_many(retry) if retry else None


def _record_failure(key: str):
    """Record a failed attempt; return a 429 lockout response when
    this failure reaches the limit (so the timer starts on the 5th
    wrong try, not the 6th), else None."""
    try:
        hits = store().rate_limit_hit(key, FAIL_WINDOW_SECONDS)
        if hits >= FAIL_LIMIT:
            retry = store().rate_limit_retry_after(key, FAIL_LIMIT) \
                or FAIL_WINDOW_SECONDS
            return _too_many(retry)
    except Exception:
        pass
    return None


def _clear_failures(key: str) -> None:
    try:
        store().rate_limit_clear(key)
    except Exception:
        pass


# ------------------------------------------------- couple's gallery tokens
def make_gallery_token(gallery, role="client") -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "type": "gallery",
        "gallery": gallery.slug,
        "role": role if role in ("client", "guest") else "client",
        "iat": now,
        "exp": now + timedelta(hours=app.config["GALLERY_TOKEN_TTL_HOURS"]),
    }
    return jwt.encode(payload, app.config["JWT_SECRET"], algorithm="HS256")


def get_gallery_token_data():
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        return None
    try:
        data = jwt.decode(auth[7:], app.config["JWT_SECRET"], algorithms=["HS256"])
    except Exception:
        return None
    if data.get("type") != "gallery":
        return None
    return data


def get_gallery_slug():
    data = get_gallery_token_data()
    return data.get("gallery") if data else None


def get_gallery_role():
    """client|guest from token; legacy tokens (no role) = client."""
    data = get_gallery_token_data() or {}
    return data.get("role") if data.get("role") in ("client", "guest") else "client"


def gallery_token_required(fn):
    @wraps(fn)
    def wrapper(slug, *args, **kwargs):
        token_slug = get_gallery_slug()
        if not token_slug or token_slug != slug.strip().lower():
            return jsonify({"error": "This gallery needs its passcode."}), 401
        return fn(slug, *args, **kwargs)
    return wrapper


# ---------------------------------------------------------------- payloads
def _public_base() -> str:
    if app.config["BACKEND_URL"]:
        return app.config["BACKEND_URL"]
    return request.host_url.rstrip("/")


def _frontend_base() -> str:
    return app.config["FRONTEND_URL"] or _public_base()


def _gallery_url(gallery) -> str:
    return f"{_frontend_base()}/couple-gallery?gallery={gallery.slug}"


def _gallery_share_url(gallery) -> str:
    """WhatsApp/copy share link on the pretty frontend domain:
    /g/<slug> is rewritten by Vercel (frontend/vercel.json) to the
    backend OG page /api/gallery/<slug>/share — crawlers get the
    per-gallery preview image, humans are redirected to the gallery.
    Never expose the raw execute-api host in a shared link."""
    return f"{_frontend_base()}/g/{gallery.slug}"


def _event_share_url(event) -> str:
    """Pretty /e/<slug> share link; Vercel rewrites it to the backend
    OG page /api/events/<slug>/share (see _gallery_share_url)."""
    return f"{_frontend_base()}/e/{event.slug}"


_CRAWLER_RE = re.compile(
    r"whatsapp|facebookexternalhit|facebot|twitterbot|linkedinbot|"
    r"slackbot|telegrambot|discordbot|pinterest|googlebot|bingbot|"
    r"applebot|skypeuripreview", re.I)


def _share_page(title, desc, share_url, image_url, target_url):
    """OG HTML for crawlers; humans are redirected to the real page."""
    import html as _html
    from flask import redirect as _redirect
    if not _CRAWLER_RE.search(request.headers.get("User-Agent", "")):
        return _redirect(target_url, code=302)
    t = _html.escape(title, quote=True)
    d = _html.escape(desc, quote=True)
    u = _html.escape(share_url, quote=True)
    i = _html.escape(image_url, quote=True)
    target = _html.escape(target_url, quote=True)
    page = f"""<!DOCTYPE html><html><head><meta charset="utf-8">
<title>{t}</title>
<meta property="og:title" content="{t}" />
<meta property="og:description" content="{d}" />
<meta property="og:type" content="website" />
<meta property="og:url" content="{u}" />
<meta property="og:image" content="{i}" />
<meta property="og:image:type" content="image/jpeg" />
<meta name="twitter:card" content="summary_large_image" />
<meta name="twitter:title" content="{t}" />
<meta name="twitter:description" content="{d}" />
<meta name="twitter:image" content="{i}" />
</head><body><a href="{target}">Open</a></body></html>"""
    return page, 200, {"Content-Type": "text/html; charset=utf-8",
                       "Cache-Control": "public, max-age=300"}


def _share_image_response(preview_key):
    data = gallery_s3.share_image_jpeg(
        gallery_s3.get_object_bytes(preview_key))
    return data, 200, {"Content-Type": "image/jpeg",
                       "Content-Length": str(len(data)),
                       "Cache-Control": "public, max-age=86400"}


def _normalize_contact(raw):
    """(normalized, error) — same rules as gallery contact_number."""
    raw = re.sub(r"[\s\-()]", "", str(raw or ""))
    if raw and not re.fullmatch(r"\+?\d{7,15}", raw):
        return None, "Contact number must be digits, e.g. +919876543210."
    if raw and not raw.startswith("+") and len(raw) == 10:
        raw = "+91" + raw
    return raw, None


def _gallery_media(gallery):
    return store().list_media_by_gallery(gallery.id)


def _gallery_media_count(gallery) -> int:
    return len([m for m in _gallery_media(gallery) if m.status != "processing"])


DOWNLOAD_MODES = ("originals", "optimized", "off")
# Keep in sync with frontend/components/galleryThemes.js (existing ids
# preserved so stored themes keep working; gradient ids appended).
GALLERY_THEMES = (
    "", "ivory", "wine", "blush", "sage", "forest", "charcoal",
    "midnight", "espresso", "sand", "linen",
    "wine-rose", "peach-gold", "lavender-dream", "sage-gradient",
    "royal-navy-gold", "blush-gradient", "emerald", "sunset",
    "monochrome",
)


def _json_list(raw):
    try:
        value = json.loads(raw or "[]")
        return value if isinstance(value, list) else []
    except Exception:
        return []


def gallery_collaborators(gallery):
    return _json_list(getattr(gallery, "collaborators_json", "[]"))


def gallery_visitors(gallery):
    return _json_list(getattr(gallery, "visitors_json", "[]"))


def gallery_stored_folders(gallery):
    return [str(f).strip() for f in _json_list(
        getattr(gallery, "folders_json", "[]")) if str(f).strip()]


def gallery_folders(gallery):
    """Stored (possibly empty) folders + folders present on media."""
    out, seen = [], set()
    for name in gallery_stored_folders(gallery):
        if name.lower() not in seen:
            seen.add(name.lower()); out.append(name)
    for m in _gallery_media(gallery):
        name = _effective_folder(m.folder, m.media_type) or "General"
        if name.lower() not in seen:
            seen.add(name.lower()); out.append(name)
    return out


def _remember_gallery_folder(gallery, name):
    name = (name or "").strip()[:80]
    if not name or name.lower() in ("general", "all", "all photos", "custom…"):
        return
    folders = gallery_stored_folders(gallery)
    if name.lower() not in {f.lower() for f in folders}:
        folders.append(name)
        gallery.folders_json = json.dumps(folders[:100])


def gallery_is_live(gallery) -> bool:
    """Online and not past expiry date (YYYY-MM-DD, inclusive)."""
    if not getattr(gallery, "is_online", True):
        return False
    expiry = (getattr(gallery, "expiry_date", None) or "").strip()
    if expiry:
        today = datetime.now(timezone.utc).date().isoformat()
        if today > expiry[:10]:
            return False
    return True


def _bump_gallery_counter(gallery, field):
    try:
        setattr(gallery, field, int(getattr(gallery, field, 0) or 0) + 1)
        store().put_gallery(gallery)
    except Exception:
        pass  # insights must never break guest access


def _bump_event_counter(event, field):
    try:
        setattr(event, field, int(getattr(event, field, 0) or 0) + 1)
        store().put_event(event)
    except Exception:
        pass  # insights must never break guest access


def gallery_payload(gallery, access="owner") -> dict:
    """Admin payload ONLY (list/detail/settings). pin_display fields
    live here and nowhere guest-facing."""
    return {
        "id": gallery.id,
        "name": gallery.name,
        "slug": gallery.slug,
        "gallery_url": _gallery_url(gallery),
        "share_url": _gallery_share_url(gallery),
        "qr_url": f"{_public_base()}/api/gallery/{gallery.slug}/qr.png",
        "has_passcode": gallery.has_passcode,
        "pin_display": getattr(gallery, "pin_display", None),
        "guest_pin_enabled": bool(getattr(gallery, "guest_pin_enabled", False)),
        "has_guest_pin": gallery.has_guest_pin,
        "guest_pin_display": getattr(gallery, "guest_pin_display", None),
        "client_download": getattr(gallery, "client_download", None) or "optimized",
        "guest_download": getattr(gallery, "guest_download", None) or "optimized",
        "is_online": bool(getattr(gallery, "is_online", True)),
        "is_live": gallery_is_live(gallery),
        "gallery_date": _effective_date(
            getattr(gallery, "gallery_date", None), gallery.created_at),
        "expiry_date": getattr(gallery, "expiry_date", None),
        "visitor_form_enabled": bool(getattr(gallery, "visitor_form_enabled", False)),
        "cta_enabled": bool(getattr(gallery, "cta_enabled", False)),
        "cta_text": getattr(gallery, "cta_text", "") or "",
        "cta_url": getattr(gallery, "cta_url", "") or "",
        "theme": getattr(gallery, "theme", "") or "",
        "contact_number": getattr(gallery, "contact_number", "") or "",
        "collaborators": gallery_collaborators(gallery),
        "access": access,
        "insights": {
            "views": int(getattr(gallery, "views", 0) or 0),
            "pin_opens": int(getattr(gallery, "pin_opens", 0) or 0),
            "incorrect_pin_attempts": int(
                getattr(gallery, "incorrect_pin_attempts", 0) or 0),
            "downloads": int(getattr(gallery, "downloads", 0) or 0),
            "visitors": len(gallery_visitors(gallery)),
        },
        "folders": gallery_folders(gallery),
        "cover_media_id": gallery.cover_media_id,
        "media_count": _gallery_media_count(gallery),
        "created_at": gallery.created_at,
    }


def gallery_media_payload(item, admin=False, gallery=None, role="client") -> dict:
    """Presigned-URL payload. Clean photo originals are never exposed
    to guests; admin=True (admin endpoints only) adds clean_url, the
    presigned original, so the logo editor can preview one logo on the
    clean photo instead of overlaying the watermarked delivered photo.

    While status is processing/uploaded (derivatives pending), photo
    URLs are empty rather than pointing at the clean original; the
    frontend shows a processing placeholder and refetches.
    """
    media_type = item.media_type or "photo"
    status = item.status or "ready"
    url = display_url = download_url = ""
    download_original_url = download_optimized_url = ""
    download_mode = "off"
    if media_type == "photo":
        if status == "ready":
            full_key = item.s3_full_key or item.s3_preview_key
            url = gallery_s3.presigned_url(full_key) or ""
            display_url = gallery_s3.presigned_url(item.s3_preview_key) or url
            download_name = os.path.splitext(item.filename or "photo")[0] + ".jpg"
            mode = "optimized" if admin or gallery is None else (
                getattr(gallery, "client_download", None) if role == "client"
                else getattr(gallery, "guest_download", None)) or "optimized"
            download_mode = mode
            if mode != "off":
                download_optimized_url = gallery_s3.presigned_url(
                    full_key, download_filename=download_name) or url
            if mode == "originals":
                # Only when photographer explicitly allowed originals
                # for this role; optimized guests never receive this URL.
                download_original_url = gallery_s3.presigned_url(
                    item.s3_key, download_filename=item.filename or download_name) or ""
            download_url = download_original_url or download_optimized_url
    else:
        if status in ("uploaded", "ready"):
            url = gallery_s3.presigned_url(item.s3_key) or ""
            # Poster only if derivative Lambda actually made one.
            # s3_preview_key is preset deterministically at presign
            # time, so key-set does NOT mean the poster object exists
            # (ffmpeg poster extraction can fail) — check existence,
            # else poster points at a missing object = blank tile.
            # Never fall back to the video URL either: frontend would
            # use it as poster/<img> src. Empty means "no poster —
            # show a video frame instead".
            display_url = (
                gallery_s3.presigned_url(item.s3_preview_key)
                if item.s3_preview_key
                and gallery_s3.object_exists(item.s3_preview_key)
                else ""
            ) or ""
            mode = "optimized" if admin or gallery is None else (
                getattr(gallery, "client_download", None) if role == "client"
                else getattr(gallery, "guest_download", None)) or "optimized"
            download_mode = mode
            if mode != "off":
                download_optimized_url = url
            if mode == "originals":
                download_original_url = gallery_s3.presigned_url(
                    item.s3_key, download_filename=item.filename or "video.mp4"
                ) or url
            download_url = download_original_url or download_optimized_url
    payload = {
        "id": item.id,
        "gallery_id": item.gallery_id,
        "filename": item.filename,
        "url": url,
        "display_url": display_url,
        "download_url": download_url,
        "download_mode": download_mode,
        "download_original_url": download_original_url,
        "download_optimized_url": download_optimized_url,
        "media_type": media_type,
        "storage_provider": "s3",
        "status": status,
        "wm_size": item.wm_size,
        "wm_position": getattr(item, "wm_position", None) or "left",
        "folder": _effective_folder(item.folder, media_type),
        "sort_order": int(getattr(item, "sort_order", 0) or 0),
        "created_at": item.created_at,
    }
    if admin and media_type == "photo":
        payload["clean_url"] = gallery_s3.presigned_url(
            item.s3_key, expires=15 * 60) or ""
        payload["processing_error"] = getattr(item, "processing_error", None)
        # Admin fallback: derivatives pending/failed (or ready record
        # whose preview object is missing — frontend onError swaps)
        # must never be a blank tile. Show the clean original to the
        # photographer only; guests still get no URL until ready.
        if status != "ready" and payload["clean_url"]:
            payload["display_url"] = payload["clean_url"]
            payload["url"] = payload["url"] or payload["clean_url"]
            payload["preview_fallback"] = "original"
        payload["has_logo"] = bool(getattr(item, "has_logo", False))
        payload["logo_score"] = float(getattr(item, "logo_score", 0) or 0)
        payload["logo_override"] = getattr(item, "logo_override", "") or ""
        try:
            payload["edit"] = json.loads(getattr(item, "edit_json", "{}") or "{}")
        except Exception:
            payload["edit"] = {}
    return payload


def _slug_suffix() -> str:
    """6-char random suffix so gallery/event links cannot be guessed
    from the couple/event name alone (existing slugs are unchanged)."""
    alphabet = "abcdefghijklmnopqrstuvwxyz0123456789"
    return "".join(secrets.choice(alphabet) for _ in range(6))


def make_gallery_slug(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:33] \
        or "gallery"
    while True:
        slug = f"{base}-{_slug_suffix()}"
        if not store().get_gallery_by_slug(slug):
            return slug


def _effective_folder(folder_name: str, media_type: str) -> str:
    """Videos uploaded into General go to their own Wedding Videos folder."""
    folder = (folder_name or "").strip()
    if media_type == "video" and folder.lower() in ("", "general"):
        return "Wedding Videos"
    return folder


def _folder_sub(folder_name: str) -> str:
    if not folder_name:
        return ""
    return re.sub(r"[^a-z0-9]+", "-", folder_name.lower()).strip("-")[:40]


def _media_type_for(filename: str):
    ext = secure_filename(filename or "").rsplit(".", 1)[-1].lower() \
        if "." in (filename or "") else ""
    if ext in gallery_s3.IMAGE_EXTS:
        return "photo"
    if ext in gallery_s3.VIDEO_EXTS:
        return "video"
    return None


# ---------------------------------------------------------------- public
@app.get("/api/health")
def health():
    # Public endpoint: status only, no infra details (bucket/table
    # names, region) for unauthenticated callers.
    return jsonify({"status": "ok", "gallery_storage": "s3", "database": "dynamodb"})


@app.get("/api/gallery/<slug>")
def gallery_public(slug):
    gallery = store().get_gallery_by_slug(slug.strip().lower())
    if not gallery:
        return jsonify({"error": "Gallery not found"}), 404
    _bump_gallery_counter(gallery, "views")
    return jsonify({"gallery": {
        "name": gallery.name,
        "slug": gallery.slug,
        "is_online": gallery_is_live(gallery),
        "gallery_date": _effective_date(
            getattr(gallery, "gallery_date", None), gallery.created_at),
        "theme": getattr(gallery, "theme", "") or "",
        "visitor_form_enabled": bool(getattr(gallery, "visitor_form_enabled", False)),
        "media_count": _gallery_media_count(gallery),
        # Client request: cover/DP photo displays on PIN page and
        # WhatsApp preview (watermarked preview only, never original).
        "cover_url": _gallery_cover_url(gallery),
    }})


@app.post("/api/gallery/<slug>/unlock")
def gallery_unlock(slug):
    gallery = store().get_gallery_by_slug(slug.strip().lower())
    if not gallery:
        return jsonify({"error": "Gallery not found"}), 404
    key = _rate_key("gallery-pin", gallery.slug)
    locked = _lockout_response(key)
    if locked:
        return locked
    if not gallery_is_live(gallery):
        return jsonify({"error": "This gallery is currently offline. "
                                 "Please contact your photographer.",
                        "offline": True}), 403
    data = request.get_json(force=True, silent=True) or {}
    passcode = (data.get("passcode") or "").strip()
    if gallery.check_passcode(passcode):
        role = "client"
    elif gallery.check_guest_pin(passcode):
        role = "guest"
    else:
        locked = _record_failure(key)
        _bump_gallery_counter(gallery, "incorrect_pin_attempts")
        if locked:
            return locked
        return jsonify({"error": "Wrong passcode — ask your photographer for the gallery passcode."}), 401
    _clear_failures(key)
    _bump_gallery_counter(gallery, "pin_opens")
    return jsonify({
        "token": make_gallery_token(gallery, role),
        "role": role,
        "expires_in_hours": app.config["GALLERY_TOKEN_TTL_HOURS"],
        "gallery": {"name": gallery.name, "slug": gallery.slug},
    })


@app.get("/api/gallery/<slug>/qr.png")
def gallery_qr(slug):
    gallery = store().get_gallery_by_slug(slug.strip().lower())
    if not gallery:
        return jsonify({"error": "Gallery not found"}), 404
    img = qrcode.make(_gallery_url(gallery), box_size=10, border=2)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return send_file(buf, mimetype="image/png",
                     download_name=f"{gallery.slug}-gallery-qr.png")


@app.get("/api/gallery/<slug>/share")
def gallery_share(slug):
    gallery = store().get_gallery_by_slug(slug.strip().lower())
    if not gallery:
        return jsonify({"error": "Gallery not found"}), 404
    return _share_page(
        f"{gallery.name or 'Private Gallery'} — Dknott",
        "Your private photo gallery from Dknott Photography. "
        "Open it with the PIN from your photographer.",
        _gallery_share_url(gallery),
        f"{_public_base()}/api/gallery/{gallery.slug}/share.jpg",
        _gallery_url(gallery))


@app.get("/api/gallery/<slug>/share.jpg")
def gallery_share_image(slug):
    gallery = store().get_gallery_by_slug(slug.strip().lower())
    if not gallery:
        return jsonify({"error": "Gallery not found"}), 404
    cover = _gallery_cover_media(gallery)
    # Watermarked preview only, never the clean original.
    return _share_image_response(
        cover.s3_preview_key if cover else None)


@app.get("/api/gallery/<slug>/media")
@gallery_token_required
def gallery_media(slug):
    gallery = store().get_gallery_by_slug(slug.strip().lower())
    if not gallery:
        return jsonify({"error": "Gallery not found"}), 404
    if not gallery_is_live(gallery):
        return jsonify({"error": "This gallery is currently offline.",
                        "offline": True}), 403
    role = get_gallery_role()
    items = [m for m in _gallery_media(gallery)
             if m.status == "ready"
             or (m.media_type == "video" and m.status == "uploaded")]
    return jsonify({
        "media": [gallery_media_payload(p, gallery=gallery, role=role)
                  for p in items],
        "gallery": gallery.name, "role": role,
        "folders": gallery_folders(gallery),
        "download_mode": (getattr(gallery, "client_download", None)
                          if role == "client" else
                          getattr(gallery, "guest_download", None)) or "optimized",
        "visitor_form_enabled": bool(getattr(gallery, "visitor_form_enabled", False)),
        "cta": ({"text": gallery.cta_text, "url": gallery.cta_url}
                if getattr(gallery, "cta_enabled", False)
                and (gallery.cta_text or "").strip() else None),
        "theme": getattr(gallery, "theme", "") or "",
        "gallery_date": _effective_date(
            getattr(gallery, "gallery_date", None), gallery.created_at),
    })


@app.post("/api/gallery/<slug>/visitor")
@gallery_token_required
def gallery_visitor(slug):
    gallery = store().get_gallery_by_slug(slug.strip().lower())
    if not gallery:
        return jsonify({"error": "Gallery not found"}), 404
    if not getattr(gallery, "visitor_form_enabled", False):
        return jsonify({"error": "Visitor form is not enabled."}), 403
    data = request.get_json(force=True, silent=True) or {}
    name = (data.get("name") or "").strip()[:120]
    email = (data.get("email") or "").strip().lower()[:160]
    phone = (data.get("phone") or "").strip()[:32]
    if not name:
        return jsonify({"error": "Please enter your name."}), 400
    if email and not EMAIL_RE.match(email):
        return jsonify({"error": "Please enter a valid email address."}), 400
    if phone and not PHONE_RE.match(phone):
        return jsonify({"error": "Please enter a valid phone number."}), 400
    visitors = gallery_visitors(gallery)
    visitors.append({"name": name, "email": email, "phone": phone,
                     "role": get_gallery_role(),
                     "at": datetime.now(timezone.utc).isoformat()})
    gallery.visitors_json = json.dumps(visitors[-500:])
    store().put_gallery(gallery)
    return jsonify({"ok": True}), 201


@app.post("/api/gallery/<slug>/download-count")
@gallery_token_required
def gallery_download_count(slug):
    gallery = store().get_gallery_by_slug(slug.strip().lower())
    if not gallery:
        return jsonify({"error": "Gallery not found"}), 404
    _bump_gallery_counter(gallery, "downloads")
    return jsonify({"ok": True})


@app.get("/api/og/gallery")
def gallery_og():
    """HTML with Open Graph tags for link-preview crawlers.

    Vercel rewrites crawler user-agents on /couple-gallery?gallery=<slug>
    to this endpoint (query string preserved); real browsers get the
    static page. See frontend/vercel.json.
    """
    import html as _html

    slug = (request.args.get("gallery") or "").strip().lower()
    gallery = store().get_gallery_by_slug(slug) if slug else None
    if gallery is None:
        abort(404)
    # Stable share.jpg (never expiring presigned URL / SVG).
    cover_url = f"{_public_base()}/api/gallery/{gallery.slug}/share.jpg"
    name = _html.escape(gallery.name or "Private Gallery", quote=True)
    url = _html.escape(_gallery_share_url(gallery), quote=True)
    image = _html.escape(cover_url, quote=True)
    desc = ("Your private photo gallery from Dknott Photography. "
            "Open it with the PIN from your photographer.")
    page = f"""<!DOCTYPE html><html><head><meta charset="utf-8">
<title>{name} — Private Gallery</title>
<meta property="og:title" content="{name} — Private Gallery" />
<meta property="og:description" content="{desc}" />
<meta property="og:type" content="website" />
<meta property="og:url" content="{url}" />
<meta property="og:image" content="{image}" />
<meta name="twitter:card" content="summary_large_image" />
<meta name="twitter:title" content="{name} — Private Gallery" />
<meta name="twitter:description" content="{desc}" />
<meta name="twitter:image" content="{image}" />
</head><body><a href="{url}">Open your private gallery</a></body></html>"""
    return page, 200, {"Content-Type": "text/html; charset=utf-8"}


# ---------------------------------------------------------------- auth
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_RE = re.compile(r"^[+\d][\d\s\-()]{6,18}$")


@app.post("/api/auth/signup")
def signup():
    data = request.get_json(force=True, silent=True) or {}
    product = parse_product(data)
    if product is None:
        return _product_error()
    # Invite-only studio: public signup is closed. Existing accounts
    # and login are unaffected; the owner creates/promotes accounts.
    return jsonify({
        "error": "Accounts are invite-only. Please contact "
                 "Dknott Photography for access.",
    }), 403
    name = (data.get("name") or "").strip()
    email = (data.get("email") or "").strip().lower()
    phone = (data.get("phone") or "").strip()
    password = data.get("password") or ""
    if not name:
        return jsonify({"error": "Please enter your name."}), 400
    if not EMAIL_RE.match(email):
        return jsonify({"error": "Please enter a valid email address."}), 400
    if not PHONE_RE.match(phone):
        return jsonify({"error": "Please enter a valid phone number."}), 400
    if len(password) < 10:
        return jsonify({"error": "Password must be at least 10 characters."}), 400
    # One account per email per product; the other product may still
    # sign the same email up separately.
    if store().get_user_by_email(email, product):
        return jsonify({"error": "An account with this email already exists."}), 409
    user = User(name=name, email=email, phone=phone, role="guest",
                product=product)
    user.set_password(password)
    store().put_user(user)
    return jsonify({
        "token": make_token(user), "user": user.to_dict(),
        "product": product, "scope": f"{product}:{user.role}",
    }), 201


@app.post("/api/auth/login")
def login():
    data = request.get_json(force=True, silent=True) or {}
    product = parse_product(data)
    if product is None:
        return _product_error()
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""
    key = _rate_key("login", f"{product}:{email}")
    locked = _lockout_response(key)
    if locked:
        return locked
    ensure_admin()
    user = store().get_user_by_email(email, product)
    if not user or not user.check_password(password):
        locked = _record_failure(key)
        if locked:
            return locked
        return jsonify({"error": "Invalid email or password."}), 401
    _clear_failures(key)
    if not user.is_active:
        return jsonify({"error": "This account has been disabled. Contact the administrator."}), 403
    return jsonify({
        "token": make_token(user), "user": user.to_dict(),
        "product": product, "scope": f"{product}:{user.role}",
    })


@app.get("/api/auth/me")
@login_required
def me():
    u = request.current_user.to_dict()
    u["product"] = request.current_product
    u["scope"] = request.current_scope
    u["is_owner"] = is_owner(request.current_user, request.current_product)
    return jsonify({"user": u})


@app.patch("/api/auth/me")
@login_required
def update_me():
    """Account settings: default WhatsApp contact number (used in
    share text when a gallery has no contact of its own)."""
    data = request.get_json(force=True, silent=True) or {}
    if "default_contact_number" not in data:
        return jsonify({"error": "Nothing to update."}), 400
    raw, error = _normalize_contact(data.get("default_contact_number"))
    if error:
        return jsonify({"error": error}), 400
    request.current_user.default_contact_number = raw
    store().put_user(request.current_user)
    u = request.current_user.to_dict()
    u["product"] = request.current_product
    u["scope"] = request.current_scope
    u["is_owner"] = is_owner(request.current_user, request.current_product)
    return jsonify({"user": u})


# ------------------------------------------------- admin: couple's galleries
def _gallery_access(gallery):
    """owner|edit|view|None for current admin user."""
    if gallery is None:
        return None
    if gallery.admin_id == request.current_user.id:
        return "owner"
    for c in gallery_collaborators(gallery):
        if c.get("user_id") == request.current_user.id:
            return "edit" if c.get("role") == "edit" else "view"
    return None


def _own_gallery_or_none(gallery_id):
    """Owner or edit-collaborator (mutating endpoints)."""
    gallery = store().get_gallery(str(gallery_id))
    return gallery if _gallery_access(gallery) in ("owner", "edit") else None


def _accessible_gallery_or_none(gallery_id):
    gallery = store().get_gallery(str(gallery_id))
    return gallery if _gallery_access(gallery) else None


@app.get("/api/admin/galleries")
@admin_required("moments")
def list_galleries():
    own = store().list_galleries_by_admin(request.current_user.id)
    seen = {g.id for g in own}
    out = [gallery_payload(g, "owner") for g in own]
    for g in store().list_all_galleries():
        if g.id in seen:
            continue
        access = _gallery_access(g)
        if access:
            out.append(gallery_payload(g, access))
    return jsonify({"galleries": out})


@app.post("/api/admin/galleries")
@admin_required("moments")
def create_gallery():
    data = request.get_json(force=True, silent=True) or {}
    name = (data.get("name") or "").strip()
    if not name:
        return jsonify({"error": "Please enter the couple's name."}), 400
    gallery_date, error = _parse_date_field(
        data.get("gallery_date"), "gallery_date", default_today=True)
    if error:
        return jsonify({"error": error}), 400
    gallery = CoupleGallery(
        name=name, slug=make_gallery_slug(name),
        admin_id=request.current_user.id,
        gallery_date=gallery_date,
    )
    store().put_gallery(gallery)
    return jsonify({"gallery": gallery_payload(gallery)}), 201


@app.delete("/api/admin/galleries/<gallery_id>")
@admin_required("moments")
def delete_gallery(gallery_id):
    gallery = store().get_gallery(str(gallery_id))
    if gallery is None or gallery.admin_id != request.current_user.id:
        return jsonify({"error": "Only the gallery owner can delete it."}), 403
    for item in _gallery_media(gallery):
        _delete_gallery_media_files(item)
        store().delete_media(item.id)
    store().delete_gallery(gallery.id)
    return jsonify({"ok": True})


@app.put("/api/admin/galleries/<gallery_id>/passcode")
@admin_required("moments")
def set_gallery_passcode(gallery_id):
    gallery = _own_gallery_or_none(gallery_id)
    if gallery is None:
        return jsonify({"error": "Not your gallery."}), 403
    data = request.get_json(force=True, silent=True) or {}
    # Client PIN (legacy field name passcode). Absent = unchanged,
    # empty string = clear.
    if "passcode" in data:
        passcode = (data.get("passcode") or "").strip()
        if not passcode:
            gallery.clear_passcode()
        elif not re.fullmatch(r"\d{4}", passcode):
            return jsonify({"error": "The PIN must be exactly 4 digits."}), 400
        else:
            gallery.set_passcode(passcode)
    if "guest_pin_enabled" in data and not data["guest_pin_enabled"]:
        gallery.clear_guest_pin()
    elif "guest_passcode" in data:
        guest = (data.get("guest_passcode") or "").strip()
        if not guest:
            gallery.clear_guest_pin()
        elif not re.fullmatch(r"\d{4}", guest):
            return jsonify({"error": "The guest PIN must be exactly 4 digits."}), 400
        elif guest == getattr(gallery, "pin_display", None):
            return jsonify({"error": "Guest PIN must differ from client PIN."}), 400
        else:
            gallery.set_guest_pin(guest)
    elif data.get("guest_pin_enabled") and not gallery.has_guest_pin:
        return jsonify({"error": "Set a 4-digit guest PIN when turning it on."}), 400
    store().put_gallery(gallery)
    return jsonify({"has_passcode": gallery.has_passcode,
                    "pin_display": gallery.pin_display,
                    "guest_pin_enabled": gallery.guest_pin_enabled,
                    "has_guest_pin": gallery.has_guest_pin,
                    "guest_pin_display": gallery.guest_pin_display,
                    "gallery_url": _gallery_url(gallery),
                    "gallery": gallery_payload(gallery, _gallery_access(gallery))})


@app.put("/api/admin/galleries/<gallery_id>/cover")
@admin_required("moments")
def set_gallery_cover(gallery_id):
    gallery = _own_gallery_or_none(gallery_id)
    if gallery is None:
        return jsonify({"error": "Not your gallery."}), 403
    data = request.get_json(force=True, silent=True) or {}
    media_id = data.get("media_id")
    if media_id is None:
        gallery.cover_media_id = None
        store().put_gallery(gallery)
        return jsonify({"cover_media_id": None,
                        "cover_url": _gallery_cover_url(gallery)})
    item = store().get_media(str(media_id))
    if item is None or item.gallery_id != gallery.id:
        return jsonify({"error": "That photo is not in this gallery."}), 400
    gallery.cover_media_id = item.id
    store().put_gallery(gallery)
    return jsonify({"cover_media_id": item.id,
                    "cover_url": _gallery_cover_url(gallery)})


@app.put("/api/admin/galleries/<gallery_id>/rename")
@admin_required("moments")
def rename_gallery(gallery_id):
    gallery = _own_gallery_or_none(gallery_id)
    if gallery is None:
        return jsonify({"error": "Not your gallery."}), 403
    data = request.get_json(force=True, silent=True) or {}
    name = (data.get("name") or "").strip()
    if not name:
        return jsonify({"error": "Please enter the couple's name."}), 400
    if len(name) > 120:
        return jsonify({"error": "That name is too long."}), 400
    gallery.name = name
    store().put_gallery(gallery)
    return jsonify({"gallery": gallery_payload(gallery)})


@app.get("/api/admin/galleries/<gallery_id>/settings")
@admin_required("moments")
def get_gallery_settings(gallery_id):
    gallery = _accessible_gallery_or_none(gallery_id)
    if gallery is None:
        return jsonify({"error": "Not your gallery."}), 403
    return jsonify({"gallery": gallery_payload(gallery, _gallery_access(gallery)),
                    "visitors": gallery_visitors(gallery)})


@app.patch("/api/admin/galleries/<gallery_id>/settings")
@admin_required("moments")
def update_gallery_settings(gallery_id):
    gallery = _own_gallery_or_none(gallery_id)
    if gallery is None:
        return jsonify({"error": "Not your gallery."}), 403
    data = request.get_json(force=True, silent=True) or {}
    if "name" in data:
        name = (data.get("name") or "").strip()
        if not name or len(name) > 120:
            return jsonify({"error": "Please enter a valid gallery name."}), 400
        gallery.name = name
    for field in ("client_download", "guest_download"):
        if field in data:
            if data[field] not in DOWNLOAD_MODES:
                return jsonify({"error": f"{field} must be originals, optimized or off."}), 400
            setattr(gallery, field, data[field])
    if "is_online" in data:
        gallery.is_online = bool(data["is_online"])
    for field in ("gallery_date", "expiry_date"):
        if field in data:
            value, error = _parse_date_field(data[field], field)
            if error:
                return jsonify({"error": error}), 400
            # gallery_date "" = cleared on purpose (stays cleared);
            # expiry keeps its legacy None = never expires.
            if field == "expiry_date" and value == "":
                value = None
            setattr(gallery, field, value)
    if "visitor_form_enabled" in data:
        gallery.visitor_form_enabled = bool(data["visitor_form_enabled"])
    if "cta_enabled" in data:
        gallery.cta_enabled = bool(data["cta_enabled"])
    if "cta_text" in data:
        gallery.cta_text = (data.get("cta_text") or "").strip()[:120]
    if "cta_url" in data:
        url = (data.get("cta_url") or "").strip()[:500]
        if url and not re.match(r"^https?://", url):
            return jsonify({"error": "CTA link must start with http:// or https://"}), 400
        gallery.cta_url = url
    if "theme" in data:
        theme = (data.get("theme") or "").strip()[:60]
        if theme not in GALLERY_THEMES:
            return jsonify({"error": "Unknown gallery theme."}), 400
        gallery.theme = theme
    if "contact_number" in data:
        raw, error = _normalize_contact(data.get("contact_number"))
        if error:
            return jsonify({"error": error}), 400
        gallery.contact_number = raw
    if "collaborators" in data:
        if gallery.admin_id != request.current_user.id:
            return jsonify({"error": "Only the owner can manage collaborators."}), 403
        collabs = []
        for entry in data.get("collaborators") or []:
            if not isinstance(entry, dict):
                continue
            email = (entry.get("email") or "").strip().lower()
            role = entry.get("role") if entry.get("role") in ("view", "edit") else "view"
            if not email or email == (request.current_user.email or "").lower():
                continue
            user = store().get_user_by_email(email, "moments")
            if user is None or user.role != "admin" or not user.is_active:
                return jsonify({"error": f"{email} is not an existing Dknott admin account."}), 400
            collabs.append({"user_id": user.id, "email": email, "role": role})
        gallery.collaborators_json = json.dumps(collabs[:20])
    store().put_gallery(gallery)
    return jsonify({"gallery": gallery_payload(gallery, _gallery_access(gallery))})


@app.post("/api/admin/galleries/<gallery_id>/folders")
@admin_required("moments")
def create_gallery_folder(gallery_id):
    gallery = _own_gallery_or_none(gallery_id)
    if gallery is None:
        return jsonify({"error": "Not your gallery."}), 403
    data = request.get_json(force=True, silent=True) or {}
    name = (data.get("name") or data.get("folder") or "").strip()[:80]
    if not name or name.lower() in ("all", "all photos", "custom…"):
        return jsonify({"error": "Enter a folder name."}), 400
    if name.lower() == "general":
        return jsonify({"ok": True, "folder": "General",
                        "folders": gallery_folders(gallery),
                        "gallery": gallery_payload(gallery, _gallery_access(gallery))})
    _remember_gallery_folder(gallery, name)
    store().put_gallery(gallery)
    return jsonify({"ok": True, "folder": name,
                    "folders": gallery_folders(gallery),
                    "gallery": gallery_payload(gallery, _gallery_access(gallery))}), 201


@app.delete("/api/admin/galleries/<gallery_id>/folder")
@admin_required("moments")
def delete_gallery_folder(gallery_id):
    gallery = _own_gallery_or_none(gallery_id)
    if gallery is None:
        return jsonify({"error": "Not your gallery."}), 403
    data = request.get_json(force=True, silent=True) or {}
    folder = (data.get("folder") or "").strip()
    if not folder or (data.get("confirm") or "").strip() != folder:
        return jsonify({"error": "Type the folder name exactly to delete it."}), 400
    items = [m for m in _gallery_media(gallery)
             if (_effective_folder(m.folder, m.media_type) or "General") == folder]
    gallery.folders_json = json.dumps(
        [f for f in gallery_stored_folders(gallery)
         if f.lower() != folder.lower()])
    for item in items:
        if gallery.cover_media_id == item.id:
            gallery.cover_media_id = None
        _delete_gallery_media_files(item)
        store().delete_media(item.id)
    store().put_gallery(gallery)
    return jsonify({"ok": True, "deleted": len(items), "folder": folder,
                    "folders": gallery_folders(gallery)})


@app.post("/api/admin/galleries/<gallery_id>/media/bulk")
@admin_required("moments")
def bulk_gallery_media(gallery_id):
    gallery = _own_gallery_or_none(gallery_id)
    if gallery is None:
        return jsonify({"error": "Not your gallery."}), 403
    data = request.get_json(force=True, silent=True) or {}
    action = data.get("action")
    ids = data.get("media_ids") or []
    if action not in ("delete", "move") or not isinstance(ids, list) or not ids:
        return jsonify({"error": "Send action delete|move and media_ids."}), 400
    folder = (data.get("folder") or "").strip()[:80]
    if action == "move" and not folder:
        return jsonify({"error": "Choose a folder to move to."}), 400
    done = 0
    for media_id in ids[:1000]:
        item = store().get_media(str(media_id))
        if item is None or item.gallery_id != gallery.id:
            continue
        if action == "delete":
            if gallery.cover_media_id == item.id:
                gallery.cover_media_id = None
            _delete_gallery_media_files(item)
            store().delete_media(item.id)
        else:
            item.folder = _effective_folder(folder, item.media_type)
            _remember_gallery_folder(gallery, item.folder)
            store().put_media(item)
        done += 1
    store().put_gallery(gallery)
    return jsonify({"ok": True, "done": done})


@app.put("/api/admin/galleries/<gallery_id>/media/order")
@admin_required("moments")
def reorder_gallery_media(gallery_id):
    gallery = _own_gallery_or_none(gallery_id)
    if gallery is None:
        return jsonify({"error": "Not your gallery."}), 403
    data = request.get_json(force=True, silent=True) or {}
    ids = data.get("media_ids") or []
    if not isinstance(ids, list) or not ids:
        return jsonify({"error": "Send media_ids in the new order."}), 400
    all_items = _gallery_media(gallery)
    by_id = {m.id: m for m in all_items}
    submitted = [by_id[str(i)] for i in ids[:2000] if str(i) in by_id]
    # Slot-preserving: submitted (visible) items take the slots they
    # already occupied, in submitted sequence; others keep position.
    # Single-item reorder therefore puts it first among its slots only
    # when it was first; full-list reorder is exact.
    queue = list(submitted)
    submitted_ids = {m.id for m in submitted}
    full = [queue.pop(0) if m.id in submitted_ids else m for m in all_items]
    if len(submitted) == 1 and len(all_items) > 1:
        # Legacy/API single move-to-front behaviour.
        full = submitted + [m for m in all_items if m.id not in submitted_ids]
    done = 0
    for index, item in enumerate(full, start=1):
        item.sort_order = index
        store().put_media(item)
        done += 1
    return jsonify({"ok": True, "ordered": done,
                    "media": [gallery_media_payload(p, admin=True)
                              for p in _gallery_media(gallery)]})


# ------------------------------------------------- admin: direct-to-S3 upload
MAX_PRESIGN_FILES = 1000
MAX_FILE_MB = int(os.environ.get("MAX_UPLOAD_MB", "2048"))


@app.post("/api/admin/galleries/<gallery_id>/media/presign")
@admin_required("moments")
def presign_gallery_media(gallery_id):
    """Step 1 of direct upload: create media records + presigned PUTs.

    Body: {folder, files:[{filename, content_type, size}]}
    Records start as status=processing; the browser PUTs each file
    straight to S3, then calls .../media/complete.
    """
    gallery = _own_gallery_or_none(gallery_id)
    if gallery is None:
        return jsonify({"error": "Not your gallery."}), 403
    if not gallery_s3.configured():
        return jsonify({"error": "S3 storage is not configured (S3_BUCKET)."}), 503
    data = request.get_json(force=True, silent=True) or {}
    files = data.get("files") or []
    if not isinstance(files, list) or not files:
        return jsonify({"error": "No files received."}), 400
    if len(files) > MAX_PRESIGN_FILES:
        return jsonify({"error": f"Too many files at once (max {MAX_PRESIGN_FILES})."}), 400
    folder_name = (data.get("folder") or "").strip()[:80]
    _remember_gallery_folder(gallery, folder_name); store().put_gallery(gallery)
    folder_sub = _folder_sub(folder_name)
    uploads, errors = [], []
    for entry in files:
        if not isinstance(entry, dict):
            errors.append("Invalid file entry.")
            continue
        filename = secure_filename(entry.get("filename") or "")
        media_type = _media_type_for(filename)
        if media_type is None:
            errors.append(
                f"{entry.get('filename')}: unsupported file type "
                "(photos: png/jpg/jpeg/webp/gif; videos: mp4/mov/webm/m4v)."
            )
            continue
        try:
            size = int(entry.get("size") or 0)
        except (TypeError, ValueError):
            size = 0
        if size <= 0 or size > MAX_FILE_MB * 1024 * 1024:
            errors.append(f"{filename}: file size missing or over {MAX_FILE_MB} MB.")
            continue
        # Server-side allowlist only; client content_type is ignored.
        content_type = gallery_s3.content_type_for(filename)
        if content_type is None:
            errors.append(f"{filename}: unsupported file type.")
            continue
        item_folder = _effective_folder(folder_name, media_type)
        item = GalleryMedia(
            gallery_id=gallery.id, filename=filename, media_type=media_type,
            status="processing", folder=item_folder,
        )
        keys = gallery_s3.build_keys(
            item.id, filename, media_type, gallery.slug,
            _folder_sub(item_folder))
        item.s3_key = keys["s3_key"]
        item.s3_preview_key = keys["s3_preview_key"]
        item.s3_full_key = keys["s3_full_key"]
        url = gallery_s3.presigned_put_url(
            item.s3_key, content_type, content_length=size)
        if not url:
            errors.append(f"{filename}: could not create upload URL.")
            continue
        store().put_media(item)
        uploads.append({
            "media_id": item.id,
            "filename": filename,
            "upload_url": url,
            "key": item.s3_key,
            "headers": {"Content-Type": content_type},
            "expires_in": 3600,
        })
    status = 201 if uploads else 400
    return jsonify({"uploads": uploads, "errors": errors}), status


@app.post("/api/admin/galleries/<gallery_id>/media/complete")
@admin_required("moments")
def complete_gallery_media(gallery_id):
    """Step 2: confirm browser-direct uploads landed in S3.

    Marks records uploaded (derivative Lambda flips them to ready when
    previews exist; videos are playable immediately). With
    DERIVATIVES_SYNC=1 (local dev), derivatives run inline here.
    """
    gallery = _own_gallery_or_none(gallery_id)
    if gallery is None:
        return jsonify({"error": "Not your gallery."}), 403
    data = request.get_json(force=True, silent=True) or {}
    media_ids = data.get("media_ids") or []
    if not isinstance(media_ids, list) or not media_ids:
        return jsonify({"error": "No media_ids received."}), 400
    saved, errors = [], []
    for media_id in media_ids:
        item = store().get_media(str(media_id))
        if item is None or item.gallery_id != gallery.id:
            errors.append(f"{media_id}: not in this gallery.")
            continue
        if not gallery_s3.object_exists(item.s3_key):
            errors.append(f"{item.filename}: upload not found in S3 yet.")
            continue
        gallery_s3.tag_original(item.s3_key)
        if item.status == "processing":
            item.status = "uploaded"
        if os.environ.get("DERIVATIVES_SYNC") == "1" and item.status != "ready":
            try:
                variant = gallery_s3.generate_derivatives(item)
                if variant:
                    item.wm_variant = variant
                item.status = "ready"
                item.processing_error = None
            except GalleryStorageError as exc:
                item.status = "failed"
                item.processing_error = str(exc)[:300]
                errors.append(f"{item.filename}: {exc}")
        elif item.media_type == "video" and item.status == "uploaded":
            # Playable now; poster arrives via derivative Lambda.
            pass
        store().put_media(item)
        saved.append(item)
    return jsonify({
        "media": [gallery_media_payload(p, admin=True) for p in saved],
        "gallery_media_count": _gallery_media_count(gallery),
        "errors": errors,
    }), (201 if saved else 400)


@app.post("/api/admin/galleries/<gallery_id>/media")
@admin_required("moments")
def upload_gallery_media(gallery_id):
    """Legacy multipart upload (local/dev + small files).

    Kept working, but the frontend uses presign->direct PUT->complete:
    API Gateway caps request payloads at 10 MB, so this route cannot
    carry wedding videos in production.
    """
    gallery = _own_gallery_or_none(gallery_id)
    if gallery is None:
        return jsonify({"error": "Not your gallery."}), 403
    if not gallery_s3.configured():
        return jsonify({"error": "S3 storage is not configured (S3_BUCKET)."}), 503
    files = request.files.getlist("files") or list(request.files.values())
    files = [f for f in files if f and f.filename]
    if not files:
        return jsonify({"error": "No files received."}), 400
    folder_name = (request.form.get("folder") or "").strip()[:80]
    _remember_gallery_folder(gallery, folder_name); store().put_gallery(gallery)
    folder_sub = _folder_sub(folder_name)
    saved, errors = [], []
    for f in files:
        filename = secure_filename(f.filename)
        media_type = _media_type_for(filename)
        if media_type is None:
            errors.append(
                f"{f.filename}: unsupported file type "
                "(photos: png/jpg/jpeg/webp/gif; videos: mp4/mov/webm/m4v)."
            )
            continue
        wm_variant = None
        if media_type == "photo":
            f.stream.seek(0)
            wm_variant = gallery_s3.corner_variant(f.stream.read())
            f.stream.seek(0)
        try:
            item_folder = _effective_folder(folder_name, media_type)
            up = gallery_s3.upload_media(
                f, media_type, gallery.slug,
                folder_sub=_folder_sub(item_folder),
                filename=filename, wm_variant=wm_variant,
            )
        except GalleryStorageError as exc:
            errors.append(f"{f.filename}: {exc}")
            continue
        item = GalleryMedia(
            gallery_id=gallery.id, filename=filename, media_type=media_type,
            status="ready", folder=item_folder,
            s3_key=up["s3_key"], s3_preview_key=up.get("s3_preview_key"),
            s3_full_key=up.get("s3_full_key"),
            wm_variant=up.get("wm_variant") or wm_variant,
        )
        store().put_media(item)
        saved.append(item)
    return jsonify({
        "media": [gallery_media_payload(p, admin=True) for p in saved],
        "gallery_media_count": _gallery_media_count(gallery),
        "errors": errors,
    }), (201 if saved else 400)


@app.get("/api/admin/galleries/<gallery_id>/media")
@admin_required("moments")
def list_gallery_media(gallery_id):
    gallery = _accessible_gallery_or_none(gallery_id)
    if gallery is None:
        return jsonify({"error": "Not your gallery."}), 403
    items = _gallery_media(gallery)
    return jsonify({
        "media": [gallery_media_payload(p, admin=True) for p in items],
        "gallery_url": _gallery_url(gallery),
        "has_passcode": gallery.has_passcode,
        "pin_display": getattr(gallery, "pin_display", None),
        "guest_pin_display": getattr(gallery, "guest_pin_display", None),
        "gallery": gallery_payload(gallery, _gallery_access(gallery)),
        "cover_media_id": gallery.cover_media_id,
    })


@app.post("/api/admin/gallery-media/<media_id>/reprocess")
@admin_required("moments")
def reprocess_gallery_media(media_id):
    """Retry derivative generation for one photo (stuck uploaded /
    failed / ready-but-preview-missing). Regenerates preview+full
    from the stored original; original never modified."""
    item = store().get_media(str(media_id))
    if item is None:
        return jsonify({"error": "Media not found."}), 404
    gallery = store().get_gallery(item.gallery_id)
    if _gallery_access(gallery) not in ("owner", "edit"):
        return jsonify({"error": "Not your gallery."}), 403
    if (item.media_type or "photo") != "photo":
        return jsonify({"error": "Only photos can be reprocessed."}), 400
    if not item.s3_key or not gallery_s3.object_exists(item.s3_key):
        item.status = "failed"
        item.processing_error = (
            "Original file is missing from storage — re-upload this photo.")
        store().put_media(item)
        return jsonify({"error": item.processing_error,
                        "media": gallery_media_payload(item, admin=True)}), 502
    # Keys are deterministic; rebuild if a legacy record lacks them.
    if not item.s3_preview_key or not item.s3_full_key:
        keys = gallery_s3.build_keys(item.id, item.filename, "photo",
                                     gallery.slug, _folder_sub(item.folder))
        item.s3_preview_key = item.s3_preview_key or keys["s3_preview_key"]
        item.s3_full_key = item.s3_full_key or keys["s3_full_key"]
    try:
        variant = gallery_s3.generate_derivatives(item)
    except GalleryStorageError as exc:
        item.status = "failed"
        item.processing_error = str(exc)[:300]
        store().put_media(item)
        return jsonify({"error": str(exc),
                        "media": gallery_media_payload(item, admin=True)}), 502
    if variant:
        item.wm_variant = variant
    item.status = "ready"
    item.processing_error = None
    store().put_media(item)
    return jsonify({"ok": True,
                    "media": gallery_media_payload(item, admin=True)})


@app.delete("/api/admin/gallery-media/<media_id>")
@admin_required("moments")
def delete_gallery_media(media_id):
    item = store().get_media(str(media_id))
    if item is None:
        return jsonify({"error": "Media not found."}), 404
    gallery = store().get_gallery(item.gallery_id)
    if _gallery_access(gallery) not in ("owner", "edit"):
        return jsonify({"error": "Not your gallery."}), 403
    if gallery.cover_media_id == item.id:
        gallery.cover_media_id = None
        store().put_gallery(gallery)
    _delete_gallery_media_files(item)
    store().delete_media(item.id)
    return jsonify({"ok": True})


def _parse_wm_position(data, current="left"):
    pos = (data.get("position") or current or "left").strip().lower()
    if pos not in ("left", "right"):
        raise ValueError("Logo position must be left or right.")
    return pos


def _parse_logo_override(data, current=""):
    if "logo_override" not in data:
        return current or ""
    value = (data.get("logo_override") or "").strip().lower()
    if value not in ("", "force", "none"):
        raise ValueError("logo_override must be force, none or empty.")
    return value


def _parse_wm_size(data):
    size = data.get("size")
    if size is None:
        return None
    try:
        size = float(size)
    except (TypeError, ValueError):
        raise ValueError("Logo size must be a number.")
    if size < gallery_s3.WATERMARK_SIZE_MIN or size > gallery_s3.WATERMARK_SIZE_MAX:
        raise ValueError(
            "Logo size must be between "
            f"{gallery_s3.WATERMARK_SIZE_MIN} and {gallery_s3.WATERMARK_SIZE_MAX}."
        )
    return size


@app.put("/api/admin/gallery-media/<media_id>/watermark")
@admin_required("moments")
def set_media_watermark(media_id):
    item = store().get_media(str(media_id))
    if item is None:
        return jsonify({"error": "Media not found."}), 404
    gallery = store().get_gallery(item.gallery_id)
    if _gallery_access(gallery) not in ("owner", "edit"):
        return jsonify({"error": "Not your gallery."}), 403
    if (item.media_type or "photo") != "photo":
        return jsonify({"error": "Only photos carry the logo."}), 400
    data = request.get_json(force=True, silent=True) or {}
    try:
        size = _parse_wm_size(data)
        position = _parse_wm_position(data, getattr(item, "wm_position", "left"))
        override = _parse_logo_override(data, getattr(item, "logo_override", ""))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    old_size, old_pos = item.wm_size, getattr(item, "wm_position", "left")
    old_override = getattr(item, "logo_override", "")
    item.wm_size, item.wm_position = size, position
    item.logo_override = override
    try:
        variant = gallery_s3.generate_derivatives(item)
    except GalleryStorageError as exc:
        item.wm_size, item.wm_position = old_size, old_pos
        item.logo_override = old_override
        return jsonify({"error": str(exc)}), 502
    if variant:
        item.wm_variant = variant
    item.status = "ready"
    item.processing_error = None
    store().put_media(item)
    return jsonify({"media": gallery_media_payload(item, admin=True)})


@app.put("/api/admin/gallery-media/<media_id>/edit")
@admin_required("moments")
def set_media_edit(media_id):
    """Crop/adjust one photo: regenerates preview/full from the clean
    original with edit + watermark. Original object never modified.
    Body {edit:{aspect,zoom,pan_x,pan_y,rotate,brightness,contrast,
    saturation}, size?, position?}; edit={} resets."""
    item = store().get_media(str(media_id))
    if item is None:
        return jsonify({"error": "Media not found."}), 404
    gallery = store().get_gallery(item.gallery_id)
    if _gallery_access(gallery) not in ("owner", "edit"):
        return jsonify({"error": "Not your gallery."}), 403
    if (item.media_type or "photo") != "photo":
        return jsonify({"error": "Only photos can be edited."}), 400
    data = request.get_json(force=True, silent=True) or {}
    try:
        size = _parse_wm_size(data) if "size" in data else item.wm_size
        position = _parse_wm_position(
            data, getattr(item, "wm_position", "left")) \
            if "position" in data else (getattr(item, "wm_position", "left") or "left")
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    try:
        override = _parse_logo_override(data, getattr(item, "logo_override", ""))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    edit = gallery_s3.normalize_edit(data.get("edit") or {})
    old = (item.edit_json, item.wm_size, item.wm_position,
           getattr(item, "logo_override", ""))
    item.edit_json = json.dumps(edit)
    item.wm_size, item.wm_position = size, position
    item.logo_override = override
    try:
        variant = gallery_s3.generate_derivatives(item)
    except GalleryStorageError as exc:
        item.edit_json, item.wm_size, item.wm_position, item.logo_override = old
        return jsonify({"error": str(exc)}), 502
    if variant:
        item.wm_variant = variant
    item.status = "ready"
    item.processing_error = None
    store().put_media(item)
    return jsonify({"media": gallery_media_payload(item, admin=True)})


@app.put("/api/admin/galleries/<gallery_id>/watermark")
@admin_required("moments")
def set_gallery_watermark(gallery_id):
    gallery = _own_gallery_or_none(gallery_id)
    if gallery is None:
        return jsonify({"error": "Not your gallery."}), 403
    data = request.get_json(force=True, silent=True) or {}
    try:
        size = _parse_wm_size(data)
        position = _parse_wm_position(data)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    items = [m for m in _gallery_media(gallery) if m.media_type == "photo"]
    updated, errors = 0, []
    for item in items:
        old_size, old_pos = item.wm_size, getattr(item, "wm_position", "left")
        item.wm_size, item.wm_position = size, position
        try:
            variant = gallery_s3.generate_derivatives(item)
        except GalleryStorageError as exc:
            item.wm_size, item.wm_position = old_size, old_pos
            errors.append(f"{item.filename}: {exc}")
            continue
        if variant:
            item.wm_variant = variant
        item.status = "ready"
        store().put_media(item)
        updated += 1
    payload = {
        "media": [gallery_media_payload(p, admin=True) for p in items],
        "updated": updated,
        "errors": errors,
    }
    if errors:
        payload["error"] = (
            f"Logo resize failed for {len(errors)} photo(s); "
            "those keep their previous size."
        )
        return jsonify(payload), 502
    return jsonify(payload)


def _delete_gallery_media_files(item) -> None:
    gallery_s3.delete_media(
        [item.s3_key, item.s3_preview_key, item.s3_full_key])


# ------------------------------------------------- SnapFind Events
# Guest events inside the Moments site: QR -> selfie -> only-my-photos.
# Admin CRUD mirrors couple galleries (/api/admin/events, events:admin
# scope only; /api/events aliases for create/list/update/delete/upload).
# Guest endpoints are public (no signup): /api/events/<slug>/...
# See EVENTS_API.md for the full contract.
def _event_url(event) -> str:
    return f"{_frontend_base()}/event?slug={event.slug}"


def make_event_slug(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:33] \
        or "event"
    while True:
        slug = f"{base}-{_slug_suffix()}"
        if not store().get_event_by_slug(slug):
            return slug


def _event_media(event):
    return store().list_event_media_by_event(event.id)


def _event_stats(event, media=None) -> dict:
    media = _event_media(event) if media is None else media
    return {
        "photos": len([m for m in media if m.status != "processing"]),
        "photos_ready": len([m for m in media if m.status == "ready"]),
        "photos_indexed": len([m for m in media
                               if m.index_status == "indexed"]),
        "photos_failed": len([m for m in media
                              if m.index_status == "failed"]),
        "faces": sum(m.face_count or 0 for m in media),
        "searches": event.search_count or 0,
        "incorrect_pin_attempts": int(
            getattr(event, "incorrect_pin_attempts", 0) or 0),
        "search_cap": event.search_cap,
        "searches_remaining": max(
            0, (event.search_cap or 0) - (event.search_count or 0)),
    }


def event_payload(event, media=None) -> dict:
    return {
        "id": event.id,
        "name": event.name,
        "slug": event.slug,
        "event_date": _effective_date(event.event_date, event.created_at),
        "join_url": _event_url(event),
        "share_url": _event_share_url(event),
        "qr_url": f"{_public_base()}/api/admin/events/{event.id}/qr.png",
        "pin_enabled": bool(event.pin_enabled),
        "has_pin": event.has_pin,
        "pin_display": getattr(event, "pin_display", None),
        "pin_required": event.pin_required,
        "search_cap": event.search_cap,
        "search_count": event.search_count or 0,
        "incorrect_pin_attempts": int(
            getattr(event, "incorrect_pin_attempts", 0) or 0),
        "retention_days": event.retention_days,
        "expires_at": event.expires_at,
        "status": event.status,
        "created_at": event.created_at,
        "stats": _event_stats(event, media),
    }


def event_media_payload(item, similarity=None) -> dict:
    """Presigned preview/full only — clean originals are never exposed."""
    preview_url = full_url = download_url = ""
    if item.status == "ready":
        preview_url = gallery_s3.presigned_url(item.s3_preview_key) or ""
        full_url = gallery_s3.presigned_url(item.s3_full_key) or preview_url
        download_name = os.path.splitext(item.filename or "photo")[0] + ".jpg"
        download_url = gallery_s3.presigned_url(
            item.s3_full_key, download_filename=download_name) or full_url
    payload = {
        "id": item.id,
        "media_id": item.id,
        "event_id": item.event_id,
        "filename": item.filename,
        "media_type": "photo",
        "status": item.status,
        "index_status": item.index_status,
        "face_count": item.face_count or 0,
        "preview_url": preview_url,
        "display_url": preview_url,
        "full_url": full_url,
        "url": full_url,
        "download_url": download_url,
        "created_at": item.created_at,
    }
    if similarity is not None:
        payload["similarity"] = round(float(similarity), 2)
    return payload


def _own_event_or_none(event_id):
    event = store().get_event(str(event_id))
    if event is None or event.admin_id != request.current_user.id:
        return None
    return event


def _parse_event_int(data, field, default, lo, hi):
    value = data.get(field, default)
    try:
        value = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field} must be a whole number.")
    if value < lo or value > hi:
        raise ValueError(f"{field} must be between {lo} and {hi}.")
    return value


def _apply_event_pin(event, data):
    """PIN switch: default off. Sending a pin turns it on unless
    pin_enabled is explicitly false; pin_enabled=false clears it."""
    pin = (data.get("pin") or "").strip() if isinstance(
        data.get("pin"), str) else data.get("pin")
    if "pin_enabled" in data and not data["pin_enabled"]:
        event.clear_pin()
        return
    if pin:
        pin = str(pin).strip()
        if not re.fullmatch(r"\d{4}", pin):
            raise ValueError("The event PIN must be exactly 4 digits.")
        event.set_pin(pin)
    elif data.get("pin_enabled") and not event.has_pin:
        raise ValueError("Set a 4-digit pin when turning the PIN on.")


@app.post("/api/admin/events")
@app.post("/api/events")
@admin_required("events")
def create_event():
    data = request.get_json(force=True, silent=True) or {}
    name = (data.get("name") or "").strip()
    if not name:
        return jsonify({"error": "Please enter the event name."}), 400
    if len(name) > 120:
        return jsonify({"error": "That name is too long."}), 400
    try:
        search_cap = _parse_event_int(
            data, "search_cap", app.config["EVENTS_SEARCH_CAP_DEFAULT"],
            1, 100000)
        retention_days = _parse_event_int(
            data, "retention_days",
            app.config["EVENTS_RETENTION_DAYS_DEFAULT"], 1, 365)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    event_date, error = _parse_date_field(
        data.get("event_date"), "event_date", default_today=True)
    if error:
        return jsonify({"error": error}), 400
    event = Event(
        name=name, slug=make_event_slug(name),
        admin_id=request.current_user.id,
        event_date=event_date,
        search_cap=search_cap, retention_days=retention_days,
    )
    try:
        _apply_event_pin(event, data)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    event.expires_at = events_service.expiry_iso(
        event.created_at, event.retention_days)
    store().put_event(event)
    return jsonify({"event": event_payload(event, media=[])}), 201


@app.get("/api/admin/events")
@app.get("/api/events")
@admin_required("events")
def list_events():
    events = store().list_events_by_admin(request.current_user.id)
    return jsonify({"events": [event_payload(e) for e in events]})


@app.get("/api/admin/events/<event_id>")
@admin_required("events")
def get_event(event_id):
    event = _own_event_or_none(event_id)
    if event is None:
        return jsonify({"error": "Not your event."}), 403
    return jsonify({"event": event_payload(event)})


@app.patch("/api/admin/events/<event_id>")
@app.patch("/api/events/<event_id>")
@admin_required("events")
def update_event(event_id):
    event = _own_event_or_none(event_id)
    if event is None:
        return jsonify({"error": "Not your event."}), 403
    data = request.get_json(force=True, silent=True) or {}
    try:
        if "name" in data:
            name = (data.get("name") or "").strip()
            if not name or len(name) > 120:
                return jsonify({"error": "Please enter a valid event name."}), 400
            event.name = name
        if "event_date" in data:
            event_date, error = _parse_date_field(
                data["event_date"], "event_date")
            if error:
                raise ValueError(error)
            event.event_date = event_date
        if "search_cap" in data:
            event.search_cap = _parse_event_int(
                data, "search_cap", event.search_cap, 1, 100000)
        if "retention_days" in data:
            event.retention_days = _parse_event_int(
                data, "retention_days", event.retention_days, 1, 365)
            event.expires_at = events_service.expiry_iso(
                event.created_at, event.retention_days)
        if "pin" in data or "pin_enabled" in data:
            _apply_event_pin(event, data)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    store().put_event(event)
    return jsonify({"event": event_payload(event)})


@app.delete("/api/admin/events/<event_id>")
@app.delete("/api/events/<event_id>")
@admin_required("events")
def delete_event(event_id):
    event = _own_event_or_none(event_id)
    if event is None:
        return jsonify({"error": "Not your event."}), 403
    summary = events_service.delete_event_everything(store(), event)
    return jsonify({"ok": True, **summary})


@app.get("/api/admin/events/<event_id>/stats")
@app.get("/api/events/<event_id>/stats")
@admin_required("events")
def event_stats(event_id):
    event = _own_event_or_none(event_id)
    if event is None:
        return jsonify({"error": "Not your event."}), 403
    return jsonify({"event_id": event.id, "slug": event.slug,
                    "stats": _event_stats(event),
                    "expires_at": event.expires_at})


@app.get("/api/admin/events/<event_id>/qr")
@admin_required("events")
def event_qr_data(event_id):
    event = _own_event_or_none(event_id)
    if event is None:
        return jsonify({"error": "Not your event."}), 403
    return jsonify({
        "slug": event.slug,
        "join_url": _event_url(event),
        "qr_url": f"{_public_base()}/api/admin/events/{event.id}/qr.png",
    })


@app.get("/api/admin/events/<event_id>/qr.png")
@admin_required("events")
def event_qr_png(event_id):
    event = _own_event_or_none(event_id)
    if event is None:
        return jsonify({"error": "Not your event."}), 403
    img = qrcode.make(_event_url(event), box_size=10, border=2)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return send_file(buf, mimetype="image/png",
                     download_name=f"{event.slug}-event-qr.png")


@app.post("/api/admin/events/<event_id>/media/presign")
@app.post("/api/events/<event_id>/media/presign")
@admin_required("events")
def presign_event_media(event_id):
    """Step 1 of direct upload (photos only, JPEG/PNG for Rekognition).

    Body: {files:[{filename, content_type, size}]}. Records start as
    status=processing; browser PUTs to S3, then calls .../complete.
    """
    event = _own_event_or_none(event_id)
    if event is None:
        return jsonify({"error": "Not your event."}), 403
    if not gallery_s3.configured():
        return jsonify({"error": "S3 storage is not configured (S3_BUCKET)."}), 503
    data = request.get_json(force=True, silent=True) or {}
    files = data.get("files") or []
    if not isinstance(files, list) or not files:
        return jsonify({"error": "No files received."}), 400
    if len(files) > MAX_PRESIGN_FILES:
        return jsonify({"error": f"Too many files at once (max {MAX_PRESIGN_FILES})."}), 400
    uploads, errors = [], []
    for entry in files:
        if not isinstance(entry, dict):
            errors.append("Invalid file entry.")
            continue
        filename = secure_filename(entry.get("filename") or "")
        ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        if ext not in events_service.EVENT_IMAGE_EXTS:
            errors.append(
                f"{entry.get('filename')}: event photos must be JPEG or PNG "
                "(face search cannot index other formats).")
            continue
        try:
            size = int(entry.get("size") or 0)
        except (TypeError, ValueError):
            size = 0
        if size <= 0 or size > MAX_FILE_MB * 1024 * 1024:
            errors.append(f"{filename}: file size missing or over {MAX_FILE_MB} MB.")
            continue
        content_type = gallery_s3.content_type_for(filename)
        if content_type is None:
            errors.append(f"{filename}: unsupported file type.")
            continue
        item = EventMedia(event_id=event.id, filename=filename,
                          status="processing")
        keys = events_service.build_event_keys(item.id, filename, event.slug)
        item.s3_key = keys["s3_key"]
        item.s3_preview_key = keys["s3_preview_key"]
        item.s3_full_key = keys["s3_full_key"]
        url = gallery_s3.presigned_put_url(
            item.s3_key, content_type, content_length=size)
        if not url:
            errors.append(f"{filename}: could not create upload URL.")
            continue
        store().put_event_media(item)
        uploads.append({
            "media_id": item.id,
            "filename": filename,
            "upload_url": url,
            "key": item.s3_key,
            "headers": {"Content-Type": content_type},
            "expires_in": 3600,
        })
    return jsonify({"uploads": uploads, "errors": errors}), \
        (201 if uploads else 400)


@app.post("/api/admin/events/<event_id>/media/complete")
@app.post("/api/events/<event_id>/media/complete")
@admin_required("events")
def complete_event_media(event_id):
    """Step 2: confirm uploads landed. The S3-triggered derivative
    Lambda builds watermarked copies + indexes faces; with
    DERIVATIVES_SYNC=1 / EVENTS_PROCESS_SYNC=1 (local dev) that runs
    inline here instead."""
    event = _own_event_or_none(event_id)
    if event is None:
        return jsonify({"error": "Not your event."}), 403
    data = request.get_json(force=True, silent=True) or {}
    media_ids = data.get("media_ids") or []
    if not isinstance(media_ids, list) or not media_ids:
        return jsonify({"error": "No media_ids received."}), 400
    sync = os.environ.get("DERIVATIVES_SYNC") == "1" or \
        os.environ.get("EVENTS_PROCESS_SYNC") == "1"
    saved, errors = [], []
    for media_id in media_ids:
        item = store().get_event_media(str(media_id))
        if item is None or item.event_id != event.id:
            errors.append(f"{media_id}: not in this event.")
            continue
        if not gallery_s3.object_exists(item.s3_key):
            errors.append(f"{item.filename}: upload not found in S3 yet.")
            continue
        gallery_s3.tag_original(item.s3_key)
        if item.status == "processing":
            item.status = "uploaded"
            store().put_event_media(item)
        if sync:
            try:
                events_service.process_event_media(store(), event, item)
            except GalleryStorageError as exc:
                errors.append(f"{item.filename}: {exc}")
        saved.append(item)
    return jsonify({
        "media": [event_media_payload(p) for p in saved],
        "stats": _event_stats(event),
        "errors": errors,
    }), (201 if saved else 400)


@app.get("/api/admin/events/<event_id>/media")
@admin_required("events")
def list_event_media(event_id):
    event = _own_event_or_none(event_id)
    if event is None:
        return jsonify({"error": "Not your event."}), 403
    items = _event_media(event)
    return jsonify({
        "media": [event_media_payload(p) for p in items],
        "join_url": _event_url(event),
        "stats": _event_stats(event, items),
    })


@app.post("/api/admin/events/<event_id>/media/<media_id>/reindex")
@admin_required("events")
def reindex_event_media(event_id, media_id):
    event = _own_event_or_none(event_id)
    if event is None:
        return jsonify({"error": "Not your event."}), 403
    item = store().get_event_media(str(media_id))
    if item is None or item.event_id != event.id:
        return jsonify({"error": "That photo is not in this event."}), 400
    try:
        events_service.process_event_media(
            store(), event, item, force_reindex=True)
    except GalleryStorageError as exc:
        return jsonify({"error": str(exc)}), 502
    return jsonify({"media": event_media_payload(item)})


@app.delete("/api/admin/event-media/<media_id>")
@admin_required("events")
def delete_event_media(media_id):
    item = store().get_event_media(str(media_id))
    if item is None:
        return jsonify({"error": "Media not found."}), 404
    event = store().get_event(item.event_id)
    if event is None or event.admin_id != request.current_user.id:
        return jsonify({"error": "Not your event."}), 403
    events_service.delete_faces(event.collection_id, item.face_ids)
    gallery_s3.delete_media(
        [item.s3_key, item.s3_preview_key, item.s3_full_key])
    store().delete_event_media(item.id)
    return jsonify({"ok": True})


# ------------------------------------------------- guest events (no signup)
def make_event_token(event) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "type": "event",
        "event": event.slug,
        "iat": now,
        "exp": now + timedelta(hours=app.config["EVENT_TOKEN_TTL_HOURS"]),
    }
    return jwt.encode(payload, app.config["JWT_SECRET"], algorithm="HS256")


def _event_token_ok(event) -> bool:
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        return False
    try:
        data = jwt.decode(auth[7:], app.config["JWT_SECRET"],
                          algorithms=["HS256"])
    except Exception:
        return False
    return data.get("type") == "event" and data.get("event") == event.slug


def _guest_event_or_error(slug):
    event = store().get_event_by_slug(slug.strip().lower())
    if event is None:
        return None, (jsonify({"error": "Event not found"}), 404)
    if events_service.is_expired(event):
        return None, (jsonify(
            {"error": "This event has expired. "
                      "Ask your photographer for help."}), 410)
    return event, None


def _guest_pin_ok(event, supplied_pin) -> bool:
    if not event.pin_required:
        return True
    if supplied_pin and event.check_pin(str(supplied_pin).strip()):
        return True
    return _event_token_ok(event)


@app.get("/api/events/<slug>/share")
def event_share(slug):
    event = store().get_event_by_slug(slug.strip().lower())
    if event is None:
        return jsonify({"error": "Event not found"}), 404
    return _share_page(
        f"{event.name or 'Event'} — Dknott Events",
        "Your event photos from Dknott Photography. Open the link, "
        "take one selfie, and get only the photos you are in.",
        _event_share_url(event),
        f"{_public_base()}/api/events/{event.slug}/share.jpg",
        _event_url(event))


@app.get("/api/events/<slug>/share.jpg")
def event_share_image(slug):
    event = store().get_event_by_slug(slug.strip().lower())
    if event is None:
        return jsonify({"error": "Event not found"}), 404
    ready = [m for m in _event_media(event)
             if (m.status or "ready") == "ready" and m.s3_preview_key]
    # Oldest ready photo = stable cover; watermarked preview only.
    return _share_image_response(
        ready[-1].s3_preview_key if ready else None)


@app.get("/api/events/<slug>")
def event_public(slug):
    event, error = _guest_event_or_error(slug)
    if error:
        return error
    media = _event_media(event)
    return jsonify({"event": {
        "name": event.name,
        "slug": event.slug,
        "event_date": _effective_date(event.event_date, event.created_at),
        "pin_required": event.pin_required,
        "photo_count": len([m for m in media if m.status == "ready"]),
        "expires_at": event.expires_at,
    }})


@app.post("/api/events/<slug>/unlock")
def event_unlock(slug):
    event, error = _guest_event_or_error(slug)
    if error:
        return error
    if not event.pin_required:
        return jsonify({"pin_required": False, "token": None,
                        "event": {"name": event.name, "slug": event.slug}})
    key = _rate_key("event-pin", event.slug)
    locked = _lockout_response(key)
    if locked:
        return locked
    data = request.get_json(force=True, silent=True) or {}
    pin = str(data.get("pin") or data.get("passcode") or "").strip()
    if not event.check_pin(pin):
        locked = _record_failure(key)
        _bump_event_counter(event, "incorrect_pin_attempts")
        if locked:
            return locked
        return jsonify({"error": "Wrong PIN — ask your photographer "
                                 "for the event PIN."}), 401
    _clear_failures(key)
    return jsonify({
        "pin_required": True,
        "token": make_event_token(event),
        "expires_in_hours": app.config["EVENT_TOKEN_TTL_HOURS"],
        "event": {"name": event.name, "slug": event.slug},
    })


@app.post("/api/events/<slug>/search")
def event_search(slug):
    """Selfie -> only-my-photos. Multipart field `selfie` (JPEG/PNG),
    or JSON {selfie_base64}. PIN (when enabled) via form/JSON `pin`,
    X-Event-Pin header, or Bearer token from /unlock. The selfie is
    held in memory for the Rekognition call only — never stored."""
    event, error = _guest_event_or_error(slug)
    if error:
        return error
    selfie_bytes = None
    supplied_pin = request.headers.get("X-Event-Pin")
    for field in ("selfie", "photo", "image", "file"):
        upload = request.files.get(field)
        if upload is not None and upload.filename:
            selfie_bytes = upload.read()
            break
    if selfie_bytes is None and request.is_json:
        import base64

        data = request.get_json(force=True, silent=True) or {}
        supplied_pin = supplied_pin or data.get("pin") or data.get("passcode")
        encoded = data.get("selfie_base64") or ""
        if "," in encoded[:64]:  # tolerate data: URLs
            encoded = encoded.split(",", 1)[1]
        try:
            selfie_bytes = base64.b64decode(encoded, validate=True) \
                if encoded else None
        except Exception:
            return jsonify({"error": "Selfie must be a JPEG or PNG photo."}), 400
    supplied_pin = supplied_pin or request.form.get("pin") \
        or request.form.get("passcode")
    if event.pin_required:
        pin_key = _rate_key("event-pin", event.slug)
        locked = _lockout_response(pin_key)
        if locked:
            return locked
        if not _guest_pin_ok(event, supplied_pin):
            if supplied_pin:
                locked = _record_failure(pin_key)
                _bump_event_counter(event, "incorrect_pin_attempts")
                if locked:
                    return locked
            return jsonify({"error": "This event needs its PIN.",
                            "pin_required": True}), 401
        if supplied_pin:
            _clear_failures(pin_key)
    try:
        events_service.validate_selfie(selfie_bytes or b"")
    except SelfieError as exc:
        return jsonify({"error": str(exc)}), 400
    # Per-IP limit first (10/hour/event): one guest/abuser cannot
    # burn the whole event cap or run up Rekognition cost.
    search_key = _rate_key("event-search", event.slug)
    try:
        hits = store().rate_limit_hit(search_key, SEARCH_WINDOW_SECONDS)
        if hits > SEARCH_LIMIT:
            retry = store().rate_limit_retry_after(
                search_key, SEARCH_LIMIT + 1) or SEARCH_WINDOW_SECONDS
            return _too_many(retry)
    except Exception:
        pass  # limiter down: event cap below still bounds spend
    # Consume one search atomically BEFORE the paid Rekognition call,
    # so concurrent guests cannot overshoot the cap.
    new_count = store().increment_event_search_count(
        event.id, event.search_cap)
    if new_count is None:
        return jsonify({
            "error": "This event has reached its photo-search limit. "
                     "Ask your photographer for help.",
            "search_cap": event.search_cap,
        }), 429
    try:
        matches = events_service.search_event_faces(event, selfie_bytes)
    except SelfieError as exc:
        return jsonify({"error": str(exc)}), 400
    except EventServiceError as exc:
        return jsonify({"error": str(exc)}), 502
    finally:
        selfie_bytes = None  # drop the only reference promptly
    results = []
    for match in matches:
        item = store().get_event_media(match["media_id"])
        if item is None or item.event_id != event.id \
                or item.status != "ready":
            continue
        results.append(event_media_payload(item, match["similarity"]))
    return jsonify({
        "matches": results,
        "count": len(results),
        "searches_remaining": max(0, event.search_cap - new_count),
    })


# ---------------------------------------------------------------- admin: users
@app.get("/api/admin/users")
@admin_required("moments")
def list_users():
    # Moments user management only: Events accounts are separate and
    # never listed or managed from here.
    out = []
    for u in store().list_users(product="moments"):
        d = u.to_dict()
        d["is_owner"] = is_owner(u, "moments")
        out.append(d)
    return jsonify({"users": out})


@app.patch("/api/admin/users/<user_id>")
@admin_required("moments")
def update_user(user_id):
    user = store().get_user(str(user_id))
    if user is None or user_product(user) != "moments":
        return jsonify({"error": "User not found."}), 404
    if user.id == request.current_user.id:
        return jsonify({"error": "You cannot change your own account."}), 400
    if is_owner(user, "moments"):
        return jsonify({"error": "The main admin account cannot be changed."}), 403
    data = request.get_json(force=True, silent=True) or {}
    me_is_owner = is_owner(request.current_user, "moments")
    changed = False

    if "is_active" in data:
        if not me_is_owner:
            return jsonify({"error": "Only the main admin can grant or revoke access."}), 403
        user.is_active = bool(data["is_active"])
        changed = True

    if "role" in data:
        role = str(data["role"]).strip().lower()
        if role not in ("admin", "guest"):
            return jsonify({"error": "Role must be 'admin' or 'guest'."}), 400
        if role != user.role:
            if role == "admin":
                if not me_is_owner:
                    return jsonify({"error": "Only the main admin can grant admin access."}), 403
                if user.role != "guest":
                    return jsonify({"error": "Only guests can be promoted."}), 400
            else:
                if not me_is_owner:
                    return jsonify({"error": "Only the main admin can remove admin access."}), 403
                remaining = len([u for u in store().list_users(product="moments")
                                 if u.role == "admin" and u.id != user.id])
                if remaining == 0:
                    return jsonify({"error": "You cannot demote the last admin."}), 400
            user.role = role
            changed = True

    if not changed:
        return jsonify({"error": "Nothing to update. Send {is_active} and/or {role}."}), 400
    # Revoke the user's existing tokens on role/active change.
    user.token_version = int(getattr(user, "token_version", 0) or 0) + 1
    store().put_user(user)
    d = user.to_dict()
    d["is_owner"] = is_owner(user, "moments")
    return jsonify({"user": d})


def _gallery_cover_media(gallery):
    cover = None
    if gallery.cover_media_id:
        cover = store().get_media(str(gallery.cover_media_id))
        if cover is not None and cover.gallery_id != gallery.id:
            cover = None
    if cover is None:
        items = _gallery_media(gallery)  # newest first
        photos = [m for m in items if m.media_type == "photo"
                  and (m.status or "ready") == "ready"]
        cover = (photos[-1] if photos else (items[-1] if items else None))
    return cover


def _gallery_cover_url(gallery):
    cover = _gallery_cover_media(gallery)
    if not cover:
        return None
    try:
        return gallery_media_payload(cover).get("display_url") or None
    except Exception:
        return None


# ---------------------------------------------------------------- startup
_admin_ensured = False


def ensure_admin():
    """Seed the owner admin from env (idempotent, check-by-email).

    Moments and Events get separate admin records (same env email and
    initial password) so each product's login stands alone afterwards;
    an existing record — including a legacy Moments admin with a
    changed password — is never touched.
    """
    global _admin_ensured
    if _admin_ensured:
        return
    email = (app.config.get("ADMIN_EMAIL") or "").strip().lower()
    password = app.config.get("ADMIN_PASSWORD") or ""
    if not email or not password:
        return
    try:
        for product in PRODUCTS:
            if not store().get_user_by_email(email, product):
                admin = User(name=app.config.get("ADMIN_NAME") or "Admin",
                             email=email, role="admin", product=product)
                admin.set_password(password)
                store().put_user(admin)
                print(f"[{product}] Admin created -> {email}")
        _admin_ensured = True
    except Exception as exc:  # tables may not exist yet during deploy
        print(f"[moments] Admin seed skipped: {exc}")


# Seed on cold start in Lambda; harmless locally (memory store).
if os.environ.get("AWS_LAMBDA_FUNCTION_NAME") or \
        (os.environ.get("MOMENTS_DB") or "").lower() == "memory":
    ensure_admin()


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
