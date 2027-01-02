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
import base64
import hashlib
import io
import json
import os
import re
import secrets
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from functools import wraps

import jwt
import qrcode
from flask import Flask, g, request, jsonify, send_file, abort
from flask_cors import CORS
from werkzeug.utils import secure_filename

import events_service
import gallery_s3
import purge_service
import zip_export
from events_service import EventServiceError, SelfieError
from gallery_s3 import GalleryStorageError
from config import Config, is_production
from observability import log_event, log_exception, sanitize_text
from store import (
    PRODUCTS, CoupleGallery, Event, EventMedia, GalleryMedia, User,
    decrypt_pin_display, get_store, migrate_pin_displays,
    normalize_product, pin_hash_status, user_product,
)

app = Flask(__name__)
app.config.from_object(Config)
# Defense in depth behind API Gateway's CORS: only our own origins.
# Production drops localhost + the legacy dknottai origin; CORS_ORIGINS
# (comma-separated) overrides for a future domain move.
_cors_env = [o.strip() for o in os.environ.get("CORS_ORIGINS", "").split(",")
             if o.strip()]
_cors_origins = _cors_env or (
    ["https://dknott.dknottphotography.in"] if is_production() else
    ["https://dknott.dknottphotography.in", "http://localhost:3000"])
CORS(app, resources={r"/api/*": {"origins": _cors_origins}})


# ------------------------------------------------------- observability
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,80}$")


@app.before_request
def _start_request():
    supplied = (request.headers.get("X-Request-Id") or "").strip()
    g.request_id = supplied if _REQUEST_ID_RE.fullmatch(supplied) else uuid.uuid4().hex
    g.request_started_at = time.monotonic()


def _request_id():
    return getattr(g, "request_id", None) or uuid.uuid4().hex


# ------------------------------------------------------- response hardening
@app.after_request
def _security_headers(resp):
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
    resp.headers.setdefault(
        "Permissions-Policy", "camera=(self), microphone=(), geolocation=()")
    resp.headers.setdefault("Content-Security-Policy",
                            "default-src 'none'; sandbox")
    resp.headers["X-Request-Id"] = _request_id()
    if is_production():
        resp.headers.setdefault(
            "Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    # API payloads carry PINs/presigned URLs/tokens: never cacheable.
    # Share/QR image routes set their own public Cache-Control first.
    if request.path.startswith("/api/") and \
            "Cache-Control" not in resp.headers:
        resp.headers["Cache-Control"] = "no-store"
    # Always-on signal without logging every guest poll: server
    # errors and slow API responses become structured CloudWatch
    # lines that template.yaml metric filters can alarm on. Path
    # only (no query/PIN/token), route template when Flask matched.
    duration_ms = int((time.monotonic() -
                       getattr(g, "request_started_at", time.monotonic())) * 1000)
    if request.path.startswith("/api/") and \
            (resp.status_code >= 500 or duration_ms >= 5000):
        log_event(
            "error" if resp.status_code >= 500 else "warning",
            "api_response",
            request_id=_request_id(), method=request.method,
            path=request.path, route=str(request.url_rule or ""),
            status=resp.status_code, duration_ms=duration_ms)
    return resp


def _generic_error(status, message, code=None):
    # Backward-compatible envelope: existing clients read `error`;
    # code/request_id let support correlate a user report to logs.
    resp = jsonify({
        "error": message,
        "code": code or f"http_{status}",
        "request_id": _request_id(),
    })
    resp.status_code = status
    return resp


@app.errorhandler(400)
def _bad_request(_e):
    return _generic_error(400, "Bad request.", "bad_request")


@app.errorhandler(404)
def _not_found(_e):
    return _generic_error(404, "Not found.", "not_found")


@app.errorhandler(405)
def _method_not_allowed(_e):
    return _generic_error(405, "Method not allowed.", "method_not_allowed")


@app.errorhandler(413)
def _too_large(_e):
    return _generic_error(413, "That upload is too large.", "payload_too_large")


@app.errorhandler(500)
def _server_error(_e):
    return _generic_error(
        500, "Something went wrong. Please try again.", "internal_error")


@app.errorhandler(Exception)
def _unhandled_error(exc):
    # HTTP errors keep their status/message shape; unexpected errors
    # are logged once with the request id and returned generically.
    from werkzeug.exceptions import HTTPException
    if isinstance(exc, HTTPException):
        status = exc.code or 500
        messages = {
            400: "Bad request.", 404: "Not found.",
            405: "Method not allowed.", 413: "That upload is too large.",
        }
        return _generic_error(
            status, messages.get(status, "Something went wrong. Please try again."))
    log_exception(
        "api_unhandled_exception", exc, request_id=_request_id(),
        method=request.method, path=request.path,
        route=str(request.url_rule or ""))
    return _generic_error(
        500, "Something went wrong. Please try again.", "internal_error")


# ------------------------------------------------------------ type helpers
def _json_body():
    """Request JSON object, or {} for absent/non-object bodies.
    Type-confused JSON (list/string/number) must never 500 a handler."""
    data = request.get_json(force=True, silent=True)
    return data if isinstance(data, dict) else {}


def _str_value(data, key, max_len=500):
    """Stripped string field; non-strings become '' (caller validates)."""
    value = (data or {}).get(key)
    return value.strip()[:max_len] if isinstance(value, str) else ""


def _bool_value(data, key):
    value = (data or {}).get(key)
    return value if isinstance(value, bool) else None


def _id_list(data, key="media_ids", cap=1000):
    value = (data or {}).get(key)
    if not isinstance(value, list):
        return None
    return [str(v) for v in value[:cap]
            if isinstance(v, (str, int)) and str(v)]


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


# Precomputed at import so unknown-email logins do the same password
# verification work as known-email ones (no timing enumeration).
from werkzeug.security import generate_password_hash as _gen_hash
from werkzeug.security import check_password_hash as _check_hash
_DUMMY_PASSWORD_HASH = _gen_hash(secrets.token_hex(16))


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
FAIL_LIMIT = 5            # wrong PIN/password attempts per IP…
FAIL_WINDOW_SECONDS = 15 * 60   # …per 15 minutes, then locked out
# Global per-gallery/event/account budget: an IP-rotating attacker
# still hits this ceiling (4-digit PIN space cannot be searched).
GLOBAL_FAIL_LIMIT = int(os.environ.get("PIN_GLOBAL_FAIL_LIMIT", "30"))
GLOBAL_FAIL_WINDOW_SECONDS = int(
    os.environ.get("PIN_GLOBAL_FAIL_WINDOW_SECONDS", "3600"))
SEARCH_LIMIT = 10         # guest selfie searches…
SEARCH_WINDOW_SECONDS = 60 * 60  # …per hour per IP per event
# Per-event global search rate: IP rotation cannot burn the whole
# search cap / deny real guests in one burst. Generous for a wedding
# (3000/hr = 50/min sustained — thousands of guests searching after
# the QR announcement) on top of the per-IP limit + total cap.
SEARCH_GLOBAL_LIMIT = int(os.environ.get("EVENT_SEARCH_GLOBAL_PER_HOUR", "3000"))
# Generous per-admin quotas (cost/abuse bound, far above studio use).
MAX_GALLERIES_PER_ADMIN = int(os.environ.get("MAX_GALLERIES_PER_ADMIN", "500"))
MAX_EVENTS_PER_ADMIN = int(os.environ.get("MAX_EVENTS_PER_ADMIN", "500"))


def _client_ip() -> str:
    # serverless-wsgi sets REMOTE_ADDR from API Gateway's sourceIp.
    ip = (request.remote_addr or "").strip()
    if not ip:
        ip = (request.headers.get("X-Forwarded-For") or "") \
            .split(",")[0].strip()
    return ip or "unknown"


def _rate_key(kind: str, ident: str) -> str:
    return f"{kind}:{ident}:{_client_ip()}"


def _too_many(retry_after: int, code: str = "attempts_locked",
              message: str = None):
    minutes = max(1, -(-int(retry_after) // 60))
    resp = jsonify({
        "error": message or (
            "Too many incorrect attempts. Please try again in "
            f"{minutes} minute{'s' if minutes != 1 else ''}."),
        # Clients must distinguish a PIN lockout (show countdown,
        # clear PIN) from a search/rate limit (keep PIN, no lock).
        "code": code,
        "retry_after": retry_after,
        "retry_until": int(time.time()) + int(retry_after),
        "locked": code == "attempts_locked",
    })
    resp.status_code = 429
    resp.headers["Retry-After"] = str(retry_after)
    return resp


def _limiter_unavailable():
    # Fail CLOSED for PIN/login: if the limiter store is down we do
    # not silently drop brute-force protection.
    resp = jsonify({"error": "Too many attempts right now. "
                             "Please try again shortly.",
                    "locked": True, "retry_after": 60,
                    "retry_until": int(time.time()) + 60})
    resp.status_code = 503
    resp.headers["Retry-After"] = "60"
    return resp


def _lockout_response(key: str, limit=FAIL_LIMIT):
    """429 if locked out, 503 if the limiter is unavailable
    (fail closed), else None."""
    try:
        retry = store().rate_limit_retry_after(key, limit)
    except Exception:
        return _limiter_unavailable()
    return _too_many(retry) if retry else None


def _global_key(kind: str, ident: str) -> str:
    return f"{kind}-global:{ident}"


def _pin_lock_status(kind: str, ident: str) -> dict:
    """Server-authoritative lock state for status endpoints, so a
    page refresh re-renders the countdown instead of offering a
    fresh PIN attempt. Fail closed if the limiter is unavailable."""
    try:
        retry = max(
            store().rate_limit_retry_after(
                _rate_key(kind, ident), FAIL_LIMIT),
            store().rate_limit_retry_after(
                _global_key(kind, ident), GLOBAL_FAIL_LIMIT),
        )
    except Exception:
        retry = 60
    return {
        "locked": bool(retry),
        "retry_after": int(retry),
        "retry_until": int(time.time()) + int(retry) if retry else None,
    }


def _pin_lockout(kind: str, ident: str):
    """Per-IP lockout AND global per-target budget, fail closed.
    Read-only check (status/legacy paths); attempt paths reserve
    atomically via _reserve_attempt instead."""
    locked = _lockout_response(_rate_key(kind, ident))
    if locked:
        return locked
    return _lockout_response(_global_key(kind, ident), GLOBAL_FAIL_LIMIT)


def _reserve_attempt(kind: str, ident: str):
    """Atomically reserve one PIN/password attempt BEFORE verifying.

    Returns (locked_response_or_None, reservation). The reservation
    counts against per-IP (5/15 min) and global (30/hr) budgets, so a
    concurrent burst cannot overshoot either ceiling (the old
    check-then-record race). On success call _attempt_succeeded
    (per-IP cleared, global refunded); on failure the reservation
    stands as the failure count. Fail closed if limiter is down.
    """
    ip_key = _rate_key(kind, ident)
    global_key = _global_key(kind, ident)
    try:
        allowed, retry, ip_count = store().rate_limit_reserve(
            ip_key, FAIL_LIMIT, FAIL_WINDOW_SECONDS)
        if not allowed:
            return _too_many(retry), None
        allowed, retry, global_count = store().rate_limit_reserve(
            global_key, GLOBAL_FAIL_LIMIT, GLOBAL_FAIL_WINDOW_SECONDS)
        if not allowed:
            try:
                store().rate_limit_decrement(ip_key)
            except Exception:
                pass
            return _too_many(retry), None
    except Exception:
        return _limiter_unavailable(), None
    return None, {"kind": kind, "ident": ident,
                  "ip_count": ip_count, "global_count": global_count}


def _attempt_failed(reservation):
    """429 when this failure reached a ceiling (timer starts on the
    5th wrong try, not the 6th), else None (caller returns 401)."""
    if not reservation:
        return None
    kind, ident = reservation["kind"], reservation["ident"]
    try:
        if reservation["ip_count"] >= FAIL_LIMIT:
            retry = store().rate_limit_retry_after(
                _rate_key(kind, ident), FAIL_LIMIT) or FAIL_WINDOW_SECONDS
            return _too_many(retry)
        if reservation["global_count"] >= GLOBAL_FAIL_LIMIT:
            retry = store().rate_limit_retry_after(
                _global_key(kind, ident), GLOBAL_FAIL_LIMIT) \
                or GLOBAL_FAIL_WINDOW_SECONDS
            return _too_many(retry)
    except Exception:
        return _limiter_unavailable()
    return None


def _attempt_succeeded(reservation):
    """Clear this IP's failures and refund the global reservation:
    a correct PIN/password is not a wrong attempt, and valid guests
    must not consume the global wrong-PIN budget (wedding-day DoS)."""
    if not reservation:
        return
    kind, ident = reservation["kind"], reservation["ident"]
    _clear_failures(_rate_key(kind, ident))
    try:
        store().rate_limit_decrement(_global_key(kind, ident))
    except Exception:
        pass


def _rate_limit_hit_or_429(kind: str, ident: str, limit: int,
                           window: int, delta: int = 1):
    """Generic per-IP throttle for public/expensive endpoints.
    Fail-open here (availability) — PIN/login use the fail-closed
    helpers above; expensive work stays bounded by other caps."""
    key = _rate_key(kind, ident)
    try:
        hits = store().rate_limit_hit(key, window, delta=delta)
        if hits > limit:
            retry = store().rate_limit_retry_after(key, limit + 1) or window
            return _too_many(
                retry, code="rate_limited",
                message="Too many requests right now. "
                        "Please try again shortly.")
    except Exception:
        pass
    return None


def _clear_failures(key: str) -> None:
    try:
        store().rate_limit_clear(key)
    except Exception:
        pass


def _clear_global_lockout(kind: str, ident: str) -> None:
    """Owner manual unlock: clears the global wrong-PIN budget (and
    the owner's own IP counter). Guest IPs keep their own lockouts."""
    _clear_failures(_global_key(kind, ident))
    _clear_failures(_rate_key(kind, ident))


# ------------------------------------------------- couple's gallery tokens
def make_gallery_token(gallery, role="client") -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "type": "gallery",
        "gallery": gallery.slug,
        "role": role if role in ("client", "guest") else "client",
        # Revoked when any gallery PIN changes (pin_version bump).
        "tv": int(getattr(gallery, "pin_version", 0) or 0),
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
        data = get_gallery_token_data() or {}
        token_slug = data.get("gallery")
        if not token_slug or token_slug != slug.strip().lower():
            return jsonify({"error": "This gallery needs its passcode."}), 401
        # PIN-change revocation: token version must match the gallery's
        # current pin_version (legacy no-tv tokens only while it is 0).
        gallery = store().get_gallery_by_slug(slug.strip().lower())
        if gallery is not None:
            try:
                tv = int(data.get("tv", 0))
            except (TypeError, ValueError):
                tv = -1
            if tv != int(getattr(gallery, "pin_version", 0) or 0):
                return jsonify(
                    {"error": "This gallery needs its passcode."}), 401
            if not gallery_is_live(gallery):
                return jsonify(
                    {"error": "This gallery is currently offline.",
                     "offline": True}), 403
        return fn(slug, *args, **kwargs)
    return wrapper


# ---------------------------------------------------------------- payloads
_ALLOWED_HOSTS = {
    h.strip().lower() for h in os.environ.get("ALLOWED_HOSTS", "").split(",")
    if h.strip()} | {
    "dknott.dknottphotography.in", "localhost", "127.0.0.1"}


def _host_allowed(host: str) -> bool:
    host = (host or "").split(":")[0].strip().lower()
    if host in _ALLOWED_HOSTS:
        return True
    # API Gateway execute-api hosts (QR/OG URLs are built on them).
    return bool(re.fullmatch(
        r"[a-z0-9]+\.execute-api\.[a-z0-9-]+\.amazonaws\.com", host))


def _public_base() -> str:
    """Base for QR/OG URLs. BACKEND_URL wins; otherwise the request
    host only if allowlisted — a spoofed Host header must never put
    an attacker domain into a photographer's QR/share links."""
    configured = (app.config["BACKEND_URL"] or "").rstrip("/")
    if configured.startswith("https://") or (
            not is_production()
            and configured.startswith("http://localhost")):
        return configured
    if _host_allowed(request.host):
        scheme = "https" if is_production() else request.scheme
        return f"{scheme}://{request.host}"
    return _frontend_base()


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
        resp = _redirect(target_url, code=302)
        # Same URL serves crawler OG HTML and human redirect based on
        # User-Agent. Never let a CDN cache either variant for the
        # other (Vercel served the cached WhatsApp OG page, blank
        # "Open" link, to human browsers).
        resp.headers["Cache-Control"] = "private, no-store"
        resp.headers["Vary"] = "User-Agent"
        return resp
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
</head><body style="font-family:system-ui,sans-serif;text-align:center;padding:48px 20px">
<p>{t}</p><p><a href="{target}" style="display:inline-block;padding:14px 28px;border-radius:999px;background:#521324;color:#fff;text-decoration:none;font-weight:600">Open gallery</a></p>
</body></html>"""
    return page, 200, {"Content-Type": "text/html; charset=utf-8",
                       "Cache-Control": "private, no-store",
                       "Vary": "User-Agent"}


def _parse_cover_crop(raw):
    """Validated DP crop dict or None. mode square (default, legacy
    crops have no mode) or full (whole photo, no crop in share.jpg).
    zoom 1-3, pan -1..1."""
    if raw is None:
        return None
    if isinstance(raw, str):
        try:
            raw = json.loads(raw or "{}")
        except Exception:
            return None
    if not isinstance(raw, dict) or not raw:
        return None
    try:
        zoom = float(raw.get("zoom", 1))
        pan_x = float(raw.get("pan_x", 0))
        pan_y = float(raw.get("pan_y", 0))
    except (TypeError, ValueError):
        return None
    if not (1 <= zoom <= 3 and -1 <= pan_x <= 1 and -1 <= pan_y <= 1):
        return None
    mode = raw.get("mode", "square")
    if mode not in ("square", "full"):
        return None
    crop = {"zoom": round(zoom, 4), "pan_x": round(pan_x, 4),
            "pan_y": round(pan_y, 4)}
    if "mode" in raw:
        crop["mode"] = mode
    return crop


def _gallery_cover_crop(gallery):
    return _parse_cover_crop(getattr(gallery, "cover_crop_json", "{}"))


LOGO_KIND_FIELDS = {
    "site": "site_logo_key",
    "wm-white": "wm_logo_white_key",
    "wm-black": "wm_logo_black_key",
}


def _safe_int(value, default=0):
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return default


def _safe_float(value, default=0.0):
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return default


def _logo_url(user, kind):
    if not user or not getattr(user, LOGO_KIND_FIELDS[kind], ""):
        return ""
    return (f"/api/branding/{user.id}/{kind}.png"
            f"?v={_safe_int(getattr(user, 'logo_version', 0))}")


def _logo_settings_payload(user):
    return {
        "site_logo_url": _logo_url(user, "site"),
        "wm_white_url": _logo_url(user, "wm-white"),
        "wm_black_url": _logo_url(user, "wm-black"),
        "wm_default_size": _safe_float(getattr(user, "wm_default_size", 9), 9) or 9,
        "wm_default_position": getattr(user, "wm_default_position", "left") or "left",
        "logo_version": _safe_int(getattr(user, "logo_version", 0)),
    }


def _owner_logo_bytes(user):
    """{'white': bytes|None, 'black': bytes|None} custom watermark logos."""
    if not user:
        return {}
    return {
        "white": gallery_s3.get_custom_logo_bytes(
            getattr(user, "wm_logo_white_key", "") or None),
        "black": gallery_s3.get_custom_logo_bytes(
            getattr(user, "wm_logo_black_key", "") or None),
    }


def _gallery_owner(gallery):
    try:
        return store().get_user(gallery.admin_id) if gallery else None
    except Exception:
        return None


def _generate_derivatives(item, gallery=None, logos=None):
    # gallery/logos may be hoisted by bulk callers (watermark-all)
    # so a whole gallery does not re-fetch owner + logos per photo.
    if logos is None:
        if gallery is None:
            try:
                gallery = store().get_gallery(item.gallery_id)
            except Exception:
                gallery = None
        logos = _owner_logo_bytes(_gallery_owner(gallery))
    return gallery_s3.generate_derivatives(item, logos)


def _share_image_response(preview_key, crop=None, owner=None):
    logo = gallery_s3.get_custom_logo_bytes(
        getattr(owner, "site_logo_key", "") or None) if owner else None
    data = gallery_s3.share_image_jpeg(
        gallery_s3.get_object_bytes(preview_key), crop=crop, logo_bytes=logo)
    return data, 200, {"Content-Type": "image/jpeg",
                       "Content-Length": str(len(data)),
                       "Cache-Control": "public, max-age=3600"}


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


# Light projection for list/count/cover/repair scans: every field
# counts, folder chips, re-upload notice, cover choice and the
# logo-repair decision need — and nothing else. A 1,749-photo
# gallery (live 1 Jan 2027) returned blank skeleton tiles because
# EVERY page request re-read all 1,749 full rows, recomputed the
# gallery payload, and the frontend sequentially fetched 9 such
# pages before rendering anything (then re-fetched all 9 on every
# 2.5 s processing poll). Full rows are now batch-fetched only for
# the <=200 rows in the returned page; presigning stays page-only.
MEDIA_LIST_LIGHT_FIELDS = (
    "filename", "media_type", "status", "folder", "sort_order",
    "quarantined", "processing_error", "processing_error_code",
    "processing_attempts", "s3_preview_key", "s3_thumb_key", "s3_preview_webp_key",
                    "s3_thumb_webp_key",
    "s3_full_key", "width", "height", "size_bytes", "poster_status",
    "wm_apply", "wm_printed", "wm_state_version", "logo_override",
    "wm_size", "wm_position", "wm_opacity", "derivative_version",
)


def _gallery_media_light(gallery):
    return store().list_media_by_gallery(
        gallery.id, fields=MEDIA_LIST_LIGHT_FIELDS)


def _full_media_page(light_page):
    """Full rows for one light page, in page order. A row that
    vanished between scan and batch fetch falls back to its light
    row (preview key present, so the tile still shows the photo)
    instead of a blank-URL placeholder."""
    if not light_page:
        return []
    try:
        full = {m.id: m for m in store().get_media_many(
            [m.id for m in light_page])}
    except Exception as exc:
        # A page-fetch failure (e.g. BatchGetItem AccessDenied when
        # IAM lagged PR #156) must never zero the gallery: light
        # rows carry preview/thumb/full keys + dimensions, so tiles
        # still render and open. Full rows return next load.
        log_exception("media_page_fetch_degraded", exc,
                      count=len(light_page))
        return list(light_page)
    out = []
    for light in light_page:
        row = full.get(light.id)
        if row is None:
            log_exception(
                "media_page_row_missing",
                RuntimeError("batch fetch missed scanned row"),
                media_id=light.id)
            row = light
        out.append(row)
    return out


def _folder_filter(items, folder_arg):
    """Server-side album filter: ?folder=Wedding returns only that
    album's page (counts stay gallery-wide). Absent/All = no filter.
    Matching is on the effective folder, case-insensitive, so
    General/Wedding Videos behave exactly like the admin chips."""
    wanted = str(folder_arg or "").strip()
    if not wanted or wanted.lower() == "all":
        return items
    return [m for m in items
            if (_effective_folder(m.folder, m.media_type)
                or "General").lower() == wanted.lower()]


def _is_quarantined(item) -> bool:
    """Magic-byte/size rejects stay quarantined in place.

    New rows carry quarantined=True; legacy failed rows are inferred
    from their structured code/error so an old polyglot can never
    regain a clean_url or deliverable count after this deploy."""
    if bool(getattr(item, "quarantined", False)):
        return True
    code = str(getattr(item, "processing_error_code", "") or "")
    err = str(getattr(item, "processing_error", "") or "").lower()
    return code in ("invalid_type", "upload_rejected") or \
        "content does not match" in err or "upload rejected" in err


def _is_deliverable_media(item) -> bool:
    if _is_quarantined(item):
        return False
    status = getattr(item, "status", "ready") or "ready"
    if (getattr(item, "media_type", "photo") or "photo") == "video":
        return status in ("uploaded", "ready")
    return status == "ready"


def _gallery_deliverable_count(gallery, media=None) -> int:
    """Guest/client count: processing/failed/quarantined excluded."""
    rows = _gallery_media_light(gallery) if media is None else media
    return len([m for m in rows
                if m.status != "deleting" and _is_deliverable_media(m)
                and not _is_locked_folder(
                    gallery,
                    _effective_folder(m.folder, m.media_type) or "General")])


def _gallery_media_count(gallery, media=None) -> int:
    """Admin primary count: every non-deleting media row.

    Guests must use _gallery_deliverable_count instead. Keeping the
    admin total here makes list/detail/album/All counts agree even
    while photos are processing or failed."""
    rows = _gallery_media_light(gallery) if media is None else media
    return len([m for m in rows if m.status != "deleting"])


# --- media pagination (28 Dec 2026: full list > Lambda 6 MB sync
# payload limit -> HTTP 500, albums 0). Every media list endpoint
# returns ONE page (max 200, presigned URLs only for that page,
# response well under 1 MB) + separate total counts. Frontend
# auto-loads following pages via next_cursor; render caps
# (Show more) stay in the UI. Cursor is an opaque offset into the
# store's stable sort; clients dedupe by id if uploads shift it.
MEDIA_PAGE_LIMIT = 200


def _page_params():
    try:
        limit = int(request.args.get("limit") or MEDIA_PAGE_LIMIT)
    except (TypeError, ValueError):
        limit = MEDIA_PAGE_LIMIT
    limit = max(1, min(MEDIA_PAGE_LIMIT, limit))
    offset = 0
    raw = request.args.get("cursor") or ""
    if raw:
        try:
            offset = max(0, int(base64.urlsafe_b64decode(
                raw.encode() + b"=" * (-len(raw) % 4)).decode()))
        except Exception:
            offset = 0
    return offset, limit


def _paginate(items):
    """(page_items, pagination_dict) for the current request."""
    offset, limit = _page_params()
    total = len(items)
    page = items[offset:offset + limit]
    next_offset = offset + len(page)
    next_cursor = None
    if next_offset < total:
        next_cursor = base64.urlsafe_b64encode(
            str(next_offset).encode()).decode().rstrip("=")
    return page, {
        "total": total,
        "limit": limit,
        "returned": len(page),
        "next_cursor": next_cursor,
        "has_more": next_cursor is not None,
    }


def _media_counts(items):
    """Counts over the FULL list, separate from the page payload,
    so album chips/totals are right before all pages load."""
    items = [m for m in (items or [])
             if getattr(m, "status", "") != "deleting"]
    folder_counts = {}
    folder_deliverable = {}
    counts = {"total": len(items), "photos": 0, "videos": 0,
              "ready": 0, "processing": 0, "failed": 0,
              "deliverable": 0, "quarantined": 0}
    for m in items:
        if (getattr(m, "media_type", "photo") or "photo") == "video":
            counts["videos"] += 1
        else:
            counts["photos"] += 1
        status = getattr(m, "status", "ready") or "ready"
        if status in ("processing", "uploaded"):
            counts["processing"] += 1
        elif status in counts:
            counts[status] += 1
        if _is_quarantined(m):
            counts["quarantined"] += 1
        folder = _effective_folder(
            getattr(m, "folder", ""), getattr(m, "media_type", "photo")) \
            or "General"
        folder_counts[folder] = folder_counts.get(folder, 0) + 1
        if _is_deliverable_media(m):
            counts["deliverable"] += 1
            folder_deliverable[folder] = \
                folder_deliverable.get(folder, 0) + 1
    counts["images"] = counts["photos"]
    counts["non_deliverable"] = counts["total"] - counts["deliverable"]
    counts["folders"] = folder_counts
    counts["folders_deliverable"] = folder_deliverable
    return counts


def _gallery_count_fields(gallery, media):
    """Admin count fields shared by list/detail/complete/delete."""
    rows = [m for m in (media or []) if m.status != "deleting"]
    counts = _media_counts(rows)
    folders = gallery_folders(gallery, rows)
    return {
        "media_count": counts["total"],
        "images_count": counts["photos"],
        "videos_count": counts["videos"],
        "albums_count": len(folders),
        "deliverable_count": counts["deliverable"],
        "counts": counts,
        "folders": folders,
    }


def _parse_reupload_entries(raw):
    out=[]
    seen=set()
    for e in _json_list(raw):
        if isinstance(e,dict) and e.get("filename"):
            entry={"filename":str(e["filename"]),"folder":str(e.get("folder") or "")}
        elif isinstance(e,str) and e:
            entry={"filename":e,"folder":""}
        else:
            continue
        key=(entry["filename"],entry["folder"])
        if key not in seen:
            out.append(entry); seen.add(key)
    return out

def _reupload_entries(gallery):
    return _parse_reupload_entries(getattr(gallery,"reupload_json","[]"))

def _dismissed_reupload_entries(gallery):
    return _parse_reupload_entries(
        getattr(gallery,"reupload_dismissed_json","[]"))

def _reupload_key(entry):
    return (str(entry.get("filename") or ""),
            str(entry.get("folder") or ""))

def _save_reupload_notice(gallery):
    try:
        _save_fields("galleries",gallery,
                     "reupload_json","reupload_dismissed_json")
    except Exception as exc:
        log_exception("reupload_notice_failed", exc,
                      gallery_id=gallery.id)

def _remember_reupload(gallery, items):
    """Record a fresh failure and clear any earlier dismissal for
    that filename+folder, so a repeat failure shows the banner."""
    entries=_reupload_entries(gallery)
    seen={_reupload_key(e) for e in entries}
    fresh_keys=set()
    for item in items:
        e={"filename":item.filename or "photo","folder":item.folder or ""}
        fresh_keys.add(_reupload_key(e))
        if _reupload_key(e) not in seen:
            entries.append(e);seen.add(_reupload_key(e))
    dismissed=[e for e in _dismissed_reupload_entries(gallery)
               if _reupload_key(e) not in fresh_keys]
    gallery.reupload_json=json.dumps(entries[-500:])
    gallery.reupload_dismissed_json=json.dumps(dismissed[-500:])
    _save_reupload_notice(gallery)
    return entries

def _forget_reupload(gallery, filename):
    entries=[e for e in _reupload_entries(gallery)
             if e["filename"]!=filename]
    dismissed=[e for e in _dismissed_reupload_entries(gallery)
               if e["filename"]!=filename]
    if (len(entries)!=len(_reupload_entries(gallery))
            or len(dismissed)!=len(_dismissed_reupload_entries(gallery))):
        gallery.reupload_json=json.dumps(entries)
        gallery.reupload_dismissed_json=json.dumps(dismissed)
        _save_reupload_notice(gallery)

def _mark_failed_media(gallery, item, error=None, quarantined=None):
    """C-01: permanent/exhausted failure keeps original + row.

    status=failed with structured error_code; filename joins
    the re-upload notice. Only explicit photographer Delete
    (single/bulk/folder/gallery) removes originals."""
    stored = store().get_media(item.id)
    if stored is None or stored.status == "deleting":
        return False
    original_status = stored.status or "processing"
    if error is not None:
        item.processing_error = str(error)[:300]
    item.status = "failed"
    item.processing_error_code = gallery_s3.error_code_for(
        error if error is not None
        else getattr(item, "processing_error", ""))
    if quarantined is None:
        quarantined = item.processing_error_code in (
            "invalid_type", "upload_rejected")
    item.quarantined = bool(quarantined)
    item.reprocess_queued_at = None
    if gallery.cover_media_id == item.id:
        gallery.cover_media_id = None
        try:
            _save_fields("galleries", gallery, "cover_media_id")
        except Exception as exc:
            log_exception("failed_cover_clear_failed", exc,
                          media_id=item.id)
    # Explicit values + conditional on stored status: a delete
    # tombstone can never flip back to failed (MemoryStore may
    # alias stored/item, so restore before the conditional write).
    fields = {
        "status": "failed",
        "processing_error": getattr(item, "processing_error", None),
        "processing_error_code": item.processing_error_code,
        "quarantined": item.quarantined,
        "reprocess_queued_at": None,
        "processing_attempts": getattr(item, "processing_attempts", 0),
        "content_sha256": getattr(item, "content_sha256", ""),
        "perceptual_hash": getattr(item, "perceptual_hash", ""),
    }
    stored.status = original_status
    try:
        updated = store().update_fields(
            "media", item.id, fields,
            expected={"status": original_status})
    except Exception as exc:
        log_exception("failed_record_failed", exc, media_id=item.id)
        return False
    if not updated:
        # Deleted/deleting won the race: no failed row, no notice.
        return False
    _remember_reupload(gallery, [item])
    return True


def _is_permanent_failed(item):
    return item.status == "failed" and (
        _safe_int(getattr(item, "processing_attempts", 0)) >= 3
        or gallery_s3.is_permanent_error(
            getattr(item, "processing_error", "")))


def _failed_reupload_entries(gallery, items=None):
    """Visible re-upload notice: legacy entries merged with
    permanent failed rows, minus photographer-dismissed entries.

    Dismissal never deletes/changes the failed row or original.
    A later failure clears dismissal in _remember_reupload /
    derivative _mark_failed, so the notice reappears then."""
    dismissed={_reupload_key(e)
               for e in _dismissed_reupload_entries(gallery)}
    failed_keys=set()
    ready_keys=set()
    derived=[]
    for m in (items or []):
        key=(m.filename or "photo", m.folder or "")
        if _is_permanent_failed(m):
            failed_keys.add(key)
            derived.append({"filename":key[0],"folder":key[1]})
        elif (getattr(m,"status","") in ("ready","uploaded")
              and not _is_quarantined(m)):
            ready_keys.add(key)
    entries=[]
    seen=set()
    for e in _reupload_entries(gallery) + derived:
        key=_reupload_key(e)
        if key in seen or key in dismissed:
            continue
        # Successful re-upload/retry in same folder makes a legacy
        # notice obsolete unless another permanent failure remains.
        if items is not None and key in ready_keys and key not in failed_keys:
            continue
        entries.append(e); seen.add(key)
    return entries[-500:]


def _partition_permanent_failed(gallery, items, queue=True):
    """C-01: GET/reprocess never queues deletion of originals.
    Failed rows stay in the admin response (guests filter to
    ready elsewhere); removed list is always empty."""
    return items, []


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
    # Only dict entries: a corrupt/legacy entry must not 500 the
    # admin galleries list (access check calls .get on each).
    return [c for c in _json_list(
        getattr(gallery, "collaborators_json", "[]")) if isinstance(c, dict)]


def gallery_visitors(gallery):
    return _json_list(getattr(gallery, "visitors_json", "[]"))


def gallery_stored_folders(gallery):
    return [str(f).strip() for f in _json_list(
        getattr(gallery, "folders_json", "[]")) if str(f).strip()]


def gallery_folders(gallery, media=None):
    """Stored (possibly empty) folders + folders present on media."""
    out, seen = [], set()
    for name in gallery_stored_folders(gallery):
        if name.lower() not in seen:
            seen.add(name.lower()); out.append(name)
    for m in (_gallery_media_light(gallery) if media is None else media):
        name = _effective_folder(m.folder, m.media_type) or "General"
        if name.lower() not in seen:
            seen.add(name.lower()); out.append(name)
    return out


def _remember_gallery_folder(gallery, name):
    """Add to stored folders in memory; True when changed (caller
    persists folders_json field-level)."""
    name = (name or "").strip()[:80]
    if not name or name.lower() in ("general", "all", "all photos", "custom…"):
        return False
    folders = gallery_stored_folders(gallery)
    if name.lower() not in {f.lower() for f in folders}:
        folders.append(name)
        gallery.folders_json = json.dumps(folders[:100])
        return True
    return False


def _json_dict(raw):
    try:
        value = json.loads(raw or "{}")
        return value if isinstance(value, dict) else {}
    except Exception:
        return {}


def gallery_album_meta(gallery):
    """Sanitized {album: {locked, cover_media_id}} from album_meta_json."""
    out = {}
    for name, info in _json_dict(
            getattr(gallery, "album_meta_json", "{}")).items():
        folder = str(name or "").strip()[:80]
        if not folder or not isinstance(info, dict):
            continue
        cover = info.get("cover_media_id")
        out[folder] = {
            "locked": bool(info.get("locked")),
            "cover_media_id": str(cover) if cover else None,
        }
    return out


def _locked_folder_names(gallery):
    return [name for name, info in gallery_album_meta(gallery).items()
            if info.get("locked")]


def _is_locked_folder(gallery, folder):
    return (folder or "").strip().lower() in {
        name.lower() for name in _locked_folder_names(gallery)}


def _save_album_meta(gallery, meta):
    gallery.album_meta_json = json.dumps(meta)
    _save_fields("galleries", gallery, "album_meta_json")


def _canonical_folder(gallery, folder, media=None):
    """Existing folder name with stored casing, or None."""
    wanted = (folder or "").strip().lower()
    if not wanted:
        return None
    for name in gallery_folders(gallery, media):
        if name.lower() == wanted:
            return name
    return None


def _save_fields(kind, record, *fields, expected=None):
    """Persist only the named fields (M2: no whole-record rewrites
    that can resurrect a rotated PIN / removed collaborator).

    Media rows are additionally conditional on the status stored
    right now: a delete tombstone (or a vanished row) can never be
    flipped back to processing/uploaded/failed/ready by a stale
    complete/retry/edit writer racing the delete."""
    if kind in ("media", "event_media"):
        getter = (store().get_media if kind == "media"
                  else store().get_event_media)
        current = getter(record.id)
        if current is None or current.status == "deleting":
            return False
        expected = dict(expected or {})
        expected.setdefault("status", current.status or "processing")
    return store().update_fields(
        kind, record.id, {f: getattr(record, f, None) for f in fields},
        expected=expected)


def _now_iso():
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat()


def _queue_purge(kind, rid, folder=None):
    """Hand a delete tombstone to DerivativeFunction (900 s,
    parallel batches) and return (queued, inline_result).

    The API already marked the tombstone + returns 202, so the
    admin UI removes the item instantly. Without
    DERIVATIVE_FUNCTION_NAME (local/tests) the purge runs inline
    so behaviour stays testable. An invoke failure keeps the
    tombstone: repeat DELETE re-queues (idempotent) and the daily
    sweep finishes it — never a half-deleted live gallery."""
    payload = {"kind": kind, "id": str(rid)}
    if folder:
        payload["folder"] = folder
    if not os.environ.get("DERIVATIVE_FUNCTION_NAME"):
        return False, purge_service.run_purge_job(store(), payload)
    try:
        import boto3
        boto3.client(
            "lambda",
            region_name=os.environ.get("AWS_REGION", "ap-southeast-2"),
        ).invoke(
            FunctionName=os.environ["DERIVATIVE_FUNCTION_NAME"],
            InvocationType="Event",
            Payload=json.dumps({"purge_job": payload}).encode())
        return True, None
    except Exception as exc:
        log_exception("purge_invoke_failed", exc,
                      request_id=_request_id(), kind=kind, id=str(rid))
        return False, None


def _delete_progress(total, remaining):
    total = _safe_int(total)
    remaining = _safe_int(remaining)
    done = max(0, total - remaining) if total else 0
    return {"total": total, "done": done, "remaining": remaining,
            "percent": (100 if remaining == 0
                        else int(done * 100 / total) if total else 0)}


def gallery_is_live(gallery) -> bool:
    """Online, not past expiry, and not a delete tombstone."""
    if getattr(gallery, "status", "active") == "deleting":
        return False
    if not getattr(gallery, "is_online", True):
        return False
    expiry = (getattr(gallery, "expiry_date", None) or "").strip()
    if expiry:
        today = datetime.now(timezone.utc).date().isoformat()
        if today > expiry[:10]:
            return False
    return True


def _bump_gallery_counter(gallery, field):
    """Atomic counter ADD — never a whole-record put, so a view/PIN
    bump cannot resurrect a cleared PIN or stale settings."""
    try:
        value = store().increment_counter("galleries", gallery.id, field)
        if value is not None:
            setattr(gallery, field, value)
    except Exception:
        pass  # insights must never break guest access


def _bump_event_counter(event, field):
    try:
        value = store().increment_counter("events", event.id, field)
        if value is not None:
            setattr(event, field, value)
    except Exception:
        pass  # insights must never break guest access


def _owner_pin_display(record, field, kind):
    """Decrypted PIN for the OWNER only; migrates legacy plaintext /
    legacy-key ciphertext on read via a field-level update (never a
    whole-record rewrite that could resurrect stale state)."""
    value = getattr(record, field, None)
    if not value:
        return None
    plain = decrypt_pin_display(value)
    if migrate_pin_displays(record):
        try:
            store().update_fields(kind, record.id, {
                f: getattr(record, f, None)
                for f in ("pin_display", "guest_pin_display")
                if hasattr(record, f)})
        except Exception:
            pass  # display still works; next write migrates
    return plain


def gallery_payload(gallery, access="owner", media=None) -> dict:
    """Admin payload ONLY (list/detail/settings). PIN display is
    OWNER-only (edit/view collaborators get None); view collaborators
    also get no collaborator emails or visitor count."""
    is_owner_access = access == "owner"
    # Fetch media ONCE per gallery (folders + cover + count below).
    # This used to query the full media list three times per gallery;
    # with a 258-photo album on a 2-RCU GSI, especially while
    # Retry-all-failed is writing, DynamoDB throttling turned the
    # whole admin galleries list into a 500. A throttled/failed media
    # fetch now degrades this gallery's folders/count/cover instead
    # of taking down the list.
    try:
        if media is None:
            # Light projection: counts/folders/cover/re-upload need
            # no full rows. The galleries list calls this per
            # gallery, so full rows here multiplied a 1,749-photo
            # gallery's read cost across every admin load.
            media = _gallery_media_light(gallery)
    except Exception as exc:
        log_exception("gallery_media_fetch_failed", exc, request_id=_request_id(), gallery_id=gallery.id)
        media = []
    # Folder-delete tombstones are already gone from the admin's
    # view: no folder chip, count, or cover from a deleting photo.
    media = [m for m in media if m.status != "deleting"]
    return {
        "id": gallery.id,
        "name": gallery.name,
        "slug": gallery.slug,
        "gallery_url": _gallery_url(gallery),
        "share_url": _gallery_share_url(gallery),
        "qr_url": f"{_public_base()}/api/gallery/{gallery.slug}/qr.png",
        "has_passcode": gallery.has_passcode,
        "pin_display": (_owner_pin_display(gallery, "pin_display", "galleries")
            if is_owner_access else None),
        "guest_pin_enabled": bool(getattr(gallery, "guest_pin_enabled", False)),
        "has_guest_pin": gallery.has_guest_pin,
        "guest_pin_display": (_owner_pin_display(gallery, "guest_pin_display", "galleries")
            if is_owner_access else None),
        "client_download": getattr(gallery, "client_download", None) or "optimized",
        "guest_download": getattr(gallery, "guest_download", None) or "optimized",
        "is_online": bool(getattr(gallery, "is_online", True)),
        "is_live": gallery_is_live(gallery),
        "status": getattr(gallery, "status", "active") or "active",
        "delete_total": _safe_int(getattr(gallery, "delete_total", 0)),
        "delete_done": _safe_int(getattr(gallery, "delete_done", 0)),
        "deleting_folders": _json_list(
            getattr(gallery, "deleting_folders_json", "[]")),
        "gallery_date": _effective_date(
            getattr(gallery, "gallery_date", None), gallery.created_at),
        "expiry_date": getattr(gallery, "expiry_date", None),
        "visitor_form_enabled": bool(getattr(gallery, "visitor_form_enabled", False)),
        "cta_enabled": bool(getattr(gallery, "cta_enabled", False)),
        "cta_text": getattr(gallery, "cta_text", "") or "",
        "cta_url": getattr(gallery, "cta_url", "") or "",
        "theme": getattr(gallery, "theme", "") or "",
        "contact_number": getattr(gallery, "contact_number", "") or "",
        "collaborators": (gallery_collaborators(gallery)
                          if access in ("owner", "edit") else []),
        "access": access,
        "insights": {
            "views": _safe_int(getattr(gallery, "views", 0)),
            "pin_opens": _safe_int(getattr(gallery, "pin_opens", 0)),
            "incorrect_pin_attempts": _safe_int(
                getattr(gallery, "incorrect_pin_attempts", 0)),
            "downloads": _safe_int(getattr(gallery, "downloads", 0)),
            "visitors": (len(gallery_visitors(gallery))
                         if access in ("owner", "edit") else 0),
        },
        **_gallery_count_fields(gallery, media),
        "album_meta": gallery_album_meta(gallery),
        "cover_media_id": gallery.cover_media_id,
        "cover_crop": _gallery_cover_crop(gallery),
        "cover_version": (
            f"{gallery.cover_media_id or 'first'}-"
            f"{getattr(gallery, 'cover_crop_json', '{}') or '{}'}"),
        # DP preview (watermarked, presigned ~1h; refreshed on load).
        # Frontend rows prefer stable share.jpg and use this fallback.
        "cover_url": _gallery_cover_url(gallery, media),
        "reupload_files": (_failed_reupload_entries(gallery, media) if access in ("owner","edit") else []),
        "created_at": gallery.created_at,
    }


def gallery_media_payload(item, admin=False, gallery=None, role="client",
                          include_clean=True) -> dict:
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
    quarantined = _is_quarantined(item)
    url = display_url = download_url = thumb_url = ""
    thumb_webp_url = display_webp_url = ""
    download_original_url = download_optimized_url = ""
    download_mode = "off"
    if quarantined:
        pass  # never guest/admin-deliverable; original kept only
    elif media_type == "photo":
        if status == "ready":
            full_key = item.s3_full_key or item.s3_preview_key
            url = gallery_s3.presigned_url(full_key) or ""
            display_url = gallery_s3.presigned_url(item.s3_preview_key) or url
            # 400px grid thumb when present; legacy photos (no
            # s3_thumb_key) fall back to the 900px preview.
            thumb_key = getattr(item, "s3_thumb_key", None)
            thumb_url = (gallery_s3.presigned_url(thumb_key)
                         if thumb_key else None) or display_url
            display_webp_url = gallery_s3.presigned_url(
                getattr(item, "s3_preview_webp_key", None)) or ""
            thumb_webp_url = gallery_s3.presigned_url(
                getattr(item, "s3_thumb_webp_key", None)) or ""
            download_name = os.path.splitext(item.filename or "photo")[0] + ".jpg"
            mode = "optimized" if admin or gallery is None else (
                getattr(gallery, "client_download", None) if role == "client"
                else getattr(gallery, "guest_download", None)) or "optimized"
            download_mode = mode
            if mode == "off" and not admin:
                # Download off is enforced, not advisory: guests get
                # the preview only, never the full-size URL.
                url = display_url
            if mode != "off":
                # Slim: no second presign of the same full key just
                # for Content-Disposition (5 URLs/photo -> 4 admin,
                # 3 guest); download_url reuses url below.
                download_optimized_url = url
            if mode == "originals":
                # Only when photographer explicitly allowed originals
                # for this role; optimized guests never receive this URL.
                download_original_url = gallery_s3.presigned_url(
                    item.s3_key, download_filename=item.filename or download_name) or ""
            download_url = download_original_url or download_optimized_url
    else:
        if status in ("uploaded", "ready"):
            mode = "optimized" if admin or gallery is None else (
                getattr(gallery, "client_download", None) if role == "client"
                else getattr(gallery, "guest_download", None)) or "optimized"
            download_mode = mode
            # View collaborators (admin payload, include_clean=False)
            # never receive the original video URL — there is no
            # watermarked video copy, so they get the poster only.
            # Guests with download off likewise: poster only.
            may_stream = include_clean if admin else mode != "off"
            url = (gallery_s3.presigned_url(item.s3_key) or "") \
                if may_stream else ""
            # Poster only if derivative Lambda actually made one.
            # poster_status records that at generation time; legacy
            # records ("") fall back to an existence HEAD. Never fall
            # back to the video URL: frontend would use it as poster.
            poster_status = getattr(item, "poster_status", "") or ""
            if poster_status == "ready":
                display_url = gallery_s3.presigned_url(
                    item.s3_preview_key) or ""
            elif poster_status == "none":
                display_url = ""
            else:
                try:
                    poster_exists = bool(
                        item.s3_preview_key
                        and gallery_s3.object_exists(
                            item.s3_preview_key))
                except Exception:
                    poster_exists = False  # transient: no poster
                display_url = (
                    gallery_s3.presigned_url(item.s3_preview_key)
                    if poster_exists else ""
                ) or ""
            thumb_url = display_url
            if mode != "off" and may_stream:
                download_optimized_url = url
            if mode == "originals" and may_stream:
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
        "thumb_url": thumb_url,
        "thumb_webp_url": thumb_webp_url,
        "display_webp_url": display_webp_url,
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
        "size_bytes": int(getattr(item, "size_bytes", 0) or 0),
        "width": int(getattr(item, "width", 0) or 0),
        "height": int(getattr(item, "height", 0) or 0),
        "aspect_ratio": (
            int(getattr(item, "height", 0) or 0) /
            int(getattr(item, "width", 1) or 1)
            if int(getattr(item, "width", 0) or 0) > 0 else None),
        "created_at": item.created_at,
    }
    if admin and media_type == "photo":
        # View collaborators: admin-shaped payload, but NO clean
        # original URL and no original fallback preview.
        payload["quarantined"] = quarantined
        payload["clean_url"] = (gallery_s3.presigned_url(
            item.s3_key, expires=15 * 60) or "") \
            if include_clean and not quarantined else ""
        payload["processing_error"] = getattr(item, "processing_error", None)
        err = (payload["processing_error"] or "").lower()
        payload["needs_reupload"] = bool(
            status == "failed" and (
                "missing" in err or "could not read" in err
                or "content does not match" in err
                or "upload rejected" in err))
        payload["processing_attempts"] = int(getattr(item,"processing_attempts",0) or 0)
        payload["processing_error_code"] = getattr(
            item, "processing_error_code", None)
        payload["transient"] = bool(
            status in ("processing", "uploaded")
            or (status == "failed"
                and payload["processing_attempts"] < 3
                and not gallery_s3.is_permanent_error(err)))
        # Admin fallback: derivatives pending/failed (or ready record
        # whose preview object is missing — frontend onError swaps)
        # must never be a blank tile. Show the clean original to the
        # photographer only; guests still get no URL until ready.
        if status != "ready" and payload["clean_url"]:
            payload["display_url"] = payload["clean_url"]
            payload["thumb_url"] = payload["thumb_url"] or payload["clean_url"]
            payload["url"] = payload["url"] or payload["clean_url"]
            payload["preview_fallback"] = "original"
        # Legacy detection fields cleared: no existing-logo labels.
        payload.update(gallery_s3.normalize_logo_state(
            getattr(item, "has_logo", False),
            getattr(item, "logo_score", 0),
            getattr(item, "logo_needs_review", False)))
        payload["logo_override"] = getattr(item, "logo_override", "") or ""
        payload["logo_position"] = ""
        payload["wm_apply"] = getattr(item, "wm_apply", True) is not False
        payload["wm_printed"] = bool(getattr(item, "wm_printed", False))
        payload["wm_state_version"] = int(
            getattr(item, "wm_state_version", 0) or 0)
        payload["derivative_version"] = int(
            getattr(item, "derivative_version", 0) or 0)
        payload["logo_repair_needed"] = gallery_s3.logo_repair_needed(item)
        _op = getattr(item, "wm_opacity", None)
        payload["wm_opacity"] = float(_op) if _op is not None else None
        try:
            payload["edit"] = json.loads(getattr(item, "edit_json", "{}") or "{}")
        except Exception:
            payload["edit"] = {}
    return payload


def _slug_suffix() -> str:
    """10-char random suffix (~52 bits) so gallery/event links cannot
    be guessed/enumerated from the couple/event name alone. Existing
    slugs are unchanged; only new galleries/events get longer ones."""
    alphabet = "abcdefghijklmnopqrstuvwxyz0123456789"
    return "".join(secrets.choice(alphabet) for _ in range(10))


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


def _valid_cta_url(url: str) -> bool:
    """https-only CTA links, no quotes/whitespace/control chars."""
    return bool(url) and len(url) <= 500 and bool(re.fullmatch(
        r"https://[^\s\"'<>]+", url))


# ---------------------------------------------------------------- public
@app.get("/api/health")
def health():
    # Public endpoint: status only, no infra details (bucket/table
    # names, region) for unauthenticated callers. Kept byte-compatible
    # for existing smoke checks; use /live and /ready for monitoring.
    return jsonify({"status": "ok", "gallery_storage": "s3", "database": "dynamodb"})


@app.get("/api/health/live")
def health_live():
    """Liveness: process/API only; never touches DynamoDB or S3."""
    return jsonify({"status": "ok", "request_id": _request_id()})


_readiness_cache = {"at": 0.0, "payload": None, "status": 200}


@app.get("/api/health/ready")
def health_ready():
    """Readiness for an external uptime checker (5-minute interval).

    Checks DynamoDB + S3 with existing IAM permissions, cached for
    30 seconds per warm Lambda so public probing cannot turn this
    into a paid-request amplifier. Component names only; no bucket,
    table, region or error detail is exposed.
    """
    limited = _rate_limit_hit_or_429("health-ready", "global", 120, 3600)
    if limited:
        return limited
    now = time.monotonic()
    if _readiness_cache["payload"] is not None and \
            now - _readiness_cache["at"] < 30:
        return jsonify(_readiness_cache["payload"]), _readiness_cache["status"]
    checks = {}
    for name, probe in (
            ("database", lambda: store().health_check()),
            ("gallery_storage", gallery_s3.health_check)):
        try:
            checks[name] = "ok" if probe() else "error"
        except Exception as exc:
            checks[name] = "error"
            log_exception("health_ready_failed", exc,
                          request_id=_request_id(), component=name)
    ready = all(v == "ok" for v in checks.values())
    payload = {
        "status": "ok" if ready else "degraded",
        "checks": checks,
        "request_id": _request_id(),
    }
    _readiness_cache.update(
        at=now, payload=payload, status=200 if ready else 503)
    return jsonify(payload), _readiness_cache["status"]


@app.post("/api/client-errors")
def client_errors():
    """Receive sanitised browser errors -> structured CloudWatch log.

    Public by necessity (guest pages crash too), so it is tightly
    bounded: 8 KB body, allowlisted fields, no auth/PII stored, and a
    per-IP rate limit. Returns 202 even for a useless report so the
    browser never retries or surfaces a secondary error.
    """
    if (request.content_length or 0) > 8192:
        return _generic_error(413, "Error report too large.", "payload_too_large")
    # Fail closed on limiter outage for this public log-ingestion
    # endpoint; monitoring must not become a log-flooding hole.
    try:
        hits = store().rate_limit_hit(
            _rate_key("client-errors", "global"), 3600)
    except Exception as exc:
        log_exception("client_error_limiter_failed", exc,
                      request_id=_request_id())
        return _generic_error(
            503, "Error reporting unavailable.", "reporting_unavailable")
    if hits > 60:
        return _too_many(3600, code="rate_limited",
                         message="Too many error reports.")
    data = _json_body()
    allowed_types = {
        "window_error", "unhandled_rejection", "react_render_error",
        "api_network_error", "api_5xx", "s3_upload_error",
        "s3_upload_network_error", "s3_upload_timeout", "client_error",
    }
    report_type = _str_value(data, "type", 60)
    if report_type not in allowed_types:
        report_type = "client_error"
    path = _str_value(data, "path", 200).split("?", 1)[0]
    if not path.startswith("/"):
        path = ""
    status = data.get("status")
    log_event(
        "error", "client_error",
        request_id=_request_id(),
        report_type=report_type,
        message=sanitize_text(data.get("message"), 500),
        stack=sanitize_text(data.get("stack"), 3000),
        path=path,
        component=sanitize_text(data.get("component"), 500),
        status=status if isinstance(status, int) and 100 <= status <= 599 else None,
        client_request_id=sanitize_text(data.get("request_id"), 80),
        online=data.get("online") if isinstance(data.get("online"), bool) else None,
        viewport=sanitize_text(data.get("viewport"), 30),
        release=sanitize_text(data.get("release"), 80),
        user_agent=sanitize_text(request.headers.get("User-Agent"), 200),
    )
    return jsonify({"status": "accepted", "request_id": _request_id()}), 202


@app.get("/api/gallery/<slug>")
def gallery_public(slug):
    gallery = store().get_gallery_by_slug(slug.strip().lower())
    if not gallery:
        return jsonify({"error": "Gallery not found"}), 404
    limited = _rate_limit_hit_or_429("gallery-public", gallery.slug, 600, 3600)
    if limited:
        return limited
    lock = _pin_lock_status("gallery-pin", gallery.slug)
    if not gallery_is_live(gallery):
        # Offline/expired: no name/date/count/cover leak to slug holders.
        return jsonify({"gallery": {
            "name": "Private Gallery", "slug": gallery.slug,
            "is_online": False, "gallery_date": None, "theme": "",
            "visitor_form_enabled": False, "media_count": 0,
            "cover_url": None, **lock,
        }, **lock})
    _bump_gallery_counter(gallery, "views")
    # One media query feeds both count and cover (was two full
    # list_media_by_gallery scans per PIN-page load).
    media = _gallery_media(gallery)
    return jsonify({"gallery": {
        "name": gallery.name,
        "slug": gallery.slug,
        "is_online": True,
        "gallery_date": _effective_date(
            getattr(gallery, "gallery_date", None), gallery.created_at),
        "theme": getattr(gallery, "theme", "") or "",
        "visitor_form_enabled": bool(getattr(gallery, "visitor_form_enabled", False)),
        "media_count": _gallery_deliverable_count(gallery, media),
        # Client request: cover/DP photo displays on PIN page and
        # WhatsApp preview (watermarked preview only, never original).
        "cover_url": _gallery_cover_url(gallery, media),
        "site_logo_url": _logo_url(_gallery_owner(gallery), "site"),
        **lock,
    }, **lock})


@app.post("/api/gallery/<slug>/unlock")
def gallery_unlock(slug):
    gallery = store().get_gallery_by_slug(slug.strip().lower())
    if not gallery:
        return jsonify({"error": "Gallery not found"}), 404
    if not gallery_is_live(gallery):
        return jsonify({"error": "This gallery is currently offline. "
                                 "Please contact your photographer.",
                        "offline": True}), 403
    locked, reservation = _reserve_attempt("gallery-pin", gallery.slug)
    if locked:
        return locked
    data = _json_body()
    passcode = _str_value(data, "passcode", 32)
    client_ok, client_migrate = pin_hash_status(
        gallery.passcode_hash, passcode)
    guest_ok, guest_migrate = (False, False)
    if client_ok:
        role = "client"
    else:
        guest_ok, guest_migrate = pin_hash_status(
            gallery.guest_pin_hash if gallery.guest_pin_enabled else None,
            passcode)
        role = "guest" if guest_ok else None
    if role is None:
        locked = _attempt_failed(reservation)
        _bump_gallery_counter(gallery, "incorrect_pin_attempts")
        if locked:
            return locked
        return jsonify({"error": "Wrong passcode — ask your photographer for the gallery passcode."}), 401
    # Migrate legacy/legacy-pepper PIN hash to current peppered format
    # (field-level; pin_version untouched, tokens stay valid).
    try:
        if role == "client" and client_migrate:
            gallery.rehash_passcode(passcode)
            store().update_fields("galleries", gallery.id,
                                  {"passcode_hash": gallery.passcode_hash})
        elif role == "guest" and guest_migrate:
            gallery.rehash_guest_pin(passcode)
            store().update_fields("galleries", gallery.id,
                                  {"guest_pin_hash": gallery.guest_pin_hash})
    except Exception:
        pass  # migration retries on next unlock
    _attempt_succeeded(reservation)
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
    limited = _rate_limit_hit_or_429("gallery-qr", gallery.slug, 60, 3600)
    if limited:
        return limited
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
    limited = _rate_limit_hit_or_429("gallery-share", gallery.slug, 120, 3600)
    if limited:
        return limited
    if not gallery_is_live(gallery):
        # Branded generic card; no couple name/cover while offline.
        return _share_page(
            "Dknott Photography",
            "This private gallery is currently offline. "
            "Please contact your photographer.",
            _gallery_share_url(gallery),
            f"{_public_base()}/api/gallery/{gallery.slug}/share.jpg",
            _gallery_url(gallery))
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
    limited = _rate_limit_hit_or_429(
        "gallery-share-img", gallery.slug, 120, 3600)
    if limited:
        return limited
    if not gallery_is_live(gallery):
        # Offline/expired only: branded card, no couple photo leak.
        return _share_image_response(None, owner=_gallery_owner(gallery))
    # Live gallery: WhatsApp/DP preview is the chosen DP photo
    # (watermarked preview only) even when a PIN protects entry —
    # client explicitly wants the DP on the share link, not logo.
    cover = _gallery_cover_media(gallery)
    # Watermarked preview only, never the clean original.
    return _share_image_response(
        cover.s3_preview_key if cover else None,
        crop=_gallery_cover_crop(gallery) if cover else None,
        owner=_gallery_owner(gallery))


@app.get("/api/gallery/<slug>/media")
@gallery_token_required
def gallery_media(slug):
    gallery = store().get_gallery_by_slug(slug.strip().lower())
    if not gallery:
        return jsonify({"error": "Gallery not found"}), 404
    if not gallery_is_live(gallery):
        return jsonify({"error": "This gallery is currently offline.",
                        "offline": True}), 403
    # 600/hr/IP: guests on venue Wi-Fi/NAT share one IP and reload
    # the grid often; 120/hr locked out a whole wedding hall.
    limited = _rate_limit_hit_or_429("gallery-media", gallery.slug, 600, 3600)
    if limited:
        return limited
    role = get_gallery_role()
    locked_folders = _locked_folder_names(gallery)
    try:
        # Light scan; guests stay ready-only, full rows + signing
        # only for the returned page (same scale fix as admin).
        items = [m for m in _gallery_media_light(gallery)
                 if not _is_quarantined(m) and (
                     m.status == "ready"
                     or (m.media_type == "video" and m.status == "uploaded"))
                 and not _is_locked_folder(
                     gallery,
                     _effective_folder(m.folder, m.media_type) or "General")]
        filtered = _folder_filter(items, request.args.get("folder"))
        light_page, pagination = _paginate(filtered)
        page = _full_media_page(light_page)
    except Exception as exc:
        log_exception("guest_media_list_failed", exc,
                      request_id=_request_id(), gallery_id=gallery.id)
        resp = jsonify({
            "error": "Photos are busy loading — retrying automatically…",
            "code": "photos_busy", "retry_after": 5})
        resp.status_code = 503
        resp.headers["Retry-After"] = "5"
        return resp
    if request.args.get("cursor"):
        return jsonify({
            "media": [gallery_media_payload(p, gallery=gallery, role=role)
                      for p in page],
            "pagination": pagination,
            "counts": _media_counts(items),
        })
    return jsonify({
        "media": [gallery_media_payload(p, gallery=gallery, role=role)
                  for p in page],
        "pagination": pagination,
        "counts": _media_counts(items),
        "gallery": gallery.name, "role": role,
        # Folders from the already-fetched items — no second
        # full media query per guest grid load.
        "folders": [f for f in gallery_folders(gallery, items)
                    if not _is_locked_folder(gallery, f)],
        "locked_folders": locked_folders,
        "album_meta": {name: info for name, info in
                       gallery_album_meta(gallery).items()
                       if not info.get("locked")},
        "download_mode": (getattr(gallery, "client_download", None)
                          if role == "client" else
                          getattr(gallery, "guest_download", None)) or "optimized",
        "visitor_form_enabled": bool(getattr(gallery, "visitor_form_enabled", False)),
        "cta": ({"text": gallery.cta_text, "url": gallery.cta_url}
                if getattr(gallery, "cta_enabled", False)
                and (gallery.cta_text or "").strip()
                and _valid_cta_url(gallery.cta_url or "") else None),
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
    limited = _rate_limit_hit_or_429("gallery-visitor", gallery.slug, 10, 3600)
    if limited:
        return limited
    data = _json_body()
    name = _str_value(data, "name", 120)
    email = _str_value(data, "email", 254).lower()
    phone = _str_value(data, "phone", 32)
    if not name:
        return jsonify({"error": "Please enter your name."}), 400
    if email and not EMAIL_RE.match(email):
        return jsonify({"error": "Please enter a valid email address."}), 400
    if phone and not PHONE_RE.match(phone):
        return jsonify({"error": "Please enter a valid phone number."}), 400
    entry = {"name": name, "email": email, "phone": phone,
             "role": get_gallery_role(),
             "at": datetime.now(timezone.utc).isoformat()}
    # Field-level conditional append: only visitors_json is written,
    # pinned to the value just read, so a concurrent PIN rotation /
    # collaborator removal / settings change can never be reverted
    # by a guest submit (and simultaneous visitors retry, not clobber).
    for _ in range(3):
        fresh = store().get_gallery(gallery.id)
        if fresh is None:
            return jsonify({"error": "Gallery not found"}), 404
        visitors = gallery_visitors(fresh)
        if len(visitors) >= 500:
            # Never evict legit visitors to make room for spam.
            return jsonify({"error": "Visitor list is full."}), 429
        old_json = getattr(fresh, "visitors_json", "[]")
        visitors.append(entry)
        if store().update_fields(
                "galleries", gallery.id,
                {"visitors_json": json.dumps(visitors)},
                expected={"visitors_json": old_json}):
            return jsonify({"ok": True}), 201
    return jsonify({"error": "Please try again."}), 409


@app.post("/api/gallery/<slug>/download-count")
@gallery_token_required
def gallery_download_count(slug):
    gallery = store().get_gallery_by_slug(slug.strip().lower())
    if not gallery:
        return jsonify({"error": "Gallery not found"}), 404
    limited = _rate_limit_hit_or_429(
        "gallery-download", gallery.slug, 120, 3600)
    if limited:
        return limited
    _bump_gallery_counter(gallery, "downloads")
    return jsonify({"ok": True})


def _zip_status_response(gallery, status, http_status=200):
    payload = zip_export.public_status(status)
    if status.get("state") == "ready":
        zip_key, _ = zip_export.export_keys(gallery.id, status["job_id"])
        payload["download_url"] = gallery_s3.presigned_url(
            zip_key, download_filename=status.get("filename") or "gallery.zip",
            expires=zip_export.PRESIGN_SECONDS) or ""
        payload["download_expires_in"] = zip_export.PRESIGN_SECONDS
    resp = jsonify(payload)
    resp.status_code = http_status
    return resp


@app.post("/api/gallery/<slug>/zip")
@gallery_token_required
def gallery_zip_create(slug):
    """Start (or reattach to) a server-side one-file ZIP build.

    Body: {kind: "photo"|"video", album: "<folder>"|null}. The PIN
    token's role decides originals vs optimized vs off — the client
    cannot ask for more than its PIN allows. The build itself runs
    in DerivativeFunction (async); guests poll the status route."""
    gallery = store().get_gallery_by_slug(slug.strip().lower())
    if not gallery:
        return jsonify({"error": "Gallery not found"}), 404
    limited = _rate_limit_hit_or_429("gallery-zip", gallery.slug, 30, 3600)
    if limited:
        return limited
    data = _json_body()
    kind = "video" if _str_value(data, "kind", 10) == "video" else "photo"
    album = _str_value(data, "album", 80) or None
    role = get_gallery_role()
    mode = zip_export.download_mode_for(gallery, role)
    try:
        entries = zip_export.select_entries(
            gallery, _gallery_media(gallery), kind, album, mode)
    except zip_export.ZipExportError as exc:
        return _generic_error(exc.status, str(exc), exc.code)
    if not entries:
        return _generic_error(
            404, f"No {'videos' if kind == 'video' else 'photos'} to download.",
            "zip_empty")
    if not gallery_s3.configured():
        return _generic_error(503, "Downloads are unavailable right now.",
                              "zip_unavailable")
    job_id = zip_export.job_id_for(gallery.id, role, kind, album, mode, entries)
    existing = zip_export.read_status(gallery.id, job_id)
    now = int(time.time())
    if existing and existing.get("role") == role:
        state = existing.get("state")
        fresh = int(existing.get("expires_at") or 0) > now
        running_fresh = state in ("queued", "running") and \
            now - int(existing.get("updated_at") or 0) < \
            zip_export.STALE_RUNNING_SECONDS
        if (state == "ready" and fresh) or running_fresh:
            # Same selection already built/building: share it instead
            # of paying for a second identical ZIP.
            return _zip_status_response(
                gallery, existing, 200 if state == "ready" else 202)
    status = zip_export.new_status(gallery, job_id, role, kind, album,
                                   mode, entries)
    try:
        zip_export.write_status(gallery.id, job_id, status)
    except Exception as exc:
        log_exception("zip_export_status_write_failed", exc,
                      request_id=_request_id(), gallery_id=gallery.id)
        return _generic_error(503, "Downloads are unavailable right now.",
                              "zip_unavailable")
    _bump_gallery_counter(gallery, "downloads")
    payload = {"gallery_id": gallery.id, "job_id": job_id, "role": role,
               "kind": kind, "album": album or "", "mode": mode}
    if os.environ.get("DERIVATIVE_FUNCTION_NAME"):
        try:
            import boto3
            boto3.client(
                "lambda",
                region_name=os.environ.get("AWS_REGION", "ap-southeast-2"),
            ).invoke(
                FunctionName=os.environ["DERIVATIVE_FUNCTION_NAME"],
                InvocationType="Event",
                Payload=json.dumps({"zip_export": payload}).encode())
        except Exception as exc:
            log_exception("zip_export_invoke_failed", exc,
                          request_id=_request_id(), gallery_id=gallery.id)
            status.update(state="failed",
                          error="ZIP preparation failed — please try again.",
                          updated_at=now)
            try:
                zip_export.write_status(gallery.id, job_id, status)
            except Exception:
                pass
            return _generic_error(
                503, "ZIP preparation failed — please try again.",
                "zip_unavailable")
        return _zip_status_response(gallery, status, 202)
    if is_production():
        return _generic_error(503, "Downloads are unavailable right now.",
                              "zip_unavailable")
    # Local/tests only: no worker Lambda, build inline (small galleries).
    zip_export.build_zip(store(), payload)
    status = zip_export.read_status(gallery.id, job_id) or status
    return _zip_status_response(
        gallery, status, 200 if status.get("state") == "ready" else 502)


@app.get("/api/gallery/<slug>/zip/<job_id>")
@gallery_token_required
def gallery_zip_status(slug, job_id):
    gallery = store().get_gallery_by_slug(slug.strip().lower())
    if not gallery:
        return jsonify({"error": "Gallery not found"}), 404
    if not re.fullmatch(r"[0-9a-f]{32}", job_id or ""):
        return jsonify({"error": "ZIP not found"}), 404
    limited = _rate_limit_hit_or_429(
        "gallery-zip-status", gallery.slug, 600, 3600)
    if limited:
        return limited
    status = zip_export.read_status(gallery.id, job_id)
    # Role must match the creator: a guest PIN must never collect a
    # client-originals ZIP (and vice versa the link stays private).
    if not status or status.get("gallery_id") != gallery.id or \
            status.get("role") != get_gallery_role():
        return jsonify({"error": "ZIP not found"}), 404
    if status.get("state") == "ready" and \
            int(status.get("expires_at") or 0) <= int(time.time()):
        return _generic_error(
            410, "This ZIP has expired — tap download to prepare it again.",
            "zip_expired")
    return _zip_status_response(gallery, status)


@app.get("/api/og/gallery")
def gallery_og():
    """HTML with Open Graph tags for link-preview crawlers.

    Vercel rewrites crawler user-agents on /couple-gallery?gallery=<slug>
    to this endpoint (query string preserved); real browsers get the
    static page. See frontend/vercel.json.
    """
    import html as _html

    slug = (request.args.get("gallery") or "").strip().lower()[:80]
    gallery = store().get_gallery_by_slug(slug) if slug else None
    if gallery is None:
        abort(404)
    limited = _rate_limit_hit_or_429("gallery-og", gallery.slug, 120, 3600)
    if limited:
        return limited
    # Stable share.jpg (never expiring presigned URL / SVG).
    cover_url = f"{_public_base()}/api/gallery/{gallery.slug}/share.jpg"
    live = gallery_is_live(gallery)
    name = _html.escape(
        (gallery.name or "Private Gallery") if live else "Dknott Photography",
        quote=True)
    url = _html.escape(_gallery_share_url(gallery), quote=True)
    image = _html.escape(cover_url, quote=True)
    desc = ("Your private photo gallery from Dknott Photography. "
            "Open it with the PIN from your photographer." if live else
            "This private gallery is currently offline. "
            "Please contact your photographer.")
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
    data = _json_body()
    if parse_product(data) is None:
        return _product_error()
    # Invite-only studio: public signup is closed. Existing accounts
    # and login are unaffected; the owner creates accounts via
    # POST /api/admin/users (or /api/admin/events/users).
    return jsonify({
        "error": "Accounts are invite-only. Please contact "
                 "Dknott Photography for access.",
    }), 403


@app.post("/api/auth/login")
def login():
    data = _json_body()
    product = parse_product(data)
    if product is None:
        return _product_error()
    email = _str_value(data, "email", 254).lower()
    password = data.get("password") if isinstance(
        data.get("password"), str) else ""
    if not email or not password or len(password) > 200:
        # Over-long passwords are rejected before any hashing work.
        return jsonify({"error": "Invalid email or password."}), 401
    # Per-IP + global per-account budgets, reserved atomically
    # before verification, fail closed.
    locked, reservation = _reserve_attempt("login", f"{product}:{email}")
    if locked:
        return locked
    ensure_admin()
    user = store().get_user_by_email(email, product)
    if user is None:
        _check_hash(_DUMMY_PASSWORD_HASH, password)  # timing parity
        password_ok = False
    else:
        password_ok = user.check_password(password)
    if not password_ok or not user.is_active:
        # Disabled accounts get the same generic error (no oracle).
        locked = _attempt_failed(reservation)
        if locked:
            return locked
        return jsonify({"error": "Invalid email or password."}), 401
    _attempt_succeeded(reservation)
    return jsonify({
        "token": make_token(user), "user": user.to_dict(),
        "product": product, "scope": f"{product}:{user.role}",
    })


@app.post("/api/auth/change-password")
@login_required
def change_password():
    """Self password change; bumps token_version (revokes every
    other session) and returns a fresh token for this one."""
    data = _json_body()
    current = data.get("current_password")
    new = data.get("new_password")
    if not isinstance(current, str) or not isinstance(new, str) \
            or len(current) > 200:
        return jsonify({"error": "Send current_password and new_password."}), 400
    user = request.current_user
    # Current-password guesses are throttled like logins (a stolen
    # token must not become an offline-speed password oracle).
    locked, reservation = _reserve_attempt(
        "change-password", str(user.id))
    if locked:
        return locked
    if not user.check_password(current):
        locked = _attempt_failed(reservation)
        if locked:
            return locked
        return jsonify({"error": "Current password is incorrect."}), 401
    _attempt_succeeded(reservation)
    if len(new) < 12 or len(new) > 200:
        return jsonify(
            {"error": "New password must be at least 12 characters."}), 400
    if new == current:
        return jsonify(
            {"error": "New password must differ from the current one."}), 400
    user.set_password(new)
    user.token_version = int(getattr(user, "token_version", 0) or 0) + 1
    store().update_fields("users", user.id, {
        "password_hash": user.password_hash,
        "token_version": user.token_version})
    return jsonify({"ok": True, "token": make_token(user),
                    "user": user.to_dict()})


@app.post("/api/auth/logout-all")
@login_required
def logout_all():
    """Sign out everywhere: revoke all issued tokens for this account."""
    user = request.current_user
    user.token_version = int(getattr(user, "token_version", 0) or 0) + 1
    store().update_fields("users", user.id,
                          {"token_version": user.token_version})
    return jsonify({"ok": True})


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
    data = _json_body()
    if "default_contact_number" not in data or not isinstance(
            data.get("default_contact_number"), (str, type(None))):
        return jsonify({"error": "Nothing to update."}), 400
    raw, error = _normalize_contact(data.get("default_contact_number"))
    if error:
        return jsonify({"error": error}), 400
    request.current_user.default_contact_number = raw
    store().update_fields("users", request.current_user.id,
                          {"default_contact_number": raw})
    u = request.current_user.to_dict()
    u["product"] = request.current_product
    u["scope"] = request.current_scope
    u["is_owner"] = is_owner(request.current_user, request.current_product)
    return jsonify({"user": u})


# ------------------------------------------------- branding / logo settings
@app.get("/api/branding")
def branding_public():
    """Site logo of the main (seeded) Moments admin, for header/auth/
    guest pages before any gallery context exists. Empty = default."""
    ensure_admin()
    owner = store().get_user_by_email(
        (app.config.get("ADMIN_EMAIL") or "").strip().lower(), "moments")
    return jsonify({"site_logo_url": _logo_url(owner, "site") if owner else ""})


@app.get("/api/branding/<user_id>/<kind>.png")
def branding_logo(user_id, kind):
    if kind not in LOGO_KIND_FIELDS or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", user_id or ""):
        return jsonify({"error": "Logo not found"}), 404
    user = store().get_user(user_id)
    if not user or user_product(user) != "moments":
        return jsonify({"error": "Logo not found"}), 404
    key = getattr(user, LOGO_KIND_FIELDS[kind], "") or ""
    # Only ever serve this account's own branding key.
    if not key.startswith(f"branding/{user.id}/"):
        return jsonify({"error": "Logo not found"}), 404
    data = gallery_s3.get_object_bytes(key)
    if not data:
        return jsonify({"error": "Logo not found"}), 404
    return data, 200, {"Content-Type": "image/png",
                       "Content-Length": str(len(data)),
                       "Cache-Control": "public, max-age=3600",
                       "Content-Disposition": "inline"}


@app.get("/api/admin/logo-settings")
@admin_required("moments")
def logo_settings():
    return jsonify({"settings": _logo_settings_payload(request.current_user)})


@app.post("/api/admin/logo-settings/<kind>")
@admin_required("moments")
def upload_logo(kind):
    if kind not in LOGO_KIND_FIELDS:
        return jsonify({"error": "Unknown logo type."}), 400
    limited = _rate_limit_hit_or_429(
        "logo-upload", request.current_user.id, 20, 3600)
    if limited:
        return limited
    f = request.files.get("file")
    if f is None or not f.filename:
        return jsonify({"error": "Choose a logo image first."}), 400
    data = f.read(gallery_s3.MAX_LOGO_BYTES + 1)
    try:
        png = gallery_s3.normalize_logo_png(data, f.filename)
    except GalleryStorageError as exc:
        return jsonify({"error": str(exc)}), 400
    user = request.current_user
    field = LOGO_KIND_FIELDS[kind]
    old_key = getattr(user, field, "") or ""
    version = int(getattr(user, "logo_version", 0) or 0) + 1
    try:
        key = gallery_s3.put_branding_logo(user.id, kind, png, version)
    except Exception:
        return jsonify({"error": "Logo upload failed. Please try again."}), 502
    setattr(user, field, key)
    user.logo_version = version
    store().update_fields("users", user.id,
                          {field: key, "logo_version": version})
    if old_key and old_key != key:
        gallery_s3.delete_branding_logo(old_key)
    return jsonify({"settings": _logo_settings_payload(user)})


@app.delete("/api/admin/logo-settings/<kind>")
@admin_required("moments")
def reset_logo(kind):
    if kind not in LOGO_KIND_FIELDS:
        return jsonify({"error": "Unknown logo type."}), 400
    user = request.current_user
    field = LOGO_KIND_FIELDS[kind]
    old_key = getattr(user, field, "") or ""
    version = int(getattr(user, "logo_version", 0) or 0) + 1
    setattr(user, field, "")
    user.logo_version = version
    store().update_fields("users", user.id,
                          {field: "", "logo_version": version})
    if old_key:
        gallery_s3.delete_branding_logo(old_key)
    return jsonify({"settings": _logo_settings_payload(user)})


@app.patch("/api/admin/logo-settings")
@admin_required("moments")
def update_logo_defaults():
    data = _json_body()
    user = request.current_user
    fields = {}
    if "wm_default_size" in data:
        try:
            size = float(data["wm_default_size"])
        except (TypeError, ValueError):
            return jsonify({"error": "Logo size must be 5 to 25."}), 400
        if isinstance(data["wm_default_size"], bool) or not 5 <= size <= 25:
            return jsonify({"error": "Logo size must be 5 to 25."}), 400
        fields["wm_default_size"] = size
    if "wm_default_position" in data:
        if data["wm_default_position"] not in ("left", "right"):
            return jsonify({"error": "Logo position must be left or right."}), 400
        fields["wm_default_position"] = data["wm_default_position"]
    if not fields:
        return jsonify({"error": "Nothing to update."}), 400
    for k, v in fields.items():
        setattr(user, k, v)
    store().update_fields("users", user.id, fields)
    return jsonify({"settings": _logo_settings_payload(user)})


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
    out = [gallery_payload(g, "owner",
                           media=[] if getattr(g, "status", "active") == "deleting" else None)
           for g in own]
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
    data = _json_body()
    name = _str_value(data, "name", 120)
    if not name:
        return jsonify({"error": "Please enter the couple's name."}), 400
    gallery_date, error = _parse_date_field(
        data.get("gallery_date"), "gallery_date", default_today=True)
    if error:
        return jsonify({"error": error}), 400
    if len(store().list_galleries_by_admin(
            request.current_user.id)) >= MAX_GALLERIES_PER_ADMIN:
        return jsonify({"error": "Gallery limit reached for this "
                                 "account. Delete an old gallery first."}), 429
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
    """Async fast delete: tombstone + 202 in milliseconds, purge in
    DerivativeFunction. Idempotent: repeat DELETE while deleting
    re-queues; DELETE after purge finished is already-deleted."""
    gallery = store().get_gallery(str(gallery_id))
    if gallery is None:
        return jsonify({"ok": True, "deleted": True,
                        "already_deleted": True}), 200
    if gallery.admin_id != request.current_user.id:
        return jsonify({"error": "Only the gallery owner can delete it."}), 403
    if _str_value(_json_body(), "confirm", 120) != gallery.name:
        return jsonify({"error": "Type the gallery name exactly to delete it."}), 400
    items = _gallery_media(gallery)
    first = getattr(gallery, "status", "active") != "deleting"
    total = max(int(getattr(gallery, "delete_total", 0) or 0), len(items))
    gallery.status = "deleting"
    gallery.is_online = False
    if first:
        gallery.pin_version = int(
            getattr(gallery, "pin_version", 0) or 0) + 1
        gallery.delete_requested_at = _now_iso()
    gallery.delete_total = total
    gallery.delete_done = max(0, total - len(items))
    _save_fields("galleries", gallery, "status", "is_online",
                 "pin_version", "delete_requested_at",
                 "delete_total", "delete_done")
    queued, inline = _queue_purge("gallery", gallery.id)
    progress = _delete_progress(total, 0 if inline and inline.get("deleted")
                                else len(items))
    return jsonify({"ok": True, "deleting": True, "queued": queued,
                    "deleted": bool(inline and inline.get("deleted")),
                    "gallery_id": gallery.id, **progress}), 202


@app.get("/api/admin/galleries/<gallery_id>/delete-status")
@admin_required("moments")
def gallery_delete_status(gallery_id):
    """Progress for the admin banner; 404-gone means purge done."""
    gallery = _accessible_gallery_or_none(gallery_id)
    if gallery is None:
        return jsonify({"ok": True, "deleted": True,
                        "remaining": 0, "percent": 100})
    entries = [e for e in _json_list(
        getattr(gallery, "deleting_folders_json", "[]"))
        if isinstance(e, dict) and e.get("folder")]
    if getattr(gallery, "status", "active") != "deleting" and not entries:
        return jsonify({"ok": True, "deleting": False,
                        "deleted": False, "folders": []})
    items = _gallery_media(gallery)
    if getattr(gallery, "status", "active") == "deleting":
        progress = _delete_progress(
            getattr(gallery, "delete_total", 0) or len(items), len(items))
        return jsonify({"ok": True, "deleting": True,
                        "deleted": False, **progress})
    folders = []
    for entry in entries:
        remaining = len([m for m in items if m.status == "deleting"
                         and (_effective_folder(m.folder, m.media_type)
                              or "General") == entry["folder"]])
        folders.append({"folder": entry["folder"],
                        **_delete_progress(entry.get("total"), remaining)})
    return jsonify({"ok": True, "deleting": bool(folders),
                    "deleted": False, "folders": folders})


@app.post("/api/admin/galleries/<gallery_id>/unlock-reset")
@admin_required("moments")
def reset_gallery_lockout(gallery_id):
    """Owner manual unlock after a global wrong-PIN lockout (DoS):
    clears the global budget so valid guests can enter again."""
    gallery = store().get_gallery(str(gallery_id))
    if gallery is None or gallery.admin_id != request.current_user.id:
        return jsonify({"error": "Only the gallery owner can reset "
                                 "the PIN lockout."}), 403
    _clear_global_lockout("gallery-pin", gallery.slug)
    return jsonify({"ok": True})


@app.put("/api/admin/galleries/<gallery_id>/passcode")
@admin_required("moments")
def set_gallery_passcode(gallery_id):
    # Owner-only: edit collaborators must not rotate PINs (that would
    # lock the owner/clients out and revoke guest tokens).
    gallery = store().get_gallery(str(gallery_id))
    if gallery is None or gallery.admin_id != request.current_user.id:
        return jsonify({"error": "Only the gallery owner can change PINs."}), 403
    data = _json_body()
    # Client PIN (legacy field name passcode). Absent = unchanged,
    # empty string = clear.
    if "passcode" in data:
        if not isinstance(data.get("passcode"), (str, type(None))):
            return jsonify({"error": "The PIN must be exactly 4 digits."}), 400
        passcode = (data.get("passcode") or "").strip()
        if not passcode:
            gallery.clear_passcode()
        elif not re.fullmatch(r"\d{4}", passcode):
            return jsonify({"error": "The PIN must be exactly 4 digits."}), 400
        elif gallery.check_guest_pin(passcode) or passcode == \
                decrypt_pin_display(getattr(gallery, "guest_pin_display", None)):
            # Both directions: guest PIN must never equal client PIN
            # (hash check covers an undecryptable display value).
            return jsonify({"error": "Client PIN must differ from guest PIN."}), 400
        else:
            gallery.set_passcode(passcode)
    if "guest_pin_enabled" in data and _bool_value(
            data, "guest_pin_enabled") is False:
        gallery.clear_guest_pin()
    elif "guest_passcode" in data:
        if not isinstance(data.get("guest_passcode"), (str, type(None))):
            return jsonify({"error": "The guest PIN must be exactly 4 digits."}), 400
        guest = (data.get("guest_passcode") or "").strip()
        if not guest:
            gallery.clear_guest_pin()
        elif not re.fullmatch(r"\d{4}", guest):
            return jsonify({"error": "The guest PIN must be exactly 4 digits."}), 400
        elif gallery.check_passcode(guest) or guest == decrypt_pin_display(
                getattr(gallery, "pin_display", None)):
            return jsonify({"error": "Guest PIN must differ from client PIN."}), 400
        else:
            gallery.set_guest_pin(guest)
    elif data.get("guest_pin_enabled") and not gallery.has_guest_pin:
        return jsonify({"error": "Set a 4-digit guest PIN when turning it on."}), 400
    _save_fields("galleries", gallery, "passcode_hash", "pin_display",
                 "guest_pin_hash", "guest_pin_display",
                 "guest_pin_enabled", "pin_version")
    return jsonify({"has_passcode": gallery.has_passcode,
                    "pin_display": _owner_pin_display(
                        gallery, "pin_display", "galleries"),
                    "guest_pin_enabled": gallery.guest_pin_enabled,
                    "has_guest_pin": gallery.has_guest_pin,
                    "guest_pin_display": _owner_pin_display(
                        gallery, "guest_pin_display", "galleries"),
                    "gallery_url": _gallery_url(gallery),
                    "gallery": gallery_payload(gallery, _gallery_access(gallery))})


@app.put("/api/admin/galleries/<gallery_id>/cover")
@admin_required("moments")
def set_gallery_cover(gallery_id):
    gallery = _own_gallery_or_none(gallery_id)
    if gallery is None:
        return jsonify({"error": "Not your gallery."}), 403
    data = _json_body()
    media_id = data.get("media_id")
    if media_id is not None and not isinstance(media_id, (str, int)):
        return jsonify({"error": "That photo is not in this gallery."}), 400
    if media_id is None:
        gallery.cover_media_id = None
        gallery.cover_crop_json = "{}"
        _save_fields("galleries", gallery, "cover_media_id",
                     "cover_crop_json")
        return jsonify({"cover_media_id": None, "cover_crop": None,
                        "cover_url": _gallery_cover_url(gallery)})
    item = store().get_media(str(media_id))
    if item is None or item.gallery_id != gallery.id:
        return jsonify({"error": "That photo is not in this gallery."}), 400
    if item.media_type != "photo":
        return jsonify({"error": "Display picture must be a photo."}), 400
    if "crop" in data:
        crop = _parse_cover_crop(data.get("crop"))
        if data.get("crop") is not None and crop is None:
            return jsonify({"error": "Invalid crop. Mode square/full, zoom 1-3, pan -1 to 1."}), 400
        gallery.cover_crop_json = json.dumps(crop) if crop else "{}"
    elif gallery.cover_media_id != item.id:
        gallery.cover_crop_json = "{}"  # new DP starts centred
    gallery.cover_media_id = item.id
    _save_fields("galleries", gallery, "cover_media_id",
                 "cover_crop_json")
    return jsonify({"cover_media_id": item.id,
                    "cover_crop": _gallery_cover_crop(gallery),
                    "cover_version": (
                        f"{item.id}-{gallery.cover_crop_json}"),
                    "cover_url": _gallery_cover_url(gallery)})


@app.put("/api/admin/galleries/<gallery_id>/rename")
@admin_required("moments")
def rename_gallery(gallery_id):
    gallery = _own_gallery_or_none(gallery_id)
    if gallery is None:
        return jsonify({"error": "Not your gallery."}), 403
    data = _json_body()
    name = _str_value(data, "name", 121)
    if not name:
        return jsonify({"error": "Please enter the couple's name."}), 400
    if len(name) > 120:
        return jsonify({"error": "That name is too long."}), 400
    gallery.name = name
    _save_fields("galleries", gallery, "name")
    return jsonify({"gallery": gallery_payload(
        gallery, _gallery_access(gallery))})


@app.get("/api/admin/galleries/<gallery_id>/settings")
@admin_required("moments")
def get_gallery_settings(gallery_id):
    gallery = _accessible_gallery_or_none(gallery_id)
    if gallery is None:
        return jsonify({"error": "Not your gallery."}), 403
    access = _gallery_access(gallery)
    return jsonify({
        "gallery": gallery_payload(gallery, access),
        # Visitor PII: owner/edit only, never view collaborators.
        "visitors": gallery_visitors(gallery)
        if access in ("owner", "edit") else []})


@app.patch("/api/admin/galleries/<gallery_id>/settings")
@admin_required("moments")
def update_gallery_settings(gallery_id):
    gallery = _own_gallery_or_none(gallery_id)
    if gallery is None:
        return jsonify({"error": "Not your gallery."}), 403
    if getattr(gallery, "status", "active") == "deleting":
        return jsonify({"error": "This gallery is being deleted."}), 410
    data = _json_body()
    _before = {f: getattr(gallery, f, None) for f in (
        "name", "client_download", "guest_download", "is_online",
        "gallery_date", "expiry_date", "visitor_form_enabled",
        "cta_enabled", "cta_text", "cta_url", "theme",
        "contact_number", "collaborators_json")}
    if "name" in data:
        name = _str_value(data, "name", 121)
        if not name or len(name) > 120:
            return jsonify({"error": "Please enter a valid gallery name."}), 400
        gallery.name = name
    for field in ("client_download", "guest_download"):
        if field in data:
            if data[field] not in DOWNLOAD_MODES:
                return jsonify({"error": f"{field} must be originals, optimized or off."}), 400
            setattr(gallery, field, data[field])
    if "is_online" in data:
        if _bool_value(data, "is_online") is None:
            return jsonify({"error": "is_online must be true or false."}), 400
        gallery.is_online = data["is_online"]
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
        if _bool_value(data, "visitor_form_enabled") is None:
            return jsonify(
                {"error": "visitor_form_enabled must be true or false."}), 400
        gallery.visitor_form_enabled = data["visitor_form_enabled"]
    if "cta_enabled" in data:
        if _bool_value(data, "cta_enabled") is None:
            return jsonify({"error": "cta_enabled must be true or false."}), 400
        gallery.cta_enabled = data["cta_enabled"]
    if "cta_text" in data:
        gallery.cta_text = _str_value(data, "cta_text", 120)
    if "cta_url" in data:
        url = _str_value(data, "cta_url", 501)
        if url and not _valid_cta_url(url):
            return jsonify({"error": "CTA link must be a valid https:// URL."}), 400
        gallery.cta_url = url
    if "theme" in data:
        theme = _str_value(data, "theme", 60)
        if theme not in GALLERY_THEMES:
            return jsonify({"error": "Unknown gallery theme."}), 400
        gallery.theme = theme
    if "contact_number" in data:
        if not isinstance(data.get("contact_number"), (str, type(None))):
            return jsonify({"error": "Contact number must be digits."}), 400
        raw, error = _normalize_contact(data.get("contact_number"))
        if error:
            return jsonify({"error": error}), 400
        gallery.contact_number = raw
    if "collaborators" in data:
        if gallery.admin_id != request.current_user.id:
            return jsonify({"error": "Only the owner can manage collaborators."}), 403
        if not isinstance(data.get("collaborators"), list) or \
                len(data["collaborators"]) > 20:
            return jsonify({"error": "collaborators must be a list (max 20)."}), 400
        collabs = []
        for entry in data["collaborators"]:
            if not isinstance(entry, dict):
                continue
            email = _str_value(entry, "email", 254).lower()
            role = entry.get("role") if entry.get("role") in ("view", "edit") else "view"
            if not email or email == (request.current_user.email or "").lower():
                continue
            user = store().get_user_by_email(email, "moments")
            if user is None or user.role != "admin" or not user.is_active:
                return jsonify({"error": f"{email} is not an existing Dknott admin account."}), 400
            collabs.append({"user_id": user.id, "email": email, "role": role})
        gallery.collaborators_json = json.dumps(collabs[:20])
    # Persist only what this request changed (field-level).
    _changed = [f for f, old in _before.items()
                if getattr(gallery, f, None) != old]
    if _changed:
        _save_fields("galleries", gallery, *_changed)
    return jsonify({"gallery": gallery_payload(gallery, _gallery_access(gallery))})


@app.post("/api/admin/galleries/<gallery_id>/folders")
@admin_required("moments")
def create_gallery_folder(gallery_id):
    gallery = _own_gallery_or_none(gallery_id)
    if gallery is None:
        return jsonify({"error": "Not your gallery."}), 403
    data = _json_body()
    name = (_str_value(data, "name", 80)
            or _str_value(data, "folder", 80))
    if not name or name.lower() in ("all", "all photos", "custom…"):
        return jsonify({"error": "Enter a folder name."}), 400
    if name.lower() == "general":
        return jsonify({"ok": True, "folder": "General",
                        "folders": gallery_folders(gallery),
                        "gallery": gallery_payload(gallery, _gallery_access(gallery))})
    if _remember_gallery_folder(gallery, name):
        _save_fields("galleries", gallery, "folders_json")
    return jsonify({"ok": True, "folder": name,
                    "folders": gallery_folders(gallery),
                    "gallery": gallery_payload(gallery, _gallery_access(gallery))}), 201


@app.delete("/api/admin/galleries/<gallery_id>/folder")
@admin_required("moments")
def delete_gallery_folder(gallery_id):
    """Async fast folder delete: media rows tombstoned
    (status=deleting, hidden instantly), 202 returned, purge in
    DerivativeFunction. Idempotent repeat re-queues."""
    gallery = _own_gallery_or_none(gallery_id)
    if gallery is None:
        return jsonify({"error": "Not your gallery."}), 403
    data = _json_body()
    folder = _str_value(data, "folder", 80)
    if not folder or _str_value(data, "confirm", 80) != folder:
        return jsonify({"error": "Type the folder name exactly to delete it."}), 400
    items = [m for m in _gallery_media(gallery)
             if (_effective_folder(m.folder, m.media_type) or "General") == folder]
    entries = [e for e in _json_list(
        getattr(gallery, "deleting_folders_json", "[]"))
        if isinstance(e, dict) and e.get("folder")]
    previous = next((e for e in entries if e["folder"] == folder), None)
    total = max(int((previous or {}).get("total") or 0), len(items))
    entries = [e for e in entries if e["folder"] != folder]
    if items:
        entries.append({"folder": folder, "total": total,
                        "requested_at": (previous or {}).get(
                            "requested_at") or _now_iso()})
    gallery.deleting_folders_json = json.dumps(entries)
    gallery.folders_json = json.dumps(
        [f for f in gallery_stored_folders(gallery)
         if f.lower() != folder.lower()])
    gallery.album_meta_json = json.dumps(
        {k: v for k, v in gallery_album_meta(gallery).items()
         if k.lower() != folder.lower()})
    if gallery.cover_media_id in {m.id for m in items}:
        gallery.cover_media_id = None
    _save_fields("galleries", gallery, "deleting_folders_json",
                 "folders_json", "album_meta_json", "cover_media_id")
    # Parallel tombstone writes: 1,000 sequential UpdateItems would
    # itself blow the API cap this redesign removes.
    store().bulk_update_fields(
        "media", [m.id for m in items if m.status != "deleting"],
        {"status": "deleting"})
    queued, inline = (False, {"deleted": True}) if not items else \
        _queue_purge("folder", gallery.id, folder)
    remaining = 0 if inline and inline.get("deleted") else len(items)
    return jsonify({"ok": True, "deleting": True, "queued": queued,
                    "deleted": len(items), "folder": folder,
                    "folders": gallery_folders(
                        gallery,
                        [m for m in _gallery_media(gallery)
                         if m.status != "deleting"]),
                    **_delete_progress(total, remaining)}), 202


@app.patch("/api/admin/galleries/<gallery_id>/folder/rename")
@admin_required("moments")
def rename_gallery_folder(gallery_id):
    gallery = _own_gallery_or_none(gallery_id)
    if gallery is None:
        return jsonify({"error": "Not your gallery."}), 403
    data = _json_body()
    folder_in = _str_value(data, "folder", 80)
    new_name = _str_value(data, "new_name", 80)
    media = [m for m in _gallery_media(gallery) if m.status != "deleting"]
    folder = _canonical_folder(gallery, folder_in, media)
    if folder is None:
        return jsonify({"error": "Album not found."}), 404
    if folder.lower() == "general":
        return jsonify({"error": "General can't be renamed."}), 400
    if not new_name or new_name.lower() in ("all", "all photos", "general", "custom…"):
        return jsonify({"error": "Enter a different album name."}), 400
    existing = _canonical_folder(gallery, new_name, media)
    if existing is not None and existing.lower() != folder.lower():
        return jsonify({"error": "An album with that name already exists."}), 409
    if new_name == folder:
        return jsonify({"ok": True, "folder": folder,
                        "gallery": gallery_payload(gallery, _gallery_access(gallery), media=media)})
    ids = [m.id for m in media
           if (_effective_folder(m.folder, m.media_type) or "General") == folder]
    if ids:
        store().bulk_update_fields("media", ids, {"folder": new_name})
        for m in media:
            if m.id in set(ids):
                m.folder = new_name
    stored = [new_name if f.lower() == folder.lower() else f
              for f in gallery_stored_folders(gallery)]
    if new_name.lower() not in {f.lower() for f in stored}:
        stored.append(new_name)
    gallery.folders_json = json.dumps(stored[:100])
    meta = gallery_album_meta(gallery)
    moved = None
    for key in list(meta):
        if key.lower() == folder.lower():
            moved = meta.pop(key)
    if moved is not None:
        meta[new_name] = moved
    gallery.album_meta_json = json.dumps(meta)
    _save_fields("galleries", gallery, "folders_json", "album_meta_json")
    return jsonify({"ok": True, "folder": new_name,
                    "gallery": gallery_payload(gallery, _gallery_access(gallery), media=media)})


@app.post("/api/admin/galleries/<gallery_id>/folder/lock")
@admin_required("moments")
def set_gallery_folder_lock(gallery_id):
    gallery = _own_gallery_or_none(gallery_id)
    if gallery is None:
        return jsonify({"error": "Not your gallery."}), 403
    data = _json_body()
    if not isinstance(data.get("locked"), bool):
        return jsonify({"error": "Send locked as true or false."}), 400
    media = [m for m in _gallery_media(gallery) if m.status != "deleting"]
    folder = _canonical_folder(gallery, _str_value(data, "folder", 80), media)
    if folder is None:
        return jsonify({"error": "Album not found."}), 404
    meta = gallery_album_meta(gallery)
    entry = dict(meta.get(folder) or {"locked": False, "cover_media_id": None})
    entry["locked"] = data["locked"]
    meta[folder] = entry
    _save_album_meta(gallery, meta)
    return jsonify({"ok": True, "folder": folder, "locked": data["locked"],
                    "gallery": gallery_payload(gallery, _gallery_access(gallery), media=media)})


@app.put("/api/admin/galleries/<gallery_id>/folder/cover")
@admin_required("moments")
def set_gallery_folder_cover(gallery_id):
    gallery = _own_gallery_or_none(gallery_id)
    if gallery is None:
        return jsonify({"error": "Not your gallery."}), 403
    data = _json_body()
    media = [m for m in _gallery_media(gallery) if m.status != "deleting"]
    folder = _canonical_folder(gallery, _str_value(data, "folder", 80), media)
    if folder is None:
        return jsonify({"error": "Album not found."}), 404
    media_id = data.get("media_id")
    if media_id is not None:
        media_id = str(media_id).strip()
        item = next((m for m in media if m.id == media_id), None)
        if item is None:
            return jsonify({"error": "Photo not found in this gallery."}), 404
        if (_effective_folder(item.folder, item.media_type) or "General") != folder:
            return jsonify({"error": "That photo is not in this album."}), 400
        if (item.media_type or "photo") != "photo" or item.status != "ready" or _is_quarantined(item):
            return jsonify({"error": "Choose a ready photo for the album cover."}), 400
    meta = gallery_album_meta(gallery)
    entry = dict(meta.get(folder) or {"locked": False, "cover_media_id": None})
    entry["cover_media_id"] = media_id or None
    meta[folder] = entry
    _save_album_meta(gallery, meta)
    return jsonify({"ok": True, "folder": folder,
                    "cover_media_id": entry["cover_media_id"],
                    "gallery": gallery_payload(gallery, _gallery_access(gallery), media=media)})


@app.get("/api/admin/galleries/<gallery_id>/folder/download")
@admin_required("moments")
def gallery_folder_download(gallery_id):
    gallery = _own_gallery_or_none(gallery_id)
    if gallery is None:
        return jsonify({"error": "Not your gallery."}), 403
    media = [m for m in _gallery_media(gallery) if m.status != "deleting"]
    folder = _canonical_folder(gallery, request.args.get("folder") or "", media)
    if folder is None:
        return jsonify({"error": "Album not found."}), 404
    files = []
    for item in media:
        if (_effective_folder(item.folder, item.media_type) or "General") != folder:
            continue
        if not _is_deliverable_media(item):
            continue
        payload = gallery_media_payload(item, admin=True, gallery=gallery)
        url = payload.get("download_url") or payload.get("clean_url") or payload.get("url")
        if url:
            files.append({"id": item.id, "filename": item.filename,
                          "download_url": url})
    return jsonify({"ok": True, "folder": folder, "files": files})



def _tombstone_media(kind, item):
    """Claim a row for deletion before touching storage.

    Derivative workers update with expected=<status they started
    from>, so once status=deleting they can neither mark the row
    ready/failed nor add a re-upload notice. Returns
    (item_or_none, original_status, claimed)."""
    getter = (store().get_media if kind == "media"
              else store().get_event_media)
    for _ in range(5):
        current = getter(item.id)
        if current is None:
            return None, None, True
        if current.status == "deleting":
            return current, "deleting", True
        original = current.status or "processing"
        if store().update_fields(
                kind, current.id, {"status": "deleting"},
                expected={"status": original}):
            current.status = "deleting"
            return current, original, True
    return getter(item.id), None, False


def _restore_tombstoned_media(kind, item, original):
    if item is not None and original and original != "deleting":
        store().update_fields(
            kind, item.id, {"status": original},
            expected={"status": "deleting"})


def _cleanup_reupload_after_delete(gallery, deleted):
    """Drop the legacy notice entry only when no remaining row with
    the same filename+folder still needs re-upload."""
    remaining = [m for m in _gallery_media(gallery)
                 if m.status != "deleting"]
    key = (deleted.filename or "photo", deleted.folder or "")
    if any((m.filename or "photo", m.folder or "") == key
           for m in remaining):
        return remaining
    entries = [e for e in _reupload_entries(gallery)
               if (e["filename"], e["folder"]) != key]
    dismissed = [e for e in _dismissed_reupload_entries(gallery)
                 if (e["filename"], e["folder"]) != key]
    gallery.reupload_json = json.dumps(entries[-500:])
    gallery.reupload_dismissed_json = json.dumps(dismissed[-500:])
    try:
        _save_fields("galleries", gallery, "reupload_json",
                     "reupload_dismissed_json")
    except Exception as exc:
        log_exception("reupload_notice_failed", exc,
                      gallery_id=gallery.id)
    return remaining


def _delete_gallery_media_record(gallery, item) -> bool:
    """Explicit photographer delete, any status.

    Tombstone first (derivative race), then storage, then row.
    On storage failure the original status is restored so the
    photo remains visible/retryable instead of vanishing."""
    claimed, original, ok = _tombstone_media("media", item)
    if claimed is None:
        return True
    if not ok:
        return False
    if not _delete_gallery_media_files(claimed):
        _restore_tombstoned_media("media", claimed, original)
        return False
    if gallery.cover_media_id == claimed.id:
        gallery.cover_media_id = None
        _save_fields("galleries", gallery, "cover_media_id")
    store().delete_media(claimed.id)
    _cleanup_reupload_after_delete(gallery, claimed)
    return True


@app.post("/api/admin/galleries/<gallery_id>/media/bulk")
@admin_required("moments")
def bulk_gallery_media(gallery_id):
    gallery = _own_gallery_or_none(gallery_id)
    if gallery is None:
        return jsonify({"error": "Not your gallery."}), 403
    data = _json_body()
    action = data.get("action")
    ids = _id_list(data, cap=1000)
    if action not in ("delete", "move") or not ids:
        return jsonify({"error": "Send action delete|move and media_ids."}), 400
    folder = _str_value(data, "folder", 80)
    if action == "move" and not folder:
        return jsonify({"error": "Choose a folder to move to."}), 400
    limited = _rate_limit_hit_or_429(
        "gallery-bulk", request.current_user.id, 120, 3600)
    if limited:
        return limited
    done = failed = 0
    deleted_ids = []
    for media_id in ids:
        item = store().get_media(str(media_id))
        if item is None or item.gallery_id != gallery.id:
            continue
        if action == "delete":
            if not _delete_gallery_media_record(gallery, item):
                failed += 1
                continue
            deleted_ids.append(item.id)
        else:
            if item.status == "deleting":
                continue
            item.folder = _effective_folder(folder, item.media_type)
            _remember_gallery_folder(gallery, item.folder)
            _save_fields("media", item, "folder")
        done += 1
    _save_fields("galleries", gallery, "folders_json", "cover_media_id")
    remaining = [m for m in _gallery_media(gallery)
                 if m.status != "deleting"]
    payload = {"ok": not failed, "done": done, "failed": failed,
               "deleted_ids": deleted_ids,
               "reupload_files": _failed_reupload_entries(
                   gallery, remaining),
               **_gallery_count_fields(gallery, remaining)}
    if failed:
        payload["error"] = ("Some files could not be deleted "
                            "from storage yet; please retry.")
        return jsonify(payload), 502
    return jsonify(payload)


@app.put("/api/admin/galleries/<gallery_id>/media/order")
@admin_required("moments")
def reorder_gallery_media(gallery_id):
    gallery = _own_gallery_or_none(gallery_id)
    if gallery is None:
        return jsonify({"error": "Not your gallery."}), 403
    limited = _rate_limit_hit_or_429(
        "gallery-reorder", request.current_user.id, 120, 3600)
    if limited:
        return limited
    data = _json_body()
    ids = _id_list(data, cap=2000)
    if not ids:
        return jsonify({"error": "Send media_ids in the new order."}), 400
    all_items = _gallery_media(gallery)
    by_id = {m.id: m for m in all_items}
    submitted = [by_id[i] for i in ids if i in by_id]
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
        _save_fields("media", item, "sort_order")
        done += 1
    ordered_items = [m for m in _gallery_media(gallery)
                     if m.status != "deleting"]
    page, pagination = _paginate(ordered_items)
    return jsonify({"ok": True, "ordered": done,
                    "media": [gallery_media_payload(p, admin=True)
                              for p in page],
                    "pagination": pagination,
                    "counts": _media_counts(ordered_items)})


# ------------------------------------------------- admin: direct-to-S3 upload
MAX_PRESIGN_FILES = 1000
# Photos decoded in Lambda: 100 MB cap. Videos: 2 GB. (gallery_s3
# owns the values; MAX_UPLOAD_MB legacy env no longer widens photos.)
MAX_PHOTO_MB = gallery_s3.MAX_PHOTO_MB
MAX_VIDEO_MB = gallery_s3.MAX_VIDEO_MB
MAX_MEDIA_PER_GALLERY = int(os.environ.get("MAX_MEDIA_PER_GALLERY", "10000"))
MAX_MEDIA_PER_EVENT = int(os.environ.get("MAX_MEDIA_PER_EVENT", "10000"))
MAX_GALLERY_BYTES = int(os.environ.get(
    "MAX_GALLERY_BYTES", str(200 * 1024 ** 3)))
MAX_EVENT_BYTES = int(os.environ.get(
    "MAX_EVENT_BYTES", str(100 * 1024 ** 3)))
# Presign budget counted in FILES, not calls (120 calls x 1000 files
# was 120k records/hr). 10k files/hr is far above a wedding upload.
PRESIGN_FILE_LIMIT = int(os.environ.get("PRESIGN_FILES_PER_HOUR", "10000"))


def _presign_throttled(file_count=1):
    return _rate_limit_hit_or_429(
        "presign-files", request.current_user.id, PRESIGN_FILE_LIMIT,
        3600, delta=max(1, int(file_count)))


def _quota_error(existing, new_count, new_bytes, max_count, max_bytes):
    if len(existing) + new_count > max_count:
        return f"Media limit reached (max {max_count} files)."
    used = sum(int(getattr(m, "size_bytes", 0) or 0) for m in existing)
    if used + new_bytes > max_bytes:
        return "Storage quota reached for this gallery/event."
    return None


STALE_CLEANUP_LIMIT = 5


def _cleanup_stale_processing(items, delete_record,
                              limit=STALE_CLEANUP_LIMIT):
    """Bounded stale-presign cleanup (M-02).

    Only a few oldest >24h processing rows are HEAD-checked per
    presign, so cleanup cannot push the request toward the 29s
    API Gateway limit. Remaining stale rows are handled by later
    presigns. A landed original is always kept; only a
    definitively-missing object cleans the row. Returns deleted
    ids so callers can adjust quota/existing immediately."""
    cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
    stale = []
    for item in items:
        if item.status != "processing":
            continue
        try:
            created = datetime.fromisoformat(str(item.created_at))
            if created.tzinfo is None:
                created = created.replace(tzinfo=timezone.utc)
        except (TypeError, ValueError):
            continue
        if created < cutoff:
            stale.append((created, item))
    stale.sort(key=lambda pair: pair[0])
    deleted = []
    for _created, item in stale[:max(0, int(limit))]:
        try:
            exists = bool(item.s3_key
                          and gallery_s3.object_exists(item.s3_key))
        except Exception:
            continue
        if not exists:
            delete_record(item.id)
            deleted.append(item.id)
    return deleted


def _declared_size(entry):
    size = entry.get("size")
    if isinstance(size, bool) or not isinstance(size, (int, float)):
        return 0
    return int(size)


def _client_index(entry, fallback):
    """Exact presign-to-file index (H-03).

    Missing index keeps old clients working via request order;
    a supplied index must be a bounded non-negative integer."""
    value = entry.get("client_index", fallback)
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    if value < 0 or value > 100000:
        return None
    return value


def _upload_payload(item, filename, content_type, client_index=None):
    url = gallery_s3.presigned_put_url(
        item.s3_key, content_type,
        content_length=int(getattr(item, "size_bytes", 0) or 0))
    if not url:
        return None
    payload = {
        "media_id": item.id,
        "filename": filename,
        "upload_url": url,
        "key": item.s3_key,
        # If-None-Match makes the presigned PUT single-use.
        "headers": {"Content-Type": content_type,
                    "If-None-Match": "*"},
        "expires_in": 3600,
    }
    if client_index is not None:
        payload["client_index"] = client_index
    return payload


def _refresh_upload_error(item, media_type):
    """Validate a same-record presigned URL refresh (M-11)."""
    if item is None:
        return "Media not found.", 404
    if _is_quarantined(item):
        return "This file was rejected and quarantined.", 409
    if (getattr(item, "status", "") or "") != "processing":
        return "This upload has already landed.", 409
    filename = secure_filename(getattr(item, "filename", "") or "")
    if media_type == "photo":
        ext = filename.rsplit(".", 1)[-1].lower() \
            if "." in filename else ""
        # Events callers pass photo too; their presign already
        # restricted to JPEG/PNG, and content_type_for is the
        # final allowlist. Gallery photos/videos use media_type.
        if getattr(item, "event_id", None) and \
                ext not in events_service.EVENT_IMAGE_EXTS:
            return "Unsupported file type.", 400
    actual_type = _media_type_for(filename)
    if actual_type != media_type:
        return "Unsupported file type.", 400
    size = int(getattr(item, "size_bytes", 0) or 0)
    cap_mb = MAX_VIDEO_MB if media_type == "video" else MAX_PHOTO_MB
    if size <= 0 or size > cap_mb * 1024 * 1024:
        return f"File size missing or over {cap_mb} MB.", 400
    if not getattr(item, "s3_key", None):
        return "Upload storage key is missing.", 409
    content_type = gallery_s3.content_type_for(filename)
    if content_type is None:
        return "Unsupported file type.", 400
    return (filename, content_type), None


def _validate_complete_items(items, media_type_for_item):
    """Parallel HEAD/magic/hash validation + tagging for /complete.

    Returns {media_id: (ok, why, actual_sha, actual_phash)}.
    Actual hashes are computed from stored bytes when the client
    supplied a hash, so a spoofed duplicate check cannot pass.
    DB status transitions stay sequential in the caller."""
    def check(item):
        media_type = media_type_for_item(item)
        ok, why = gallery_s3.validate_stored_object(
            item.s3_key, item.filename, media_type)
        actual_sha = actual_phash = ""
        if ok and gallery_s3.valid_sha256(
                getattr(item, "content_sha256", "")):
            actual_sha, actual_phash = gallery_s3.stored_object_hashes(
                item.s3_key, media_type)
            if not actual_sha:
                ok, why = False, "upload hash could not be verified yet."
            elif actual_sha != str(item.content_sha256).lower():
                ok, why = False, "file content hash does not match its type."
        if ok:
            gallery_s3.tag_original(item.s3_key)
        return item.id, (ok, why, actual_sha, actual_phash)

    if len(items) <= 1:
        return dict(check(item) for item in items)
    workers = min(8, len(items))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return dict(pool.map(check, items))


# ------------------------------------------------ duplicate report
DUPLICATE_SIMILAR_DISTANCE = 8
DUPLICATE_BACKFILL_LIMIT = 20
DUPLICATE_BACKFILL_BYTES = 300 * 1024 * 1024
DUPLICATE_PREVIEW_LIMIT = 20
DUPLICATE_PREVIEW_EXPIRY_SECONDS = 15 * 60
DUPLICATE_REPORT_GROUP_LIMIT = 20
DUPLICATE_REPORT_BACKFILL_LIMIT = 10
DUPLICATE_REPORT_BACKFILL_BYTES = 150 * 1024 * 1024


def _entry_hashes(entry):
    sha = str((entry or {}).get("content_sha256") or "").lower()
    phash = str((entry or {}).get("perceptual_hash") or "").lower()
    return (sha if gallery_s3.valid_sha256(sha) else "",
            phash if gallery_s3.valid_perceptual_hash(phash) else "")


def _duplicate_existing(items):
    return [m for m in items
            if getattr(m, "status", "") in ("processing", "uploaded", "ready")
            and not _is_quarantined(m)
            and getattr(m, "s3_key", None)]


def _duplicate_entries(files):
    entries = []
    seen = set()
    for position, entry in enumerate(files or []):
        if not isinstance(entry, dict):
            continue
        client_index = _client_index(entry, position)
        if client_index is None or client_index in seen:
            continue
        seen.add(client_index)
        sha, phash = _entry_hashes(entry)
        entries.append({
            "client_index": client_index,
            "filename": secure_filename(entry.get("filename") or "")
            or str(entry.get("filename") or "file")[:80],
            "size": _declared_size(entry),
            "content_sha256": sha,
            "perceptual_hash": phash,
            "width": _safe_int(entry.get("width")),
            "height": _safe_int(entry.get("height")),
            "allow_duplicates": bool(entry.get("allow_duplicates")),
        })
    return entries


def _backfill_legacy_hashes(kind, existing, entries):
    """Bounded legacy hash backfill for duplicate checks.

    Exact: same-size rows missing SHA (catches renamed Shareef-style
    duplicates). Similar: aspect-compatible photo rows missing dHash.
    Caps count + bytes and caches results; never scans a whole
    thousand-photo gallery synchronously."""
    candidates = {}
    total = 0
    sizes = {e["size"] for e in entries
             if e["content_sha256"] and e["size"] > 0}
    aspects = [(e["width"] / e["height"]) for e in entries
               if e["perceptual_hash"] and e["width"] > 0 and e["height"] > 0]
    rows = sorted(_duplicate_existing(existing),
                  key=lambda m: str(getattr(m, "created_at", "") or ""))
    for item in rows:
        if len(candidates) >= DUPLICATE_BACKFILL_LIMIT:
            break
        size = int(getattr(item, "size_bytes", 0) or 0)
        needs_sha = not gallery_s3.valid_sha256(
            getattr(item, "content_sha256", ""))
        needs_phash = (getattr(item, "media_type", "photo") == "photo"
                       and not gallery_s3.valid_perceptual_hash(
                           getattr(item, "perceptual_hash", "")))
        exact_candidate = needs_sha and size in sizes
        similar_candidate = False
        if needs_phash and aspects and 0 < size <= MAX_PHOTO_MB * 1024 * 1024:
            w = int(getattr(item, "width", 0) or 0)
            h = int(getattr(item, "height", 0) or 0)
            # Legacy width/height are preview dims; aspect is stable.
            similar_candidate = bool(
                w > 0 and h > 0 and any(
                    abs((w / h) - a) / a <= 0.02 for a in aspects))
        if not (exact_candidate or similar_candidate):
            continue
        if total + max(size, 0) > DUPLICATE_BACKFILL_BYTES and candidates:
            continue
        candidates[item.id] = (item, exact_candidate, similar_candidate)
        total += max(size, 0)
    if not candidates:
        return 0

    def fill(pair):
        item, _exact, similar = pair
        if similar or (getattr(item, "media_type", "photo") == "photo"
                       and int(getattr(item, "size_bytes", 0) or 0)
                       <= MAX_PHOTO_MB * 1024 * 1024):
            sha, phash = gallery_s3.stored_object_hashes(
                item.s3_key, getattr(item, "media_type", "photo") or "photo")
        else:
            sha, phash = gallery_s3.object_sha256(item.s3_key), ""
        if sha:
            item.content_sha256 = sha
        if phash:
            item.perceptual_hash = phash
        if sha or phash:
            try:
                _save_fields(kind, item, "content_sha256",
                             "perceptual_hash")
            except Exception as exc:
                log_exception("duplicate_hash_backfill_save_failed", exc,
                              media_id=item.id)
        return bool(sha or phash)

    with ThreadPoolExecutor(max_workers=min(4, len(candidates))) as pool:
        return sum(1 for ok in pool.map(fill, candidates.values()) if ok)


def _phash_segments(value):
    bits = int(value, 16)
    segments = []
    shift = 64
    for length in (8, 7, 7, 7, 7, 7, 7, 7, 7):
        shift -= length
        segments.append((len(segments),
                         (bits >> shift) & ((1 << length) - 1)))
    return segments


def _duplicate_matches(existing, entries):
    """Exact + similar matches for normalized upload entries.

    Exact uses hash maps. Similar uses 9-segment dHash indexing:
    distance <=8 guarantees one identical segment, avoiding an
    all-pairs scan in large galleries/batches."""
    rows = _duplicate_existing(existing)
    exact_existing = {}
    similar_index = {}
    for item in rows:
        sha = str(getattr(item, "content_sha256", "") or "").lower()
        if gallery_s3.valid_sha256(sha):
            exact_existing.setdefault(sha, item)
        phash = str(getattr(item, "perceptual_hash", "") or "").lower()
        if gallery_s3.valid_perceptual_hash(phash):
            for segment in _phash_segments(phash):
                similar_index.setdefault(segment, []).append(
                    ("existing", item, phash))
    matches = []
    batch_exact = {}
    for entry in entries:
        match = None
        sha = entry["content_sha256"]
        if sha and sha in exact_existing:
            item = exact_existing[sha]
            match = {"type": "exact", "source": "existing",
                     "existing_media_id": item.id,
                     "existing_filename": item.filename or "",
                     "existing_folder": getattr(item, "folder", "") or "",
                     "distance": 0}
        elif sha and sha in batch_exact:
            first = batch_exact[sha]
            match = {"type": "exact", "source": "batch",
                     "existing_media_id": None,
                     "existing_filename": first["filename"],
                     "existing_folder": "",
                     "existing_client_index": first["client_index"],
                     "distance": 0}
        elif entry["perceptual_hash"]:
            candidates = {}
            for segment in _phash_segments(entry["perceptual_hash"]):
                for source, ref, phash in similar_index.get(segment, []):
                    key = (source, getattr(ref, "id", None)
                           or ref.get("client_index"))
                    candidates[key] = (source, ref, phash)
            best = None
            for source, ref, phash in candidates.values():
                distance = gallery_s3.perceptual_distance(
                    entry["perceptual_hash"], phash)
                if distance is None or distance > DUPLICATE_SIMILAR_DISTANCE:
                    continue
                if best is None or distance < best[0]:
                    best = (distance, source, ref)
            if best:
                distance, source, ref = best
                if source == "existing":
                    match = {"type": "similar", "source": source,
                             "existing_media_id": ref.id,
                             "existing_filename": ref.filename or "",
                             "existing_folder":
                                 getattr(ref, "folder", "") or "",
                             "distance": distance}
                else:
                    match = {"type": "similar", "source": source,
                             "existing_media_id": None,
                             "existing_filename": ref["filename"],
                             "existing_folder": "",
                             "existing_client_index": ref["client_index"],
                             "distance": distance}
        if match:
            matches.append({
                "client_index": entry["client_index"],
                "filename": entry["filename"],
                **match,
            })
        # First occurrence becomes the canonical batch reference;
        # later exact/similar copies point back to it.
        if sha:
            batch_exact.setdefault(sha, entry)
        if entry["perceptual_hash"]:
            for segment in _phash_segments(entry["perceptual_hash"]):
                similar_index.setdefault(segment, []).append(
                    ("batch", entry, entry["perceptual_hash"]))
    return matches


def _duplicate_preview_url(kind, item):
    """Admin-only comparison preview for an existing duplicate.

    Prefer derivatives/posters over originals. Gallery photos still
    processing may use the same 15-minute clean-original fallback the
    admin grid already allows owner/edit users. Events never expose
    clean originals, so a not-ready event photo only gets a preview
    derivative if that object already exists. Quarantined media and
    videos without posters get no URL; the dialog shows a placeholder.
    """
    if item is None or _is_quarantined(item):
        return ""
    media_type = getattr(item, "media_type", "photo") or "photo"
    status = getattr(item, "status", "") or ""
    preview_key = getattr(item, "s3_preview_key", None)
    if media_type == "video":
        poster_status = getattr(item, "poster_status", "") or ""
        if poster_status == "none" or not preview_key:
            return ""
        if poster_status != "ready":
            try:
                if not gallery_s3.object_exists(preview_key):
                    return ""
            except Exception:
                return ""
        return gallery_s3.presigned_url(
            preview_key, expires=DUPLICATE_PREVIEW_EXPIRY_SECONDS) or ""
    if kind == "event_media":
        if not preview_key:
            return ""
        if status != "ready":
            try:
                if not gallery_s3.object_exists(preview_key):
                    return ""
            except Exception:
                return ""
        return gallery_s3.presigned_url(
            preview_key, expires=DUPLICATE_PREVIEW_EXPIRY_SECONDS) or ""
    if status == "ready":
        key = (preview_key or getattr(item, "s3_thumb_key", None)
               or getattr(item, "s3_full_key", None))
        if key:
            return gallery_s3.presigned_url(
                key, expires=DUPLICATE_PREVIEW_EXPIRY_SECONDS) or ""
    # Owner/edit admin fallback while derivatives are pending. This
    # response is only reachable through owner/edit duplicate-check.
    return gallery_s3.presigned_url(
        getattr(item, "s3_key", None),
        expires=DUPLICATE_PREVIEW_EXPIRY_SECONDS) or ""


def _attach_duplicate_previews(kind, existing, matches, preview_limit):
    """Sign previews only for the first rendered matches, deduped."""
    try:
        limit = int(preview_limit)
    except (TypeError, ValueError):
        limit = DUPLICATE_PREVIEW_LIMIT
    limit = max(0, min(DUPLICATE_PREVIEW_LIMIT, limit))
    by_id = {item.id: item for item in existing or []}
    signed = {}
    for index, match in enumerate(matches):
        match["existing_preview_url"] = ""
        item = by_id.get(match.get("existing_media_id"))
        match["existing_media_type"] = (
            getattr(item, "media_type", "photo") or "photo") if item else ""
        match["existing_status"] = (
            getattr(item, "status", "") or "") if item else ""
        if index >= limit or match.get("source") != "existing" or not item:
            continue
        if item.id not in signed:
            signed[item.id] = _duplicate_preview_url(kind, item)
        match["existing_preview_url"] = signed[item.id]
    return matches


def _duplicate_check_response(kind, existing, files,
                              preview_limit=DUPLICATE_PREVIEW_LIMIT):
    entries = _duplicate_entries(files)
    backfilled = _backfill_legacy_hashes(kind, existing, entries)
    matches = _attach_duplicate_previews(
        kind, existing, _duplicate_matches(existing, entries), preview_limit)
    return {
        "matches": matches,
        "exact_count": len([m for m in matches if m["type"] == "exact"]),
        "similar_count": len([m for m in matches
                              if m["type"] == "similar"]),
        "checked": len(entries),
        "legacy_backfilled": backfilled,
    }



def _duplicate_dismissed_signatures(record):
    out = []
    for value in _json_list(
            getattr(record, "duplicate_dismissed_json", "[]")):
        if isinstance(value, str) and value:
            out.append(value)
        elif isinstance(value, dict) and value.get("signature"):
            out.append(str(value["signature"]))
    return out


def _duplicate_group_signature(group_type, items):
    ids = sorted(str(item.id) for item in items)
    raw = group_type + ":" + ",".join(ids)
    return hashlib.sha256(raw.encode()).hexdigest()


def _duplicate_report_media_payload(kind, item, preview_url):
    return {
        "id": item.id,
        "filename": item.filename or "",
        "folder": getattr(item, "folder", "") or "",
        "media_type": getattr(item, "media_type", "photo") or "photo",
        "status": getattr(item, "status", "") or "",
        "created_at": getattr(item, "created_at", "") or "",
        "size_bytes": int(getattr(item, "size_bytes", 0) or 0),
        "width": int(getattr(item, "width", 0) or 0),
        "height": int(getattr(item, "height", 0) or 0),
        "preview_url": preview_url or "",
    }


def _backfill_report_hashes(kind, existing):
    """Bounded legacy/new-upload hash backfill for the report.

    Each report call hashes at most 10 missing rows / ~150 MB in
    parallel and caches them. The frontend may quietly re-check
    while progress is incomplete; upload itself never waits here.
    """
    rows = []
    total_bytes = 0
    for item in sorted(
            _duplicate_existing(existing),
            key=lambda m: str(getattr(m, "created_at", "") or "")):
        needs_sha = not gallery_s3.valid_sha256(
            getattr(item, "content_sha256", ""))
        needs_phash = (
            (getattr(item, "media_type", "photo") or "photo") == "photo"
            and not gallery_s3.valid_perceptual_hash(
                getattr(item, "perceptual_hash", "")))
        if not (needs_sha or needs_phash):
            continue
        size = int(getattr(item, "size_bytes", 0) or 0)
        if rows and total_bytes + max(size, 0) > \
                DUPLICATE_REPORT_BACKFILL_BYTES:
            continue
        rows.append(item)
        total_bytes += max(size, 0)
        if len(rows) >= DUPLICATE_REPORT_BACKFILL_LIMIT:
            break
    if not rows:
        return 0

    def fill(item):
        media_type = getattr(item, "media_type", "photo") or "photo"
        if media_type == "photo" and int(
                getattr(item, "size_bytes", 0) or 0) <= \
                MAX_PHOTO_MB * 1024 * 1024:
            sha, phash = gallery_s3.stored_object_hashes(
                item.s3_key, media_type)
        else:
            sha, phash = gallery_s3.object_sha256(item.s3_key), ""
        changed = False
        if sha and sha != getattr(item, "content_sha256", ""):
            item.content_sha256 = sha
            changed = True
        if phash and phash != getattr(item, "perceptual_hash", ""):
            item.perceptual_hash = phash
            changed = True
        if changed:
            try:
                _save_fields(kind, item, "content_sha256",
                             "perceptual_hash")
            except Exception as exc:
                log_exception("duplicate_report_backfill_save_failed",
                              exc, media_id=item.id)
        return changed

    with ThreadPoolExecutor(max_workers=min(4, len(rows))) as pool:
        return sum(1 for ok in pool.map(fill, rows) if ok)


def _duplicate_report_groups(existing):
    rows = sorted(
        _duplicate_existing(existing),
        key=lambda m: (str(getattr(m, "created_at", "") or ""),
                       str(getattr(m, "filename", "") or "")))
    exact_by_sha = {}
    for item in rows:
        sha = str(getattr(item, "content_sha256", "") or "").lower()
        if gallery_s3.valid_sha256(sha):
            exact_by_sha.setdefault(sha, []).append(item)
    groups = []
    exact_member_ids = set()
    for items in exact_by_sha.values():
        if len(items) < 2:
            continue
        exact_member_ids.update(item.id for item in items)
        groups.append({"type": "exact", "items": items})

    # Similar: anchored clusters only. A photo joins a group only if
    # it is within distance of the anchor, preventing A~B~C chaining
    # from grouping visibly different A and C together.
    photos = [
        item for item in rows
        if (getattr(item, "media_type", "photo") or "photo") == "photo"
        and gallery_s3.valid_perceptual_hash(
            getattr(item, "perceptual_hash", ""))]
    segment_index = {}
    for item in photos:
        phash = str(item.perceptual_hash).lower()
        for segment in _phash_segments(phash):
            segment_index.setdefault(segment, []).append(item)
    assigned = set()
    for anchor in photos:
        if anchor.id in assigned:
            continue
        candidates = {}
        for segment in _phash_segments(str(anchor.perceptual_hash).lower()):
            for item in segment_index.get(segment, []):
                if item.id != anchor.id and item.id not in assigned:
                    candidates[item.id] = item
        neighbours = []
        anchor_sha = str(
            getattr(anchor, "content_sha256", "") or "").lower()
        for item in candidates.values():
            item_sha = str(
                getattr(item, "content_sha256", "") or "").lower()
            if anchor_sha and item_sha and anchor_sha == item_sha:
                continue  # already an exact group
            distance = gallery_s3.perceptual_distance(
                str(anchor.perceptual_hash).lower(),
                str(item.perceptual_hash).lower())
            if distance is not None and \
                    distance <= DUPLICATE_SIMILAR_DISTANCE:
                neighbours.append((distance, item))
        if not neighbours:
            continue
        neighbours.sort(key=lambda pair: (
            pair[0], str(getattr(pair[1], "created_at", "") or "")))
        items = [anchor] + [item for _distance, item in neighbours]
        assigned.update(item.id for item in items)
        groups.append({
            "type": "similar",
            "items": items,
            "distance": max(distance for distance, _item in neighbours),
        })
    groups.sort(key=lambda g: (
        0 if g["type"] == "exact" else 1,
        str(getattr(g["items"][0], "created_at", "") or "")))
    return groups


def _duplicate_report_response(kind, record, existing, limit=20,
                               offset=0, backfill=True):
    backfilled = _backfill_report_hashes(kind, existing) if backfill else 0
    rows = _duplicate_existing(existing)
    checked = 0
    for item in rows:
        has_sha = gallery_s3.valid_sha256(
            getattr(item, "content_sha256", ""))
        has_phash = (
            (getattr(item, "media_type", "photo") or "photo") != "photo"
            or gallery_s3.valid_perceptual_hash(
                getattr(item, "perceptual_hash", "")))
        if has_sha and has_phash:
            checked += 1
    dismissed = set(_duplicate_dismissed_signatures(record))
    groups = []
    for group in _duplicate_report_groups(existing):
        signature = _duplicate_group_signature(
            group["type"], group["items"])
        if signature in dismissed:
            continue
        groups.append({**group, "signature": signature})
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = DUPLICATE_REPORT_GROUP_LIMIT
    try:
        offset = int(offset)
    except (TypeError, ValueError):
        offset = 0
    limit = max(0, min(50, limit))
    offset = max(0, offset)
    page = groups[offset:offset + limit] if limit else []
    signed = {}
    payload_groups = []
    for group in page:
        media = []
        for item in group["items"]:
            if item.id not in signed:
                signed[item.id] = _duplicate_preview_url(kind, item)
            media.append(_duplicate_report_media_payload(
                kind, item, signed[item.id]))
        payload_groups.append({
            "signature": group["signature"],
            "type": group["type"],
            "distance": group.get("distance"),
            "count": len(media),
            "suggested_keep_id": media[0]["id"] if media else None,
            "duplicate_copy_ids": [m["id"] for m in media[1:]],
            "media": media,
        })
    exact_groups = [g for g in groups if g["type"] == "exact"]
    similar_groups = [g for g in groups if g["type"] == "similar"]
    return {
        "groups": payload_groups,
        "exact_group_count": len(exact_groups),
        "similar_group_count": len(similar_groups),
        "group_count": len(groups),
        "duplicate_copy_count": sum(
            max(0, len(g["items"]) - 1) for g in groups),
        "checked": checked,
        "total": len(rows),
        "missing_hash_count": max(0, len(rows) - checked),
        "legacy_backfilled": backfilled,
        "complete": checked >= len(rows),
        "limit": limit,
        "offset": offset,
        "has_more": offset + len(page) < len(groups),
    }


def _dismiss_duplicate_group(kind, record, existing, signature):
    signature = str(signature or "").strip()
    if not signature:
        return None, ("No duplicate group selected.", 400)
    groups = _duplicate_report_groups(existing)
    match = next((
        g for g in groups
        if _duplicate_group_signature(g["type"], g["items"]) == signature
    ), None)
    if match is None:
        return None, ("That duplicate group changed — refresh the report.", 409)
    dismissed = _duplicate_dismissed_signatures(record)
    if signature not in dismissed:
        dismissed.append(signature)
    record.duplicate_dismissed_json = json.dumps(dismissed[-500:])
    table = "galleries" if kind == "media" else "events"
    _save_fields(table, record, "duplicate_dismissed_json")
    return _duplicate_report_response(
        kind, record, existing, backfill=False), None

@app.post("/api/admin/galleries/<gallery_id>/media/duplicate-check")
@admin_required("moments")
def duplicate_check_gallery_media(gallery_id):
    gallery = _own_gallery_or_none(gallery_id)
    if gallery is None:
        return jsonify({"error": "Not your gallery."}), 403
    if getattr(gallery, "status", "active") == "deleting":
        return jsonify({"error": "This gallery is being deleted."}), 410
    data = _json_body()
    files = data.get("files")
    if not isinstance(files, list) or not files:
        return jsonify({"error": "No files received."}), 400
    if len(files) > MAX_PRESIGN_FILES:
        return jsonify({"error": f"Too many files at once (max {MAX_PRESIGN_FILES})."}), 400
    limited = _rate_limit_hit_or_429(
        "duplicate-check", request.current_user.id, 600, 3600)
    if limited:
        return limited
    return jsonify(_duplicate_check_response(
        "media", _gallery_media(gallery), files,
        data.get("preview_limit", DUPLICATE_PREVIEW_LIMIT)))



@app.get("/api/admin/galleries/<gallery_id>/duplicates")
@admin_required("moments")
def duplicate_report_gallery(gallery_id):
    gallery = _own_gallery_or_none(gallery_id)
    if gallery is None:
        return jsonify({"error": "Not your gallery."}), 403
    limited = _rate_limit_hit_or_429(
        "duplicate-report", request.current_user.id, 600, 3600)
    if limited:
        return limited
    return jsonify(_duplicate_report_response(
        "media", gallery, _gallery_media(gallery),
        request.args.get("limit", DUPLICATE_REPORT_GROUP_LIMIT),
        request.args.get("offset", 0)))


@app.post("/api/admin/galleries/<gallery_id>/duplicates/dismiss")
@admin_required("moments")
def dismiss_duplicate_gallery(gallery_id):
    gallery = _own_gallery_or_none(gallery_id)
    if gallery is None:
        return jsonify({"error": "Not your gallery."}), 403
    report, error = _dismiss_duplicate_group(
        "media", gallery, _gallery_media(gallery),
        _json_body().get("signature"))
    if error:
        return jsonify({"error": error[0]}), error[1]
    return jsonify(report)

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
    if getattr(gallery, "status", "active") == "deleting":
        return jsonify({"error": "This gallery is being deleted."}), 410
    if not gallery_s3.configured():
        return jsonify({"error": "S3 storage is not configured (S3_BUCKET)."}), 503
    data = _json_body()
    files = data.get("files")
    if not isinstance(files, list) or not files:
        return jsonify({"error": "No files received."}), 400
    if len(files) > MAX_PRESIGN_FILES:
        return jsonify({"error": f"Too many files at once (max {MAX_PRESIGN_FILES})."}), 400
    limited = _presign_throttled(len(files))
    if limited:
        return limited
    existing = _gallery_media(gallery)
    deleted = set(_cleanup_stale_processing(
        existing, store().delete_media))
    if deleted:
        existing = [m for m in existing if m.id not in deleted]
    # Upload first: duplicates are reported after processing, never
    # checked/blocked in the presign critical path.
    quota = _quota_error(
        existing, len(files),
        sum(_declared_size(f) for f in files if isinstance(f, dict)),
        MAX_MEDIA_PER_GALLERY, MAX_GALLERY_BYTES)
    if quota:
        return jsonify({"error": quota}), 413
    folder_name = _str_value(data, "folder", 80)
    owner_for_wm = _gallery_owner(gallery)
    try:
        wm_choice = _parse_upload_watermark(
            data, float(getattr(owner_for_wm, "wm_default_size", 9) or 9),
            getattr(owner_for_wm, "wm_default_position", "left") or "left")
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    if _remember_gallery_folder(gallery, folder_name):
        _save_fields("galleries", gallery, "folders_json")
    folder_sub = _folder_sub(folder_name)
    # Owner (watermark defaults) once per batch, not per file:
    # a 1000-file presign was 1000 identical get_user calls.
    owner = _gallery_owner(gallery)
    uploads, errors = [], []
    seen_indexes = set()
    for position, entry in enumerate(files):
        if not isinstance(entry, dict):
            errors.append("Invalid file entry.")
            continue
        client_index = _client_index(entry, position)
        raw_name = entry.get("filename")
        if client_index is None or client_index in seen_indexes:
            errors.append(
                f"{str(raw_name)[:80]}: invalid or duplicate "
                "client_index.")
            continue
        seen_indexes.add(client_index)
        filename = secure_filename(raw_name) if isinstance(raw_name, str) else ""
        media_type = _media_type_for(filename)
        if media_type is None:
            errors.append(
                f"{str(raw_name)[:80]}: unsupported file type "
                "(photos: png/jpg/jpeg/webp/gif; videos: mp4/mov/webm/m4v)."
            )
            continue
        size = _declared_size(entry)
        cap_mb = MAX_VIDEO_MB if media_type == "video" else MAX_PHOTO_MB
        if size <= 0 or size > cap_mb * 1024 * 1024:
            errors.append(
                f"{filename}: file size missing or over {cap_mb} MB "
                f"for {media_type}s.")
            continue
        # Server-side allowlist only; client content_type is ignored.
        content_type = gallery_s3.content_type_for(filename)
        if content_type is None:
            errors.append(f"{filename}: unsupported file type.")
            continue
        item_folder = _effective_folder(folder_name, media_type)
        content_sha256, perceptual_hash = _entry_hashes(entry)
        item = GalleryMedia(
            gallery_id=gallery.id, filename=filename, media_type=media_type,
            status="processing", folder=item_folder, size_bytes=size,
            content_sha256=content_sha256,
            perceptual_hash=perceptual_hash,
            duplicate_confirmed=False,
            wm_size=wm_choice["size"],
            wm_position=wm_choice["position"],
            wm_apply=wm_choice["apply"],
            wm_opacity=wm_choice["opacity"],
        )
        keys = gallery_s3.build_keys(
            item.id, filename, media_type, gallery.slug,
            _folder_sub(item_folder))
        item.s3_key = keys["s3_key"]
        item.s3_preview_key = keys["s3_preview_key"]
        item.s3_full_key = keys["s3_full_key"]
        item.s3_thumb_key = keys.get("s3_thumb_key")
        item.s3_preview_webp_key = keys.get("s3_preview_webp_key")
        item.s3_thumb_webp_key = keys.get("s3_thumb_webp_key")
        upload = _upload_payload(
            item, filename, content_type, client_index)
        if not upload:
            errors.append(f"{filename}: could not create upload URL.")
            continue
        store().put_media(item)
        uploads.append(upload)
    status = 201 if uploads else 400
    return jsonify({"uploads": uploads, "errors": errors}), status


@app.post(
    "/api/admin/galleries/<gallery_id>/media/<media_id>/refresh-upload")
@admin_required("moments")
def refresh_gallery_upload(gallery_id, media_id):
    """M-11: fresh presigned PUT for the same processing record."""
    gallery = _own_gallery_or_none(gallery_id)
    if gallery is None:
        return jsonify({"error": "Not your gallery."}), 403
    if getattr(gallery, "status", "active") == "deleting":
        return jsonify({"error": "This gallery is being deleted."}), 410
    if not gallery_s3.configured():
        return jsonify({"error": "S3 storage is not configured (S3_BUCKET)."}), 503
    limited = _presign_throttled(1)
    if limited:
        return limited
    item = store().get_media(str(media_id))
    if item is None or item.gallery_id != gallery.id:
        return jsonify({"error": "Media not found."}), 404
    checked, status = _refresh_upload_error(
        item, item.media_type or "photo")
    if status:
        return jsonify({"error": checked}), status
    filename, content_type = checked
    data = _json_body()
    client_index = _client_index(data, None) \
        if "client_index" in data else None
    upload = _upload_payload(item, filename, content_type, client_index)
    if not upload:
        return jsonify({"error": "Could not create upload URL."}), 503
    return jsonify({"upload": upload})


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
    limited = _rate_limit_hit_or_429(
        "gallery-complete", request.current_user.id, 600, 3600)
    if limited:
        return limited
    data = _json_body()
    media_ids = _id_list(data, cap=MAX_PRESIGN_FILES)
    if not media_ids:
        return jsonify({"error": "No media_ids received."}), 400
    saved, errors = [], []
    candidates = []
    for media_id in media_ids:
        item = store().get_media(media_id)
        candidates.append((media_id, item))
    validations = _validate_complete_items(
        [item for _mid, item in candidates
         if item is not None and item.gallery_id == gallery.id
         and item.status != "deleting"],
        lambda item: item.media_type or "photo")
    for media_id, item in candidates:
        if item is None or item.gallery_id != gallery.id:
            errors.append(f"{media_id}: deleted — upload discarded.")
            continue
        if item.status == "deleting":
            errors.append(f"{item.filename}: deleted — upload discarded.")
            continue
        ok, why, actual_sha, actual_phash = validations[item.id]
        if actual_sha:
            item.content_sha256 = actual_sha
        if actual_phash:
            item.perceptual_hash = actual_phash
        if not ok:
            if "not found" in why or "could not be verified yet" in why:
                # Original not visible yet: keep the record in
                # processing (no failed tile); frontend retries
                # complete, stale cleanup removes it after 24h if
                # the upload truly never landed.
                errors.append(f"{item.filename}: upload still arriving — retrying automatically.")
                continue
            _mark_failed_media(
                gallery, item,
                f"Upload rejected: {why} Please re-upload this photo.",
                quarantined=True)
            errors.append(f"{item.filename}: {why} Please re-upload this photo.")
            continue
        _forget_reupload(gallery,item.filename)
        # Race: the S3-triggered derivative Lambda can flip this
        # record to ready while /complete is validating. A stale
        # "uploaded" write here used to overwrite ready and leave
        # the photo stuck Processing until manual Retry. Only
        # transition processing->uploaded conditionally; on a
        # lost race, re-read and keep the derivative's result.
        if item.status == "processing":
            item.status = "uploaded"
            if not _save_fields(
                    "media", item, "status", "content_sha256",
                    "perceptual_hash",
                    expected={"status": "processing"}):
                fresh = store().get_media(media_id)
                if fresh is None or fresh.status == "deleting":
                    errors.append(
                        f"{item.filename}: deleted — upload discarded.")
                    continue
                item = fresh
        generated_sync = False
        if os.environ.get("DERIVATIVES_SYNC") == "1" and item.status in (
                "processing", "uploaded"):
            generated_sync = True
            try:
                variant = _generate_derivatives(item)
                if variant:
                    item.wm_variant = variant
                item.status = "ready"
                item.processing_error = None
                item.processing_error_code = None
                item.quarantined = False
            except GalleryStorageError as exc:
                item.processing_attempts=int(getattr(item,"processing_attempts",0) or 0)+1
                item.status = "failed"
                item.processing_error = str(exc)[:300]
                errors.append(f"{item.filename}: {exc}")
                if gallery_s3.is_permanent_error(exc) or item.processing_attempts>=3:
                    _mark_failed_media(gallery, item, exc)
        elif item.media_type == "video" and item.status == "uploaded":
            # Playable now; poster arrives via derivative Lambda.
            pass
        if actual_sha and not generated_sync:
            try:
                _save_fields("media", item, "content_sha256",
                             "perceptual_hash")
            except Exception:
                pass
        if generated_sync:
            if item.status=="ready":
                item.processing_attempts=0
                item.processing_error_code=None
            if not _save_fields(
                    "media", item, "status", "processing_error",
                    "processing_error_code", "quarantined",
                    "wm_variant", "poster_status", "has_logo",
                    "logo_position", "logo_needs_review",
                    "logo_score", "wm_printed", "wm_state_version",
                    "derivative_version", "s3_preview_key",
                    "s3_full_key", "width", "height",
                    "processing_attempts", "s3_thumb_key", "s3_preview_webp_key",
                    "s3_thumb_webp_key",
                    "content_sha256", "perceptual_hash"):
                fresh = store().get_media(media_id)
                if fresh is None or fresh.status == "deleting":
                    gallery_s3.delete_media([
                        item.s3_preview_key, item.s3_full_key,
                        getattr(item, "s3_thumb_key", None),
                        getattr(item, "s3_preview_webp_key", None),
                        getattr(item, "s3_thumb_webp_key", None)])
                    errors.append(
                        f"{item.filename}: deleted — upload discarded.")
                    continue
        saved.append(item)
    return jsonify({
        "media": [gallery_media_payload(p, admin=True) for p in saved],
        "gallery_media_count": _gallery_media_count(gallery),
        **_gallery_count_fields(gallery, _gallery_media(gallery)),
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
    # Legacy multipart: OFF in production unless explicitly enabled
    # (LEGACY_MULTIPART_UPLOADS=1); local/dev on unless set to 0.
    gate = os.environ.get("LEGACY_MULTIPART_UPLOADS", "").strip()
    if gate == "0" or (gate != "1" and is_production()):
        return jsonify({"error": "Direct upload is required."}), 403
    gallery = _own_gallery_or_none(gallery_id)
    if gallery is None:
        return jsonify({"error": "Not your gallery."}), 403
    if not gallery_s3.configured():
        return jsonify({"error": "S3 storage is not configured (S3_BUCKET)."}), 503
    limited = _presign_throttled()
    if limited:
        return limited
    files = request.files.getlist("files") or list(request.files.values())
    files = [f for f in files if f and f.filename]
    if not files:
        return jsonify({"error": "No files received."}), 400
    if len(files) > 50:
        return jsonify({"error": "Too many files at once (max 50)."}), 400
    quota = _quota_error(_gallery_media(gallery), len(files), 0,
                         MAX_MEDIA_PER_GALLERY, MAX_GALLERY_BYTES)
    if quota:
        return jsonify({"error": quota}), 413
    folder_name = (request.form.get("folder") or "").strip()[:80]
    try:
        wm_choice = _parse_upload_watermark(
            {"watermark": {
                "apply": (request.form.get("watermark_apply") or "1")
                not in ("0", "false", "off"),
                "opacity": request.form.get("watermark_opacity") or 85,
                "size": request.form.get("watermark_size")
                or float(getattr(_gallery_owner(gallery),
                                 "wm_default_size", 9) or 9),
                "position": request.form.get("watermark_position")
                or getattr(_gallery_owner(gallery),
                           "wm_default_position", "left") or "left",
            }} if "watermark_apply" in request.form
            or "watermark_opacity" in request.form
            or "watermark_size" in request.form
            or "watermark_position" in request.form else {},
            float(getattr(_gallery_owner(gallery),
                          "wm_default_size", 9) or 9),
            getattr(_gallery_owner(gallery),
                    "wm_default_position", "left") or "left")
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    if _remember_gallery_folder(gallery, folder_name):
        _save_fields("galleries", gallery, "folders_json")
    folder_sub = _folder_sub(folder_name)
    owner = _gallery_owner(gallery)
    owner_logos = _owner_logo_bytes(owner)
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
        content_sha256 = perceptual_hash = ""
        try:
            f.stream.seek(0)
            raw = f.stream.read()
            f.stream.seek(0)
            content_sha256 = gallery_s3.sha256_bytes(raw)
            if media_type == "photo":
                perceptual_hash = gallery_s3.perceptual_hash_bytes(raw)
                wm_variant = gallery_s3.corner_variant(raw, wm_choice["position"])
        except Exception:
            pass
        item_folder = _effective_folder(folder_name, media_type)
        # Row first (processing) with the record id embedded in S3
        # keys, same as presign: a landed original with no row can
        # then only be a deleted upload, safe for orphan cleanup.
        item = GalleryMedia(
            gallery_id=gallery.id, filename=filename,
            media_type=media_type, status="processing",
            folder=item_folder,
            wm_size=wm_choice["size"],
            wm_position=wm_choice["position"],
            wm_apply=wm_choice["apply"], wm_opacity=wm_choice["opacity"])
        keys = gallery_s3.build_keys(
            item.id, filename, media_type, gallery.slug,
            _folder_sub(item_folder))
        item.s3_key = keys["s3_key"]
        item.s3_preview_key = keys["s3_preview_key"]
        item.s3_full_key = keys["s3_full_key"]
        item.s3_thumb_key = keys.get("s3_thumb_key")
        item.s3_preview_webp_key = keys.get("s3_preview_webp_key")
        item.s3_thumb_webp_key = keys.get("s3_thumb_webp_key")
        store().put_media(item)
        try:
            up = gallery_s3.upload_media(
                f, media_type, gallery.slug,
                folder_sub=_folder_sub(item_folder),
                filename=filename, wm_variant=wm_variant,
                wm_size=wm_choice["size"],
                wm_position=wm_choice["position"],
                logo_bytes=owner_logos.get(wm_variant),
                media_id=item.id,
                wm_apply=wm_choice["apply"],
                wm_opacity=wm_choice["opacity"],
                logo_bytes_by_variant=owner_logos,
            )
        except GalleryStorageError as exc:
            store().delete_media(item.id)
            errors.append(f"{f.filename}: {exc}")
            continue
        try:
            f.stream.seek(0, 2)
            uploaded_size = f.stream.tell()
            f.stream.seek(0)
        except Exception:
            uploaded_size = 0
        item.status = "ready"
        item.size_bytes = uploaded_size
        item.s3_key = up["s3_key"]
        item.s3_preview_key = up.get("s3_preview_key")
        item.s3_full_key = up.get("s3_full_key")
        item.s3_thumb_key = up.get("s3_thumb_key")
        item.s3_preview_webp_key = up.get("s3_preview_webp_key")
        item.s3_thumb_webp_key = up.get("s3_thumb_webp_key")
        item.wm_variant = up.get("wm_variant") or wm_variant
        item.has_logo = bool(up.get("has_logo"))
        item.logo_score = float(up.get("logo_score") or 0)
        item.logo_position = up.get("logo_position") or ""
        item.logo_needs_review = bool(up.get("logo_needs_review"))
        item.wm_printed = bool(up.get("wm_printed"))
        item.wm_state_version = int(up.get("wm_state_version") or 0)
        item.derivative_version = int(up.get("derivative_version") or 0)
        item.poster_status = up.get("poster_status", "")
        item.width = int(up.get("width") or 0)
        item.height = int(up.get("height") or 0)
        item.content_sha256 = content_sha256
        item.perceptual_hash = perceptual_hash
        if _save_fields(
                "media", item, "status", "size_bytes", "s3_key",
                "s3_preview_key", "s3_full_key", "s3_thumb_key", "s3_preview_webp_key",
                    "s3_thumb_webp_key",
                "wm_variant", "poster_status", "width", "height",
                "has_logo", "logo_score", "logo_position",
                 "logo_needs_review", "wm_printed", "wm_state_version",
                 "derivative_version",
                "content_sha256", "perceptual_hash"):
            saved.append(item)
    return jsonify({
        "media": [gallery_media_payload(p, admin=True) for p in saved],
        "gallery_media_count": _gallery_media_count(gallery),
        **_gallery_count_fields(gallery, _gallery_media(gallery)),
        "errors": errors,
    }), (201 if saved else 400)


def _safe_media_payloads(items, access):
    """One corrupt row must not 500 the whole album (0 photos)."""
    out = []
    for p in items:
        try:
            out.append(gallery_media_payload(
                p, admin=True, include_clean=access in ("owner", "edit")))
        except Exception as exc:
            log_exception("media_payload_failed", exc,
                          request_id=_request_id(),
                          media_id=getattr(p, "id", ""))
            out.append({"id": p.id, "filename": p.filename or "photo",
                        "media_type": p.media_type or "photo",
                        "status": p.status or "ready",
                        "folder": p.folder or "", "url": "",
                        "display_url": "", "thumb_url": ""})
    return out


LOGO_REPAIR_BATCH = 25


def _repair_stale_logo_media(light_items, gallery, page_by_id=None):
    """One-time lazy repair: ready photos whose Logo ON/OFF state
    is not truthful for the delivered derivative (legacy detection-
    skipped prints, desired != printed) are re-queued once, bounded
    gallery-wide. Async in production; never blocks the list when
    no derivative worker is configured. Manual OFF wins via
    desired_watermark; processing rows are never re-queued.

    Candidates come from the light scan of the WHOLE gallery (not
    just the returned page), full rows are batch-fetched only for
    the bounded batch, and the in-flight cap counts the whole
    gallery: the old per-page cap queued up to 25 repairs on EACH
    of a big gallery's 9 page requests (~225 workers at once),
    saturating DynamoDB/Lambda while the admin list itself was
    trying to load (1,749-photo gallery, live 1 Jan 2027)."""
    if not os.environ.get("DERIVATIVE_FUNCTION_NAME"):
        return []
    in_flight = sum(1 for m in light_items
                    if m.status in ("processing", "uploaded"))
    room = LOGO_REPAIR_BATCH - in_flight
    if room <= 0:
        return []
    stale_light = [m for m in light_items
                   if gallery_s3.logo_repair_needed(m)
                   and not _is_quarantined(m)][:room]
    if not stale_light:
        return []
    try:
        stale = _full_media_page(stale_light)
        # Re-check on full rows: a row repaired/toggled between the
        # light scan and now must not be queued twice.
        stale = [m for m in stale
                 if gallery_s3.logo_repair_needed(m)
                 and not _is_quarantined(m)]
        if not stale:
            return []
        result = _queue_reprocess(stale, gallery)
        queued = result[0] if isinstance(result, tuple) else stale
    except Exception as exc:
        log_exception("logo_repair_queue_failed", exc,
                      gallery_id=gallery.id)
        return []
    # Reflect the queued status into the page being returned so
    # tiles show "updating photo…" immediately, not stale Logo ON.
    if page_by_id:
        for item in queued:
            page_row = page_by_id.get(item.id)
            if page_row is not None and page_row is not item:
                page_row.status = item.status
                page_row.reprocess_queued_at = \
                    getattr(item, "reprocess_queued_at", None)
    return queued


@app.get("/api/admin/galleries/<gallery_id>/media")
@admin_required("moments")
def list_gallery_media(gallery_id):
    gallery = _accessible_gallery_or_none(gallery_id)
    if gallery is None:
        return jsonify({"error": "Not your gallery."}), 403
    try:
        # Light projection scan for counts/folders/repair/page
        # selection; full rows only for the returned page below.
        items = _gallery_media_light(gallery)
    except Exception as exc:
        # Throttled/failed media query: clean retryable 503 with a
        # machine code + Retry-After so the frontend backs off and
        # retries the page instead of leaving skeleton tiles.
        # Store already retries throttling before reaching here.
        log_exception("media_list_fetch_failed", exc, request_id=_request_id(), gallery_id=gallery.id)
        resp = jsonify({
            "error": "Photos are busy loading — retrying automatically…",
            "code": "photos_busy", "retry_after": 5})
        resp.status_code = 503
        resp.headers["Retry-After"] = "5"
        return resp
    access = _gallery_access(gallery)
    items = [m for m in items if m.status != "deleting"]
    items,removed=_partition_permanent_failed(gallery,items) if access in ("owner","edit") else (items,[])
    filtered = _folder_filter(items, request.args.get("folder"))
    light_page, pagination = _paginate(filtered)
    try:
        page = _full_media_page(light_page)
    except Exception as exc:
        log_exception("media_page_fetch_failed", exc, request_id=_request_id(), gallery_id=gallery.id)
        resp = jsonify({
            "error": "Photos are busy loading — retrying automatically…",
            "code": "photos_busy", "retry_after": 5})
        resp.status_code = 503
        resp.headers["Retry-After"] = "5"
        return resp
    # Repair queues only on the first page of a load/poll: cursor
    # pages of the same load must not each top up the batch.
    if access in ("owner", "edit") and not request.args.get("cursor"):
        _repair_stale_logo_media(
            items, gallery, page_by_id={m.id: m for m in page})
    body = {
        "media": _safe_media_payloads(page, access),
        "pagination": pagination,
        "counts": _media_counts(items),
    }
    if request.args.get("cursor"):
        # Slim cursor pages: the client already has gallery meta,
        # PIN displays and the re-upload notice from page one.
        # Recomputing/serializing them 9x per load was pure waste.
        return jsonify(body)
    body.update({
        "removed_filenames":[e["filename"] for e in removed],
        "reupload_files":_failed_reupload_entries(gallery, items) if access in ("owner","edit") else [],
        "gallery_url": _gallery_url(gallery),
        "has_passcode": gallery.has_passcode,
        "pin_display": (_owner_pin_display(gallery, "pin_display", "galleries")
            if access == "owner" else None),
        "guest_pin_display": (_owner_pin_display(gallery, "guest_pin_display", "galleries")
            if access == "owner" else None),
        "gallery": gallery_payload(gallery, access, media=items),
        "cover_media_id": gallery.cover_media_id,
        "cover_crop": _gallery_cover_crop(gallery),
    })
    return jsonify(body)


@app.post("/api/admin/galleries/<gallery_id>/reupload-dismiss")
@admin_required("moments")
def dismiss_gallery_reupload(gallery_id):
    """Dismiss exactly the displayed re-upload notice entries.

    Owner/edit only. This only records dismissal; failed rows and
    originals remain untouched for Retry/Delete. Entries that are
    not currently visible are ignored, so this cannot pre-dismiss
    a future failure."""
    gallery = _own_gallery_or_none(gallery_id)
    if gallery is None:
        return jsonify({"error": "Not your gallery."}), 403
    data = _json_body()
    raw_entries = data.get("entries")
    if not isinstance(raw_entries, list) or not raw_entries:
        return jsonify({"error": "No re-upload entries received."}), 400
    if len(raw_entries) > 500:
        return jsonify({"error": "Too many re-upload entries."}), 400
    requested = []
    seen = set()
    for raw in raw_entries:
        if not isinstance(raw, dict):
            return jsonify({"error": "Invalid re-upload entry."}), 400
        filename = raw.get("filename")
        folder = raw.get("folder") or ""
        if (not isinstance(filename, str) or not filename.strip()
                or len(filename) > 255
                or not isinstance(folder, str) or len(folder) > 80):
            return jsonify({"error": "Invalid re-upload entry."}), 400
        entry = {"filename": filename, "folder": folder}
        key = _reupload_key(entry)
        if key not in seen:
            requested.append(entry); seen.add(key)
    items = [m for m in _gallery_media(gallery)
             if getattr(m, "status", "") != "deleting"]
    visible = {_reupload_key(e): e
               for e in _failed_reupload_entries(gallery, items)}
    dismissed = _dismissed_reupload_entries(gallery)
    dismissed_keys = {_reupload_key(e) for e in dismissed}
    newly = []
    for entry in requested:
        key = _reupload_key(entry)
        if key in visible and key not in dismissed_keys:
            dismissed.append(visible[key])
            dismissed_keys.add(key)
            newly.append(visible[key])
    if newly:
        gallery.reupload_dismissed_json = json.dumps(dismissed[-500:])
        try:
            _save_fields("galleries", gallery,
                         "reupload_dismissed_json")
        except Exception as exc:
            log_exception("reupload_dismiss_failed", exc,
                          gallery_id=gallery.id)
            return jsonify({
                "error": "Could not dismiss the re-upload notice. "
                         "Please retry."}), 503
    return jsonify({
        "ok": True,
        "dismissed": newly,
        "reupload_files": _failed_reupload_entries(gallery, items),
    })


def _reprocess_one_sync(item, gallery):
    """Regenerate derivatives inline (local/no-Lambda fallback only).
    Returns (ok, error)."""
    try:
        exists = bool(item.s3_key
                      and gallery_s3.object_exists(item.s3_key))
    except Exception as exc:
        # P-04 transient S3 error: keep photo untouched.
        log_exception("reprocess_object_check_failed", exc,
                      media_id=item.id)
        return False, ("Storage check hit a temporary problem — "
                       "please retry.")
    if not exists:
        err = ("Original file is missing from storage — "
               "re-upload this file.")
        _mark_failed_media(gallery, item, err)
        return False, err
    if not item.s3_preview_key or not item.s3_full_key:
        keys = gallery_s3.build_keys(
            item.id, item.filename, item.media_type or "photo",
            gallery.slug, _folder_sub(item.folder))
        item.s3_preview_key = item.s3_preview_key or keys["s3_preview_key"]
        item.s3_full_key = item.s3_full_key or keys["s3_full_key"]
        if not getattr(item, "s3_thumb_key", None):
            item.s3_thumb_key = gallery_s3.thumb_key_for_preview(
                item.s3_preview_key)
        _save_fields("media", item, "s3_preview_key", "s3_full_key",
                     "s3_thumb_key", "s3_preview_webp_key",
                     "s3_thumb_webp_key")
    try:
        variant = _generate_derivatives(item)
    except GalleryStorageError as exc:
        # Worker actually attempted: count it here, never at queue.
        item.processing_attempts = int(
            getattr(item, "processing_attempts", 0) or 0) + 1
        item.status = "failed";item.processing_error = str(exc)[:300]
        item.processing_error_code = gallery_s3.error_code_for(exc)
        if gallery_s3.is_permanent_error(exc) or item.processing_attempts>=3:
            _mark_failed_media(gallery, item, exc)
        else:
            _save_fields("media", item, "status", "processing_error",
                         "processing_error_code", "processing_attempts")
        return False, str(exc)
    if variant:
        item.wm_variant = variant
    item.status = "ready";item.processing_error = None
    item.processing_error_code = None;item.processing_attempts=0
    item.quarantined = False
    _save_fields("media", item, "status", "processing_error",
                 "processing_error_code", "quarantined",
                 "wm_variant", "poster_status", "has_logo",
                    "logo_position", "logo_needs_review", "logo_score",
                 "wm_printed", "wm_state_version", "derivative_version",
                 "s3_preview_key", "s3_full_key",
                 "width", "height", "processing_attempts",
                 "s3_thumb_key", "s3_preview_webp_key",
                     "s3_thumb_webp_key")
    return True, None



_lambda_client = None
_sqs_client = None


def _get_lambda_client():
    """Cached Lambda client with bounded timeouts (P-08)."""
    global _lambda_client
    if _lambda_client is None:
        import boto3
        from botocore.config import Config as _BotoConfig
        _lambda_client = boto3.client(
            "lambda",
            region_name=os.environ.get("AWS_REGION", "ap-southeast-2"),
            config=_BotoConfig(connect_timeout=2, read_timeout=5,
                               retries={"max_attempts": 1}))
    return _lambda_client


def _invoke_derivative_payload(payload):
    _get_lambda_client().invoke(
        FunctionName=os.environ["DERIVATIVE_FUNCTION_NAME"],
        InvocationType="Event",
        Payload=json.dumps(payload).encode())


def _invoke_derivative(media_ids):
    """Async-invoke DerivativeFunction, one invoke per photo.

    P-08: each invoke has its own try/except — one throttle/
    network failure must not abort the rest of the batch.
    Returns {media_id: error} for failures only."""
    client = _get_lambda_client()
    fn = os.environ["DERIVATIVE_FUNCTION_NAME"]
    failures = {}
    for media_id in media_ids:
        try:
            client.invoke(
                FunctionName=fn, InvocationType="Event",
                Payload=json.dumps(
                    {"reprocess_media_ids": [media_id]}).encode())
        except Exception as exc:
            log_exception("derivative_invoke_one_failed", exc,
                          media_id=media_id)
            failures[media_id] = exc
    return failures


def _get_sqs_client():
    """Cached SQS client with bounded timeouts (PR-D enqueue)."""
    global _sqs_client
    if _sqs_client is None:
        import boto3
        from botocore.config import Config as _BotoConfig
        _sqs_client = boto3.client(
            "sqs",
            region_name=os.environ.get("AWS_REGION", "ap-southeast-2"),
            config=_BotoConfig(connect_timeout=2, read_timeout=5,
                               retries={"max_attempts": 2,
                                        "mode": "standard"}))
    return _sqs_client


def _enqueue_derivative(media_ids):
    """Queue reprocess/logo-repair work (PR-D).

    When DERIVATIVE_QUEUE_URL is set, one SQS message per photo
    goes to DerivativeQueue so MaximumConcurrency caps workers
    (direct invokes bypass the SQS poller cap). Without a queue
    URL, fall back to the pre-PR-D direct async invoke. Returns
    {media_id: error} for failures only, same contract as
    _invoke_derivative. ZIP/purge/reindex stay direct invoke.
    """
    queue_url = (os.environ.get("DERIVATIVE_QUEUE_URL") or "").strip()
    if not queue_url:
        return _invoke_derivative(media_ids)
    client = _get_sqs_client()
    failures = {}
    for media_id in media_ids:
        try:
            client.send_message(
                QueueUrl=queue_url,
                MessageBody=json.dumps({
                    "type": "reprocess_media",
                    "media_id": str(media_id),
                    "force": True,
                }))
        except Exception as exc:
            log_exception("derivative_enqueue_one_failed", exc,
                          media_id=media_id)
            failures[media_id] = exc
    return failures


def _queue_reprocess(items, gallery):
    """Queue items for derivative regeneration.
    Returns (queued_items, failures, async_queued_bool).
    Missing originals are marked failed (row kept, C-01);
    transient storage-check errors fail retryably, untouched.
    Attempts are counted by the worker on actual failure,
    never pre-incremented here (P-01)."""
    queued, failures = [], []
    for item in items:
        try:
            exists = bool(item.s3_key
                          and gallery_s3.object_exists(item.s3_key))
        except Exception as exc:
            log_exception("reprocess_object_check_failed", exc,
                          media_id=item.id)
            failures.append({
                "id": item.id, "filename": item.filename,
                "error": "Storage check hit a temporary problem "
                         "— please retry."})
            continue
        if not exists:
            err = ("Original file is missing from storage — "
                   "re-upload this file.")
            try:
                _mark_failed_media(gallery, item, err)
            except Exception as exc:
                log_exception("reprocess_mark_failed_failed", exc,
                              media_id=item.id)
            failures.append({"id": item.id, "filename": item.filename,
                             "error": err})
            continue
        if not item.s3_preview_key or not item.s3_full_key:
            keys = gallery_s3.build_keys(
                item.id, item.filename, item.media_type or "photo",
                gallery.slug, _folder_sub(item.folder))
            item.s3_preview_key = item.s3_preview_key or keys["s3_preview_key"]
            item.s3_full_key = item.s3_full_key or keys["s3_full_key"]
            if not getattr(item, "s3_thumb_key", None):
                item.s3_thumb_key = gallery_s3.thumb_key_for_preview(
                    item.s3_preview_key)
            try:
                _save_fields("media", item, "s3_preview_key",
                             "s3_full_key", "s3_thumb_key", "s3_preview_webp_key",
                     "s3_thumb_webp_key")
            except Exception as exc:
                # Throttled store: this photo fails retryably, the
                # rest of the batch still queues (never a whole-
                # request 500/503 for one row's write).
                log_exception("reprocess_keys_save_failed", exc,
                              media_id=item.id)
                failures.append({
                    "id": item.id, "filename": item.filename,
                    "error": "Photos are busy — please retry in a "
                             "few seconds."})
                continue
        queued.append(item)
    if not queued:
        return [], failures, False
    if not os.environ.get("DERIVATIVE_FUNCTION_NAME") and \
            not (os.environ.get("DERIVATIVE_QUEUE_URL") or "").strip():
        done = []
        for item in queued:
            ok, error = _reprocess_one_sync(item, gallery)
            done.append(item)
            if not ok:
                failures.append({"id": item.id, "filename": item.filename,
                                 "error": error})
        return done, failures, False
    now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    ready_to_invoke = []
    for item in queued:
        item.status = "processing"
        item.processing_error = None
        item.processing_error_code = None
        item.reprocess_queued_at = now
        try:
            saved = _save_fields("media", item, "status",
                                 "processing_error",
                                 "processing_error_code",
                                 "reprocess_queued_at")
        except Exception as exc:
            # Store throttled mid-batch: do not invoke a worker for
            # a row we could not mark processing (its completion
            # write could race a later retry); fail it retryably
            # and keep queueing the rest.
            log_exception("reprocess_queue_save_failed", exc,
                          media_id=item.id)
            item.status = "failed"
            item.reprocess_queued_at = None
            failures.append({
                "id": item.id, "filename": item.filename,
                "error": "Photos are busy — please retry in a "
                         "few seconds."})
            continue
        if saved is False:
            # Row vanished / delete tombstone won the race: never
            # resurrect it by invoking the worker.
            failures.append({
                "id": item.id, "filename": item.filename,
                "error": "This photo is no longer available."})
            continue
        ready_to_invoke.append(item)
    queued = ready_to_invoke
    if not queued:
        return [], failures, False
    try:
        invoke_failures = _enqueue_derivative([m.id for m in queued])
    except Exception as exc:
        # Whole-client failure (tests may stub _enqueue_derivative
        # to raise): every queued item fails retryably, none deleted.
        log_exception("derivative_invoke_failed", exc,
                      request_id=_request_id(), queued=len(queued))
        invoke_failures = {m.id: exc for m in queued}
    if not isinstance(invoke_failures, dict):
        invoke_failures = {}  # stubbed invoke returning None = ok
    if invoke_failures:
        for item in queued:
            if item.id not in invoke_failures:
                continue
            item.status = "failed"
            item.processing_error = (
                "Could not queue preview processing — please retry.")
            item.processing_error_code = "transient"
            item.reprocess_queued_at = None
            try:
                _save_fields("media", item, "status", "processing_error",
                             "processing_error_code",
                             "reprocess_queued_at")
            except Exception as exc:
                # Row stays 'processing' with its queue stamp; the
                # stale-processing path re-queues it later. The
                # failure is still reported for this call.
                log_exception("reprocess_fail_mark_failed", exc,
                              media_id=item.id)
            failures.append({"id": item.id, "filename": item.filename,
                             "error": item.processing_error})
        if len(invoke_failures) >= len(queued):
            return queued, failures, False
    return queued, failures, True


def _recently_queued(item, minutes=15):
    raw = getattr(item, "reprocess_queued_at", None)
    if not raw:
        return False
    try:
        queued = datetime.fromisoformat(str(raw))
    except ValueError:
        return False
    # Deterministic per-photo jitter (0-120s) spreads bulk retries
    # instead of releasing the whole batch in the same second.
    digest = hashlib.sha256(str(getattr(item, "id", "")).encode()).digest()
    jitter = timedelta(seconds=int.from_bytes(digest[:2], "big") % 121)
    return (datetime.now(timezone.utc).replace(tzinfo=None) - queued
            ) < timedelta(minutes=minutes) + jitter


def _is_stale_upload(item, minutes=10):
    """P-01: an 'uploaded' photo is only stuck once it is old
    enough that the S3-triggered worker should have finished.
    Fresh uploads are already being processed — re-queuing
    them caused duplicate Lambdas + attempt exhaustion."""
    if _recently_queued(item, minutes=minutes):
        return False
    raw = getattr(item, "reprocess_queued_at", None) or \
        getattr(item, "created_at", None)
    try:
        stamp = datetime.fromisoformat(str(raw))
    except (TypeError, ValueError):
        return True
    if stamp.tzinfo is not None:
        stamp = stamp.astimezone(timezone.utc).replace(tzinfo=None)
    return (datetime.now(timezone.utc).replace(tzinfo=None) - stamp
            ) >= timedelta(minutes=minutes)


@app.post("/api/admin/gallery-media/<media_id>/reprocess")
@admin_required("moments")
def reprocess_gallery_media(media_id):
    """Retry derivative generation for one photo (stuck uploaded /
    failed / ready-but-preview-missing)."""
    item = store().get_media(str(media_id))
    if item is None:
        return jsonify({"error": "Media not found."}), 404
    gallery = store().get_gallery(item.gallery_id)
    if _gallery_access(gallery) not in ("owner", "edit"):
        return jsonify({"error": "Not your gallery."}), 403
    limited = _rate_limit_hit_or_429(
        "media-reprocess", request.current_user.id, 300, 3600)
    if limited:
        return limited
    _done, failures, queued = _queue_reprocess([item], gallery)
    if failures:
        # 422, not 502: this is a known per-photo failure (missing
        # original / queue error) with a reason in the body, not a
        # gateway/Lambda failure. Returning 502 here (26 Dec 2026)
        # was indistinguishable in the browser console from the
        # old inline-generation gateway timeout.
        body = {"error": failures[0]["error"],
                "media": gallery_media_payload(item, admin=True),
                "reupload_files": _failed_reupload_entries(
                    gallery, [item])}
        return jsonify(body), 422
    if queued:
        return jsonify({"ok": True, "queued": True,
                        "media": gallery_media_payload(item, admin=True)}), 202
    return jsonify({"ok": True,
                    "media": gallery_media_payload(item, admin=True)})


@app.post("/api/admin/galleries/<gallery_id>/media/reprocess-failed")
@admin_required("moments")
def reprocess_failed_gallery_media(gallery_id):
    """Bulk retry failed/stuck media, one small batch per call.

    Body: {folder?: str, limit?: int<=50, exclude_ids?: [str]}.
    Async: items are queued to DerivativeFunction (202-style, admin
    polls media list) — never generated inline in the 29s API
    Lambda. Recently-queued processing items are skipped so the
    UI loop cannot double-queue. Returns queued media, immediate
    failures (missing original / queue error), remaining count."""
    gallery = _accessible_gallery_or_none(gallery_id)
    if gallery is None or _gallery_access(gallery) not in ("owner", "edit"):
        return jsonify({"error": "Not your gallery."}), 403
    limited = _rate_limit_hit_or_429(
        "media-reprocess-bulk", request.current_user.id, 240, 3600)
    if limited:
        return limited
    body = request.get_json(silent=True) or {}
    folder = body.get("folder")
    try:
        limit = max(1, min(50, int(body.get("limit") or 25)))
    except (TypeError, ValueError):
        limit = 25
    exclude = {str(x) for x in (body.get("exclude_ids") or [])[:2000]}
    # Light projection only: this endpoint selects a <=50 batch, so
    # reading every full media row of a large gallery on every
    # auto-retry call throttled the gallery GSI (live 503, 1 Jan
    # 2027, right after the logo-repair batches + 2.5s polling
    # started writing). Batch rows are re-fetched in full below.
    light_fields = ("filename", "folder", "media_type", "status",
                    "processing_attempts", "processing_error",
                    "processing_error_code", "quarantined",
                    "reprocess_queued_at")
    all_media = None
    for attempt in range(3):
        try:
            all_media = store().list_media_by_gallery(
                gallery.id, fields=light_fields)
            break
        except Exception as exc:
            if attempt == 2:
                log_exception("reprocess_media_fetch_failed", exc, request_id=_request_id(), gallery_id=gallery.id)
                resp = jsonify({
                    "error": "Photos are busy — please retry in a "
                             "few seconds.",
                    "code": "photos_busy", "retry_after": 5})
                resp.status_code = 503
                resp.headers["Retry-After"] = "5"
                return resp
            time.sleep(0.4 * (attempt + 1))
    all_media, removed = _partition_permanent_failed(gallery, all_media)
    # P-01: fresh 'uploaded' photos are already with the
    # S3-triggered worker; only stale ones are re-queued.
    failed = [m for m in all_media
              if ((m.status == "failed"
                   and not _is_permanent_failed(m))
                  or (m.status == "uploaded" and _is_stale_upload(m))
                  or (m.status == "processing"
                      and not _recently_queued(m)
                      and _is_stale_upload(m)))
              and (folder in (None, "", "All")
                   or (m.folder or "General") == folder)]
    todo = [m for m in failed if m.id not in exclude]
    # Full rows for the batch only (queue + payload need keys/logo
    # state); a row that vanished or flipped to deleting since the
    # light scan is dropped, never resurrected. Manual Logo OFF
    # (logo_override=none / wm_apply=False) rides along untouched —
    # reprocess regenerates exactly the photographer's choice.
    batch = []
    fetch_failed = 0
    for light in todo[:limit]:
        try:
            full = store().get_media(light.id)
        except Exception as exc:
            log_exception("reprocess_batch_fetch_failed", exc,
                          media_id=light.id)
            full = None
            fetch_failed += 1
        if full is not None and full.status != "deleting":
            batch.append(full)
    if todo and not batch and fetch_failed:
        resp = jsonify({
            "error": "Photos are busy — please retry in a few "
                     "seconds.",
            "code": "photos_busy", "retry_after": 5})
        resp.status_code = 503
        resp.headers["Retry-After"] = "5"
        return resp
    try:
        done, failures, queued = _queue_reprocess(batch, gallery)
        updated = [gallery_media_payload(m, admin=True) for m in batch]
        reupload = _failed_reupload_entries(gallery, all_media)
    except Exception as exc:
        # Truly unavailable (store/storage down mid-batch): one
        # clear retryable 503 the UI backs off on, never a bare
        # 500 the auto-retry loop reads as a hard stop.
        log_exception("reprocess_failed_unavailable", exc,
                      request_id=_request_id(), gallery_id=gallery.id)
        resp = jsonify({
            "error": "Photos are busy — please retry in a few "
                     "seconds.",
            "code": "photos_busy", "retry_after": 5})
        resp.status_code = 503
        resp.headers["Retry-After"] = "5"
        return resp
    remaining = len(todo) - len(todo[:limit])
    return jsonify({"ok": True, "queued": queued, "media": updated,
                    "failures": failures,
                    "processed": len(batch), "remaining": remaining,
                    "removed_filenames":[],
                    "reupload_files": reupload,
                    "failed_total": len(failed)}), (202 if queued else 200)


@app.delete("/api/admin/gallery-media/<media_id>")
@admin_required("moments")
def delete_gallery_media(media_id):
    item = store().get_media(str(media_id))
    if item is None:
        return jsonify({"error": "Media not found."}), 404
    gallery = store().get_gallery(item.gallery_id)
    if _gallery_access(gallery) not in ("owner", "edit"):
        return jsonify({"error": "Not your gallery."}), 403
    if not _delete_gallery_media_record(gallery, item):
        return jsonify({"ok": False, "error": "The file could not be "
                        "deleted from storage yet; please retry."}), 502
    remaining = [m for m in _gallery_media(gallery)
                 if m.status != "deleting"]
    return jsonify({
        "ok": True, "deleted_id": item.id, "gallery_id": gallery.id,
        "reupload_files": _failed_reupload_entries(gallery, remaining),
        **_gallery_count_fields(gallery, remaining)})


def _parse_upload_watermark(data, default_size=9, default_position="left"):
    """ve.ai-style upload panel choice
    {watermark:{apply,opacity,size,position}}.

    opacity is a percent 10-100 (stored as a fraction), size is
    percent of photo width 5-25, position is the bottom corner
    (left|right). Absent = apply ON at Logo Settings defaults, so
    older clients keep today's behaviour. Raises ValueError."""
    fallback_pos = default_position if default_position in ("left", "right") else "left"
    raw = data.get("watermark") if isinstance(data, dict) else None
    if raw is None:
        return {"apply": True, "size": float(default_size or 9),
                "opacity": gallery_s3.WATERMARK_OPACITY,
                "position": fallback_pos}
    if not isinstance(raw, dict):
        raise ValueError("watermark must be an object.")
    apply = raw.get("apply", True)
    if not isinstance(apply, bool):
        raise ValueError("watermark.apply must be true or false.")
    try:
        size = float(raw.get("size", default_size or 9))
        opacity_pct = float(raw.get("opacity", 85))
    except (TypeError, ValueError):
        raise ValueError("watermark size/opacity must be numbers.")
    if isinstance(raw.get("size"), bool) or isinstance(raw.get("opacity"), bool):
        raise ValueError("watermark size/opacity must be numbers.")
    if not gallery_s3.WATERMARK_SIZE_MIN <= size <= gallery_s3.WATERMARK_SIZE_MAX:
        raise ValueError(
            f"Logo size must be between {gallery_s3.WATERMARK_SIZE_MIN} "
            f"and {gallery_s3.WATERMARK_SIZE_MAX}.")
    if not 10 <= opacity_pct <= 100:
        raise ValueError("Logo opacity must be between 10 and 100.")
    if "position" in raw and not isinstance(raw.get("position"), str):
        raise ValueError("Logo position must be left or right.")
    position = _parse_wm_position(raw, fallback_pos)
    return {"apply": apply, "size": size, "opacity": opacity_pct / 100.0,
            "position": position}


def _parse_wm_position(data, current="left"):
    raw = data.get("position")
    pos = (raw.strip().lower() if isinstance(raw, str)
           else (current or "left"))
    if pos not in ("left", "right"):
        raise ValueError("Logo position must be left or right.")
    return pos


def _parse_logo_override(data, current=""):
    if "logo_override" not in data:
        return current or ""
    raw = data.get("logo_override")
    value = raw.strip().lower() if isinstance(raw, str) else "\x00"
    if value not in ("", "force", "none"):
        raise ValueError("logo_override must be force, none or empty.")
    return value


def _parse_wm_opacity(data, current=None):
    """Optional opacity percent 10-100 -> stored fraction."""
    if "opacity" not in data or data.get("opacity") is None:
        return current
    raw = data.get("opacity")
    if isinstance(raw, bool):
        raise ValueError("Logo opacity must be a number.")
    try:
        pct = float(raw)
    except (TypeError, ValueError):
        raise ValueError("Logo opacity must be a number.")
    if not 10 <= pct <= 100:
        raise ValueError("Logo opacity must be between 10 and 100.")
    return pct / 100.0


def _sync_wm_apply(item, override):
    """Album Logo ON/OFF and the upload-panel choice stay in sync:
    force -> apply True, none -> apply False, auto -> unchanged.
    Stored size/opacity are kept, so toggling ON reprints exactly
    what the upload panel chose."""
    if override == "force":
        item.wm_apply = True
    elif override == "none":
        item.wm_apply = False


def _parse_wm_size(data):
    size = data.get("size")
    if size is None:
        return None
    if isinstance(size, bool):
        raise ValueError("Logo size must be a number.")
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
    if item.status in ("processing", "uploaded"):
        # Manual toggle wins, but not mid-flight: racing the worker
        # could resurrect/overwrite derivatives. Retry when ready.
        return jsonify({"error": "Photo is still processing — "
                                 "try again in a moment."}), 409
    data = _json_body()
    try:
        size = _parse_wm_size(data) if "size" in data else item.wm_size
        position = _parse_wm_position(data, getattr(item, "wm_position", "left"))
        override = _parse_logo_override(data, getattr(item, "logo_override", ""))
        opacity = _parse_wm_opacity(data, getattr(item, "wm_opacity", None))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    old_size, old_pos = item.wm_size, getattr(item, "wm_position", "left")
    old_override = getattr(item, "logo_override", "")
    old_apply = getattr(item, "wm_apply", True)
    old_opacity = getattr(item, "wm_opacity", None)
    item.wm_size, item.wm_position = size, position
    item.logo_override = override
    item.wm_opacity = opacity
    _sync_wm_apply(item, override)
    try:
        variant = _generate_derivatives(item)
    except GalleryStorageError as exc:
        item.wm_size, item.wm_position = old_size, old_pos
        item.logo_override = old_override
        item.wm_apply, item.wm_opacity = old_apply, old_opacity
        return jsonify({"error": str(exc)}), 502
    if variant:
        item.wm_variant = variant
    item.status = "ready"
    item.processing_error = None
    _save_fields("media", item, "status", "processing_error",
                 "wm_variant", "wm_size", "wm_position", "logo_override",
                 "wm_apply", "wm_opacity",
                 "edit_json", "has_logo", "logo_score", "logo_position",
                 "logo_needs_review", "wm_printed", "wm_state_version",
                 "derivative_version", "s3_preview_key", "s3_full_key",
                 "width", "height",
                 "s3_thumb_key", "s3_preview_webp_key",
                     "s3_thumb_webp_key")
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
    if item.status in ("processing", "uploaded"):
        return jsonify({"error": "Photo is still processing — "
                                 "try again in a moment."}), 409
    data = _json_body()
    try:
        size = _parse_wm_size(data) if "size" in data else item.wm_size
        position = _parse_wm_position(
            data, getattr(item, "wm_position", "left")) \
            if "position" in data else (getattr(item, "wm_position", "left") or "left")
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    try:
        override = _parse_logo_override(data, getattr(item, "logo_override", ""))
        opacity = _parse_wm_opacity(data, getattr(item, "wm_opacity", None))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    if "edit" in data and not isinstance(data.get("edit"), dict):
        return jsonify({"error": "edit must be an object."}), 400
    edit = gallery_s3.normalize_edit(data.get("edit") or {})
    old = (item.edit_json, item.wm_size, item.wm_position,
           getattr(item, "logo_override", ""),
           getattr(item, "wm_apply", True),
           getattr(item, "wm_opacity", None))
    item.edit_json = json.dumps(edit)
    item.wm_size, item.wm_position = size, position
    item.logo_override = override
    item.wm_opacity = opacity
    _sync_wm_apply(item, override)
    try:
        variant = _generate_derivatives(item)
    except GalleryStorageError as exc:
        (item.edit_json, item.wm_size, item.wm_position,
         item.logo_override, item.wm_apply, item.wm_opacity) = old
        return jsonify({"error": str(exc)}), 502
    if variant:
        item.wm_variant = variant
    item.status = "ready"
    item.processing_error = None
    _save_fields("media", item, "status", "processing_error",
                 "wm_variant", "wm_size", "wm_position", "logo_override",
                 "wm_apply", "wm_opacity",
                 "edit_json", "has_logo", "logo_score", "logo_position",
                 "logo_needs_review", "wm_printed", "wm_state_version",
                 "derivative_version", "s3_preview_key", "s3_full_key",
                 "width", "height",
                 "s3_thumb_key", "s3_preview_webp_key",
                     "s3_thumb_webp_key")
    return jsonify({"media": gallery_media_payload(item, admin=True)})


@app.put("/api/admin/galleries/<gallery_id>/watermark")
@admin_required("moments")
def set_gallery_watermark(gallery_id):
    gallery = _own_gallery_or_none(gallery_id)
    if gallery is None:
        return jsonify({"error": "Not your gallery."}), 403
    limited = _rate_limit_hit_or_429(
        "gallery-watermark-all", request.current_user.id, 10, 3600)
    if limited:
        return limited
    data = _json_body()
    try:
        size = _parse_wm_size(data)
        position = _parse_wm_position(data)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    items = [m for m in _gallery_media(gallery) if m.media_type == "photo"]
    logos = _owner_logo_bytes(_gallery_owner(gallery))
    updated, errors = 0, []
    for item in items:
        old_size, old_pos = item.wm_size, getattr(item, "wm_position", "left")
        item.wm_size, item.wm_position = size, position
        try:
            variant = _generate_derivatives(item, gallery=gallery, logos=logos)
        except GalleryStorageError as exc:
            item.wm_size, item.wm_position = old_size, old_pos
            errors.append(f"{item.filename}: {exc}")
            continue
        if variant:
            item.wm_variant = variant
        item.status = "ready"
        _save_fields("media", item, "status", "wm_variant", "wm_size",
                     "wm_position", "has_logo", "logo_score", "logo_position",
                 "logo_needs_review", "wm_printed", "wm_state_version",
                 "derivative_version", "s3_preview_key", "s3_full_key",
                 "width", "height",
                     "s3_thumb_key", "s3_preview_webp_key",
                     "s3_thumb_webp_key")
        updated += 1
    payload = {
        # One page only; frontend refreshes (paginated) for the rest.
        "media": [gallery_media_payload(p, admin=True)
                  for p in items[:MEDIA_PAGE_LIMIT]],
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


def _delete_gallery_media_files(item) -> bool:
    """True when every object/version is gone (or storage is
    unconfigured in local dev, where there is nothing to delete)."""
    if not gallery_s3.configured():
        return True
    return gallery_s3.delete_media(
        [item.s3_key, item.s3_preview_key, item.s3_full_key,
         getattr(item, "s3_thumb_key", None)
         or gallery_s3.thumb_key_for_preview(item.s3_preview_key),
         getattr(item, "s3_preview_webp_key", None),
         getattr(item, "s3_thumb_webp_key", None)])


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
    media = [m for m in media if m.status != "deleting"]
    counts = _media_counts(media)
    return {
        # Admin primary count = all rows; guest public count is
        # computed separately as ready-only in event_public.
        "photos": counts["total"],
        "photos_deliverable": counts["deliverable"],
        "photos_processing": counts["processing"],
        "photos_failed_media": counts["failed"],
        "photos_quarantined": counts["quarantined"],
        "counts": counts,
        "photos_ready": len([m for m in media
                             if m.status == "ready"
                             and not _is_quarantined(m)]),
        "photos_indexed": len([m for m in media
                               if m.index_status == "indexed"
                               and not _is_quarantined(m)]),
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


def _event_cover_media(event, media=None):
    """Chosen cover photo, else the oldest ready photo (stable)."""
    items = _event_media(event) if media is None else media
    cover_id = getattr(event, "cover_media_id", None)
    if cover_id:
        for m in items:
            if m.id == cover_id and not _is_quarantined(m) \
                    and (m.status or "ready") == "ready":
                return m
    ready = [m for m in items
             if not _is_quarantined(m)
             and (m.status or "ready") == "ready" and m.s3_preview_key]
    return ready[-1] if ready else None


def _event_cover_url(event, media=None):
    cover = _event_cover_media(event, media)
    if cover is None:
        return None
    return gallery_s3.presigned_url(cover.s3_preview_key) or None


def event_payload(event, media=None) -> dict:
    media = _event_media(event) if media is None else media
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
        # Events have no collaborators: payload is owner-only, and
        # the stored value is encrypted at rest.
        "pin_display": _owner_pin_display(event, "pin_display", "events"),
        "pin_required": event.pin_required,
        "search_cap": event.search_cap,
        "search_count": event.search_count or 0,
        "incorrect_pin_attempts": int(
            getattr(event, "incorrect_pin_attempts", 0) or 0),
        "retention_days": event.retention_days,
        "expires_at": event.expires_at,
        "cover_media_id": getattr(event, "cover_media_id", None),
        "cover_url": _event_cover_url(event, media),
        "is_online": bool(getattr(event, "is_online", True)),
        "status": event.status,
        "delete_total": int(getattr(event, "delete_total", 0) or 0),
        "delete_done": int(getattr(event, "delete_done", 0) or 0),
        "created_at": event.created_at,
        "photo_count": len([m for m in media
                             if m.status != "deleting"]),
        "counts": _media_counts(
            [m for m in media if m.status != "deleting"]),
        "stats": _event_stats(event, media),
    }


def event_media_payload(item, similarity=None) -> dict:
    """Presigned preview/full only — clean originals are never exposed."""
    preview_url = full_url = download_url = ""
    thumb_url = thumb_webp_url = display_webp_url = ""
    if item.status == "ready" and not _is_quarantined(item):
        preview_url = gallery_s3.presigned_url(item.s3_preview_key) or ""
        thumb_url = gallery_s3.presigned_url(
            getattr(item, "s3_thumb_key", None)) or preview_url
        display_webp_url = gallery_s3.presigned_url(
            getattr(item, "s3_preview_webp_key", None)) or ""
        thumb_webp_url = gallery_s3.presigned_url(
            getattr(item, "s3_thumb_webp_key", None)) or ""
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
        "thumb_url": thumb_url,
        "thumb_webp_url": thumb_webp_url,
        "display_webp_url": display_webp_url,
        "full_url": full_url,
        "url": full_url,
        "download_url": download_url,
        "quarantined": _is_quarantined(item),
        "created_at": item.created_at,
    }
    # Similarity scores are not exposed to guests (biometric detail
    # with no guest use); ordering already conveys best-first.
    return payload


def _own_event_or_none(event_id):
    event = store().get_event(str(event_id))
    if event is None or event.admin_id != request.current_user.id:
        return None
    return event


def _parse_event_int(data, field, default, lo, hi):
    value = data.get(field, default)
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValueError(f"{field} must be a whole number.")
    try:
        value = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field} must be a whole number.")
    if value < lo or value > hi:
        raise ValueError(f"{field} must be between {lo} and {hi}.")
    return value


def _apply_event_pin(event, data, creating=False):
    """PIN switch. NEW events are PIN-on by default (H1: the link/QR
    alone must not be enough to harvest another guest's photos):
    creating without a pin auto-generates one (shown to the owner in
    pin_display, shareable in the invite text); pin_enabled=false at
    create is the explicit opt-out. Existing events are untouched
    unless pin/pin_enabled is sent; pin_enabled=false clears it."""
    if "pin" in data and not isinstance(
            data.get("pin"), (str, int, type(None))):
        raise ValueError("The event PIN must be exactly 4 digits.")
    if "pin_enabled" in data and _bool_value(data, "pin_enabled") is None:
        raise ValueError("pin_enabled must be true or false.")
    pin = data.get("pin")
    if "pin_enabled" in data and not data["pin_enabled"]:
        event.clear_pin()
        return
    if pin:
        pin = str(pin).strip()
        if not re.fullmatch(r"\d{4}", pin):
            raise ValueError("The event PIN must be exactly 4 digits.")
        event.set_pin(pin)
    elif creating or data.get("pin_enabled"):
        if not event.has_pin:
            # Auto-generate (never a guessable default like 1234).
            event.set_pin(f"{secrets.randbelow(10000):04d}")


@app.post("/api/admin/events")
@app.post("/api/events")
@admin_required("events")
def create_event():
    data = _json_body()
    name = _str_value(data, "name", 121)
    if not name:
        return jsonify({"error": "Please enter the event name."}), 400
    if len(name) > 120:
        return jsonify({"error": "That name is too long."}), 400
    try:
        search_cap = _parse_event_int(
            data, "search_cap", app.config["EVENTS_SEARCH_CAP_DEFAULT"],
            1, 20000)
        retention_days = _parse_event_int(
            data, "retention_days",
            app.config["EVENTS_RETENTION_DAYS_DEFAULT"], 1, 365)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    event_date, error = _parse_date_field(
        data.get("event_date"), "event_date", default_today=True)
    if error:
        return jsonify({"error": error}), 400
    if len(store().list_events_by_admin(
            request.current_user.id)) >= MAX_EVENTS_PER_ADMIN:
        return jsonify({"error": "Event limit reached for this "
                                 "account. Delete an old event first."}), 429
    event = Event(
        name=name, slug=make_event_slug(name),
        admin_id=request.current_user.id,
        event_date=event_date,
        search_cap=search_cap, retention_days=retention_days,
    )
    try:
        _apply_event_pin(event, data, creating=True)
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
    if events_service.is_expired(event):
        return jsonify({"error": "This event has expired and is "
                                 "being deleted."}), 410
    data = _json_body()
    _before = {f: getattr(event, f, None) for f in (
        "name", "event_date", "search_cap", "retention_days",
        "expires_at", "pin_enabled", "pin_hash", "pin_display",
        "pin_version", "cover_media_id", "is_online")}
    try:
        if "name" in data:
            name = _str_value(data, "name", 121)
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
                data, "search_cap", event.search_cap, 1, 20000)
        if "retention_days" in data:
            event.retention_days = _parse_event_int(
                data, "retention_days", event.retention_days, 1, 365)
        if "retention_days" in data:
            event.expires_at = events_service.expiry_iso(
                event.created_at, event.retention_days)
        if "cover_media_id" in data:
            cover_id = data.get("cover_media_id")
            if cover_id in (None, ""):
                event.cover_media_id = None
            else:
                cover = store().get_event_media(str(cover_id))
                if cover is None or cover.event_id != event.id:
                    return jsonify(
                        {"error": "That photo is not in this event."}), 400
                event.cover_media_id = cover.id
        if "is_online" in data:
            if _bool_value(data, "is_online") is None:
                return jsonify(
                    {"error": "is_online must be true or false."}), 400
            event.is_online = data["is_online"]
        if "pin" in data or "pin_enabled" in data:
            _apply_event_pin(event, data)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    _changed = [f for f, old in _before.items()
                if getattr(event, f, None) != old]
    if _changed:
        _save_fields("events", event, *_changed)
    return jsonify({"event": event_payload(event)})


@app.post("/api/admin/events/<event_id>/unlock-reset")
@admin_required("events")
def reset_event_lockout(event_id):
    """Owner manual unlock after a global wrong-PIN lockout."""
    event = _own_event_or_none(event_id)
    if event is None:
        return jsonify({"error": "Not your event."}), 403
    _clear_global_lockout("event-pin", event.slug)
    return jsonify({"ok": True})


@app.delete("/api/admin/events/<event_id>")
@app.delete("/api/events/<event_id>")
@admin_required("events")
def delete_event(event_id):
    """Async fast delete: tombstone + 202, DerivativeFunction
    purges Rekognition collection, S3 versions and rows in
    parallel batches. Idempotent repeat re-queues."""
    event = store().get_event(str(event_id))
    if event is None:
        return jsonify({"ok": True, "deleted": True,
                        "already_deleted": True}), 200
    if event.admin_id != request.current_user.id:
        return jsonify({"error": "Not your event."}), 403
    items = _event_media(event)
    first = getattr(event, "status", "active") != "deleting"
    total = max(int(getattr(event, "delete_total", 0) or 0), len(items))
    event.status = "deleting"
    event.is_online = False
    if first:
        event.pin_version = int(
            getattr(event, "pin_version", 0) or 0) + 1
        event.delete_requested_at = _now_iso()
    event.delete_total = total
    event.delete_done = max(0, total - len(items))
    _save_fields("events", event, "status", "is_online", "pin_version",
                 "delete_requested_at", "delete_total", "delete_done")
    queued, inline = _queue_purge("event", event.id)
    remaining = 0 if inline and inline.get("deleted") else len(items)
    return jsonify({"ok": True, "deleting": True, "queued": queued,
                    "deleted": bool(inline and inline.get("deleted")),
                    "event_id": event.id, "slug": event.slug,
                    "media_deleted": (inline or {}).get("media_deleted", 0),
                    "collection_deleted": bool(
                        (inline or {}).get("collection_deleted")),
                    **_delete_progress(total, remaining)}), 202


@app.get("/api/admin/events/<event_id>/delete-status")
@app.get("/api/events/<event_id>/delete-status")
@admin_required("events")
def event_delete_status(event_id):
    event = _own_event_or_none(event_id)
    if event is None:
        return jsonify({"ok": True, "deleted": True,
                        "remaining": 0, "percent": 100})
    remaining = len(_event_media(event))
    return jsonify({"ok": True,
                    "deleting": getattr(event, "status", "") == "deleting",
                    "deleted": False,
                    **_delete_progress(
                        getattr(event, "delete_total", 0) or remaining,
                        remaining)})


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
    limited = _rate_limit_hit_or_429(
        "event-qr", request.current_user.id, 120, 3600)
    if limited:
        return limited
    img = qrcode.make(_event_share_url(event), box_size=10, border=2)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return send_file(buf, mimetype="image/png",
                     download_name=f"{event.slug}-event-qr.png")


@app.post("/api/admin/events/<event_id>/media/duplicate-check")
@app.post("/api/events/<event_id>/media/duplicate-check")
@admin_required("events")
def duplicate_check_event_media(event_id):
    event = _own_event_or_none(event_id)
    if event is None:
        return jsonify({"error": "Not your event."}), 403
    if events_service.is_expired(event):
        return jsonify({"error": "This event has expired and is "
                                 "being deleted."}), 410
    data = _json_body()
    files = data.get("files")
    if not isinstance(files, list) or not files:
        return jsonify({"error": "No files received."}), 400
    if len(files) > MAX_PRESIGN_FILES:
        return jsonify({"error": f"Too many files at once (max {MAX_PRESIGN_FILES})."}), 400
    limited = _rate_limit_hit_or_429(
        "duplicate-check", request.current_user.id, 600, 3600)
    if limited:
        return limited
    return jsonify(_duplicate_check_response(
        "event_media", _event_media(event), files,
        data.get("preview_limit", DUPLICATE_PREVIEW_LIMIT)))



@app.get("/api/admin/events/<event_id>/duplicates")
@app.get("/api/events/<event_id>/duplicates")
@admin_required("events")
def duplicate_report_event(event_id):
    event = _own_event_or_none(event_id)
    if event is None:
        return jsonify({"error": "Not your event."}), 403
    limited = _rate_limit_hit_or_429(
        "duplicate-report", request.current_user.id, 600, 3600)
    if limited:
        return limited
    return jsonify(_duplicate_report_response(
        "event_media", event, _event_media(event),
        request.args.get("limit", DUPLICATE_REPORT_GROUP_LIMIT),
        request.args.get("offset", 0)))


@app.post("/api/admin/events/<event_id>/duplicates/dismiss")
@app.post("/api/events/<event_id>/duplicates/dismiss")
@admin_required("events")
def dismiss_duplicate_event(event_id):
    event = _own_event_or_none(event_id)
    if event is None:
        return jsonify({"error": "Not your event."}), 403
    report, error = _dismiss_duplicate_group(
        "event_media", event, _event_media(event),
        _json_body().get("signature"))
    if error:
        return jsonify({"error": error[0]}), error[1]
    return jsonify(report)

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
    if events_service.is_expired(event):
        return jsonify({"error": "This event has expired and is "
                                 "being deleted."}), 410
    if not gallery_s3.configured():
        return jsonify({"error": "S3 storage is not configured (S3_BUCKET)."}), 503
    data = _json_body()
    files = data.get("files")
    if not isinstance(files, list) or not files:
        return jsonify({"error": "No files received."}), 400
    if len(files) > MAX_PRESIGN_FILES:
        return jsonify({"error": f"Too many files at once (max {MAX_PRESIGN_FILES})."}), 400
    limited = _presign_throttled(len(files))
    if limited:
        return limited
    existing = _event_media(event)
    deleted = set(_cleanup_stale_processing(
        existing, store().delete_event_media))
    if deleted:
        existing = [m for m in existing if m.id not in deleted]
    # Upload first: duplicate report runs after processing.
    quota = _quota_error(
        existing, len(files),
        sum(_declared_size(f) for f in files if isinstance(f, dict)),
        MAX_MEDIA_PER_EVENT, MAX_EVENT_BYTES)
    if quota:
        return jsonify({"error": quota}), 413
    try:
        wm_choice = _parse_upload_watermark(data, 9)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    uploads, errors = [], []
    seen_indexes = set()
    for position, entry in enumerate(files):
        if not isinstance(entry, dict):
            errors.append("Invalid file entry.")
            continue
        client_index = _client_index(entry, position)
        raw_name = entry.get("filename")
        if client_index is None or client_index in seen_indexes:
            errors.append(
                f"{str(raw_name)[:80]}: invalid or duplicate "
                "client_index.")
            continue
        seen_indexes.add(client_index)
        filename = secure_filename(raw_name) if isinstance(raw_name, str) else ""
        ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        if ext not in events_service.EVENT_IMAGE_EXTS:
            errors.append(
                f"{str(raw_name)[:80]}: event photos must be JPEG or PNG "
                "(face search cannot index other formats).")
            continue
        size = _declared_size(entry)
        if size <= 0 or size > MAX_PHOTO_MB * 1024 * 1024:
            errors.append(
                f"{filename}: file size missing or over {MAX_PHOTO_MB} MB.")
            continue
        content_type = gallery_s3.content_type_for(filename)
        if content_type is None:
            errors.append(f"{filename}: unsupported file type.")
            continue
        content_sha256, perceptual_hash = _entry_hashes(entry)
        item = EventMedia(
            event_id=event.id, filename=filename,
            status="processing", size_bytes=size,
            content_sha256=content_sha256,
            perceptual_hash=perceptual_hash,
            duplicate_confirmed=False,
            wm_size=wm_choice["size"], wm_position=wm_choice["position"],
            wm_apply=wm_choice["apply"],
            wm_opacity=wm_choice["opacity"])
        keys = events_service.build_event_keys(item.id, filename, event.slug)
        item.s3_key = keys["s3_key"]
        item.s3_preview_key = keys["s3_preview_key"]
        item.s3_full_key = keys["s3_full_key"]
        item.s3_thumb_key = keys.get("s3_thumb_key")
        item.s3_preview_webp_key = keys.get("s3_preview_webp_key")
        item.s3_thumb_webp_key = keys.get("s3_thumb_webp_key")
        item.s3_preview_webp_key = keys.get("s3_preview_webp_key")
        item.s3_thumb_webp_key = keys.get("s3_thumb_webp_key")
        upload = _upload_payload(
            item, filename, content_type, client_index)
        if not upload:
            errors.append(f"{filename}: could not create upload URL.")
            continue
        store().put_event_media(item)
        uploads.append(upload)
    return jsonify({"uploads": uploads, "errors": errors}), \
        (201 if uploads else 400)


@app.post(
    "/api/admin/events/<event_id>/media/<media_id>/refresh-upload")
@app.post("/api/events/<event_id>/media/<media_id>/refresh-upload")
@admin_required("events")
def refresh_event_upload(event_id, media_id):
    """M-11: fresh presigned PUT for the same processing record."""
    event = _own_event_or_none(event_id)
    if event is None:
        return jsonify({"error": "Not your event."}), 403
    if events_service.is_expired(event):
        return jsonify({"error": "This event has expired and is "
                                 "being deleted."}), 410
    if not gallery_s3.configured():
        return jsonify({"error": "S3 storage is not configured (S3_BUCKET)."}), 503
    limited = _presign_throttled(1)
    if limited:
        return limited
    item = store().get_event_media(str(media_id))
    if item is None or item.event_id != event.id:
        return jsonify({"error": "Media not found."}), 404
    checked, status = _refresh_upload_error(item, "photo")
    if status:
        return jsonify({"error": checked}), status
    filename, content_type = checked
    data = _json_body()
    client_index = _client_index(data, None) \
        if "client_index" in data else None
    upload = _upload_payload(item, filename, content_type, client_index)
    if not upload:
        return jsonify({"error": "Could not create upload URL."}), 503
    return jsonify({"upload": upload})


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
    if events_service.is_expired(event):
        return jsonify({"error": "This event has expired and is "
                                 "being deleted."}), 410
    limited = _rate_limit_hit_or_429(
        "event-complete", request.current_user.id, 600, 3600)
    if limited:
        return limited
    data = _json_body()
    media_ids = _id_list(data, cap=MAX_PRESIGN_FILES)
    if not media_ids:
        return jsonify({"error": "No media_ids received."}), 400
    sync = os.environ.get("DERIVATIVES_SYNC") == "1" or \
        os.environ.get("EVENTS_PROCESS_SYNC") == "1"
    saved, errors = [], []
    candidates = []
    for media_id in media_ids:
        item = store().get_event_media(media_id)
        candidates.append((media_id, item))
    validations = _validate_complete_items(
        [item for _mid, item in candidates
         if item is not None and item.event_id == event.id
         and item.status != "deleting"],
        lambda item: "photo")
    for media_id, item in candidates:
        if item is None or item.event_id != event.id:
            errors.append(f"{media_id}: deleted — upload discarded.")
            continue
        if item.status == "deleting":
            errors.append(f"{item.filename}: deleted — upload discarded.")
            continue
        ok, why, actual_sha, actual_phash = validations[item.id]
        if actual_sha:
            item.content_sha256 = actual_sha
        if actual_phash:
            item.perceptual_hash = actual_phash
        if not ok:
            if "not found" not in why and \
                    "could not be verified yet" not in why:
                # C-01: keep original + row; explicit delete only.
                item.status = "failed"
                item.index_status = "failed"
                item.index_error = f"Upload rejected: {why}"
                item.processing_error = f"Upload rejected: {why}"
                item.processing_error_code = "upload_rejected"
                item.quarantined = True
                _save_fields("event_media", item, "status",
                             "index_status", "index_error",
                             "processing_error",
                             "processing_error_code", "quarantined",
                             "content_sha256", "perceptual_hash")
            errors.append(f"{item.filename}: {why}")
            continue
        if item.status == "processing":
            item.status = "uploaded"
            if not _save_fields(
                    "event_media", item, "status", "content_sha256",
                    "perceptual_hash",
                    expected={"status": "processing"}):
                fresh = store().get_event_media(media_id)
                if fresh is None or fresh.status == "deleting":
                    errors.append(
                        f"{item.filename}: deleted — upload discarded.")
                    continue
                item = fresh
        if sync and item.status in ("processing", "uploaded"):
            try:
                events_service.process_event_media(store(), event, item)
            except GalleryStorageError as exc:
                errors.append(f"{item.filename}: {exc}")
        if item.status == "deleting":
            errors.append(f"{item.filename}: deleted — upload discarded.")
            continue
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
    items = [m for m in _event_media(event) if m.status != "deleting"]
    page, pagination = _paginate(items)
    return jsonify({
        "media": [event_media_payload(p) for p in page],
        "pagination": pagination,
        "counts": _media_counts(items),
        "join_url": _event_url(event),
        "stats": _event_stats(event, items),
    })


@app.post("/api/admin/events/<event_id>/media/<media_id>/reindex")
@admin_required("events")
def reindex_event_media(event_id, media_id):
    event = _own_event_or_none(event_id)
    if event is None:
        return jsonify({"error": "Not your event."}), 403
    if events_service.is_expired(event):
        return jsonify({"error": "This event has expired and is "
                                 "being deleted."}), 410
    # Cooldown: reindex is a paid Rekognition call + full derivative
    # regeneration; 6/hr/photo and 120/hr/admin bound loop abuse.
    limited = _rate_limit_hit_or_429(
        "event-reindex-media", str(media_id), 6, 3600) or \
        _rate_limit_hit_or_429(
            "event-reindex", request.current_user.id, 120, 3600)
    if limited:
        return limited
    item = store().get_event_media(str(media_id))
    if item is None or item.event_id != event.id:
        return jsonify({"error": "That photo is not in this event."}), 400
    try:
        events_service.process_event_media(
            store(), event, item, force_reindex=True)
    except GalleryStorageError as exc:
        return jsonify({"error": str(exc)}), 502
    return jsonify({"media": event_media_payload(item)})


@app.post("/api/admin/events/<event_id>/media/reindex-failed")
@admin_required("events")
def reindex_failed_event_media(event_id):
    """Bulk-retry face indexing for index_status=failed photos.

    Mirrors gallery reprocess-failed: one small batch per call
    (body {limit<=50, exclude_ids}), queued to DerivativeFunction
    when configured (202; admin polls stats/media), inline only
    as the local/no-Lambda fallback. Rows are claimed
    failed -> pending before enqueue so a UI loop cannot
    double-queue (and double-index) the same photo; a failed
    enqueue reverts the claim. Indexing failure itself stays
    status=ready + index_status=failed — guests keep the photo,
    it just does not match searches until reindexed."""
    event = _own_event_or_none(event_id)
    if event is None:
        return jsonify({"error": "Not your event."}), 403
    if events_service.is_expired(event):
        return jsonify({"error": "This event has expired and is "
                                 "being deleted."}), 410
    limited = _rate_limit_hit_or_429(
        "event-reindex-bulk", request.current_user.id, 240, 3600)
    if limited:
        return limited
    body = request.get_json(silent=True) or {}
    try:
        limit = max(1, min(50, int(body.get("limit") or 25)))
    except (TypeError, ValueError):
        limit = 25
    exclude = {str(x) for x in (body.get("exclude_ids") or [])[:2000]}
    failed = [m for m in _event_media(event)
              if m.index_status == "failed" and m.status != "deleting"]
    todo = [m for m in failed if m.id not in exclude]
    batch = []
    for item in todo[:limit]:
        # Explicit value (not _save_fields/getattr): the claim must
        # compare against the stored "failed", not a mutated copy.
        if store().update_fields(
                "event_media", item.id, {"index_status": "pending"},
                expected={"index_status": "failed"}):
            item.index_status = "pending"
            batch.append(item)
    remaining = len(todo) - len(batch)
    if not batch:
        return jsonify({"ok": True, "queued": False, "processed": 0,
                        "remaining": remaining,
                        "failed_total": len(failed)}), 200
    if os.environ.get("DERIVATIVE_FUNCTION_NAME"):
        try:
            _invoke_derivative_payload({"reindex_event_media": [
                {"event_id": event.id, "media_id": m.id} for m in batch]})
        except Exception as exc:
            log_exception("event_bulk_reindex_enqueue_failed", exc,
                          request_id=_request_id(), event_id=event.id)
            for item in batch:  # revert claim; still retryable
                if store().update_fields(
                        "event_media", item.id,
                        {"index_status": "failed"},
                        expected={"index_status": "pending"}):
                    item.index_status = "failed"
            return jsonify({"error": "Could not queue face indexing "
                                     "— please retry."}), 502
        return jsonify({"ok": True, "queued": True,
                        "processed": len(batch),
                        "media_ids": [m.id for m in batch],
                        "remaining": remaining,
                        "failed_total": len(failed)}), 202
    failures = []
    for item in batch:
        try:
            events_service.process_event_media(
                store(), event, item, force_reindex=True)
        except GalleryStorageError as exc:
            failures.append({"id": item.id, "filename": item.filename,
                             "error": str(exc)})
    return jsonify({"ok": True, "queued": False,
                    "processed": len(batch), "failures": failures,
                    "media": [event_media_payload(m) for m in batch],
                    "remaining": remaining,
                    "failed_total": len(failed)}), 200


@app.delete("/api/admin/event-media/<media_id>")
@admin_required("events")
def delete_event_media(media_id):
    item = store().get_event_media(str(media_id))
    if item is None:
        return jsonify({"error": "Media not found."}), 404
    event = store().get_event(item.event_id)
    if event is None or event.admin_id != request.current_user.id:
        return jsonify({"error": "Not your event."}), 403
    claimed, original, ok = _tombstone_media("event_media", item)
    if claimed is None:
        return jsonify({"ok": True, "deleted_id": item.id,
                        "stats": _event_stats(event),
                        "counts": _media_counts(_event_media(event))})
    if not ok:
        return jsonify({"ok": False, "error": "The photo is busy "
                        "processing; please retry delete."}), 409
    if not events_service.delete_faces(
            event.collection_id, claimed.face_ids):
        _restore_tombstoned_media("event_media", claimed, original)
        return jsonify({"ok": False, "error": "Face data could not "
                        "be deleted yet; please retry."}), 502
    if gallery_s3.configured() and not gallery_s3.delete_media(
            [claimed.s3_key, claimed.s3_preview_key,
             claimed.s3_full_key,
             getattr(claimed, "s3_thumb_key", None),
             getattr(claimed, "s3_preview_webp_key", None),
             getattr(claimed, "s3_thumb_webp_key", None)]):
        _restore_tombstoned_media("event_media", claimed, original)
        return jsonify({"ok": False, "error": "The file could not "
                        "be deleted from storage yet; please retry."}), 502
    if getattr(event, "cover_media_id", None) == claimed.id:
        event.cover_media_id = None
        _save_fields("events", event, "cover_media_id")
    store().delete_event_media(claimed.id)
    remaining = [m for m in _event_media(event)
                 if m.status != "deleting"]
    return jsonify({"ok": True, "deleted_id": claimed.id,
                    "event_id": event.id,
                    "photo_count": len(remaining),
                    "counts": _media_counts(remaining),
                    "stats": _event_stats(event, remaining)})


# ------------------------------------------------- guest events (no signup)
def make_event_token(event) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "type": "event",
        "event": event.slug,
        "tv": int(getattr(event, "pin_version", 0) or 0),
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
    if data.get("type") != "event" or data.get("event") != event.slug:
        return False
    try:
        tv = int(data.get("tv", 0))
    except (TypeError, ValueError):
        return False
    return tv == int(getattr(event, "pin_version", 0) or 0)


def _guest_event_or_error(slug, allow_offline=False):
    event = store().get_event_by_slug(slug.strip().lower())
    if event is None:
        return None, (jsonify({"error": "Event not found"}), 404)
    if not allow_offline and not getattr(event, "is_online", True):
        return None, (jsonify(
            {"error": "This event is currently offline. "
                      "Ask your photographer for help.",
             "code": "event_offline"}), 403)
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
    limited = _rate_limit_hit_or_429("event-share", event.slug, 120, 3600)
    if limited:
        return limited
    if events_service.is_expired(event):
        return _share_page(
            "Dknott Photography",
            "This event has expired. Ask your photographer for help.",
            _event_share_url(event),
            f"{_public_base()}/api/events/{event.slug}/share.jpg",
            _event_url(event))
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
    limited = _rate_limit_hit_or_429(
        "event-share-img", event.slug, 120, 3600)
    if limited:
        return limited
    if events_service.is_expired(event) or not getattr(event, "is_online", True):
        # Expired/offline only: branded card, no event photo leak.
        return _share_image_response(None)
    # Chosen cover (else oldest ready), watermarked preview only,
    # even when a PIN protects entry — DP on share link.
    cover = _event_cover_media(event)
    return _share_image_response(
        cover.s3_preview_key if cover else None)


@app.get("/api/events/<slug>")
def event_public(slug):
    event, error = _guest_event_or_error(slug, allow_offline=True)
    if error:
        return error
    limited = _rate_limit_hit_or_429("event-public", event.slug, 600, 3600)
    if limited:
        return limited
    media = _event_media(event)
    lock = (_pin_lock_status("event-pin", event.slug)
            if event.pin_required and not _event_token_ok(event) else
            {"locked": False, "retry_after": 0, "retry_until": None})
    return jsonify({"event": {
        "name": event.name,
        "slug": event.slug,
        "event_date": _effective_date(event.event_date, event.created_at),
        "pin_required": event.pin_required,
        "photo_count": len([m for m in media
                            if m.status == "ready"
                            and not _is_quarantined(m)]),
        "retention_days": event.retention_days,
        "expires_at": event.expires_at,
        "is_online": bool(getattr(event, "is_online", True)),
        # No cover_url here: public info exposes no media URLs.
        # Guests load the DP via stable share.jpg (same as WhatsApp).
        **lock,
    }, **lock})


@app.post("/api/events/<slug>/unlock")
def event_unlock(slug):
    event, error = _guest_event_or_error(slug)
    if error:
        return error
    if not event.pin_required:
        return jsonify({"pin_required": False, "token": None,
                        "event": {"name": event.name, "slug": event.slug}})
    locked, reservation = _reserve_attempt("event-pin", event.slug)
    if locked:
        return locked
    data = _json_body()
    pin = _str_value(data, "pin", 32) or _str_value(data, "passcode", 32)
    pin_ok, pin_migrate = pin_hash_status(event.pin_hash, pin)
    if not pin_ok:
        locked = _attempt_failed(reservation)
        _bump_event_counter(event, "incorrect_pin_attempts")
        if locked:
            return locked
        return jsonify({"error": "Wrong PIN — ask your photographer "
                                 "for the event PIN."}), 401
    if pin_migrate:
        try:
            event.rehash_pin(pin)
            _save_fields("events", event, "pin_hash")
        except Exception:
            pass
    _attempt_succeeded(reservation)
    return jsonify({
        "pin_required": True,
        "token": make_event_token(event),
        "expires_in_hours": app.config["EVENT_TOKEN_TTL_HOURS"],
        "event": {"name": event.name, "slug": event.slug},
    })


@app.post("/api/events/<slug>/search")
def event_search(slug):
    """Selfie -> only-my-photos. Multipart field `selfie` (JPEG/PNG),
    or JSON {selfie_base64}. PIN (when enabled) via X-Event-Pin
    header (preferred: verified BEFORE the selfie body is read),
    Bearer token from /unlock, or legacy form/JSON `pin`. The selfie
    is held in memory for the Rekognition call only — never stored.

    Honest limit (H1): the server cannot verify the selfie is live /
    of the submitter. Mitigations: PIN on by default for new events,
    match cap, per-IP + per-event search rates, audit log below.
    """
    event, error = _guest_event_or_error(slug)
    if error:
        return error

    def verify_pin(supplied_pin):
        """(error_response_or_None). Valid guest token bypasses the
        PIN lockout entirely, so a wrong-PIN flood cannot lock out
        guests who already unlocked (M4)."""
        if not event.pin_required or _event_token_ok(event):
            return None
        if not supplied_pin:
            return jsonify({"error": "This event needs its PIN.",
                            "pin_required": True}), 401
        locked, reservation = _reserve_attempt("event-pin", event.slug)
        if locked:
            return locked
        pin_ok, pin_migrate = pin_hash_status(
            event.pin_hash, str(supplied_pin).strip())
        if not pin_ok:
            locked = _attempt_failed(reservation)
            _bump_event_counter(event, "incorrect_pin_attempts")
            if locked:
                return locked
            return jsonify({"error": "This event needs its PIN.",
                            "pin_required": True}), 401
        if pin_migrate:
            try:
                event.rehash_pin(str(supplied_pin).strip())
                _save_fields("events", event, "pin_hash")
            except Exception:
                pass
        _attempt_succeeded(reservation)
        return None

    header_pin = (request.headers.get("X-Event-Pin") or "")[:32] or None
    # PIN/rate gate before parsing the selfie body when the PIN came
    # via header/token (the current frontend sends the header).
    pin_verified = False
    if event.pin_required and (header_pin or _event_token_ok(event)):
        err = verify_pin(header_pin)
        if err:
            return err
        pin_verified = True

    selfie_bytes = None
    supplied_pin = header_pin
    for field in ("selfie", "photo", "image", "file"):
        upload = request.files.get(field)
        if upload is not None and upload.filename:
            # Bounded read: never pull an unbounded upload into memory.
            selfie_bytes = upload.read(
                events_service.SELFIE_MAX_BYTES + 1)
            break
    if selfie_bytes is None and request.is_json:
        import base64

        data = _json_body()
        supplied_pin = supplied_pin or _str_value(data, "pin", 32) \
            or _str_value(data, "passcode", 32) or None
        encoded = data.get("selfie_base64")
        encoded = encoded if isinstance(encoded, str) else ""
        if len(encoded) > 8 * 1024 * 1024:
            return jsonify({"error": "Selfie is too large (max 5 MB)."}), 400
        if "," in encoded[:64]:  # tolerate data: URLs
            encoded = encoded.split(",", 1)[1]
        try:
            selfie_bytes = base64.b64decode(encoded, validate=True) \
                if encoded else None
        except Exception:
            return jsonify({"error": "Selfie must be a JPEG or PNG photo."}), 400
    supplied_pin = supplied_pin or (request.form.get("pin") or "")[:32] \
        or (request.form.get("passcode") or "")[:32] or None
    if event.pin_required and not pin_verified:
        err = verify_pin(supplied_pin)
        if err:
            return err
    # Per-IP limit (10/hour/event) AND per-event global rate, metered
    # even for invalid selfies so junk uploads are not free: IP
    # rotation cannot burn the whole event cap in one burst.
    for key, limit in (
            (_rate_key("event-search", event.slug), SEARCH_LIMIT),
            (_global_key("event-search", event.slug), SEARCH_GLOBAL_LIMIT)):
        try:
            hits = store().rate_limit_hit(key, SEARCH_WINDOW_SECONDS)
            if hits > limit:
                retry = store().rate_limit_retry_after(
                    key, limit + 1) or SEARCH_WINDOW_SECONDS
                return _too_many(
                    retry, code="search_rate",
                    message="Too many photo searches from this "
                            "connection. Please wait a little and "
                            "try again.")
        except Exception:
            pass  # limiter down: event cap below still bounds spend
    try:
        events_service.validate_selfie(selfie_bytes or b"")
    except SelfieError as exc:
        return jsonify({"error": str(exc)}), 400
    # Consume one search atomically BEFORE the paid Rekognition call,
    # so concurrent guests cannot overshoot the cap.
    new_count = store().increment_event_search_count(
        event.id, event.search_cap)
    if new_count is None:
        return jsonify({
            "error": "This event has reached its photo-search limit. "
                     "Ask your photographer for help.",
            "code": "search_cap",
            "search_cap": event.search_cap,
        }), 429
    try:
        matches = events_service.search_event_faces(event, selfie_bytes)
    except SelfieError as exc:
        # No clear face: refund the event search cap (the per-IP /
        # global meters above still count, so retries stay bounded).
        try:
            store().decrement_event_search_count(event.id)
        except Exception:
            pass
        return jsonify({"error": str(exc)}), 400
    except EventServiceError:
        # Rekognition service error: the guest got nothing, so the
        # cap is refunded too (generic error, no service detail).
        try:
            store().decrement_event_search_count(event.id)
        except Exception:
            pass
        return jsonify(
            {"error": "Face search is unavailable right now. "
                      "Please try again."}), 502
    finally:
        selfie_bytes = None  # drop the only reference promptly
    results = []
    for match in matches[:events_service.SEARCH_MAX_FACES]:
        item = store().get_event_media(match["media_id"])
        if item is None or item.event_id != event.id \
                or item.status != "ready":
            continue
        results.append(event_media_payload(item, match["similarity"]))
    # Best matches first; cap payload at one page (<1 MB) even if
    # a guest appears in hundreds of photos.
    total_matches = len(results)
    results = results[:MEDIA_PAGE_LIMIT]
    # Audit log (no selfie data, no IP): makes harvesting visible.
    log_event("info", "event_search", event_id=event.id,
              matches=len(results), search_count=new_count)
    return jsonify({
        "matches": results,
        "count": total_matches,
        "returned": len(results),
        "searches_remaining": max(0, event.search_cap - new_count),
    })


# ---------------------------------------------------------------- admin: users
# User management exists for BOTH products (separate accounts): Moments
# at /api/admin/users, Events at /api/admin/events/users. Listing is
# owner-only (emails/phones are PII); role/active changes owner-only.
def _list_users(product):
    if not is_owner(request.current_user, product):
        return jsonify(
            {"error": "Only the main admin can list accounts."}), 403
    out = []
    for u in store().list_users(product=product):
        d = u.to_dict()
        d["is_owner"] = is_owner(u, product)
        out.append(d)
    return jsonify({"users": out})


def _create_user(product):
    if not is_owner(request.current_user, product):
        return jsonify(
            {"error": "Only the main admin can create accounts."}), 403
    data = _json_body()
    name = _str_value(data, "name", 120)
    email = _str_value(data, "email", 254).lower()
    phone = _str_value(data, "phone", 32)
    password = data.get("password")
    role = _str_value(data, "role", 16).lower() or "guest"
    if not name:
        return jsonify({"error": "Please enter a name."}), 400
    if not EMAIL_RE.match(email):
        return jsonify({"error": "Please enter a valid email address."}), 400
    if phone and not PHONE_RE.match(phone):
        return jsonify({"error": "Please enter a valid phone number."}), 400
    if role not in ("admin", "guest"):
        return jsonify({"error": "Role must be 'admin' or 'guest'."}), 400
    if not isinstance(password, str) or not 12 <= len(password) <= 200:
        return jsonify(
            {"error": "Password must be at least 12 characters."}), 400
    if store().get_user_by_email(email, product):
        return jsonify(
            {"error": "An account with this email already exists."}), 409
    user = User(name=name, email=email, phone=phone or None, role=role,
                product=product)
    user.set_password(password)
    store().put_user(user)
    d = user.to_dict()
    d["is_owner"] = is_owner(user, product)
    return jsonify({"user": d}), 201


def _update_user(product, user_id):
    user = store().get_user(str(user_id))
    if user is None or user_product(user) != product:
        return jsonify({"error": "User not found."}), 404
    if user.id == request.current_user.id:
        return jsonify({"error": "You cannot change your own account."}), 400
    if is_owner(user, product):
        return jsonify({"error": "The main admin account cannot be changed."}), 403
    data = _json_body()
    me_is_owner = is_owner(request.current_user, product)
    changed = False

    if "is_active" in data:
        if _bool_value(data, "is_active") is None:
            return jsonify({"error": "is_active must be true or false."}), 400
        if not me_is_owner:
            return jsonify({"error": "Only the main admin can grant or revoke access."}), 403
        user.is_active = data["is_active"]
        changed = True

    if "role" in data:
        role = _str_value(data, "role", 16).lower()
        if role not in ("admin", "guest"):
            return jsonify({"error": "Role must be 'admin' or 'guest'."}), 400
        if role != user.role:
            if not me_is_owner:
                return jsonify({"error": "Only the main admin can change admin access."}), 403
            if role == "admin" and user.role != "guest":
                return jsonify({"error": "Only guests can be promoted."}), 400
            if role != "admin":
                remaining = len([u for u in store().list_users(product=product)
                                 if u.role == "admin" and u.id != user.id
                                 and u.is_active])
                if remaining == 0:
                    return jsonify({"error": "You cannot demote the last admin."}), 400
            user.role = role
            changed = True

    if "password" in data:
        # Owner password reset (rotation for a compromised/forgotten
        # account); revokes the user's tokens below.
        if not me_is_owner:
            return jsonify(
                {"error": "Only the main admin can reset passwords."}), 403
        password = data.get("password")
        if not isinstance(password, str) or not 12 <= len(password) <= 200:
            return jsonify(
                {"error": "Password must be at least 12 characters."}), 400
        user.set_password(password)
        changed = True

    if not changed:
        return jsonify({"error": "Nothing to update. Send {is_active}, "
                                 "{role} and/or {password}."}), 400
    # Revoke the user's existing tokens on role/active/password change.
    user.token_version = int(getattr(user, "token_version", 0) or 0) + 1
    _save_fields("users", user, "is_active", "role", "password_hash",
                 "token_version")
    d = user.to_dict()
    d["is_owner"] = is_owner(user, product)
    return jsonify({"user": d})


@app.get("/api/admin/users")
@admin_required("moments")
def list_users():
    return _list_users("moments")


@app.post("/api/admin/users")
@admin_required("moments")
def create_user():
    return _create_user("moments")


@app.patch("/api/admin/users/<user_id>")
@admin_required("moments")
def update_user(user_id):
    return _update_user("moments", user_id)


@app.get("/api/admin/events/users")
@admin_required("events")
def list_event_users():
    return _list_users("events")


@app.post("/api/admin/events/users")
@admin_required("events")
def create_event_user():
    return _create_user("events")


@app.patch("/api/admin/events/users/<user_id>")
@admin_required("events")
def update_event_user(user_id):
    return _update_user("events", user_id)


def _gallery_cover_media(gallery, media=None):
    """Chosen DP photo, else oldest ready photo (stable).

    Chosen DP must be a ready photo with a watermarked preview;
    a processing/video/missing DP falls back instead of yielding
    an empty cover_url / branded logo share image.
    """
    if gallery.cover_media_id:
        cover = next((m for m in media
                      if m.id == str(gallery.cover_media_id)), None) \
            if media is not None else store().get_media(
                str(gallery.cover_media_id))
        if (cover is not None and cover.gallery_id == gallery.id
                and cover.media_type == "photo"
                and not _is_quarantined(cover)
                and (cover.status or "ready") == "ready"
                and cover.s3_preview_key):
            return cover
    items = _gallery_media_light(gallery) if media is None else media
    photos = [m for m in items if m.media_type == "photo"
              and not _is_quarantined(m)
              and (m.status or "ready") == "ready" and m.s3_preview_key]
    return photos[-1] if photos else None


def _gallery_cover_url(gallery, media=None):
    try:
        cover = _gallery_cover_media(gallery, media)
    except Exception:
        return None
    if not cover:
        return None
    try:
        return gallery_media_payload(cover).get("display_url") or None
    except Exception:
        return None


# ---------------------------------------------------------------- startup
_admin_ensured = False


def ensure_admin():
    """Seed the owner admin ONCE per product (marker-guarded).

    Hygiene rules:
    - Existing record (incl. disabled / password-changed) is never
      touched; a seed marker in the rate-limit table means deleting
      the account later does NOT resurrect it on the next cold start.
    - Production requires an explicit ADMIN_EMAIL (not the example
      default) and a >=12-char ADMIN_PASSWORD.
    - ADMIN_PASSWORD_EVENTS optionally gives Events a distinct
      initial password; rotation afterwards is via change-password /
      owner reset, never by re-seeding.
    """
    global _admin_ensured
    if _admin_ensured:
        return
    email = (app.config.get("ADMIN_EMAIL") or "").strip().lower()
    if not email or (is_production() and (
            not os.environ.get("ADMIN_EMAIL")
            or email == "admin@example.com")):
        _admin_ensured = True
        return
    try:
        for product in PRODUCTS:
            password = (app.config.get("ADMIN_PASSWORD_EVENTS")
                        if product == "events" else "") \
                or app.config.get("ADMIN_PASSWORD") or ""
            if len(password) < 12:
                continue
            marker = f"admin-seeded:{product}:{email}"
            existing = store().get_user_by_email(email, product)
            if existing is None:
                try:
                    seeded_before = store().rate_limit_retry_after(marker, 1)
                except Exception:
                    seeded_before = 0
                if seeded_before:
                    continue  # seeded once, later deleted: stay deleted
                admin = User(name=app.config.get("ADMIN_NAME") or "Admin",
                             email=email, role="admin", product=product)
                admin.set_password(password)
                store().put_user(admin)
                log_event("info", "admin_seeded", product=product)
            try:
                # ~10-year marker (rate-limit table TTL field).
                if not store().rate_limit_retry_after(marker, 1):
                    store().rate_limit_hit(marker, 10 * 365 * 24 * 3600)
            except Exception:
                pass
        _admin_ensured = True
    except Exception as exc:  # tables may not exist yet during deploy
        log_exception("admin_seed_skipped", exc)


# Seed on cold start in Lambda; harmless locally (memory store).
if os.environ.get("AWS_LAMBDA_FUNCTION_NAME") or \
        (os.environ.get("MOMENTS_DB") or "").lower() == "memory":
    ensure_admin()


if __name__ == "__main__":
    # Local only: loopback, debugger only when explicitly requested.
    app.run(host="127.0.0.1", port=5000,
            debug=os.environ.get("FLASK_DEBUG") == "1")
