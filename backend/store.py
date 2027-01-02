"""Moments data layer — DynamoDB (pure AWS, 2026-12-18).

Replaces SQLAlchemy/Neon Postgres. Provisioned tables (always-free
friendly capacity, see template.yaml):

    moments-users      PK id, GSI email-index (email)
    moments-galleries  PK id, GSI slug-index (slug), admin-index (admin_id)
    moments-media      PK id, GSI gallery-index (gallery_id)
    snapfind-events    PK id, GSI slug-index (slug), admin-index (admin_id)
    snapfind-media     PK id, GSI event-index (event_id)

User accounts are per product (User.product: moments | events; legacy
records without the attribute are moments), so one email can hold a
separate Moments login and Events login in moments-users.

Table names are env-overridable (USERS_TABLE / GALLERIES_TABLE /
MEDIA_TABLE / EVENTS_TABLE / EVENT_MEDIA_TABLE). IDs are uuid strings.
Records are plain dataclasses with attribute access so route code reads
like the old ORM code.

Local development / tests: set MOMENTS_DB=memory for an in-memory store
with the identical interface, or inject one via set_store_for_tests().
In Lambda the execution role supplies credentials — no keys in env.
"""
import base64
import hashlib
import hmac
import os
import secrets
import threading
import time
import uuid
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from decimal import Decimal

from werkzeug.security import generate_password_hash, check_password_hash


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat()


def _new_id() -> str:
    return uuid.uuid4().hex


# Moments (couple galleries) and Events (guest selfie search) share one
# backend/domain but have separate admin logins: an account belongs to
# exactly one product, and the same email may hold one account per
# product. Legacy user records have no product attribute = moments.
PRODUCTS = ("moments", "events")
DEFAULT_PRODUCT = "moments"


def normalize_product(value):
    """'moments' | 'events' for a valid product value, else None."""
    if not isinstance(value, str):
        return None
    value = value.strip().lower()
    return value if value in PRODUCTS else None


def user_product(user) -> str:
    """A user record's product; legacy/missing/invalid = moments."""
    return normalize_product(getattr(user, "product", None)) or DEFAULT_PRODUCT


def _checked_product(product) -> str:
    normalized = normalize_product(product)
    if normalized is None:
        raise ValueError(f"product must be one of {PRODUCTS}, got {product!r}")
    return normalized


# ------------------------------------------------------- PIN display crypto
# pin_display is reversible by design (photographer sees/shares the PIN
# in admin), so it is encrypted at rest. The key comes from
# PIN_ENCRYPTION_KEY when set (separate from JWT_SECRET, so either can
# rotate without breaking the other); records encrypted under the old
# JWT-derived key still decrypt (migration-safe: decrypt tries the
# current key first, then the legacy JWT-derived key, and owner reads
# re-encrypt under the current key). Encrypt-then-MAC with an
# HMAC-SHA256 keystream, random nonce.
#
# PIN *verification* hashes are peppered HMACs keyed the same way
# (hash_pin/verify_pin_hash below), so a DynamoDB read/backup alone
# yields neither the PIN display plaintext nor an enumerable hash of
# a 4-digit PIN. Legacy werkzeug scrypt hashes still verify and are
# migrated to the peppered format on the next successful unlock.
_PIN_ENC_PREFIX = "enc:v1:"
_PIN_HASH_PREFIX = "pin-hmac-v1$"


def _pin_secrets():
    """[(label, secret_bytes)] current first, legacy second.

    Current = PIN_ENCRYPTION_KEY if set, else JWT_SECRET. Legacy =
    JWT_SECRET (only listed when it differs from current). With
    neither set (local dev / derivative Lambda, which never decrypts
    PINs) a dev fallback keeps local behaviour working; config.py
    refuses production API startup without a real JWT_SECRET.
    """
    pin_key = (os.environ.get("PIN_ENCRYPTION_KEY") or "").strip()
    jwt_secret = (os.environ.get("JWT_SECRET")
                  or os.environ.get("SECRET_KEY") or "").strip()
    out = []
    if pin_key:
        out.append(("pin-key", pin_key.encode()))
    if jwt_secret and jwt_secret != pin_key:
        out.append(("jwt", jwt_secret.encode()))
    if not out:
        out.append(("dev", b"dev-secret-change-me"))
    return out


def _pin_master(secret: bytes) -> bytes:
    return hmac.new(secret, b"dknott-pin-display-v1", hashlib.sha256).digest()


def _pin_key(label: bytes, secret: bytes = None) -> bytes:
    if secret is None:
        secret = _pin_secrets()[0][1]
    return hmac.new(_pin_master(secret), label, hashlib.sha256).digest()


def _pin_keystream(key: bytes, nonce: bytes, length: int) -> bytes:
    out, counter = b"", 0
    while len(out) < length:
        out += hmac.new(key, nonce + counter.to_bytes(4, "big"),
                        hashlib.sha256).digest()
        counter += 1
    return out[:length]


def encrypt_pin_display(plain):
    """Ciphertext for a PIN display value; None/empty/already-encrypted
    pass through unchanged. Always encrypts under the current key."""
    if not plain or not isinstance(plain, str):
        return plain
    if plain.startswith(_PIN_ENC_PREFIX):
        return plain
    data = plain.encode()
    nonce = secrets.token_bytes(16)
    stream = _pin_keystream(_pin_key(b"enc"), nonce, len(data))
    cipher = bytes(a ^ b for a, b in zip(data, stream))
    tag = hmac.new(_pin_key(b"mac"), nonce + cipher, hashlib.sha256).digest()
    enc = lambda b: base64.urlsafe_b64encode(b).decode().rstrip("=")
    return f"{_PIN_ENC_PREFIX}{enc(nonce)}:{enc(cipher)}:{enc(tag)}"


def _decrypt_pin_with(value, secret):
    try:
        dec = lambda t: base64.urlsafe_b64decode(t + "=" * (-len(t) % 4))
        nonce_b, cipher_b, tag_b = value[len(_PIN_ENC_PREFIX):].split(":")
        nonce, cipher, tag = dec(nonce_b), dec(cipher_b), dec(tag_b)
        expect = hmac.new(_pin_key(b"mac", secret), nonce + cipher,
                          hashlib.sha256).digest()
        if not hmac.compare_digest(tag, expect):
            return None
        stream = _pin_keystream(_pin_key(b"enc", secret), nonce, len(cipher))
        return bytes(a ^ b for a, b in zip(cipher, stream)).decode()
    except Exception:
        return None


def decrypt_pin_display(value):
    """Plain PIN for an owner payload. Legacy plaintext returns as-is
    (caller migrates); ciphertext is tried under the current key then
    the legacy JWT-derived key; undecryptable returns None rather
    than leaking/garbling."""
    if not value or not isinstance(value, str):
        return None
    if not value.startswith(_PIN_ENC_PREFIX):
        return value  # legacy plaintext, pre-encryption record
    for _label, secret in _pin_secrets():
        plain = _decrypt_pin_with(value, secret)
        if plain is not None:
            return plain
    return None


def is_encrypted_pin_display(value) -> bool:
    return isinstance(value, str) and value.startswith(_PIN_ENC_PREFIX)


_PIN_DISPLAY_FIELDS = ("pin_display", "guest_pin_display")


def migrate_pin_displays(record) -> bool:
    """Encrypt legacy-plaintext PIN displays in place, and re-encrypt
    ciphertext that only decrypts under the legacy key when a separate
    PIN_ENCRYPTION_KEY is now current. Returns True when changed
    (caller persists). Never touches ciphertext it cannot decrypt
    (e.g. derivative Lambda has no keys), so it cannot corrupt it."""
    changed = False
    secrets_list = _pin_secrets()
    for field_name in _PIN_DISPLAY_FIELDS:
        value = getattr(record, field_name, None)
        if not value:
            continue
        if not is_encrypted_pin_display(value):
            setattr(record, field_name, encrypt_pin_display(value))
            changed = True
        elif len(secrets_list) > 1 and \
                _decrypt_pin_with(value, secrets_list[0][1]) is None:
            plain = decrypt_pin_display(value)
            if plain is not None:
                setattr(record, field_name, encrypt_pin_display(plain))
                changed = True
    return changed


# ------------------------------------------------------- peppered PIN hash
def _pepper(secret: bytes) -> bytes:
    return hmac.new(secret, b"dknott-pin-pepper-v1", hashlib.sha256).digest()


def hash_pin(pin: str) -> str:
    """Peppered HMAC hash of a 4-digit PIN. Without the server secret
    the 10,000-candidate space cannot be enumerated from a DB leak."""
    salt = secrets.token_bytes(16)
    digest = hmac.new(_pepper(_pin_secrets()[0][1]),
                      salt + str(pin).encode(), hashlib.sha256).hexdigest()
    return f"{_PIN_HASH_PREFIX}{salt.hex()}${digest}"


def pin_hash_status(stored, pin):
    """(ok, needs_migration) for a stored PIN hash + candidate.

    Accepts the peppered format (current or legacy pepper) and legacy
    werkzeug scrypt hashes; anything not in the current peppered
    format needs migration after a successful unlock.
    """
    if not stored or not pin:
        return False, False
    pin = str(pin)
    if isinstance(stored, str) and stored.startswith(_PIN_HASH_PREFIX):
        try:
            _prefix, salt_hex, digest = stored.split("$", 2)
            salt = bytes.fromhex(salt_hex)
        except (ValueError, AttributeError):
            return False, False
        for index, (_label, secret) in enumerate(_pin_secrets()):
            expect = hmac.new(_pepper(secret), salt + pin.encode(),
                              hashlib.sha256).hexdigest()
            if hmac.compare_digest(digest, expect):
                return True, index != 0
        return False, False
    # Legacy salted scrypt (enumerable offline if the DB leaks).
    try:
        ok = check_password_hash(stored, pin)
    except Exception:
        ok = False
    return ok, ok


def verify_pin_hash(stored, pin) -> bool:
    return pin_hash_status(stored, pin)[0]


# ------------------------------------------------------------------- records
@dataclass
class User:
    name: str = ""
    email: str = ""
    phone: str = None
    password_hash: str = ""
    role: str = "guest"  # admin | guest
    product: str = DEFAULT_PRODUCT  # moments | events (legacy = moments)
    is_active: bool = True
    # Bumped on password/role/active changes to revoke issued JWTs.
    # Legacy records without the attribute default to 0.
    token_version: int = 0
    # Account-level WhatsApp contact; gallery contact_number overrides.
    default_contact_number: str = "+919110708256"  # seeded studio number
    # Per-account branding (Logo settings). Keys point at normalized
    # PNGs in the private bucket under branding/<user-id>/; empty =
    # built-in Dknott logo. logo_version cache-busts public URLs.
    site_logo_key: str = ""
    wm_logo_white_key: str = ""  # light logo, printed on dark photos
    wm_logo_black_key: str = ""  # dark logo, printed on bright photos
    logo_version: int = 0
    wm_default_size: float = 9
    wm_default_position: str = "left"
    id: str = field(default_factory=_new_id)
    created_at: str = field(default_factory=_now_iso)

    def set_password(self, password: str) -> None:
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        return bool(self.password_hash) and check_password_hash(
            self.password_hash, password or ""
        )

    def to_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "email": self.email,
            "phone": self.phone,
            # Seeded fallback: legacy/empty records still share a contact.
            "default_contact_number": getattr(self, "default_contact_number", "") or "+919110708256",
            "role": self.role,
            "product": user_product(self),
            "is_active": bool(self.is_active),
            "created_at": self.created_at,
        }


@dataclass
class CoupleGallery:
    name: str = ""
    slug: str = ""
    admin_id: str = ""
    passcode_hash: str = None
    # Client-requested (ve.ai-style): PIN shown in admin so the
    # photographer can see/share it from any browser. Stored
    # ENCRYPTED (encrypt_pin_display) alongside the hash; decrypted
    # only for the gallery OWNER's payload, never guest/public/view.
    # Legacy plaintext values migrate on read/write.
    pin_display: str = None
    guest_pin_hash: str = None
    guest_pin_display: str = None
    guest_pin_enabled: bool = False
    # Bumped on every PIN set/clear; guest tokens carry it as "tv" so
    # changing a PIN revokes previously issued guest tokens.
    pin_version: int = 0
    client_download: str = "optimized"  # originals|optimized|off
    guest_download: str = "optimized"
    is_online: bool = True
    gallery_date: str = None
    expiry_date: str = None
    visitor_form_enabled: bool = False
    cta_enabled: bool = False
    cta_text: str = ""
    cta_url: str = ""
    theme: str = ""
    contact_number: str = ""  # shown in WhatsApp share text if set
    collaborators_json: str = "[]"
    folders_json: str = "[]"  # empty custom folders, names list
    album_meta_json: str = "{}"  # {album: {locked, cover_media_id}}
    visitors_json: str = "[]"
    reupload_json: str = "[]"
    reupload_dismissed_json: str = "[]"
    duplicate_dismissed_json: str = "[]"
    views: int = 0
    pin_opens: int = 0
    incorrect_pin_attempts: int = 0  # wrong client/guest PIN tries
    downloads: int = 0
    cover_media_id: str = None
    # WhatsApp DP square crop {zoom,pan_x,pan_y} JSON; "{}" = centred.
    cover_crop_json: str = "{}"
    # Async delete tombstone: status "deleting" hides the gallery
    # instantly (guest + admin grid) while DerivativeFunction purges
    # S3 versions + media rows in parallel batches, then deletes
    # this row. delete_total/done drive the admin progress banner;
    # deleting_folders_json tracks folder purges on a live gallery:
    # [{"folder": name, "total": n, "requested_at": iso}].
    status: str = "active"  # active | deleting
    delete_requested_at: str = None
    delete_total: int = 0
    delete_done: int = 0
    deleting_folders_json: str = "[]"
    id: str = field(default_factory=_new_id)
    created_at: str = field(default_factory=_now_iso)

    def set_passcode(self, passcode: str) -> None:
        self.passcode_hash = hash_pin(passcode)
        self.pin_display = encrypt_pin_display(passcode)
        self.pin_version = int(getattr(self, "pin_version", 0) or 0) + 1

    def clear_passcode(self) -> None:
        self.passcode_hash = None
        self.pin_display = None
        self.pin_version = int(getattr(self, "pin_version", 0) or 0) + 1

    def check_passcode(self, passcode: str) -> bool:
        return verify_pin_hash(self.passcode_hash, passcode)

    def rehash_passcode(self, passcode: str) -> None:
        # Migration only: new peppered hash, PIN/display/version
        # unchanged so issued guest tokens stay valid.
        self.passcode_hash = hash_pin(passcode)

    @property
    def has_passcode(self) -> bool:
        return bool(self.passcode_hash)

    def set_guest_pin(self, pin: str) -> None:
        self.guest_pin_hash = hash_pin(pin)
        self.guest_pin_display = encrypt_pin_display(pin)
        self.guest_pin_enabled = True
        self.pin_version = int(getattr(self, "pin_version", 0) or 0) + 1

    def clear_guest_pin(self) -> None:
        self.guest_pin_hash = None
        self.guest_pin_display = None
        self.guest_pin_enabled = False
        self.pin_version = int(getattr(self, "pin_version", 0) or 0) + 1

    def check_guest_pin(self, pin: str) -> bool:
        if not self.guest_pin_enabled:
            return False
        return verify_pin_hash(self.guest_pin_hash, pin)

    def rehash_guest_pin(self, pin: str) -> None:
        self.guest_pin_hash = hash_pin(pin)

    @property
    def has_guest_pin(self) -> bool:
        return bool(self.guest_pin_enabled and self.guest_pin_hash)


@dataclass
class GalleryMedia:
    gallery_id: str = ""
    filename: str = ""
    media_type: str = "photo"  # photo | video
    storage_provider: str = "s3"
    s3_key: str = None
    s3_preview_key: str = None
    s3_full_key: str = None
    # 400px grid thumb (gallery_s3.make_thumb_derivative); None on
    # legacy photos / videos — payload falls back to the preview.
    s3_thumb_key: str = None
    # Optional WebP display copies (JPEG preview/thumb remain the
    # compatibility fallback). None on legacy rows / encode failure.
    s3_preview_webp_key: str = None
    s3_thumb_webp_key: str = None
    # processing (presigned, not confirmed) -> uploaded (original in S3,
    # derivatives pending) -> ready (derivatives done / video playable)
    status: str = "ready"
    wm_variant: str = None
    wm_size: float = None
    wm_position: str = "left"  # left | right (bottom corner)
    # ve.ai-style upload panel choice, stored per photo: apply ON/OFF
    # + opacity (0.10-1.0; None = legacy default 0.85). Size is
    # wm_size above. Manual Album toggle flips wm_apply with
    # logo_override force/none.
    wm_apply: bool = True
    wm_opacity: float = None
    # Truthful delivered-logo state: wm_printed records what the
    # current preview/full/thumb actually contain, written only by
    # derivative generation. wm_state_version=0 = legacy row whose
    # derivative may predate simple ON/OFF logic (e.g. old detection
    # skipped printing while UI defaults Logo ON) -> lazy repair.
    wm_printed: bool = False
    wm_state_version: int = 0
    derivative_version: int = 0
    folder: str = ""
    sort_order: int = 0  # 0 = unordered (newest first); >=1 rearranged
    edit_json: str = "{}"  # crop/adjust params, original untouched
    has_logo: bool = False  # DKNOTT logo detected anywhere (full-frame scan)
    logo_score: float = 0.0
    logo_override: str = ""  # "" auto | "force" always print | "none" never
    # Where the existing logo was found (left/right/top-left/...) and
    # whether the delivered preview/full actually shows a logo.
    # has_logo is only True when verified visible in the derivative;
    # logo_needs_review = detected/added logo not visible delivered.
    logo_position: str = ""
    logo_needs_review: bool = False
    processing_error: str = None  # derivative failure reason (status=failed)
    processing_error_code: str = None  # structured code, e.g. decode_failed
    # Magic-byte/size rejects are quarantined in place: original kept
    # for explicit photographer Delete, never deliverable/clean_url.
    quarantined: bool = False
    # Duplicate warning: exact content + perceptual image hashes.
    # Empty on legacy rows until bounded backfill/derivative runs.
    content_sha256: str = ""
    perceptual_hash: str = ""
    duplicate_confirmed: bool = False
    reprocess_queued_at: str = None  # async reprocess queued (ISO UTC)
    processing_attempts: int = 0
    # Video poster: "" unknown (legacy, HEAD-checked once per payload)
    # | "ready" poster object exists | "none" extraction failed/absent
    # (retryable via reprocess). Avoids a HEAD per video per request.
    poster_status: str = ""
    size_bytes: int = 0  # declared upload size, for storage quotas
    width: int = 0  # preview pixel width (0 = legacy unknown)
    height: int = 0  # preview pixel height; masonry uses real ratio
    id: str = field(default_factory=_new_id)
    created_at: str = field(default_factory=_now_iso)


@dataclass
class Event:
    """SnapFind guest event (QR -> selfie -> only-my-photos).

    New events get a PIN by default (auto-generated when the admin
    does not choose one; the admin can turn it off). Existing events
    keep whatever they had. search_count/search_cap bound Rekognition
    spend per event. expires_at = created_at + retention_days; the
    expiry job deletes S3 objects, rows and the Rekognition collection.
    """
    name: str = ""
    slug: str = ""
    admin_id: str = ""
    event_date: str = None
    pin_enabled: bool = False
    pin_hash: str = None
    pin_display: str = None  # admin-only display, see CoupleGallery
    search_cap: int = 2000
    search_count: int = 0
    incorrect_pin_attempts: int = 0  # wrong event PIN tries
    retention_days: int = 60
    expires_at: str = None
    # Admin-chosen cover photo (EventMedia id); None = oldest ready
    # photo. Legacy records may lack it — read via getattr in app.py.
    cover_media_id: str = None
    duplicate_dismissed_json: str = "[]"
    # Offline events stay in the studio but guests cannot open/search
    # them (same idea as CoupleGallery.is_online).
    is_online: bool = True
    status: str = "active"  # active | deleting (async purge tombstone)
    delete_requested_at: str = None
    delete_total: int = 0
    delete_done: int = 0
    pin_version: int = 0  # bumped on PIN set/clear; guest token "tv"
    id: str = field(default_factory=_new_id)
    created_at: str = field(default_factory=_now_iso)

    def set_pin(self, pin: str) -> None:
        self.pin_hash = hash_pin(pin)
        self.pin_display = encrypt_pin_display(pin)
        self.pin_enabled = True
        self.pin_version = int(getattr(self, "pin_version", 0) or 0) + 1

    def clear_pin(self) -> None:
        self.pin_hash = None
        self.pin_display = None
        self.pin_enabled = False
        self.pin_version = int(getattr(self, "pin_version", 0) or 0) + 1

    def check_pin(self, pin: str) -> bool:
        return verify_pin_hash(self.pin_hash, pin)

    def rehash_pin(self, pin: str) -> None:
        self.pin_hash = hash_pin(pin)

    @property
    def has_pin(self) -> bool:
        return bool(self.pin_hash)

    @property
    def pin_required(self) -> bool:
        return bool(self.pin_enabled and self.pin_hash)

    @property
    def collection_id(self) -> str:
        return f"snapfind-{self.slug}"


@dataclass
class EventMedia:
    event_id: str = ""
    filename: str = ""
    media_type: str = "photo"  # events are photos only (Rekognition)
    storage_provider: str = "s3"
    s3_key: str = None
    s3_preview_key: str = None
    s3_full_key: str = None
    s3_thumb_key: str = None
    s3_preview_webp_key: str = None
    s3_thumb_webp_key: str = None
    # processing (presigned) -> uploaded (original in S3) -> ready
    # (watermarked derivatives done; see index_status for faces)
    status: str = "processing"
    # pending -> indexed | no_faces | failed
    index_status: str = "pending"
    face_count: int = 0
    face_ids: list = field(default_factory=list)
    index_error: str = None
    processing_attempts: int = 0  # derivative attempts (worker-incremented)
    processing_error: str = None  # derivative failure reason (status=failed)
    processing_error_code: str = None
    quarantined: bool = False  # magic-byte/size reject; never deliverable
    content_sha256: str = ""
    perceptual_hash: str = ""
    duplicate_confirmed: bool = False
    reprocess_queued_at: str = None  # sweeper/requeue claim (ISO UTC)
    size_bytes: int = 0  # declared upload size, for storage quotas
    wm_variant: str = None
    has_logo: bool = False
    logo_score: float = 0.0
    # ve.ai-style upload panel choice (see GalleryMedia).
    wm_size: float = None
    wm_position: str = "left"  # left | right (bottom corner)
    wm_apply: bool = True
    wm_opacity: float = None
    wm_printed: bool = False
    wm_state_version: int = 0
    derivative_version: int = 0
    logo_position: str = ""
    logo_needs_review: bool = False
    id: str = field(default_factory=_new_id)
    created_at: str = field(default_factory=_now_iso)


_RECORD_TYPES = {
    "users": User, "galleries": CoupleGallery, "media": GalleryMedia,
    "events": Event, "event_media": EventMedia,
}


def _to_item(record) -> dict:
    migrate_pin_displays(record)  # never write a plaintext PIN display
    item = {}
    for k, v in asdict(record).items():
        if v is None:
            continue
        if isinstance(v, float):
            v = Decimal(str(v))
        item[k] = v
    return item


def _from_item(kind: str, item: dict):
    if not item:
        return None
    cls = _RECORD_TYPES[kind]
    kwargs = {}
    for k, v in item.items():
        if isinstance(v, Decimal):
            # DynamoDB numbers come back as Decimal; restore the
            # dataclass field's type (int counters vs float wm_size).
            ftype = cls.__dataclass_fields__.get(k)
            v = int(v) if ftype is not None and ftype.type is int else float(v)
        kwargs[k] = v
    # Ignore unknown attributes (forward compatibility).
    allowed = set(cls.__dataclass_fields__)
    return cls(**{k: v for k, v in kwargs.items() if k in allowed})


def _sort_gallery_media(rows):
    """Rearranged photos (sort_order>=1) first in that order, then
    the rest newest-first (legacy behaviour when nothing rearranged)."""
    ordered = sorted([r for r in rows if (r.sort_order or 0) >= 1],
                     key=lambda r: r.sort_order)
    rest = sorted([r for r in rows if not (r.sort_order or 0) >= 1],
                  key=lambda r: r.created_at, reverse=True)
    return ordered + rest


def _validated_fields(kind, fields):
    """Field-level update payload, validated against the dataclass.
    PIN display values are encrypted here too (never write plaintext)."""
    allowed = set(_RECORD_TYPES[kind].__dataclass_fields__)
    out = {}
    for k, v in (fields or {}).items():
        if k not in allowed or k == "id":
            raise ValueError(f"not an updatable field: {kind}.{k}")
        if k in _PIN_DISPLAY_FIELDS and v and not is_encrypted_pin_display(v):
            v = encrypt_pin_display(v)
        out[k] = v
    return out


def _is_conditional_failure(exc) -> bool:
    code = getattr(exc, "response", {}).get("Error", {}).get("Code", "")
    return code == "ConditionalCheckFailedException" or \
        exc.__class__.__name__ == "ConditionalCheckFailedException"


# ------------------------------------------------------------------- stores
class MemoryStore:
    """In-memory store with the DynamoDB store's interface (tests/local)."""

    kind = "memory"

    def __init__(self):
        self._data = {"users": {}, "galleries": {}, "media": {},
                      "events": {}, "event_media": {}}
        self._rate_limits = {}  # key -> {count, expires_at(epoch)}
        # Guards reserve/counter read-modify-write so the in-memory
        # store has the same atomicity contract as DynamoDB.
        self._lock = threading.Lock()

    def health_check(self):
        return True

    # generic
    def _put(self, kind, record):
        migrate_pin_displays(record)
        self._data[kind][record.id] = record
        return record

    def _get(self, kind, rid):
        return self._data[kind].get(rid)

    def _get_many(self, kind, ids):
        """Batch fetch by id, preserving caller order; missing ids
        are skipped (a row deleted mid-list must not blank a page)."""
        out, seen = [], set()
        for rid in ids or []:
            rid = str(rid)
            if rid in seen:
                continue
            seen.add(rid)
            record = self._data[kind].get(rid)
            if record is not None:
                out.append(record)
        return out

    def _delete(self, kind, rid):
        self._data[kind].pop(rid, None)

    def delete_many(self, kind, ids):
        """Batch row delete (async purge): one call for thousands of
        media rows instead of a DeleteItem round-trip each."""
        with self._lock:
            for rid in ids or []:
                self._data[kind].pop(rid, None)
        return len(list(ids or []))

    def _find(self, kind, attr, value):
        return [r for r in self._data[kind].values() if getattr(r, attr) == value]

    def update_fields(self, kind, rid, fields, expected=None):
        """Set only `fields` on the stored record (never a whole-record
        rewrite, so a stale caller copy cannot resurrect a rotated
        PIN / removed collaborator / changed settings). `expected`
        optionally pins current values (optimistic concurrency).
        Returns True when the record exists (and expected matched)."""
        fields = _validated_fields(kind, fields)
        with self._lock:
            record = self._data[kind].get(rid)
            if record is None:
                return False
            for k, v in (expected or {}).items():
                if getattr(record, k, None) != v:
                    return False
            for k, v in fields.items():
                setattr(record, k, v)
            return True

    def bulk_update_fields(self, kind, ids, fields):
        """Same fields on many rows (folder-delete tombstone)."""
        fields = _validated_fields(kind, fields)
        done = 0
        with self._lock:
            for rid in ids or []:
                record = self._data[kind].get(rid)
                if record is None:
                    continue
                for k, v in fields.items():
                    setattr(record, k, v)
                done += 1
        return done

    # users
    def put_user(self, u): return self._put("users", u)
    def get_user(self, uid): return self._get("users", uid)
    def get_user_by_email(self, email, product=DEFAULT_PRODUCT):
        product = _checked_product(product)
        rows = [r for r in self._find("users", "email", email)
                if user_product(r) == product]
        return rows[0] if rows else None
    def list_users(self, product=None):
        rows = list(self._data["users"].values())
        if product is not None:
            product = _checked_product(product)
            rows = [r for r in rows if user_product(r) == product]
        return sorted(rows, key=lambda r: r.created_at)

    # galleries
    def put_gallery(self, g): return self._put("galleries", g)
    def get_gallery(self, gid): return self._get("galleries", gid)
    def get_gallery_by_slug(self, slug):
        rows = self._find("galleries", "slug", slug)
        return rows[0] if rows else None
    def list_galleries_by_admin(self, admin_id):
        rows = self._find("galleries", "admin_id", admin_id)
        return sorted(rows, key=lambda r: r.created_at, reverse=True)
    def delete_gallery(self, gid): self._delete("galleries", gid)
    def list_all_galleries(self):
        return sorted(self._data["galleries"].values(),
                      key=lambda r: r.created_at, reverse=True)

    # media
    def put_media(self, m): return self._put("media", m)
    def get_media(self, mid): return self._get("media", mid)
    def get_media_many(self, ids): return self._get_many("media", ids)
    def list_media_by_gallery(self, gallery_id, fields=None):
        rows = self._find("media", "gallery_id", gallery_id)
        if fields:
            # Light rows (defaults elsewhere), mirroring the Dynamo
            # ProjectionExpression path: callers selecting a small
            # batch must not pay a full-gallery read.
            keep = set(fields) | {"id", "gallery_id", "created_at",
                                  "sort_order"}
            rows = [GalleryMedia(**{k: getattr(r, k) for k in keep
                                    if hasattr(r, k)}) for r in rows]
        return _sort_gallery_media(rows)
    def delete_media(self, mid): self._delete("media", mid)
    def list_all_media(self):
        return sorted(self._data["media"].values(),
                      key=lambda r: r.created_at)

    # events
    def put_event(self, e): return self._put("events", e)
    def get_event(self, eid): return self._get("events", eid)
    def get_event_by_slug(self, slug):
        rows = self._find("events", "slug", slug)
        return rows[0] if rows else None
    def list_events_by_admin(self, admin_id):
        rows = self._find("events", "admin_id", admin_id)
        return sorted(rows, key=lambda r: r.created_at, reverse=True)
    def list_all_events(self):
        return sorted(self._data["events"].values(),
                      key=lambda r: r.created_at)
    def delete_event(self, eid): self._delete("events", eid)
    def increment_event_search_count(self, eid, cap):
        """Atomically consume one search; new count, or None at cap."""
        with self._lock:
            event = self._get("events", eid)
            if event is None or (event.search_count or 0) >= cap:
                return None
            event.search_count = (event.search_count or 0) + 1
            return event.search_count

    # event media
    def put_event_media(self, m): return self._put("event_media", m)
    def get_event_media(self, mid): return self._get("event_media", mid)
    def list_event_media_by_event(self, event_id):
        rows = self._find("event_media", "event_id", event_id)
        return sorted(rows, key=lambda r: r.created_at, reverse=True)
    def delete_event_media(self, mid): self._delete("event_media", mid)
    def list_all_event_media(self):
        return sorted(self._data["event_media"].values(),
                      key=lambda r: r.created_at)

    # rate limiting (fixed window; DynamoDB TTL table in production)
    def rate_limit_retry_after(self, key, limit):
        row = self._rate_limits.get(key)
        now = time.time()
        if not row or row["expires_at"] <= now or row["count"] < limit:
            return 0
        return max(1, int(row["expires_at"] - now + 0.999))

    def rate_limit_hit(self, key, window_seconds, delta=1):
        with self._lock:
            now = time.time()
            row = self._rate_limits.get(key)
            if not row or row["expires_at"] <= now:
                row = {"count": 0, "expires_at": now + window_seconds}
                self._rate_limits[key] = row
            row["count"] += int(delta)
            return row["count"]

    def rate_limit_reserve(self, key, limit, window_seconds):
        """Atomically reserve one attempt BEFORE verifying a PIN /
        password: (allowed, retry_after, count). A concurrent burst
        can never exceed `limit` reservations; refund on success via
        rate_limit_decrement / clear."""
        with self._lock:
            now = time.time()
            row = self._rate_limits.get(key)
            if not row or row["expires_at"] <= now:
                row = {"count": 0, "expires_at": now + window_seconds}
                self._rate_limits[key] = row
            if row["count"] >= limit:
                return False, max(1, int(row["expires_at"] - now + 0.999)), row["count"]
            row["count"] += 1
            return True, 0, row["count"]

    def rate_limit_clear(self, key):
        with self._lock:
            self._rate_limits.pop(key, None)

    def rate_limit_decrement(self, key):
        with self._lock:
            row = self._rate_limits.get(key)
            if row and row["expires_at"] > time.time() and row["count"] > 0:
                row["count"] -= 1
                return row["count"]
            return 0

    # atomic counters (no whole-record put: a counter bump must never
    # resurrect a cleared PIN/settings from a stale in-memory copy)
    _COUNTER_FIELDS = {
        "galleries": {"views", "pin_opens", "incorrect_pin_attempts",
                      "downloads"},
        "events": {"incorrect_pin_attempts", "search_count"},
    }

    def increment_counter(self, kind, rid, field, delta=1):
        if field not in self._COUNTER_FIELDS.get(kind, set()):
            raise ValueError(f"not a counter: {kind}.{field}")
        with self._lock:
            record = self._get(kind, rid)
            if record is None:
                return None
            value = max(0, int(getattr(record, field, 0) or 0) + int(delta))
            setattr(record, field, value)
            return value

    def decrement_event_search_count(self, eid):
        return self.increment_counter("events", eid, "search_count", -1)


_THROTTLE_CODES = {
    "ProvisionedThroughputExceededException", "ThrottlingException",
    "RequestLimitExceeded", "TooManyRequestsException",
}


def _is_throttle(exc) -> bool:
    code = getattr(exc, "response", {}).get("Error", {}).get("Code", "")
    return code in _THROTTLE_CODES or \
        exc.__class__.__name__ in _THROTTLE_CODES


def _is_access_denied(exc) -> bool:
    code = getattr(exc, "response", {}).get("Error", {}).get("Code", "")
    return code in ("AccessDeniedException", "AccessDenied",
                    "UnauthorizedOperation") or \
        exc.__class__.__name__ in ("AccessDeniedException",
                                   "AccessDenied")


class DynamoStore:
    kind = "dynamodb"

    def __init__(self, resource=None):
        self.table_names = table_names()
        self._resource = resource
        self._tables = {}

    def _table(self, kind):
        if kind not in self._tables:
            if self._resource is None:
                import boto3

                from botocore.config import Config as _BotoConfig
                kwargs = {"region_name": os.environ.get("AWS_REGION", "ap-southeast-2"),
                          # Default boto read timeout is 60 s: one
                          # slow Query could eat the whole 29 s API
                          # cap -> gateway Server busy. Fail fast;
                          # throttle retry above handles transients.
                          "config": _BotoConfig(
                              connect_timeout=3, read_timeout=10,
                              retries={"max_attempts": 2,
                                       "mode": "standard"})}
                endpoint = os.environ.get("DYNAMODB_ENDPOINT", "").strip()
                if endpoint:
                    kwargs["endpoint_url"] = endpoint
                self._resource = boto3.resource("dynamodb", **kwargs)
            self._tables[kind] = self._resource.Table(self.table_names[kind])
        return self._tables[kind]

    def health_check(self):
        """Cheap readiness probe using existing GetItem permission.

        Reads a sentinel key from the ephemeral rate-limits table;
        absence is success. No DescribeTable permission is needed.
        Deliberately no throttle-retry loop: readiness must fail fast.
        """
        self._rate_table().get_item(Key={"id": "__dknott_health__"})
        return True

    def _retry_throttled(self, fn):
        """Retry DynamoDB throttling with backoff. Tables/GSIs are
        on-demand since the paid upgrade, but a 258-photo
        album list or Retry-all burst can throttle; without this a
        single throttled Query 500s the whole admin galleries list."""
        delay = 0.25
        for attempt in range(5):
            try:
                return fn()
            except Exception as exc:
                if not _is_throttle(exc) or attempt == 4:
                    raise
                time.sleep(delay)
                delay *= 2

    def _put(self, kind, record):
        migrate_pin_displays(record)
        self._table(kind).put_item(Item=_to_item(record))
        return record

    def _get(self, kind, rid):
        if not rid:
            return None
        resp = self._retry_throttled(
            lambda: self._table(kind).get_item(Key={"id": rid}))
        return _from_item(kind, resp.get("Item"))

    def _get_many(self, kind, ids):
        """BatchGetItem (100 keys/request), preserving caller order.

        Media list pages select ids from a light projection scan of
        the whole gallery, then fetch full rows ONLY for the page
        being returned — signing/payload work stays page-bounded
        even at 5,000 photos. UnprocessedKeys (throttle) retry with
        backoff; ids still missing after retries are skipped so one
        vanished row never blanks the whole page."""
        wanted, seen = [], set()
        for rid in ids or []:
            rid = str(rid)
            if rid and rid not in seen:
                seen.add(rid)
                wanted.append(rid)
        if not wanted:
            return []
        table_name = self.table_names[kind]
        client = self._table(kind).meta.client
        found = {}
        try:
            for i in range(0, len(wanted), 100):
                pending = [{"id": rid} for rid in wanted[i:i + 100]]
                delay = 0.25
                for _attempt in range(6):
                    resp = self._retry_throttled(
                        lambda pending=pending: client.batch_get_item(
                            RequestItems={table_name: {"Keys": pending}}))
                    for item in (resp.get("Responses") or {}).get(
                            table_name) or []:
                        record = _from_item(kind, item)
                        if record is not None:
                            found[record.id] = record
                    pending = ((resp.get("UnprocessedKeys") or {})
                               .get(table_name) or {}).get("Keys") or []
                    if not pending:
                        break
                    time.sleep(delay)
                    delay *= 2
        except Exception as exc:
            if not _is_access_denied(exc):
                raise
            # Root cause 1 Jan 2027: PR #156 introduced BatchGetItem
            # but ApiFunction IAM had no dynamodb:BatchGetItem, so
            # EVERY non-empty media page AccessDenied -> caught as
            # photos_busy 503 -> zero photos. Template now grants
            # it; this fallback (GetItem was always granted) keeps
            # the first page loading even if IAM lags the code.
            # Bounded parallel GetItem, caller order preserved.
            from concurrent.futures import ThreadPoolExecutor
            missing = [rid for rid in wanted if rid not in found]
            with ThreadPoolExecutor(
                    max_workers=min(16, len(missing) or 1)) as pool:
                for record in pool.map(
                        lambda rid: self._get(kind, rid), missing):
                    if record is not None:
                        found[record.id] = record
        return [found[rid] for rid in wanted if rid in found]

    def _query(self, kind, index, attr, value, fields=None):
        from boto3.dynamodb.conditions import Key

        # Follow LastEvaluatedKey: a single Query page is ~1 MB, so
        # galleries/events with >~1-2k media would silently truncate
        # (quota, deletion and expiry all broke at that scale).
        # fields= projects only those attributes: selecting a small
        # reprocess batch from a 600-photo gallery must not read
        # every full media row (GSI throttle -> endpoint 503).
        projection = None
        if fields:
            names = {f"#f{i}": f for i, f in enumerate(sorted(set(fields)))}
            projection = (", ".join(names), names)
        items, start_key = [], None
        while True:
            kwargs = {"IndexName": index,
                      "KeyConditionExpression": Key(attr).eq(value)}
            if projection:
                kwargs["ProjectionExpression"] = projection[0]
                kwargs["ExpressionAttributeNames"] = projection[1]
            if start_key:
                kwargs["ExclusiveStartKey"] = start_key
            resp = self._retry_throttled(
                lambda kwargs=kwargs: self._table(kind).query(**kwargs))
            items.extend(resp.get("Items", []))
            start_key = resp.get("LastEvaluatedKey")
            if not start_key:
                break
        return [_from_item(kind, i) for i in items]

    def _scan(self, kind):
        items, start_key = [], None
        while True:
            kwargs = {"ExclusiveStartKey": start_key} if start_key else {}
            resp = self._retry_throttled(
                lambda kwargs=kwargs: self._table(kind).scan(**kwargs))
            items.extend(resp.get("Items", []))
            start_key = resp.get("LastEvaluatedKey")
            if not start_key:
                break
        return [_from_item(kind, i) for i in items]

    def update_fields(self, kind, rid, fields, expected=None):
        """Field-level UpdateItem (see MemoryStore.update_fields).
        Conditional on the record still existing (and on `expected`
        values when given), so a deleted record is never resurrected
        and a stale writer cannot clobber fields it did not touch."""
        fields = _validated_fields(kind, fields)
        if not fields:
            return self._get(kind, rid) is not None
        names, values, sets, removes = {}, {}, [], []
        for i, (k, v) in enumerate(fields.items()):
            names[f"#f{i}"] = k
            if v is None:
                removes.append(f"#f{i}")
            else:
                if isinstance(v, float):
                    v = Decimal(str(v))
                values[f":v{i}"] = v
                sets.append(f"#f{i} = :v{i}")
        condition = "attribute_exists(id)"
        for j, (k, v) in enumerate((expected or {}).items()):
            names[f"#e{j}"] = k
            if v is None:
                condition += f" AND attribute_not_exists(#e{j})"
            else:
                values[f":e{j}"] = Decimal(str(v)) if isinstance(v, float) else v
                condition += f" AND #e{j} = :e{j}"
        expr = ""
        if sets:
            expr += "SET " + ", ".join(sets)
        if removes:
            expr += (" " if expr else "") + "REMOVE " + ", ".join(removes)
        kwargs = {"Key": {"id": rid}, "UpdateExpression": expr,
                  "ConditionExpression": condition,
                  "ExpressionAttributeNames": names}
        if values:
            # REMOVE-only updates (all fields None) must omit
            # ExpressionAttributeValues entirely: passing None/{}
            # raises ParamValidationError in boto3 (H-01).
            kwargs["ExpressionAttributeValues"] = values
        try:
            self._retry_throttled(
                lambda: self._table(kind).update_item(**kwargs))
            return True
        except Exception as exc:
            if _is_conditional_failure(exc):
                return False
            raise

    def bulk_update_fields(self, kind, ids, fields):
        """Same fields on many rows, UpdateItem calls 16-wide.
        Marking a 1,000-photo folder deleting sequentially would
        itself blow the 29 s API cap this delete redesign removes."""
        ids = [str(i) for i in (ids or []) if i]
        if not ids:
            return 0
        if len(ids) == 1:
            return 1 if self.update_fields(kind, ids[0], fields) else 0
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=min(16, len(ids))) as pool:
            results = list(pool.map(
                lambda rid: self.update_fields(kind, rid, fields), ids))
        return sum(1 for r in results if r)

    def _delete(self, kind, rid):
        self._table(kind).delete_item(Key={"id": rid})

    def delete_many(self, kind, ids):
        """BatchWriteItem deletes: 25/request (DynamoDB cap), chunks
        sent in parallel. UnprocessedItems are retried with backoff;
        already-gone rows are a no-op (idempotent purge)."""
        ids = [str(i) for i in (ids or []) if i]
        if not ids:
            return 0
        table_name = self.table_names[kind]
        client = self._table(kind).meta.client
        chunks = [ids[i:i + 25] for i in range(0, len(ids), 25)]

        def _send(chunk):
            pending = [{"DeleteRequest": {"Key": {"id": rid}}}
                       for rid in chunk]
            delay = 0.25
            for _attempt in range(6):
                resp = self._retry_throttled(
                    lambda pending=pending: client.batch_write_item(
                        RequestItems={table_name: pending}))
                pending = (resp.get("UnprocessedItems") or {}).get(
                    table_name) or []
                if not pending:
                    return
                time.sleep(delay)
                delay *= 2
            raise RuntimeError(
                f"batch delete incomplete for {kind}: "
                f"{len(pending)} unprocessed")

        if len(chunks) == 1:
            _send(chunks[0])
        else:
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=min(8, len(chunks))) as pool:
                list(pool.map(_send, chunks))
        return len(ids)

    # users
    def put_user(self, u): return self._put("users", u)
    def get_user(self, uid): return self._get("users", uid)
    def get_user_by_email(self, email, product=DEFAULT_PRODUCT):
        # email-index returns every product's account for this email
        # (at most one per product); filter to the requested product.
        # Legacy items have no product attribute = moments.
        product = _checked_product(product)
        rows = [r for r in self._query("users", "email-index", "email", email)
                if user_product(r) == product]
        return rows[0] if rows else None
    def list_users(self, product=None):
        rows = self._scan("users")
        if product is not None:
            product = _checked_product(product)
            rows = [r for r in rows if user_product(r) == product]
        return sorted(rows, key=lambda r: r.created_at)

    # galleries
    def put_gallery(self, g): return self._put("galleries", g)
    def get_gallery(self, gid): return self._get("galleries", gid)
    def get_gallery_by_slug(self, slug):
        rows = self._query("galleries", "slug-index", "slug", slug)
        return rows[0] if rows else None
    def list_galleries_by_admin(self, admin_id):
        rows = self._query("galleries", "admin-index", "admin_id", admin_id)
        return sorted(rows, key=lambda r: r.created_at, reverse=True)
    def delete_gallery(self, gid): self._delete("galleries", gid)
    def list_all_galleries(self):
        rows = self._scan("galleries")
        return sorted(rows, key=lambda r: r.created_at, reverse=True)

    # media
    def put_media(self, m): return self._put("media", m)
    def get_media(self, mid): return self._get("media", mid)
    def get_media_many(self, ids): return self._get_many("media", ids)
    def list_media_by_gallery(self, gallery_id, fields=None):
        if fields:
            fields = set(fields) | {"id", "gallery_id", "created_at",
                                    "sort_order"}
        rows = self._query("media", "gallery-index", "gallery_id",
                           gallery_id, fields=fields)
        return _sort_gallery_media(rows)
    def delete_media(self, mid): self._delete("media", mid)
    def list_all_media(self):
        return sorted(self._scan("media"), key=lambda r: r.created_at)

    # events
    def put_event(self, e): return self._put("events", e)
    def get_event(self, eid): return self._get("events", eid)
    def get_event_by_slug(self, slug):
        rows = self._query("events", "slug-index", "slug", slug)
        return rows[0] if rows else None
    def list_events_by_admin(self, admin_id):
        rows = self._query("events", "admin-index", "admin_id", admin_id)
        return sorted(rows, key=lambda r: r.created_at, reverse=True)
    def list_all_events(self):
        rows = self._scan("events")
        return sorted(rows, key=lambda r: r.created_at)
    def delete_event(self, eid): self._delete("events", eid)
    def increment_event_search_count(self, eid, cap):
        """Atomically consume one search; new count, or None at cap.

        Conditional ADD so concurrent guest searches cannot overshoot
        the cap (each search is a paid Rekognition call).
        """
        try:
            resp = self._table("events").update_item(
                Key={"id": eid},
                UpdateExpression="ADD search_count :one",
                ConditionExpression=(
                    "attribute_exists(id) AND "
                    "(attribute_not_exists(search_count) OR search_count < :cap)"
                ),
                ExpressionAttributeValues={":one": 1, ":cap": int(cap)},
                ReturnValues="UPDATED_NEW",
            )
        except Exception as exc:
            code = getattr(exc, "response", {}).get("Error", {}).get("Code", "")
            if code == "ConditionalCheckFailedException" or \
                    exc.__class__.__name__ == "ConditionalCheckFailedException":
                return None
            raise
        return int(resp["Attributes"]["search_count"])

    # event media
    def put_event_media(self, m): return self._put("event_media", m)
    def get_event_media(self, mid): return self._get("event_media", mid)
    def list_event_media_by_event(self, event_id):
        rows = self._query("event_media", "event-index", "event_id", event_id)
        return sorted(rows, key=lambda r: r.created_at, reverse=True)
    def delete_event_media(self, mid): self._delete("event_media", mid)
    def list_all_event_media(self):
        return sorted(self._scan("event_media"),
                      key=lambda r: r.created_at)

    # rate limiting: moments-rate-limits (PK id = HMAC(key) under the
    # server secret, so raw IPs/emails/slugs are never stored and the
    # small IP/email space cannot be enumerated from a DB leak;
    # expires_at is the TTL attr). Changing the secret resets live
    # lockout windows once — acceptable, windows are <=1 h.
    def _rate_table(self):
        return self._table("rate_limits")

    @staticmethod
    def _rate_id(key):
        secret = _pin_secrets()[0][1]
        return hmac.new(secret, b"dknott-rate-limit-v1:" + str(key).encode(),
                        hashlib.sha256).hexdigest()

    def rate_limit_retry_after(self, key, limit):
        resp = self._rate_table().get_item(Key={"id": self._rate_id(key)})
        item = resp.get("Item") or {}
        now = time.time()
        expires = float(item.get("expires_at") or 0)
        if expires <= now or int(item.get("count") or 0) < limit:
            return 0
        return max(1, int(expires - now + 0.999))

    def rate_limit_hit(self, key, window_seconds, delta=1):
        table = self._rate_table()
        rid = self._rate_id(key)
        now = int(time.time())
        for _ in range(3):
            try:
                resp = table.update_item(
                    Key={"id": rid},
                    UpdateExpression="ADD #c :one",
                    ConditionExpression=(
                        "attribute_exists(id) AND expires_at > :now"),
                    ExpressionAttributeNames={"#c": "count"},
                    ExpressionAttributeValues={":one": int(delta), ":now": now},
                    ReturnValues="UPDATED_NEW")
                return int(resp["Attributes"]["count"])
            except Exception as exc:
                code = getattr(exc, "response", {}).get(
                    "Error", {}).get("Code", "")
                if code != "ConditionalCheckFailedException" and \
                        exc.__class__.__name__ != \
                        "ConditionalCheckFailedException":
                    raise
            try:
                table.put_item(
                    Item={"id": rid, "count": int(delta),
                          "expires_at": now + int(window_seconds)},
                    ConditionExpression=(
                        "attribute_not_exists(id) OR expires_at <= :now"),
                    ExpressionAttributeValues={":now": now})
                return int(delta)
            except Exception as exc:
                code = getattr(exc, "response", {}).get(
                    "Error", {}).get("Code", "")
                if code != "ConditionalCheckFailedException" and \
                        exc.__class__.__name__ != \
                        "ConditionalCheckFailedException":
                    raise
                # Lost a race to create/reset the window; retry ADD.
        raise RuntimeError("rate limit update failed")

    def rate_limit_reserve(self, key, limit, window_seconds):
        """Atomically reserve one attempt (see MemoryStore). The
        conditional ADD (count < limit, window live) is the atomic
        gate a concurrent burst cannot overshoot."""
        table = self._rate_table()
        rid = self._rate_id(key)
        now = int(time.time())
        for _ in range(4):
            try:
                resp = table.update_item(
                    Key={"id": rid},
                    UpdateExpression="ADD #c :one",
                    ConditionExpression=(
                        "attribute_exists(id) AND expires_at > :now "
                        "AND #c < :limit"),
                    ExpressionAttributeNames={"#c": "count"},
                    ExpressionAttributeValues={
                        ":one": 1, ":now": now, ":limit": int(limit)},
                    ReturnValues="UPDATED_NEW")
                return True, 0, int(resp["Attributes"]["count"])
            except Exception as exc:
                if not _is_conditional_failure(exc):
                    raise
            try:
                table.put_item(
                    Item={"id": rid, "count": 1,
                          "expires_at": now + int(window_seconds)},
                    ConditionExpression=(
                        "attribute_not_exists(id) OR expires_at <= :now"),
                    ExpressionAttributeValues={":now": now})
                return True, 0, 1
            except Exception as exc:
                if not _is_conditional_failure(exc):
                    raise
            # Window exists and is live but at the limit (or a race
            # just created it): report the real retry-after. If the
            # count is actually below the limit we lost a create race;
            # loop and ADD again.
            retry = self.rate_limit_retry_after(key, limit)
            if retry:
                item = table.get_item(Key={"id": rid}).get("Item") or {}
                return False, retry, int(item.get("count") or limit)
        return False, 60, int(limit)

    def rate_limit_clear(self, key):
        self._rate_table().delete_item(Key={"id": self._rate_id(key)})

    def rate_limit_decrement(self, key):
        try:
            resp = self._rate_table().update_item(
                Key={"id": self._rate_id(key)},
                UpdateExpression="ADD #c :neg",
                ConditionExpression="attribute_exists(id) AND #c > :zero",
                ExpressionAttributeNames={"#c": "count"},
                ExpressionAttributeValues={":neg": -1, ":zero": 0},
                ReturnValues="UPDATED_NEW")
            return int(resp["Attributes"]["count"])
        except Exception as exc:
            code = getattr(exc, "response", {}).get("Error", {}).get("Code", "")
            if code == "ConditionalCheckFailedException" or \
                    exc.__class__.__name__ == "ConditionalCheckFailedException":
                return 0
            raise

    _COUNTER_FIELDS = MemoryStore._COUNTER_FIELDS

    def increment_counter(self, kind, rid, field, delta=1):
        """Atomic ADD on one counter field; new value or None."""
        if field not in self._COUNTER_FIELDS.get(kind, set()):
            raise ValueError(f"not a counter: {kind}.{field}")
        try:
            resp = self._table(kind).update_item(
                Key={"id": rid},
                UpdateExpression="ADD #f :delta",
                ConditionExpression="attribute_exists(id)",
                ExpressionAttributeNames={"#f": field},
                ExpressionAttributeValues={":delta": int(delta)},
                ReturnValues="UPDATED_NEW")
        except Exception as exc:
            code = getattr(exc, "response", {}).get("Error", {}).get("Code", "")
            if code == "ConditionalCheckFailedException" or \
                    exc.__class__.__name__ == "ConditionalCheckFailedException":
                return None
            raise
        return max(0, int(resp["Attributes"][field]))

    def decrement_event_search_count(self, eid):
        """Refund one search (no-face selfie must not burn the cap)."""
        try:
            resp = self._table("events").update_item(
                Key={"id": eid},
                UpdateExpression="ADD search_count :neg",
                ConditionExpression=(
                    "attribute_exists(id) AND search_count > :zero"),
                ExpressionAttributeValues={":neg": -1, ":zero": 0},
                ReturnValues="UPDATED_NEW")
            return int(resp["Attributes"]["search_count"])
        except Exception as exc:
            code = getattr(exc, "response", {}).get("Error", {}).get("Code", "")
            if code == "ConditionalCheckFailedException" or \
                    exc.__class__.__name__ == "ConditionalCheckFailedException":
                return 0
            raise


def table_names() -> dict:
    return {
        "users": os.environ.get("USERS_TABLE", "moments-users"),
        "galleries": os.environ.get("GALLERIES_TABLE", "moments-galleries"),
        "media": os.environ.get("MEDIA_TABLE", "moments-media"),
        "events": os.environ.get("EVENTS_TABLE", "snapfind-events"),
        "event_media": os.environ.get("EVENT_MEDIA_TABLE", "snapfind-media"),
        "rate_limits": os.environ.get(
            "RATE_LIMIT_TABLE", "moments-rate-limits"),
    }


_store = None


def get_store():
    global _store
    if _store is None:
        if (os.environ.get("MOMENTS_DB") or "").strip().lower() == "memory":
            _store = MemoryStore()
        else:
            _store = DynamoStore()
    return _store


def set_store_for_tests(store) -> None:
    global _store
    _store = store
