"""Security-hardening regression tests (23 Dec 2026 audit fixes).

Memory store + fake S3, no AWS. Run:
    python -m unittest test_security_hardening -v
"""
import io
import os
import subprocess
import sys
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
    GalleryMedia, MemoryStore, User, decrypt_pin_display,
    encrypt_pin_display, set_store_for_tests,
)
from test_security import FakeS3, make_photo_bytes  # noqa: E402


class HardeningTest(unittest.TestCase):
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
        os.environ.pop("LEGACY_MULTIPART_UPLOADS", None)
        self.client = self.app.test_client()
        resp = self.client.post("/api/auth/login", json={
            "email": "admin@test.local", "password": "admin-pass-123"})
        self.assertEqual(resp.status_code, 200, resp.get_json())
        self.h = {"Authorization": f"Bearer {resp.get_json()['token']}"}
        g = self.client.post("/api/admin/galleries",
                             json={"name": "Asha Vikram"}, headers=self.h)
        self.g = g.get_json()["gallery"]
        self.client.put(f"/api/admin/galleries/{self.g['id']}/passcode",
                        json={"passcode": "4021", "guest_passcode": "2468"},
                        headers=self.h)

    def tearDown(self):
        gallery_s3.set_client_for_tests(None)
        os.environ.pop("LEGACY_MULTIPART_UPLOADS", None)

    def _login(self, email, password="second-pass-123", product="moments"):
        return self.client.post("/api/auth/login", json={
            "email": email, "password": password, "product": product})

    def _events_h(self):
        resp = self._login("admin@test.local", "admin-pass-123", "events")
        self.assertEqual(resp.status_code, 200, resp.get_json())
        return {"Authorization": f"Bearer {resp.get_json()['token']}"}

    def _make_admin(self, email="second@test.local", product="moments"):
        user = User(name="Second", email=email, role="admin", product=product)
        user.set_password("second-pass-123")
        self.store.put_user(user)
        return user

    # ------------------------------------------------ PIN encryption
    def test_pin_encrypted_at_rest_owner_only_display(self):
        stored = self.store.get_gallery(self.g["id"])
        self.assertTrue(stored.pin_display.startswith("enc:v1:"))
        self.assertTrue(stored.guest_pin_display.startswith("enc:v1:"))
        self.assertNotIn("4021", stored.pin_display)
        listed = self.client.get("/api/admin/galleries", headers=self.h)
        self.assertEqual(listed.get_json()["galleries"][0]["pin_display"],
                         "4021")
        # Round-trip + tamper rejection.
        cipher = encrypt_pin_display("9999")
        self.assertEqual(decrypt_pin_display(cipher), "9999")
        self.assertIsNone(decrypt_pin_display(cipher[:-2] + "aa"))

    def test_legacy_plaintext_pin_migrates_on_read_and_write(self):
        stored = self.store.get_gallery(self.g["id"])
        stored.pin_display = "4021"  # legacy plaintext, bypassing put
        listed = self.client.get("/api/admin/galleries", headers=self.h)
        self.assertEqual(listed.get_json()["galleries"][0]["pin_display"],
                         "4021")
        self.assertTrue(stored.pin_display.startswith("enc:v1:"))
        stored.guest_pin_display = "2468"
        self.store.put_gallery(stored)  # write migration
        self.assertTrue(stored.guest_pin_display.startswith("enc:v1:"))

    def test_view_collaborator_no_pin_pii_clean(self):
        self._make_admin()
        # Visitor PII present.
        gallery = self.store.get_gallery(self.g["id"])
        gallery.visitors_json = '[{"name":"Guest","email":"g@x.com"}]'
        gallery.visitor_form_enabled = True
        self.store.put_gallery(gallery)
        m = GalleryMedia(gallery_id=self.g["id"], filename="p.jpg",
                         status="ready", s3_key="originals/p.jpg",
                         s3_preview_key="previews/p.jpg",
                         s3_full_key="full/p.jpg")
        self.store.put_media(m)
        self.client.patch(
            f"/api/admin/galleries/{self.g['id']}/settings",
            json={"collaborators": [{"email": "second@test.local",
                                     "role": "view"}]}, headers=self.h)
        oh = {"Authorization":
              f"Bearer {self._login('second@test.local').get_json()['token']}"}
        listed = self.client.get("/api/admin/galleries", headers=oh).get_json()
        view_g = listed["galleries"][0]
        self.assertEqual(view_g["access"], "view")
        self.assertIsNone(view_g["pin_display"])
        self.assertIsNone(view_g["guest_pin_display"])
        self.assertEqual(view_g["collaborators"], [])
        settings = self.client.get(
            f"/api/admin/galleries/{self.g['id']}/settings",
            headers=oh).get_json()
        self.assertEqual(settings["visitors"], [])
        media = self.client.get(
            f"/api/admin/galleries/{self.g['id']}/media",
            headers=oh).get_json()
        self.assertIsNone(media["pin_display"])
        self.assertEqual(media["media"][0]["clean_url"], "")
        self.assertNotIn("originals/", str(media))
        # View/edit cannot rotate PINs (owner-only).
        resp = self.client.put(
            f"/api/admin/galleries/{self.g['id']}/passcode",
            json={"passcode": "0000"}, headers=oh)
        self.assertEqual(resp.status_code, 403)

    # ------------------------------------------------ global budget
    def test_global_pin_budget_across_ips(self):
        old = self.mod.GLOBAL_FAIL_LIMIT
        self.mod.GLOBAL_FAIL_LIMIT = 3
        try:
            for i in range(3):
                resp = self.client.post(
                    f"/api/gallery/{self.g['slug']}/unlock",
                    json={"passcode": "0000"},
                    environ_base={"REMOTE_ADDR": f"10.0.0.{i}"})
                # 3rd failure reaches the global budget -> 429 starts.
                self.assertEqual(resp.status_code, 401 if i < 2 else 429)
            # Fresh IP, correct PIN: global budget still locks.
            resp = self.client.post(
                f"/api/gallery/{self.g['slug']}/unlock",
                json={"passcode": "4021"},
                environ_base={"REMOTE_ADDR": "10.9.9.9"})
            self.assertEqual(resp.status_code, 429)
        finally:
            self.mod.GLOBAL_FAIL_LIMIT = old

    def test_limiter_fails_closed_pin_and_login(self):
        original = self.store.rate_limit_reserve

        def boom(key, limit, window):
            raise RuntimeError("limiter down")
        self.store.rate_limit_reserve = boom
        try:
            resp = self.client.post(f"/api/gallery/{self.g['slug']}/unlock",
                                    json={"passcode": "4021"})
            self.assertEqual(resp.status_code, 503)
            resp = self._login("admin@test.local", "admin-pass-123")
            self.assertEqual(resp.status_code, 503)
        finally:
            self.store.rate_limit_reserve = original

    # ------------------------------------------------ JWT secret
    def test_jwt_secret_fails_closed_in_production(self):
        backend = os.path.dirname(os.path.abspath(__file__))
        env = dict(os.environ, AWS_LAMBDA_FUNCTION_NAME="fn",
                   JWT_SECRET="short")
        proc = subprocess.run(
            [sys.executable, "-c", "import config"],
            cwd=backend, env=env, capture_output=True, text=True)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("JWT_SECRET", proc.stderr)
        env["JWT_SECRET"] = "x" * 40
        proc = subprocess.run(
            [sys.executable, "-c", "import config; print('ok')"],
            cwd=backend, env=env, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    # ------------------------------------------------ uploads
    def test_photo_100mb_video_2gb_caps(self):
        resp = self.client.post(
            f"/api/admin/galleries/{self.g['id']}/media/presign",
            json={"files": [
                {"filename": "big.jpg", "size": 101 * 1024 * 1024},
                {"filename": "ok.mp4", "size": 2 * 1024 ** 3},
                {"filename": "huge.mp4", "size": 2 * 1024 ** 3 + 1},
            ]}, headers=self.h)
        data = resp.get_json()
        self.assertEqual([u["filename"] for u in data["uploads"]], ["ok.mp4"])
        self.assertEqual(len(data["errors"]), 2)

    def test_magic_validation_complete_quarantines_polyglot(self):
        resp = self.client.post(
            f"/api/admin/galleries/{self.g['id']}/media/presign",
            json={"files": [{"filename": "evil.jpg", "size": 20}]},
            headers=self.h)
        up = resp.get_json()["uploads"][0]
        self.s3.objects[up["key"]] = (b"<html>not a jpeg</html>",
                                      "image/jpeg")
        resp = self.client.post(
            f"/api/admin/galleries/{self.g['id']}/media/complete",
            json={"media_ids": [up["media_id"]]}, headers=self.h)
        self.assertEqual(resp.status_code, 400)
        self.assertIn("does not match", resp.get_json()["errors"][0])
        self.assertNotIn(up["key"], self.s3.objects)  # quarantined
        # Remove-failed behaviour (26 Dec 2026): a permanently
        # rejected upload's row is deleted outright — filename
        # survives only in the gallery re-upload notice, never as
        # a failed tile in the album.
        self.assertIsNone(self.store.get_media(up["media_id"]))
        gallery = self.store.get_gallery(self.g["id"])
        self.assertIn("evil.jpg", gallery.reupload_json)
        self.assertTrue(gallery_s3.magic_matches(
            make_photo_bytes(), "a.jpg"))
        self.assertFalse(gallery_s3.magic_matches(b"<html>", "a.jpg"))
        self.assertTrue(gallery_s3.magic_matches(
            b"\x00\x00\x00\x18ftypmp42", "a.mp4"))

    def test_pixel_cap_before_decode(self):
        old = gallery_s3.MAX_IMAGE_PIXELS
        gallery_s3.MAX_IMAGE_PIXELS = 1000
        try:
            with self.assertRaises(gallery_s3.GalleryStorageError):
                gallery_s3.make_photo_derivatives(
                    make_photo_bytes(), "white")  # 800x600
        finally:
            gallery_s3.MAX_IMAGE_PIXELS = old

    def test_quota_and_presign_throttle(self):
        old_q, old_p = self.mod.MAX_MEDIA_PER_GALLERY, self.mod.PRESIGN_FILE_LIMIT
        self.mod.MAX_MEDIA_PER_GALLERY = 1
        try:
            resp = self.client.post(
                f"/api/admin/galleries/{self.g['id']}/media/presign",
                json={"files": [{"filename": "a.jpg", "size": 10},
                                {"filename": "b.jpg", "size": 10}]},
                headers=self.h)
            self.assertEqual(resp.status_code, 413)
        finally:
            self.mod.MAX_MEDIA_PER_GALLERY = old_q
        self.store._rate_limits.clear()
        self.mod.PRESIGN_FILE_LIMIT = 1
        try:
            body = {"files": [{"filename": "a.jpg", "size": 10}]}
            first = self.client.post(
                f"/api/admin/galleries/{self.g['id']}/media/presign",
                json=body, headers=self.h)
            second = self.client.post(
                f"/api/admin/galleries/{self.g['id']}/media/presign",
                json=body, headers=self.h)
            self.assertEqual(first.status_code, 201)
            self.assertEqual(second.status_code, 429)
        finally:
            self.mod.PRESIGN_FILE_LIMIT = old_p

    def test_legacy_multipart_gate(self):
        os.environ["LEGACY_MULTIPART_UPLOADS"] = "0"
        resp = self.client.post(
            f"/api/admin/galleries/{self.g['id']}/media",
            data={"files": (io.BytesIO(make_photo_bytes()), "p.jpg")},
            headers=self.h, content_type="multipart/form-data")
        self.assertEqual(resp.status_code, 403)

    # ------------------------------------------------ guest tokens
    def test_guest_token_revoked_on_pin_change_short_ttl(self):
        import jwt as pyjwt
        resp = self.client.post(f"/api/gallery/{self.g['slug']}/unlock",
                                json={"passcode": "4021"})
        token = resp.get_json()["token"]
        self.assertEqual(resp.get_json()["expires_in_hours"], 6)
        claims = pyjwt.decode(token, "test-jwt-secret",
                              algorithms=["HS256"])
        self.assertEqual(claims["exp"] - claims["iat"], 6 * 3600)
        gh = {"Authorization": f"Bearer {token}"}
        self.assertEqual(self.client.get(
            f"/api/gallery/{self.g['slug']}/media", headers=gh).status_code,
            200)
        self.client.put(f"/api/admin/galleries/{self.g['id']}/passcode",
                        json={"passcode": "5555"}, headers=self.h)
        self.assertEqual(self.client.get(
            f"/api/gallery/{self.g['slug']}/media", headers=gh).status_code,
            401)

    def test_event_token_revoked_on_pin_change(self):
        eh = self._events_h()
        ev = self.client.post("/api/admin/events",
                              json={"name": "Party", "pin": "4321"},
                              headers=eh).get_json()["event"]
        self.assertEqual(ev["pin_display"], "4321")
        stored = self.store.get_event(ev["id"])
        self.assertTrue(stored.pin_display.startswith("enc:v1:"))
        token = self.client.post(
            f"/api/events/{ev['slug']}/unlock",
            json={"pin": "4321"}).get_json()["token"]
        self.client.patch(f"/api/admin/events/{ev['id']}",
                          json={"pin": "9876"}, headers=eh)
        import events_service
        original = events_service.search_event_faces
        events_service.search_event_faces = lambda event, selfie: []
        try:
            resp = self.client.post(
                f"/api/events/{ev['slug']}/search",
                data={"selfie": (io.BytesIO(make_photo_bytes()), "s.jpg")},
                headers={"Authorization": f"Bearer {token}"},
                content_type="multipart/form-data")
            self.assertEqual(resp.status_code, 401)
        finally:
            events_service.search_event_faces = original

    # ------------------------------------------------ offline share
    def test_offline_share_branded_no_leak(self):
        self.client.patch(f"/api/admin/galleries/{self.g['id']}/settings",
                          json={"is_online": False}, headers=self.h)
        public = self.client.get(
            f"/api/gallery/{self.g['slug']}").get_json()["gallery"]
        self.assertEqual(public["name"], "Private Gallery")
        self.assertEqual(public["media_count"], 0)
        self.assertIsNone(public["cover_url"])
        share = self.client.get(
            f"/api/gallery/{self.g['slug']}/share",
            headers={"User-Agent": "WhatsApp/2.0"})
        html = share.get_data(as_text=True)
        self.assertNotIn("Asha", html)
        self.assertIn("offline", html)
        img = self.client.get(f"/api/gallery/{self.g['slug']}/share.jpg")
        self.assertEqual(img.status_code, 200)
        self.assertIn("public", img.headers["Cache-Control"])

    def test_expired_event_share_branded(self):
        eh = self._events_h()
        ev = self.client.post("/api/admin/events",
                              json={"name": "Secret Party"},
                              headers=eh).get_json()["event"]
        stored = self.store.get_event(ev["id"])
        stored.expires_at = "2020-01-01T00:00:00"
        self.store.put_event(stored)
        share = self.client.get(f"/api/events/{ev['slug']}/share",
                                headers={"User-Agent": "WhatsApp/2.0"})
        self.assertNotIn("Secret Party", share.get_data(as_text=True))

    # ------------------------------------------------ auth lifecycle
    def test_password_change_and_logout_all_revoke(self):
        resp = self.client.post("/api/auth/change-password", json={
            "current_password": "admin-pass-123",
            "new_password": "new-admin-pass-456"}, headers=self.h)
        self.assertEqual(resp.status_code, 200, resp.get_json())
        # Old token revoked, fresh token works, new password logs in.
        self.assertEqual(self.client.get(
            "/api/auth/me", headers=self.h).status_code, 401)
        new_h = {"Authorization": f"Bearer {resp.get_json()['token']}"}
        self.assertEqual(self.client.get(
            "/api/auth/me", headers=new_h).status_code, 200)
        self.assertEqual(self._login(
            "admin@test.local", "new-admin-pass-456").status_code, 200)
        self.assertEqual(self.client.post(
            "/api/auth/logout-all", headers=new_h).status_code, 200)
        self.assertEqual(self.client.get(
            "/api/auth/me", headers=new_h).status_code, 401)

    def test_events_user_management_disable_reset(self):
        eh = self._events_h()
        created = self.client.post("/api/admin/events/users", json={
            "name": "Ev", "email": "ev@test.local", "role": "admin",
            "password": "event-user-pass-1"}, headers=eh)
        self.assertEqual(created.status_code, 201, created.get_json())
        uid = created.get_json()["user"]["id"]
        self.assertEqual(self._login(
            "ev@test.local", "event-user-pass-1", "events").status_code, 200)
        # Moments admin cannot manage Events accounts.
        self.assertEqual(self.client.get(
            "/api/admin/events/users", headers=self.h).status_code, 403)
        # Disable: generic login error, token revoked.
        token = self._login(
            "ev@test.local", "event-user-pass-1",
            "events").get_json()["token"]
        resp = self.client.patch(f"/api/admin/events/users/{uid}",
                                 json={"is_active": False}, headers=eh)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self.client.get(
            "/api/auth/me",
            headers={"Authorization": f"Bearer {token}"}).status_code, 401)
        login = self._login("ev@test.local", "event-user-pass-1", "events")
        self.assertEqual(login.status_code, 401)
        self.assertIn("Invalid", login.get_json()["error"])
        # Owner reset + re-enable.
        self.client.patch(f"/api/admin/events/users/{uid}", json={
            "is_active": True, "password": "reset-pass-12345"}, headers=eh)
        self.assertEqual(self._login(
            "ev@test.local", "reset-pass-12345", "events").status_code, 200)
        # Non-owner admin cannot list PII.
        self._make_admin("other@test.local")
        oh = {"Authorization": f"Bearer {self._login('other@test.local').get_json()['token']}"}
        self.assertEqual(self.client.get(
            "/api/admin/users", headers=oh).status_code, 403)

    def test_seed_marker_prevents_resurrection(self):
        admin = self.store.get_user_by_email("admin@test.local", "moments")
        self.store._data["users"].pop(admin.id)
        self.mod._admin_ensured = False
        self.mod.ensure_admin()
        self.assertIsNone(
            self.store.get_user_by_email("admin@test.local", "moments"))

    def test_login_unknown_and_wrong_same_generic(self):
        unknown = self._login("nobody@test.local", "whatever-123")
        wrong = self._login("admin@test.local", "wrong-password")
        self.assertEqual(unknown.status_code, wrong.status_code)
        self.assertEqual(unknown.get_json(), wrong.get_json())

    # ------------------------------------------------ misc hardening
    def test_type_validation_and_cta_https(self):
        resp = self.client.post("/api/admin/galleries",
                                json=["not", "a", "dict"], headers=self.h)
        self.assertEqual(resp.status_code, 400)
        resp = self.client.post("/api/auth/login",
                                json={"email": 123, "password": ["x"]})
        self.assertEqual(resp.status_code, 401)
        resp = self.client.patch(
            f"/api/admin/galleries/{self.g['id']}/settings",
            json={"is_online": "yes"}, headers=self.h)
        self.assertEqual(resp.status_code, 400)
        resp = self.client.patch(
            f"/api/admin/galleries/{self.g['id']}/settings",
            json={"cta_url": "http://example.com"}, headers=self.h)
        self.assertEqual(resp.status_code, 400)
        resp = self.client.patch(
            f"/api/admin/galleries/{self.g['id']}/settings",
            json={"cta_url": 'https://example.com/"onclick="x'},
            headers=self.h)
        self.assertEqual(resp.status_code, 400)
        resp = self.client.patch(
            f"/api/admin/galleries/{self.g['id']}/settings",
            json={"cta_url": "https://example.com/book"}, headers=self.h)
        self.assertEqual(resp.status_code, 200)
        resp = self.client.post(
            f"/api/admin/galleries/{self.g['id']}/media/bulk",
            json={"action": "delete", "media_ids": "abc"}, headers=self.h)
        self.assertEqual(resp.status_code, 400)

    def test_security_and_no_store_headers(self):
        resp = self.client.get("/api/health")
        self.assertEqual(resp.headers["Cache-Control"], "no-store")
        self.assertEqual(resp.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(resp.headers["X-Frame-Options"], "DENY")
        self.assertIn("default-src 'none'",
                      resp.headers["Content-Security-Policy"])
        self.assertTrue(resp.headers["X-Request-Id"])
        resp = self.client.get("/api/does-not-exist")
        self.assertEqual(resp.status_code, 404)
        body = resp.get_json()
        self.assertEqual(body["error"], "Not found.")
        self.assertEqual(body["code"], "not_found")
        self.assertEqual(body["request_id"], resp.headers["X-Request-Id"])

    def test_host_allowlist_for_share_urls(self):
        resp = self.client.get(
            f"/api/gallery/{self.g['slug']}/share",
            headers={"User-Agent": "WhatsApp/2.0",
                     "Host": "evil.example.com"})
        self.assertNotIn("evil.example.com",
                         resp.get_data(as_text=True))

    def test_visitor_rate_limit(self):
        gallery = self.store.get_gallery(self.g["id"])
        gallery.visitor_form_enabled = True
        self.store.put_gallery(gallery)
        token = self.client.post(
            f"/api/gallery/{self.g['slug']}/unlock",
            json={"passcode": "4021"}).get_json()["token"]
        gh = {"Authorization": f"Bearer {token}"}
        for i in range(10):
            resp = self.client.post(
                f"/api/gallery/{self.g['slug']}/visitor",
                json={"name": f"Guest {i}"}, headers=gh)
            self.assertEqual(resp.status_code, 201)
        resp = self.client.post(
            f"/api/gallery/{self.g['slug']}/visitor",
            json={"name": "Guest 11"}, headers=gh)
        self.assertEqual(resp.status_code, 429)

    def test_atomic_counter_no_whole_record_put(self):
        gallery = self.store.get_gallery(self.g["id"])
        original_put = self.store.put_gallery

        def boom(record):
            raise AssertionError("whole-record put on counter bump")
        self.store.put_gallery = boom
        try:
            self.mod._bump_gallery_counter(gallery, "views")
        finally:
            self.store.put_gallery = original_put
        self.assertEqual(gallery.views, 1)
        self.assertEqual(
            self.store.increment_counter("galleries", gallery.id, "views"),
            2)

    def test_search_no_face_refunds_cap(self):
        eh = self._events_h()
        ev = self.client.post("/api/admin/events",
                              json={"name": "Party", "pin_enabled": False},
                              headers=eh).get_json()["event"]
        import events_service
        original = events_service.search_event_faces

        def no_face(event, selfie):
            raise events_service.SelfieError("no clear face")
        events_service.search_event_faces = no_face
        try:
            resp = self.client.post(
                f"/api/events/{ev['slug']}/search",
                data={"selfie": (io.BytesIO(make_photo_bytes()), "s.jpg")},
                content_type="multipart/form-data")
            self.assertEqual(resp.status_code, 400)
        finally:
            events_service.search_event_faces = original
        self.assertEqual(self.store.get_event(ev["id"]).search_count, 0)

    def test_face_threshold_clamped(self):
        import events_service
        old = os.environ.get("EVENTS_FACE_THRESHOLD")
        os.environ["EVENTS_FACE_THRESHOLD"] = "10"
        try:
            self.assertEqual(events_service.face_threshold(), 80.0)
        finally:
            if old is None:
                os.environ.pop("EVENTS_FACE_THRESHOLD", None)
            else:
                os.environ["EVENTS_FACE_THRESHOLD"] = old


class DynamoHardeningMotoTest(unittest.TestCase):
    def test_dynamo_atomic_counter_and_encrypted_pin(self):
        try:
            import boto3
            from moto import mock_aws
        except ImportError:
            self.skipTest("moto not installed")
        with mock_aws():
            client = boto3.client("dynamodb", region_name="ap-southeast-2")
            for name in ("moments-galleries", "snapfind-events",
                         "moments-rate-limits"):
                client.create_table(
                    TableName=name,
                    KeySchema=[{"AttributeName": "id", "KeyType": "HASH"}],
                    AttributeDefinitions=[
                        {"AttributeName": "id", "AttributeType": "S"}],
                    BillingMode="PAY_PER_REQUEST")
            from store import CoupleGallery, DynamoStore
            store = DynamoStore()
            g = CoupleGallery(name="A B", slug="a-b", admin_id="u1")
            g.set_passcode("4321")
            store.put_gallery(g)
            raw = client.get_item(
                TableName="moments-galleries",
                Key={"id": {"S": g.id}})["Item"]
            self.assertTrue(raw["pin_display"]["S"].startswith("enc:v1:"))
            self.assertNotIn("4321", raw["pin_display"]["S"])
            self.assertEqual(
                store.increment_counter("galleries", g.id, "views"), 1)
            self.assertEqual(
                store.increment_counter("galleries", g.id, "views"), 2)
            self.assertEqual(store.get_gallery(g.id).views, 2)
            self.assertEqual(store.rate_limit_hit("k", 900), 1)
            self.assertEqual(store.rate_limit_decrement("k"), 0)


if __name__ == "__main__":
    unittest.main()
