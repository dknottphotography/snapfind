"""Security-fix tests (21 Dec 2026): rate limiting/lockout, closed
signup, pre-PIN cover leak, owner-only promotion, token version,
presign content-length/type allowlist, presigned expiry, CORS/health.

Memory store + fake S3, no AWS. Run:
    python -m unittest test_security -v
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

import gallery_s3  # noqa: E402
from store import MemoryStore, User, set_store_for_tests  # noqa: E402


class FakeS3:
    def __init__(self):
        self.objects = {}
        self.presign_calls = []

    def put_object(self, Bucket, Key, Body, ContentType=None, Tagging=None, CacheControl=None):
        data = Body.read() if hasattr(Body, "read") else Body
        self.objects[Key] = (data, ContentType)
        return {}

    def get_object(self, Bucket, Key):
        return {"Body": io.BytesIO(self.objects[Key][0])}

    def head_object(self, Bucket, Key):
        if Key not in self.objects:
            raise Exception("404 Not Found")
        return {"ContentLength": len(self.objects[Key][0])}

    def delete_object(self, Bucket, Key):
        self.objects.pop(Key, None)
        return {}

    def delete_objects(self, Bucket, Delete):
        for o in Delete["Objects"]:
            self.objects.pop(o["Key"], None)
        return {}

    def get_paginator(self, name):
        outer = self

        class P:
            def paginate(self, Bucket, Prefix):
                versions = [{"Key": k, "VersionId": "v1"}
                            for k in outer.objects if k.startswith(Prefix)]
                yield {"Versions": versions, "DeleteMarkers": []}
        return P()

    def generate_presigned_url(self, op, Params, ExpiresIn):
        self.presign_calls.append((op, dict(Params), ExpiresIn))
        return (f"https://{Params['Bucket']}.s3.ap-southeast-2."
                f"amazonaws.com/{Params['Key']}?expires={ExpiresIn}")

    def upload_fileobj(self, fh, bucket, key, ExtraArgs=None):
        self.objects[key] = (fh.read(), (ExtraArgs or {}).get("ContentType"))

    def download_file(self, bucket, key, path):
        with open(path, "wb") as fh:
            fh.write(self.objects[key][0])

    def put_object_tagging(self, Bucket, Key, Tagging):
        return {}


def make_photo_bytes():
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (800, 600), (30, 30, 40)).save(buf, format="JPEG")
    return buf.getvalue()


class SecurityTest(unittest.TestCase):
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
        os.environ.pop("DERIVATIVES_SYNC", None)
        os.environ.pop("EVENTS_PROCESS_SYNC", None)
        self.client = self.app.test_client()
        resp = self.client.post("/api/auth/login", json={
            "email": "admin@test.local", "password": "admin-pass-123"})
        self.assertEqual(resp.status_code, 200, resp.get_json())
        self.token = resp.get_json()["token"]
        self.h = {"Authorization": f"Bearer {self.token}"}

    def tearDown(self):
        gallery_s3.set_client_for_tests(None)

    def _gallery_with_pin(self):
        resp = self.client.post("/api/admin/galleries",
                                json={"name": "Asha Vikram"}, headers=self.h)
        g = resp.get_json()["gallery"]
        self.client.put(f"/api/admin/galleries/{g['id']}/passcode",
                        json={"passcode": "1234"}, headers=self.h)
        return g

    def _make_user(self, email, role="guest", product="moments",
                   password="user-pass-123"):
        user = User(name="U", email=email, role=role, product=product)
        user.set_password(password)
        self.store.put_user(user)
        return user

    def _login(self, email, password="user-pass-123", product="moments"):
        return self.client.post("/api/auth/login", json={
            "email": email, "password": password, "product": product})

    # H1 ----------------------------------------------------------------
    def test_gallery_pin_lockout_after_5_fails(self):
        g = self._gallery_with_pin()
        for _ in range(4):
            resp = self.client.post(f"/api/gallery/{g['slug']}/unlock",
                                    json={"passcode": "0000"})
            self.assertEqual(resp.status_code, 401)
        # 5th wrong PIN starts the lockout timer immediately.
        resp = self.client.post(f"/api/gallery/{g['slug']}/unlock",
                                json={"passcode": "0000"})
        self.assertEqual(resp.status_code, 429)
        self.assertIn("15 minutes", resp.get_json()["error"])
        self.assertGreater(resp.get_json()["retry_after"], 0)
        # Even the correct PIN is locked out now.
        resp = self.client.post(f"/api/gallery/{g['slug']}/unlock",
                                json={"passcode": "1234"})
        self.assertEqual(resp.status_code, 429)
        self.assertIn("Retry-After", resp.headers)
        self.assertGreater(resp.get_json()["retry_after"], 0)
        stored = self.store.get_gallery_by_slug(g["slug"])
        self.assertEqual(stored.incorrect_pin_attempts, 5)

    def test_gallery_status_reports_lockout_for_refresh(self):
        # Refresh loophole: the public status endpoint must report
        # the lock so the page re-renders the countdown disabled.
        g = self._gallery_with_pin()
        resp = self.client.get(f"/api/gallery/{g['slug']}")
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.get_json()["locked"])
        self.assertEqual(resp.get_json()["retry_after"], 0)
        for _ in range(5):
            self.client.post(f"/api/gallery/{g['slug']}/unlock",
                             json={"passcode": "0000"})
        resp = self.client.get(f"/api/gallery/{g['slug']}")
        body = resp.get_json()
        self.assertTrue(body["locked"])
        self.assertGreater(body["retry_after"], 0)
        self.assertLessEqual(body["retry_after"], 15 * 60)
        self.assertTrue(body["gallery"]["locked"])
        self.assertGreater(body["retry_until"], 0)
        # And an unlock attempt after "refresh" is still refused,
        # even with the correct PIN.
        resp = self.client.post(f"/api/gallery/{g['slug']}/unlock",
                                json={"passcode": "1234"})
        self.assertEqual(resp.status_code, 429)
        self.assertTrue(resp.get_json()["locked"])

    def test_gallery_pin_success_clears_failures(self):
        g = self._gallery_with_pin()
        for _ in range(4):
            self.client.post(f"/api/gallery/{g['slug']}/unlock",
                             json={"passcode": "0000"})
        resp = self.client.post(f"/api/gallery/{g['slug']}/unlock",
                                json={"passcode": "1234"})
        self.assertEqual(resp.status_code, 200)
        for _ in range(4):  # counter was cleared: no lockout yet
            resp = self.client.post(f"/api/gallery/{g['slug']}/unlock",
                                    json={"passcode": "0000"})
            self.assertEqual(resp.status_code, 401)
        resp = self.client.post(f"/api/gallery/{g['slug']}/unlock",
                                json={"passcode": "1234"})
        self.assertEqual(resp.status_code, 200)

    def test_login_lockout_after_5_fails(self):
        self._make_user("victim@test.local")
        for _ in range(4):
            resp = self._login("victim@test.local", password="wrong-pass")
            self.assertEqual(resp.status_code, 401)
        resp = self._login("victim@test.local", password="wrong-password")
        self.assertEqual(resp.status_code, 429)
        resp = self._login("victim@test.local")  # correct, but locked
        self.assertEqual(resp.status_code, 429)

    def test_event_pin_lockout(self):
        resp = self.client.post("/api/auth/login", json={
            "email": "admin@test.local", "password": "admin-pass-123",
            "product": "events"})
        eh = {"Authorization": f"Bearer {resp.get_json()['token']}"}
        resp = self.client.post("/api/admin/events", json={
            "name": "Reception", "pin": "4321"}, headers=eh)
        self.assertEqual(resp.status_code, 201, resp.get_json())
        slug = resp.get_json()["event"]["slug"]
        for _ in range(4):
            resp = self.client.post(f"/api/events/{slug}/unlock",
                                    json={"pin": "0000"})
            self.assertEqual(resp.status_code, 401)
        resp = self.client.post(f"/api/events/{slug}/unlock",
                                json={"pin": "0000"})
        self.assertEqual(resp.status_code, 429)
        self.assertIn("minutes", resp.get_json()["error"])
        resp = self.client.post(f"/api/events/{slug}/unlock",
                                json={"pin": "4321"})
        self.assertEqual(resp.status_code, 429)
        # Refresh: public event status reports the lock + countdown.
        resp = self.client.get(f"/api/events/{slug}")
        body = resp.get_json()
        self.assertTrue(body["locked"])
        self.assertGreater(body["retry_after"], 0)
        self.assertTrue(body["event"]["locked"])
        # 5 wrong PINs counted in admin payload; locked try not counted.
        events = self.client.get("/api/admin/events", headers=eh).get_json()
        self.assertEqual(events["events"][0]["incorrect_pin_attempts"], 5)
        self.assertEqual(
            events["events"][0]["stats"]["incorrect_pin_attempts"], 5)

    def test_memory_limiter_window(self):
        store = MemoryStore()
        self.assertEqual(store.rate_limit_retry_after("k", 2), 0)
        self.assertEqual(store.rate_limit_hit("k", 60), 1)
        self.assertEqual(store.rate_limit_hit("k", 60), 2)
        self.assertGreater(store.rate_limit_retry_after("k", 2), 0)
        store.rate_limit_clear("k")
        self.assertEqual(store.rate_limit_retry_after("k", 2), 0)

    # H2 ----------------------------------------------------------------
    def test_selfie_search_per_ip_limit(self):
        import events_service
        resp = self.client.post("/api/auth/login", json={
            "email": "admin@test.local", "password": "admin-pass-123",
            "product": "events"})
        eh = {"Authorization": f"Bearer {resp.get_json()['token']}"}
        resp = self.client.post("/api/admin/events",
                                json={"name": "Reception",
                                      "pin_enabled": False}, headers=eh)
        slug = resp.get_json()["event"]["slug"]
        original = events_service.search_event_faces
        events_service.search_event_faces = lambda event, selfie: []
        try:
            for i in range(10):
                resp = self.client.post(
                    f"/api/events/{slug}/search",
                    data={"selfie": (io.BytesIO(make_photo_bytes()),
                                     "selfie.jpg")},
                    content_type="multipart/form-data")
                self.assertEqual(resp.status_code, 200, (i, resp.get_json()))
            resp = self.client.post(
                f"/api/events/{slug}/search",
                data={"selfie": (io.BytesIO(make_photo_bytes()),
                                 "selfie.jpg")},
                content_type="multipart/form-data")
            self.assertEqual(resp.status_code, 429)
        finally:
            events_service.search_event_faces = original

    # H3 ----------------------------------------------------------------
    def test_signup_closed_both_products_login_unaffected(self):
        for product in ("moments", "events"):
            resp = self.client.post("/api/auth/signup", json={
                "name": "New", "email": "new@test.local",
                "phone": "+919999999999", "password": "long-enough-1",
                "product": product})
            self.assertEqual(resp.status_code, 403)
            self.assertIn("invite-only", resp.get_json()["error"])
        self.assertIsNone(self.store.get_user_by_email("new@test.local"))
        # Existing account still logs in.
        self._make_user("old@test.local")
        self.assertEqual(self._login("old@test.local").status_code, 200)

    # M1 ----------------------------------------------------------------
    def test_cover_dp_before_pin_client_request(self):
        g = self._gallery_with_pin()
        data = {"files": (io.BytesIO(make_photo_bytes()), "photo.jpg")}
        resp = self.client.post(f"/api/admin/galleries/{g['id']}/media",
                                data=data, headers=self.h,
                                content_type="multipart/form-data")
        self.assertEqual(resp.status_code, 201, resp.get_json())
        public = self.client.get(f"/api/gallery/{g['slug']}").get_json()
        self.assertTrue(public["gallery"]["cover_url"])
        og = self.client.get(
            f"/api/og/gallery?gallery={g['slug']}").get_data(as_text=True)
        self.assertNotIn("originals/", og)
        self.assertIn("og:image", og)

    # M2/M3 -------------------------------------------------------------
    def test_presign_content_length_and_type_allowlist(self):
        g = self._gallery_with_pin()
        resp = self.client.post(
            f"/api/admin/galleries/{g['id']}/media/presign",
            json={"files": [
                # Client lies about type: server must override.
                {"filename": "a.jpg", "content_type": "text/html",
                 "size": 12345},
                {"filename": "b.html", "content_type": "image/jpeg",
                 "size": 10},
                {"filename": "c.mp4", "content_type": "text/html",
                 "size": 999},
            ]}, headers=self.h)
        self.assertEqual(resp.status_code, 201, resp.get_json())
        uploads = resp.get_json()["uploads"]
        self.assertEqual(len(uploads), 2)
        self.assertEqual(uploads[0]["headers"]["Content-Type"], "image/jpeg")
        self.assertEqual(uploads[1]["headers"]["Content-Type"], "video/mp4")
        put_params = [p for op, p, _ in self.s3.presign_calls
                      if op == "put_object"]
        self.assertEqual([p["ContentLength"] for p in put_params],
                         [12345, 999])
        self.assertEqual([p["ContentType"] for p in put_params],
                         ["image/jpeg", "video/mp4"])

    def test_presigned_expiry_guest_1h_clean_15min(self):
        g = self._gallery_with_pin()
        data = {"files": (io.BytesIO(make_photo_bytes()), "photo.jpg")}
        resp = self.client.post(f"/api/admin/galleries/{g['id']}/media",
                                data=data, headers=self.h,
                                content_type="multipart/form-data")
        m = resp.get_json()["media"][0]
        self.assertIn("expires=900", m["clean_url"])     # 15 min
        self.assertIn("expires=3600", m["url"])          # 1 h
        self.assertIn("expires=3600", m["display_url"])
        tok = self.client.post(f"/api/gallery/{g['slug']}/unlock",
                               json={"passcode": "1234"}).get_json()["token"]
        resp = self.client.get(f"/api/gallery/{g['slug']}/media",
                               headers={"Authorization": f"Bearer {tok}"})
        guest_m = resp.get_json()["media"][0]
        self.assertIn("expires=3600", guest_m["url"])
        self.assertNotIn("clean_url", guest_m)

    # M4/M6 -------------------------------------------------------------
    def test_token_24h_and_version_revocation(self):
        import jwt as pyjwt
        claims = pyjwt.decode(self.token, "test-jwt-secret",
                              algorithms=["HS256"])
        self.assertEqual(claims["exp"] - claims["iat"], 24 * 3600)
        self.assertEqual(claims["tv"], 0)
        # Legacy token (no tv) accepted while version is 0…
        admin = self.store.get_user_by_email("admin@test.local")
        now = datetime.now(timezone.utc)
        legacy = pyjwt.encode(
            {"sub": admin.id, "role": "admin", "iat": now,
             "exp": now + timedelta(hours=1)},
            "test-jwt-secret", algorithm="HS256")
        resp = self.client.get(
            "/api/auth/me", headers={"Authorization": f"Bearer {legacy}"})
        self.assertEqual(resp.status_code, 200)
        # …but a version bump (password/role/active change) revokes it
        # and every previously issued token.
        admin.token_version += 1
        self.store.put_user(admin)
        for tok in (legacy, self.token):
            resp = self.client.get(
                "/api/auth/me",
                headers={"Authorization": f"Bearer {tok}"})
            self.assertEqual(resp.status_code, 401)
        # Fresh login carries the new version and works.
        resp = self.client.post("/api/auth/login", json={
            "email": "admin@test.local", "password": "admin-pass-123"})
        self.assertEqual(resp.status_code, 200)
        claims = pyjwt.decode(resp.get_json()["token"], "test-jwt-secret",
                              algorithms=["HS256"])
        self.assertEqual(claims["tv"], 1)

    def test_owner_only_promotion_and_revocation_on_change(self):
        # A non-owner admin cannot promote a guest.
        other_admin = self._make_user("other@test.local", role="admin")
        guest = self._make_user("guest@test.local")
        resp = self._login("other@test.local")
        oh = {"Authorization": f"Bearer {resp.get_json()['token']}"}
        resp = self.client.patch(f"/api/admin/users/{guest.id}",
                                 json={"role": "admin"}, headers=oh)
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(self.store.get_user(guest.id).role, "guest")
        # Owner can promote; the guest's old token is revoked.
        guest_token = self._login("guest@test.local").get_json()["token"]
        resp = self.client.patch(f"/api/admin/users/{guest.id}",
                                 json={"role": "admin"}, headers=self.h)
        self.assertEqual(resp.status_code, 200, resp.get_json())
        self.assertEqual(resp.get_json()["user"]["role"], "admin")
        resp = self.client.get(
            "/api/auth/me",
            headers={"Authorization": f"Bearer {guest_token}"})
        self.assertEqual(resp.status_code, 401)
        # Disable also revokes.
        guest_token = self._login("guest@test.local").get_json()["token"]
        resp = self.client.patch(f"/api/admin/users/{guest.id}",
                                 json={"is_active": False}, headers=self.h)
        self.assertEqual(resp.status_code, 200)
        resp = self.client.get(
            "/api/auth/me",
            headers={"Authorization": f"Bearer {guest_token}"})
        self.assertEqual(resp.status_code, 401)

    # L1/L2 -------------------------------------------------------------
    def test_health_status_only_and_cors_restricted(self):
        self.assertEqual(self.client.get("/api/health").get_json(),
                         {"status": "ok", "gallery_storage": "s3", "database": "dynamodb"})
        resp = self.client.get(
            "/api/health", headers={"Origin": "https://evil.example.com"})
        self.assertNotEqual(
            resp.headers.get("Access-Control-Allow-Origin"),
            "https://evil.example.com")
        resp = self.client.get("/api/health", headers={
            "Origin": "https://dknott.dknottphotography.in"})
        self.assertEqual(resp.headers.get("Access-Control-Allow-Origin"),
                         "https://dknott.dknottphotography.in")


if __name__ == "__main__":
    unittest.main()


class DynamoRateLimitMotoTest(unittest.TestCase):
    def test_dynamo_limiter_hit_lock_clear(self):
        try:
            import boto3
            from moto import mock_aws
        except ImportError:
            self.skipTest("moto not installed")
        with mock_aws():
            client = boto3.client("dynamodb", region_name="ap-southeast-2")
            client.create_table(
                TableName="moments-rate-limits",
                KeySchema=[{"AttributeName": "id", "KeyType": "HASH"}],
                AttributeDefinitions=[{"AttributeName": "id",
                                       "AttributeType": "S"}],
                BillingMode="PAY_PER_REQUEST")
            from store import DynamoStore
            store = DynamoStore()
            self.assertEqual(store.rate_limit_retry_after("k", 2), 0)
            self.assertEqual(store.rate_limit_hit("k", 900), 1)
            self.assertEqual(store.rate_limit_hit("k", 900), 2)
            self.assertGreater(store.rate_limit_retry_after("k", 2), 0)
            store.rate_limit_clear("k")
            self.assertEqual(store.rate_limit_retry_after("k", 2), 0)
            self.assertEqual(store.rate_limit_hit("k", 900), 1)
