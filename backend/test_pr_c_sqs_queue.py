"""PR-C: SQS consumer dual parsing + ReportBatchItemFailures.

No cutover: direct S3 events keep the old behaviour (transient
re-raises for Lambda async retry); SQS-wrapped S3 events return
batchItemFailures with only the failed messageId. Permanent /
already-ready / deleting worker results succeed at queue level.
ZIP/purge/reprocess direct-invoke paths are untouched.
"""
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import derivative_handler  # noqa: E402


def _s3_body(key):
    return json.dumps({"Records": [
        {"s3": {"object": {"key": key}}}]})


def _sqs_event(*messages):
    return {"Records": [
        {"messageId": mid, "eventSource": "aws:sqs", "body": body}
        for mid, body in messages]}


class SqsConsumerTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(
            derivative_handler, "get_store", return_value=object())
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_sqs_success_returns_no_failures(self):
        with mock.patch.object(
                derivative_handler, "_process_s3_key",
                return_value={"status": "ready"}) as proc:
            out = derivative_handler.derivative_handler(
                _sqs_event(("m1", _s3_body(
                    "originals/galleries/a/1-x.jpg"))), None)
        self.assertEqual(out, {"batchItemFailures": []})
        proc.assert_called_once()

    def test_sqs_transient_fails_only_that_message(self):
        def flaky(store, key):
            if "bad" in key:
                raise RuntimeError("transient S3 throttle")
            return {"key": key, "status": "ready"}

        with mock.patch.object(
                derivative_handler, "_process_s3_key",
                side_effect=flaky):
            out = derivative_handler.derivative_handler(
                _sqs_event(
                    ("good", _s3_body("originals/g/1-ok.jpg")),
                    ("bad", _s3_body("originals/g/2-bad.jpg")),
                    ("good2", _s3_body(
                        "snapfind/events/e/originals/3-ok.jpg"))),
                None)
        self.assertEqual(
            out, {"batchItemFailures": [{"itemIdentifier": "bad"}]})

    def test_sqs_permanent_and_idempotent_succeed(self):
        for status in ("failed", "already-ready",
                       "ignored-deleting", "ignored-no-record"):
            with mock.patch.object(
                    derivative_handler, "_process_s3_key",
                    return_value={"status": status}):
                out = derivative_handler.derivative_handler(
                    _sqs_event(("m1", _s3_body(
                        "originals/g/1-x.jpg"))), None)
            self.assertEqual(out, {"batchItemFailures": []}, status)

    def test_sqs_malformed_body_goes_to_dlq_path(self):
        out = derivative_handler.derivative_handler(
            _sqs_event(("m1", "not-json")), None)
        self.assertEqual(
            out, {"batchItemFailures": [{"itemIdentifier": "m1"}]})

    def test_sqs_s3_test_event_succeeds(self):
        body = json.dumps({"Service": "Amazon S3",
                           "Event": "s3:TestEvent"})
        out = derivative_handler.derivative_handler(
            _sqs_event(("m1", body)), None)
        self.assertEqual(out, {"batchItemFailures": []})

    def test_sqs_key_is_unquoted(self):
        with mock.patch.object(
                derivative_handler, "_process_s3_key",
                return_value={"status": "ready"}) as proc:
            derivative_handler.derivative_handler(
                _sqs_event(("m1", _s3_body(
                    "originals/g/1-my+photo%20x.jpg"))), None)
        self.assertEqual(proc.call_args[0][1],
                         "originals/g/1-my photo x.jpg")

    def test_direct_s3_event_unchanged(self):
        event = {"Records": [{"s3": {"object": {
            "key": "originals/g/1-x.jpg"}}}]}
        with mock.patch.object(
                derivative_handler, "_process_s3_key",
                return_value={"status": "ready"}):
            out = derivative_handler.derivative_handler(event, None)
        self.assertEqual(out, {"results": [{"status": "ready"}]})

    def test_direct_s3_transient_still_raises(self):
        event = {"Records": [{"s3": {"object": {
            "key": "originals/g/1-x.jpg"}}}]}
        with mock.patch.object(
                derivative_handler, "_process_s3_key",
                side_effect=RuntimeError("transient")):
            with self.assertRaises(RuntimeError):
                derivative_handler.derivative_handler(event, None)

    def test_zip_direct_invoke_untouched(self):
        with mock.patch.object(
                derivative_handler.zip_export, "build_zip",
                return_value={"status": "zip-built"}) as build:
            out = derivative_handler.derivative_handler(
                {"zip_export": {"gallery_id": "g1"}}, None)
        self.assertEqual(out, {"status": "zip-built"})
        build.assert_called_once()

    def test_transient_retry_budget_not_multiplied_by_sqs(self):
        # Worker attempts<3 gate + SQS maxReceiveCount=3 must give
        # at most 3 worker executions total, not 3x3: attempts are
        # persisted on the row, deliveries 1-2 fail the message,
        # delivery 3 marks failed and succeeds at queue level
        # (message deleted, no DLQ, original kept).
        import types
        media_id = "a" * 32
        item = types.SimpleNamespace(
            id=media_id, gallery_id="g1", status="uploaded",
            media_type="photo", processing_attempts=0,
            filename="x.jpg", folder="",
            s3_key="originals/galleries/a/%s-x.jpg" % media_id,
            s3_preview_key="previews/x-preview.jpg",
            s3_full_key="previews/x-full.jpg", s3_thumb_key=None,
            content_sha256="", perceptual_hash="")
        gallery = types.SimpleNamespace(
            id="g1", cover_media_id=None, admin_id="u1",
            reupload_json="[]", reupload_dismissed_json="[]")

        class FakeStore:
            def get_media(self, mid):
                return item

            def get_gallery(self, gid):
                return gallery

            def get_user(self, uid):
                return None

            def update_fields(self, table, rid, fields,
                              expected=None):
                if table == "media":
                    for k, v in fields.items():
                        setattr(item, k, v)
                return True

        store = FakeStore()
        event = _sqs_event(("m1", _s3_body(item.s3_key)))
        with mock.patch.object(
                derivative_handler, "get_store",
                return_value=store), mock.patch.object(
                derivative_handler.gallery_s3,
                "generate_derivatives",
                side_effect=RuntimeError("transient throttle")
                ) as gen:
            outs = [derivative_handler.derivative_handler(
                        event, None) for _ in range(3)]
        self.assertEqual(outs[0], {"batchItemFailures": [
            {"itemIdentifier": "m1"}]})
        self.assertEqual(outs[1], {"batchItemFailures": [
            {"itemIdentifier": "m1"}]})
        self.assertEqual(outs[2], {"batchItemFailures": []})
        self.assertEqual(gen.call_count, 3)
        self.assertEqual(item.processing_attempts, 3)
        self.assertEqual(item.status, "failed")


if __name__ == "__main__":
    unittest.main()
