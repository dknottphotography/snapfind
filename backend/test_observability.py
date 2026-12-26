"""Always-on error handling / monitoring tests (local, no AWS)."""
import contextlib
import io
import json
import os
import sys
import unittest

os.environ["MOMENTS_DB"] = "memory"
os.environ["S3_BUCKET"] = "dknott-moments-media"
os.environ["AWS_REGION"] = "ap-southeast-2"
os.environ["AWS_ACCESS_KEY_ID"] = "test-key"
os.environ["AWS_SECRET_ACCESS_KEY"] = "test-secret"
os.environ["ADMIN_EMAIL"] = "admin@test.local"
os.environ["ADMIN_PASSWORD"] = "admin-pass-123"
os.environ["JWT_SECRET"] = "test-jwt-secret"

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gallery_s3  # noqa: E402
from observability import sanitize_text  # noqa: E402
from store import MemoryStore, set_store_for_tests  # noqa: E402


class FakeS3:
    objects = {}


class ObservabilityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import app as app_module
        cls.mod = app_module
        cls.app = app_module.app

    def setUp(self):
        self.store = MemoryStore()
        set_store_for_tests(self.store)
        gallery_s3.set_client_for_tests(FakeS3())
        self.mod._readiness_cache.update(at=0.0, payload=None, status=200)
        self.client = self.app.test_client()

    def tearDown(self):
        gallery_s3.set_client_for_tests(None)
        self.mod._readiness_cache.update(at=0.0, payload=None, status=200)

    def _capture(self, fn):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            result = fn()
        records = []
        for line in out.getvalue().splitlines():
            try:
                records.append(json.loads(line))
            except ValueError:
                pass
        return result, records

    def test_sanitize_removes_credentials_and_email(self):
        text = sanitize_text(
            "Bearer abc.def user@example.com "
            "https://x.test/a?X-Amz-Signature=secret&token=abc")
        self.assertNotIn("abc.def", text)
        self.assertNotIn("user@example.com", text)
        self.assertNotIn("secret", text)
        self.assertIn("[redacted", text)

    def test_error_envelope_and_request_id_correlation(self):
        resp = self.client.get(
            "/api/does-not-exist",
            headers={"X-Request-Id": "test-request-123"})
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(resp.headers["X-Request-Id"], "test-request-123")
        self.assertEqual(resp.get_json(), {
            "error": "Not found.",
            "code": "not_found",
            "request_id": "test-request-123",
        })

    def test_unhandled_exception_is_generic_and_logged(self):
        class BrokenStore(MemoryStore):
            def get_gallery_by_slug(self, slug):
                raise RuntimeError("database exploded for user@example.com")

        set_store_for_tests(BrokenStore())
        resp, records = self._capture(
            lambda: self.client.get("/api/gallery/anything"))
        self.assertEqual(resp.status_code, 500)
        body = resp.get_json()
        self.assertEqual(body["code"], "internal_error")
        self.assertNotIn("exploded", body["error"])
        errors = [r for r in records
                  if r.get("event") == "api_unhandled_exception"]
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0]["request_id"], body["request_id"])
        self.assertNotIn("user@example.com", json.dumps(errors[0]))

    def test_client_error_report_sanitised_and_query_stripped(self):
        resp, records = self._capture(lambda: self.client.post(
            "/api/client-errors",
            json={
                "type": "react_render_error",
                "message": "Crash for user@example.com",
                "stack": "at x Bearer abc.def",
                "path": "/admin?gallery=secret-slug",
                "component": "Admin",
                "status": 500,
                "request_id": "client-req-1",
            }))
        self.assertEqual(resp.status_code, 202)
        reports = [r for r in records if r.get("event") == "client_error"]
        self.assertEqual(len(reports), 1)
        report = reports[0]
        self.assertEqual(report["path"], "/admin")
        self.assertEqual(report["report_type"], "react_render_error")
        self.assertNotIn("user@example.com", json.dumps(report))
        self.assertNotIn("secret-slug", json.dumps(report))

    def test_client_error_body_cap(self):
        resp = self.client.post(
            "/api/client-errors",
            data="x" * 9000, content_type="application/json")
        self.assertEqual(resp.status_code, 413)
        self.assertEqual(resp.get_json()["code"], "payload_too_large")

    def test_health_live_and_ready(self):
        live = self.client.get("/api/health/live")
        self.assertEqual(live.status_code, 200)
        self.assertEqual(live.get_json()["status"], "ok")
        ready = self.client.get("/api/health/ready")
        self.assertEqual(ready.status_code, 200, ready.get_json())
        self.assertEqual(ready.get_json()["checks"], {
            "database": "ok", "gallery_storage": "ok"})

    def test_health_ready_degraded_without_detail_leak(self):
        original = gallery_s3.health_check
        gallery_s3.health_check = lambda: False
        try:
            resp, records = self._capture(
                lambda: self.client.get("/api/health/ready"))
        finally:
            gallery_s3.health_check = original
        self.assertEqual(resp.status_code, 503)
        self.assertEqual(resp.get_json()["status"], "degraded")
        self.assertEqual(
            resp.get_json()["checks"]["gallery_storage"], "error")
        self.assertNotIn("dknott-moments-media", resp.get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
