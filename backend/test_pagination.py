"""Media pagination: 5,000-photo gallery/event must never return
one giant list (Lambda 6 MB sync payload -> HTTP 500, albums 0,
28 Dec 2026). Pages of 200, cursor walk, counts separate,
each response < 1 MB even with realistic presigned URLs."""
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
from store import (EventMedia, GalleryMedia, MemoryStore,  # noqa: E402
                   set_store_for_tests)
from test_moments_lambda import FakeS3  # noqa: E402

TOTAL = 5000
ONE_MB = 1024 * 1024


class PaginationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import app as app_module
        cls.mod = app_module
        cls.app = app_module.app

    def setUp(self):
        self.store = MemoryStore()
        set_store_for_tests(self.store)
        self.mod._admin_ensured = False
        gallery_s3.set_client_for_tests(FakeS3())
        # Realistic presigned URL length (~700 chars with signature).
        self._real_presign = gallery_s3.presigned_url
        gallery_s3.presigned_url = lambda key, **kw: (
            f"https://dknott-moments-media.s3.amazonaws.com/{key}"
            f"?X-Amz-Signature={'a' * 600}") if key else None
        self.client = self.app.test_client()
        resp = self.client.post("/api/auth/login", json={
            "email": "admin@test.local", "password": "admin-pass-123"})
        self.h = {"Authorization": f"Bearer {resp.get_json()['token']}"}
        g = self.client.post("/api/admin/galleries",
                             json={"name": "Big Wedding"}, headers=self.h)
        self.g = g.get_json()["gallery"]
        for i in range(TOTAL):
            self.store.put_media(GalleryMedia(
                gallery_id=self.g["id"], filename=f"p{i}.jpg",
                status="ready",
                folder="Wedding" if i % 2 else "Haldi",
                s3_key=f"originals/galleries/big/p{i}.jpg",
                s3_preview_key=f"previews/galleries/big/p{i}.jpg",
                s3_full_key=f"previews/galleries/big/p{i}-full.jpg",
                s3_thumb_key=f"previews/galleries/big/p{i}-thumb.jpg"))

    def tearDown(self):
        gallery_s3.presigned_url = self._real_presign
        gallery_s3.set_client_for_tests(None)

    def _walk(self, url, headers):
        ids, cursor, pages = [], None, 0
        while True:
            q = "?limit=200" + (f"&cursor={cursor}" if cursor else "")
            resp = self.client.get(url + q, headers=headers)
            self.assertEqual(resp.status_code, 200)
            self.assertLess(len(resp.data), ONE_MB,
                            f"page {pages} response >= 1 MB")
            data = resp.get_json()
            self.assertLessEqual(len(data["media"]), 200)
            ids.extend(m["id"] for m in data["media"])
            pages += 1
            cursor = data["pagination"]["next_cursor"]
            if not cursor:
                return ids, pages, data

    def test_admin_5000_paginated_counts_separate(self):
        ids, pages, last = self._walk(
            f"/api/admin/galleries/{self.g['id']}/media", self.h)
        self.assertEqual(pages, 25)
        self.assertEqual(len(ids), TOTAL)
        self.assertEqual(len(set(ids)), TOTAL)
        self.assertEqual(last["counts"]["total"], TOTAL)
        self.assertEqual(last["counts"]["folders"],
                         {"Haldi": 2500, "Wedding": 2500})
        self.assertEqual(last["pagination"]["total"], TOTAL)
        self.assertFalse(last["pagination"]["has_more"])

    def test_guest_5000_paginated(self):
        self.client.put(f"/api/admin/galleries/{self.g['id']}/passcode",
                        json={"passcode": "4021"}, headers=self.h)
        token = self.client.post(
            f"/api/gallery/{self.g['slug']}/unlock",
            json={"passcode": "4021"}).get_json()["token"]
        ids, pages, last = self._walk(
            f"/api/gallery/{self.g['slug']}/media",
            {"Authorization": f"Bearer {token}"})
        self.assertEqual((len(ids), pages), (TOTAL, 25))
        self.assertEqual(last["counts"]["total"], TOTAL)
        self.assertNotIn("clean_url", str(last["media"][0]))

    def test_limit_clamped_and_default_page(self):
        resp = self.client.get(
            f"/api/admin/galleries/{self.g['id']}/media?limit=5000",
            headers=self.h)
        data = resp.get_json()
        self.assertEqual(len(data["media"]), 200)
        self.assertEqual(data["pagination"]["limit"], 200)
        self.assertLess(len(resp.data), ONE_MB)
        resp = self.client.get(
            f"/api/admin/galleries/{self.g['id']}/media", headers=self.h)
        self.assertEqual(len(resp.get_json()["media"]), 200)

    def test_event_media_paginated(self):
        resp = self.client.post("/api/auth/login", json={
            "email": "admin@test.local", "password": "admin-pass-123",
            "product": "events"})
        eh = {"Authorization": f"Bearer {resp.get_json()['token']}"}
        ev = self.client.post("/api/admin/events", headers=eh, json={
            "name": "Big Event", "pin_enabled": False}).get_json()["event"]
        for i in range(450):
            self.store.put_event_media(EventMedia(
                event_id=ev["id"], filename=f"e{i}.jpg", status="ready",
                index_status="indexed",
                s3_key=f"snapfind/events/big/originals/e{i}.jpg",
                s3_preview_key=f"snapfind/events/big/previews/e{i}.jpg",
                s3_full_key=f"snapfind/events/big/full/e{i}.jpg"))
        ids, pages, last = self._walk(
            f"/api/admin/events/{ev['id']}/media", eh)
        self.assertEqual((len(ids), pages), (450, 3))
        self.assertEqual(last["counts"]["total"], 450)
        self.assertEqual(last["stats"]["photos"], 450)


if __name__ == "__main__":
    unittest.main()
