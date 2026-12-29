"""Duplicate warning: exact SHA-256 + similar dHash, legacy backfill."""
import io
import os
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
    EventMedia, GalleryMedia, MemoryStore, set_store_for_tests)
from test_moments_lambda import FakeS3  # noqa: E402


def gradient_photo(width=180, height=120, reverse=False, quality=92):
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (width, height), (240, 235, 220))
    draw = ImageDraw.Draw(img)
    sx, sy = width / 180, height / 120
    def box(coords, fill):
        draw.rectangle([coords[0]*sx, coords[1]*sy,
                        coords[2]*sx, coords[3]*sy], fill=fill)
    if reverse:
        box((0, 0, 70, 120), (20, 20, 30))
        box((110, 0, 180, 70), (210, 180, 40))
        draw.ellipse([55*sx, 35*sy, 125*sx, 105*sy], fill=(120, 30, 90))
    else:
        box((0, 0, 60, 120), (25, 45, 90))
        box((120, 0, 180, 80), (190, 45, 55))
        draw.ellipse([55*sx, 25*sy, 130*sx, 100*sy], fill=(245, 205, 80))
        box((0, 95, 180, 120), (45, 120, 75))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


class DuplicateWarningTest(unittest.TestCase):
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
                             json={"name": "Shareef"}, headers=self.h)
        self.g = g.get_json()["gallery"]
        resp = self.client.post("/api/auth/login", json={
            "email": "admin@test.local", "password": "admin-pass-123",
            "product": "events"})
        self.eh = {"Authorization": f"Bearer {resp.get_json()['token']}"}
        ev = self.client.post(
            "/api/admin/events",
            json={"name": "Duplicate Event", "pin_enabled": False},
            headers=self.eh)
        self.ev = ev.get_json()["event"]
        self.photo = gradient_photo()
        self.sha = gallery_s3.sha256_bytes(self.photo)
        self.phash = gallery_s3.perceptual_hash_bytes(self.photo)

    def tearDown(self):
        gallery_s3.set_client_for_tests(None)

    def entry(self, name, data=None, index=0, allow=False):
        data = self.photo if data is None else data
        return {
            "filename": name, "size": len(data), "client_index": index,
            "content_sha256": gallery_s3.sha256_bytes(data),
            "perceptual_hash": gallery_s3.perceptual_hash_bytes(data),
            "width": 180, "height": 120, "allow_duplicates": allow,
        }

    def add_gallery(self, name="1000169101.jpg", hashed=True, key=None):
        key = key or f"originals/shareef/{name}"
        self.s3.objects[key] = (self.photo, "image/jpeg")
        item = GalleryMedia(
            gallery_id=self.g["id"], filename=name, media_type="photo",
            status="ready", folder="GENERAL", size_bytes=len(self.photo),
            s3_key=key,
            content_sha256=self.sha if hashed else "",
            perceptual_hash=self.phash if hashed else "")
        self.store.put_media(item)
        return item

    def test_exact_duplicate_different_filename_blocked_then_allowed(self):
        self.add_gallery()
        check = self.client.post(
            f"/api/admin/galleries/{self.g['id']}/media/duplicate-check",
            json={"files": [self.entry("1000169097.jpg")]}, headers=self.h)
        self.assertEqual(check.status_code, 200, check.get_json())
        match = check.get_json()["matches"][0]
        self.assertEqual(match["type"], "exact")
        self.assertEqual(match["existing_filename"], "1000169101.jpg")
        self.assertEqual(match["existing_folder"], "GENERAL")
        blocked = self.client.post(
            f"/api/admin/galleries/{self.g['id']}/media/presign",
            json={"files": [self.entry("1000169097.jpg")]}, headers=self.h)
        self.assertEqual(blocked.status_code, 400, blocked.get_json())
        self.assertIn("exact duplicate", blocked.get_json()["errors"][0])
        allowed = self.client.post(
            f"/api/admin/galleries/{self.g['id']}/media/presign",
            json={"allow_duplicates": True,
                  "files": [self.entry("1000169097.jpg")]}, headers=self.h)
        self.assertEqual(allowed.status_code, 201, allowed.get_json())
        rows = self.store.list_media_by_gallery(self.g["id"])
        self.assertEqual(len(rows), 2)
        self.assertTrue(any(r.duplicate_confirmed for r in rows))

    def test_duplicate_within_batch_and_existing_untouched(self):
        first = self.add_gallery(key="originals/shareef/first.jpg")
        second = self.add_gallery(
            "already-duplicate.jpg", key="originals/shareef/second.jpg")
        check = self.client.post(
            f"/api/admin/galleries/{self.g['id']}/media/duplicate-check",
            json={"files": [self.entry("new-a.jpg", index=0),
                            self.entry("new-b.jpg", index=1)]},
            headers=self.h)
        self.assertEqual(
            [m["client_index"] for m in check.get_json()["matches"]],
            [0, 1])
        rows = self.store.list_media_by_gallery(self.g["id"])
        self.assertEqual({r.id for r in rows}, {first.id, second.id})
        self.assertTrue(all(r.status == "ready" for r in rows))

    def test_similar_resized_and_different_pose_not_exact(self):
        self.add_gallery()
        resized = gradient_photo(90, 60, quality=70)
        check = self.client.post(
            f"/api/admin/galleries/{self.g['id']}/media/duplicate-check",
            json={"files": [self.entry("resized.jpg", resized)]},
            headers=self.h)
        match = check.get_json()["matches"][0]
        self.assertEqual(match["type"], "similar")
        different = gradient_photo(reverse=True)
        check = self.client.post(
            f"/api/admin/galleries/{self.g['id']}/media/duplicate-check",
            json={"files": [self.entry("different.jpg", different)]},
            headers=self.h)
        self.assertEqual(check.get_json()["matches"], [])

    def test_legacy_same_size_backfill_catches_exact(self):
        legacy = self.add_gallery(hashed=False)
        check = self.client.post(
            f"/api/admin/galleries/{self.g['id']}/media/duplicate-check",
            json={"files": [self.entry("copy.jpg")]}, headers=self.h)
        data = check.get_json()
        self.assertEqual(data["matches"][0]["type"], "exact")
        self.assertGreaterEqual(data["legacy_backfilled"], 1)
        saved = self.store.get_media(legacy.id)
        self.assertEqual(saved.content_sha256, self.sha)
        self.assertEqual(saved.perceptual_hash, self.phash)

    def test_events_duplicate_blocked_then_allowed(self):
        key = "events/originals/existing.jpg"
        self.s3.objects[key] = (self.photo, "image/jpeg")
        self.store.put_event_media(EventMedia(
            event_id=self.ev["id"], filename="existing.jpg", status="ready",
            size_bytes=len(self.photo), s3_key=key,
            content_sha256=self.sha, perceptual_hash=self.phash))
        check = self.client.post(
            f"/api/admin/events/{self.ev['id']}/media/duplicate-check",
            json={"files": [self.entry("copy.jpg")]}, headers=self.eh)
        self.assertEqual(check.get_json()["matches"][0]["type"], "exact")
        blocked = self.client.post(
            f"/api/admin/events/{self.ev['id']}/media/presign",
            json={"files": [self.entry("copy.jpg")]}, headers=self.eh)
        self.assertEqual(blocked.status_code, 400, blocked.get_json())
        allowed = self.client.post(
            f"/api/admin/events/{self.ev['id']}/media/presign",
            json={"files": [self.entry("copy.jpg", allow=True)]},
            headers=self.eh)
        self.assertEqual(allowed.status_code, 201, allowed.get_json())

    def test_hash_spoof_complete_quarantines_and_keeps_original(self):
        fake_sha = gallery_s3.sha256_bytes(b"not this photo")
        presign = self.client.post(
            f"/api/admin/galleries/{self.g['id']}/media/presign",
            json={"files": [{
                "filename": "spoof.jpg", "size": len(self.photo),
                "client_index": 0, "content_sha256": fake_sha,
                "perceptual_hash": self.phash,
            }]}, headers=self.h)
        self.assertEqual(presign.status_code, 201, presign.get_json())
        up = presign.get_json()["uploads"][0]
        self.s3.objects[up["key"]] = (self.photo, "image/jpeg")
        complete = self.client.post(
            f"/api/admin/galleries/{self.g['id']}/media/complete",
            json={"media_ids": [up["media_id"]]}, headers=self.h)
        self.assertEqual(complete.status_code, 400, complete.get_json())
        row = self.store.get_media(up["media_id"])
        self.assertEqual(row.status, "failed")
        self.assertTrue(row.quarantined)
        self.assertEqual(row.content_sha256, self.sha)
        self.assertIn(up["key"], self.s3.objects)


if __name__ == "__main__":
    unittest.main()
