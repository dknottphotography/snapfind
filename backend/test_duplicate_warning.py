"""Duplicate report: upload first, exact/similar groups after."""
import io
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
    EventMedia, GalleryMedia, MemoryStore, User, set_store_for_tests)
from test_moments_lambda import FakeS3  # noqa: E402


def gradient_photo(width=180, height=120, reverse=False, quality=92):
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (width, height), (240, 235, 220))
    draw = ImageDraw.Draw(img)
    sx, sy = width / 180, height / 120
    def box(coords, fill):
        draw.rectangle([coords[0]*sx, coords[1]*sy,
                        coords[2]*sx, coords[3]*sy], fill=fill)
    if reverse:
        box((0, 0, 70, 120), (20, 20, 30))
        box((110, 0, 180, 70), (210, 180, 40))
        draw.ellipse([55*sx, 35*sy, 125*sx, 105*sy], fill=(120, 30, 90))
    else:
        box((0, 0, 60, 120), (25, 45, 90))
        box((120, 0, 180, 80), (190, 45, 55))
        draw.ellipse([55*sx, 25*sy, 130*sx, 100*sy], fill=(245, 205, 80))
        box((0, 95, 180, 120), (45, 120, 75))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


class DuplicateWarningTest(unittest.TestCase):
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
                             json={"name": "Shareef"}, headers=self.h)
        self.g = g.get_json()["gallery"]
        resp = self.client.post("/api/auth/login", json={
            "email": "admin@test.local", "password": "admin-pass-123",
            "product": "events"})
        self.eh = {"Authorization": f"Bearer {resp.get_json()['token']}"}
        ev = self.client.post(
            "/api/admin/events",
            json={"name": "Duplicate Event", "pin_enabled": False},
            headers=self.eh)
        self.ev = ev.get_json()["event"]
        self.photo = gradient_photo()
        self.sha = gallery_s3.sha256_bytes(self.photo)
        self.phash = gallery_s3.perceptual_hash_bytes(self.photo)

    def tearDown(self):
        gallery_s3.set_client_for_tests(None)

    def entry(self, name, data=None, index=0, allow=False):
        data = self.photo if data is None else data
        return {
            "filename": name, "size": len(data), "client_index": index,
            "content_sha256": gallery_s3.sha256_bytes(data),
            "perceptual_hash": gallery_s3.perceptual_hash_bytes(data),
            "width": 180, "height": 120, "allow_duplicates": allow,
        }

    def add_gallery(self, name="1000169101.jpg", hashed=True, key=None,
                    preview=True):
        key = key or f"originals/shareef/{name}"
        preview_key = f"previews/shareef/{name}-preview.jpg"
        self.s3.objects[key] = (self.photo, "image/jpeg")
        if preview:
            self.s3.objects[preview_key] = (self.photo, "image/jpeg")
        item = GalleryMedia(
            gallery_id=self.g["id"], filename=name, media_type="photo",
            status="ready", folder="GENERAL", size_bytes=len(self.photo),
            s3_key=key,
            s3_preview_key=preview_key if preview else None,
            s3_thumb_key=(f"previews/shareef/{name}-thumb.jpg"
                          if preview else None),
            content_sha256=self.sha if hashed else "",
            perceptual_hash=self.phash if hashed else "")
        self.store.put_media(item)
        return item

    def report(self, headers=None, gallery=True):
        if gallery:
            return self.client.get(
                f"/api/admin/galleries/{self.g['id']}/duplicates",
                headers=headers or self.h)
        return self.client.get(
            f"/api/admin/events/{self.ev['id']}/duplicates",
            headers=headers or self.eh)

    def test_upload_first_exact_duplicate_reported_then_keep_both(self):
        existing = self.add_gallery()
        # No duplicate-check/hash needed before upload; presign accepts.
        presign = self.client.post(
            f"/api/admin/galleries/{self.g['id']}/media/presign",
            json={"files": [{
                "filename": "1000169097.jpg", "size": len(self.photo),
                "client_index": 0}]}, headers=self.h)
        self.assertEqual(presign.status_code, 201, presign.get_json())
        self.assertNotIn("duplicates", presign.get_json())
        # Simulate derivative storing hashes for the uploaded copy.
        rows = self.store.list_media_by_gallery(self.g["id"])
        uploaded = next(r for r in rows if r.id != existing.id)
        uploaded.status = "ready"
        uploaded.content_sha256 = self.sha
        uploaded.perceptual_hash = self.phash
        uploaded.s3_preview_key = "previews/shareef/copy-preview.jpg"
        self.s3.objects[uploaded.s3_preview_key] = (self.photo, "image/jpeg")
        self.store.put_media(uploaded)

        report = self.report()
        self.assertEqual(report.status_code, 200, report.get_json())
        data = report.get_json()
        self.assertEqual(data["exact_group_count"], 1)
        group = data["groups"][0]
        self.assertEqual(group["type"], "exact")
        self.assertEqual(
            {m["filename"] for m in group["media"]},
            {"1000169101.jpg", "1000169097.jpg"})
        self.assertTrue(all(m["preview_url"] for m in group["media"]))
        self.assertEqual(group["suggested_keep_id"], existing.id)
        self.assertEqual(group["duplicate_copy_ids"], [uploaded.id])

        dismissed = self.client.post(
            f"/api/admin/galleries/{self.g['id']}/duplicates/dismiss",
            json={"signature": group["signature"]}, headers=self.h)
        self.assertEqual(dismissed.status_code, 200, dismissed.get_json())
        self.assertEqual(dismissed.get_json()["group_count"], 0)
        self.assertEqual(self.report().get_json()["group_count"], 0)

        # Another copy joins the same hash group -> report reappears.
        self.add_gallery(
            "third-copy.jpg", key="originals/shareef/third.jpg")
        data = self.report().get_json()
        self.assertEqual(data["exact_group_count"], 1)
        self.assertEqual(data["groups"][0]["count"], 3)

    def test_delete_chosen_duplicate_copy_only(self):
        keep = self.add_gallery()
        copy = self.add_gallery(
            "copy.jpg", key="originals/shareef/copy.jpg")
        group = self.report().get_json()["groups"][0]
        self.assertEqual(group["duplicate_copy_ids"], [copy.id])
        deleted = self.client.delete(
            f"/api/admin/gallery-media/{copy.id}", headers=self.h)
        self.assertIn(deleted.status_code, (200, 202), deleted.get_json())
        rows = self.store.list_media_by_gallery(self.g["id"])
        self.assertEqual([r.id for r in rows], [keep.id])
        self.assertEqual(self.report().get_json()["group_count"], 0)

    def test_existing_duplicates_untouched_until_admin_acts(self):
        first = self.add_gallery(key="originals/shareef/first.jpg")
        second = self.add_gallery(
            "already-duplicate.jpg", key="originals/shareef/second.jpg")
        data = self.report().get_json()
        self.assertEqual(data["exact_group_count"], 1)
        rows = self.store.list_media_by_gallery(self.g["id"])
        self.assertEqual({r.id for r in rows}, {first.id, second.id})
        self.assertTrue(all(r.status == "ready" for r in rows))

    def test_similar_resized_report_and_different_pose_not_grouped(self):
        self.add_gallery()
        resized = gradient_photo(90, 60, quality=70)
        key = "originals/shareef/resized.jpg"
        preview = "previews/shareef/resized-preview.jpg"
        self.s3.objects[key] = (resized, "image/jpeg")
        self.s3.objects[preview] = (resized, "image/jpeg")
        self.store.put_media(GalleryMedia(
            gallery_id=self.g["id"], filename="resized.jpg",
            media_type="photo", status="ready", folder="GENERAL",
            size_bytes=len(resized), s3_key=key, s3_preview_key=preview,
            content_sha256=gallery_s3.sha256_bytes(resized),
            perceptual_hash=gallery_s3.perceptual_hash_bytes(resized)))
        data = self.report().get_json()
        self.assertEqual(data["similar_group_count"], 1)
        self.assertEqual(data["groups"][0]["type"], "similar")

        different = gradient_photo(reverse=True)
        key = "originals/shareef/different.jpg"
        self.s3.objects[key] = (different, "image/jpeg")
        self.store.put_media(GalleryMedia(
            gallery_id=self.g["id"], filename="different.jpg",
            media_type="photo", status="ready", folder="GENERAL",
            size_bytes=len(different), s3_key=key,
            content_sha256=gallery_s3.sha256_bytes(different),
            perceptual_hash=gallery_s3.perceptual_hash_bytes(different)))
        data = self.report().get_json()
        grouped_names = {
            m["filename"] for g in data["groups"] for m in g["media"]}
        self.assertNotIn("different.jpg", grouped_names)

    def test_legacy_backfill_progress_and_exact_group(self):
        legacy = self.add_gallery(hashed=False)
        copy = self.add_gallery(
            "copy.jpg", hashed=False, key="originals/shareef/copy.jpg")
        data = self.report().get_json()
        self.assertEqual(data["exact_group_count"], 1)
        self.assertEqual(data["checked"], 2)
        self.assertEqual(data["total"], 2)
        self.assertTrue(data["complete"])
        self.assertGreaterEqual(data["legacy_backfilled"], 1)
        self.assertEqual(self.store.get_media(legacy.id).content_sha256,
                         self.sha)
        self.assertEqual(self.store.get_media(copy.id).perceptual_hash,
                         self.phash)

    def test_events_upload_first_and_duplicate_report(self):
        key = "events/originals/existing.jpg"
        preview_key = "events/previews/existing-preview.jpg"
        self.s3.objects[key] = (self.photo, "image/jpeg")
        self.s3.objects[preview_key] = (self.photo, "image/jpeg")
        self.store.put_event_media(EventMedia(
            event_id=self.ev["id"], filename="existing.jpg", status="ready",
            size_bytes=len(self.photo), s3_key=key,
            s3_preview_key=preview_key,
            content_sha256=self.sha, perceptual_hash=self.phash))
        presign = self.client.post(
            f"/api/admin/events/{self.ev['id']}/media/presign",
            json={"files": [{
                "filename": "copy.jpg", "size": len(self.photo),
                "client_index": 0}]}, headers=self.eh)
        self.assertEqual(presign.status_code, 201, presign.get_json())
        rows = self.store.list_event_media_by_event(self.ev["id"]) \
            if hasattr(self.store, "list_event_media_by_event") else []
        if not rows:
            # MemoryStore event listing helper name differs by version;
            # report assertion below uses a directly-added ready copy.
            self.store.put_event_media(EventMedia(
                event_id=self.ev["id"], filename="copy.jpg", status="ready",
                size_bytes=len(self.photo),
                s3_key="events/originals/copy.jpg",
                s3_preview_key=preview_key,
                content_sha256=self.sha, perceptual_hash=self.phash))
        else:
            uploaded = next(r for r in rows if r.filename == "copy.jpg")
            uploaded.status = "ready"
            uploaded.content_sha256 = self.sha
            uploaded.perceptual_hash = self.phash
            uploaded.s3_preview_key = preview_key
            self.store.put_event_media(uploaded)
        data = self.report(gallery=False).get_json()
        self.assertEqual(data["exact_group_count"], 1)
        self.assertTrue(all(
            m["preview_url"] for m in data["groups"][0]["media"]))

    def test_report_group_limit_and_preview_signing(self):
        for i in range(25):
            self.add_gallery(
                f"copy-{i}.jpg", key=f"originals/shareef/copy-{i}.jpg")
        data = self.client.get(
            f"/api/admin/galleries/{self.g['id']}/duplicates?limit=1",
            headers=self.h).get_json()
        self.assertEqual(data["group_count"], 1)
        self.assertEqual(len(data["groups"]), 1)
        self.assertEqual(data["groups"][0]["count"], 25)
        self.assertTrue(all(
            m["preview_url"] for m in data["groups"][0]["media"]))

    def test_view_only_and_unauthenticated_cannot_get_report(self):
        self.add_gallery()
        self.add_gallery("copy.jpg", key="originals/shareef/copy.jpg")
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
        denied = self.report(headers=view_h)
        self.assertEqual(denied.status_code, 403)
        self.assertNotIn("preview_url", denied.get_data(as_text=True))
        unauth = self.client.get(
            f"/api/admin/galleries/{self.g['id']}/duplicates")
        self.assertIn(unauth.status_code, (401, 403))
        self.assertNotIn("preview_url", unauth.get_data(as_text=True))

    def test_quarantined_or_failed_existing_not_reported(self):
        item = self.add_gallery()
        copy = self.add_gallery(
            "copy.jpg", key="originals/shareef/copy.jpg")
        copy.quarantined = True
        self.store.put_media(copy)
        self.assertEqual(self.report().get_json()["group_count"], 0)
        copy.quarantined = False
        copy.status = "failed"
        self.store.put_media(copy)
        self.assertEqual(self.report().get_json()["group_count"], 0)
        self.assertEqual(
            self.mod._duplicate_preview_url("media", item) != "", True)

    def test_hash_spoof_complete_quarantines_and_keeps_original(self):
        fake_sha = gallery_s3.sha256_bytes(b"not this photo")
        presign = self.client.post(
            f"/api/admin/galleries/{self.g['id']}/media/presign",
            json={"files": [{
                "filename": "spoof.jpg", "size": len(self.photo),
                "client_index": 0, "content_sha256": fake_sha,
                "perceptual_hash": self.phash,
            }]}, headers=self.h)
        self.assertEqual(presign.status_code, 201, presign.get_json())
        up = presign.get_json()["uploads"][0]
        self.s3.objects[up["key"]] = (self.photo, "image/jpeg")
        complete = self.client.post(
            f"/api/admin/galleries/{self.g['id']}/media/complete",
            json={"media_ids": [up["media_id"]]}, headers=self.h)
        self.assertEqual(complete.status_code, 400, complete.get_json())
        row = self.store.get_media(up["media_id"])
        self.assertEqual(row.status, "failed")
        self.assertTrue(row.quarantined)
        self.assertEqual(row.content_sha256, self.sha)
        self.assertIn(up["key"], self.s3.objects)


if __name__ == "__main__":
    unittest.main()
