"""Server-side bulk ZIP for couple galleries (27 Dec 2026).

The browser-made ZIP (lib/zipDownload.js) had to split a wedding into
30-100 photo part ZIPs because the phone held every photo in RAM.
Here the DerivativeFunction Lambda streams each S3 object straight
into one ZIP object under exports/ via multipart upload: memory use
is one 16 MB part buffer regardless of gallery size, and the guest
just polls a status endpoint, then downloads one file from S3.

Job state is a small JSON object next to the ZIP
(exports/<gallery_id>/<job_id>.json) — no new DynamoDB table. The
job id is a hash of gallery + role + scope + download mode + the
selected media ids, so the couple and family tapping "Download all"
share one build, and re-tapping after closing the tab reattaches to
the same job instead of rebuilding. The status endpoint is gated by
the gallery PIN token AND the role that created the job, so a guest
PIN can never collect a client-originals ZIP.

ZIP framing is store-method (photos/videos are already compressed)
with data descriptors, because each file's CRC is only known after
streaming it; ZIP64 extras appear only when a size/offset/count
actually exceeds the classic limits. Sizes come from a HEAD pass
before streaming (missing originals are skipped and reported, never
a truncated entry); a mid-stream failure aborts the whole job rather
than delivering a corrupt archive.

Cleanup: exports/ objects expire via the bucket lifecycle rule
(README step 5: 1-day expiration + noncurrent + abort incomplete
multipart). Presigned download URLs last 1 hour and can be re-issued
from the status endpoint while the object lives.
"""
import binascii
import hashlib
import json
import os
import re
import struct
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import gallery_s3
from observability import log_event, log_exception

PART_SIZE = 16 * 1024 * 1024       # multipart part buffer (RAM bound)
READ_CHUNK = 1024 * 1024
HEAD_WORKERS = 16
MAX_FILES = 20000                  # central directory stays in RAM
PRESIGN_SECONDS = 3600
ZIP_TTL_SECONDS = int(os.environ.get("ZIP_EXPORT_TTL_SECONDS", 24 * 3600))
STALE_RUNNING_SECONDS = 20 * 60    # worker timeout is 15 min

_LOCAL_SIG = 0x04034B50
_CENTRAL_SIG = 0x02014B50
_EOCD_SIG = 0x06054B50
_EOCD64_SIG = 0x06064B50
_EOCD64_LOC_SIG = 0x07064B50
_DESCRIPTOR_SIG = 0x08074B50
_FLAG_UTF8_DESCRIPTOR = 0x0808
_U32_MAX = 0xFFFFFFFF
_U16_MAX = 0xFFFF


class ZipExportError(Exception):
    def __init__(self, message, status=400, code="zip_export_error"):
        super().__init__(message)
        self.status = status
        self.code = code


# ------------------------------------------------------------ selection
def _effective_folder(folder, media_type):
    """Mirror app._effective_folder (kept local: this module must not
    import the Flask app — the derivative Lambda has no JWT secret)."""
    folder = (folder or "").strip()
    if media_type == "video" and folder.lower() in ("", "general"):
        return "Wedding Videos"
    return folder


def locked_folder_names(gallery):
    """Album names the photographer locked (album_meta_json), lower-cased.
    Defensive: galleries without the field have no locked albums."""
    raw = getattr(gallery, "album_meta_json", None)
    try:
        meta = json.loads(raw or "{}")
    except Exception:
        return set()
    if not isinstance(meta, dict):
        return set()
    return {str(name).strip().lower() for name, info in meta.items()
            if isinstance(info, dict) and info.get("locked")}


def download_mode_for(gallery, role):
    mode = (getattr(gallery, "client_download", None) if role == "client"
            else getattr(gallery, "guest_download", None)) or "optimized"
    return mode if mode in ("originals", "optimized", "off") else "optimized"


def gallery_is_live(gallery):
    if not getattr(gallery, "is_online", True):
        return False
    expiry = (getattr(gallery, "expiry_date", None) or "").strip()
    if expiry:
        today = datetime.now(timezone.utc).date().isoformat()
        if today > expiry[:10]:
            return False
    return True


def _safe_segment(name, fallback="file"):
    name = re.sub(r"[/\\\x00-\x1f\x7f]+", "-", str(name or "")).strip()
    name = name.strip(". ")
    return (name[:120] or fallback)


def _unique_names(names):
    seen, out = {}, []
    for name in names:
        key = name.lower()
        if key not in seen:
            seen[key] = 1
            out.append(name)
            continue
        seen[key] += 1
        stem, dot, ext = name.rpartition(".")
        candidate = f"{stem} ({seen[key]}).{ext}" if dot and "/" not in ext \
            else f"{name} ({seen[key]})"
        while candidate.lower() in seen:
            seen[key] += 1
            candidate = f"{stem} ({seen[key]}).{ext}" if dot and "/" not in ext \
                else f"{name} ({seen[key]})"
        seen[candidate.lower()] = 1
        out.append(candidate)
    return out


def select_entries(gallery, media, kind, album, mode):
    """[{media_id, key, arcname}] the guest may download, in gallery
    order. Raises ZipExportError for downloads-off / locked album."""
    if mode == "off":
        raise ZipExportError("Downloads are off for this gallery.",
                             status=403, code="downloads_off")
    locked = locked_folder_names(gallery)
    album_norm = (album or "").strip().lower() or None
    if album_norm and album_norm in locked:
        raise ZipExportError("This album is locked by your photographer.",
                             status=403, code="album_locked")
    entries = []
    for item in media or []:
        code = str(getattr(item, "processing_error_code", "") or "")
        err = str(getattr(item, "processing_error", "") or "").lower()
        if bool(getattr(item, "quarantined", False)) or code in (
                "invalid_type", "upload_rejected") or \
                "content does not match" in err or \
                "upload rejected" in err:
            continue
        media_type = item.media_type or "photo"
        if kind == "video":
            if media_type != "video" or item.status not in ("ready", "uploaded"):
                continue
        else:
            if media_type == "video" or item.status != "ready":
                continue
        folder = _effective_folder(item.folder, media_type) or "General"
        if folder.lower() in locked:
            continue
        if album_norm and folder.lower() != album_norm:
            continue
        if media_type == "photo" and mode == "optimized":
            key = item.s3_full_key or item.s3_preview_key
            filename = os.path.splitext(item.filename or "photo")[0] + ".jpg"
        else:
            # Originals mode, and videos in both modes (there is no
            # watermarked video copy — same rule as single download).
            key = item.s3_key
            filename = item.filename or ("video.mp4" if media_type == "video"
                                         else "photo.jpg")
        if not key:
            continue
        arcname = _safe_segment(filename)
        if not album_norm:
            arcname = f"{_safe_segment(folder, 'General')}/{arcname}"
        entries.append({"media_id": item.id, "key": key, "arcname": arcname})
    names = _unique_names([e["arcname"] for e in entries])
    for entry, name in zip(entries, names):
        entry["arcname"] = name
    if len(entries) > MAX_FILES:
        raise ZipExportError(
            "This gallery is too large for one ZIP — please ask your "
            "photographer.", status=413, code="zip_too_large")
    return entries


def job_id_for(gallery_id, role, kind, album, mode, entries):
    fingerprint = hashlib.sha256()
    fingerprint.update(
        f"{gallery_id}|{role}|{kind}|{(album or '').strip().lower()}|{mode}"
        .encode())
    for entry in entries:
        fingerprint.update(b"|")
        fingerprint.update(str(entry["media_id"]).encode())
    return fingerprint.hexdigest()[:32]


def zip_filename(gallery, kind, album):
    label = _safe_segment(getattr(gallery, "name", "") or "gallery", "gallery")
    scope = _safe_segment(album, "album") if album else (
        "videos" if kind == "video" else "photos")
    return f"{label} - {scope}.zip"


def export_keys(gallery_id, job_id):
    base = f"exports/{gallery_id}/{job_id}"
    return f"{base}.zip", f"{base}.json"


# ------------------------------------------------------------ job state
def _client():
    return gallery_s3.get_client()


def write_status(gallery_id, job_id, status):
    _zip_key, status_key = export_keys(gallery_id, job_id)
    _client().put_object(
        Bucket=gallery_s3.bucket_name(), Key=status_key,
        Body=json.dumps(status).encode(),
        ContentType="application/json",
        Tagging="moments-tier=export")


def read_status(gallery_id, job_id):
    _zip_key, status_key = export_keys(gallery_id, job_id)
    raw = gallery_s3.get_object_bytes(status_key)
    if not raw:
        return None
    try:
        status = json.loads(raw)
    except Exception:
        return None
    return status if isinstance(status, dict) else None


def _now():
    return int(time.time())


def new_status(gallery, job_id, role, kind, album, mode, entries):
    now = _now()
    return {
        "job_id": job_id,
        "gallery_id": gallery.id,
        "role": role,
        "kind": kind,
        "album": album or "",
        "mode": mode,
        "state": "queued",          # queued|running|ready|failed
        "done": 0,
        "total": len(entries),
        "bytes_done": 0,
        "bytes_total": 0,
        "file_count": 0,
        "skipped": [],
        "size_bytes": 0,
        "filename": zip_filename(gallery, kind, album),
        "error": "",
        "created_at": now,
        "updated_at": now,
        "expires_at": now + ZIP_TTL_SECONDS,
    }


def public_status(status):
    """Status as the guest may see it (no S3 keys / gallery id)."""
    total = int(status.get("total") or 0)
    done = int(status.get("done") or 0)
    bytes_total = int(status.get("bytes_total") or 0)
    bytes_done = int(status.get("bytes_done") or 0)
    percent = 100 if status.get("state") == "ready" else (
        int(bytes_done * 100 / bytes_total) if bytes_total else
        int(done * 100 / total) if total else 0)
    return {
        "job_id": status.get("job_id"),
        "state": status.get("state"),
        "done": done,
        "total": total,
        "percent": max(0, min(100, percent)),
        "bytes_done": bytes_done,
        "bytes_total": bytes_total,
        "file_count": int(status.get("file_count") or 0),
        "skipped_count": len(status.get("skipped") or []),
        "size_bytes": int(status.get("size_bytes") or 0),
        "filename": status.get("filename") or "",
        "error": status.get("error") or "",
        "expires_at": int(status.get("expires_at") or 0),
    }


# ------------------------------------------------------- streaming writer
class _MultipartWriter:
    """Buffers ZIP bytes and uploads 16 MB parts; RAM stays bounded
    no matter how large the archive grows."""

    def __init__(self, client, key, filename):
        self.client = client
        self.key = key
        self.buffer = bytearray()
        self.parts = []
        self.offset = 0
        resp = client.create_multipart_upload(
            Bucket=gallery_s3.bucket_name(), Key=key,
            ContentType="application/zip",
            ContentDisposition=(
                f'attachment; filename="{gallery_s3._safe_filename(filename)}"'),
            Tagging="moments-tier=export")
        self.upload_id = resp["UploadId"]

    def write(self, data):
        if not data:
            return
        self.buffer += data
        self.offset += len(data)
        while len(self.buffer) >= PART_SIZE:
            self._flush(bytes(self.buffer[:PART_SIZE]))
            del self.buffer[:PART_SIZE]

    def _flush(self, chunk):
        number = len(self.parts) + 1
        resp = self.client.upload_part(
            Bucket=gallery_s3.bucket_name(), Key=self.key,
            UploadId=self.upload_id, PartNumber=number, Body=chunk)
        self.parts.append({"PartNumber": number, "ETag": resp["ETag"]})

    def complete(self):
        if self.buffer or not self.parts:
            self._flush(bytes(self.buffer))
            self.buffer = bytearray()
        self.client.complete_multipart_upload(
            Bucket=gallery_s3.bucket_name(), Key=self.key,
            UploadId=self.upload_id,
            MultipartUpload={"Parts": self.parts})

    def abort(self):
        try:
            self.client.abort_multipart_upload(
                Bucket=gallery_s3.bucket_name(), Key=self.key,
                UploadId=self.upload_id)
        except Exception:
            pass  # lifecycle abort rule is the backstop


def _dos_datetime(epoch=None):
    dt = datetime.fromtimestamp(epoch or _now(), tz=timezone.utc)
    year = max(1980, min(2107, dt.year))
    dos_date = ((year - 1980) << 9) | (dt.month << 5) | dt.day
    dos_time = (dt.hour << 11) | (dt.minute << 5) | (dt.second // 2)
    return dos_time, dos_date


def _zip64_extra(values):
    return struct.pack("<HH", 0x0001, 8 * len(values)) + b"".join(
        struct.pack("<Q", v) for v in values)


def _local_header(name_bytes, size, offset, dos_time, dos_date):
    """Store-method header; CRC/sizes follow in a data descriptor.
    ZIP64 extra only when this entry itself needs it."""
    zip64 = size >= _U32_MAX or offset >= _U32_MAX
    extra = _zip64_extra([size, size]) if zip64 else b""
    header = struct.pack(
        "<IHHHHHIIIHH", _LOCAL_SIG, 45 if zip64 else 20,
        _FLAG_UTF8_DESCRIPTOR, 0, dos_time, dos_date, 0,
        _U32_MAX if zip64 else 0, _U32_MAX if zip64 else 0,
        len(name_bytes), len(extra))
    return header + name_bytes + extra, zip64


def _descriptor(crc, size, zip64):
    if zip64:
        return struct.pack("<IIQQ", _DESCRIPTOR_SIG, crc, size, size)
    return struct.pack("<IIII", _DESCRIPTOR_SIG, crc, size, size)


def _central_directory(records, dos_time, dos_date):
    out = bytearray()
    for record in records:
        name = record["name_bytes"]
        size, offset = record["size"], record["offset"]
        zip64_values = []
        size_field = offset_field = None
        if size >= _U32_MAX:
            zip64_values += [size, size]
            size_field = _U32_MAX
        if offset >= _U32_MAX:
            zip64_values.append(offset)
            offset_field = _U32_MAX
        extra = _zip64_extra(zip64_values) if zip64_values else b""
        out += struct.pack(
            "<IHHHHHHIIIHHHHHII", _CENTRAL_SIG,
            45 if zip64_values else 20, 45 if zip64_values else 20,
            _FLAG_UTF8_DESCRIPTOR, 0, dos_time, dos_date, record["crc"],
            size_field if size_field is not None else size,
            size_field if size_field is not None else size,
            len(name), len(extra), 0, 0, 0, 0,
            offset_field if offset_field is not None else offset)
        out += name + extra
    return bytes(out)


def _end_of_central(count, cd_size, cd_offset):
    zip64 = (count >= _U16_MAX or cd_size >= _U32_MAX
             or cd_offset >= _U32_MAX)
    out = bytearray()
    if zip64:
        out += struct.pack(
            "<IQHHIIQQQQ", _EOCD64_SIG, 44, 45, 45, 0, 0,
            count, count, cd_size, cd_offset)
        out += struct.pack(
            "<IIQI", _EOCD64_LOC_SIG, 0, cd_offset + cd_size, 1)
    out += struct.pack(
        "<IHHHHIIH", _EOCD_SIG, 0, 0,
        min(count, _U16_MAX), min(count, _U16_MAX),
        min(cd_size, _U32_MAX), min(cd_offset, _U32_MAX), 0)
    return bytes(out)


def _iter_body(body):
    iter_chunks = getattr(body, "iter_chunks", None)
    if iter_chunks is not None:
        yield from iter_chunks(READ_CHUNK)
        return
    while True:
        chunk = body.read(READ_CHUNK)
        if not chunk:
            return
        yield chunk


def _head_sizes(client, entries):
    """Parallel HEAD pass: exact sizes for progress + missing-object
    detection BEFORE any ZIP bytes are written."""
    def head(entry):
        try:
            resp = client.head_object(
                Bucket=gallery_s3.bucket_name(), Key=entry["key"])
            return int(resp.get("ContentLength") or 0)
        except Exception:
            return None
    if len(entries) == 1:
        return [head(entries[0])]
    with ThreadPoolExecutor(max_workers=HEAD_WORKERS) as pool:
        return list(pool.map(head, entries))


# ----------------------------------------------------------------- build
def build_zip(store, payload):
    """Worker entry (DerivativeFunction async invoke / inline local).

    Re-derives the selection from the DB and re-checks permissions at
    build time: if the photographer turned downloads off (or locked
    the album, or took the gallery offline) after the guest tapped,
    the build refuses instead of shipping stale permissions."""
    gallery_id = str(payload.get("gallery_id") or "")
    job_id = str(payload.get("job_id") or "")
    role = payload.get("role") if payload.get("role") in ("client", "guest") \
        else "guest"
    kind = "video" if payload.get("kind") == "video" else "photo"
    album = str(payload.get("album") or "").strip()[:80] or None
    mode = str(payload.get("mode") or "optimized")
    status = read_status(gallery_id, job_id) or {}
    gallery = store.get_gallery(gallery_id)
    status.setdefault("job_id", job_id)
    status.setdefault("gallery_id", gallery_id)
    status.setdefault("filename", zip_filename(gallery, kind, album)
                      if gallery else "gallery.zip")
    # Defensive: never overwrite API status with a role-less shell if
    # status read is denied/unavailable; polling checks role exactly.
    status.update(role=role, kind=kind, album=album or "", mode=mode)
    status.setdefault("created_at", _now())
    status.setdefault("expires_at", _now() + ZIP_TTL_SECONDS)

    def fail(message):
        status.update(state="failed", error=message, updated_at=_now())
        try:
            write_status(gallery_id, job_id, status)
        except Exception:
            pass
        log_event("warning", "zip_export_failed", job_id=job_id,
                  gallery_id=gallery_id, error=message)
        return {"job_id": job_id, "state": "failed", "error": message}

    if gallery is None or not gallery_is_live(gallery):
        return fail("This gallery is currently offline.")
    current_mode = download_mode_for(gallery, role)
    if current_mode == "off" or (mode == "originals"
                                 and current_mode != "originals"):
        return fail("Downloads are off for this gallery.")
    try:
        entries = select_entries(
            gallery, store.list_media_by_gallery(gallery.id),
            kind, album, mode)
    except ZipExportError as exc:
        return fail(str(exc))
    if not entries:
        return fail("Nothing to download.")

    client = _client()
    zip_key, _status_key = export_keys(gallery_id, job_id)
    sizes = _head_sizes(client, entries)
    present, skipped = [], []
    for entry, size in zip(entries, sizes):
        if size is None:
            skipped.append(entry["arcname"])
        else:
            present.append({**entry, "size": size})
    if not present:
        return fail("The files could not be found in storage.")

    status.update(
        state="running", done=0, total=len(present),
        bytes_done=0, bytes_total=sum(e["size"] for e in present),
        skipped=skipped[:20], error="", updated_at=_now(),
        expires_at=_now() + ZIP_TTL_SECONDS)
    write_status(gallery_id, job_id, status)

    writer = None
    records = []
    bytes_done = 0
    last_progress = 0.0
    dos_time, dos_date = _dos_datetime()
    try:
        writer = _MultipartWriter(client, zip_key, status["filename"])
        for index, entry in enumerate(present):
            name_bytes = entry["arcname"].encode("utf-8")
            offset = writer.offset
            header, zip64 = _local_header(
                name_bytes, entry["size"], offset, dos_time, dos_date)
            writer.write(header)
            body = client.get_object(
                Bucket=gallery_s3.bucket_name(), Key=entry["key"])["Body"]
            crc, written = 0, 0
            for chunk in _iter_body(body):
                crc = binascii.crc32(chunk, crc)
                written += len(chunk)
                writer.write(chunk)
            writer.write(_descriptor(crc & _U32_MAX, written, zip64))
            records.append({"name_bytes": name_bytes, "crc": crc & _U32_MAX,
                            "size": written, "offset": offset})
            bytes_done += written
            now = time.monotonic()
            if now - last_progress >= 2 or index == len(present) - 1:
                last_progress = now
                status.update(done=index + 1, bytes_done=bytes_done,
                              updated_at=_now())
                try:
                    write_status(gallery_id, job_id, status)
                except Exception:
                    pass  # progress is best-effort; the build is not
        cd_offset = writer.offset
        central = _central_directory(records, dos_time, dos_date)
        writer.write(central)
        writer.write(_end_of_central(len(records), len(central), cd_offset))
        writer.complete()
    except Exception as exc:
        if writer is not None:
            writer.abort()
        log_exception("zip_export_build_failed", exc, job_id=job_id,
                      gallery_id=gallery_id)
        return fail("ZIP preparation failed — please try again.")

    status.update(
        state="ready", done=len(present), bytes_done=bytes_done,
        file_count=len(present), size_bytes=writer.offset,
        updated_at=_now(), expires_at=_now() + ZIP_TTL_SECONDS)
    write_status(gallery_id, job_id, status)
    log_event("info", "zip_export_ready", job_id=job_id,
              gallery_id=gallery_id, files=len(present),
              size_bytes=writer.offset, skipped=len(skipped))
    return {"job_id": job_id, "state": "ready",
            "file_count": len(present), "size_bytes": writer.offset}
