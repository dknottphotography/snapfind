"""AWS Lambda entry points for Moments.

handler            API Gateway HTTP API -> Flask app (serverless-wsgi)
derivative_handler S3 ObjectCreated on originals/ -> watermarked
                   preview/full copies (photo) or poster (video),
                   then flips the DynamoDB media record to ready.
"""
import os
import urllib.parse

import serverless_wsgi

from app import app, ensure_admin
import gallery_s3
from store import get_store

ensure_admin()


def handler(event, context):
    return serverless_wsgi.handle_request(app, event, context)


def derivative_handler(event, context):
    store = get_store()
    results = []
    for record in (event or {}).get("Records", []):
        try:
            key = urllib.parse.unquote_plus(
                record["s3"]["object"]["key"])
        except Exception:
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
            store.put_media(item)
            results.append({"key": key, "status": "ready"})
        except Exception as exc:
            # Leave status uploaded; a later complete/watermark call or
            # manual retry can regenerate. Never fail the whole batch.
            print(f"[derivative] {key} failed: {exc}")
            results.append({"key": key, "status": "failed",
                            "error": str(exc)[:300]})
    return {"results": results}
