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
# in admin), so it is encrypted at rest with a key derived from the
# server JWT_SECRET (HKDF-style HMAC labels; encrypt-then-MAC with an
# HMAC-SHA256 keystream, random nonce). A DynamoDB read/backup alone
# therefore yields no usable PIN. Legacy plaintext values are migrated
# to ciphertext on any write (store put) and on owner read (app layer).
_PIN_ENC_PREFIX = "enc:v1:"


def _pin_key(label: bytes) -> bytes:
    secret = (os.environ.get("JWT_SECRET")
              or os.environ.get("SECRET_KEY") or "").encode()
    if not secret:
        # Non-production fallback only; config.py refuses to start in
        # production without a real JWT_SECRET, so this never protects
        # real PINs. Derivative Lambda (no JWT_SECRET) never decrypts.
        secret = b"dev-secret-change-me"
    master = hmac.new(secret, b"dknott-pin-display-v1", hashlib.sha256).digest()
    return hmac.new(master, label, hashlib.sha256).digest()


def _pin_keystream(key: bytes, nonce: bytes, length: int) -> bytes:
    out, counter = b"", 0
    while len(out) < length:
        out += hmac.new(key, nonce + counter.to_bytes(4, "big"),
                        hashlib.sha256).digest()
        counter += 1
    return out[:length]


def encrypt_pin_display(plain):
    """Ciphertext for a PIN display value; None/empty/already-encrypted
    pass through unchanged."""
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


def decrypt_pin_display(value):
    """Plain PIN for an owner payload. Legacy plaintext returns as-is
    (caller migrates); undecryptable ciphertext returns None rather
    than leaking/garbling."""
    if not value or not isinstance(value, str):
        return None
    if not value.startswith(_PIN_ENC_PREFIX):
        return value  # legacy plaintext, pre-encryption record
    try:
        dec = lambda t: base64.urlsafe_b64decode(t + "=" * (-len(t) % 4))
        nonce_b, cipher_b, tag_b = value[len(_PIN_ENC_PREFIX):].split(":")
        nonce, cipher, tag = dec(nonce_b), dec(cipher_b), dec(tag_b)
        expect = hmac.new(_pin_key(b"mac"), nonce + cipher,
                          hashlib.sha256).digest()
        if not hmac.compare_digest(tag, expect):
            return None
        stream = _pin_keystream(_pin_key(b"enc"), nonce, len(cipher))
        return bytes(a ^ b for a, b in zip(cipher, stream)).decode()
    except Exception:
        return None


def is_encrypted_pin_display(value) -> bool:
    return isinstance(value, str) and value.startswith(_PIN_ENC_PREFIX)


_PIN_DISPLAY_FIELDS = ("pin_display", "guest_pin_display")


def migrate_pin_displays(record) -> bool:
    """Encrypt any legacy-plaintext PIN display fields in place.
    Returns True when something changed (caller persists on read)."""
    changed = False
    for field_name in _PIN_DISPLAY_FIELDS:
        value = getattr(record, field_name, None)
        if value and not is_encrypted_pin_display(value):
            setattr(record, field_name, encrypt_pin_display(value))
            changed = True
    return changed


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
    visitors_json: str = "[]"
    views: int = 0
    pin_opens: int = 0
    incorrect_pin_attempts: int = 0  # wrong client/guest PIN tries
    downloads: int = 0
    cover_media_id: str = None
    id: str = field(default_factory=_new_id)
    created_at: str = field(default_factory=_now_iso)

    def set_passcode(self, passcode: str) -> None:
        self.passcode_hash = generate_password_hash(passcode)
        self.pin_display = encrypt_pin_display(passcode)
        self.pin_version = int(getattr(self, "pin_version", 0) or 0) + 1

    def clear_passcode(self) -> None:
        self.passcode_hash = None
        self.pin_display = None
        self.pin_version = int(getattr(self, "pin_version", 0) or 0) + 1

    def check_passcode(self, passcode: str) -> bool:
        if not self.passcode_hash or not passcode:
            return False
        return check_password_hash(self.passcode_hash, passcode)

    @property
    def has_passcode(self) -> bool:
        return bool(self.passcode_hash)

    def set_guest_pin(self, pin: str) -> None:
        self.guest_pin_hash = generate_password_hash(pin)
        self.guest_pin_display = encrypt_pin_display(pin)
        self.guest_pin_enabled = True
        self.pin_version = int(getattr(self, "pin_version", 0) or 0) + 1

    def clear_guest_pin(self) -> None:
        self.guest_pin_hash = None
        self.guest_pin_display = None
        self.guest_pin_enabled = False
        self.pin_version = int(getattr(self, "pin_version", 0) or 0) + 1

    def check_guest_pin(self, pin: str) -> bool:
        if not self.guest_pin_enabled or not self.guest_pin_hash or not pin:
            return False
        return check_password_hash(self.guest_pin_hash, pin)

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
    # processing (presigned, not confirmed) -> uploaded (original in S3,
    # derivatives pending) -> ready (derivatives done / video playable)
    status: str = "ready"
    wm_variant: str = None
    wm_size: float = None
    wm_position: str = "left"  # left | right (bottom corner)
    folder: str = ""
    sort_order: int = 0  # 0 = unordered (newest first); >=1 rearranged
    edit_json: str = "{}"  # crop/adjust params, original untouched
    has_logo: bool = False  # DKNOTT logo detected in a bottom corner
    logo_score: float = 0.0
    logo_override: str = ""  # "" auto | "force" always print | "none" never
    processing_error: str = None  # derivative failure reason (status=failed)
    size_bytes: int = 0  # declared upload size, for storage quotas
    id: str = field(default_factory=_new_id)
    created_at: str = field(default_factory=_now_iso)


@dataclass
class Event:
    """SnapFind guest event (QR -> selfie -> only-my-photos).

    Guest access is QR/link-only by default; pin_enabled is an opt-in
    switch (default off). search_count/search_cap bound Rekognition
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
    status: str = "active"  # active (expiry deletes the row outright)
    pin_version: int = 0  # bumped on PIN set/clear; guest token "tv"
    id: str = field(default_factory=_new_id)
    created_at: str = field(default_factory=_now_iso)

    def set_pin(self, pin: str) -> None:
        self.pin_hash = generate_password_hash(pin)
        self.pin_display = encrypt_pin_display(pin)
        self.pin_enabled = True
        self.pin_version = int(getattr(self, "pin_version", 0) or 0) + 1

    def clear_pin(self) -> None:
        self.pin_hash = None
        self.pin_display = None
        self.pin_enabled = False
        self.pin_version = int(getattr(self, "pin_version", 0) or 0) + 1

    def check_pin(self, pin: str) -> bool:
        if not self.pin_hash or not pin:
            return False
        return check_password_hash(self.pin_hash, pin)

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
    # processing (presigned) -> uploaded (original in S3) -> ready
    # (watermarked derivatives done; see index_status for faces)
    status: str = "processing"
    # pending -> indexed | no_faces | failed
    index_status: str = "pending"
    face_count: int = 0
    face_ids: list = field(default_factory=list)
    index_error: str = None
    size_bytes: int = 0  # declared upload size, for storage quotas
    wm_variant: str = None
    has_logo: bool = False
    logo_score: float = 0.0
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


# ------------------------------------------------------------------- stores
class MemoryStore:
    """In-memory store with the DynamoDB store's interface (tests/local)."""

    kind = "memory"

    def __init__(self):
        self._data = {"users": {}, "galleries": {}, "media": {},
                      "events": {}, "event_media": {}}
        self._rate_limits = {}  # key -> {count, expires_at(epoch)}

    # generic
    def _put(self, kind, record):
        migrate_pin_displays(record)
        self._data[kind][record.id] = record
        return record

    def _get(self, kind, rid):
        return self._data[kind].get(rid)

    def _delete(self, kind, rid):
        self._data[kind].pop(rid, None)

    def _find(self, kind, attr, value):
        return [r for r in self._data[kind].values() if getattr(r, attr) == value]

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
    def list_media_by_gallery(self, gallery_id):
        rows = self._find("media", "gallery_id", gallery_id)
        return _sort_gallery_media(rows)
    def delete_media(self, mid): self._delete("media", mid)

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

    # rate limiting (fixed window; DynamoDB TTL table in production)
    def rate_limit_retry_after(self, key, limit):
        row = self._rate_limits.get(key)
        now = time.time()
        if not row or row["expires_at"] <= now or row["count"] < limit:
            return 0
        return max(1, int(row["expires_at"] - now + 0.999))

    def rate_limit_hit(self, key, window_seconds):
        now = time.time()
        row = self._rate_limits.get(key)
        if not row or row["expires_at"] <= now:
            row = {"count": 0, "expires_at": now + window_seconds}
            self._rate_limits[key] = row
        row["count"] += 1
        return row["count"]

    def rate_limit_clear(self, key):
        self._rate_limits.pop(key, None)

    def rate_limit_decrement(self, key):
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
        record = self._get(kind, rid)
        if record is None:
            return None
        value = max(0, int(getattr(record, field, 0) or 0) + int(delta))
        setattr(record, field, value)
        return value

    def decrement_event_search_count(self, eid):
        return self.increment_counter("events", eid, "search_count", -1)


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

                kwargs = {"region_name": os.environ.get("AWS_REGION", "ap-southeast-2")}
                endpoint = os.environ.get("DYNAMODB_ENDPOINT", "").strip()
                if endpoint:
                    kwargs["endpoint_url"] = endpoint
                self._resource = boto3.resource("dynamodb", **kwargs)
            self._tables[kind] = self._resource.Table(self.table_names[kind])
        return self._tables[kind]

    def _put(self, kind, record):
        migrate_pin_displays(record)
        self._table(kind).put_item(Item=_to_item(record))
        return record

    def _get(self, kind, rid):
        if not rid:
            return None
        resp = self._table(kind).get_item(Key={"id": rid})
        return _from_item(kind, resp.get("Item"))

    def _query(self, kind, index, attr, value):
        from boto3.dynamodb.conditions import Key

        resp = self._table(kind).query(
            IndexName=index, KeyConditionExpression=Key(attr).eq(value)
        )
        return [_from_item(kind, i) for i in resp.get("Items", [])]

    def _delete(self, kind, rid):
        self._table(kind).delete_item(Key={"id": rid})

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
        resp = self._table("users").scan()
        rows = [_from_item("users", i) for i in resp.get("Items", [])]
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
        resp = self._table("galleries").scan()
        rows = [_from_item("galleries", i) for i in resp.get("Items", [])]
        return sorted(rows, key=lambda r: r.created_at, reverse=True)

    # media
    def put_media(self, m): return self._put("media", m)
    def get_media(self, mid): return self._get("media", mid)
    def list_media_by_gallery(self, gallery_id):
        rows = self._query("media", "gallery-index", "gallery_id", gallery_id)
        return _sort_gallery_media(rows)
    def delete_media(self, mid): self._delete("media", mid)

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
        resp = self._table("events").scan()
        rows = [_from_item("events", i) for i in resp.get("Items", [])]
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

    # rate limiting: moments-rate-limits (PK id = sha256(key) so raw
    # IPs/emails/slugs are never stored; expires_at is the TTL attr)
    def _rate_table(self):
        return self._table("rate_limits")

    @staticmethod
    def _rate_id(key):
        return hashlib.sha256(str(key).encode()).hexdigest()

    def rate_limit_retry_after(self, key, limit):
        resp = self._rate_table().get_item(Key={"id": self._rate_id(key)})
        item = resp.get("Item") or {}
        now = time.time()
        expires = float(item.get("expires_at") or 0)
        if expires <= now or int(item.get("count") or 0) < limit:
            return 0
        return max(1, int(expires - now + 0.999))

    def rate_limit_hit(self, key, window_seconds):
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
                    ExpressionAttributeValues={":one": 1, ":now": now},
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
                    Item={"id": rid, "count": 1,
                          "expires_at": now + int(window_seconds)},
                    ConditionExpression=(
                        "attribute_not_exists(id) OR expires_at <= :now"),
                    ExpressionAttributeValues={":now": now})
                return 1
            except Exception as exc:
                code = getattr(exc, "response", {}).get(
                    "Error", {}).get("Code", "")
                if code != "ConditionalCheckFailedException" and \
                        exc.__class__.__name__ != \
                        "ConditionalCheckFailedException":
                    raise
                # Lost a race to create/reset the window; retry ADD.
        raise RuntimeError("rate limit update failed")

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
