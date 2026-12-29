"""Dismissible gallery re-upload banner.

Dismissal is notice-only: failed rows/originals stay for
Retry/Delete, new or repeat failures show the banner again.
"""
import json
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
from store import (  # noqa: E402
    GalleryMedia, MemoryStore, User, set_store_for_tests)
from test_moments_lambda import FakeS3  # noqa: E402


class ReuploadDismissTest(unittest.TestCase):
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
                             json={"name": "Engagement"}, headers=self.h)
        self.g = g.get_json()["gallery"]

    def tearDown(self):
        gallery_s3.set_client_for_tests(None)

    def add_failed(self, filename, folder="ENGAGEMENT"):
        item = GalleryMedia(
            gallery_id=self.g["id"], filename=filename, status="failed",
            folder=folder, processing_attempts=3,
            processing_error="Could not read this photo",
            s3_key=f"originals/{folder}/{filename}",
            s3_preview_key=f"previews/{filename}",
            s3_full_key=f"full/{filename}")
        self.store.put_media(item)
        self.s3.objects[item.s3_key] = (b"original-bytes", "image/jpeg")
        gallery = self.store.get_gallery(self.g["id"])
        self.mod._remember_reupload(gallery, [item])
        return item

    def entries(self):
        data = self.client.get(
            f"/api/admin/galleries/{self.g['id']}/media",
            headers=self.h).get_json()
        return data["reupload_files"]

    def dismiss(self, entries, headers=None):
        return self.client.post(
            f"/api/admin/galleries/{self.g['id']}/reupload-dismiss",
            json={"entries": entries}, headers=headers or self.h)

    def test_dismiss_persists_and_keeps_failed_original(self):
        item = self.add_failed("DKN_8288.JPG")
        self.assertEqual(self.entries(), [{
            "filename": "DKN_8288.JPG", "folder": "ENGAGEMENT"}])
        resp = self.dismiss(self.entries())
        self.assertEqual(resp.status_code, 200, resp.get_json())
        self.assertEqual(resp.get_json()["reupload_files"], [])
        self.assertEqual(self.entries(), [])
        listed = self.client.get(
            "/api/admin/galleries", headers=self.h).get_json()
        self.assertEqual(listed["galleries"][0]["reupload_files"], [])
        kept = self.store.get_media(item.id)
        self.assertEqual(kept.status, "failed")
        self.assertIn(item.s3_key, self.s3.objects)

    def test_folder_scoped_dismissal(self):
        self.add_failed("engagement.jpg", "ENGAGEMENT")
        self.add_failed("reception.jpg", "RECEPTION")
        resp = self.dismiss([{
            "filename": "engagement.jpg", "folder": "ENGAGEMENT"}])
        self.assertEqual(resp.status_code, 200, resp.get_json())
        self.assertEqual(self.entries(), [{
            "filename": "reception.jpg", "folder": "RECEPTION"}])

    def test_new_and_repeat_failure_reappear(self):
        item = self.add_failed("DKN_8288.JPG")
        self.dismiss(self.entries())
        self.assertEqual(self.entries(), [])
        # A different new failure shows only the new entry.
        self.add_failed("DKN_9999.JPG")
        self.assertEqual(self.entries(), [{
            "filename": "DKN_9999.JPG", "folder": "ENGAGEMENT"}])
        self.dismiss(self.entries())
        # Same filename+folder failing again clears dismissal.
        gallery = self.store.get_gallery(self.g["id"])
        self.mod._mark_failed_media(
            gallery, item, "Could not read this photo")
        self.assertIn({
            "filename": "DKN_8288.JPG", "folder": "ENGAGEMENT"},
            self.entries())

    def test_successful_reupload_clears_notice_and_dismissal(self):
        self.add_failed("DKN_8288.JPG")
        self.dismiss(self.entries())
        gallery = self.store.get_gallery(self.g["id"])
        self.mod._forget_reupload(gallery, "DKN_8288.JPG")
        stored = self.store.get_gallery(self.g["id"])
        self.assertEqual(json.loads(stored.reupload_json), [])
        self.assertEqual(json.loads(stored.reupload_dismissed_json), [])

    def test_cannot_predismiss_future_or_invalid_entries(self):
        resp = self.dismiss([{
            "filename": "future.jpg", "folder": "ENGAGEMENT"}])
        self.assertEqual(resp.status_code, 200, resp.get_json())
        self.assertEqual(resp.get_json()["dismissed"], [])
        self.add_failed("future.jpg")
        self.assertEqual(len(self.entries()), 1)
        bad = self.dismiss([{"filename": "", "folder": "ENGAGEMENT"}])
        self.assertEqual(bad.status_code, 400)

    def test_view_only_and_unauthenticated_cannot_dismiss(self):
        self.add_failed("DKN_8288.JPG")
        other = User(name="Second", email="second@test.local",
                     role="admin", product="moments")
        other.set_password("second-pass-123")
        self.store.put_user(other)
        self.client.patch(
            f"/api/admin/galleries/{self.g['id']}/settings",
            json={"collaborators": [{
                "email": "second@test.local", "role": "view"}]},
            headers=self.h)
        login = self.client.post("/api/auth/login", json={
            "email": "second@test.local", "password": "second-pass-123"})
        view_h = {
            "Authorization": f"Bearer {login.get_json()['token']}"}
        denied = self.dismiss(self.entries(), headers=view_h)
        self.assertEqual(denied.status_code, 403)
        unauth = self.client.post(
            f"/api/admin/galleries/{self.g['id']}/reupload-dismiss",
            json={"entries": self.entries()})
        self.assertIn(unauth.status_code, (401, 403))
        self.assertEqual(len(self.entries()), 1)


if __name__ == "__main__":
    unittest.main()
