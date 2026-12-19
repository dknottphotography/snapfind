"""Moments data layer — DynamoDB (pure AWS, 2026-12-18).

Replaces SQLAlchemy/Neon Postgres. Three provisioned tables (always-free
friendly capacity, see template.yaml):

    moments-users      PK id, GSI email-index (email)
    moments-galleries  PK id, GSI slug-index (slug), admin-index (admin_id)
    moments-media      PK id, GSI gallery-index (gallery_id)

Table names are env-overridable (USERS_TABLE / GALLERIES_TABLE /
MEDIA_TABLE). IDs are uuid strings. Records are plain dataclasses with
attribute access so route code reads like the old ORM code.

Local development / tests: set MOMENTS_DB=memory for an in-memory store
with the identical interface, or inject one via set_store_for_tests().
In Lambda the execution role supplies credentials — no keys in env.
"""
import os
import uuid
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from decimal import Decimal

from werkzeug.security import generate_password_hash, check_password_hash


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat()


def _new_id() -> str:
    return uuid.uuid4().hex


# ------------------------------------------------------------------- records
@dataclass
class User:
    name: str = ""
    email: str = ""
    phone: str = None
    password_hash: str = ""
    role: str = "guest"  # admin | guest
    is_active: bool = True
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
            "role": self.role,
            "is_active": bool(self.is_active),
            "created_at": self.created_at,
        }


@dataclass
class CoupleGallery:
    name: str = ""
    slug: str = ""
    admin_id: str = ""
    passcode_hash: str = None
    cover_media_id: str = None
    id: str = field(default_factory=_new_id)
    created_at: str = field(default_factory=_now_iso)

    def set_passcode(self, passcode: str) -> None:
        self.passcode_hash = generate_password_hash(passcode)

    def clear_passcode(self) -> None:
        self.passcode_hash = None

    def check_passcode(self, passcode: str) -> bool:
        if not self.passcode_hash or not passcode:
            return False
        return check_password_hash(self.passcode_hash, passcode)

    @property
    def has_passcode(self) -> bool:
        return bool(self.passcode_hash)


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
    id: str = field(default_factory=_new_id)
    created_at: str = field(default_factory=_now_iso)


_RECORD_TYPES = {"users": User, "galleries": CoupleGallery, "media": GalleryMedia}


def _to_item(record) -> dict:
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
            v = float(v)
        kwargs[k] = v
    # Ignore unknown attributes (forward compatibility).
    allowed = set(cls.__dataclass_fields__)
    return cls(**{k: v for k, v in kwargs.items() if k in allowed})


# ------------------------------------------------------------------- stores
class MemoryStore:
    """In-memory store with the DynamoDB store's interface (tests/local)."""

    kind = "memory"

    def __init__(self):
        self._data = {"users": {}, "galleries": {}, "media": {}}

    # generic
    def _put(self, kind, record):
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
    def get_user_by_email(self, email):
        rows = self._find("users", "email", email)
        return rows[0] if rows else None
    def list_users(self):
        return sorted(self._data["users"].values(), key=lambda r: r.created_at)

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

    # media
    def put_media(self, m): return self._put("media", m)
    def get_media(self, mid): return self._get("media", mid)
    def list_media_by_gallery(self, gallery_id):
        rows = self._find("media", "gallery_id", gallery_id)
        return sorted(rows, key=lambda r: r.created_at, reverse=True)
    def delete_media(self, mid): self._delete("media", mid)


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
    def get_user_by_email(self, email):
        rows = self._query("users", "email-index", "email", email)
        return rows[0] if rows else None
    def list_users(self):
        resp = self._table("users").scan()
        rows = [_from_item("users", i) for i in resp.get("Items", [])]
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

    # media
    def put_media(self, m): return self._put("media", m)
    def get_media(self, mid): return self._get("media", mid)
    def list_media_by_gallery(self, gallery_id):
        rows = self._query("media", "gallery-index", "gallery_id", gallery_id)
        return sorted(rows, key=lambda r: r.created_at, reverse=True)
    def delete_media(self, mid): self._delete("media", mid)


def table_names() -> dict:
    return {
        "users": os.environ.get("USERS_TABLE", "moments-users"),
        "galleries": os.environ.get("GALLERIES_TABLE", "moments-galleries"),
        "media": os.environ.get("MEDIA_TABLE", "moments-media"),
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
