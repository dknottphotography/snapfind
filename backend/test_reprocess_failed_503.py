"""reprocess-failed 503 (live 1 Jan 2027): full-gallery read on
every auto-retry call throttled the gallery GSI while logo-repair
batches + 2.5s polling wrote. Light projection selection, bounded
fetch retry, per-row queue failures, repair in-flight cap.
Memory store + FakeS3, no AWS."""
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
from store import (DynamoStore, GalleryMedia, MemoryStore,  # noqa: E402
                   set_store_for_tests)
from test_moments_lambda import FakeS3  # noqa: E402


class ReprocessFailed503Test(unittest.TestCase):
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
                             json={"name": "Retry Gallery"}, headers=self.h)
        self.g = g.get_json()["gallery"]
        self.url = (f"/api/admin/galleries/{self.g['id']}"
                    "/media/reprocess-failed")

    def tearDown(self):
        gallery_s3.set_client_for_tests(None)
        os.environ.pop("DERIVATIVE_FUNCTION_NAME", None)

    def _failed(self, name, **kw):
        m = GalleryMedia(gallery_id=self.g["id"], filename=name,
                         status="failed", folder="Wedding",
                         processing_error="timeout",
                         s3_key=f"originals/{name}",
                         s3_preview_key=f"previews/{name}",
                         s3_full_key=f"full/{name}", **kw)
        self.store.put_media(m)
        self.s3.objects[m.s3_key] = (b"x", "image/jpeg")
        return m

    def test_no_failed_rows_is_200_processed_zero(self):
        r = self.client.post(self.url, headers=self.h, json={})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(r.get_json()["processed"], 0)
        self.assertEqual(r.get_json()["failed_total"], 0)

    def test_fetch_throttle_retries_then_succeeds(self):
        self._failed("a.jpg")
        real = self.store.list_media_by_gallery
        calls = []

        def flaky(gid, fields=None):
            calls.append(fields)
            if len(calls) < 3:
                raise Exception("ProvisionedThroughputExceededException")
            return real(gid, fields=fields)

        self.store.list_media_by_gallery = flaky
        try:
            r = self.client.post(self.url, headers=self.h, json={})
        finally:
            self.store.list_media_by_gallery = real
        self.assertIn(r.status_code, (200, 202), r.get_json())
        self.assertEqual(len(calls), 3)
        # Selection used the light projection, not full rows.
        self.assertIn("status", calls[0])
        self.assertNotIn("s3_key", calls[0])

    def test_fetch_always_throttled_is_retryable_503(self):
        self._failed("a.jpg")

        def boom(gid, fields=None):
            raise Exception("ProvisionedThroughputExceededException")

        real = self.store.list_media_by_gallery
        self.store.list_media_by_gallery = boom
        try:
            r = self.client.post(self.url, headers=self.h, json={})
        finally:
            self.store.list_media_by_gallery = real
        self.assertEqual(r.status_code, 503)
        self.assertEqual(r.get_json()["code"], "photos_busy")
        self.assertEqual(r.headers.get("Retry-After"), "5")
        self.assertIn("retry", r.get_json()["error"])

    def test_async_queue_202_manual_off_wins(self):
        m = self._failed("off.jpg", logo_override="none",
                         wm_apply=False)
        invoked = []
        real = self.mod._invoke_derivative
        self.mod._invoke_derivative = lambda ids: invoked.extend(ids) or {}
        os.environ["DERIVATIVE_FUNCTION_NAME"] = "derivative-fn"
        try:
            r = self.client.post(self.url, headers=self.h, json={})
        finally:
            self.mod._invoke_derivative = real
        self.assertEqual(r.status_code, 202, r.get_json())
        self.assertEqual(invoked, [m.id])
        saved = self.store.get_media(m.id)
        self.assertEqual(saved.status, "processing")
        # Manual Logo OFF untouched by reprocess queueing.
        self.assertEqual(saved.logo_override, "none")
        self.assertFalse(saved.wm_apply)

    def test_processing_race_and_deleting_not_requeued(self):
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        busy = GalleryMedia(
            gallery_id=self.g["id"], filename="busy.jpg",
            status="processing", folder="Wedding",
            s3_key="originals/busy.jpg",
            reprocess_queued_at=now.isoformat(),
            created_at=(now - timedelta(hours=2)).isoformat())
        self.store.put_media(busy)
        self.s3.objects[busy.s3_key] = (b"x", "image/jpeg")
        gone = self._failed("gone.jpg")
        # Simulate delete tombstone winning after the light scan:
        # get_media returns deleting for the batch re-fetch.
        real_get = self.store.get_media

        def get(mid):
            row = real_get(mid)
            if row is not None and row.id == gone.id:
                row = GalleryMedia(id=row.id, gallery_id=row.gallery_id,
                                   filename=row.filename,
                                   status="deleting")
            return row

        self.store.get_media = get
        invoked = []
        real = self.mod._invoke_derivative
        self.mod._invoke_derivative = lambda ids: invoked.extend(ids) or {}
        os.environ["DERIVATIVE_FUNCTION_NAME"] = "derivative-fn"
        try:
            r = self.client.post(self.url, headers=self.h, json={})
        finally:
            self.mod._invoke_derivative = real
            self.store.get_media = real_get
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(r.get_json()["processed"], 0)
        self.assertEqual(invoked, [])

    def test_one_row_save_failure_does_not_block_batch(self):
        bad = self._failed("bad.jpg")
        good = self._failed("good.jpg")
        real_save = self.mod._save_fields

        def flaky_save(kind, record, *fields, expected=None):
            if kind == "media" and record.id == bad.id \
                    and "status" in fields:
                raise Exception("ProvisionedThroughputExceededException")
            return real_save(kind, record, *fields, expected=expected)

        invoked = []
        real = self.mod._invoke_derivative
        self.mod._invoke_derivative = lambda ids: invoked.extend(ids) or {}
        self.mod._save_fields = flaky_save
        os.environ["DERIVATIVE_FUNCTION_NAME"] = "derivative-fn"
        try:
            r = self.client.post(self.url, headers=self.h, json={})
        finally:
            self.mod._invoke_derivative = real
            self.mod._save_fields = real_save
        self.assertEqual(r.status_code, 202, r.get_json())
        self.assertEqual(invoked, [good.id])
        failures = r.get_json()["failures"]
        self.assertEqual([f["id"] for f in failures], [bad.id])
        self.assertIn("retry", failures[0]["error"])
        self.assertEqual(self.store.get_media(good.id).status,
                         "processing")

    def test_light_projection_memory_and_dynamo(self):
        m = self._failed("light.jpg")
        rows = self.store.list_media_by_gallery(
            self.g["id"], fields=("filename", "status"))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].status, "failed")
        self.assertIsNone(rows[0].s3_key)  # not projected
        # Stored row untouched by the light copy.
        self.assertEqual(self.store.get_media(m.id).s3_key,
                         "originals/light.jpg")

        captured = {}

        class FakeTable:
            def query(self, **kwargs):
                captured.update(kwargs)
                return {"Items": []}

        class FakeResource:
            def Table(self, name):
                return FakeTable()

        dynamo = DynamoStore(resource=FakeResource())
        dynamo.list_media_by_gallery(self.g["id"],
                                     fields=("filename", "status"))
        self.assertIn("ProjectionExpression", captured)
        self.assertIn("status",
                      captured["ExpressionAttributeNames"].values())
        self.assertNotIn("s3_key",
                         captured["ExpressionAttributeNames"].values())

    def test_repair_in_flight_cap(self):
        gallery = self.store.get_gallery(self.g["id"])
        page = []
        for i in range(25):
            page.append(GalleryMedia(
                gallery_id=self.g["id"], filename=f"p{i}.jpg",
                status="processing", s3_key=f"originals/p{i}.jpg"))
        stale = GalleryMedia(
            gallery_id=self.g["id"], filename="stale.jpg",
            status="ready", wm_state_version=0,
            s3_key="originals/stale.jpg",
            s3_preview_key="previews/stale.jpg",
            s3_full_key="full/stale.jpg")
        self.store.put_media(stale)
        self.s3.objects[stale.s3_key] = (b"x", "image/jpeg")
        invoked = []
        real = self.mod._invoke_derivative
        self.mod._invoke_derivative = lambda ids: invoked.extend(ids) or {}
        os.environ["DERIVATIVE_FUNCTION_NAME"] = "derivative-fn"
        try:
            # 25 already in flight: no top-up, no throttle storm.
            out = self.mod._repair_stale_logo_media(page + [stale],
                                                    gallery)
            self.assertEqual(out, [])
            self.assertEqual(invoked, [])
            # Room for one: exactly one repair queued.
            out = self.mod._repair_stale_logo_media(page[:24] + [stale],
                                                    gallery)
            self.assertEqual([m.id for m in out], [stale.id])
            self.assertEqual(invoked, [stale.id])
        finally:
            self.mod._invoke_derivative = real


if __name__ == "__main__":
    unittest.main()
