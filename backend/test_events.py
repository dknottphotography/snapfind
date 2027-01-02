"""SnapFind Events backend tests — local only, no AWS calls.

Memory store + fake S3 + fake Rekognition for API flow; moto for the
real DynamoDB store implementation. Run:
    python -m unittest test_events -v
"""
import io
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

os.environ["MOMENTS_DB"] = "memory"
os.environ["S3_BUCKET"] = "dknott-moments-media"
os.environ["AWS_REGION"] = "ap-southeast-2"
os.environ["AWS_ACCESS_KEY_ID"] = "test-key"
os.environ["AWS_SECRET_ACCESS_KEY"] = "test-secret"
os.environ["ADMIN_EMAIL"] = "admin@test.local"
os.environ["ADMIN_PASSWORD"] = "admin-pass-123"
os.environ["JWT_SECRET"] = "test-jwt-secret"

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import events_service  # noqa: E402
import gallery_s3  # noqa: E402
from store import MemoryStore, set_store_for_tests, DynamoStore  # noqa: E402


class FakeAwsError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.response = {"Error": {"Code": code}}


class FakeS3:
    def __init__(self):
        self.objects = {}
        self.tags = {}

    def put_object(self, Bucket, Key, Body, ContentType=None, Tagging=None, CacheControl=None):
        data = Body.read() if hasattr(Body, "read") else Body
        self.objects[Key] = (data, ContentType)
        if Tagging:
            self.tags[Key] = Tagging
        return {}

    def get_object(self, Bucket, Key):
        return {"Body": io.BytesIO(self.objects[Key][0])}

    def head_object(self, Bucket, Key):
        if Key not in self.objects:
            raise FakeAwsError("404")
        return {"ContentLength": len(self.objects[Key][0])}

    def delete_object(self, Bucket, Key):
        self.objects.pop(Key, None)
        return {}

    def delete_objects(self, Bucket, Delete):
        for o in Delete["Objects"]:
            self.objects.pop(o["Key"], None)
        return {}

    def list_objects_v2(self, Bucket, Prefix, ContinuationToken=None):
        return {"Contents": [{"Key": k} for k in sorted(self.objects)
                             if k.startswith(Prefix)],
                "IsTruncated": False}

    def get_paginator(self, name):
        outer = self

        class P:
            def paginate(self, Bucket, Prefix):
                versions = [{"Key": k, "VersionId": "v1"}
                            for k in outer.objects if k.startswith(Prefix)]
                yield {"Versions": versions, "DeleteMarkers": []}
        return P()

    def generate_presigned_url(self, op, Params, ExpiresIn):
        method = "PUT" if op == "put_object" else "GET"
        return (f"https://{Params['Bucket']}.s3.ap-southeast-2.amazonaws.com/"
                f"{Params['Key']}?method={method}&expires={ExpiresIn}")

    def put_object_tagging(self, Bucket, Key, Tagging):
        self.tags[Key] = Tagging
        return {}


class FakeRekognition:
    def __init__(self):
        self.collections = {}       # collection_id -> {face_id: external_id}
        self.faces_per_media = {}   # external_id -> count (default 2)
        self.search_matches = []    # [(external_id, similarity)]
        self.index_calls = []
        self.search_calls = []
        self.deleted_collections = []
        self.deleted_faces = []
        self.fail_index = False
        self._seq = 0

    def create_collection(self, CollectionId):
        if CollectionId in self.collections:
            raise FakeAwsError("ResourceAlreadyExistsException")
        self.collections[CollectionId] = {}
        return {"CollectionArn": f"arn:fake:{CollectionId}"}

    def delete_collection(self, CollectionId):
        if CollectionId not in self.collections:
            raise FakeAwsError("ResourceNotFoundException")
        del self.collections[CollectionId]
        self.deleted_collections.append(CollectionId)
        return {}

    def index_faces(self, CollectionId, Image, ExternalImageId,
                    DetectionAttributes, QualityFilter):
        self.index_calls.append({
            "CollectionId": CollectionId, "Image": Image,
            "ExternalImageId": ExternalImageId,
            "QualityFilter": QualityFilter})
        if self.fail_index:
            raise FakeAwsError("ProvisionedThroughputExceededException")
        if CollectionId not in self.collections:
            raise FakeAwsError("ResourceNotFoundException")
        records = []
        for _ in range(self.faces_per_media.get(ExternalImageId, 2)):
            self._seq += 1
            face_id = f"face-{self._seq}"
            self.collections[CollectionId][face_id] = ExternalImageId
            records.append({"Face": {"FaceId": face_id,
                                     "ExternalImageId": ExternalImageId}})
        return {"FaceRecords": records, "UnindexedFaces": []}

    def search_faces_by_image(self, CollectionId, Image,
                              FaceMatchThreshold, MaxFaces):
        self.search_calls.append({
            "CollectionId": CollectionId, "Image": Image,
            "FaceMatchThreshold": FaceMatchThreshold, "MaxFaces": MaxFaces})
        if CollectionId not in self.collections:
            raise FakeAwsError("ResourceNotFoundException")
        if b"NOFACE" in Image.get("Bytes", b""):
            raise FakeAwsError("InvalidParameterException")
        return {"FaceMatches": [
            {"Similarity": sim,
             "Face": {"ExternalImageId": ext, "FaceId": f"f-{ext}"}}
            for ext, sim in self.search_matches if sim >= FaceMatchThreshold]}

    def delete_faces(self, CollectionId, FaceIds):
        self.deleted_faces.extend(FaceIds)
        for fid in FaceIds:
            self.collections.get(CollectionId, {}).pop(fid, None)
        return {"DeletedFaces": FaceIds}


def make_photo_bytes(w=800, h=600, color=(30, 30, 40)):
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, format="JPEG")
    return buf.getvalue()


class EventsApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import app as app_module
        cls.mod = app_module
        cls.app = app_module.app

    def setUp(self):
        self.store = MemoryStore()
        set_store_for_tests(self.store)
        self.mod._admin_ensured = False
        self.s3 = FakeS3()
        gallery_s3.set_client_for_tests(self.s3)
        self.rek = FakeRekognition()
        events_service.set_rekognition_client_for_tests(self.rek)
        os.environ.pop("DERIVATIVES_SYNC", None)
        os.environ.pop("EVENTS_PROCESS_SYNC", None)
        self.client = self.app.test_client()
        resp = self.client.post("/api/auth/login", json={
            "email": "admin@test.local", "password": "admin-pass-123",
            "product": "events"})
        self.assertEqual(resp.status_code, 200, resp.get_json())
        self.h = {"Authorization": f"Bearer {resp.get_json()['token']}"}

    def tearDown(self):
        gallery_s3.set_client_for_tests(None)
        events_service.set_rekognition_client_for_tests(None)
        os.environ.pop("EVENTS_PROCESS_SYNC", None)

    # helpers -------------------------------------------------------
    def _event(self, name="Reshma Wedding", **extra):
        # Most tests are not about the PIN: opt out explicitly.
        # (New events are PIN-on by default — tested separately.)
        if "pin" not in extra:
            extra.setdefault("pin_enabled", False)
        resp = self.client.post("/api/admin/events",
                                json={"name": name, **extra}, headers=self.h)
        self.assertEqual(resp.status_code, 201, resp.get_json())
        return resp.get_json()["event"]

    def _upload_photo(self, event, filename="IMG_1.jpg", sync=True):
        resp = self.client.post(
            f"/api/admin/events/{event['id']}/media/presign",
            json={"files": [{"filename": filename,
                             "content_type": "image/jpeg", "size": 12345}]},
            headers=self.h)
        self.assertEqual(resp.status_code, 201, resp.get_json())
        up = resp.get_json()["uploads"][0]
        self.s3.objects[up["key"]] = (make_photo_bytes(), "image/jpeg")
        if sync:
            os.environ["EVENTS_PROCESS_SYNC"] = "1"
        resp = self.client.post(
            f"/api/admin/events/{event['id']}/media/complete",
            json={"media_ids": [up["media_id"]]}, headers=self.h)
        self.assertEqual(resp.status_code, 201, resp.get_json())
        return up, resp.get_json()["media"][0]

    def _search(self, slug, selfie=None, **kwargs):
        data = {"selfie": (io.BytesIO(selfie or make_photo_bytes(
            color=(200, 180, 160))), "selfie.jpg")}
        data.update(kwargs.pop("form", {}))
        return self.client.post(f"/api/events/{slug}/search", data=data,
                                content_type="multipart/form-data", **kwargs)

    # tests ---------------------------------------------------------
    def test_create_event_defaults_and_qr(self):
        # PIN-on by default for new events, auto-generated + shown
        # to the owner; admin can turn it off.
        resp = self.client.post("/api/admin/events",
                                json={"name": "Default PIN"},
                                headers=self.h)
        self.assertEqual(resp.status_code, 201, resp.get_json())
        default_ev = resp.get_json()["event"]
        self.assertTrue(default_ev["pin_enabled"])
        self.assertTrue(default_ev["pin_required"])
        self.assertRegex(default_ev["pin_display"], r"^\d{4}$")
        resp = self.client.patch(
            f"/api/admin/events/{default_ev['id']}",
            json={"pin_enabled": False}, headers=self.h)
        self.assertFalse(resp.get_json()["event"]["pin_required"])
        ev = self._event()
        self.assertRegex(ev["slug"], r"^reshma-wedding-[a-z0-9]{10}$")
        self.assertFalse(ev["pin_enabled"])
        self.assertFalse(ev["pin_required"])
        self.assertEqual(ev["search_cap"], 2000)
        self.assertEqual(ev["search_count"], 0)
        self.assertEqual(ev["retention_days"], 60)
        created = datetime.fromisoformat(ev["created_at"])
        expires = datetime.fromisoformat(ev["expires_at"])
        self.assertEqual(expires - created, timedelta(days=60))
        self.assertTrue(ev["join_url"].endswith(f"/event?slug={ev['slug']}"))
        # Pretty share link on the frontend domain, never execute-api.
        self.assertTrue(ev["share_url"].endswith(f"/e/{ev['slug']}"),
                        ev["share_url"])
        self.assertNotIn("execute-api", ev["share_url"])
        self.assertEqual(ev["stats"]["photos"], 0)
        self.assertEqual(ev["stats"]["searches_remaining"], 2000)
        # slug dedupe + list + detail + qr data/png
        ev2 = self._event()
        self.assertRegex(ev2["slug"], r"^reshma-wedding-[a-z0-9]{10}$")
        self.assertNotEqual(ev["slug"], ev2["slug"])
        resp = self.client.get("/api/admin/events", headers=self.h)
        self.assertEqual(len(resp.get_json()["events"]), 3)
        resp = self.client.get(f"/api/admin/events/{ev['id']}/qr",
                               headers=self.h)
        self.assertEqual(resp.get_json()["join_url"], ev["join_url"])
        resp = self.client.get(f"/api/admin/events/{ev['id']}/qr.png",
                               headers=self.h)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.mimetype, "image/png")
        # guest public info exposes no media URLs
        resp = self.client.get(f"/api/events/{ev['slug']}")
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.get_json()["event"]["pin_required"])
        self.assertNotIn("url", str(resp.get_json()["event"].keys()))

    def test_event_date_auto_today_edit_clear_legacy(self):
        import app as app_module
        ev = self._event()  # created without a date
        self.assertEqual(ev["event_date"], app_module._today_ist())
        public = self.client.get(f"/api/events/{ev['slug']}").get_json()
        self.assertEqual(public["event"]["event_date"],
                         app_module._today_ist())
        # Explicit date on create wins; explicit "" stays cleared.
        r = self.client.post("/api/admin/events",
                             json={"name": "Dated",
                                   "event_date": "2026-12-25"},
                             headers=self.h)
        self.assertEqual(r.get_json()["event"]["event_date"], "2026-12-25")
        r = self.client.post("/api/admin/events",
                             json={"name": "No Date", "event_date": ""},
                             headers=self.h)
        self.assertIsNone(r.get_json()["event"]["event_date"])
        # Edit then clear via PATCH.
        r = self.client.patch(f"/api/admin/events/{ev['id']}",
                              json={"event_date": "2027-01-01"},
                              headers=self.h)
        self.assertEqual(r.get_json()["event"]["event_date"], "2027-01-01")
        r = self.client.patch(f"/api/admin/events/{ev['id']}",
                              json={"event_date": ""}, headers=self.h)
        self.assertIsNone(r.get_json()["event"]["event_date"])
        public = self.client.get(f"/api/events/{ev['slug']}").get_json()
        self.assertIsNone(public["event"]["event_date"])
        # Legacy event (no date stored) shows creation day in IST.
        legacy = self.store.get_event(ev["id"])
        legacy.event_date = None
        legacy.created_at = "2026-12-19T20:00:00"  # 01:30 IST next day
        self.store.put_event(legacy)
        public = self.client.get(f"/api/events/{ev['slug']}").get_json()
        self.assertEqual(public["event"]["event_date"], "2026-12-20")
        # Invalid dates rejected.
        bad = self.client.post("/api/admin/events",
                               json={"name": "Bad",
                                     "event_date": "2026-02-30"},
                               headers=self.h)
        self.assertEqual(bad.status_code, 400)
        bad = self.client.patch(f"/api/admin/events/{ev['id']}",
                                json={"event_date": "25/12/2026"},
                                headers=self.h)
        self.assertEqual(bad.status_code, 400)

    def test_admin_auth_required(self):
        for method, path in [("post", "/api/admin/events"),
                             ("get", "/api/admin/events"),
                             ("post", "/api/events"),
                             ("get", "/api/events")]:
            resp = getattr(self.client, method)(path, json={"name": "X"})
            self.assertEqual(resp.status_code, 401, (method, path))
        ev = self._event()
        resp = self.client.delete(f"/api/admin/events/{ev['id']}")
        self.assertEqual(resp.status_code, 401)
        # public signup closed; an existing guest is not an admin
        resp = self.client.post("/api/auth/signup", json={
            "name": "Guest", "email": "g@test.local",
            "phone": "+919999999999", "password": "guest-pass-123",
            "product": "events"})
        self.assertEqual(resp.status_code, 403, resp.get_json())
        from store import User
        guest = User(name="Guest", email="g@test.local", role="guest",
                     product="events")
        guest.set_password("guest-pass-123")
        self.store.put_user(guest)
        resp = self.client.post("/api/auth/login", json={
            "email": "g@test.local", "password": "guest-pass-123",
            "product": "events"})
        self.assertEqual(resp.status_code, 200, resp.get_json())
        guest_h = {"Authorization": f"Bearer {resp.get_json()['token']}"}
        resp = self.client.post("/api/admin/events", json={"name": "X"},
                                headers=guest_h)
        self.assertEqual(resp.status_code, 403)
        resp = self.client.get(f"/api/admin/events/{ev['id']}",
                               headers=guest_h)
        self.assertEqual(resp.status_code, 403)

    def test_presign_stores_watermark_position_opacity_size(self):
        ev = self._event()
        resp = self.client.post(
            f"/api/admin/events/{ev['id']}/media/presign",
            json={"watermark": {"apply": True, "opacity": 40,
                                "size": 15, "position": "right"},
                  "files": [{"filename": "a.jpg",
                             "content_type": "image/jpeg",
                             "size": 12345}]},
            headers=self.h)
        self.assertEqual(resp.status_code, 201, resp.get_json())
        rows = self.store.list_event_media_by_event(ev["id"]) \
            if hasattr(self.store, "list_event_media_by_event") else None
        if rows is None:
            up = resp.get_json()["uploads"][0]
            rows = [self.store.get_event_media(up["media_id"])]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].wm_position, "right")
        self.assertEqual(rows[0].wm_opacity, 0.40)
        self.assertEqual(rows[0].wm_size, 15.0)
        self.assertTrue(rows[0].wm_apply)

    def test_presign_complete_indexing_and_derivative_idempotent(self):
        ev = self._event()
        resp = self.client.post(
            f"/api/admin/events/{ev['id']}/media/presign",
            json={"files": [
                {"filename": "a.jpg", "content_type": "image/jpeg",
                 "size": 10},
                {"filename": "b.webp", "content_type": "image/webp",
                 "size": 10},
                {"filename": "c.mp4", "content_type": "video/mp4",
                 "size": 10},
            ]}, headers=self.h)
        data = resp.get_json()
        self.assertEqual(len(data["uploads"]), 1)
        self.assertEqual(len(data["errors"]), 2)  # webp + video rejected
        up = data["uploads"][0]
        self.assertTrue(up["key"].startswith(
            f"snapfind/events/{ev['slug']}/originals/"))
        self.assertIn(up["media_id"], up["key"])
        self.s3.objects[up["key"]] = (make_photo_bytes(), "image/jpeg")

        # complete without sync: uploaded, no URLs yet, not indexed
        resp = self.client.post(
            f"/api/admin/events/{ev['id']}/media/complete",
            json={"media_ids": [up["media_id"]]}, headers=self.h)
        media = resp.get_json()["media"][0]
        self.assertEqual(media["status"], "uploaded")
        self.assertEqual(media["preview_url"], "")

        # S3-trigger handler: derivatives + IndexFaces
        from lambda_handler import derivative_handler
        event = {"Records": [{"s3": {"object": {"key": up["key"]}}},
                             {"s3": {"object": {"key":
                                 f"snapfind/events/{ev['slug']}/previews/x.jpg"}}}]}
        out = derivative_handler(event, None)
        self.assertEqual(out["results"][0]["status"], "ready")
        self.assertEqual(out["results"][0]["face_count"], 2)
        self.assertEqual(out["results"][1]["status"],
                         "ignored-not-event-original")
        item = self.store.get_event_media(up["media_id"])
        self.assertEqual(item.status, "ready")
        self.assertEqual(item.index_status, "indexed")
        self.assertEqual(item.face_count, 2)
        self.assertEqual(len(item.face_ids), 2)
        self.assertIn(item.s3_preview_key, self.s3.objects)
        self.assertTrue(item.s3_preview_key.startswith(
            f"snapfind/events/{ev['slug']}/previews/"))
        self.assertTrue(item.s3_full_key.startswith(
            f"snapfind/events/{ev['slug']}/full/"))
        self.assertIn(item.s3_full_key, self.s3.objects)
        call = self.rek.index_calls[0]
        self.assertEqual(call["CollectionId"], f"snapfind-{ev['slug']}")
        self.assertEqual(call["ExternalImageId"], up["media_id"])
        self.assertEqual(call["QualityFilter"], "AUTO")
        self.assertEqual(call["Image"]["S3Object"]["Name"], up["key"])

        # duplicate S3 event: no re-index (no duplicate faces)
        out = derivative_handler(
            {"Records": [{"s3": {"object": {"key": up["key"]}}}]}, None)
        self.assertEqual(out["results"][0]["status"], "already-ready")
        self.assertEqual(len(self.rek.index_calls), 1)

        resp = self.client.get(f"/api/admin/events/{ev['id']}/stats",
                               headers=self.h)
        stats = resp.get_json()["stats"]
        self.assertEqual((stats["photos"], stats["photos_ready"],
                          stats["photos_indexed"], stats["faces"]),
                         (1, 1, 1, 2))

    def test_indexing_failure_recorded_not_fatal(self):
        ev = self._event()
        self.rek.fail_index = True
        _, media = self._upload_photo(ev)
        self.assertEqual(media["status"], "ready")
        self.assertEqual(media["index_status"], "failed")
        # Generic admin-facing error; raw AWS detail stays in logs.
        self.assertIn("Face indexing failed",
                      self.store.get_event_media(media["id"]).index_error)
        resp = self.client.get(f"/api/admin/events/{ev['id']}/stats",
                               headers=self.h)
        self.assertEqual(resp.get_json()["stats"]["photos_failed"], 1)
        # reindex after recovery
        self.rek.fail_index = False
        resp = self.client.post(
            f"/api/admin/events/{ev['id']}/media/{media['id']}/reindex",
            headers=self.h)
        self.assertEqual(resp.get_json()["media"]["index_status"], "indexed")
        self.assertEqual(resp.get_json()["media"]["face_count"], 2)

    def test_bulk_reindex_failed(self):
        ev = self._event()
        self.rek.fail_index = True
        _, media1 = self._upload_photo(ev, filename="IMG_1.jpg")
        _, media2 = self._upload_photo(ev, filename="IMG_2.jpg")
        self.assertEqual(media1["index_status"], "failed")
        self.assertEqual(media2["index_status"], "failed")
        # One batch per call; exclude_ids drives the UI loop.
        self.rek.fail_index = False
        resp = self.client.post(
            f"/api/admin/events/{ev['id']}/media/reindex-failed",
            json={"limit": 1}, headers=self.h)
        self.assertEqual(resp.status_code, 200, resp.get_json())
        data = resp.get_json()
        self.assertEqual((data["processed"], data["remaining"],
                          data["failed_total"]), (1, 1, 2))
        resp = self.client.post(
            f"/api/admin/events/{ev['id']}/media/reindex-failed",
            json={}, headers=self.h)
        data = resp.get_json()
        self.assertEqual((data["processed"], data["remaining"]), (1, 0))
        for media in (media1, media2):
            item = self.store.get_event_media(media["id"])
            self.assertEqual(item.index_status, "indexed")
            self.assertEqual(item.face_count, 2)
        # Nothing failed: no-op, and ensure_collection was cached
        # per container (one CreateCollection for the whole event).
        resp = self.client.post(
            f"/api/admin/events/{ev['id']}/media/reindex-failed",
            json={}, headers=self.h)
        self.assertEqual(resp.get_json()["processed"], 0)

    def test_search_threshold_cap_and_selfie_not_stored(self):
        ev = self._event(search_cap=2)
        up, media = self._upload_photo(ev)
        other_up, _ = self._upload_photo(ev, filename="IMG_2.jpg")
        self.rek.search_matches = [
            (up["media_id"], 97.5),
            (up["media_id"], 91.0),          # duplicate face, lower sim
            ("f" * 32, 99.0),               # unknown media: dropped
            (other_up["media_id"], 85.0),    # below threshold 90
        ]
        selfie = make_photo_bytes(color=(1, 2, 3))
        resp = self._search(ev["slug"], selfie=selfie)
        self.assertEqual(resp.status_code, 200, resp.get_json())
        data = resp.get_json()
        self.assertEqual(data["count"], 1)
        match = data["matches"][0]
        self.assertEqual(match["media_id"], up["media_id"])
        self.assertNotIn("similarity", match)  # not exposed to guests
        self.assertIn("-preview-v1.jpg", match["preview_url"])
        self.assertIn("-full-v1.jpg", match["full_url"])
        self.assertNotIn("originals/", match["preview_url"]
                         + match["full_url"] + match["download_url"])
        self.assertEqual(data["searches_remaining"], 1)
        call = self.rek.search_calls[0]
        self.assertEqual(call["FaceMatchThreshold"], 90.0)
        self.assertEqual(call["CollectionId"], f"snapfind-{ev['slug']}")
        # selfie bytes nowhere in S3 or the store
        for stored, _ in self.s3.objects.values():
            self.assertNotEqual(stored, selfie)
        self.assertNotIn(selfie, repr(self.store._data).encode(
            "utf-8", "ignore"))

        # invalid selfie: rejected before cap/Rekognition
        resp = self._search(ev["slug"], selfie=b"not an image")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(len(self.rek.search_calls), 1)

        # second search OK, third hits the cap without a paid call
        self.assertEqual(self._search(ev["slug"]).status_code, 200)
        resp = self._search(ev["slug"])
        self.assertEqual(resp.status_code, 429)
        self.assertEqual(len(self.rek.search_calls), 2)
        self.assertEqual(self.store.get_event(ev["id"]).search_count, 2)

    def test_search_no_face_and_no_collection(self):
        ev = self._event()
        # nothing indexed yet: empty result, not an error
        resp = self._search(ev["slug"])
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.get_json()["count"], 0)
        self._upload_photo(ev)
        resp = self._search(ev["slug"], selfie=b"\xff\xd8NOFACE")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("clear face", resp.get_json()["error"])

    def test_pin_off_and_on(self):
        # PIN explicitly off: unlock is a no-op, search needs no PIN
        ev = self._event()
        self._upload_photo(ev)
        resp = self.client.post(f"/api/events/{ev['slug']}/unlock", json={})
        self.assertEqual(resp.get_json()["pin_required"], False)
        self.assertEqual(self._search(ev["slug"]).status_code, 200)

        # PIN on
        ev2 = self._event(name="Private Party", pin="4321")
        self.assertTrue(ev2["pin_required"])
        up2, _ = self._upload_photo(ev2)
        self.rek.search_matches = [(up2["media_id"], 95.0)]
        resp = self.client.get(f"/api/events/{ev2['slug']}")
        self.assertTrue(resp.get_json()["event"]["pin_required"])
        # no PIN: 401, no Rekognition call, no cap consumed
        calls_before = len(self.rek.search_calls)
        resp = self._search(ev2["slug"])
        self.assertEqual(resp.status_code, 401)
        self.assertEqual(len(self.rek.search_calls), calls_before)
        self.assertEqual(self.store.get_event(ev2["id"]).search_count, 0)
        # wrong PIN unlock, then right PIN -> token -> search works
        resp = self.client.post(f"/api/events/{ev2['slug']}/unlock",
                                json={"pin": "0000"})
        self.assertEqual(resp.status_code, 401)
        resp = self.client.post(f"/api/events/{ev2['slug']}/unlock",
                                json={"pin": "4321"})
        self.assertEqual(resp.status_code, 200)
        token = resp.get_json()["token"]
        resp = self._search(ev2["slug"],
                            headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.get_json()["count"], 1)
        # PIN supplied directly with the search also works
        resp = self._search(ev2["slug"], form={"pin": "4321"})
        self.assertEqual(resp.status_code, 200)
        # turning PIN off via PATCH reopens guest access
        resp = self.client.patch(f"/api/admin/events/{ev2['id']}",
                                 json={"pin_enabled": False}, headers=self.h)
        self.assertFalse(resp.get_json()["event"]["pin_required"])
        self.assertEqual(self._search(ev2["slug"]).status_code, 200)

    def test_update_event(self):
        ev = self._event()
        resp = self.client.patch(
            f"/api/admin/events/{ev['id']}",
            json={"search_cap": 500, "retention_days": 30,
                  "event_date": "2026-12-25"}, headers=self.h)
        data = resp.get_json()["event"]
        self.assertEqual(data["search_cap"], 500)
        self.assertEqual(data["retention_days"], 30)
        self.assertEqual(data["event_date"], "2026-12-25")
        created = datetime.fromisoformat(data["created_at"])
        self.assertEqual(datetime.fromisoformat(data["expires_at"]) - created,
                         timedelta(days=30))
        resp = self.client.patch(f"/api/admin/events/{ev['id']}",
                                 json={"search_cap": 0}, headers=self.h)
        self.assertEqual(resp.status_code, 400)
        resp = self.client.post("/api/admin/events",
                                json={"name": "Bad PIN", "pin": "12"},
                                headers=self.h)
        self.assertEqual(resp.status_code, 400)

    def test_delete_event_cleans_everything(self):
        ev = self._event()
        up, media = self._upload_photo(ev)
        orphan = f"snapfind/events/{ev['slug']}/originals/orphan.jpg"
        self.s3.objects[orphan] = (b"orphan", "image/jpeg")
        self.assertIn(f"snapfind-{ev['slug']}", self.rek.collections)
        resp = self.client.delete(f"/api/admin/events/{ev['id']}",
                                  headers=self.h)
        # Async delete: 202 accepted (inline purge in tests).
        self.assertEqual(resp.status_code, 202, resp.get_json())
        data = resp.get_json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["media_deleted"], 1)
        self.assertTrue(data["collection_deleted"])
        self.assertIsNone(self.store.get_event(ev["id"]))
        self.assertIsNone(self.store.get_event_media(up["media_id"]))
        self.assertEqual([k for k in self.s3.objects
                          if k.startswith("snapfind/events/")], [])
        self.assertNotIn(f"snapfind-{ev['slug']}", self.rek.collections)
        resp = self.client.get(f"/api/events/{ev['slug']}")
        self.assertEqual(resp.status_code, 404)

    def test_delete_single_media_removes_faces(self):
        ev = self._event()
        up, media = self._upload_photo(ev)
        face_ids = list(self.store.get_event_media(up["media_id"]).face_ids)
        resp = self.client.delete(f"/api/admin/event-media/{up['media_id']}",
                                  headers=self.h)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(sorted(self.rek.deleted_faces), sorted(face_ids))
        self.assertIsNone(self.store.get_event_media(up["media_id"]))
        self.assertEqual([k for k in self.s3.objects
                          if up["media_id"] in k], [])

    def test_expiry_deletes_old_event_only(self):
        old = self._event(name="Old Wedding")
        self._upload_photo(old)
        fresh = self._event(name="Fresh Wedding")
        record = self.store.get_event(old["id"])
        record.expires_at = (datetime.now(timezone.utc).replace(tzinfo=None)
                             - timedelta(days=1)).isoformat()
        self.store.put_event(record)
        # guest access already refused for the expired event
        resp = self.client.get(f"/api/events/{old['slug']}")
        self.assertEqual(resp.status_code, 410)
        from lambda_handler import derivative_handler
        out = derivative_handler(
            {"source": "aws.events", "detail-type": "Scheduled Event"}, None)
        self.assertEqual([e["slug"] for e in out["expired"]], [old["slug"]])
        self.assertIsNone(self.store.get_event(old["id"]))
        self.assertIsNotNone(self.store.get_event(fresh["id"]))
        self.assertNotIn(f"snapfind-{old['slug']}", self.rek.collections)
        self.assertEqual([k for k in self.s3.objects
                          if f"/{old['slug']}/" in k], [])


class ProductAuthSeparationTest(unittest.TestCase):
    """Moments vs Events admin logins must not interfere."""

    @classmethod
    def setUpClass(cls):
        import app as app_module
        cls.mod = app_module
        cls.app = app_module.app

    def setUp(self):
        self.store = MemoryStore()
        set_store_for_tests(self.store)
        self.mod._admin_ensured = False
        self.client = self.app.test_client()

    def _login(self, product=None, email="admin@test.local",
               password="admin-pass-123"):
        body = {"email": email, "password": password}
        if product is not None:
            body["product"] = product
        return self.client.post("/api/auth/login", json=body)

    def _headers(self, product, **kwargs):
        resp = self._login(product, **kwargs)
        self.assertEqual(resp.status_code, 200, resp.get_json())
        return {"Authorization": f"Bearer {resp.get_json()['token']}"}, resp

    def _signup(self, product, email="both@test.local",
                password="moments-pass"):
        return self.client.post("/api/auth/signup", json={
            "name": "Both", "email": email, "phone": "+919999999999",
            "password": password, "product": product})

    def test_cross_scope_rejected_both_ways(self):
        import jwt as pyjwt
        moments_h, moments_login = self._headers("moments")
        events_h, events_login = self._headers("events")
        # separate seeded records, scoped tokens, /me reflects scope
        self.assertNotEqual(moments_login.get_json()["user"]["id"],
                            events_login.get_json()["user"]["id"])
        for resp, product in ((moments_login, "moments"),
                              (events_login, "events")):
            claims = pyjwt.decode(resp.get_json()["token"], "test-jwt-secret",
                                  algorithms=["HS256"])
            self.assertEqual(claims["product"], product)
            self.assertEqual(claims["scope"], f"{product}:admin")
            self.assertEqual(resp.get_json()["scope"], f"{product}:admin")
        for headers, product in ((moments_h, "moments"),
                                 (events_h, "events")):
            me = self.client.get("/api/auth/me", headers=headers)
            self.assertEqual(me.status_code, 200)
            user = me.get_json()["user"]
            self.assertEqual((user["product"], user["scope"],
                              user["is_owner"]),
                             (product, f"{product}:admin", True))
        # own product works
        self.assertEqual(self.client.get(
            "/api/admin/galleries", headers=moments_h).status_code, 200)
        self.assertEqual(self.client.get(
            "/api/admin/users", headers=moments_h).status_code, 200)
        self.assertEqual(self.client.get(
            "/api/admin/events", headers=events_h).status_code, 200)
        # cross-scope is 403 both ways (galleries, users, events)
        for method, path, headers in [
                ("get", "/api/admin/events", moments_h),
                ("post", "/api/admin/events", moments_h),
                ("get", "/api/events", moments_h),
                ("get", "/api/admin/galleries", events_h),
                ("post", "/api/admin/galleries", events_h),
                ("get", "/api/admin/users", events_h)]:
            resp = getattr(self.client, method)(
                path, json={"name": "X"}, headers=headers)
            self.assertEqual(resp.status_code, 403, (method, path))
        # invalid token is 401, not 403
        bad_h = {"Authorization": "Bearer not-a-token"}
        self.assertEqual(self.client.get(
            "/api/admin/events", headers=bad_h).status_code, 401)
        self.assertEqual(self.client.get(
            "/api/admin/galleries", headers=bad_h).status_code, 401)
        # moments user list never shows the events admin record
        users = self.client.get("/api/admin/users",
                                headers=moments_h).get_json()["users"]
        self.assertEqual([u["product"] for u in users], ["moments"])
        self.assertTrue(users[0]["is_owner"])

    def test_same_email_both_products_separate_passwords(self):
        # Public signup is closed for both products (invite-only)…
        self.assertEqual(self._signup("moments").status_code, 403)
        self.assertEqual(self._signup("events").status_code, 403)
        # …but owner-created accounts: same email, one per product,
        # separate passwords, each works only for its own product.
        from store import User
        ids = {}
        for product, password in (("moments", "moments-pass-1"),
                                  ("events", "events-pass-1")):
            user = User(name="Both", email="both@test.local",
                        role="guest", product=product)
            user.set_password(password)
            self.store.put_user(user)
            ids[product] = user.id
        self.assertNotEqual(ids["moments"], ids["events"])
        self.assertEqual(self._login(
            "moments", email="both@test.local",
            password="moments-pass-1").status_code, 200)
        self.assertEqual(self._login(
            "moments", email="both@test.local",
            password="events-pass-1").status_code, 401)
        self.assertEqual(self._login(
            "events", email="both@test.local",
            password="events-pass-1").status_code, 200)
        self.assertEqual(self._login(
            "events", email="both@test.local",
            password="moments-pass-1").status_code, 401)
        # no product = legacy moments login
        self.assertEqual(self._login(
            email="both@test.local",
            password="moments-pass-1").status_code, 200)
        # store lookups are per product, default moments
        self.assertEqual(
            self.store.get_user_by_email("both@test.local").product,
            "moments")
        self.assertEqual(
            self.store.get_user_by_email("both@test.local", "events").id,
            ids["events"])

    def test_invalid_product_rejected(self):
        for product in ("bogus", 42, ["events"]):
            self.assertEqual(self._login(product).status_code, 400, product)
            self.assertEqual(self._signup(product).status_code, 400, product)

    def test_legacy_record_and_token_are_moments(self):
        import jwt as pyjwt
        from store import User
        legacy = User(name="Legacy", email="legacy@test.local",
                      role="admin")
        legacy.set_password("legacy-pass")
        del legacy.product  # pre-separation record: no product attribute
        self.store.put_user(legacy)
        self.assertEqual(self.store.get_user_by_email(
            "legacy@test.local").id, legacy.id)
        self.assertIsNone(self.store.get_user_by_email(
            "legacy@test.local", "events"))
        # default (moments) login works; events login does not
        headers, _ = self._headers(
            None, email="legacy@test.local", password="legacy-pass")
        self.assertEqual(self._login(
            "events", email="legacy@test.local",
            password="legacy-pass").status_code, 401)
        # legacy token without product/scope claims = moments scope
        now = datetime.now(timezone.utc)
        token = pyjwt.encode(
            {"sub": legacy.id, "role": "admin", "iat": now,
             "exp": now + timedelta(days=1)},
            "test-jwt-secret", algorithm="HS256")
        legacy_h = {"Authorization": f"Bearer {token}"}
        me = self.client.get("/api/auth/me", headers=legacy_h)
        self.assertEqual(me.get_json()["user"]["product"], "moments")
        self.assertEqual(me.get_json()["user"]["scope"], "moments:admin")
        self.assertEqual(self.client.get(
            "/api/admin/galleries", headers=legacy_h).status_code, 200)
        self.assertEqual(self.client.get(
            "/api/admin/events", headers=legacy_h).status_code, 403)
        self.assertEqual(self.client.get(
            "/api/admin/galleries", headers=headers).status_code, 200)

    def test_ensure_admin_seeds_both_once(self):
        self.mod.ensure_admin()
        self.mod._admin_ensured = False
        self.mod.ensure_admin()  # idempotent: no duplicates
        admins = [u for u in self.store.list_users()
                  if u.email == "admin@test.local"]
        self.assertEqual(sorted(u.product for u in admins),
                         ["events", "moments"])
        self.assertTrue(all(u.role == "admin" for u in admins))


class DynamoEventStoreMotoTest(unittest.TestCase):
    def test_dynamo_event_crud_gsis_and_atomic_cap(self):
        try:
            import boto3
            from moto import mock_aws
        except ImportError:
            self.skipTest("moto not installed")
        with mock_aws():
            client = boto3.client("dynamodb", region_name="ap-southeast-2")
            specs = [("snapfind-events", [("slug-index", "slug"),
                                          ("admin-index", "admin_id")]),
                     ("snapfind-media", [("event-index", "event_id")])]
            for name, gsis in specs:
                client.create_table(
                    TableName=name,
                    KeySchema=[{"AttributeName": "id", "KeyType": "HASH"}],
                    AttributeDefinitions=[{"AttributeName": "id",
                                           "AttributeType": "S"}] + [
                        {"AttributeName": a, "AttributeType": "S"}
                        for _, a in gsis],
                    BillingMode="PROVISIONED",
                    ProvisionedThroughput={"ReadCapacityUnits": 5,
                                           "WriteCapacityUnits": 5},
                    GlobalSecondaryIndexes=[{
                        "IndexName": idx,
                        "KeySchema": [{"AttributeName": a, "KeyType": "HASH"}],
                        "Projection": {"ProjectionType": "ALL"},
                        "ProvisionedThroughput": {"ReadCapacityUnits": 5,
                                                  "WriteCapacityUnits": 5},
                    } for idx, a in gsis],
                )
            store = DynamoStore()
            from store import Event, EventMedia
            ev = Event(name="A B", slug="a-b", admin_id="admin1",
                       search_cap=1, retention_days=60)
            ev.set_pin("1234")
            store.put_event(ev)
            got = store.get_event_by_slug("a-b")
            self.assertEqual(got.id, ev.id)
            self.assertIsInstance(got.search_cap, int)
            self.assertTrue(got.pin_required)
            self.assertTrue(got.check_pin("1234"))
            self.assertEqual(len(store.list_events_by_admin("admin1")), 1)
            self.assertEqual(len(store.list_all_events()), 1)
            # atomic cap: first consumes, second refused
            self.assertEqual(store.increment_event_search_count(ev.id, 1), 1)
            self.assertIsNone(store.increment_event_search_count(ev.id, 1))
            m = EventMedia(event_id=ev.id, filename="x.jpg",
                           status="ready", index_status="indexed",
                           face_count=3, face_ids=["f1", "f2", "f3"])
            store.put_event_media(m)
            rows = store.list_event_media_by_event(ev.id)
            self.assertEqual(rows[0].face_count, 3)
            self.assertIsInstance(rows[0].face_count, int)
            self.assertEqual(rows[0].face_ids, ["f1", "f2", "f3"])
            store.delete_event_media(m.id)
            store.delete_event(ev.id)
            self.assertEqual(store.list_all_events(), [])

    def test_dynamo_user_lookup_filters_by_product(self):
        try:
            import boto3
            from moto import mock_aws
        except ImportError:
            self.skipTest("moto not installed")
        with mock_aws():
            client = boto3.client("dynamodb", region_name="ap-southeast-2")
            client.create_table(
                TableName="moments-users",
                KeySchema=[{"AttributeName": "id", "KeyType": "HASH"}],
                AttributeDefinitions=[
                    {"AttributeName": "id", "AttributeType": "S"},
                    {"AttributeName": "email", "AttributeType": "S"}],
                BillingMode="PROVISIONED",
                ProvisionedThroughput={"ReadCapacityUnits": 5,
                                       "WriteCapacityUnits": 5},
                GlobalSecondaryIndexes=[{
                    "IndexName": "email-index",
                    "KeySchema": [{"AttributeName": "email",
                                   "KeyType": "HASH"}],
                    "Projection": {"ProjectionType": "ALL"},
                    "ProvisionedThroughput": {"ReadCapacityUnits": 5,
                                              "WriteCapacityUnits": 5},
                }],
            )
            from store import User
            store = DynamoStore()
            moments = User(name="M", email="both@test.local",
                           role="admin", product="moments")
            events = User(name="E", email="both@test.local",
                          role="admin", product="events")
            store.put_user(moments)
            store.put_user(events)
            # legacy item with no product attribute at all = moments
            boto3.resource("dynamodb",
                           region_name="ap-southeast-2").Table(
                "moments-users").put_item(Item={
                    "id": "legacy1", "name": "Legacy",
                    "email": "legacy@test.local", "role": "admin",
                    "password_hash": "x", "is_active": True,
                    "created_at": "2026-01-01T00:00:00"})
            self.assertEqual(store.get_user_by_email(
                "both@test.local").id, moments.id)
            self.assertEqual(store.get_user_by_email(
                "both@test.local", "events").id, events.id)
            legacy = store.get_user_by_email("legacy@test.local")
            self.assertEqual((legacy.id, legacy.product),
                             ("legacy1", "moments"))
            self.assertIsNone(store.get_user_by_email(
                "legacy@test.local", "events"))
            self.assertEqual(
                [u.id for u in store.list_users(product="events")],
                [events.id])


if __name__ == "__main__":
    unittest.main()
