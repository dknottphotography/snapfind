"""Async fast purge for gallery / folder / event deletes.

Why: deleting a 1,000-photo gallery inline in the API Lambda meant
~4,000 sequential S3 list-versions calls + 1,000 DynamoDB
DeleteItems inside a 29 s HTTP cap — it timed out, the UI hung on
"Deleting…", and a retry restarted from zero (28 Dec 2026).

Flow now:
  API  marks the tombstone (gallery/event status="deleting",
       is_online=False, PIN version bumped; folder media rows
       status="deleting"), returns 202 immediately. The item is
       already invisible to guests and removed from the admin grid.
  Here DerivativeFunction (900 s) purges in parallel batches:
       S3 versions by prefix (one paginated listing per prefix,
       1000-object DeleteObjects chunks sent 16-wide), DynamoDB
       rows via BatchWriteItem (25/request, chunks 8-wide), and
       for events the Rekognition collection first (biometric data
       must not outlive the event).
  The tombstone row is deleted LAST. Any failure keeps it, so a
  repeat DELETE (idempotent), the daily sweep, or a Lambda retry
  resumes exactly where it stopped — already-purged objects/rows
  are no-ops.

Progress: delete_total is set by the API at tombstone time;
delete_done is updated here as batches land, and the admin UI
polls the delete-status endpoint. Remaining media rows are the
ground truth if a progress write is lost.
"""
import json
from concurrent.futures import ThreadPoolExecutor

import events_service
import gallery_s3
from observability import log_event, log_exception

_WORKERS = 16


def _progress(store, kind, rid, done, total):
    try:
        store.update_fields(kind, rid, {
            "delete_done": int(done), "delete_total": int(total)})
    except Exception:
        pass  # progress is cosmetic; remaining rows are truth


def _media_keys(items):
    keys = []
    for item in items:
        keys.extend([getattr(item, "s3_key", None),
                     getattr(item, "s3_preview_key", None),
                     getattr(item, "s3_full_key", None),
                     getattr(item, "s3_thumb_key", None)])
    return [k for k in keys if k]


def _purge_prefixes(prefixes):
    """Purge S3 prefixes in parallel. Returns (objects, ok)."""
    prefixes = [p for p in prefixes if p]
    if not prefixes or not gallery_s3.configured():
        return 0, True
    if len(prefixes) == 1:
        return gallery_s3.delete_prefix_versions(prefixes[0], _WORKERS)
    with ThreadPoolExecutor(max_workers=min(_WORKERS, len(prefixes))) as pool:
        results = list(pool.map(
            lambda p: gallery_s3.delete_prefix_versions(p, _WORKERS),
            prefixes))
    return (sum(n for n, _ok in results),
            all(ok for _n, ok in results))


def purge_gallery(store, gallery_id) -> dict:
    """Purge one tombstoned gallery. Idempotent: a missing gallery
    is already deleted; a live (non-deleting) gallery is refused so
    a stray invoke can never wipe an active gallery."""
    gallery = store.get_gallery(str(gallery_id))
    if gallery is None:
        return {"kind": "gallery", "id": str(gallery_id),
                "deleted": True, "already_gone": True}
    if getattr(gallery, "status", "active") != "deleting":
        return {"kind": "gallery", "id": gallery.id, "deleted": False,
                "error": "Gallery is not marked deleting."}
    items = store.list_media_by_gallery(gallery.id)
    total = int(getattr(gallery, "delete_total", 0) or 0) or len(items)
    slug = gallery_s3._safe_segment(gallery.slug)
    # Prefix purge sweeps originals + previews/full/thumb/poster +
    # orphans + ZIP exports in 3 listings, not 4 calls per photo.
    prefixes = [f"originals/galleries/{slug}/",
                f"previews/galleries/{slug}/",
                f"exports/{gallery.id}/"]
    _objects, s3_ok = _purge_prefixes(prefixes)
    # Legacy keys outside the slug prefixes still get purged.
    outside = [k for k in _media_keys(items)
               if not any(k.startswith(p) for p in prefixes)]
    if outside and gallery_s3.configured():
        s3_ok = gallery_s3.delete_media_parallel(
            outside, _WORKERS) and s3_ok
    if not s3_ok:
        log_event("error", "gallery_purge_s3_incomplete",
                  gallery_id=gallery.id)
        return {"kind": "gallery", "id": gallery.id, "deleted": False,
                "media_remaining": len(items),
                "error": "Storage deletion incomplete; will retry."}
    _progress(store, "galleries", gallery.id, total, total)
    store.delete_many("media", [m.id for m in items])
    store.delete_gallery(gallery.id)
    log_event("info", "gallery_purged", gallery_id=gallery.id,
              media_deleted=len(items))
    return {"kind": "gallery", "id": gallery.id, "deleted": True,
            "media_deleted": len(items)}


def purge_gallery_folder(store, gallery_id, folder) -> dict:
    """Purge one folder's tombstoned media rows (status=deleting).
    The gallery itself stays live; only rows the API marked are
    touched, so a photo moved into the folder after the delete
    started is never swept up."""
    gallery = store.get_gallery(str(gallery_id))
    if gallery is None:
        return {"kind": "folder", "id": str(gallery_id),
                "folder": folder, "deleted": True, "already_gone": True}
    def _effective(m):
        name = (m.folder or "").strip()
        if m.media_type == "video" and name.lower() in ("", "general"):
            return "Wedding Videos"
        return name or "General"

    items = [m for m in store.list_media_by_gallery(gallery.id)
             if m.status == "deleting" and _effective(m) == folder]
    if items and gallery_s3.configured():
        if not gallery_s3.delete_media_parallel(
                _media_keys(items), _WORKERS):
            log_event("error", "folder_purge_s3_incomplete",
                      gallery_id=gallery.id, folder=folder)
            return {"kind": "folder", "id": gallery.id,
                    "folder": folder, "deleted": False,
                    "media_remaining": len(items),
                    "error": "Storage deletion incomplete; will retry."}
    store.delete_many("media", [m.id for m in items])
    # Clear the folder's progress entry + cover if it pointed here.
    try:
        entries = json.loads(
            getattr(gallery, "deleting_folders_json", "[]") or "[]")
    except Exception:
        entries = []
    entries = [e for e in entries
               if not (isinstance(e, dict) and e.get("folder") == folder)]
    fields = {"deleting_folders_json": json.dumps(entries)}
    if gallery.cover_media_id in {m.id for m in items}:
        fields["cover_media_id"] = None
    try:
        store.update_fields("galleries", gallery.id, fields)
    except Exception:
        pass
    log_event("info", "folder_purged", gallery_id=gallery.id,
              folder=folder, media_deleted=len(items))
    return {"kind": "folder", "id": gallery.id, "folder": folder,
            "deleted": True, "media_deleted": len(items)}


def purge_event(store, event_id) -> dict:
    """Purge one tombstoned event: Rekognition collection first
    (face data must not outlive the event), then S3 prefix versions
    in parallel batches, then media rows + event row last."""
    event = store.get_event(str(event_id))
    if event is None:
        return {"kind": "event", "id": str(event_id),
                "deleted": True, "already_gone": True}
    if getattr(event, "status", "active") != "deleting" \
            and not events_service.is_expired(event):
        return {"kind": "event", "id": event.id, "deleted": False,
                "error": "Event is not marked deleting."}
    items = store.list_event_media_by_event(event.id)
    total = int(getattr(event, "delete_total", 0) or 0) or len(items)
    collection_deleted = False
    if events_service.rekognition_configured():
        try:
            collection_deleted = events_service.delete_collection(
                event.collection_id)
        except events_service.EventServiceError:
            log_event("error", "event_purge_collection_failed",
                      event_id=event.id)
            return {"kind": "event", "id": event.id, "deleted": False,
                    "collection_deleted": False,
                    "error": "Face collection deletion failed; "
                             "will retry."}
    _objects, s3_ok = _purge_prefixes(
        [events_service.event_prefix(event.slug)])
    if not s3_ok and items:
        s3_ok = gallery_s3.delete_media_parallel(
            _media_keys(items), _WORKERS)
    if not s3_ok:
        log_event("error", "event_purge_s3_incomplete",
                  event_id=event.id)
        return {"kind": "event", "id": event.id, "deleted": False,
                "collection_deleted": collection_deleted,
                "media_remaining": len(items),
                "error": "Storage deletion incomplete; will retry."}
    _progress(store, "events", event.id, total, total)
    store.delete_many("event_media", [m.id for m in items])
    store.delete_event(event.id)
    log_event("info", "event_purged", event_id=event.id,
              media_deleted=len(items),
              collection_deleted=collection_deleted)
    return {"kind": "event", "id": event.id, "deleted": True,
            "media_deleted": len(items),
            "collection_deleted": collection_deleted}


def purge_failed_media(store, gallery_id, media_ids) -> dict:
    """Purge permanent/exhausted failed rows queued by media GET.

    GET must never delete inline (28 Dec: even 5 sequential S3
    version-deletes + gallery updates timed out the 29 s API
    Lambda -> Server busy, albums 0). Here (900 s) all keys go in
    parallel, rows via BatchWriteItem, re-upload notice written
    once. Re-verifies each row still belongs to the gallery and is
    still permanent/exhausted failed, so a stale/duplicate job can
    never delete a recovered photo."""
    gallery = store.get_gallery(str(gallery_id))
    if gallery is None:
        return {"kind": "failed_media", "id": str(gallery_id),
                "deleted": True, "already_gone": True}
    wanted = {str(i) for i in (media_ids or []) if i}
    items = []
    for m in store.list_media_by_gallery(gallery.id):
        if wanted and m.id not in wanted:
            continue
        exhausted = int(getattr(m, "processing_attempts", 0) or 0) >= 3
        if m.status == "failed" and (exhausted or
                gallery_s3.is_permanent_error(
                    getattr(m, "processing_error", ""))):
            items.append(m)
    if items and gallery_s3.configured():
        if not gallery_s3.delete_media_parallel(
                _media_keys(items), _WORKERS):
            log_event("error", "failed_media_purge_incomplete",
                      gallery_id=gallery.id, count=len(items))
            return {"kind": "failed_media", "id": gallery.id,
                    "deleted": False, "media_remaining": len(items),
                    "error": "Storage deletion incomplete; will retry."}
    store.delete_many("media", [m.id for m in items])
    if items:
        try:
            entries = json.loads(
                getattr(gallery, "reupload_json", "[]") or "[]")
            if not isinstance(entries, list):
                entries = []
        except Exception:
            entries = []
        seen = {(e.get("filename"), e.get("folder") or "")
                for e in entries if isinstance(e, dict)}
        for m in items:
            e = {"filename": m.filename or "photo",
                 "folder": m.folder or ""}
            if (e["filename"], e["folder"]) not in seen:
                entries.append(e)
                seen.add((e["filename"], e["folder"]))
        fields = {"reupload_json": json.dumps(entries[-500:])}
        if gallery.cover_media_id in {m.id for m in items}:
            fields["cover_media_id"] = None
        try:
            store.update_fields("galleries", gallery.id, fields)
        except Exception:
            pass
    log_event("info", "failed_media_purged", gallery_id=gallery.id,
              media_deleted=len(items))
    return {"kind": "failed_media", "id": gallery.id,
            "deleted": True, "media_deleted": len(items),
            "removed_filenames": [m.filename for m in items]}


def run_purge_job(store, payload) -> dict:
    """DerivativeFunction dispatch: {"purge_job": {kind, id, folder}}."""
    payload = payload or {}
    kind = str(payload.get("kind") or "")
    rid = str(payload.get("id") or "")
    try:
        if kind == "gallery":
            return purge_gallery(store, rid)
        if kind == "folder":
            return purge_gallery_folder(
                store, rid, str(payload.get("folder") or ""))
        if kind == "event":
            return purge_event(store, rid)
        if kind == "failed_media":
            return purge_failed_media(
                store, rid, payload.get("media_ids") or [])
    except Exception as exc:
        # Tombstone row survives: repeat DELETE / daily sweep retries.
        log_exception("purge_job_failed", exc, kind=kind, id=rid)
        return {"kind": kind, "id": rid, "deleted": False,
                "error": "Purge failed; will retry."}
    return {"kind": kind, "id": rid, "deleted": False,
            "error": "Unknown purge kind."}


def sweep_deleting(store) -> list:
    """Daily-schedule safety net: finish any tombstone whose async
    invoke was lost (invoke failure, DLQ, deploy mid-delete)."""
    out = []
    try:
        galleries = store.list_all_galleries()
    except Exception as exc:
        log_exception("purge_sweep_galleries_failed", exc)
        galleries = []
    for gallery in galleries:
        if getattr(gallery, "status", "active") == "deleting":
            out.append(run_purge_job(
                store, {"kind": "gallery", "id": gallery.id}))
            continue
        try:
            entries = json.loads(
                getattr(gallery, "deleting_folders_json", "[]") or "[]")
        except Exception:
            entries = []
        for entry in entries:
            if isinstance(entry, dict) and entry.get("folder"):
                out.append(run_purge_job(store, {
                    "kind": "folder", "id": gallery.id,
                    "folder": entry["folder"]}))
    try:
        events = store.list_all_events()
    except Exception as exc:
        log_exception("purge_sweep_events_failed", exc)
        events = []
    for event in events:
        if getattr(event, "status", "active") == "deleting":
            out.append(run_purge_job(
                store, {"kind": "event", "id": event.id}))
    return out
