"""Photos-busy zero-photos root cause (live 1 Jan 2027, PR #156).

PR #156 introduced DynamoDB BatchGetItem for the media page fetch,
but ApiFunction IAM (template.yaml DynamoMediaEventMedia) had no
dynamodb:BatchGetItem. Every non-empty admin/guest media page hit
AccessDenied, was caught as photos_busy 503, frontend retried, and
zero photos loaded while counts (Query, permitted) showed fine.

Pinned: template grants BatchGetItem; store falls back to permitted
GetItem on AccessDenied; endpoint degrades to light rows (tiles
render/open) if the page fetch still fails; reserved-word light
fields are aliased; 503 carries retry_after.
"""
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
from store import DynamoStore, GalleryMedia, MemoryStore, set_store_for_tests  # noqa: E402
from test_moments_lambda import FakeS3  # noqa: E402


class AccessDenied(Exception):
    response = {"Error": {"Code": "AccessDeniedException",
                          "Message": "not authorized to perform: "
                                     "dynamodb:BatchGetItem"}}


class TemplateIamTest(unittest.TestCase):
    def test_api_function_grants_batch_get_item(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "template.yaml")) as fh:
            template = fh.read()
        api = template.split("DynamoMediaEventMedia", 1)[1].split(
            "DynamoEvents", 1)[0]
        self.assertIn("dynamodb:BatchGetItem", api)
        self.assertIn("dynamodb:GetItem", api)


class BatchGetAccessDeniedFallbackTest(unittest.TestCase):
    def test_falls_back_to_get_item_order_preserved(self):
        gets = []

        class FakeClient:
            def batch_get_item(self, RequestItems):
                raise AccessDenied()

        class FakeTable:
            class meta:
                client = FakeClient()

            def get_item(self, Key):
                gets.append(Key["id"])
                if Key["id"] == "missing":
                    return {}
                return {"Item": {"id": Key["id"], "gallery_id": "g",
                                 "filename": f"{Key['id']}.jpg",
                                 "status": "ready"}}

        store = DynamoStore.__new__(DynamoStore)
        store.table_names = {"media": "moments-media"}
        store._tables = {"media": FakeTable()}
        store._resource = None
        rows = store.get_media_many(["b", "a", "missing", "b"])
        self.assertEqual([r.id for r in rows], ["b", "a"])
        self.assertEqual(sorted(gets), ["a", "b", "missing"])

    def test_non_access_denied_still_raises(self):
        class FakeClient:
            def batch_get_item(self, RequestItems):
                raise RuntimeError("boom")

        class FakeTable:
            class meta:
                client = FakeClient()

        store = DynamoStore.__new__(DynamoStore)
        store.table_names = {"media": "moments-media"}
        store._tables = {"media": FakeTable()}
        store._resource = None
        with self.assertRaises(RuntimeError):
            store.get_media_many(["a"])

    def test_reserved_word_projection_aliased(self):
        captured = {}

        class FakeTable:
            def query(self, **kwargs):
                captured.update(kwargs)
                return {"Items": []}

        store = DynamoStore.__new__(DynamoStore)
        store.table_names = {"media": "moments-media"}
        store._tables = {"media": FakeTable()}
        store._resource = None
        store.list_media_by_gallery(
            "g", fields=("status", "folder", "filename"))
        names = captured["ExpressionAttributeNames"]
        self.assertEqual(sorted(names.values()),
                         ["created_at", "filename", "folder",
                          "gallery_id", "id", "sort_order", "status"])
        # No raw reserved word in the expression itself.
        self.assertNotIn("status", captured["ProjectionExpression"])


class EndpointDegradeTest(unittest.TestCase):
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
        self._real_presign = gallery_s3.presigned_url
        gallery_s3.presigned_url = (
            lambda key, **kw: f"https://s3.test/{key}" if key else None)
        self.client = self.app.test_client()
        resp = self.client.post("/api/auth/login", json={
            "email": "admin@test.local", "password": "admin-pass-123"})
        self.h = {"Authorization": f"Bearer {resp.get_json()['token']}"}
        g = self.client.post("/api/admin/galleries",
                             json={"name": "PAVAN I MEGHANA"},
                             headers=self.h)
        self.g = g.get_json()["gallery"]
        for n in range(1, 1750):
            self.store.put_media(GalleryMedia(
                gallery_id=self.g["id"], filename=f"DKN_{n}.jpg",
                status="processing" if n > 1721 else "ready",
                folder="WEDDING", wm_state_version=1, wm_printed=True,
                s3_key=f"originals/p{n}.jpg",
                s3_preview_key=f"previews/p{n}.jpg",
                s3_full_key=f"previews/p{n}-full.jpg",
                s3_thumb_key=f"previews/p{n}-thumb.jpg",
                width=1200, height=900, size_bytes=2_000_000))

    def tearDown(self):
        gallery_s3.presigned_url = self._real_presign
        gallery_s3.set_client_for_tests(None)

    def _get(self, query="?limit=200"):
        return self.client.get(
            f"/api/admin/galleries/{self.g['id']}/media{query}",
            headers=self.h)

    def test_batch_denied_first_page_still_loads_1749(self):
        real_many = self.store.get_media_many

        def denied(ids):
            raise AccessDenied()
        self.store.get_media_many = denied
        try:
            resp = self._get()
        finally:
            self.store.get_media_many = real_many
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(len(data["media"]), 200)
        self.assertEqual(data["pagination"]["total"], 1749)
        self.assertEqual(data["counts"]["ready"], 1721)
        self.assertEqual(data["counts"]["processing"], 28)
        ready = [m for m in data["media"] if m["status"] == "ready"]
        self.assertTrue(ready and all(
            m["display_url"] and m["thumb_url"] for m in ready))

    def test_guest_page_degrades_not_503(self):
        self.client.put(f"/api/admin/galleries/{self.g['id']}/passcode",
                        json={"passcode": "4021"}, headers=self.h)
        token = self.client.post(
            f"/api/gallery/{self.g['slug']}/unlock",
            json={"passcode": "4021"}).get_json()["token"]
        real_many = self.store.get_media_many
        self.store.get_media_many = lambda ids: (_ for _ in ()).throw(
            AccessDenied())
        try:
            resp = self.client.get(
                f"/api/gallery/{self.g['slug']}/media?limit=200",
                headers={"Authorization": f"Bearer {token}"})
        finally:
            self.store.get_media_many = real_many
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(data["pagination"]["total"], 1721)
        self.assertTrue(all(m["display_url"] for m in data["media"]))

    def test_scan_failure_503_has_retry_after(self):
        real_list = self.store.list_media_by_gallery

        def boom(gallery_id, fields=None):
            raise RuntimeError("ProvisionedThroughputExceeded")
        self.store.list_media_by_gallery = boom
        try:
            resp = self._get()
        finally:
            self.store.list_media_by_gallery = real_list
        self.assertEqual(resp.status_code, 503)
        self.assertEqual(resp.get_json()["code"], "photos_busy")
        self.assertEqual(resp.get_json()["retry_after"], 5)
        self.assertEqual(resp.headers.get("Retry-After"), "5")


if __name__ == "__main__":
    unittest.main()
