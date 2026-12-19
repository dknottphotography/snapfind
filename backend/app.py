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
import os
import re
from datetime import datetime, timedelta, timezone
from functools import wraps

import jwt
import qrcode
from flask import Flask, request, jsonify, send_file, abort
from flask_cors import CORS
from werkzeug.utils import secure_filename

import gallery_s3
from gallery_s3 import GalleryStorageError
from config import Config
from store import CoupleGallery, GalleryMedia, User, get_store, table_names

app = Flask(__name__)
app.config.from_object(Config)
CORS(app, resources={r"/api/*": {"origins": "*"}})


def store():
    return get_store()


# ---------------------------------------------------------------- auth helpers
def make_token(user) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user.id),
        "role": user.role,
        "iat": now,
        "exp": now + timedelta(days=7),
    }
    return jwt.encode(payload, app.config["JWT_SECRET"], algorithm="HS256")


def get_current_user():
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        return None
    try:
        data = jwt.decode(auth[7:], app.config["JWT_SECRET"], algorithms=["HS256"])
        return store().get_user(str(data["sub"]))
    except Exception:
        return None


def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        user = get_current_user()
        if not user:
            return jsonify({"error": "Authentication required"}), 401
        if not user.is_active:
            return jsonify({"error": "This account has been disabled."}), 401
        request.current_user = user
        return fn(*args, **kwargs)
    return wrapper


def admin_required(fn):
    @wraps(fn)
    @login_required
    def wrapper(*args, **kwargs):
        if request.current_user.role != "admin":
            return jsonify({"error": "Admin only"}), 403
        return fn(*args, **kwargs)
    return wrapper


def is_owner(user) -> bool:
    """The main admin: the seeded ADMIN_EMAIL account. Untouchable."""
    return (user.email or "").strip().lower() == (
        app.config.get("ADMIN_EMAIL") or ""
    ).strip().lower()


# ------------------------------------------------- couple's gallery tokens
def make_gallery_token(gallery) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "type": "gallery",
        "gallery": gallery.slug,
        "iat": now,
        "exp": now + timedelta(hours=app.config["GALLERY_TOKEN_TTL_HOURS"]),
    }
    return jwt.encode(payload, app.config["JWT_SECRET"], algorithm="HS256")


def get_gallery_slug():
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        return None
    try:
        data = jwt.decode(auth[7:], app.config["JWT_SECRET"], algorithms=["HS256"])
    except Exception:
        return None
    if data.get("type") != "gallery":
        return None
    return data.get("gallery")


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


def _gallery_media(gallery):
    return store().list_media_by_gallery(gallery.id)


def _gallery_media_count(gallery) -> int:
    return len([m for m in _gallery_media(gallery) if m.status != "processing"])


def gallery_payload(gallery) -> dict:
    return {
        "id": gallery.id,
        "name": gallery.name,
        "slug": gallery.slug,
        "gallery_url": _gallery_url(gallery),
        "qr_url": f"{_public_base()}/api/gallery/{gallery.slug}/qr.png",
        "has_passcode": gallery.has_passcode,
        "cover_media_id": gallery.cover_media_id,
        "media_count": _gallery_media_count(gallery),
        "created_at": gallery.created_at,
    }


def gallery_media_payload(item) -> dict:
    """Presigned-URL payload. Clean photo originals are never exposed.

    While status is processing/uploaded (derivatives pending), photo
    URLs are empty rather than pointing at the clean original; the
    frontend shows a processing placeholder and refetches.
    """
    media_type = item.media_type or "photo"
    status = item.status or "ready"
    url = display_url = download_url = ""
    if media_type == "photo":
        if status == "ready":
            full_key = item.s3_full_key or item.s3_preview_key
            url = gallery_s3.presigned_url(full_key) or ""
            display_url = gallery_s3.presigned_url(item.s3_preview_key) or url
            download_name = os.path.splitext(item.filename or "photo")[0] + ".jpg"
            download_url = gallery_s3.presigned_url(
                full_key, download_filename=download_name) or url
    else:
        if status in ("uploaded", "ready"):
            url = gallery_s3.presigned_url(item.s3_key) or ""
            display_url = gallery_s3.presigned_url(item.s3_preview_key) or url
            download_url = gallery_s3.presigned_url(
                item.s3_key, download_filename=item.filename or "video.mp4"
            ) or url
    return {
        "id": item.id,
        "gallery_id": item.gallery_id,
        "filename": item.filename,
        "url": url,
        "display_url": display_url,
        "download_url": download_url,
        "media_type": media_type,
        "storage_provider": "s3",
        "status": status,
        "wm_size": item.wm_size,
        "wm_position": getattr(item, "wm_position", None) or "left",
        "folder": _effective_folder(item.folder, media_type),
        "created_at": item.created_at,
    }


def make_gallery_slug(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "gallery"
    slug = base
    counter = 2
    while store().get_gallery_by_slug(slug):
        slug = f"{base}-{counter}"
        counter += 1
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
    return jsonify({
        "status": "ok",
        "gallery_storage": "s3" if gallery_s3.configured() else "none",
        "database": store().kind,
        "dynamodb_tables": table_names(),
        **gallery_s3.storage_info(),
    })


@app.get("/api/gallery/<slug>")
def gallery_public(slug):
    gallery = store().get_gallery_by_slug(slug.strip().lower())
    if not gallery:
        return jsonify({"error": "Gallery not found"}), 404
    return jsonify({"gallery": {
        "name": gallery.name,
        "slug": gallery.slug,
        "media_count": _gallery_media_count(gallery),
        "cover_url": _gallery_cover_url(gallery),
    }})


@app.post("/api/gallery/<slug>/unlock")
def gallery_unlock(slug):
    gallery = store().get_gallery_by_slug(slug.strip().lower())
    if not gallery:
        return jsonify({"error": "Gallery not found"}), 404
    data = request.get_json(force=True, silent=True) or {}
    passcode = (data.get("passcode") or "").strip()
    if not gallery.check_passcode(passcode):
        return jsonify({"error": "Wrong passcode — ask your photographer for the gallery passcode."}), 401
    return jsonify({
        "token": make_gallery_token(gallery),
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


@app.get("/api/gallery/<slug>/media")
@gallery_token_required
def gallery_media(slug):
    gallery = store().get_gallery_by_slug(slug.strip().lower())
    if not gallery:
        return jsonify({"error": "Gallery not found"}), 404
    items = [m for m in _gallery_media(gallery) if m.status != "processing"]
    return jsonify({"media": [gallery_media_payload(p) for p in items],
                    "gallery": gallery.name})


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
    cover_url = _gallery_cover_url(gallery) or ""
    name = _html.escape(gallery.name or "Private Gallery", quote=True)
    url = _html.escape(_gallery_url(gallery), quote=True)
    image = _html.escape(cover_url, quote=True)
    desc = ("Your private photo gallery from DKNOTT Photography. "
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
    if len(password) < 6:
        return jsonify({"error": "Password must be at least 6 characters."}), 400
    if store().get_user_by_email(email):
        return jsonify({"error": "An account with this email already exists."}), 409
    user = User(name=name, email=email, phone=phone, role="guest")
    user.set_password(password)
    store().put_user(user)
    return jsonify({"token": make_token(user), "user": user.to_dict()}), 201


@app.post("/api/auth/login")
def login():
    data = request.get_json(force=True, silent=True) or {}
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""
    ensure_admin()
    user = store().get_user_by_email(email)
    if not user or not user.check_password(password):
        return jsonify({"error": "Invalid email or password."}), 401
    if not user.is_active:
        return jsonify({"error": "This account has been disabled. Contact the administrator."}), 403
    return jsonify({"token": make_token(user), "user": user.to_dict()})


@app.get("/api/auth/me")
@login_required
def me():
    u = request.current_user.to_dict()
    u["is_owner"] = is_owner(request.current_user)
    return jsonify({"user": u})


# ------------------------------------------------- admin: couple's galleries
def _own_gallery_or_none(gallery_id):
    gallery = store().get_gallery(str(gallery_id))
    if gallery is None or gallery.admin_id != request.current_user.id:
        return None
    return gallery


@app.get("/api/admin/galleries")
@admin_required
def list_galleries():
    galleries = store().list_galleries_by_admin(request.current_user.id)
    return jsonify({"galleries": [gallery_payload(g) for g in galleries]})


@app.post("/api/admin/galleries")
@admin_required
def create_gallery():
    data = request.get_json(force=True, silent=True) or {}
    name = (data.get("name") or "").strip()
    if not name:
        return jsonify({"error": "Please enter the couple's name."}), 400
    gallery = CoupleGallery(
        name=name, slug=make_gallery_slug(name),
        admin_id=request.current_user.id,
    )
    store().put_gallery(gallery)
    return jsonify({"gallery": gallery_payload(gallery)}), 201


@app.delete("/api/admin/galleries/<gallery_id>")
@admin_required
def delete_gallery(gallery_id):
    gallery = _own_gallery_or_none(gallery_id)
    if gallery is None:
        return jsonify({"error": "Not your gallery."}), 403
    for item in _gallery_media(gallery):
        _delete_gallery_media_files(item)
        store().delete_media(item.id)
    store().delete_gallery(gallery.id)
    return jsonify({"ok": True})


@app.put("/api/admin/galleries/<gallery_id>/passcode")
@admin_required
def set_gallery_passcode(gallery_id):
    gallery = _own_gallery_or_none(gallery_id)
    if gallery is None:
        return jsonify({"error": "Not your gallery."}), 403
    data = request.get_json(force=True, silent=True) or {}
    passcode = (data.get("passcode") or "").strip()
    if not passcode:
        gallery.clear_passcode()
        store().put_gallery(gallery)
        return jsonify({"has_passcode": False, "gallery_url": _gallery_url(gallery)})
    if not re.fullmatch(r"\d{4}", passcode):
        return jsonify({"error": "The PIN must be exactly 4 digits."}), 400
    gallery.set_passcode(passcode)
    store().put_gallery(gallery)
    return jsonify({"has_passcode": True, "gallery_url": _gallery_url(gallery)})


@app.put("/api/admin/galleries/<gallery_id>/cover")
@admin_required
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
@admin_required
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


# ------------------------------------------------- admin: direct-to-S3 upload
MAX_PRESIGN_FILES = 200
MAX_FILE_MB = int(os.environ.get("MAX_UPLOAD_MB", "2048"))


@app.post("/api/admin/galleries/<gallery_id>/media/presign")
@admin_required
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
        content_type = (entry.get("content_type") or "").strip() \
            or gallery_s3._content_type(filename)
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
        url = gallery_s3.presigned_put_url(item.s3_key, content_type)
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
@admin_required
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
            except GalleryStorageError as exc:
                errors.append(f"{item.filename}: {exc}")
        elif item.media_type == "video" and item.status == "uploaded":
            # Playable now; poster arrives via derivative Lambda.
            pass
        store().put_media(item)
        saved.append(item)
    return jsonify({
        "media": [gallery_media_payload(p) for p in saved],
        "gallery_media_count": _gallery_media_count(gallery),
        "errors": errors,
    }), (201 if saved else 400)


@app.post("/api/admin/galleries/<gallery_id>/media")
@admin_required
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
        "media": [gallery_media_payload(p) for p in saved],
        "gallery_media_count": _gallery_media_count(gallery),
        "errors": errors,
    }), (201 if saved else 400)


@app.get("/api/admin/galleries/<gallery_id>/media")
@admin_required
def list_gallery_media(gallery_id):
    gallery = _own_gallery_or_none(gallery_id)
    if gallery is None:
        return jsonify({"error": "Not your gallery."}), 403
    items = _gallery_media(gallery)
    return jsonify({
        "media": [gallery_media_payload(p) for p in items],
        "gallery_url": _gallery_url(gallery),
        "has_passcode": gallery.has_passcode,
        "cover_media_id": gallery.cover_media_id,
    })


@app.delete("/api/admin/gallery-media/<media_id>")
@admin_required
def delete_gallery_media(media_id):
    item = store().get_media(str(media_id))
    if item is None:
        return jsonify({"error": "Media not found."}), 404
    gallery = store().get_gallery(item.gallery_id)
    if gallery is None or gallery.admin_id != request.current_user.id:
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
@admin_required
def set_media_watermark(media_id):
    item = store().get_media(str(media_id))
    if item is None:
        return jsonify({"error": "Media not found."}), 404
    gallery = store().get_gallery(item.gallery_id)
    if gallery is None or gallery.admin_id != request.current_user.id:
        return jsonify({"error": "Not your gallery."}), 403
    if (item.media_type or "photo") != "photo":
        return jsonify({"error": "Only photos carry the logo."}), 400
    data = request.get_json(force=True, silent=True) or {}
    try:
        size = _parse_wm_size(data)
        position = _parse_wm_position(data, getattr(item, "wm_position", "left"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    old_size, old_pos = item.wm_size, getattr(item, "wm_position", "left")
    item.wm_size, item.wm_position = size, position
    try:
        variant = gallery_s3.generate_derivatives(item)
    except GalleryStorageError as exc:
        item.wm_size, item.wm_position = old_size, old_pos
        return jsonify({"error": str(exc)}), 502
    if variant:
        item.wm_variant = variant
    item.status = "ready"
    store().put_media(item)
    return jsonify({"media": gallery_media_payload(item)})


@app.put("/api/admin/galleries/<gallery_id>/watermark")
@admin_required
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
        "media": [gallery_media_payload(p) for p in items],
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


# ---------------------------------------------------------------- admin: users
@app.get("/api/admin/users")
@admin_required
def list_users():
    out = []
    for u in store().list_users():
        d = u.to_dict()
        d["is_owner"] = is_owner(u)
        out.append(d)
    return jsonify({"users": out})


@app.patch("/api/admin/users/<user_id>")
@admin_required
def update_user(user_id):
    user = store().get_user(str(user_id))
    if user is None:
        return jsonify({"error": "User not found."}), 404
    if user.id == request.current_user.id:
        return jsonify({"error": "You cannot change your own account."}), 400
    if is_owner(user):
        return jsonify({"error": "The main admin account cannot be changed."}), 403
    data = request.get_json(force=True, silent=True) or {}
    me_is_owner = is_owner(request.current_user)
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
                if user.role != "guest":
                    return jsonify({"error": "Only guests can be promoted."}), 400
            else:
                if not me_is_owner:
                    return jsonify({"error": "Only the main admin can remove admin access."}), 403
                remaining = len([u for u in store().list_users()
                                 if u.role == "admin" and u.id != user.id])
                if remaining == 0:
                    return jsonify({"error": "You cannot demote the last admin."}), 400
            user.role = role
            changed = True

    if not changed:
        return jsonify({"error": "Nothing to update. Send {is_active} and/or {role}."}), 400
    store().put_user(user)
    d = user.to_dict()
    d["is_owner"] = is_owner(user)
    return jsonify({"user": d})


def _gallery_cover_url(gallery):
    cover = None
    if gallery.cover_media_id:
        cover = store().get_media(str(gallery.cover_media_id))
        if cover is not None and cover.gallery_id != gallery.id:
            cover = None
    items = _gallery_media(gallery)  # newest first
    if cover is None:
        photos = [m for m in items if m.media_type == "photo"]
        cover = (photos[-1] if photos else (items[-1] if items else None))
    if not cover:
        return None
    try:
        return gallery_media_payload(cover).get("display_url") or None
    except Exception:
        return None


# ---------------------------------------------------------------- startup
_admin_ensured = False


def ensure_admin():
    """Seed the owner admin from env (idempotent, check-by-email)."""
    global _admin_ensured
    if _admin_ensured:
        return
    email = (app.config.get("ADMIN_EMAIL") or "").strip().lower()
    password = app.config.get("ADMIN_PASSWORD") or ""
    if not email or not password:
        return
    try:
        if not store().get_user_by_email(email):
            admin = User(name=app.config.get("ADMIN_NAME") or "Admin",
                         email=email, role="admin")
            admin.set_password(password)
            store().put_user(admin)
            print(f"[moments] Admin created -> {email}")
        _admin_ensured = True
    except Exception as exc:  # tables may not exist yet during deploy
        print(f"[moments] Admin seed skipped: {exc}")


# Seed on cold start in Lambda; harmless locally (memory store).
if os.environ.get("AWS_LAMBDA_FUNCTION_NAME") or \
        (os.environ.get("MOMENTS_DB") or "").lower() == "memory":
    ensure_admin()


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
