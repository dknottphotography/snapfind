"""PR-D: SQS enqueue for reprocess/repair + stuck sweeper.

Queue set -> one custom message per photo (MaximumConcurrency
caps workers). Queue unset -> direct invoke fallback. Sweeper
requeues stale landed rows bounded/cooldown, never deletes.
No S3 notification cutover (PR-E); ZIP/purge/reindex direct.
"""
import json
import os
import sys
import unittest
from datetime import datetime, timedelta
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
from store import (CoupleGallery, Event, EventMedia, GalleryMedia,  # noqa: E402
                   MemoryStore)


def _sqs_event(body, mid="m1"):
    return {"Records": [{"messageId": mid,
                         "eventSource": "aws:sqs",
                         "body": json.dumps(body)}]}


class EnqueueTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import app as app_module
        cls.mod = app_module

    def test_queue_url_routes_to_sqs_not_direct_invoke(self):
        sent = []

        class FakeSqs:
            def send_message(self, QueueUrl, MessageBody):
                sent.append((QueueUrl, json.loads(MessageBody)))

        with mock.patch.dict(os.environ, {
                "DERIVATIVE_QUEUE_URL": "https://sqs/q",
                "DERIVATIVE_FUNCTION_NAME": "fn"}), \
                mock.patch.object(self.mod, "_get_sqs_client",
                                  return_value=FakeSqs()), \
                mock.patch.object(self.mod, "_invoke_derivative") as inv:
            failures = self.mod._enqueue_derivative(["a", "b"])
        self.assertEqual(failures, {})
        inv.assert_not_called()
        self.assertEqual(sent, [
            ("https://sqs/q", {"type": "reprocess_media",
                               "media_id": "a", "force": True}),
            ("https://sqs/q", {"type": "reprocess_media",
                               "media_id": "b", "force": True})])

    def test_no_queue_url_falls_back_to_direct_invoke(self):
        env = dict(os.environ)
        env.pop("DERIVATIVE_QUEUE_URL", None)
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(
                    self.mod, "_invoke_derivative",
                    return_value={}) as inv:
            self.assertEqual(self.mod._enqueue_derivative(["a"]), {})
        inv.assert_called_once_with(["a"])

    def test_queue_send_failure_is_per_photo(self):
        class FakeSqs:
            def send_message(self, QueueUrl, MessageBody):
                if '"bad"' in MessageBody:
                    raise RuntimeError("sqs throttle")

        with mock.patch.dict(os.environ, {
                "DERIVATIVE_QUEUE_URL": "https://sqs/q"}), \
                mock.patch.object(self.mod, "_get_sqs_client",
                                  return_value=FakeSqs()):
            failures = self.mod._enqueue_derivative(["ok", "bad"])
        self.assertEqual(list(failures), ["bad"])


class CustomMessageTest(unittest.TestCase):
    def test_custom_reprocess_message_force(self):
        store = MemoryStore()
        item = GalleryMedia(gallery_id="g1", filename="x.jpg",
                            status="ready",
                            s3_key="originals/g/x.jpg")
        store.put_media(item)
        with mock.patch.object(
                derivative_handler, "get_store",
                return_value=store), mock.patch.object(
                derivative_handler, "_process_gallery_media",
                return_value={"status": "ready"}) as proc:
            out = derivative_handler.derivative_handler(
                _sqs_event({"type": "reprocess_media",
                            "media_id": item.id, "force": True}), None)
        self.assertEqual(out, {"batchItemFailures": []})
        self.assertTrue(proc.call_args.kwargs["force"])

    def test_custom_event_message_uses_s3_key_path(self):
        store = MemoryStore()
        item = EventMedia(event_id="e1", filename="x.jpg",
                          status="uploaded",
                          s3_key="snapfind/events/e/originals/x.jpg")
        store.put_event_media(item)
        with mock.patch.object(
                derivative_handler, "get_store",
                return_value=store), mock.patch.object(
                derivative_handler, "_process_s3_key",
                return_value={"status": "ready"}) as proc:
            out = derivative_handler.derivative_handler(
                _sqs_event({"type": "event_media",
                            "event_id": "e1",
                            "media_id": item.id}), None)
        self.assertEqual(out, {"batchItemFailures": []})
        proc.assert_called_once_with(store, item.s3_key)

    def test_unknown_custom_message_fails_to_dlq(self):
        with mock.patch.object(
                derivative_handler, "get_store",
                return_value=MemoryStore()):
            out = derivative_handler.derivative_handler(
                _sqs_event({"type": "nope"}), None)
        self.assertEqual(out, {"batchItemFailures": [
            {"itemIdentifier": "m1"}]})

    def test_sweeper_dispatch_before_expiry(self):
        event = {"sweeper": True, "source": "aws.events",
                 "detail-type": "Scheduled Event"}
        with mock.patch.object(
                derivative_handler, "get_store",
                return_value=MemoryStore()), mock.patch.object(
                derivative_handler, "run_sweeper",
                return_value={"requeued": 0}) as sweep, \
                mock.patch.object(
                    derivative_handler.events_service,
                    "expire_events") as expire:
            out = derivative_handler.derivative_handler(event, None)
        self.assertEqual(out, {"sweeper": {"requeued": 0}})
        sweep.assert_called_once()
        expire.assert_not_called()


class SweeperTest(unittest.TestCase):
    def setUp(self):
        self.store = MemoryStore()
        self.now = datetime(2027, 1, 2, 12, 0, 0)
        gallery = CoupleGallery(name="A", slug="a", admin_id="u1")
        self.store.put_gallery(gallery)
        self.gallery = gallery
        event = Event(name="E", slug="e", admin_id="u1",
                      expires_at="2027-03-01T00:00:00")
        self.store.put_event(event)
        self.event = event
        self.sent = []
        env = mock.patch.dict(os.environ, {
            "DERIVATIVE_QUEUE_URL": "https://sqs/q"})
        env.start()
        self.addCleanup(env.stop)
        send = mock.patch.object(
            derivative_handler, "_send_queue_message",
            side_effect=lambda payload: self.sent.append(payload))
        send.start()
        self.addCleanup(send.stop)
        exists = mock.patch.object(
            derivative_handler.gallery_s3, "object_exists",
            return_value=True)
        exists.start()
        self.addCleanup(exists.stop)

    def _media(self, minutes_old, status="uploaded", queued=None):
        item = GalleryMedia(
            gallery_id=self.gallery.id, filename="x.jpg",
            status=status, s3_key="originals/g/%s.jpg" % id(object()),
            created_at=(self.now
                        - timedelta(minutes=minutes_old)).isoformat(),
            reprocess_queued_at=queued)
        self.store.put_media(item)
        return item

    def test_requeues_stale_gallery_and_event_only_landed(self):
        stale = self._media(30)
        fresh = self._media(5)
        cooldown = self._media(
            60, status="processing",
            queued=(self.now - timedelta(minutes=5)).isoformat())
        ready = self._media(60, status="ready")
        ev = EventMedia(
            event_id=self.event.id, filename="e.jpg",
            status="processing",
            s3_key="snapfind/events/e/originals/e.jpg",
            created_at=(self.now - timedelta(minutes=20)).isoformat())
        self.store.put_event_media(ev)
        out = derivative_handler.run_sweeper(self.store, now=self.now)
        self.assertEqual(out["requeued"], 2)
        self.assertEqual({p["type"] for p in self.sent},
                         {"reprocess_media", "event_media"})
        self.assertEqual(self.store.get_media(stale.id).status,
                         "processing")
        self.assertTrue(
            self.store.get_media(stale.id).reprocess_queued_at)
        self.assertEqual(self.store.get_media(fresh.id).status,
                         "uploaded")
        self.assertEqual(self.store.get_media(ready.id).status,
                         "ready")
        self.assertIsNotNone(self.store.get_media(cooldown.id))

    def test_missing_original_never_deleted_or_claimed(self):
        item = self._media(30)
        with mock.patch.object(
                derivative_handler.gallery_s3, "object_exists",
                return_value=False):
            out = derivative_handler.run_sweeper(
                self.store, now=self.now)
        self.assertEqual(out["requeued"], 0)
        self.assertEqual(out["skipped_missing_original"], 1)
        kept = self.store.get_media(item.id)
        self.assertIsNotNone(kept)
        self.assertEqual(kept.status, "uploaded")
        self.assertIsNone(kept.reprocess_queued_at)

    def test_bounded_50_per_run_oldest_first(self):
        items = [self._media(100 - i) for i in range(60)]
        out = derivative_handler.run_sweeper(self.store, now=self.now)
        self.assertEqual(out["requeued"], 50)
        self.assertEqual(len(self.sent), 50)
        sent_ids = {p["media_id"] for p in self.sent}
        self.assertIn(items[0].id, sent_ids)
        self.assertNotIn(items[-1].id, sent_ids)

    def test_enqueue_failure_reverts_claim(self):
        item = self._media(30, status="uploaded")
        with mock.patch.object(
                derivative_handler, "_send_queue_message",
                side_effect=RuntimeError("sqs down")):
            out = derivative_handler.run_sweeper(
                self.store, now=self.now)
        self.assertEqual(out["enqueue_failed"], 1)
        kept = self.store.get_media(item.id)
        self.assertEqual(kept.status, "uploaded")
        self.assertIsNone(kept.reprocess_queued_at)

    def test_no_queue_url_skips_without_claiming(self):
        item = self._media(30)
        env = dict(os.environ)
        env.pop("DERIVATIVE_QUEUE_URL", None)
        with mock.patch.dict(os.environ, env, clear=True):
            out = derivative_handler.run_sweeper(
                self.store, now=self.now)
        self.assertTrue(out["skipped_no_queue"])
        self.assertEqual(self.store.get_media(item.id).status,
                         "uploaded")


if __name__ == "__main__":
    unittest.main()
