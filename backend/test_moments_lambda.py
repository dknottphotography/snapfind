"""Moments Lambda backend tests — local only, no AWS.

Memory store + fake S3 client for API flow; moto for the real
DynamoDB store implementation. Run:
    python -m unittest test_moments_lambda -v
"""
import io
import os
import sys
import unittest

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
from store import MemoryStore, set_store_for_tests, DynamoStore  # noqa: E402


class FakeS3:
    def __init__(self):
        self.objects = {}  # key -> (bytes, content_type)
        self.tags = {}

    def put_object(self, Bucket, Key, Body, ContentType=None, Tagging=None, CacheControl=None):
        data = Body.read() if hasattr(Body, "read") else Body
        self.objects[Key] = (data, ContentType)
        if Tagging:
            self.tags[Key] = Tagging
        return {}

    def get_object(self, Bucket, Key):
        data, _ = self.objects[Key]
        return {"Body": io.BytesIO(data)}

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
        method = "PUT" if op == "put_object" else "GET"
        extra = ""
        if "ResponseContentDisposition" in Params:
            extra = "&disposition=attachment"
        return (f"https://{Params['Bucket']}.s3.ap-southeast-2.amazonaws.com/"
                f"{Params['Key']}?method={method}&expires={ExpiresIn}{extra}")

    def upload_fileobj(self, fh, bucket, key, ExtraArgs=None):
        self.objects[key] = (fh.read(), (ExtraArgs or {}).get("ContentType"))

    def download_file(self, bucket, key, path):
        with open(path, "wb") as fh:
            fh.write(self.objects[key][0])

    def put_object_tagging(self, Bucket, Key, Tagging):
        self.tags[Key] = Tagging
        return {}

    # --- multipart (server-side ZIP exports) ---
    def create_multipart_upload(self, Bucket, Key, ContentType=None,
                                ContentDisposition=None, Tagging=None):
        self._multipart = getattr(self, "_multipart", {})
        upload_id = f"upload-{len(self._multipart) + 1}"
        self._multipart[upload_id] = {"key": Key, "parts": {},
                                      "content_type": ContentType}
        if Tagging:
            self.tags[Key] = Tagging
        return {"UploadId": upload_id}

    def upload_part(self, Bucket, Key, UploadId, PartNumber, Body):
        data = Body.read() if hasattr(Body, "read") else Body
        self._multipart[UploadId]["parts"][PartNumber] = data
        return {"ETag": f"etag-{PartNumber}"}

    def complete_multipart_upload(self, Bucket, Key, UploadId,
                                  MultipartUpload):
        upload = self._multipart.pop(UploadId)
        data = b"".join(upload["parts"][p["PartNumber"]]
                        for p in MultipartUpload["Parts"])
        self.objects[Key] = (data, upload["content_type"])
        return {}

    def abort_multipart_upload(self, Bucket, Key, UploadId):
        self._multipart.pop(UploadId, None)
        return {}


def make_photo_bytes(w=800, h=600, color=(30, 30, 40)):
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, format="JPEG")
    return buf.getvalue()


class ApiFlowTest(unittest.TestCase):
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
        self.client = self.app.test_client()
        resp = self.client.post("/api/auth/login", json={
            "email": "admin@test.local", "password": "admin-pass-123"})
        self.assertEqual(resp.status_code, 200, resp.get_json())
        self.token = resp.get_json()["token"]
        self.h = {"Authorization": f"Bearer {self.token}"}

    def tearDown(self):
        gallery_s3.set_client_for_tests(None)

    def _gallery(self, name="Reshma Prakash"):
        resp = self.client.post("/api/admin/galleries",
                                json={"name": name}, headers=self.h)
        self.assertEqual(resp.status_code, 201, resp.get_json())
        return resp.get_json()["gallery"]

    def test_health(self):
        # Public health is status-only (no infra details).
        data = self.client.get("/api/health").get_json()
        self.assertEqual(data, {"status": "ok", "gallery_storage": "s3", "database": "dynamodb"})

    def test_gallery_slug_dedupe_and_pin_unlock(self):
        g1 = self._gallery()
        g2 = self._gallery()
        # Unguessable slug: name + 6-char random suffix, unique per gallery.
        self.assertRegex(g1["slug"], r"^reshma-prakash-[a-z0-9]{10}$")
        self.assertRegex(g2["slug"], r"^reshma-prakash-[a-z0-9]{10}$")
        self.assertNotEqual(g1["slug"], g2["slug"])
        self.assertIsInstance(g1["id"], str)
        resp = self.client.put(f"/api/admin/galleries/{g1['id']}/passcode",
                               json={"passcode": "1234"}, headers=self.h)
        self.assertTrue(resp.get_json()["has_passcode"])
        bad = self.client.post(f"/api/gallery/{g1['slug']}/unlock",
                               json={"passcode": "0000"})
        self.assertEqual(bad.status_code, 401)
        ok = self.client.post(f"/api/gallery/{g1['slug']}/unlock",
                              json={"passcode": "1234"})
        self.assertEqual(ok.status_code, 200)
        self.assertIn("token", ok.get_json())

    def test_presign_complete_derivative_flow(self):
        g = self._gallery()
        resp = self.client.post(
            f"/api/admin/galleries/{g['id']}/media/presign",
            json={"folder": "Wedding", "files": [
                {"filename": "IMG 1.jpg", "content_type": "image/jpeg",
                 "size": 12345},
                {"filename": "clip.mp4", "content_type": "video/mp4",
                 "size": 99999},
                {"filename": "notes.txt", "content_type": "text/plain",
                 "size": 10},
            ]}, headers=self.h)
        self.assertEqual(resp.status_code, 201, resp.get_json())
        data = resp.get_json()
        self.assertEqual(len(data["uploads"]), 2)
        self.assertEqual(len(data["errors"]), 1)
        photo_up, video_up = data["uploads"]
        self.assertIn("method=PUT", photo_up["upload_url"])
        self.assertTrue(photo_up["key"].startswith(
            f"originals/galleries/{g['slug']}/wedding/"))
        self.assertIn(photo_up["media_id"], photo_up["key"])

        # Simulate browser-direct PUTs landing in S3.
        self.s3.objects[photo_up["key"]] = (make_photo_bytes(), "image/jpeg")
        self.s3.objects[video_up["key"]] = (b"\x00\x00\x00\x18ftypmp42", "video/mp4")

        # Before complete: public/admin payload hides clean original.
        resp = self.client.post(
            f"/api/admin/galleries/{g['id']}/media/complete",
            json={"media_ids": [photo_up["media_id"], video_up["media_id"]]},
            headers=self.h)
        self.assertEqual(resp.status_code, 201, resp.get_json())
        media = {m["id"]: m for m in resp.get_json()["media"]}
        self.assertEqual(media[photo_up["media_id"]]["status"], "uploaded")
        # Admin-only fallback: original shown while derivatives pending
        # (never blank tile); guests get no photo until ready.
        self.assertIn("originals/", media[photo_up["media_id"]]["display_url"])
        self.assertEqual(media[photo_up["media_id"]]["preview_fallback"],
                         "original")
        # Video playable immediately.
        self.assertIn("originals/", media[video_up["media_id"]]["url"])

        # Derivative Lambda event.
        from lambda_handler import derivative_handler
        event = {"Records": [
            {"s3": {"object": {"key": photo_up["key"]}}},
            {"s3": {"object": {"key": video_up["key"]}}},
        ]}
        out = derivative_handler(event, None)
        self.assertEqual([r["status"] for r in out["results"]],
                         ["ready", "ready"])
        item = self.store.get_media(photo_up["media_id"])
        self.assertEqual(item.status, "ready")
        self.assertIn(item.s3_preview_key, self.s3.objects)
        self.assertIn(item.s3_full_key, self.s3.objects)

        # Payload now presigned preview/full, never original.
        resp = self.client.get(f"/api/admin/galleries/{g['id']}/media",
                               headers=self.h)
        payload = {m["id"]: m for m in resp.get_json()["media"]}
        p = payload[photo_up["media_id"]]
        self.assertIn("-preview-v1.jpg", p["display_url"])
        self.assertIn("-full-v1.jpg", p["url"])
        self.assertNotIn("originals/", p["url"] + p["download_url"])

    def test_derivative_survives_logo_lookup_access_denied(self):
        # Regression 26 Dec 2026: Logo settings made the derivative
        # Lambda read galleries/users before its IAM/env covered
        # them; AccessDenied GetItem failed every preview. A denied
        # logo lookup must fall back to the built-in logo.
        g = self._gallery()
        resp = self.client.post(
            f"/api/admin/galleries/{g['id']}/media/presign",
            json={"files": [{"filename": "a.jpg",
                             "content_type": "image/jpeg", "size": 10}]},
            headers=self.h)
        up = resp.get_json()["uploads"][0]
        self.s3.objects[up["key"]] = (make_photo_bytes(), "image/jpeg")
        def denied(_gid):
            raise Exception("AccessDeniedException: dynamodb:GetItem")
        self.store.get_gallery = denied
        from lambda_handler import derivative_handler
        out = derivative_handler(
            {"Records": [{"s3": {"object": {"key": up["key"]}}}]}, None)
        self.assertEqual(out["results"][0]["status"], "ready")
        self.assertEqual(self.store.get_media(up["media_id"]).status, "ready")

    def test_complete_missing_object_errors(self):
        g = self._gallery()
        resp = self.client.post(
            f"/api/admin/galleries/{g['id']}/media/presign",
            json={"files": [{"filename": "a.jpg",
                             "content_type": "image/jpeg", "size": 10}]},
            headers=self.h)
        mid = resp.get_json()["uploads"][0]["media_id"]
        resp = self.client.post(
            f"/api/admin/galleries/{g['id']}/media/complete",
            json={"media_ids": [mid]}, headers=self.h)
        self.assertEqual(resp.status_code, 400)
        self.assertIn("still arriving", resp.get_json()["errors"][0])

    def test_multipart_upload_still_works(self):
        g = self._gallery()
        data = {"files": (io.BytesIO(make_photo_bytes()), "photo.jpg")}
        resp = self.client.post(f"/api/admin/galleries/{g['id']}/media",
                                data=data, headers=self.h,
                                content_type="multipart/form-data")
        self.assertEqual(resp.status_code, 201, resp.get_json())
        m = resp.get_json()["media"][0]
        self.assertEqual(m["status"], "ready")
        self.assertIn("-preview-v1.jpg", m["display_url"])

    def test_cover_watermark_delete(self):
        g = self._gallery()
        data = {"files": (io.BytesIO(make_photo_bytes()), "photo.jpg")}
        resp = self.client.post(f"/api/admin/galleries/{g['id']}/media",
                                data=data, headers=self.h,
                                content_type="multipart/form-data")
        m = resp.get_json()["media"][0]
        resp = self.client.put(f"/api/admin/galleries/{g['id']}/cover",
                               json={"media_id": m["id"]}, headers=self.h)
        self.assertEqual(resp.get_json()["cover_media_id"], m["id"])
        self.assertIn("-preview-v1.jpg", resp.get_json()["cover_url"])
        # OG endpoint
        resp = self.client.get(f"/api/og/gallery?gallery={g['slug']}")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("og:image", resp.get_data(as_text=True))
        # Watermark resize regenerates.
        resp = self.client.put(f"/api/admin/gallery-media/{m['id']}/watermark",
                               json={"size": 15}, headers=self.h)
        self.assertEqual(resp.status_code, 200, resp.get_json())
        self.assertEqual(resp.get_json()["media"]["wm_size"], 15)
        # Delete removes record + objects + cover.
        keys = [k for k in self.s3.objects]
        resp = self.client.delete(f"/api/admin/gallery-media/{m['id']}",
                                  headers=self.h)
        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(self.store.get_media(m["id"]))
        for k in keys:
            self.assertNotIn(k, self.s3.objects)
        self.assertIsNone(self.store.get_gallery(g["id"]).cover_media_id)

    def test_clean_url_admin_only_never_guest(self):
        """Logo editor previews on clean original (admin only);
        guests/OG only ever get watermarked derivatives."""
        g = self._gallery()
        data = {"files": (io.BytesIO(make_photo_bytes()), "photo.jpg")}
        resp = self.client.post(f"/api/admin/galleries/{g['id']}/media",
                                data=data, headers=self.h,
                                content_type="multipart/form-data")
        self.assertEqual(resp.status_code, 201, resp.get_json())
        m = resp.get_json()["media"][0]
        # Admin upload + list + watermark responses carry clean_url.
        self.assertIn("originals/", m["clean_url"])
        resp = self.client.get(f"/api/admin/galleries/{g['id']}/media",
                               headers=self.h)
        admin_m = resp.get_json()["media"][0]
        self.assertIn("originals/", admin_m["clean_url"])
        self.assertNotIn("originals/", admin_m["url"])
        resp = self.client.put(f"/api/admin/gallery-media/{m['id']}/watermark",
                               json={"size": 12}, headers=self.h)
        self.assertIn("originals/", resp.get_json()["media"]["clean_url"])
        # Guest (PIN unlock) payload: no clean_url key, no originals.
        self.client.put(f"/api/admin/galleries/{g['id']}/passcode",
                        json={"passcode": "1234"}, headers=self.h)
        tok = self.client.post(f"/api/gallery/{g['slug']}/unlock",
                               json={"passcode": "1234"}).get_json()["token"]
        resp = self.client.get(f"/api/gallery/{g['slug']}/media",
                               headers={"Authorization": f"Bearer {tok}"})
        self.assertEqual(resp.status_code, 200, resp.get_json())
        guest_m = resp.get_json()["media"][0]
        self.assertNotIn("clean_url", guest_m)
        self.assertNotIn("originals/", str(guest_m))
        # Client request: DP/cover preview displays on PIN page +
        # WhatsApp OG, but never originals/clean_url.
        public = self.client.get(f"/api/gallery/{g['slug']}").get_json()
        self.assertTrue(public["gallery"]["cover_url"])
        self.assertNotIn("originals/", public["gallery"]["cover_url"])
        og = self.client.get(
            f"/api/og/gallery?gallery={g['slug']}").get_data(as_text=True)
        self.assertNotIn("originals/", og)
        self.assertNotIn("clean_url", og)
        self.assertIn("og:image", og)

    def test_video_display_url_never_video_url(self):
        """No poster derivative -> display_url empty (frontend shows a
        video frame); never the video URL as poster/img src."""
        g = self._gallery()
        resp = self.client.post(
            f"/api/admin/galleries/{g['id']}/media/presign",
            json={"files": [{"filename": "clip.mp4",
                             "content_type": "video/mp4", "size": 999}]},
            headers=self.h)
        self.assertEqual(resp.status_code, 201, resp.get_json())
        up = resp.get_json()["uploads"][0]
        self.s3.objects[up["key"]] = (b"\x00\x00\x00\x18ftypmp42",
                                      "video/mp4")
        resp = self.client.post(
            f"/api/admin/galleries/{g['id']}/media/complete",
            json={"media_ids": [up["media_id"]]}, headers=self.h)
        self.assertEqual(resp.status_code, 201, resp.get_json())
        m = resp.get_json()["media"][0]
        self.assertIn("originals/", m["url"])  # playable immediately
        self.assertEqual(m["display_url"], "")  # no poster yet
        # Poster key is preset at presign but object may not exist
        # (ffmpeg failure) — display_url above already proved empty.
        # Once the poster object exists, display_url is the poster.
        item = self.store.get_media(up["media_id"])
        self.assertTrue(item.s3_preview_key.endswith("-poster.jpg"))
        self.s3.objects[item.s3_preview_key] = (make_photo_bytes(),
                                                "image/jpeg")
        item.status = "ready"
        self.store.put_media(item)
        resp = self.client.get(f"/api/admin/galleries/{g['id']}/media",
                               headers=self.h)
        m = resp.get_json()["media"][0]
        self.assertIn("-poster.jpg", m["display_url"])
        self.assertNotEqual(m["display_url"], m["url"])

    def test_admin_auth_and_user_management(self):
        resp = self.client.get("/api/admin/galleries")
        self.assertEqual(resp.status_code, 401)
        # Public signup is closed (invite-only).
        resp = self.client.post("/api/auth/signup", json={
            "name": "Guest One", "email": "guest@test.local",
            "phone": "+919999999999", "password": "guest-pass-123"})
        self.assertEqual(resp.status_code, 403, resp.get_json())
        from store import User
        guest_user = User(name="Guest One", email="guest@test.local",
                          role="guest", product="moments")
        guest_user.set_password("guest-pass-123")
        self.store.put_user(guest_user)
        guest = guest_user.to_dict()
        resp = self.client.patch(f"/api/admin/users/{guest['id']}",
                                 json={"role": "admin"}, headers=self.h)
        self.assertEqual(resp.get_json()["user"]["role"], "admin")
        resp = self.client.get("/api/admin/users", headers=self.h)
        self.assertEqual(len(resp.get_json()["users"]), 2)

    def test_lambda_handler_http_api_event(self):
        from lambda_handler import handler
        event = {
            "version": "2.0",
            "routeKey": "GET /api/health",
            "rawPath": "/api/health",
            "rawQueryString": "",
            "headers": {"host": "api.example.com"},
            "requestContext": {
                "http": {"method": "GET", "path": "/api/health",
                         "sourceIp": "1.2.3.4"},
            },
            "isBase64Encoded": False,
        }
        out = handler(event, None)
        self.assertEqual(out["statusCode"], 200)
        self.assertIn('"status":"ok"', out["body"])


class DynamoStoreMotoTest(unittest.TestCase):
    def test_dynamo_crud_and_gsis(self):
        try:
            import boto3
            from moto import mock_aws
        except ImportError:
            self.skipTest("moto not installed")
        with mock_aws():
            client = boto3.client("dynamodb", region_name="ap-southeast-2")
            specs = [
                ("moments-users", ["email"]),
                ("moments-galleries", ["slug", "admin_id"]),
                ("moments-media", ["gallery_id"]),
            ]
            for name, gsis in specs:
                client.create_table(
                    TableName=name,
                    KeySchema=[{"AttributeName": "id", "KeyType": "HASH"}],
                    AttributeDefinitions=[{"AttributeName": "id",
                                           "AttributeType": "S"}] + [
                        {"AttributeName": a, "AttributeType": "S"}
                        for a in gsis],
                    BillingMode="PROVISIONED",
                    ProvisionedThroughput={"ReadCapacityUnits": 5,
                                           "WriteCapacityUnits": 5},
                    GlobalSecondaryIndexes=[{
                        "IndexName": f"{a.split('_')[0]}-index",
                        "KeySchema": [{"AttributeName": a, "KeyType": "HASH"}],
                        "Projection": {"ProjectionType": "ALL"},
                        "ProvisionedThroughput": {"ReadCapacityUnits": 5,
                                                  "WriteCapacityUnits": 5},
                    } for a in gsis],
                )
            store = DynamoStore()
            from store import User, CoupleGallery, GalleryMedia
            u = User(name="Admin", email="a@test.local", role="admin")
            u.set_password("secret123")
            store.put_user(u)
            self.assertEqual(store.get_user_by_email("a@test.local").id, u.id)
            self.assertTrue(store.get_user(u.id).check_password("secret123"))
            g = CoupleGallery(name="A B", slug="a-b", admin_id=u.id)
            g.set_passcode("4321")
            store.put_gallery(g)
            self.assertEqual(store.get_gallery_by_slug("a-b").id, g.id)
            self.assertEqual(len(store.list_galleries_by_admin(u.id)), 1)
            self.assertTrue(store.get_gallery(g.id).check_passcode("4321"))
            m = GalleryMedia(gallery_id=g.id, filename="x.jpg",
                             wm_size=12.5, status="ready")
            store.put_media(m)
            rows = store.list_media_by_gallery(g.id)
            self.assertEqual(rows[0].wm_size, 12.5)
            store.delete_media(m.id)
            self.assertEqual(store.list_media_by_gallery(g.id), [])


if __name__ == "__main__":
    unittest.main()
