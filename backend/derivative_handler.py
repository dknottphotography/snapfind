"""Derivative Lambda entry point (S3 ObjectCreated, SQS-wrapped
S3 events since PR-C, + daily schedule).

Deliberately imports NOTHING from the Flask app / config: this
function has no JWT_SECRET / ADMIN_PASSWORD in its environment (by
design — least privilege), and config.py refuses to start in Lambda
without a JWT secret. Importing app here previously killed the
function at cold start before the handler was even defined (H2):
no derivatives, no face indexing, no expiry deletion.

Handler: derivative_handler.derivative_handler (template.yaml).
"""
import json
import os
import urllib.parse
from datetime import datetime, timedelta, timezone

import events_service
import gallery_s3
import purge_service
import zip_export
from observability import log_event, log_exception
from store import get_store


def _cleanup_deleted_original(key, item=None):
    """Delete won / row gone, but a presigned PUT landed after the
    delete: remove original + every deterministic derivative so
    nothing remains stored in background."""
    keys = [key]
    if item is not None:
        keys.extend([item.s3_preview_key, item.s3_full_key,
                     getattr(item, "s3_thumb_key", None),
                     getattr(item, "s3_preview_webp_key", None),
                     getattr(item, "s3_thumb_webp_key", None)])
    # Derive preview/full/thumb/poster from original key layout:
    # originals/galleries/<slug>/[sub/]<id>-<filename>
    try:
        rest = key[len("originals/"):]
        directory, _, name = rest.rpartition("/")
        media_id, _, filename = name.partition("-")
        stem = filename.rsplit(".", 1)[0] or "file"
        for suffix in ("preview", "full", "thumb", "poster",
                       "preview.webp", "thumb.webp"):
            ext = "" if suffix.endswith(".webp") else ".jpg"
            keys.append(
                f"previews/{directory}/{media_id}-{stem}-{suffix}{ext}")
    except Exception:
        pass
    try:
        gallery_s3.delete_media(keys)
    except Exception as exc:
        log_exception("deleted_original_cleanup_failed", exc, key=key)


def _cleanup_deleted_derivatives(item):
    """Delete won the race: remove preview/full/thumb objects the
    worker may have just written. Original is delete's own job."""
    try:
        gallery_s3.delete_media([
            item.s3_preview_key, item.s3_full_key,
            getattr(item, "s3_thumb_key", None)
            or gallery_s3.thumb_key_for_preview(item.s3_preview_key),
            getattr(item, "s3_preview_webp_key", None),
            getattr(item, "s3_thumb_webp_key", None)])
    except Exception as exc:
        log_exception("deleted_derivative_cleanup_failed", exc,
                      media_id=item.id)


def _mark_failed(store, item, exc, attempts, expected_status=None):
    """C-01: permanent/exhausted failure NEVER deletes the
    original or the DB row. Row stays status=failed with a
    structured error_code; only an explicit photographer
    Delete removes originals. Filename also joins the
    re-upload notice (derived list, M-03, is in app.py)."""
    gallery = store.get_gallery(item.gallery_id)
    if gallery and gallery.cover_media_id == item.id:
        try:
            store.update_fields("galleries", gallery.id,
                                {"cover_media_id": None})
        except Exception as cover_exc:
            log_exception("failed_cover_clear_failed", cover_exc,
                          media_id=item.id)
    try:
        code = gallery_s3.error_code_for(exc)
        updated = store.update_fields("media", item.id, {
            "status": "failed",
            "processing_error": str(exc)[:300],
            "processing_error_code": code,
            "quarantined": code in ("invalid_type", "upload_rejected"),
            "reprocess_queued_at": None,
            "processing_attempts": attempts,
            "content_sha256": getattr(item, "content_sha256", "") or "",
            "perceptual_hash": getattr(item, "perceptual_hash", "") or ""},
            expected=({"status": expected_status}
                      if expected_status else None))
        if not updated:
            # Deleted/deleting while processing: no failed row, no
            # re-upload notice, no resurrection.
            return False
    except Exception as store_exc:
        log_exception("failed_record_failed", store_exc,
                      media_id=item.id)
        return False
    if gallery:
        try:
            entries = json.loads(
                getattr(gallery, "reupload_json", "[]") or "[]")
            if not isinstance(entries, list):
                entries = []
        except Exception:
            entries = []
        e = {"filename": item.filename or "photo",
             "folder": item.folder or ""}
        if e not in entries:
            entries.append(e)
        # A fresh failure clears any earlier banner dismissal for
        # this filename+folder, so the notice reappears.
        try:
            dismissed = json.loads(
                getattr(gallery, "reupload_dismissed_json", "[]")
                or "[]")
            if not isinstance(dismissed, list):
                dismissed = []
        except Exception:
            dismissed = []
        dismissed = [
            d for d in dismissed
            if not (isinstance(d, dict)
                    and d.get("filename") == e["filename"]
                    and (d.get("folder") or "") == e["folder"])]
        try:
            store.update_fields(
                "galleries", gallery.id,
                {"reupload_json": json.dumps(entries[-500:]),
                 "reupload_dismissed_json":
                     json.dumps(dismissed[-500:])})
        except Exception as notice_exc:
            log_exception("reupload_notice_failed", notice_exc,
                          media_id=item.id)
    return True


def _process_gallery_media(store, item, force=False):
    """Generate derivatives for one gallery media item.
    force=True (async reprocess) regenerates even when status is
    already ready (preview-missing case)."""
    # Delete means delete: a queued job holding a stale object
    # must re-check existence/tombstone before storing anything.
    current = store.get_media(item.id)
    if current is None:
        _cleanup_deleted_original(item.s3_key, item)
        return {"key": item.s3_key, "status": "ignored-deleted"}
    item = current
    if item.status == "deleting":
        _cleanup_deleted_original(item.s3_key, item)
        return {"key": item.s3_key, "status": "ignored-deleting"}
    initial_status = item.status or "processing"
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
                    "white": gallery_s3.get_custom_logo_bytes(
                        getattr(owner, "wm_logo_white_key", "") or None),
                    "black": gallery_s3.get_custom_logo_bytes(
                        getattr(owner, "wm_logo_black_key", "") or None),
                }
        except Exception as logo_exc:
            log_exception("derivative_logo_lookup_failed", logo_exc, media_id=item.id)
            logos = {}
        variant = gallery_s3.generate_derivatives(item, logos)
        fields = {
            "status": "ready",
            "processing_error": None,
            "processing_error_code": None,
            "quarantined": False,
            "reprocess_queued_at": None,
            "processing_attempts": 0,
            "has_logo": bool(getattr(item, "has_logo", False)),
            "wm_printed": bool(getattr(item, "wm_printed", False)),
            "wm_state_version": int(
                getattr(item, "wm_state_version", 0) or 0),
            "derivative_version": int(
                getattr(item, "derivative_version", 0) or 0),
            "s3_preview_key": item.s3_preview_key,
            "s3_full_key": item.s3_full_key,
            "logo_score": float(getattr(item, "logo_score", 0) or 0),
            "logo_position": getattr(item, "logo_position", "") or "",
            "logo_needs_review": bool(
                getattr(item, "logo_needs_review", False)),
            "poster_status": getattr(item, "poster_status", "") or "",
            "s3_thumb_key": getattr(item, "s3_thumb_key", None),
            "s3_preview_webp_key": getattr(
                item, "s3_preview_webp_key", None),
            "s3_thumb_webp_key": getattr(
                item, "s3_thumb_webp_key", None),
            "width": int(getattr(item, "width", 0) or 0),
            "height": int(getattr(item, "height", 0) or 0),
            "content_sha256": getattr(item, "content_sha256", "") or "",
            "perceptual_hash": getattr(item, "perceptual_hash", "") or "",
        }
        if variant:
            fields["wm_variant"] = variant
        # Field-level + conditional on the status we started from:
        # a record deleted/deleting while processing is never
        # resurrected, and derivative objects written during the
        # race are cleaned up. A row that merely moved to another
        # live status (duplicate worker) keeps its objects.
        if not store.update_fields(
                "media", item.id, fields,
                expected={"status": initial_status}):
            current = store.get_media(item.id)
            if current is None or current.status == "deleting":
                _cleanup_deleted_derivatives(item)
                return {"key": item.s3_key, "status": "ignored-deleted"}
            return {"key": item.s3_key, "status": "ignored-stale"}
        return {"key": item.s3_key, "status": "ready",
                "poster_status": fields["poster_status"]}
    except Exception as exc:
        attempts=int(getattr(item,"processing_attempts",0) or 0)+1
        if not gallery_s3.is_permanent_error(exc) and attempts<3:
            # Transient: worker counts the attempt, re-raise for
            # Lambda retry. Original + row always kept (C-01).
            try:
                if not store.update_fields("media", item.id, {
                        "processing_attempts": attempts,
                        "processing_error": str(exc)[:300],
                        "processing_error_code":
                            gallery_s3.error_code_for(exc)},
                        expected={"status": initial_status}):
                    current = store.get_media(item.id)
                    if current is None or current.status == "deleting":
                        _cleanup_deleted_derivatives(item)
                        return {"key": item.s3_key,
                                "status": "ignored-deleted"}
            except Exception as store_exc:
                log_exception("transient_record_failed", store_exc,
                              media_id=item.id)
            log_exception("derivative_transient_retry", exc,
                          media_id=item.id, gallery_id=item.gallery_id)
            raise
        log_exception("derivative_failed", exc, media_id=item.id,
                      gallery_id=item.gallery_id, attempts=attempts)
        if not _mark_failed(store, item, exc, attempts,
                            expected_status=initial_status):
            current = store.get_media(item.id)
            if current is None or current.status == "deleting":
                _cleanup_deleted_derivatives(item)
                return {"key": item.s3_key, "status": "ignored-deleted"}
        return {"key": item.s3_key, "status": "failed",
                "filename": item.filename,
                "error": "Derivative generation failed; "
                         "original kept."}


def _process_s3_key(store, key):
    """One landed original key (direct S3 or SQS-wrapped, same
    path). Returns a result dict, or None for keys this function
    ignores. Transient failures re-raise (attempts<3 in the
    gallery/event workers); permanent failures return
    status=failed with the original kept (C-01);
    already-ready/deleting are idempotent successes."""
    if key.startswith("snapfind/events/"):
        # Event originals get derivatives + face indexing;
        # previews/full writes under the same prefix are ignored
        # inside process_event_object.
        return events_service.process_event_object(store, key)
    if not key.startswith("originals/"):
        return None
    media_id = gallery_s3.media_id_from_key(key)
    if not media_id:
        return {"key": key, "status": "ignored-no-media-id"}
    item = store.get_media(media_id)
    if item is None:
        # Presign creates the row before any PUT URL exists, so
        # a landed original with no row is a deleted upload.
        _cleanup_deleted_original(key)
        return {"key": key, "status": "ignored-no-record"}
    return _process_gallery_media(store, item)


def _process_s3_records(store, records):
    results = []
    for record in records or []:
        try:
            key = urllib.parse.unquote_plus(
                record["s3"]["object"]["key"])
        except Exception:
            continue
        result = _process_s3_key(store, key)
        if result is not None:
            results.append(result)
    return results



_sqs_client = None


def _get_sqs_client():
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


def _send_queue_message(payload):
    queue_url = (os.environ.get("DERIVATIVE_QUEUE_URL") or "").strip()
    if not queue_url:
        raise RuntimeError("DERIVATIVE_QUEUE_URL is not set")
    _get_sqs_client().send_message(
        QueueUrl=queue_url, MessageBody=json.dumps(payload))


def _parse_stamp(raw):
    try:
        stamp = datetime.fromisoformat(str(raw))
    except (TypeError, ValueError):
        return None
    if stamp.tzinfo is not None:
        stamp = stamp.astimezone(timezone.utc).replace(tzinfo=None)
    return stamp


def _sweeper_candidates(store, now):
    """Stale uploaded/processing rows, oldest first.

    Stale = created/queued stamp at least 10 minutes old.
    Cooldown = reprocess_queued_at within 15 minutes is never
    requeued, so a queued bulk burst drains through SQS instead
    of the sweeper piling duplicate messages on top of it.
    """
    candidates = []
    for kind, rows in (("media", store.list_all_media()),
                       ("event_media", store.list_all_event_media())):
        for item in rows or []:
            if getattr(item, "status", None) not in (
                    "uploaded", "processing"):
                continue
            queued = _parse_stamp(
                getattr(item, "reprocess_queued_at", None))
            if queued is not None and \
                    now - queued < timedelta(minutes=15):
                continue
            stamp = queued or _parse_stamp(
                getattr(item, "created_at", None))
            if stamp is None or now - stamp < timedelta(minutes=10):
                continue
            candidates.append((stamp, kind, item))
    candidates.sort(key=lambda entry: entry[0])
    return candidates


def run_sweeper(store, now=None):
    """PR-D stuck-upload sweeper (bounded, never deletes).

    Requeues at most 50 stale uploaded/processing rows per run
    through DerivativeQueue, only when the original object has
    actually landed in S3. Missing/transient-check rows are
    left untouched (originals/rows never deleted here, C-01);
    the claim stamp is written before enqueue and reverted if
    the send fails, so the next run can retry after cooldown.
    """
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    summary = {"scanned_candidates": 0, "requeued": 0,
               "skipped_missing_original": 0,
               "skipped_check_failed": 0, "skipped_parent_gone": 0,
               "enqueue_failed": 0}
    if not (os.environ.get("DERIVATIVE_QUEUE_URL") or "").strip():
        summary["skipped_no_queue"] = True
        return summary
    candidates = _sweeper_candidates(store, now)
    summary["scanned_candidates"] = len(candidates)
    for _stamp, kind, item in candidates:
        if summary["requeued"] >= 50:
            break
        # Parent tombstone/expiry owns deletion; never resurrect.
        if kind == "media":
            gallery = store.get_gallery(item.gallery_id)
            if gallery is None or \
                    getattr(gallery, "status", "active") == "deleting":
                summary["skipped_parent_gone"] += 1
                continue
        else:
            event = store.get_event(item.event_id)
            if event is None or \
                    getattr(event, "status", "active") == "deleting" or \
                    events_service.is_expired(event):
                summary["skipped_parent_gone"] += 1
                continue
        try:
            landed = bool(item.s3_key
                          and gallery_s3.object_exists(item.s3_key))
        except Exception as exc:
            log_exception("sweeper_object_check_failed", exc,
                          media_id=item.id, kind=kind)
            summary["skipped_check_failed"] += 1
            continue
        if not landed:
            summary["skipped_missing_original"] += 1
            continue
        previous_status = item.status
        previous_queued = getattr(item, "reprocess_queued_at", None)
        now_iso = now.isoformat()
        claimed = store.update_fields(
            kind, item.id,
            {"status": "processing",
             "reprocess_queued_at": now_iso},
            expected={"status": previous_status})
        if not claimed:
            continue
        payload = ({"type": "reprocess_media",
                    "media_id": str(item.id), "force": False}
                   if kind == "media" else
                   {"type": "event_media",
                    "event_id": str(item.event_id),
                    "media_id": str(item.id)})
        try:
            _send_queue_message(payload)
        except Exception as exc:
            log_exception("sweeper_enqueue_failed", exc,
                          media_id=item.id, kind=kind)
            summary["enqueue_failed"] += 1
            try:
                store.update_fields(
                    kind, item.id,
                    {"status": previous_status,
                     "reprocess_queued_at": previous_queued},
                    expected={"status": "processing",
                              "reprocess_queued_at": now_iso})
            except Exception as revert_exc:
                log_exception("sweeper_claim_revert_failed",
                              revert_exc, media_id=item.id, kind=kind)
            continue
        summary["requeued"] += 1
    log_event("info", "derivative_sweeper",
              summary=str(summary)[:500])
    return summary


def _process_custom_message(store, body):
    """PR-D custom queue messages (reprocess/repair/sweeper).

    Unknown shapes raise so the message fails toward the DLQ
    instead of being silently dropped. Transient worker
    failures propagate from the gallery/event workers exactly
    as on the S3 path (attempts<3 budget, originals kept).
    """
    msg_type = (body or {}).get("type")
    if msg_type == "reprocess_media" or \
            (body or {}).get("reprocess_media_ids"):
        ids = ([body.get("media_id")] if msg_type else
               list(body.get("reprocess_media_ids") or [])[:50])
        results = []
        for media_id in ids:
            item = store.get_media(str(media_id or ""))
            if item is None:
                results.append({"id": str(media_id),
                                "status": "ignored-no-record"})
                continue
            results.append(_process_gallery_media(
                store, item, force=bool(body.get("force", True))))
        return results
    if msg_type == "event_media":
        item = store.get_event_media(str(body.get("media_id") or ""))
        if item is None or \
                item.event_id != str(body.get("event_id") or ""):
            return [{"id": str(body.get("media_id")),
                     "status": "ignored-no-record"}]
        return [_process_s3_key(store, item.s3_key)]
    raise ValueError("unknown derivative queue message type: %r"
                     % (msg_type,))


def _is_sqs_event(event):
    records = (event or {}).get("Records") or []
    return bool(records) and all(
        isinstance(r, dict)
        and (r.get("eventSource") == "aws:sqs" or "body" in r)
        for r in records)


def _handle_sqs_event(store, event):
    """PR-C SQS consumer (ReportBatchItemFailures).

    Each message body is the JSON S3 event S3 sends to the queue
    (PR-E cutover) or a PR-D custom reprocess/sweeper message. Transient
    worker failure -> only that messageId in batchItemFailures,
    so SQS redelivers it (maxReceiveCount 3 -> DLQ) without
    retrying healthy siblings. Permanent failure /
    already-ready / deleting return normally from the workers
    and succeed at queue level. A malformed body also fails the
    message so it lands in the DLQ for inspection instead of
    being silently dropped; the S3 test event succeeds.
    """
    failures = []
    for record in (event or {}).get("Records", []):
        message_id = record.get("messageId")
        try:
            body = json.loads(record.get("body") or "{}")
            if isinstance(body, dict) and \
                    body.get("Event") == "s3:TestEvent":
                continue
            if isinstance(body, dict) and (
                    body.get("type")
                    or body.get("reprocess_media_ids")):
                _process_custom_message(store, body)
            else:
                _process_s3_records(
                    store, (body or {}).get("Records", []))
        except Exception as exc:
            log_exception("derivative_sqs_message_failed", exc,
                          message_id=message_id)
            if message_id:
                failures.append({"itemIdentifier": message_id})
    return {"batchItemFailures": failures}


def derivative_handler(event, context):
    store = get_store()
    # PR-C: SQS-wrapped S3 events (queue consumer; direct S3
    # notification stays live until PR-E cutover, dual delivery
    # is safe via already-ready/deleting idempotency).
    if _is_sqs_event(event):
        return _handle_sqs_event(store, event)
    # PR-D sweeper schedule carries {"sweeper": true} and also
    # source=aws.events; it must dispatch BEFORE the generic
    # scheduled-event expiry branch below.
    if (event or {}).get("sweeper"):
        return {"sweeper": run_sweeper(store)}
    # Daily EventBridge schedule (template.yaml): expire old events.
    if (event or {}).get("source") == "aws.events" or \
            (event or {}).get("detail-type") == "Scheduled Event":
        expired = events_service.expire_events(store)
        for summary in expired:
            log_event("info", "events_expiry", summary=str(summary)[:500])
        # Safety net: finish delete tombstones whose async invoke
        # was lost (invoke failure / DLQ / deploy mid-delete).
        purged = purge_service.sweep_deleting(store)
        for summary in purged:
            log_event("info", "purge_sweep", summary=str(summary)[:500])
        return {"expired": expired, "purged": purged}
    # Server-side bulk ZIP queued by the API Lambda (guest Download
    # all/album): streams S3 objects into one exports/ ZIP object.
    # Async fast delete queued by the API Lambda: tombstone was
    # already marked + 202 returned; purge S3 versions / DynamoDB
    # rows / Rekognition here (900 s, parallel batches).
    purge_payload = (event or {}).get("purge_job")
    if purge_payload:
        return purge_service.run_purge_job(store, purge_payload)
    zip_payload = (event or {}).get("zip_export")
    if zip_payload:
        return zip_export.build_zip(store, zip_payload)
    # Async reprocess queued by the API Lambda (admin Retry /
    # Retry-all): generation happens here (300s), not in the 29s
    # API Lambda where large photos caused gateway 502s.
    # Bulk face reindex queued by the API Lambda (admin
    # reindex-failed): only rows the API claimed (index_status
    # failed -> pending) for that event; a photo already indexed
    # by a duplicate invoke is skipped, never double-indexed.
    reindex_items = (event or {}).get("reindex_event_media")
    if reindex_items:
        results = []
        for entry in list(reindex_items)[:50]:
            if not isinstance(entry, dict):
                continue
            item = store.get_event_media(str(entry.get("media_id") or ""))
            if item is None or item.event_id != str(entry.get("event_id") or ""):
                results.append({"id": str(entry.get("media_id")),
                                "status": "ignored-no-record"})
                continue
            if item.status == "deleting":
                results.append({"id": item.id,
                                "status": "ignored-deleting"})
                continue
            if item.index_status not in ("failed", "pending"):
                results.append({"id": item.id, "status": "already-indexed",
                                "index_status": item.index_status})
                continue
            ev = store.get_event(item.event_id)
            if ev is None or events_service.is_expired(ev):
                results.append({"id": item.id, "status": "ignored-event-expired"})
                continue
            try:
                events_service.process_event_media(
                    store, ev, item, force_reindex=True)
                results.append({"id": item.id, "status": item.status,
                                "index_status": item.index_status})
            except Exception as exc:
                log_exception("event_bulk_reindex_failed", exc,
                              media_id=item.id)
                attempts = int(getattr(
                    item, "processing_attempts", 0) or 0) + 1
                try:
                    store.update_fields("event_media", item.id, {
                        "status": "failed"
                        if gallery_s3.is_permanent_error(exc)
                        or attempts >= 3 else item.status,
                        "processing_attempts": attempts,
                        "processing_error": str(exc)[:300],
                        "processing_error_code":
                            gallery_s3.error_code_for(exc),
                        "index_status": "failed",
                        "index_error": "Photo processing failed; "
                                       "original kept — please "
                                       "retry or re-upload."},
                        expected={"status": item.status})
                except Exception as store_exc:
                    log_exception("event_failure_record_failed",
                                  store_exc, media_id=item.id)
                results.append({"id": item.id, "status": "failed",
                                "error": "Event photo processing failed."})
        return {"results": results}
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
    # Direct S3 ObjectCreated (pre-PR-E routing, unchanged):
    # transient failure re-raises for Lambda async retry.
    return {"results": _process_s3_records(
        store, (event or {}).get("Records", []))}
