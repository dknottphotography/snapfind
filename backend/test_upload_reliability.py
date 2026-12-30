"""Upload reliability: H-03/M-11/M-10 backend/M-02/quarantine.

Memory store + FakeS3, no AWS. Run:
    python -m unittest test_upload_reliability -v
"""
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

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
import zip_export  # noqa: E402
from store import EventMedia, GalleryMedia, MemoryStore, set_store_for_tests  # noqa: E402
from test_moments_lambda import FakeS3, make_photo_bytes  # noqa: E402


class UploadReliabilityTest(unittest.TestCase):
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
        self.assertEqual(resp.status_code, 200, resp.get_json())
        self.h = {"Authorization": f"Bearer {resp.get_json()['token']}"}
        g = self.client.post("/api/admin/galleries",
                             json={"name": "Upload Reliability"},
                             headers=self.h)
        self.assertEqual(g.status_code, 201, g.get_json())
        self.g = g.get_json()["gallery"]
        resp = self.client.post("/api/auth/login", json={
            "email": "admin@test.local", "password": "admin-pass-123",
            "product": "events"})
        self.assertEqual(resp.status_code, 200, resp.get_json())
        self.eh = {"Authorization": f"Bearer {resp.get_json()['token']}"}
        ev = self.client.post(
            "/api/admin/events",
            json={"name": "Upload Event", "pin_enabled": False},
            headers=self.eh)
        self.assertEqual(ev.status_code, 201, ev.get_json())
        self.ev = ev.get_json()["event"]

    def tearDown(self):
        gallery_s3.set_client_for_tests(None)

    def test_gallery_presign_exact_client_index_duplicate_names(self):
        resp = self.client.post(
            f"/api/admin/galleries/{self.g['id']}/media/presign",
            json={"files": [
                {"filename": "IMG 1.jpg", "size": 10, "client_index": 2},
                {"filename": "IMG 1.jpg", "size": 10, "client_index": 0},
                {"filename": "IMG 1.jpg", "size": 10, "client_index": 2},
                {"filename": "bad.jpg", "size": 10, "client_index": "x"},
            ]}, headers=self.h)
        self.assertEqual(resp.status_code, 201, resp.get_json())
        data = resp.get_json()
        self.assertEqual(
            [u["client_index"] for u in data["uploads"]], [2, 0])
        self.assertEqual(len(data["errors"]), 2)
        self.assertTrue(all(
            u["filename"] == "IMG_1.jpg" for u in data["uploads"]))

    def test_event_presign_exact_client_index(self):
        resp = self.client.post(
            f"/api/admin/events/{self.ev['id']}/media/presign",
            json={"files": [
                {"filename": "A B.png", "size": 10, "client_index": 7},
                {"filename": "A B.png", "size": 10, "client_index": 3},
            ]}, headers=self.eh)
        self.assertEqual(resp.status_code, 201, resp.get_json())
        self.assertEqual(
            [u["client_index"] for u in resp.get_json()["uploads"]],
            [7, 3])

    def test_refresh_upload_same_record_and_state_guards(self):
        resp = self.client.post(
            f"/api/admin/galleries/{self.g['id']}/media/presign",
            json={"files": [{"filename": "a.jpg", "size": 10,
                             "client_index": 4}]}, headers=self.h)
        up = resp.get_json()["uploads"][0]
        before = len(self.store.list_media_by_gallery(self.g["id"]))
        refreshed = self.client.post(
            f"/api/admin/galleries/{self.g['id']}/media/"
            f"{up['media_id']}/refresh-upload",
            json={"client_index": 4}, headers=self.h)
        self.assertEqual(refreshed.status_code, 200, refreshed.get_json())
        fresh = refreshed.get_json()["upload"]
        self.assertEqual(fresh["media_id"], up["media_id"])
        self.assertEqual(fresh["key"], up["key"])
        self.assertEqual(fresh["client_index"], 4)
        self.assertEqual(
            len(self.store.list_media_by_gallery(self.g["id"])), before)
        # Once landed/completed, refresh is refused.
        self.s3.objects[up["key"]] = (make_photo_bytes(), "image/jpeg")
        complete = self.client.post(
            f"/api/admin/galleries/{self.g['id']}/media/complete",
            json={"media_ids": [up["media_id"]]}, headers=self.h)
        self.assertEqual(complete.status_code, 201, complete.get_json())
        again = self.client.post(
            f"/api/admin/galleries/{self.g['id']}/media/"
            f"{up['media_id']}/refresh-upload",
            json={"client_index": 4}, headers=self.h)
        self.assertEqual(again.status_code, 409)

    def test_event_refresh_upload_same_record(self):
        resp = self.client.post(
            f"/api/admin/events/{self.ev['id']}/media/presign",
            json={"files": [{"filename": "a.jpg", "size": 10,
                             "client_index": 1}]}, headers=self.eh)
        up = resp.get_json()["uploads"][0]
        refreshed = self.client.post(
            f"/api/admin/events/{self.ev['id']}/media/"
            f"{up['media_id']}/refresh-upload",
            json={"client_index": 1}, headers=self.eh)
        self.assertEqual(refreshed.status_code, 200, refreshed.get_json())
        self.assertEqual(
            refreshed.get_json()["upload"]["media_id"], up["media_id"])

    def test_stale_cleanup_bounded_and_landed_kept(self):
        old = (datetime.now(timezone.utc) - timedelta(days=2)).replace(
            tzinfo=None).isoformat()
        stale = []
        for i in range(8):
            m = GalleryMedia(
                gallery_id=self.g["id"], filename=f"s{i}.jpg",
                status="processing", size_bytes=10,
                s3_key=f"originals/stale-{i}.jpg")
            m.created_at = old
            self.store.put_media(m)
            stale.append(m)
        landed = GalleryMedia(
            gallery_id=self.g["id"], filename="landed.jpg",
            status="processing", size_bytes=10,
            s3_key="originals/landed.jpg")
        landed.created_at = old
        self.store.put_media(landed)
        self.s3.objects[landed.s3_key] = (make_photo_bytes(), "image/jpeg")

        resp = self.client.post(
            f"/api/admin/galleries/{self.g['id']}/media/presign",
            json={"files": [{"filename": "new.jpg", "size": 10}]},
            headers=self.h)
        self.assertEqual(resp.status_code, 201, resp.get_json())
        remaining = {m.id for m in
                     self.store.list_media_by_gallery(self.g["id"])}
        # At most STALE_CLEANUP_LIMIT stale rows checked/deleted.
        self.assertGreaterEqual(
            len([m for m in stale if m.id in remaining]),
            len(stale) - self.mod.STALE_CLEANUP_LIMIT)
        self.assertIn(landed.id, remaining)
        self.assertIn(landed.s3_key, self.s3.objects)

    def test_complete_quarantine_counts_and_exposure(self):
        resp = self.client.post(
            f"/api/admin/galleries/{self.g['id']}/media/presign",
            json={"files": [
                {"filename": "good.jpg", "size": 10, "client_index": 0},
                {"filename": "evil.jpg", "size": 10, "client_index": 1},
            ]}, headers=self.h)
        uploads = resp.get_json()["uploads"]
        self.s3.objects[uploads[0]["key"]] = (
            make_photo_bytes(), "image/jpeg")
        self.s3.objects[uploads[1]["key"]] = (
            b"<html>polyglot</html>", "image/jpeg")
        complete = self.client.post(
            f"/api/admin/galleries/{self.g['id']}/media/complete",
            json={"media_ids": [u["media_id"] for u in uploads]},
            headers=self.h)
        self.assertEqual(complete.status_code, 201, complete.get_json())
        evil = self.store.get_media(uploads[1]["media_id"])
        self.assertEqual(evil.status, "failed")
        self.assertTrue(evil.quarantined)
        self.assertIn(evil.s3_key, self.s3.objects)  # never auto-deleted

        admin = self.client.get(
            f"/api/admin/galleries/{self.g['id']}/media",
            headers=self.h).get_json()
        evil_payload = next(
            m for m in admin["media"] if m["id"] == evil.id)
        self.assertTrue(evil_payload["quarantined"])
        self.assertEqual(evil_payload["clean_url"], "")
        self.assertEqual(evil_payload["url"], "")
        self.assertEqual(admin["counts"]["quarantined"], 1)
        self.assertEqual(admin["counts"]["failed"], 1)
        # Good photo is uploaded, not ready: not deliverable yet.
        self.assertEqual(admin["counts"]["deliverable"], 0)
        # Admin primary count is total rows; deliverable stays 0.
        self.assertEqual(complete.get_json()["gallery_media_count"], 2)
        self.assertEqual(complete.get_json()["counts"]["deliverable"], 0)

        # Even a legacy quarantined row wrongly marked ready is
        # excluded from ZIP and payload URLs.
        evil.status = "ready"
        gallery = self.store.get_gallery(self.g["id"])
        entries = zip_export.select_entries(
            gallery, [evil], "photo", None, "originals")
        self.assertEqual(entries, [])
        payload = self.mod.gallery_media_payload(evil, admin=True)
        self.assertEqual(payload["clean_url"], "")
        self.assertEqual(payload["download_url"], "")

    def test_event_complete_quarantine_stats_and_payload(self):
        resp = self.client.post(
            f"/api/admin/events/{self.ev['id']}/media/presign",
            json={"files": [{"filename": "evil.jpg", "size": 10,
                             "client_index": 0}]}, headers=self.eh)
        up = resp.get_json()["uploads"][0]
        self.s3.objects[up["key"]] = (b"<html>x</html>", "image/jpeg")
        complete = self.client.post(
            f"/api/admin/events/{self.ev['id']}/media/complete",
            json={"media_ids": [up["media_id"]]}, headers=self.eh)
        self.assertEqual(complete.status_code, 400, complete.get_json())
        kept = self.store.get_event_media(up["media_id"])
        self.assertEqual(kept.status, "failed")
        self.assertTrue(kept.quarantined)
        self.assertIn(up["key"], self.s3.objects)
        payload = self.mod.event_media_payload(kept)
        self.assertEqual(payload["preview_url"], "")
        self.assertEqual(payload["download_url"], "")
        event = self.store.get_event(self.ev["id"])
        stats = self.mod._event_stats(event)
        self.assertEqual(stats["photos"], 1)  # admin total
        self.assertEqual(stats["photos_deliverable"], 0)
        self.assertEqual(stats["photos_ready"], 0)

    def test_media_count_admin_total_deliverable_breakdown(self):
        rows = [
            GalleryMedia(gallery_id=self.g["id"], filename="r.jpg",
                         status="ready"),
            GalleryMedia(gallery_id=self.g["id"], filename="u.jpg",
                         status="uploaded"),
            GalleryMedia(gallery_id=self.g["id"], filename="f.jpg",
                         status="failed"),
            GalleryMedia(gallery_id=self.g["id"], filename="v.mp4",
                         media_type="video", status="uploaded"),
            GalleryMedia(gallery_id=self.g["id"], filename="q.jpg",
                         status="ready", quarantined=True),
        ]
        for row in rows:
            self.store.put_media(row)
        gallery = self.store.get_gallery(self.g["id"])
        self.assertEqual(self.mod._gallery_media_count(gallery), 5)
        self.assertEqual(self.mod._gallery_deliverable_count(gallery), 2)
        counts = self.mod._media_counts(rows)
        self.assertEqual(counts["total"], 5)
        self.assertEqual(counts["deliverable"], 2)
        self.assertEqual(counts["quarantined"], 1)

    def test_recently_queued_jitter_bounds(self):
        item = GalleryMedia(gallery_id=self.g["id"], filename="j.jpg")
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        item.reprocess_queued_at = (
            now - timedelta(minutes=14, seconds=59)).isoformat()
        self.assertTrue(self.mod._recently_queued(item, minutes=15))
        item.reprocess_queued_at = (
            now - timedelta(minutes=17, seconds=1)).isoformat()
        self.assertFalse(self.mod._recently_queued(item, minutes=15))


if __name__ == "__main__":
    unittest.main()
