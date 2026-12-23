"""AWS Lambda entry points for Moments.

handler            API Gateway HTTP API -> Flask app (serverless-wsgi)
derivative_handler S3 ObjectCreated on originals/ -> watermarked
                   preview/full copies (photo) or poster (video),
                   then flips the DynamoDB media record to ready.
                   Also: S3 ObjectCreated on
                   snapfind/events/<slug>/originals/ -> watermarked
                   preview/full + Rekognition IndexFaces; and the
                   daily EventBridge schedule -> delete expired
                   events (S3 + DynamoDB + face collection).
"""
import os
import urllib.parse

import serverless_wsgi

from app import app, ensure_admin
import events_service
import gallery_s3
from store import get_store

ensure_admin()


def handler(event, context):
    return serverless_wsgi.handle_request(app, event, context)


def derivative_handler(event, context):
    store = get_store()
    # Daily EventBridge schedule (template.yaml): expire old events.
    if (event or {}).get("source") == "aws.events" or \
            (event or {}).get("detail-type") == "Scheduled Event":
        expired = events_service.expire_events(store)
        for summary in expired:
            print(f"[events-expiry] deleted {summary}")
        return {"expired": expired}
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
        if item.status == "ready" and item.media_type == "photo":
            results.append({"key": key, "status": "already-ready"})
            continue
        try:
            variant = gallery_s3.generate_derivatives(item)
            if variant:
                item.wm_variant = variant
            item.status = "ready"
            item.processing_error = None
            store.put_media(item)
            results.append({"key": key, "status": "ready"})
        except Exception as exc:
            # Record failed + reason (was: stuck "uploaded" forever,
            # blank tile, no explanation). Admin Retry reprocesses.
            # Never fail the whole batch.
            try:
                item.status = "failed"
                item.processing_error = str(exc)[:300]  # curated storage msg
                store.put_media(item)
            except Exception:
                pass
            print(f"[derivative] {key} failed: {exc}")
            results.append({"key": key, "status": "failed",
                            "error": "Derivative generation failed."})
    return {"results": results}
