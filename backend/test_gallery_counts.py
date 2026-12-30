"""Admin total counts + processing-delete race.

Shareef regression: list said 68 images (deliverable only) while
inside said 74 (all rows). Admin primary counts are now total
everywhere; deliverable/ready is breakdown; guests stay ready-only.
Deleting a processing/failed photo removes it everywhere and a
derivative finishing afterwards cannot resurrect it.
"""
import os
import sys
import unittest
from unittest import mock

os.environ.setdefault("MOMENTS_DB", "memory")
os.environ.setdefault("S3_BUCKET", "dknott-moments-media")
os.environ.setdefault("AWS_REGION", "ap-southeast-2")
os.environ.setdefault("AWS_ACCESS_KEY_ID", "test-key")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "test-secret")
os.environ.setdefault("ADMIN_EMAIL", "admin@test.local")
os.environ.setdefault("ADMIN_PASSWORD", "admin-pass-123")
os.environ.setdefault("JWT_SECRET", "test-jwt-secret")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import derivative_handler  # noqa: E402
import gallery_s3  # noqa: E402
from store import EventMedia, GalleryMedia, MemoryStore, set_store_for_tests  # noqa: E402
from test_moments_lambda import FakeS3, make_photo_bytes  # noqa: E402


class GalleryCountsTest(unittest.TestCase):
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
                             json={"name": "Shareef"}, headers=self.h)
        self.assertEqual(g.status_code, 201, g.get_json())
        self.g = g.get_json()["gallery"]
        resp = self.client.post("/api/auth/login", json={
            "email": "admin@test.local", "password": "admin-pass-123",
            "product": "events"})
        self.eh = {"Authorization": f"Bearer {resp.get_json()['token']}"}
        ev = self.client.post("/api/admin/events", json={
            "name": "Counts Event", "pin_enabled": False}, headers=self.eh)
        self.assertEqual(ev.status_code, 201, ev.get_json())
        self.ev = ev.get_json()["event"]

    def tearDown(self):
        gallery_s3.set_client_for_tests(None)

    def _media(self, filename, status="ready", folder="General",
               media_type="photo", quarantined=False):
        m = GalleryMedia(
            gallery_id=self.g["id"], filename=filename, status=status,
            folder=folder, media_type=media_type,
            quarantined=quarantined, size_bytes=10,
            s3_key=f"originals/{filename}",
            s3_preview_key=f"previews/{filename}-preview.jpg",
            s3_full_key=f"previews/{filename}-full.jpg",
            s3_thumb_key=f"previews/{filename}-thumb.jpg")
        self.store.put_media(m)
        for key in (m.s3_key, m.s3_preview_key, m.s3_full_key,
                    m.s3_thumb_key):
            self.s3.objects[key] = (make_photo_bytes(), "image/jpeg")
        return m

    def test_shareef_74_total_68_ready_everywhere_admin(self):
        for i in range(68):
            self._media(f"ready-{i}.jpg", "ready")
        for i in range(4):
            self._media(f"proc-{i}.jpg", "processing")
        self._media("failed.jpg", "failed")
        self._media("quarantined.jpg", "failed", quarantined=True)

        listed = self.client.get(
            "/api/admin/galleries", headers=self.h).get_json()["galleries"][0]
        self.assertEqual(listed["media_count"], 74)
        self.assertEqual(listed["images_count"], 74)
        self.assertEqual(listed["videos_count"], 0)
        self.assertEqual(listed["albums_count"], 1)
        self.assertEqual(listed["deliverable_count"], 68)
        self.assertEqual(listed["counts"]["total"], 74)
        self.assertEqual(listed["counts"]["deliverable"], 68)
        self.assertEqual(listed["counts"]["processing"], 4)
        self.assertEqual(listed["counts"]["failed"], 2)
        self.assertEqual(listed["counts"]["quarantined"], 1)
        self.assertEqual(listed["counts"]["non_deliverable"], 6)
        self.assertEqual(listed["counts"]["folders"]["General"], 74)
        self.assertEqual(
            listed["counts"]["folders_deliverable"]["General"], 68)

        detail = self.client.get(
            f"/api/admin/galleries/{self.g['id']}/media",
            headers=self.h).get_json()
        self.assertEqual(detail["counts"], listed["counts"])
        self.assertEqual(detail["gallery"]["media_count"], 74)
        self.assertEqual(detail["gallery"]["images_count"], 74)
        self.assertEqual(detail["gallery"]["albums_count"], 1)

        # Guest/public count remains deliverable only.
        public = self.client.get(
            f"/api/gallery/{self.g['slug']}").get_json()["gallery"]
        self.assertEqual(public["media_count"], 68)
        self.assertNotIn("counts", public)

    def test_folder_and_video_counts(self):
        self._media("a.jpg", "ready", folder="Haldi")
        self._media("b.jpg", "processing", folder="Haldi")
        self._media("v.mp4", "uploaded", folder="",
                    media_type="video")
        self._media("v2.mp4", "processing", folder="",
                    media_type="video")
        listed = self.client.get(
            "/api/admin/galleries", headers=self.h).get_json()["galleries"][0]
        self.assertEqual(listed["media_count"], 4)
        self.assertEqual(listed["images_count"], 2)
        self.assertEqual(listed["videos_count"], 2)
        self.assertEqual(listed["deliverable_count"], 2)
        self.assertEqual(listed["counts"]["folders"]["Haldi"], 2)
        self.assertEqual(
            listed["counts"]["folders"]["Wedding Videos"], 2)
        self.assertEqual(
            listed["counts"]["folders_deliverable"]["Haldi"], 1)

    def test_delete_processing_single_counts_and_notice(self):
        ready = self._media("ready.jpg", "ready")
        proc = self._media("proc.jpg", "processing")
        failed = self._media("failed.jpg", "failed")
        gallery = self.store.get_gallery(self.g["id"])
        gallery.reupload_json = (
            '[{"filename":"failed.jpg","folder":"General"}]')
        self.store.update_fields(
            "galleries", gallery.id,
            {"reupload_json": gallery.reupload_json})

        resp = self.client.delete(
            f"/api/admin/gallery-media/{proc.id}", headers=self.h)
        self.assertEqual(resp.status_code, 200, resp.get_json())
        data = resp.get_json()
        self.assertEqual(data["media_count"], 2)
        self.assertEqual(data["counts"]["total"], 2)
        self.assertEqual(data["counts"]["deliverable"], 1)
        self.assertEqual(data["counts"]["processing"], 0)
        self.assertIsNone(self.store.get_media(proc.id))
        for key in (proc.s3_key, proc.s3_preview_key,
                    proc.s3_full_key, proc.s3_thumb_key):
            self.assertNotIn(key, self.s3.objects)

        resp = self.client.delete(
            f"/api/admin/gallery-media/{failed.id}", headers=self.h)
        data = resp.get_json()
        self.assertEqual(data["media_count"], 1)
        self.assertEqual(data["counts"]["deliverable"], 1)
        self.assertEqual(data["reupload_files"], [])
        self.assertIsNotNone(self.store.get_media(ready.id))

    def test_bulk_delete_processing_and_failed(self):
        self._media("ready.jpg", "ready")
        proc = self._media("proc.jpg", "uploaded")
        failed = self._media("failed.jpg", "failed", quarantined=True)
        resp = self.client.post(
            f"/api/admin/galleries/{self.g['id']}/media/bulk",
            json={"action": "delete",
                  "media_ids": [proc.id, failed.id]},
            headers=self.h)
        self.assertEqual(resp.status_code, 200, resp.get_json())
        data = resp.get_json()
        self.assertEqual(sorted(data["deleted_ids"]),
                         sorted([proc.id, failed.id]))
        self.assertEqual(data["media_count"], 1)
        self.assertEqual(data["counts"]["deliverable"], 1)
        self.assertEqual(data["counts"]["non_deliverable"], 0)
        self.assertEqual(
            len(self.store.list_media_by_gallery(self.g["id"])), 1)

    def test_derivative_after_delete_does_not_resurrect(self):
        proc = self._media("race.jpg", "processing")
        # Worker starts, admin deletes mid-generation, worker writes
        # derivatives, then tries to mark ready.
        def generate(item, logos=None):
            gallery = self.store.get_gallery(self.g["id"])
            self.assertTrue(
                self.mod._delete_gallery_media_record(gallery, item))
            for key in (item.s3_preview_key, item.s3_full_key,
                        item.s3_thumb_key):
                self.s3.objects[key] = (make_photo_bytes(), "image/jpeg")
            return "white"

        with mock.patch.object(
                gallery_s3, "generate_derivatives", generate):
            result = derivative_handler._process_gallery_media(
                self.store, proc)
        self.assertEqual(result["status"], "ignored-deleted")
        self.assertIsNone(self.store.get_media(proc.id))
        for key in (proc.s3_key, proc.s3_preview_key,
                    proc.s3_full_key, proc.s3_thumb_key):
            self.assertNotIn(key, self.s3.objects)
        listed = self.client.get(
            "/api/admin/galleries", headers=self.h).get_json()["galleries"][0]
        self.assertEqual(listed["media_count"], 0)
        self.assertEqual(listed["counts"]["deliverable"], 0)

    def test_derivative_failure_after_delete_no_reupload_notice(self):
        proc = self._media("race-fail.jpg", "processing")

        def generate(item, logos=None):
            gallery = self.store.get_gallery(self.g["id"])
            self.assertTrue(
                self.mod._delete_gallery_media_record(gallery, item))
            raise gallery_s3.GalleryStorageError(
                "content does not match", error_code="invalid_type",
                permanent=True)

        with mock.patch.object(
                gallery_s3, "generate_derivatives", generate):
            result = derivative_handler._process_gallery_media(
                self.store, proc)
        self.assertEqual(result["status"], "ignored-deleted")
        self.assertIsNone(self.store.get_media(proc.id))
        gallery = self.store.get_gallery(self.g["id"])
        self.assertEqual(
            self.mod._failed_reupload_entries(gallery, []), [])

    def test_event_counts_total_admin_ready_guest(self):
        for i, status in enumerate(
                ["ready", "processing", "uploaded", "failed"]):
            m = EventMedia(
                event_id=self.ev["id"], filename=f"e{i}.jpg",
                status=status, size_bytes=10,
                s3_key=f"snapfind/events/x/originals/e{i}.jpg",
                s3_preview_key=f"snapfind/events/x/previews/e{i}.jpg",
                s3_full_key=f"snapfind/events/x/full/e{i}.jpg")
            self.store.put_event_media(m)
            self.s3.objects[m.s3_key] = (make_photo_bytes(), "image/jpeg")
        listed = self.client.get(
            "/api/admin/events", headers=self.eh).get_json()["events"][0]
        self.assertEqual(listed["photo_count"], 4)
        self.assertEqual(listed["stats"]["photos"], 4)
        self.assertEqual(listed["stats"]["photos_deliverable"], 1)
        self.assertEqual(listed["counts"]["processing"], 2)
        detail = self.client.get(
            f"/api/admin/events/{self.ev['id']}/media",
            headers=self.eh).get_json()
        self.assertEqual(detail["counts"]["total"], 4)
        self.assertEqual(detail["stats"]["photos"], 4)
        public = self.client.get(
            f"/api/events/{self.ev['slug']}").get_json()["event"]
        self.assertEqual(public["photo_count"], 1)

        proc = [m for m in self.store.list_event_media_by_event(
            self.ev["id"]) if m.status == "processing"][0]
        resp = self.client.delete(
            f"/api/admin/event-media/{proc.id}", headers=self.eh)
        self.assertEqual(resp.status_code, 200, resp.get_json())
        self.assertEqual(resp.get_json()["photo_count"], 3)
        self.assertEqual(resp.get_json()["counts"]["deliverable"], 1)
        self.assertIsNone(self.store.get_event_media(proc.id))

    def test_derivative_invoked_after_delete_stores_nothing(self):
        proc = self._media("gone.jpg", "processing")
        resp = self.client.delete(
            f"/api/admin/gallery-media/{proc.id}", headers=self.h)
        self.assertEqual(resp.status_code, 200, resp.get_json())
        self.assertEqual(self.s3.objects, {})
        called = []
        def generate(item, logos=None):
            called.append(item.id)
            self.s3.objects[item.s3_preview_key] = (
                make_photo_bytes(), "image/jpeg")
            return "white"
        with mock.patch.object(
                gallery_s3, "generate_derivatives", generate):
            result = derivative_handler._process_gallery_media(
                self.store, proc)
        self.assertEqual(result["status"], "ignored-deleted")
        self.assertEqual(called, [])
        self.assertEqual(self.s3.objects, {})
        self.assertIsNone(self.store.get_media(proc.id))

    def test_storage_delete_failure_restores_row_for_retry(self):
        proc = self._media("stuck.jpg", "processing")
        with mock.patch.object(
                gallery_s3, "delete_media", return_value=False):
            resp = self.client.delete(
                f"/api/admin/gallery-media/{proc.id}", headers=self.h)
        self.assertIn(resp.status_code, (409, 502), resp.get_json())
        row = self.store.get_media(proc.id)
        self.assertIsNotNone(row)
        self.assertEqual(row.status, "processing")
        # Retry path works once storage recovers.
        resp = self.client.delete(
            f"/api/admin/gallery-media/{proc.id}", headers=self.h)
        self.assertEqual(resp.status_code, 200, resp.get_json())
        self.assertIsNone(self.store.get_media(proc.id))

    def test_bulk_mixed_ready_and_processing(self):
        ready = self._media("ready2.jpg", "ready")
        proc = self._media("proc2.jpg", "processing")
        keep = self._media("keep.jpg", "ready")
        resp = self.client.post(
            f"/api/admin/galleries/{self.g['id']}/media/bulk",
            json={"action": "delete",
                  "media_ids": [ready.id, proc.id]},
            headers=self.h)
        self.assertEqual(resp.status_code, 200, resp.get_json())
        data = resp.get_json()
        self.assertEqual(data["counts"]["total"], 1)
        self.assertEqual(data["counts"]["deliverable"], 1)
        self.assertIsNotNone(self.store.get_media(keep.id))
        for item in (ready, proc):
            self.assertIsNone(self.store.get_media(item.id))
            self.assertNotIn(item.s3_key, self.s3.objects)


if __name__ == "__main__":
    unittest.main()
