"""Regression tests for the 24 Dec 2026 security-audit fixes.

Memory store + fakes, no AWS (pagination uses a stub table).
Run: python -m unittest test_audit_fixes -v
"""
import copy
import io
import os
import subprocess
import sys
import threading
import unittest

os.environ.setdefault("MOMENTS_DB", "memory")
os.environ.setdefault("S3_BUCKET", "dknott-moments-media")
os.environ.setdefault("AWS_REGION", "ap-southeast-2")
os.environ.setdefault("AWS_ACCESS_KEY_ID", "test-key")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "test-secret")
os.environ.setdefault("ADMIN_EMAIL", "admin@test.local")
os.environ.setdefault("ADMIN_PASSWORD", "admin-pass-123")
os.environ.setdefault("JWT_SECRET", "test-jwt-secret")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gallery_s3  # noqa: E402
from store import (  # noqa: E402
    CoupleGallery, DynamoStore, Event, GalleryMedia, MemoryStore,
    decrypt_pin_display, encrypt_pin_display, hash_pin, pin_hash_status,
    set_store_for_tests,
)
from test_security import FakeS3  # noqa: E402


def make_photo_bytes(w=800, h=600, color=(30, 30, 40)):
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, format="JPEG")
    return buf.getvalue()


class DerivativeImportTest(unittest.TestCase):
    def test_derivative_imports_without_jwt_secret(self):
        backend = os.path.dirname(os.path.abspath(__file__))
        env = {k: v for k, v in os.environ.items()
               if k not in ("JWT_SECRET", "SECRET_KEY", "ADMIN_PASSWORD",
                            "PIN_ENCRYPTION_KEY")}
        env["AWS_LAMBDA_FUNCTION_NAME"] = "derivative-test"
        proc = subprocess.run(
            [sys.executable, "-c",
             "import derivative_handler; "
             "print(derivative_handler.derivative_handler("
             "{'Records': []}, None))"],
            cwd=backend, env=env, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("results", proc.stdout)


class ReserveRaceTest(unittest.TestCase):
    def test_concurrent_reservations_never_overshoot(self):
        store = MemoryStore()
        allowed = []

        def worker():
            ok, _retry, _count = store.rate_limit_reserve("k", 5, 900)
            if ok:
                allowed.append(1)

        threads = [threading.Thread(target=worker) for _ in range(50)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(allowed), 5)
        # Refund frees exactly one slot.
        store.rate_limit_decrement("k")
        ok, _r, _c = store.rate_limit_reserve("k", 5, 900)
        self.assertTrue(ok)
        ok, retry, _c = store.rate_limit_reserve("k", 5, 900)
        self.assertFalse(ok)
        self.assertGreater(retry, 0)


class PaginationTest(unittest.TestCase):
    def test_query_and_scan_follow_last_evaluated_key(self):
        pages = [
            {"Items": [{"id": "1", "gallery_id": "g"}],
             "LastEvaluatedKey": {"id": "1"}},
            {"Items": [{"id": "2", "gallery_id": "g"}],
             "LastEvaluatedKey": {"id": "2"}},
            {"Items": [{"id": "3", "gallery_id": "g"}]},
        ]

        class FakeTable:
            def __init__(self):
                self.calls = 0

            def query(self, **kwargs):
                page = pages[self.calls]
                self.calls += 1
                return page

            def scan(self, **kwargs):
                return self.query(**kwargs)

        store = DynamoStore(resource=object())
        fake = FakeTable()
        store._tables["media"] = fake
        rows = store.list_media_by_gallery("g")
        self.assertEqual({r.id for r in rows}, {"1", "2", "3"})
        self.assertEqual(fake.calls, 3)


class WholeRecordResurrectionTest(unittest.TestCase):
    def test_visitor_field_update_cannot_resurrect_rotated_pin(self):
        store = MemoryStore()
        gallery = CoupleGallery(name="A B", slug="a-b-x", admin_id="u1")
        gallery.set_passcode("4021")
        gallery.visitors_json = "[]"
        store.put_gallery(gallery)
        stale = copy.deepcopy(gallery)  # guest request's stale copy
        # Owner rotates PIN + removes collaborator meanwhile.
        gallery.set_passcode("9999")
        gallery.collaborators_json = "[]"
        store.update_fields("galleries", gallery.id, {
            "passcode_hash": gallery.passcode_hash,
            "pin_display": gallery.pin_display,
            "pin_version": gallery.pin_version,
            "collaborators_json": "[]"})
        # Guest visitor submit writes ONLY visitors_json, pinned.
        ok = store.update_fields(
            "galleries", gallery.id,
            {"visitors_json": '[{"name": "Guest"}]'},
            expected={"visitors_json": stale.visitors_json})
        self.assertTrue(ok)
        stored = store.get_gallery(gallery.id)
        self.assertTrue(stored.check_passcode("9999"))
        self.assertFalse(stored.check_passcode("4021"))
        self.assertIn("Guest", stored.visitors_json)
        # Conditional write refuses a stale expected value.
        self.assertFalse(store.update_fields(
            "galleries", gallery.id, {"visitors_json": "[]"},
            expected={"visitors_json": "[]"}))


class PepperedPinTest(unittest.TestCase):
    def test_peppered_format_and_legacy_migration(self):
        stored = hash_pin("4021")
        self.assertTrue(stored.startswith("pin-hmac-v1$"))
        self.assertEqual(pin_hash_status(stored, "4021"), (True, False))
        self.assertEqual(pin_hash_status(stored, "0000"), (False, False))
        from werkzeug.security import generate_password_hash
        legacy = generate_password_hash("4021")  # old scrypt format
        self.assertEqual(pin_hash_status(legacy, "4021"), (True, True))

    def test_separate_pin_key_decrypts_legacy_ciphertext(self):
        old = os.environ.pop("PIN_ENCRYPTION_KEY", None)
        try:
            legacy_cipher = encrypt_pin_display("4021")
            os.environ["PIN_ENCRYPTION_KEY"] = "separate-pin-key-0123456789"
            # Legacy JWT-derived ciphertext still decrypts...
            self.assertEqual(decrypt_pin_display(legacy_cipher), "4021")
            # ...and migration re-encrypts under the separate key.
            gallery = CoupleGallery(pin_display=legacy_cipher)
            from store import migrate_pin_displays
            self.assertTrue(migrate_pin_displays(gallery))
            self.assertNotEqual(gallery.pin_display, legacy_cipher)
            self.assertEqual(
                decrypt_pin_display(gallery.pin_display), "4021")
            # Pepper migration across the key change also verifies.
            legacy_hash = hash_pin("4021")  # under separate key now
            os.environ.pop("PIN_ENCRYPTION_KEY", None)
            ok, migrate = pin_hash_status(legacy_hash, "4021")
            # Without the separate key the hash cannot verify (that is
            # the pepper doing its job); with it, it verifies.
            self.assertFalse(ok)
            os.environ["PIN_ENCRYPTION_KEY"] = "separate-pin-key-0123456789"
            self.assertEqual(pin_hash_status(legacy_hash, "4021"),
                             (True, False))
        finally:
            os.environ.pop("PIN_ENCRYPTION_KEY", None)
            if old is not None:
                os.environ["PIN_ENCRYPTION_KEY"] = old


class AppFixesTest(unittest.TestCase):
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
        self.client = self.app.test_client()
        resp = self.client.post("/api/auth/login", json={
            "email": "admin@test.local", "password": "admin-pass-123"})
        self.h = {"Authorization": f"Bearer {resp.get_json()['token']}"}
        g = self.client.post("/api/admin/galleries",
                             json={"name": "Asha Vikram"}, headers=self.h)
        self.g = g.get_json()["gallery"]
        self.client.put(f"/api/admin/galleries/{self.g['id']}/passcode",
                        json={"passcode": "4021", "guest_passcode": "2468"},
                        headers=self.h)

    def tearDown(self):
        gallery_s3.set_client_for_tests(None)

    def _unlock(self, pin):
        return self.client.post(
            f"/api/gallery/{self.g['slug']}/unlock", json={"passcode": pin})

    def test_legacy_scrypt_pin_unlocks_and_migrates(self):
        from werkzeug.security import generate_password_hash
        gallery = self.store.get_gallery(self.g["id"])
        gallery.passcode_hash = generate_password_hash("4021")
        resp = self._unlock("4021")
        self.assertEqual(resp.status_code, 200, resp.get_json())
        self.assertTrue(
            gallery.passcode_hash.startswith("pin-hmac-v1$"))

    def test_client_guest_pin_equality_both_directions(self):
        resp = self.client.put(
            f"/api/admin/galleries/{self.g['id']}/passcode",
            json={"passcode": "2468"}, headers=self.h)
        self.assertEqual(resp.status_code, 400)
        resp = self.client.put(
            f"/api/admin/galleries/{self.g['id']}/passcode",
            json={"guest_passcode": "4021"}, headers=self.h)
        self.assertEqual(resp.status_code, 400)

    def test_download_off_preview_only_and_view_no_video(self):
        gallery = self.store.get_gallery(self.g["id"])
        gallery.guest_download = "off"
        photo = GalleryMedia(
            gallery_id=gallery.id, filename="p.jpg", status="ready",
            s3_key="originals/p.jpg", s3_preview_key="previews/p-prev.jpg",
            s3_full_key="previews/p-full.jpg")
        video = GalleryMedia(
            gallery_id=gallery.id, filename="v.mp4", media_type="video",
            status="ready", s3_key="originals/v.mp4",
            s3_preview_key="previews/v-poster.jpg", poster_status="ready")
        self.store.put_media(photo)
        self.store.put_media(video)
        token = self._unlock("2468").get_json()["token"]
        resp = self.client.get(
            f"/api/gallery/{self.g['slug']}/media",
            headers={"Authorization": f"Bearer {token}"})
        media = {m["filename"]: m for m in resp.get_json()["media"]}
        self.assertIn("p-prev", media["p.jpg"]["url"])
        self.assertNotIn("p-full", media["p.jpg"]["url"])
        self.assertEqual(media["p.jpg"]["download_url"], "")
        self.assertIn("size_bytes", media["p.jpg"])
        self.assertIn("created_at", media["p.jpg"])
        self.assertEqual(media["v.mp4"]["media_type"], "video")
        self.assertEqual(media["v.mp4"]["url"], "")
        self.assertIn("v-poster", media["v.mp4"]["display_url"])
        # View collaborator payload: no original video URL.
        view = self.mod.gallery_media_payload(
            video, admin=True, gallery=gallery, include_clean=False)
        self.assertEqual(view["url"], "")
        self.assertEqual(view["download_url"], "")

    def test_share_image_dp_photo_when_pin_on(self):
        gallery = self.store.get_gallery(self.g["id"])
        photo = GalleryMedia(
            gallery_id=gallery.id, filename="p.jpg", status="ready",
            s3_key="originals/p.jpg", s3_preview_key="previews/p-prev.jpg",
            s3_full_key="previews/p-full.jpg")
        self.store.put_media(photo)
        self.s3.objects["previews/p-prev.jpg"] = (
            make_photo_bytes(color=(200, 30, 30)), "image/jpeg")
        branded = gallery_s3.share_image_jpeg(None)
        # Client wants DP photo on WhatsApp link even with PIN set
        # (watermarked preview), not the branded logo card.
        resp = self.client.get(f"/api/gallery/{self.g['slug']}/share.jpg")
        self.assertEqual(resp.status_code, 200)
        self.assertNotEqual(resp.data, branded)
        # Admin gallery payload carries cover_url for row/avatar.
        with self.mod.app.test_request_context():
            payload = self.mod.gallery_payload(gallery, "owner")
        self.assertTrue(payload["cover_url"])
        self.assertIn("p-prev", payload["cover_url"])

    def test_valid_event_token_bypasses_global_lockout(self):
        resp = self.client.post("/api/auth/login", json={
            "email": "admin@test.local", "password": "admin-pass-123",
            "product": "events"})
        eh = {"Authorization": f"Bearer {resp.get_json()['token']}"}
        ev = self.client.post("/api/admin/events",
                              json={"name": "Party", "pin": "4321"},
                              headers=eh).get_json()["event"]
        token = self.client.post(
            f"/api/events/{ev['slug']}/unlock",
            json={"pin": "4321"}).get_json()["token"]
        # Exhaust the global wrong-PIN budget from rotating IPs.
        old = self.mod.GLOBAL_FAIL_LIMIT
        self.mod.GLOBAL_FAIL_LIMIT = 3
        try:
            for i in range(3):
                self.client.post(
                    f"/api/events/{ev['slug']}/unlock",
                    json={"pin": "0000"},
                    environ_base={"REMOTE_ADDR": f"10.0.0.{i}"})
            # Correct PIN via unlock is locked out globally...
            resp = self.client.post(
                f"/api/events/{ev['slug']}/unlock", json={"pin": "4321"},
                environ_base={"REMOTE_ADDR": "10.9.9.9"})
            self.assertEqual(resp.status_code, 429)
            # ...but an already-unlocked guest token still searches.
            import events_service
            original = events_service.search_event_faces
            events_service.search_event_faces = lambda event, selfie: []
            try:
                resp = self.client.post(
                    f"/api/events/{ev['slug']}/search",
                    data={"selfie": (io.BytesIO(make_photo_bytes()),
                                     "s.jpg")},
                    content_type="multipart/form-data",
                    headers={"Authorization": f"Bearer {token}"},
                    environ_base={"REMOTE_ADDR": "10.9.9.9"})
                self.assertEqual(resp.status_code, 200, resp.get_json())
            finally:
                events_service.search_event_faces = original
            # Owner manual unlock clears the global budget.
            resp = self.client.post(
                f"/api/admin/events/{ev['id']}/unlock-reset", headers=eh)
            self.assertEqual(resp.status_code, 200)
            resp = self.client.post(
                f"/api/events/{ev['slug']}/unlock", json={"pin": "4321"},
                environ_base={"REMOTE_ADDR": "10.9.9.9"})
            self.assertEqual(resp.status_code, 200)
        finally:
            self.mod.GLOBAL_FAIL_LIMIT = old

    def test_search_service_error_refunds_cap(self):
        resp = self.client.post("/api/auth/login", json={
            "email": "admin@test.local", "password": "admin-pass-123",
            "product": "events"})
        eh = {"Authorization": f"Bearer {resp.get_json()['token']}"}
        ev = self.client.post("/api/admin/events",
                              json={"name": "Party", "pin_enabled": False},
                              headers=eh).get_json()["event"]
        import events_service
        original = events_service.search_event_faces

        def boom(event, selfie):
            raise events_service.EventServiceError("rekognition down")
        events_service.search_event_faces = boom
        try:
            resp = self.client.post(
                f"/api/events/{ev['slug']}/search",
                data={"selfie": (io.BytesIO(make_photo_bytes()), "s.jpg")},
                content_type="multipart/form-data")
            self.assertEqual(resp.status_code, 502)
        finally:
            events_service.search_event_faces = original
        self.assertEqual(self.store.get_event(ev["id"]).search_count, 0)

    def test_expired_event_rejects_admin_writes(self):
        resp = self.client.post("/api/auth/login", json={
            "email": "admin@test.local", "password": "admin-pass-123",
            "product": "events"})
        eh = {"Authorization": f"Bearer {resp.get_json()['token']}"}
        ev = self.client.post("/api/admin/events",
                              json={"name": "Old", "pin_enabled": False},
                              headers=eh).get_json()["event"]
        stored = self.store.get_event(ev["id"])
        stored.expires_at = "2020-01-01T00:00:00"
        resp = self.client.patch(f"/api/admin/events/{ev['id']}",
                                 json={"name": "New"}, headers=eh)
        self.assertEqual(resp.status_code, 410)
        resp = self.client.post(
            f"/api/admin/events/{ev['id']}/media/presign",
            json={"files": [{"filename": "a.jpg", "size": 10}]},
            headers=eh)
        self.assertEqual(resp.status_code, 410)


class DerivativeValidationTest(unittest.TestCase):
    def setUp(self):
        self.s3 = FakeS3()
        gallery_s3.set_client_for_tests(self.s3)

    def tearDown(self):
        gallery_s3.set_client_for_tests(None)

    def test_video_magic_fail_closed(self):
        self.s3.objects["originals/v.mp4"] = (b"<html>not a video</html>",
                                             "video/mp4")
        media = GalleryMedia(filename="v.mp4", media_type="video",
                             s3_key="originals/v.mp4",
                             s3_preview_key="previews/v-poster.jpg")
        with self.assertRaises(gallery_s3.GalleryStorageError):
            gallery_s3.generate_derivatives(media)

    def test_derivative_records_real_dimensions(self):
        self.s3.objects["originals/p.jpg"] = (
            make_photo_bytes(800, 1200), "image/jpeg")
        media = GalleryMedia(filename="p.jpg", media_type="photo",
                             s3_key="originals/p.jpg",
                             s3_preview_key="previews/p-prev.jpg",
                             s3_full_key="previews/p-full.jpg")
        gallery_s3.generate_derivatives(media)
        self.assertGreater(media.width, 0)
        self.assertAlmostEqual(media.height / media.width, 1.5, places=2)

    def test_presigned_put_is_conditional(self):
        captured = {}

        class FakeClient:
            def generate_presigned_url(self, op, Params, ExpiresIn):
                captured.update(Params)
                return "https://example.invalid/put"

        gallery_s3.set_client_for_tests(FakeClient())
        url = gallery_s3.presigned_put_url(
            "originals/a.jpg", "image/jpeg", content_length=10)
        self.assertTrue(url)
        self.assertEqual(captured.get("IfNoneMatch"), "*")

    def test_delete_versions_chunked_over_1000(self):
        calls = []

        class FakePaginator:
            def paginate(self, Bucket, Prefix):
                yield {"Versions": [
                    {"Key": "k.jpg", "VersionId": str(i)}
                    for i in range(2500)]}

        class FakeClient:
            def get_paginator(self, name):
                return FakePaginator()

            def delete_objects(self, Bucket, Delete):
                calls.append(len(Delete["Objects"]))
                return {}

            def delete_object(self, Bucket, Key):
                return {}

        gallery_s3.set_client_for_tests(FakeClient())
        self.assertTrue(gallery_s3.delete_media(["k.jpg"]))
        self.assertEqual(calls, [1000, 1000, 500])

    def test_watermark_size_actually_applies(self):
        data = make_photo_bytes(w=1200, h=900, color=(20, 20, 20))
        _p1, full_small = gallery_s3.make_photo_derivatives(
            data, "white", size=5)
        _p2, full_big = gallery_s3.make_photo_derivatives(
            data, "white", size=25)
        self.assertNotEqual(full_small, full_big)


if __name__ == "__main__":
    unittest.main()
