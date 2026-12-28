"""Audit Phase 1 (28 Dec 2026): data protection.

C-01/P-03 never auto-delete originals; P-04 safe object_exists;
P-02 transient vs permanent decode; H-01 update_fields REMOVE-only;
P-01 retry storm; P-06 events failure persistence; P-08 per-photo
invoke. Memory store + FakeS3, no AWS.
"""
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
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

import events_service  # noqa: E402
import gallery_s3  # noqa: E402
import purge_service  # noqa: E402
from derivative_handler import derivative_handler  # noqa: E402
from store import (CoupleGallery, Event, EventMedia, GalleryMedia,  # noqa: E402
                   MemoryStore, set_store_for_tests)
from test_moments_lambda import FakeS3  # noqa: E402


class AwsError(Exception):
    def __init__(self, code, status=None):
        super().__init__(code)
        self.response = {"Error": {"Code": code},
                         "ResponseMetadata": {"HTTPStatusCode": status}}


class Phase1AuditTest(unittest.TestCase):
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
                             json={"name": "Phase One"}, headers=self.h)
        self.g = g.get_json()["gallery"]
        os.environ.pop("DERIVATIVE_FUNCTION_NAME", None)

    def tearDown(self):
        gallery_s3.set_client_for_tests(None)
        os.environ.pop("DERIVATIVE_FUNCTION_NAME", None)
        self.mod._lambda_client = None

    def _media(self, filename="p.jpg", status="failed", attempts=0,
               error=None, data=b"not-a-jpeg", created_at=None):
        m = GalleryMedia(
            gallery_id=self.g["id"], filename=filename, status=status,
            folder="Wedding", processing_attempts=attempts,
            processing_error=error,
            s3_key=f"originals/{filename}",
            s3_preview_key=f"previews/{filename}-p.jpg",
            s3_full_key=f"previews/{filename}-f.jpg")
        if created_at:
            m.created_at = created_at
        self.store.put_media(m)
        if data is not None:
            self.s3.objects[m.s3_key] = (data, "image/jpeg")
        return m

    # C-01 ------------------------------------------------------
    def test_permanent_failure_keeps_original_and_row(self):
        m = self._media(status="uploaded")
        out = derivative_handler({"reprocess_media_ids": [m.id]}, None)
        self.assertEqual(out["results"][0]["status"], "failed")
        kept = self.store.get_media(m.id)
        self.assertIsNotNone(kept)
        self.assertEqual(kept.status, "failed")
        self.assertTrue(kept.processing_error)
        self.assertTrue(kept.processing_error_code)
        self.assertIn(m.s3_key, self.s3.objects)

    def test_exhausted_and_invoke_failure_keep_original(self):
        m = self._media(filename="tired.jpg", attempts=3,
                        error="timeout")
        out = purge_service.run_purge_job(self.store, {
            "kind": "failed_media", "id": self.g["id"],
            "media_ids": [m.id]})
        self.assertEqual(out["media_deleted"], 0)
        self.assertIsNotNone(self.store.get_media(m.id))
        self.assertIn(m.s3_key, self.s3.objects)
        # Invoke failure at queue time: kept, retryable.
        good = self._media(filename="good.jpg", status="failed",
                           error="timeout", data=b"\xff\xd8\xff\xe0x")
        os.environ["DERIVATIVE_FUNCTION_NAME"] = "fn"
        with mock.patch.object(
                self.mod, "_invoke_derivative",
                side_effect=RuntimeError("throttled")):
            r = self.client.post(
                f"/api/admin/gallery-media/{good.id}/reprocess",
                headers=self.h)
        self.assertEqual(r.status_code, 422)
        kept = self.store.get_media(good.id)
        self.assertEqual(kept.status, "failed")
        self.assertIn(good.s3_key, self.s3.objects)
        # Queueing never pre-increments attempts (P-01).
        self.assertEqual(kept.processing_attempts, 0)

    # P-04 ------------------------------------------------------
    def test_object_exists_transient_raises_404_false(self):
        class Head:
            def __init__(self, exc):
                self.exc = exc

            def head_object(self, Bucket, Key):
                raise self.exc

        for exc, expect_raise in (
                (AwsError("404", 404), False),
                (AwsError("NoSuchKey", 404), False),
                (AwsError("SlowDown", 503), True),
                (AwsError("AccessDenied", 403), True),
                (TimeoutError("read timeout"), True)):
            gallery_s3.set_client_for_tests(Head(exc))
            if expect_raise:
                with self.assertRaises(Exception):
                    gallery_s3.object_exists("originals/x.jpg")
            else:
                self.assertFalse(
                    gallery_s3.object_exists("originals/x.jpg"))
        gallery_s3.set_client_for_tests(self.s3)

    def test_transient_object_check_never_deletes(self):
        m = self._media(filename="healthy.jpg", status="failed",
                        error="timeout", data=b"\xff\xd8\xff\xe0x")
        with mock.patch.object(
                gallery_s3, "object_exists",
                side_effect=AwsError("SlowDown", 503)):
            r = self.client.post(
                f"/api/admin/gallery-media/{m.id}/reprocess",
                headers=self.h)
        self.assertEqual(r.status_code, 422)
        self.assertIn("temporary", r.get_json()["error"])
        kept = self.store.get_media(m.id)
        self.assertIsNotNone(kept)
        self.assertIn(m.s3_key, self.s3.objects)

    # P-02 ------------------------------------------------------
    def test_decode_classification(self):
        with self.assertRaises(gallery_s3.GalleryStorageError) as ctx:
            gallery_s3.make_photo_derivatives(b"garbage", "white")
        self.assertTrue(ctx.exception.permanent)
        self.assertTrue(gallery_s3.is_permanent_error(ctx.exception))
        for boom in (MemoryError("oom"), OSError("io")):
            with mock.patch(
                    "gallery_s3.open_image_checked", side_effect=boom):
                with self.assertRaises(
                        gallery_s3.GalleryStorageError) as ctx:
                    gallery_s3.make_photo_derivatives(
                        b"\xff\xd8\xff\xe0" + b"x" * 100, "white")
            self.assertFalse(ctx.exception.permanent)
            self.assertFalse(
                gallery_s3.is_permanent_error(ctx.exception))

    # H-01 ------------------------------------------------------
    def test_update_fields_remove_only_no_values(self):
        from store import DynamoStore
        captured = {}

        class FakeTable:
            def update_item(self, **kwargs):
                captured.update(kwargs)
                return {}

        store = DynamoStore.__new__(DynamoStore)
        store._table = lambda kind: FakeTable()
        store._retry_throttled = lambda fn: fn()
        self.assertTrue(store.update_fields(
            "galleries", "g1", {"cover_media_id": None}))
        self.assertNotIn("ExpressionAttributeValues", captured)
        self.assertIn("REMOVE", captured["UpdateExpression"])

    def test_update_fields_remove_only_moto_botocore(self):
        # H-01 real path: moto DynamoDB + boto3 param validation,
        # not MemoryStore/FakeTable. Clearing cover_media_id to
        # None is REMOVE-only and must not send
        # ExpressionAttributeValues=None/{}.
        try:
            import boto3
            from moto import mock_aws
        except ImportError:
            self.skipTest("moto not installed")
        from store import DynamoStore
        with mock_aws():
            client = boto3.client(
                "dynamodb", region_name="ap-southeast-2")
            client.create_table(
                TableName="moments-galleries",
                KeySchema=[{"AttributeName": "id",
                            "KeyType": "HASH"}],
                AttributeDefinitions=[{"AttributeName": "id",
                                       "AttributeType": "S"}],
                BillingMode="PAY_PER_REQUEST")
            table = boto3.resource(
                "dynamodb",
                region_name="ap-southeast-2").Table(
                    "moments-galleries")
            table.put_item(Item={"id": "g1",
                                 "cover_media_id": "m1",
                                 "name": "Keep"})
            store = DynamoStore()
            self.assertTrue(store.update_fields(
                "galleries", "g1", {"cover_media_id": None}))
            item = table.get_item(Key={"id": "g1"})["Item"]
            self.assertNotIn("cover_media_id", item)
            self.assertEqual(item["name"], "Keep")

    # P-01 ------------------------------------------------------
    def test_fresh_uploaded_not_requeued_stale_is(self):
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        fresh = self._media(filename="fresh.jpg", status="uploaded",
                            data=b"\xff\xd8\xff\xe0x",
                            created_at=now.isoformat())
        stale = self._media(
            filename="stale.jpg", status="uploaded",
            data=b"\xff\xd8\xff\xe0x",
            created_at=(now - timedelta(minutes=30)).isoformat())
        # Sync fallback would fail decode; queue selection is what
        # matters: only stale is processed.
        r = self.client.post(
            f"/api/admin/galleries/{self.g['id']}/media/reprocess-failed",
            headers=self.h, json={"folder": "Wedding"})
        self.assertEqual(r.get_json()["processed"], 1)
        self.assertEqual(
            self.store.get_media(fresh.id).status, "uploaded")
        self.assertEqual(
            self.store.get_media(fresh.id).processing_attempts, 0)
        self.assertNotEqual(
            self.store.get_media(stale.id).status, "uploaded")

    # P-08 ------------------------------------------------------
    def test_invoke_partial_failure_others_queued(self):
        ids = ["a" * 32, "b" * 32, "c" * 32]
        calls = []

        class FakeLambda:
            def invoke(self, FunctionName, InvocationType, Payload):
                import json as _json
                mid = _json.loads(Payload)["reprocess_media_ids"][0]
                calls.append(mid)
                if mid == ids[1]:
                    raise RuntimeError("throttled")
                return {}

        self.mod._lambda_client = FakeLambda()
        os.environ["DERIVATIVE_FUNCTION_NAME"] = "fn"
        failures = self.mod._invoke_derivative(ids)
        self.assertEqual(calls, ids)
        self.assertEqual(list(failures), [ids[1]])

    # P-06 ------------------------------------------------------
    def test_event_derivative_failure_persisted_and_reraised(self):
        event = Event(name="E", slug="e-test", admin_id="a1")
        self.store.put_event(event)
        media = EventMedia(event_id=event.id, filename="e.jpg",
                           status="uploaded")
        media.__dict__.update(events_service.build_event_keys(
            media.id, "e.jpg", event.slug))
        self.store.put_event_media(media)
        self.s3.objects[media.s3_key] = (b"not-a-jpeg", "image/jpeg")
        # Permanent (magic mismatch): persisted failed, original kept.
        out = events_service.process_event_object(
            self.store, media.s3_key)
        self.assertEqual(out["status"], "failed")
        kept = self.store.get_event_media(media.id)
        self.assertEqual(kept.status, "failed")
        self.assertTrue(kept.processing_error)
        self.assertIn(media.s3_key, self.s3.objects)
        # Transient: re-raised for Lambda retry, attempts counted.
        media2 = EventMedia(event_id=event.id, filename="e2.jpg",
                            status="uploaded")
        media2.__dict__.update(events_service.build_event_keys(
            media2.id, "e2.jpg", event.slug))
        self.store.put_event_media(media2)
        self.s3.objects[media2.s3_key] = (b"\xff\xd8\xff\xe0x",
                                          "image/jpeg")
        with mock.patch.object(
                events_service, "process_event_media",
                side_effect=RuntimeError("s3 503")):
            with self.assertRaises(RuntimeError):
                events_service.process_event_object(
                    self.store, media2.s3_key)
        kept2 = self.store.get_event_media(media2.id)
        self.assertEqual(kept2.processing_attempts, 1)
        self.assertIn(media2.s3_key, self.s3.objects)

    # PR #120 review fixes --------------------------------------
    def test_review_rate_limit_not_oversize_and_no_such_bucket_raises(self):
        # Bare "limit" (rate/request limit) is transient, not oversize.
        for msg in ("Rate limit exceeded", "request limit reached",
                    "TooManyRequests: limit"):
            exc = RuntimeError(msg)
            self.assertEqual(gallery_s3.error_code_for(exc), "transient")
            self.assertFalse(gallery_s3.is_permanent_error(exc))
        # Real size limits stay permanent oversize.
        for msg in ("photo is over the 100 MB limit.",
                    "video is over the 2 GB limit."):
            exc = RuntimeError(msg)
            self.assertEqual(gallery_s3.error_code_for(exc), "oversize")
            self.assertTrue(gallery_s3.is_permanent_error(exc))
        # NoSuchBucket = bucket misconfig, must re-raise, not "missing".
        class Head:
            def head_object(self, Bucket, Key):
                raise AwsError("NoSuchBucket", 404)
        gallery_s3.set_client_for_tests(Head())
        with self.assertRaises(Exception):
            gallery_s3.object_exists("originals/x.jpg")
        gallery_s3.set_client_for_tests(self.s3)


if __name__ == "__main__":
    unittest.main()
