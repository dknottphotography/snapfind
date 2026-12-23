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

# Rekognition IndexFaces/SearchFacesByImage accept JPEG/PNG only.
EVENT_IMAGE_EXTS = {"jpg", "jpeg", "png"}
SELFIE_MAX_BYTES = 5 * 1024 * 1024  # Rekognition Bytes-input limit
SEARCH_MAX_FACES = 4096

# Test hook: tests inject a fake Rekognition client here.
_rekognition_override = None
_rekognition_cache = None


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
        return int(os.environ.get("EVENTS_SEARCH_CAP_DEFAULT", "2000"))
    except ValueError:
        return 2000


def default_retention_days() -> int:
    try:
        return int(os.environ.get("EVENTS_RETENTION_DAYS_DEFAULT", "60"))
    except ValueError:
        return 60


def expiry_iso(created_at_iso: str, retention_days: int) -> str:
    created = datetime.fromisoformat(created_at_iso)
    return (created + timedelta(days=int(retention_days))).isoformat()


def is_expired(event, now: datetime = None) -> bool:
    if not getattr(event, "expires_at", None):
        return False
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    try:
        return datetime.fromisoformat(event.expires_at) <= now
    except ValueError:
        return False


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
        _rekognition_cache = boto3.client(
            "rekognition", region_name=gallery_s3.region(), **creds)
    return _rekognition_cache


def _error_code(exc) -> str:
    code = getattr(exc, "response", {}).get("Error", {}).get("Code", "")
    return code or exc.__class__.__name__


def ensure_collection(collection_id: str) -> None:
    """Create the event's face collection if absent (idempotent)."""
    client = get_rekognition_client()
    try:
        client.create_collection(CollectionId=collection_id)
    except Exception as exc:
        if _error_code(exc) != "ResourceAlreadyExistsException":
            raise EventServiceError(
                f"Could not create face collection: {_error_code(exc)}") from exc


def delete_collection(collection_id: str) -> bool:
    """Delete the collection; True if deleted, False if already gone."""
    try:
        get_rekognition_client().delete_collection(CollectionId=collection_id)
        return True
    except Exception as exc:
        if _error_code(exc) == "ResourceNotFoundException":
            return False
        raise EventServiceError(
            f"Could not delete face collection: {_error_code(exc)}") from exc


def delete_faces(collection_id: str, face_ids) -> None:
    """Best-effort removal of one photo's faces (media delete/reindex)."""
    face_ids = [f for f in (face_ids or []) if f]
    if not face_ids:
        return
    try:
        get_rekognition_client().delete_faces(
            CollectionId=collection_id, FaceIds=face_ids)
    except Exception:
        pass  # collection delete at event expiry is the backstop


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
    if media.status == "ready" and media.index_status in ("indexed", "no_faces") \
            and not force_reindex:
        return media

    size = gallery_s3.object_size(media.s3_key)
    if size is not None and size > gallery_s3.max_bytes_for("photo"):
        raise GalleryStorageError(
            f"This photo is over the {gallery_s3.MAX_PHOTO_MB} MB limit.")
    client = gallery_s3.get_client()
    try:
        data = client.get_object(
            Bucket=gallery_s3.bucket_name(), Key=media.s3_key)["Body"].read()
    except Exception as exc:
        raise GalleryStorageError(
            "Could not download the original event photo from S3.") from exc
    if not gallery_s3.magic_matches(data, media.filename or media.s3_key):
        raise GalleryStorageError(
            "This file's content does not match its photo type.")

    variant = gallery_s3.corner_variant(data)
    try:
        from PIL import ImageOps as _Ops
        _probe = _Ops.exif_transpose(gallery_s3.open_image_checked(data))
        detected, score, _pos = gallery_s3.detect_existing_logo(_probe)
    except Exception:
        detected, score = False, 0.0
    media.has_logo = bool(detected)
    media.logo_score = float(score or 0)
    preview_bytes, full_bytes = gallery_s3.make_photo_derivatives(
        data, variant, skip_watermark=bool(detected))
    gallery_s3._put_bytes(client, media.s3_preview_key, preview_bytes,
                          "image/jpeg", tier="preview")
    gallery_s3._put_bytes(client, media.s3_full_key, full_bytes,
                          "image/jpeg", tier="full")
    media.wm_variant = variant
    media.status = "ready"

    if force_reindex and media.face_ids:
        delete_faces(event.collection_id, media.face_ids)
        media.face_ids = []
        media.face_count = 0
    try:
        ensure_collection(event.collection_id)
        # S3Object input (15 MB limit) rather than Bytes (5 MB):
        # wedding originals routinely exceed 5 MB.
        resp = get_rekognition_client().index_faces(
            CollectionId=event.collection_id,
            Image={"S3Object": {"Bucket": gallery_s3.bucket_name(),
                                "Name": media.s3_key}},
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
        print(f"[events] indexing failed media={media.id}: "
              f"{type(exc).__name__}: {exc}")
        media.index_error = "Face indexing failed; please retry."
        media.face_count = 0
        media.face_ids = []
    store.put_event_media(media)
    return media


def process_event_object(store, key: str) -> dict:
    """S3-trigger entry: process one snapfind/events/.../originals key."""
    parsed = parse_event_key(key)
    if not parsed or parsed["tier"] != "originals":
        return {"key": key, "status": "ignored-not-event-original"}
    media = store.get_event_media(parsed["media_id"])
    if media is None or media.s3_key != key:
        return {"key": key, "status": "ignored-no-record"}
    event = store.get_event(media.event_id)
    if event is None:
        return {"key": key, "status": "ignored-no-event"}
    if media.status == "ready" and media.index_status in ("indexed", "no_faces"):
        return {"key": key, "status": "already-ready"}
    if media.status == "processing":
        media.status = "uploaded"
    try:
        process_event_media(store, event, media)
        return {"key": key, "status": "ready",
                "index_status": media.index_status,
                "face_count": media.face_count}
    except Exception as exc:
        print(f"[events-derivative] {key} failed: {exc}")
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
            FaceMatchThreshold=float(
                face_threshold() if threshold is None else threshold),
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
            for mid, sim in sorted(best.items(), key=lambda kv: -kv[1])]


# ------------------------------------------------------------ delete/expiry
def _delete_prefix_objects(slug: str) -> int:
    """Best-effort sweep of orphan objects under the event prefix."""
    if not gallery_s3.configured():
        return 0
    keys = []
    try:
        client = gallery_s3.get_client()
        token = None
        while True:
            kwargs = {"Bucket": gallery_s3.bucket_name(),
                      "Prefix": event_prefix(slug)}
            if token:
                kwargs["ContinuationToken"] = token
            resp = client.list_objects_v2(**kwargs)
            keys.extend(o["Key"] for o in resp.get("Contents") or [])
            if not resp.get("IsTruncated"):
                break
            token = resp.get("NextContinuationToken")
    except Exception:
        return 0
    if keys:
        gallery_s3.delete_media(keys)  # version-purging delete
    return len(keys)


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
        print(f"[events] collection delete failed event={event.slug}: "
              f"{collection_error}; rows kept for retry")
        return {"slug": event.slug, "media_deleted": 0,
                "orphan_objects_swept": 0, "collection_deleted": False,
                "collection_error": collection_error, "deleted": False}
    keys = []
    for item in media:
        keys.extend([item.s3_key, item.s3_preview_key, item.s3_full_key])
    if keys:
        gallery_s3.delete_media(keys)
    orphans = _delete_prefix_objects(event.slug)
    for item in media:
        store.delete_event_media(item.id)
    store.delete_event(event.id)
    return {
        "slug": event.slug,
        "media_deleted": len(media),
        "orphan_objects_swept": orphans,
        "collection_deleted": collection_deleted,
        "deleted": True,
    }


def expire_events(store, now: datetime = None) -> list:
    """Delete every event past its retention expiry. Returns summaries."""
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    return [delete_event_everything(store, event)
            for event in store.list_all_events() if is_expired(event, now)]
