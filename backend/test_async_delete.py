"""Async fast delete: tombstone + 202, DerivativeFunction purge,
idempotent repeat, progress endpoint, parallel S3/Dynamo batches.
Memory store + FakeS3, no AWS."""
import json
import os
import sys
import types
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

import events_service  # noqa: E402
import gallery_s3  # noqa: E402
import purge_service  # noqa: E402
from store import (EventMedia, GalleryMedia, MemoryStore,  # noqa: E402
                   set_store_for_tests)
from test_events import FakeRekognition  # noqa: E402
from test_moments_lambda import FakeS3  # noqa: E402


class _FakeLambda:
    """Captures async invokes instead of running the purge, so the
    test can assert the tombstone state between 202 and purge."""
    def __init__(self):
        self.invokes = []

    def client(self, service, region_name=None, **kwargs):
        outer = self

        class C:
            def invoke(self, FunctionName, InvocationType, Payload):
                outer.invokes.append(json.loads(Payload.decode()))
                return {"StatusCode": 202}
        return C()


class AsyncDeleteTest(unittest.TestCase):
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
        self.fake_lambda = _FakeLambda()
        self._real_boto3 = sys.modules.get("boto3")
        sys.modules["boto3"] = self.fake_lambda
        os.environ["DERIVATIVE_FUNCTION_NAME"] = "derivative-test"
        self.client = self.app.test_client()
        resp = self.client.post("/api/auth/login", json={
            "email": "admin@test.local", "password": "admin-pass-123"})
        self.h = {"Authorization": f"Bearer {resp.get_json()['token']}"}
        resp = self.client.post("/api/auth/login", json={
            "email": "admin@test.local", "password": "admin-pass-123",
            "product": "events"})
        self.eh = {"Authorization": f"Bearer {resp.get_json()['token']}"}

    def tearDown(self):
        gallery_s3.set_client_for_tests(None)
        events_service.set_rekognition_client_for_tests(None)
        os.environ.pop("DERIVATIVE_FUNCTION_NAME", None)
        if self._real_boto3 is not None:
            sys.modules["boto3"] = self._real_boto3
        else:
            sys.modules.pop("boto3", None)

    def _gallery_with_media(self, count=3):
        g = self.client.post("/api/admin/galleries",
                             json={"name": "Asha Ravi"},
                             headers=self.h).get_json()["gallery"]
        slug = g["slug"]
        for i in range(count):
            folder = "Haldi" if i < 2 else "Wedding"
            m = GalleryMedia(
                gallery_id=g["id"], filename=f"p{i}.jpg", status="ready",
                folder=folder,
                s3_key=f"originals/galleries/{slug}/{folder.lower()}/m{i}-p{i}.jpg",
                s3_preview_key=f"previews/galleries/{slug}/{folder.lower()}/m{i}-p{i}-preview.jpg",
                s3_full_key=f"previews/galleries/{slug}/{folder.lower()}/m{i}-p{i}-full.jpg",
                s3_thumb_key=f"previews/galleries/{slug}/{folder.lower()}/m{i}-p{i}-thumb.jpg")
            self.store.put_media(m)
            for key in (m.s3_key, m.s3_preview_key, m.s3_full_key,
                        m.s3_thumb_key):
                self.s3.objects[key] = (b"x", "image/jpeg")
        return g

    def test_gallery_delete_202_tombstone_then_purge(self):
        g = self._gallery_with_media(3)
        resp = self.client.delete(f"/api/admin/galleries/{g['id']}",
                                  json={"confirm": "Asha Ravi"},
                                  headers=self.h)
        self.assertEqual(resp.status_code, 202, resp.get_json())
        data = resp.get_json()
        self.assertTrue(data["deleting"] and data["queued"])
        self.assertEqual((data["total"], data["remaining"]), (3, 3))
        # Tombstone: row kept for purge, guest-dead, progress visible.
        record = self.store.get_gallery(g["id"])
        self.assertEqual(record.status, "deleting")
        self.assertFalse(record.is_online)
        self.assertEqual(len(self.s3.objects), 12)  # not purged yet
        self.assertEqual(
            self.fake_lambda.invokes[-1]["purge_job"]["kind"], "gallery")
        status = self.client.get(
            f"/api/admin/galleries/{g['id']}/delete-status",
            headers=self.h).get_json()
        self.assertTrue(status["deleting"])
        self.assertEqual(status["remaining"], 3)
        # Idempotent repeat: still 202, re-queues, no error.
        again = self.client.delete(f"/api/admin/galleries/{g['id']}",
                                   json={"confirm": "Asha Ravi"},
                                   headers=self.h)
        self.assertEqual(again.status_code, 202)
        # Worker purge: S3 + rows + tombstone gone.
        from derivative_handler import derivative_handler
        out = derivative_handler(
            {"purge_job": {"kind": "gallery", "id": g["id"]}}, None)
        self.assertTrue(out["deleted"], out)
        self.assertIsNone(self.store.get_gallery(g["id"]))
        self.assertEqual(self.store.list_media_by_gallery(g["id"]), [])
        self.assertEqual(self.s3.objects, {})
        # Progress endpoint + repeat delete after purge: done.
        status = self.client.get(
            f"/api/admin/galleries/{g['id']}/delete-status",
            headers=self.h).get_json()
        self.assertTrue(status["deleted"])
        gone = self.client.delete(f"/api/admin/galleries/{g['id']}",
                                  json={"confirm": "Asha Ravi"},
                                  headers=self.h)
        self.assertEqual(gone.status_code, 200)
        self.assertTrue(gone.get_json()["already_deleted"])

    def test_folder_delete_202_hides_then_purges_only_folder(self):
        g = self._gallery_with_media(3)
        resp = self.client.delete(
            f"/api/admin/galleries/{g['id']}/folder",
            json={"folder": "Haldi", "confirm": "Haldi"}, headers=self.h)
        self.assertEqual(resp.status_code, 202, resp.get_json())
        data = resp.get_json()
        self.assertEqual((data["total"], data["remaining"]), (2, 2))
        self.assertNotIn("Haldi", data["folders"])
        # Hidden instantly from admin media list; Wedding remains.
        media = self.client.get(
            f"/api/admin/galleries/{g['id']}/media",
            headers=self.h).get_json()["media"]
        self.assertEqual([m["folder"] for m in media], ["Wedding"])
        status = self.client.get(
            f"/api/admin/galleries/{g['id']}/delete-status",
            headers=self.h).get_json()
        self.assertEqual(status["folders"][0]["folder"], "Haldi")
        self.assertEqual(status["folders"][0]["remaining"], 2)
        out = purge_service.run_purge_job(
            self.store, {"kind": "folder", "id": g["id"],
                         "folder": "Haldi"})
        self.assertTrue(out["deleted"], out)
        self.assertEqual(out["media_deleted"], 2)
        remaining = self.store.list_media_by_gallery(g["id"])
        self.assertEqual([m.folder for m in remaining], ["Wedding"])
        self.assertEqual(len(self.s3.objects), 4)  # Wedding photo only
        # Repeat folder delete after purge: idempotent 202, zero.
        again = self.client.delete(
            f"/api/admin/galleries/{g['id']}/folder",
            json={"folder": "Haldi", "confirm": "Haldi"}, headers=self.h)
        self.assertEqual(again.status_code, 202)
        self.assertEqual(again.get_json()["total"], 0)

    def test_event_delete_202_tombstone_then_purge(self):
        ev = self.client.post(
            "/api/admin/events",
            json={"name": "Reshma Wedding", "pin_enabled": False},
            headers=self.eh).get_json()["event"]
        slug = ev["slug"]
        self.rek.collections[f"snapfind-{slug}"] = {"f1": "m0"}
        m = EventMedia(
            event_id=ev["id"], filename="p0.jpg", status="ready",
            s3_key=f"snapfind/events/{slug}/originals/m0-p0.jpg",
            s3_preview_key=f"snapfind/events/{slug}/previews/m0-p0-preview.jpg",
            s3_full_key=f"snapfind/events/{slug}/full/m0-p0-full.jpg")
        self.store.put_event_media(m)
        for key in (m.s3_key, m.s3_preview_key, m.s3_full_key):
            self.s3.objects[key] = (b"x", "image/jpeg")
        resp = self.client.delete(f"/api/admin/events/{ev['id']}",
                                  headers=self.eh)
        self.assertEqual(resp.status_code, 202, resp.get_json())
        self.assertTrue(resp.get_json()["queued"])
        record = self.store.get_event(ev["id"])
        self.assertEqual(record.status, "deleting")
        self.assertFalse(record.is_online)
        # Guest-dead immediately.
        self.assertEqual(
            self.client.get(f"/api/events/{slug}").status_code, 410)
        out = purge_service.run_purge_job(
            self.store, {"kind": "event", "id": ev["id"]})
        self.assertTrue(out["deleted"], out)
        self.assertTrue(out["collection_deleted"])
        self.assertIsNone(self.store.get_event(ev["id"]))
        self.assertEqual(self.s3.objects, {})
        self.assertNotIn(f"snapfind-{slug}", self.rek.collections)
        gone = self.client.delete(f"/api/admin/events/{ev['id']}",
                                  headers=self.eh)
        self.assertEqual(gone.status_code, 200)
        self.assertTrue(gone.get_json()["already_deleted"])

    def test_purge_refuses_live_gallery_and_event(self):
        g = self._gallery_with_media(1)
        out = purge_service.purge_gallery(self.store, g["id"])
        self.assertFalse(out["deleted"])
        self.assertIsNotNone(self.store.get_gallery(g["id"]))
        self.assertEqual(len(self.s3.objects), 4)

    def test_parallel_prefix_purge_many_objects(self):
        for i in range(250):
            self.s3.objects[f"originals/galleries/big/m{i}.jpg"] = (
                b"x", "image/jpeg")
        count, ok = gallery_s3.delete_prefix_versions(
            "originals/galleries/big/")
        self.assertTrue(ok)
        self.assertEqual(count, 250)
        self.assertEqual(self.s3.objects, {})

    def test_sweep_finishes_lost_tombstones(self):
        g = self._gallery_with_media(2)
        record = self.store.get_gallery(g["id"])
        record.status = "deleting"
        record.is_online = False
        self.store.put_gallery(record)
        out = purge_service.sweep_deleting(self.store)
        self.assertEqual(len(out), 1)
        self.assertTrue(out[0]["deleted"])
        self.assertIsNone(self.store.get_gallery(g["id"]))

    def test_media_list_cleanup_capped_and_never_500(self):
        # Regression 28 Dec: permanent-failed rows made GET media
        # do sequential S3 deletes -> Lambda timeout -> Server
        # busy, albums 0. Now GET deletes NOTHING inline: rows are
        # excluded immediately, purge queues async (inline only
        # when no DerivativeFunction, i.e. local/tests).
        g = self._gallery_with_media(3)
        for i in range(12):
            self.store.put_media(GalleryMedia(
                gallery_id=g["id"], filename=f"bad{i}.jpg",
                status="failed", folder="WEDDING CAM 1",
                processing_error="Original file is missing from storage",
                s3_key=f"originals/galleries/x/bad{i}.jpg"))
        resp = self.client.get(
            f"/api/admin/galleries/{g['id']}/media", headers=self.h)
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(len(data["media"]), 3)
        self.assertEqual(data["removed_filenames"], [])
        jobs = [i["purge_job"] for i in self.fake_lambda.invokes
                if i.get("purge_job", {}).get("kind") == "failed_media"]
        self.assertEqual(len(jobs), 1)
        self.assertEqual(len(jobs[0]["media_ids"]), 12)
        # Rows still present until worker runs; then purge lands.
        out = purge_service.run_purge_job(self.store, jobs[0])
        self.assertTrue(out["deleted"])
        self.assertEqual(out["media_deleted"], 12)
        resp = self.client.get(
            f"/api/admin/galleries/{g['id']}/media", headers=self.h)
        self.assertEqual(len(resp.get_json()["reupload_files"]), 12)
        # With a DerivativeFunction configured, GET must not purge
        # inline even if the invoke fails: still 200, bad rows
        # excluded from payload but not yet deleted.
        for i in range(5):
            self.store.put_media(GalleryMedia(
                gallery_id=g["id"], filename=f"badx{i}.jpg",
                status="failed", folder="WEDDING CAM 1",
                processing_error="Original file is missing from storage",
                s3_key=f"originals/galleries/x/badx{i}.jpg"))
        os.environ["DERIVATIVE_FUNCTION_NAME"] = "no-such-function"
        try:
            resp = self.client.get(
                f"/api/admin/galleries/{g['id']}/media",
                headers=self.h)
        finally:
            os.environ.pop("DERIVATIVE_FUNCTION_NAME", None)
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(len(data["media"]), 3)
        self.assertEqual(data["removed_filenames"], [])
        remaining = [m for m in
                     self.store.list_media_by_gallery(g["id"])
                     if m.filename.startswith("badx")]
        self.assertEqual(len(remaining), 5)
        # Worker purge then removes them + records re-upload once.
        out = purge_service.run_purge_job(self.store, {
            "kind": "failed_media", "id": g["id"],
            "media_ids": [m.id for m in remaining]})
        self.assertTrue(out["deleted"])
        self.assertEqual(out["media_deleted"], 5)
        self.assertEqual(len(self.store.list_media_by_gallery(g["id"])), 3)
        # delete-status on a live gallery: no deleting, fast path
        st = self.client.get(
            f"/api/admin/galleries/{g['id']}/delete-status",
            headers=self.h)
        self.assertEqual(st.status_code, 200)
        self.assertFalse(st.get_json()["deleting"])

if __name__ == "__main__":
    unittest.main()
