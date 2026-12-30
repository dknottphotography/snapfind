"""Phantom deleted-processing count regression.

Shareef: 68 visible ready tiles but counts said 74 = 68 + 6
processing/failed, no failed tiles/banner. Failed rows were hidden
by the frontend while backend counted them, and stale writers could
flip a delete tombstone back to failed/ready. Delete of a still
processing/uploading image must be permanent: no count, no tile, no
background row/storage, no resurrection via complete/refresh/retry/
derivative/S3 trigger.
"""
import os
import sys
import unittest
from unittest import mock

os.environ.setdefault("MOMENTS_DB", "memory")
os.environ.setdefault("S3_BUCKET", "dknott-moments-media")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import derivative_handler  # noqa: E402
import events_service  # noqa: E402
import gallery_s3  # noqa: E402
from store import EventMedia, GalleryMedia  # noqa: E402
from test_gallery_counts import GalleryCountsTest  # noqa: E402
from test_moments_lambda import make_photo_bytes  # noqa: E402


class PhantomDeleteTest(GalleryCountsTest):
    def _event_media(self, filename, status="processing"):
        m = EventMedia(
            event_id=self.ev["id"], filename=filename, status=status,
            size_bytes=10,
            s3_key=(f"snapfind/events/{self.ev['slug']}/originals/"
                    f"{filename}"),
            s3_preview_key=(f"snapfind/events/{self.ev['slug']}/"
                            f"previews/{filename}"),
            s3_full_key=(f"snapfind/events/{self.ev['slug']}/full/"
                         f"{filename}"))
        # Embed the real id like build_event_keys does.
        keys = events_service.build_event_keys(
            m.id, filename, self.ev["slug"])
        m.s3_key = keys["s3_key"]
        m.s3_preview_key = keys["s3_preview_key"]
        m.s3_full_key = keys["s3_full_key"]
        self.store.put_event_media(m)
        for key in (m.s3_key, m.s3_preview_key, m.s3_full_key):
            self.s3.objects[key] = (make_photo_bytes(), "image/jpeg")
        return m

    def test_failed_rows_visible_in_admin_payload_and_counts(self):
        self._media("ready.jpg", "ready")
        failed = self._media("failed.jpg", "failed")
        detail = self.client.get(
            f"/api/admin/galleries/{self.g['id']}/media",
            headers=self.h).get_json()
        self.assertEqual(detail["counts"]["total"], 2)
        self.assertEqual(detail["counts"]["failed"], 1)
        by_id = {m["id"]: m for m in detail["media"]}
        self.assertIn(failed.id, by_id)
        self.assertEqual(by_id[failed.id]["status"], "failed")

    def test_deleting_tombstone_never_counts_or_lists(self):
        self._media("ready.jpg", "ready")
        gone = self._media("gone.jpg", "deleting")
        listed = self.client.get(
            "/api/admin/galleries", headers=self.h).get_json()
        gallery = listed["galleries"][0]
        self.assertEqual(gallery["media_count"], 1)
        self.assertEqual(gallery["counts"]["total"], 1)
        self.assertEqual(gallery["counts"]["non_deliverable"], 0)
        detail = self.client.get(
            f"/api/admin/galleries/{self.g['id']}/media",
            headers=self.h).get_json()
        self.assertEqual([m["filename"] for m in detail["media"]],
                         ["ready.jpg"])
        self.assertNotIn(gone.id, [m["id"] for m in detail["media"]])

        self._event_media("ready.jpg", "ready")
        self._event_media("gone.jpg", "deleting")
        events = self.client.get(
            "/api/admin/events", headers=self.eh).get_json()["events"][0]
        self.assertEqual(events["photo_count"], 1)
        self.assertEqual(events["counts"]["total"], 1)
        detail = self.client.get(
            f"/api/admin/events/{self.ev['id']}/media",
            headers=self.eh).get_json()
        self.assertEqual(detail["counts"]["total"], 1)
        self.assertEqual([m["filename"] for m in detail["media"]],
                         ["ready.jpg"])

    def test_stale_writers_cannot_flip_tombstone(self):
        proc = self._media("race.jpg", "processing")
        self.store.update_fields(
            "media", proc.id, {"status": "deleting"},
            expected={"status": "processing"})
        gallery = self.store.get_gallery(self.g["id"])
        self.assertFalse(self.mod._mark_failed_media(
            gallery, proc, "content does not match"))
        self.assertEqual(self.store.get_media(proc.id).status, "deleting")
        self.assertEqual(
            self.mod._failed_reupload_entries(gallery, []), [])
        stale = GalleryMedia(id=proc.id, gallery_id=self.g["id"],
                             filename=proc.filename, status="ready")
        self.assertFalse(self.mod._save_fields("media", stale, "status"))
        self.assertEqual(self.store.get_media(proc.id).status, "deleting")

    def test_complete_and_refresh_after_delete_gallery(self):
        proc = self._media("uploading.jpg", "processing")
        resp = self.client.delete(
            f"/api/admin/gallery-media/{proc.id}", headers=self.h)
        self.assertEqual(resp.status_code, 200, resp.get_json())
        # PUT lands after delete; complete must discard, not save.
        self.s3.objects[proc.s3_key] = (make_photo_bytes(), "image/jpeg")
        resp = self.client.post(
            f"/api/admin/galleries/{self.g['id']}/media/complete",
            json={"media_ids": [proc.id]}, headers=self.h)
        self.assertEqual(resp.status_code, 400, resp.get_json())
        self.assertIn("deleted", resp.get_json()["errors"][0])
        self.assertIsNone(self.store.get_media(proc.id))
        self.assertEqual(resp.get_json()["counts"]["total"], 0)
        resp = self.client.post(
            f"/api/admin/galleries/{self.g['id']}/media/"
            f"{proc.id}/refresh-upload",
            json={"client_index": 0}, headers=self.h)
        self.assertEqual(resp.status_code, 404, resp.get_json())

    def test_complete_deleting_tombstone_gallery_and_event(self):
        proc = self._media("tomb.jpg", "deleting")
        resp = self.client.post(
            f"/api/admin/galleries/{self.g['id']}/media/complete",
            json={"media_ids": [proc.id]}, headers=self.h)
        self.assertEqual(resp.status_code, 400, resp.get_json())
        self.assertEqual(resp.get_json()["media"], [])
        self.assertEqual(
            self.store.get_media(proc.id).status, "deleting")
        resp = self.client.post(
            f"/api/admin/galleries/{self.g['id']}/media/"
            f"{proc.id}/refresh-upload",
            json={"client_index": 0}, headers=self.h)
        self.assertEqual(resp.status_code, 409, resp.get_json())

        ev = self._event_media("tomb.jpg", "deleting")
        resp = self.client.post(
            f"/api/admin/events/{self.ev['id']}/media/complete",
            json={"media_ids": [ev.id]}, headers=self.eh)
        self.assertEqual(resp.status_code, 400, resp.get_json())
        self.assertEqual(resp.get_json()["media"], [])
        self.assertEqual(
            self.store.get_event_media(ev.id).status, "deleting")

    def test_complete_and_refresh_after_delete_event(self):
        proc = self._event_media("uploading.jpg", "processing")
        resp = self.client.delete(
            f"/api/admin/event-media/{proc.id}", headers=self.eh)
        self.assertEqual(resp.status_code, 200, resp.get_json())
        self.s3.objects[proc.s3_key] = (make_photo_bytes(), "image/jpeg")
        resp = self.client.post(
            f"/api/admin/events/{self.ev['id']}/media/complete",
            json={"media_ids": [proc.id]}, headers=self.eh)
        self.assertEqual(resp.status_code, 400, resp.get_json())
        self.assertIn("deleted", resp.get_json()["errors"][0])
        self.assertIsNone(self.store.get_event_media(proc.id))
        resp = self.client.post(
            f"/api/admin/events/{self.ev['id']}/media/"
            f"{proc.id}/refresh-upload",
            json={"client_index": 0}, headers=self.eh)
        self.assertEqual(resp.status_code, 404, resp.get_json())

    def test_s3_trigger_no_record_cleans_landed_original(self):
        media_id = "a" * 32
        key = (f"originals/galleries/shareef/{media_id}-late.jpg")
        keys = [key,
                f"previews/galleries/shareef/{media_id}-late-preview.jpg",
                f"previews/galleries/shareef/{media_id}-late-full.jpg",
                f"previews/galleries/shareef/{media_id}-late-thumb.jpg",
                f"previews/galleries/shareef/{media_id}-late-poster.jpg"]
        for k in keys:
            self.s3.objects[k] = (make_photo_bytes(), "image/jpeg")
        with mock.patch.object(
                derivative_handler, "get_store",
                return_value=self.store):
            result = derivative_handler.derivative_handler(
                {"Records": [{"s3": {"object": {"key": key}}}]}, None)
        self.assertEqual(result["results"][0]["status"],
                         "ignored-no-record")
        for k in keys:
            self.assertNotIn(k, self.s3.objects)

    def test_event_s3_trigger_no_record_cleans_landed_original(self):
        media_id = "b" * 32
        slug = self.ev["slug"]
        keys = [f"snapfind/events/{slug}/originals/{media_id}-late.jpg",
                f"snapfind/events/{slug}/previews/{media_id}-late-preview.jpg",
                f"snapfind/events/{slug}/full/{media_id}-late-full.jpg"]
        for k in keys:
            self.s3.objects[k] = (make_photo_bytes(), "image/jpeg")
        result = events_service.process_event_object(self.store, keys[0])
        self.assertEqual(result["status"], "ignored-no-record")
        for k in keys:
            self.assertNotIn(k, self.s3.objects)

    def test_bulk_delete_processing_uploading_failed(self):
        self._media("ready.jpg", "ready")
        items = [self._media("p.jpg", "processing"),
                 self._media("u.jpg", "uploaded"),
                 self._media("f.jpg", "failed")]
        resp = self.client.post(
            f"/api/admin/galleries/{self.g['id']}/media/bulk",
            json={"action": "delete",
                  "media_ids": [m.id for m in items]},
            headers=self.h)
        self.assertEqual(resp.status_code, 200, resp.get_json())
        self.assertEqual(resp.get_json()["counts"]["total"], 1)
        self.assertEqual(resp.get_json()["counts"]["non_deliverable"], 0)
        for m in items:
            self.assertIsNone(self.store.get_media(m.id))
            self.assertNotIn(m.s3_key, self.s3.objects)


# Reuse harness only; do not re-run GalleryCountsTest cases here.
for _name in list(vars(GalleryCountsTest)):
    if _name.startswith("test_") and _name not in vars(PhantomDeleteTest):
        setattr(PhantomDeleteTest, _name,
                unittest.skip("covered in test_gallery_counts")(
                    lambda self: None))

del GalleryCountsTest


if __name__ == "__main__":
    unittest.main()
