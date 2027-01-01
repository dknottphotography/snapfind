"""Large-gallery scale (live 1 Jan 2027): PAVAN I MEGHANA,
1,749 images / 1,721 ready / 28 processing showed only beige
skeleton tiles and nothing opened. Every page request re-read all
full rows + recomputed gallery meta, the frontend blocked on 9
sequential pages before rendering, poll re-fetched all pages every
2.5 s, and logo repair could queue 25 workers PER PAGE.

Fix contract pinned here: light projection scan, full rows +
signing only for the returned page, server-side album filter,
slim cursor pages, gallery-wide repair cap queued on page one
only, retryable 503 shape, blank-URL fallback, guest ready-only.
"""
import os
import sys
import time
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
from store import (DynamoStore, GalleryMedia, MemoryStore,  # noqa: E402
                   set_store_for_tests)
from test_moments_lambda import FakeS3  # noqa: E402

ALBUMS = [("ENGAGEMENT", 316), ("ALANKRITA RESORT", 107),
          ("HALDI", 379), ("MEHENDI", 89), ("SANGEET", 262),
          ("WEDDING", 590), ("GENERAL", 6)]
TOTAL = 1749
ONE_MB = 1024 * 1024


class LargeGalleryScaleTest(unittest.TestCase):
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
        self.sign_count = 0

        def counting_presign(key, **kw):
            if not key:
                return None
            self.sign_count += 1
            return (f"https://dknott-moments-media.s3.amazonaws.com/{key}"
                    f"?X-Amz-Signature={'a' * 600}")
        gallery_s3.presigned_url = counting_presign
        self.client = self.app.test_client()
        resp = self.client.post("/api/auth/login", json={
            "email": "admin@test.local", "password": "admin-pass-123"})
        self.h = {"Authorization": f"Bearer {resp.get_json()['token']}"}
        g = self.client.post("/api/admin/galleries",
                             json={"name": "PAVAN I MEGHANA"},
                             headers=self.h)
        self.g = g.get_json()["gallery"]
        self._seed(ALBUMS, processing_tail=28)

    def tearDown(self):
        gallery_s3.presigned_url = self._real_presign
        gallery_s3.set_client_for_tests(None)
        os.environ.pop("DERIVATIVE_FUNCTION_NAME", None)

    def _seed(self, albums, processing_tail=0, stale=False):
        n = 0
        total = sum(c for _f, c in albums)
        for folder, count in albums:
            for _i in range(count):
                n += 1
                self.store.put_media(GalleryMedia(
                    gallery_id=self.g["id"],
                    filename=f"DKN_{1000 + n}.jpg",
                    status=("processing" if n > total - processing_tail
                            else "ready"),
                    folder=folder,
                    # Truthful printed state: no repair unless the
                    # test explicitly seeds stale legacy rows.
                    wm_state_version=0 if stale else 1,
                    wm_printed=not stale,
                    s3_key=f"originals/galleries/big/p{n}.jpg",
                    s3_preview_key=f"previews/galleries/big/p{n}.jpg",
                    s3_full_key=f"previews/galleries/big/p{n}-full.jpg",
                    s3_thumb_key=f"previews/galleries/big/p{n}-thumb.jpg",
                    width=1200, height=900, size_bytes=2_000_000))

    def _get(self, query=""):
        return self.client.get(
            f"/api/admin/galleries/{self.g['id']}/media{query}",
            headers=self.h)

    def _walk(self, query=""):
        ids, cursor, pages, last = [], None, 0, None
        while True:
            sep = "&" if query else "?"
            q = query + sep + "limit=200" + (
                f"&cursor={cursor}" if cursor else "")
            resp = self._get(q)
            self.assertEqual(resp.status_code, 200)
            self.assertLess(len(resp.data), ONE_MB)
            last = resp.get_json()
            ids.extend(m["id"] for m in last["media"])
            pages += 1
            cursor = last["pagination"]["next_cursor"]
            if not cursor:
                return ids, pages, last

    def test_1749_page_one_counts_urls_and_bounds(self):
        # Record projection + batch-fetch sizes: page one must not
        # read/sign all 1,749 full rows.
        list_calls, batch_sizes = [], []
        real_list = self.store.list_media_by_gallery
        real_many = self.store.get_media_many

        def spy_list(gallery_id, fields=None):
            list_calls.append(fields)
            return real_list(gallery_id, fields=fields)

        def spy_many(ids):
            batch_sizes.append(len(list(ids)))
            return real_many(ids)
        self.store.list_media_by_gallery = spy_list
        self.store.get_media_many = spy_many
        try:
            start = time.time()
            resp = self._get("?limit=200")
            elapsed = time.time() - start
        finally:
            self.store.list_media_by_gallery = real_list
            self.store.get_media_many = real_many
        self.assertEqual(resp.status_code, 200)
        self.assertLess(len(resp.data), ONE_MB)
        self.assertLess(elapsed, 5)
        data = resp.get_json()
        self.assertEqual(len(data["media"]), 200)
        self.assertEqual(data["pagination"]["total"], TOTAL)
        self.assertTrue(data["pagination"]["has_more"])
        counts = data["counts"]
        self.assertEqual(
            (counts["total"], counts["ready"], counts["processing"]),
            (1749, 1721, 28))
        self.assertEqual(counts["folders"], dict(ALBUMS))
        for m in data["media"]:
            if m["status"] == "ready":
                self.assertTrue(m["thumb_url"], m["filename"])
                self.assertTrue(m["display_url"], m["filename"])
        # Light projection used; full fetch + signing page-bounded
        # (200 page rows x <=4 URLs + 1 cover, never 1,749 rows).
        self.assertTrue(list_calls and all(list_calls))
        self.assertEqual(batch_sizes, [200])
        self.assertLessEqual(self.sign_count, 200 * 4 + 1)

    def test_1749_walk_unique_and_cursor_pages_slim(self):
        ids, pages, last = self._walk()
        self.assertEqual((len(ids), len(set(ids)), pages),
                         (TOTAL, TOTAL, 9))
        self.assertEqual(last["counts"]["total"], TOTAL)
        # Cursor pages carry media+pagination+counts only: no
        # gallery meta / PIN displays recomputed per page.
        self.assertNotIn("gallery", last)
        self.assertNotIn("pin_display", last)
        self.assertNotIn("reupload_files", last)

    def test_album_filter_server_side_counts_gallery_wide(self):
        ids, pages, last = self._walk("?folder=wedding")
        self.assertEqual((len(ids), pages), (590, 3))
        self.assertEqual(last["pagination"]["total"], 590)
        self.assertEqual(last["counts"]["total"], TOTAL)
        self.assertEqual(last["counts"]["folders"], dict(ALBUMS))
        resp = self._get("?folder=GENERAL&limit=200")
        data = resp.get_json()
        self.assertEqual(len(data["media"]), 6)
        self.assertTrue(all(m["folder"] == "GENERAL"
                            for m in data["media"]))
        resp = self._get("?folder=NOPE&limit=200")
        data = resp.get_json()
        self.assertEqual((len(data["media"]),
                          data["pagination"]["total"]), (0, 0))
        self.assertEqual(data["counts"]["total"], TOTAL)

    def test_5000_page_bounded(self):
        self.store._data["media"].clear()
        self._seed([("Wedding", 3000), ("Haldi", 2000)])
        start = time.time()
        resp = self._get("?limit=200")
        self.assertLess(time.time() - start, 5)
        self.assertEqual(resp.status_code, 200)
        self.assertLess(len(resp.data), ONE_MB)
        data = resp.get_json()
        self.assertEqual(data["pagination"]["total"], 5000)
        self.assertEqual(data["counts"]["folders"],
                         {"Wedding": 3000, "Haldi": 2000})
        ids, pages, _last = self._walk("?folder=Haldi")
        self.assertEqual((len(ids), pages), (2000, 10))

    def test_missing_full_row_falls_back_to_preview_not_blank(self):
        real_many = self.store.get_media_many
        dropped = {}

        def dropping_many(ids):
            rows = real_many(ids)
            ready = [r for r in rows if r.status == "ready"]
            if ready and "id" not in dropped:
                dropped["id"] = ready[-1].id
                return [r for r in rows if r.id != dropped["id"]]
            return rows
        self.store.get_media_many = dropping_many
        try:
            data = self._get("?limit=200").get_json()
        finally:
            self.store.get_media_many = real_many
        row = next(m for m in data["media"] if m["id"] == dropped["id"])
        self.assertTrue(row["display_url"])
        self.assertTrue(row["thumb_url"])

    def test_throttled_scan_retryable_503_shape(self):
        real_list = self.store.list_media_by_gallery

        def boom(gallery_id, fields=None):
            raise RuntimeError("ProvisionedThroughputExceeded")
        self.store.list_media_by_gallery = boom
        try:
            resp = self._get("?limit=200")
        finally:
            self.store.list_media_by_gallery = real_list
        self.assertEqual(resp.status_code, 503)
        self.assertEqual(resp.get_json()["code"], "photos_busy")
        self.assertEqual(resp.headers.get("Retry-After"), "5")

    def test_repair_cap_gallery_wide_first_page_only(self):
        # Legacy stale rows everywhere + 10 already processing:
        # exactly 15 repairs queue (25 cap gallery-wide), and the
        # cursor page queues nothing more.
        self.store._data["media"].clear()
        self._seed(ALBUMS, processing_tail=10, stale=True)
        os.environ["DERIVATIVE_FUNCTION_NAME"] = "derivative-test"
        invoked = []
        real_invoke = self.mod._invoke_derivative
        real_exists = gallery_s3.object_exists
        self.mod._invoke_derivative = (
            lambda ids: invoked.extend(ids) or {})
        gallery_s3.object_exists = lambda key: True
        try:
            resp = self._get("?limit=200")
            self.assertEqual(resp.status_code, 200)
            cursor = resp.get_json()["pagination"]["next_cursor"]
            resp2 = self._get(f"?limit=200&cursor={cursor}")
            self.assertEqual(resp2.status_code, 200)
        finally:
            self.mod._invoke_derivative = real_invoke
            gallery_s3.object_exists = real_exists
        self.assertEqual(len(invoked), 15)
        self.assertEqual(len(set(invoked)), 15)
        processing = [m for m in self.store._data["media"].values()
                      if m.status == "processing"]
        self.assertEqual(len(processing), 25)

    def test_repair_blocked_when_in_flight_at_cap(self):
        # Screenshot state: 28 processing already > 25 cap, so a
        # list load queues zero additional repair workers.
        self.store._data["media"].clear()
        self._seed(ALBUMS, processing_tail=28, stale=True)
        os.environ["DERIVATIVE_FUNCTION_NAME"] = "derivative-test"
        invoked = []
        real_invoke = self.mod._invoke_derivative
        real_exists = gallery_s3.object_exists
        self.mod._invoke_derivative = (
            lambda ids: invoked.extend(ids) or {})
        gallery_s3.object_exists = lambda key: True
        try:
            self.assertEqual(self._get("?limit=200").status_code, 200)
        finally:
            self.mod._invoke_derivative = real_invoke
            gallery_s3.object_exists = real_exists
        self.assertEqual(invoked, [])

    def test_guest_ready_only_and_album_filter(self):
        self.client.put(f"/api/admin/galleries/{self.g['id']}/passcode",
                        json={"passcode": "4021"}, headers=self.h)
        token = self.client.post(
            f"/api/gallery/{self.g['slug']}/unlock",
            json={"passcode": "4021"}).get_json()["token"]
        gh = {"Authorization": f"Bearer {token}"}
        resp = self.client.get(
            f"/api/gallery/{self.g['slug']}/media?limit=200", headers=gh)
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(data["pagination"]["total"], 1721)
        self.assertTrue(all(m["status"] == "ready"
                            for m in data["media"]))
        self.assertNotIn("clean_url", str(data["media"][0]))
        # 28 processing sit in GENERAL tail? No: seed order ends
        # with GENERAL(6) after WEDDING, so processing = last 6
        # GENERAL + 22 WEDDING; guest WEDDING = 590-22.
        resp = self.client.get(
            f"/api/gallery/{self.g['slug']}/media"
            "?limit=200&folder=WEDDING", headers=gh)
        data = resp.get_json()
        self.assertEqual(data["pagination"]["total"], 568)
        self.assertTrue(all(m["folder"] == "WEDDING"
                            for m in data["media"]))

    def test_galleries_list_uses_light_projection(self):
        list_calls = []
        real_list = self.store.list_media_by_gallery

        def spy_list(gallery_id, fields=None):
            list_calls.append(fields)
            return real_list(gallery_id, fields=fields)
        self.store.list_media_by_gallery = spy_list
        try:
            resp = self.client.get("/api/admin/galleries", headers=self.h)
        finally:
            self.store.list_media_by_gallery = real_list
        self.assertEqual(resp.status_code, 200)
        galleries = resp.get_json()["galleries"]
        mine = next(g for g in galleries if g["id"] == self.g["id"])
        self.assertEqual(mine["media_count"], TOTAL)
        self.assertEqual(mine["counts"]["processing"], 28)
        self.assertTrue(list_calls and all(list_calls))


class BatchGetRetryTest(unittest.TestCase):
    def test_unprocessed_keys_retried_order_preserved(self):
        calls = []

        class FakeClient:
            def batch_get_item(self, RequestItems):
                keys = list(RequestItems.values())[0]["Keys"]
                calls.append([k["id"] for k in keys])
                if len(calls) == 1:
                    return {
                        "Responses": {"moments-media": [
                            {"id": "b", "gallery_id": "g",
                             "filename": "b.jpg"}]},
                        "UnprocessedKeys": {"moments-media": {
                            "Keys": [{"id": "a"}]}}}
                return {"Responses": {"moments-media": [
                    {"id": "a", "gallery_id": "g",
                     "filename": "a.jpg"}]},
                    "UnprocessedKeys": {}}

        class FakeTable:
            class meta:
                client = FakeClient()

        store = DynamoStore.__new__(DynamoStore)
        store.table_names = {"media": "moments-media"}
        store._tables = {"media": FakeTable()}
        store._resource = None
        rows = store.get_media_many(["a", "b", "missing", "a"])
        self.assertEqual([r.id for r in rows], ["a", "b"])
        self.assertEqual(calls[0], ["a", "b", "missing"])


if __name__ == "__main__":
    unittest.main()
