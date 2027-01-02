"""SnapFind Events service — S3 layout, derivatives, Rekognition.

Guest flow: QR -> selfie -> only-my-photos, inside the Moments site.
Layout in the same private bucket as galleries:

    snapfind/events/<slug>/originals/<media-id>-<filename>
    snapfind/events/<slug>/previews/<media-id>-<stem>-preview.jpg
    snapfind/events/<slug>/full/<media-id>-<stem>-full.jpg

Preview/full are watermarked (gallery_s3.make_photo_derivatives, same
DKNOTT logo policy as couple galleries). Clean originals are stored
but NEVER exposed in a URL; guests only ever receive presigned
preview/full URLs for photos their selfie matched.

Rekognition: one collection per event, ``snapfind-<slug>``.
IndexFaces (QualityFilter AUTO, ExternalImageId = media id) runs on
upload; SearchFacesByImage at threshold 90 (Phase 0 PASS: 62 photos,
114 faces, 0 wrong-person matches) runs on the guest selfie. The
selfie bytes live in memory for that one call only — never written to
S3/DynamoDB, never logged.

Delete/expiry removes S3 objects (incl. versions, via
gallery_s3.delete_media), DynamoDB rows and the Rekognition
collection, so no face data outlives the event.
"""
import os
import re
from datetime import datetime, timedelta, timezone

import gallery_s3
from gallery_s3 import GalleryStorageError
from observability import log_event, log_exception

# Rekognition IndexFaces/SearchFacesByImage accept JPEG/PNG only.
EVENT_IMAGE_EXTS = {"jpg", "jpeg", "png"}
SELFIE_MAX_BYTES = 5 * 1024 * 1024  # Rekognition Bytes-input limit
# Cap matches returned per search. A guest's own photos at one
# wedding are dozens, rarely a few hundred (group shots); 500 is
# generous headroom while bounding bulk harvesting with someone
# else's photo (H1) and presigned-URL minting per search.
SEARCH_MAX_FACES = 500

# Test hook: tests inject a fake Rekognition client here.
_rekognition_override = None
_rekognition_cache = None
# Collections already ensured in this warm container: without this,
# every photo paid a CreateCollection call (thousands per wedding,
# and a throttling surface). Cleared when the test client swaps or
# a collection is deleted.
_ensured_collections = set()
# Rekognition S3Object input limit for IndexFaces.
REKOGNITION_S3_MAX_BYTES = 15 * 1024 * 1024


class EventServiceError(Exception):
    """Raised when an events operation cannot be completed."""


class SelfieError(EventServiceError):
    """Guest selfie unusable (bad type/size, or no face found)."""


# ------------------------------------------------------------------ config
def face_threshold() -> float:
    """Clamped: a stray env value must not weaken face matching."""
    try:
        value = float(os.environ.get("EVENTS_FACE_THRESHOLD", "90"))
    except ValueError:
        return 90.0
    return max(80.0, min(99.9, value))


def default_search_cap() -> int:
    try:
        value = int(os.environ.get("EVENTS_SEARCH_CAP_DEFAULT", "2000"))
    except ValueError:
        return 2000
    return max(1, min(20000, value))


def default_retention_days() -> int:
    try:
        value = int(os.environ.get("EVENTS_RETENTION_DAYS_DEFAULT", "60"))
    except ValueError:
        return 60
    return max(1, min(365, value))


def expiry_iso(created_at_iso: str, retention_days: int) -> str:
    created = datetime.fromisoformat(created_at_iso)
    return (created + timedelta(days=int(retention_days))).isoformat()


def _expiry_datetime(event):
    """Expiry instant, fail-closed: a missing/corrupt expires_at is
    derived from created_at + retention_days; if even that is
    unusable the event counts as expired (retention must not fail
    open and keep face data forever)."""
    raw = getattr(event, "expires_at", None)
    if raw:
        try:
            return datetime.fromisoformat(str(raw)).replace(tzinfo=None)
        except ValueError:
            pass
    try:
        created = datetime.fromisoformat(str(event.created_at))
        days = int(getattr(event, "retention_days", 60) or 60)
        return (created + timedelta(days=max(1, min(365, days)))
                ).replace(tzinfo=None)
    except (TypeError, ValueError, AttributeError):
        return datetime.min


def is_expired(event, now: datetime = None) -> bool:
    # A delete tombstone is guest-dead immediately, same as expiry.
    if getattr(event, "status", "active") == "deleting":
        return True
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    return _expiry_datetime(event) <= now


# ------------------------------------------------------------- S3 key layout
def build_event_keys(media_id: str, filename: str, event_slug: str) -> dict:
    """Deterministic keys; media id embedded so an S3 event alone can
    find the DynamoDB record (same pattern as gallery_s3.build_keys)."""
    safe_name = gallery_s3._safe_filename(filename)
    stem = os.path.splitext(safe_name)[0] or "photo"
    slug = gallery_s3._safe_segment(event_slug) or "event"
    base = f"snapfind/events/{slug}"
    return {
        "s3_key": f"{base}/originals/{media_id}-{safe_name}",
        "s3_preview_key": f"{base}/previews/{media_id}-{stem}-preview.jpg",
        "s3_full_key": f"{base}/full/{media_id}-{stem}-full.jpg",
        "s3_thumb_key": f"{base}/previews/{media_id}-{stem}-thumb.jpg",
        "s3_preview_webp_key": f"{base}/previews/{media_id}-{stem}-preview.webp",
        "s3_thumb_webp_key": f"{base}/previews/{media_id}-{stem}-thumb.webp",
    }


_EVENT_KEY_RE = re.compile(
    r"^snapfind/events/(?P<slug>[a-z0-9-]+)/"
    r"(?P<tier>originals|previews|full)/(?P<name>[^/]+)$")


def parse_event_key(key: str):
    """{'slug','tier','media_id'} for an event object key, else None."""
    match = _EVENT_KEY_RE.match(key or "")
    if not match:
        return None
    media_id = gallery_s3.media_id_from_key(match.group("name"))
    if not media_id:
        return None
    return {"slug": match.group("slug"), "tier": match.group("tier"),
            "media_id": media_id}


def event_prefix(slug: str) -> str:
    return f"snapfind/events/{gallery_s3._safe_segment(slug)}/"


# ------------------------------------------------------------ Rekognition
def set_rekognition_client_for_tests(client) -> None:
    """Inject a fake boto3 Rekognition client (tests only); None clears."""
    global _rekognition_override
    _rekognition_override = client
    _ensured_collections.clear()


def rekognition_configured() -> bool:
    if _rekognition_override is not None:
        return True
    return bool(
        (os.environ.get("AWS_ACCESS_KEY_ID") or "").strip()
        or os.environ.get("AWS_LAMBDA_FUNCTION_NAME")
    )


def get_rekognition_client():
    global _rekognition_cache
    if _rekognition_override is not None:
        return _rekognition_override
    if not rekognition_configured():
        raise EventServiceError(
            "Rekognition is not configured (AWS credentials locally; "
            "in Lambda the execution role supplies them).")
    if _rekognition_cache is None:
        import boto3

        creds = {}
        if (os.environ.get("AWS_ACCESS_KEY_ID") or "").strip() and \
                (os.environ.get("AWS_SECRET_ACCESS_KEY") or "").strip() and \
                not os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
            creds = {
                "aws_access_key_id": os.environ["AWS_ACCESS_KEY_ID"].strip(),
                "aws_secret_access_key": os.environ["AWS_SECRET_ACCESS_KEY"].strip(),
            }
        from botocore.config import Config as BotoConfig

        _rekognition_cache = boto3.client(
            "rekognition", region_name=gallery_s3.region(), **creds,
            # Adaptive retries absorb IndexFaces/Search throttling
            # bursts during a whole-wedding upload instead of
            # failing photos to index_status=failed on first 429.
            config=BotoConfig(retries={"mode": "adaptive",
                                       "max_attempts": 5}))
    return _rekognition_cache


def _error_code(exc) -> str:
    code = getattr(exc, "response", {}).get("Error", {}).get("Code", "")
    return code or exc.__class__.__name__


def ensure_collection(collection_id: str) -> None:
    """Create the event's face collection if absent (idempotent).

    Cached per warm container (see _ensured_collections): only the
    first photo for an event in a container calls CreateCollection."""
    if collection_id in _ensured_collections:
        return
    client = get_rekognition_client()
    try:
        client.create_collection(CollectionId=collection_id)
    except Exception as exc:
        if _error_code(exc) != "ResourceAlreadyExistsException":
            raise EventServiceError(
                f"Could not create face collection: {_error_code(exc)}") from exc
    _ensured_collections.add(collection_id)


def delete_collection(collection_id: str) -> bool:
    """Delete the collection; True if deleted, False if already gone."""
    try:
        get_rekognition_client().delete_collection(CollectionId=collection_id)
        _ensured_collections.discard(collection_id)
        return True
    except Exception as exc:
        if _error_code(exc) == "ResourceNotFoundException":
            return False
        raise EventServiceError(
            f"Could not delete face collection: {_error_code(exc)}") from exc


def delete_faces(collection_id: str, face_ids) -> bool:
    """Remove one photo's faces (media delete/reindex). Returns True
    when deleted (or nothing to delete / collection already gone);
    False on failure so callers can keep the row and surface it —
    face data must not be orphaned silently. Collection delete at
    event expiry remains the backstop."""
    face_ids = [f for f in (face_ids or []) if f]
    if not face_ids:
        return True
    try:
        client = get_rekognition_client()
        for start in range(0, len(face_ids), 1000):
            client.delete_faces(
                CollectionId=collection_id,
                FaceIds=face_ids[start:start + 1000])
        return True
    except Exception as exc:
        if _error_code(exc) == "ResourceNotFoundException":
            return True
        log_exception("event_delete_faces_failed", exc,
                      collection_id=collection_id, aws_error_code=_error_code(exc))
        return False


# ------------------------------------------------- derivatives + indexing
def process_event_media(store, event, media, force_reindex: bool = False):
    """Watermarked preview/full + Rekognition IndexFaces for one photo.

    Idempotent: an already-ready, already-indexed photo is returned
    untouched (S3 notifications can duplicate; re-indexing would create
    duplicate faces). force_reindex deletes the old faces first.

    Derivative failure raises GalleryStorageError (status stays
    uploaded, retryable). Indexing failure does NOT fail the photo:
    status=ready, index_status=failed, index_error recorded, so the
    admin can see/retry it while guests simply don't match it yet.
    """
    # Delete means delete: re-check before derivatives/faces.
    current = store.get_event_media(media.id)
    if current is None:
        media.status = "deleting"
        return media
    media = current
    if media.status == "deleting":
        return media
    initial_status = media.status or "processing"
    if media.status == "ready" and media.index_status in ("indexed", "no_faces") \
            and not force_reindex:
        return media

    size = gallery_s3.object_size(media.s3_key)
    if size is not None and size > gallery_s3.max_bytes_for("photo"):
        raise GalleryStorageError(
            f"This photo is over the {gallery_s3.MAX_PHOTO_MB} MB limit.",
            error_code="oversize", permanent=True)
    client = gallery_s3.get_client()
    try:
        data = client.get_object(
            Bucket=gallery_s3.bucket_name(), Key=media.s3_key)["Body"].read()
    except Exception as exc:
        raise GalleryStorageError(
            "Could not download the original event photo from S3.") from exc
    if not gallery_s3.magic_matches(data, media.filename or media.s3_key):
        raise GalleryStorageError(
            "This file's content does not match its photo type.",
            error_code="invalid_type", permanent=True)
    claimed_sha = str(getattr(media, "content_sha256", "") or "").lower()
    media.content_sha256 = gallery_s3.sha256_bytes(data)
    if gallery_s3.valid_sha256(claimed_sha) and \
            claimed_sha != media.content_sha256:
        raise GalleryStorageError(
            "This file's content hash does not match the upload check.",
            error_code="invalid_type", permanent=True)

    # Decode once for corner + derivatives.
    _probe = None
    try:
        from PIL import ImageOps as _Ops
        _probe = _Ops.exif_transpose(
            gallery_s3.open_image_checked(data, allow_truncated=True))
    except Exception:
        _probe = None
    if _probe is not None:
        media.perceptual_hash = gallery_s3.perceptual_hash_image(_probe)
    variant = gallery_s3.corner_variant(
        data, getattr(media, "wm_position", None) or "left", img=_probe)
    # Custom-logo lookup must never fail the photo (see
    # derivative_handler): denied/unavailable -> built-in logo.
    # Both variants are fetched for light/dark watermark choice.
    logos = {}
    try:
        owner = store.get_user(event.admin_id) if getattr(event, "admin_id", "") else None
        if owner is not None and getattr(owner, "email", ""):
            # Logo settings live on the Moments account (same email).
            owner = store.get_user_by_email(owner.email, "moments") or owner
        if owner:
            logos = {
                v: gallery_s3.get_custom_logo_bytes(
                    getattr(owner, f"wm_logo_{v}_key", "") or None)
                for v in ("white", "black")}
    except Exception as logo_exc:
        log_exception("event_logo_lookup_failed", logo_exc)
        logos = {}
    logo = logos.get(variant)
    # Simple photographer-choice logic only: Apply ON adds the
    # watermark, Apply OFF adds none. No existing-logo scan.
    apply_watermark = getattr(media, "wm_apply", True) is not False
    skip_watermark = not apply_watermark
    media.has_logo = False
    media.logo_score = 0.0
    media.logo_position = ""
    media.logo_needs_review = False
    (preview_bytes, full_bytes,
     preview_img, full_img) = gallery_s3.make_photo_derivatives(
        data, variant, getattr(media, "wm_size", None),
        getattr(media, "wm_position", None) or "left",
        skip_watermark=skip_watermark,
        logo_bytes=logo, decoded_img=_probe,
        opacity=getattr(media, "wm_opacity", None), return_images=True)
    _old_keys = gallery_s3.stamp_derivative_state(
        media, not skip_watermark)
    gallery_s3._put_bytes(client, media.s3_preview_key, preview_bytes,
                          "image/jpeg", tier="preview")
    gallery_s3._put_bytes(client, media.s3_full_key, full_bytes,
                          "image/jpeg", tier="full")
    media.s3_thumb_key = gallery_s3._put_thumb_best_effort(
        client,
        getattr(media, "s3_thumb_key", None)
        or gallery_s3.thumb_key_for_preview(media.s3_preview_key),
        preview_bytes)
    gallery_s3.put_webp_variants(client, media, preview_bytes)
    gallery_s3.delete_keys_best_effort(_old_keys)
    media.wm_variant = variant
    media.status = "ready"

    if force_reindex and media.face_ids:
        if not delete_faces(event.collection_id, media.face_ids):
            raise GalleryStorageError(
                "Could not remove the old face data; please retry.")
        media.face_ids = []
        media.face_count = 0
    try:
        ensure_collection(event.collection_id)
        # S3Object input (15 MB limit) rather than Bytes (5 MB):
        # wedding originals routinely exceed 5 MB — and pro bodies
        # exceed 15 MB too, which used to fail indexing outright.
        # Original when it fits (best face quality); else the
        # full-size watermarked derivative when that fits; else the
        # 900px preview (always far under the limit).
        if len(data) <= REKOGNITION_S3_MAX_BYTES:
            index_key = media.s3_key
        elif media.s3_full_key and \
                len(full_bytes) <= REKOGNITION_S3_MAX_BYTES:
            index_key = media.s3_full_key
        else:
            index_key = media.s3_preview_key
        resp = get_rekognition_client().index_faces(
            CollectionId=event.collection_id,
            Image={"S3Object": {"Bucket": gallery_s3.bucket_name(),
                                "Name": index_key}},
            ExternalImageId=media.id,
            DetectionAttributes=[],
            QualityFilter="AUTO",
        )
        records = resp.get("FaceRecords") or []
        media.face_ids = [r["Face"]["FaceId"] for r in records
                          if (r.get("Face") or {}).get("FaceId")]
        media.face_count = len(records)
        media.index_status = "indexed" if records else "no_faces"
        media.index_error = None
    except Exception as exc:
        media.index_status = "failed"
        log_exception("event_face_indexing_failed", exc, media_id=media.id)
        media.index_error = "Face indexing failed; please retry."
        media.face_count = 0
        media.face_ids = []
    # Field-level, conditional on the status we started from: a
    # photo deleted/deleting mid-processing is never resurrected;
    # preview/full objects and faces created during the race are
    # cleaned up. A merely stale live row keeps its objects.
    media.quarantined = False
    updated = store.update_fields("event_media", media.id, {
        "status": media.status, "index_status": media.index_status,
        "index_error": media.index_error, "face_count": media.face_count,
        "face_ids": media.face_ids, "wm_variant": media.wm_variant,
        "has_logo": media.has_logo, "logo_score": media.logo_score,
        "wm_printed": bool(getattr(media, "wm_printed", False)),
        "wm_state_version": int(getattr(media, "wm_state_version", 0) or 0),
        "derivative_version": int(
            getattr(media, "derivative_version", 0) or 0),
        "s3_preview_key": media.s3_preview_key,
        "s3_full_key": media.s3_full_key,
        "s3_thumb_key": getattr(media, "s3_thumb_key", None),
        "s3_preview_webp_key": getattr(
            media, "s3_preview_webp_key", None),
        "s3_thumb_webp_key": getattr(
            media, "s3_thumb_webp_key", None),
        "logo_position": getattr(media, "logo_position", "") or "",
        "logo_needs_review": bool(getattr(media, "logo_needs_review", False)),
        "content_sha256": getattr(media, "content_sha256", "") or "",
        "perceptual_hash": getattr(media, "perceptual_hash", "") or "",
        "quarantined": False,
    }, expected={"status": initial_status})
    if not updated:
        current = store.get_event_media(media.id)
        if current is None or current.status == "deleting":
            try:
                gallery_s3.delete_media([
                    media.s3_preview_key, media.s3_full_key,
                    getattr(media, "s3_thumb_key", None),
                    getattr(media, "s3_preview_webp_key", None),
                    getattr(media, "s3_thumb_webp_key", None)])
            except Exception as cleanup_exc:
                log_exception("deleted_event_derivative_cleanup_failed",
                              cleanup_exc, media_id=media.id)
            if media.face_ids:
                delete_faces(event.collection_id, media.face_ids)
            media.status = "deleting"
    return media


def process_event_object(store, key: str) -> dict:
    """S3-trigger entry: process one snapfind/events/.../originals key."""
    parsed = parse_event_key(key)
    if not parsed or parsed["tier"] != "originals":
        return {"key": key, "status": "ignored-not-event-original"}
    media = store.get_event_media(parsed["media_id"])
    if media is None:
        # Presign creates the row before any PUT URL exists, so a
        # landed original with no row is a deleted upload: clean
        # original + deterministic preview/full, store nothing.
        name = key.rpartition("/")[2]
        _mid, _, filename = name.partition("-")
        stem = filename.rsplit(".", 1)[0] or "photo"
        base = f"snapfind/events/{parsed['slug']}"
        try:
            gallery_s3.delete_media([
                key,
                f"{base}/previews/{parsed['media_id']}-{stem}-preview.jpg",
                f"{base}/full/{parsed['media_id']}-{stem}-full.jpg"])
        except Exception as exc:
            log_exception("deleted_event_original_cleanup_failed", exc,
                          key=key)
        return {"key": key, "status": "ignored-no-record"}
    if media.s3_key != key:
        return {"key": key, "status": "ignored-no-record"}
    event = store.get_event(media.event_id)
    if event is None:
        return {"key": key, "status": "ignored-no-event"}
    if is_expired(event):
        # Expired events accept no new indexing; expiry sweep owns
        # deletion. Prevents delete/expiry races resurrecting faces.
        return {"key": key, "status": "ignored-event-expired"}
    if media.status == "deleting":
        try:
            gallery_s3.delete_media([
                media.s3_key, media.s3_preview_key, media.s3_full_key,
            getattr(media, "s3_thumb_key", None),
            getattr(media, "s3_preview_webp_key", None),
            getattr(media, "s3_thumb_webp_key", None)])
        except Exception as exc:
            log_exception("deleted_event_original_cleanup_failed", exc,
                          media_id=media.id)
        return {"key": key, "status": "ignored-deleting"}
    if media.status == "ready" and media.index_status in ("indexed", "no_faces"):
        return {"key": key, "status": "already-ready"}
    initial_status = media.status or "processing"
    try:
        media = process_event_media(store, event, media)
        if media.status == "deleting":
            return {"key": key, "status": "ignored-deleted"}
        return {"key": key, "status": "ready",
                "index_status": media.index_status,
                "face_count": media.face_count}
    except Exception as exc:
        # P-06: never swallow. Transient (<3 attempts) re-raises
        # for Lambda retry; permanent/exhausted persists
        # status=failed + reason. Original is always kept.
        attempts = int(getattr(media, "processing_attempts", 0) or 0) + 1
        permanent = gallery_s3.is_permanent_error(exc)
        log_exception("event_derivative_failed", exc,
                      media_id=media.id, event_id=event.id,
                      attempts=attempts, permanent=permanent)
        if not permanent and attempts < 3:
            try:
                store.update_fields("event_media", media.id, {
                    "processing_attempts": attempts,
                    "processing_error": str(exc)[:300],
                    "processing_error_code":
                        gallery_s3.error_code_for(exc)},
                    expected={"status": initial_status})
            except Exception as store_exc:
                log_exception("event_failure_record_failed", store_exc,
                              media_id=media.id)
            raise
        try:
            code = gallery_s3.error_code_for(exc)
            store.update_fields("event_media", media.id, {
                "status": "failed",
                "processing_attempts": attempts,
                "processing_error": str(exc)[:300],
                "processing_error_code": code,
                "quarantined": code in (
                    "invalid_type", "upload_rejected"),
                "index_status": "failed",
                "index_error": "Photo processing failed; "
                               "original kept — please retry or "
                               "re-upload."},
                expected={"status": initial_status})
        except Exception as store_exc:
            log_exception("event_failure_record_failed", store_exc,
                          media_id=media.id)
        return {"key": key, "status": "failed",
                "error": "Event photo processing failed."}


# ------------------------------------------------------------- guest search
def validate_selfie(data: bytes) -> None:
    """JPEG/PNG magic + size, before any paid Rekognition call."""
    if not data:
        raise SelfieError("No selfie received.")
    if len(data) > SELFIE_MAX_BYTES:
        raise SelfieError("Selfie is too large (max 5 MB).")
    if not (data.startswith(b"\xff\xd8") or data.startswith(b"\x89PNG\r\n\x1a\n")):
        raise SelfieError("Selfie must be a JPEG or PNG photo.")


def search_event_faces(event, selfie_bytes: bytes, threshold: float = None):
    """SearchFacesByImage for one guest selfie.

    selfie_bytes is used for this call only and never stored or
    logged. Returns [{'media_id', 'similarity'}] deduped by photo
    (best similarity kept), best match first. A missing collection
    (nothing indexed yet) is an empty result, not an error.
    """
    validate_selfie(selfie_bytes)
    try:
        resp = get_rekognition_client().search_faces_by_image(
            CollectionId=event.collection_id,
            Image={"Bytes": selfie_bytes},
            FaceMatchThreshold=max(80.0, min(99.9, float(
                face_threshold() if threshold is None else threshold))),
            MaxFaces=SEARCH_MAX_FACES,
        )
    except Exception as exc:
        code = _error_code(exc)
        if code == "ResourceNotFoundException":
            return []
        if code == "InvalidParameterException":
            raise SelfieError(
                "We couldn't find a clear face in that selfie. "
                "Try again facing the camera in good light.") from exc
        raise EventServiceError(f"Face search failed: {code}") from exc
    best = {}
    for match in resp.get("FaceMatches") or []:
        face = match.get("Face") or {}
        media_id = face.get("ExternalImageId")
        if not media_id:
            continue
        similarity = float(match.get("Similarity") or 0)
        if media_id not in best or similarity > best[media_id]:
            best[media_id] = similarity
    return [{"media_id": mid, "similarity": sim}
            for mid, sim in sorted(best.items(), key=lambda kv: -kv[1])
            ][:SEARCH_MAX_FACES]


# ------------------------------------------------------------ delete/expiry
def _delete_prefix_objects(slug: str):
    """Sweep orphan objects under the event prefix (all versions,
    parallel 1000-object batches). Returns (count, ok); ok=False
    means listing/deleting failed and the caller must keep rows
    for retry."""
    if not gallery_s3.configured():
        return 0, True
    return gallery_s3.delete_prefix_versions(event_prefix(slug))


def delete_event_everything(store, event) -> dict:
    """Remove S3 objects, DynamoDB rows and the Rekognition collection.

    Collection deletion is attempted even if S3 cleanup hiccups, and
    rows are deleted last-but-always: face data must not outlive the
    event. Returns a summary dict for the API response / expiry log.
    """
    media = store.list_event_media_by_event(event.id)
    # Biometric data first: if the face collection cannot be deleted,
    # keep every row (tombstone) so expiry/admin delete can retry —
    # never orphan face data by deleting the only record of it.
    collection_deleted = False
    collection_error = None
    if rekognition_configured():
        try:
            collection_deleted = delete_collection(event.collection_id)
        except EventServiceError as exc:
            collection_error = "Face collection deletion failed."
    if collection_error:
        log_event("error", "event_collection_delete_failed",
                  event_id=event.id, error=collection_error)
        return {"slug": event.slug, "media_deleted": 0,
                "orphan_objects_swept": 0, "collection_deleted": False,
                "collection_error": collection_error, "deleted": False}
    keys = []
    for item in media:
        keys.extend([item.s3_key, item.s3_preview_key, item.s3_full_key,
                         getattr(item, "s3_thumb_key", None),
                         getattr(item, "s3_preview_webp_key", None),
                         getattr(item, "s3_thumb_webp_key", None)])
    orphans, sweep_ok = _delete_prefix_objects(event.slug)
    # Prefix purge covers the known keys; per-key parallel delete
    # only mops up legacy keys outside the event prefix.
    outside = [k for k in keys
               if not k.startswith(event_prefix(event.slug))]
    s3_ok = sweep_ok and (not outside or
                          gallery_s3.delete_media_parallel(outside))
    if not (s3_ok and sweep_ok):
        # Keep every row (tombstone) so admin delete / daily expiry
        # retries instead of orphaning objects with no record.
        log_event("error", "event_s3_delete_incomplete", event_id=event.id)
        return {"slug": event.slug, "media_deleted": 0,
                "orphan_objects_swept": orphans,
                "collection_deleted": collection_deleted,
                "s3_error": "Storage deletion failed.",
                "deleted": False}
    store.delete_many("event_media", [item.id for item in media])
    store.delete_event(event.id)
    return {
        "slug": event.slug,
        "media_deleted": len(media),
        "orphan_objects_swept": orphans,
        "collection_deleted": collection_deleted,
        "deleted": True,
    }


def expire_events(store, now: datetime = None) -> list:
    """Delete every event past its retention expiry. Returns summaries.
    One poison event must not block the rest of the sweep."""
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    summaries = []
    for event in store.list_all_events():
        try:
            if is_expired(event, now):
                summaries.append(delete_event_everything(store, event))
        except Exception as exc:
            log_exception("event_expiry_failed", exc,
                          event_id=getattr(event, "id", None))
            summaries.append({"slug": getattr(event, "slug", None),
                              "deleted": False,
                              "error": "Expiry failed; will retry."})
    return summaries
