"""Derivative Lambda entry point (S3 ObjectCreated + daily schedule).

Deliberately imports NOTHING from the Flask app / config: this
function has no JWT_SECRET / ADMIN_PASSWORD in its environment (by
design — least privilege), and config.py refuses to start in Lambda
without a JWT secret. Importing app here previously killed the
function at cold start before the handler was even defined (H2):
no derivatives, no face indexing, no expiry deletion.

Handler: derivative_handler.derivative_handler (template.yaml).
"""
import urllib.parse

import events_service
import gallery_s3
from store import get_store


def _process_gallery_media(store, item, force=False):
    """Generate derivatives for one gallery media item.
    force=True (async reprocess) regenerates even when status is
    already ready (preview-missing case)."""
    if item.status == "ready" and item.media_type == "photo" and not force:
        return {"key": item.s3_key, "status": "already-ready"}
    try:
        # generate_derivatives fail-closed validates magic bytes
        # (photo decode / video ftyp etc.) before anything is
        # marked ready; the S3 trigger bypasses /complete.
        # Custom-logo lookup must NEVER fail a photo: if the
        # galleries/users read is denied/unavailable, fall back
        # to the built-in logo and still make the preview.
        # (26 Dec 2026: logo settings added this lookup before
        # DerivativeFunction IAM/env covered those tables, so
        # every upload failed AccessDenied GetItem.)
        logos = {}
        try:
            gallery = store.get_gallery(item.gallery_id)
            owner = store.get_user(gallery.admin_id) if gallery else None
            if owner:
                logos = {
                    "white": gallery_s3.get_object_bytes(
                        getattr(owner, "wm_logo_white_key", "") or None),
                    "black": gallery_s3.get_object_bytes(
                        getattr(owner, "wm_logo_black_key", "") or None),
                }
        except Exception as logo_exc:
            print(f"[derivative] logo lookup failed, built-in logo: {logo_exc}")
            logos = {}
        variant = gallery_s3.generate_derivatives(item, logos)
        fields = {
            "status": "ready",
            "processing_error": None,
            "reprocess_queued_at": None,
            "has_logo": bool(getattr(item, "has_logo", False)),
            "logo_score": float(getattr(item, "logo_score", 0) or 0),
            "poster_status": getattr(item, "poster_status", "") or "",
            "width": int(getattr(item, "width", 0) or 0),
            "height": int(getattr(item, "height", 0) or 0),
        }
        if variant:
            fields["wm_variant"] = variant
        # Field-level + conditional: a record deleted while
        # processing is never resurrected.
        if not store.update_fields("media", item.id, fields):
            return {"key": item.s3_key, "status": "ignored-deleted"}
        return {"key": item.s3_key, "status": "ready",
                "poster_status": fields["poster_status"]}
    except Exception as exc:
        # Record failed + reason (was: stuck "uploaded" forever,
        # blank tile, no explanation). Admin Retry reprocesses.
        # Never fail the whole batch.
        try:
            store.update_fields("media", item.id, {
                "status": "failed",
                "processing_error": str(exc)[:300],
                "reprocess_queued_at": None,
            })
        except Exception:
            pass
        print(f"[derivative] {item.s3_key} failed: {exc}")
        return {"key": item.s3_key, "status": "failed",
                "error": "Derivative generation failed."}


def derivative_handler(event, context):
    store = get_store()
    # Daily EventBridge schedule (template.yaml): expire old events.
    if (event or {}).get("source") == "aws.events" or \
            (event or {}).get("detail-type") == "Scheduled Event":
        expired = events_service.expire_events(store)
        for summary in expired:
            print(f"[events-expiry] {summary}")
        return {"expired": expired}
    # Async reprocess queued by the API Lambda (admin Retry /
    # Retry-all): generation happens here (300s), not in the 29s
    # API Lambda where large photos caused gateway 502s.
    reprocess_ids = (event or {}).get("reprocess_media_ids")
    if reprocess_ids:
        results = []
        for media_id in list(reprocess_ids)[:50]:
            item = store.get_media(str(media_id))
            if item is None:
                results.append({"id": str(media_id),
                                "status": "ignored-no-record"})
                continue
            results.append(_process_gallery_media(store, item, force=True))
        return {"results": results}
    results = []
    for record in (event or {}).get("Records", []):
        try:
            key = urllib.parse.unquote_plus(
                record["s3"]["object"]["key"])
        except Exception:
            continue
        if key.startswith("snapfind/events/"):
            # Event originals get derivatives + face indexing;
            # previews/full writes under the same prefix are ignored
            # inside process_event_object.
            results.append(events_service.process_event_object(store, key))
            continue
        if not key.startswith("originals/"):
            continue
        media_id = gallery_s3.media_id_from_key(key)
        if not media_id:
            results.append({"key": key, "status": "ignored-no-media-id"})
            continue
        item = store.get_media(media_id)
        if item is None:
            results.append({"key": key, "status": "ignored-no-record"})
            continue
        results.append(_process_gallery_media(store, item))
    return {"results": results}
