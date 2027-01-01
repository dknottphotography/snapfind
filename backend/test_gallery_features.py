"""ve.ai-inspired gallery features: PIN display, client/guest PIN,
download controls, online/expiry, folder/bulk/reorder, visitor/CTA,
collaborators, insights. Memory store + FakeS3, no AWS."""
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
from store import (DynamoStore, GalleryMedia, MemoryStore, User,  # noqa: E402
                   set_store_for_tests)
from test_moments_lambda import FakeS3  # noqa: E402


class GalleryFeaturesTest(unittest.TestCase):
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
                             json={"name": "Asha Ravi"}, headers=self.h)
        self.g = g.get_json()["gallery"]
        self.media = []
        for i, folder in enumerate(["Haldi", "Haldi", "Wedding"]):
            m = GalleryMedia(gallery_id=self.g["id"], filename=f"p{i}.jpg",
                             status="ready", folder=folder,
                             s3_key=f"originals/p{i}.jpg",
                             s3_preview_key=f"previews/p{i}.jpg",
                             s3_full_key=f"full/p{i}.jpg")
            self.store.put_media(m)
            self.s3.objects[m.s3_key] = (b"x", "image/jpeg")
            self.media.append(m)

    def tearDown(self):
        gallery_s3.set_client_for_tests(None)

    def _pins(self):
        r = self.client.put(f"/api/admin/galleries/{self.g['id']}/passcode",
                            json={"passcode": "4021", "guest_passcode": "2468"},
                            headers=self.h)
        self.assertEqual(r.status_code, 200, r.get_json())
        return r.get_json()

    def _unlock(self, pin):
        return self.client.post(f"/api/gallery/{self.g['slug']}/unlock",
                                json={"passcode": pin})

    def test_gallery_date_auto_today_edit_clear_legacy(self):
        # Auto-filled on creation with today (IST), shown to guests.
        self.assertEqual(self.g["gallery_date"], self.mod._today_ist())
        public = self.client.get(f"/api/gallery/{self.g['slug']}").get_json()
        self.assertEqual(public["gallery"]["gallery_date"],
                         self.mod._today_ist())
        # Admin edits it.
        r = self.client.patch(
            f"/api/admin/galleries/{self.g['id']}/settings",
            json={"gallery_date": "2026-12-20"}, headers=self.h)
        self.assertEqual(r.get_json()["gallery"]["gallery_date"], "2026-12-20")
        # Admin clears it — stays cleared, not refilled.
        r = self.client.patch(
            f"/api/admin/galleries/{self.g['id']}/settings",
            json={"gallery_date": ""}, headers=self.h)
        self.assertIsNone(r.get_json()["gallery"]["gallery_date"])
        public = self.client.get(f"/api/gallery/{self.g['slug']}").get_json()
        self.assertIsNone(public["gallery"]["gallery_date"])
        # Legacy gallery (no date stored) shows its creation day (IST).
        legacy = self.store.get_gallery(self.g["id"])
        legacy.gallery_date = None
        legacy.created_at = "2026-12-19T20:00:00"  # 01:30 IST next day
        self.store.put_gallery(legacy)
        public = self.client.get(f"/api/gallery/{self.g['slug']}").get_json()
        self.assertEqual(public["gallery"]["gallery_date"], "2026-12-20")
        # Invalid dates rejected on create + settings.
        bad = self.client.post("/api/admin/galleries",
                               json={"name": "Bad Date",
                                     "gallery_date": "2026-02-30"},
                               headers=self.h)
        self.assertEqual(bad.status_code, 400)
        bad = self.client.patch(
            f"/api/admin/galleries/{self.g['id']}/settings",
            json={"gallery_date": "20/12/2026"}, headers=self.h)
        self.assertEqual(bad.status_code, 400)

    def test_pin_display_admin_only_and_roles(self):
        data = self._pins()
        self.assertEqual(data["pin_display"], "4021")
        self.assertEqual(data["guest_pin_display"], "2468")
        listed = self.client.get("/api/admin/galleries", headers=self.h).get_json()
        self.assertEqual(listed["galleries"][0]["pin_display"], "4021")
        public = self.client.get(f"/api/gallery/{self.g['slug']}").get_json()
        self.assertNotIn("4021", str(public))
        self.assertNotIn("pin_display", str(public))
        self.assertEqual(self._unlock("4021").get_json()["role"], "client")
        self.assertEqual(self._unlock("2468").get_json()["role"], "guest")
        same = self.client.put(f"/api/admin/galleries/{self.g['id']}/passcode",
                               json={"guest_passcode": "4021"}, headers=self.h)
        self.assertEqual(same.status_code, 400)

    def test_download_controls_enforced(self):
        self._pins()
        self.client.patch(f"/api/admin/galleries/{self.g['id']}/settings",
                          json={"client_download": "originals",
                                "guest_download": "off"}, headers=self.h)
        for pin, expect in (("4021", "originals/"), ("2468", "")):
            token = self._unlock(pin).get_json()["token"]
            media = self.client.get(
                f"/api/gallery/{self.g['slug']}/media",
                headers={"Authorization": f"Bearer {token}"}).get_json()["media"]
            if expect:
                self.assertIn(expect, media[0]["download_url"])
            else:
                self.assertEqual(media[0]["download_url"], "")
                self.assertTrue(media[0]["url"])  # viewing still works
                self.assertNotIn("clean_url", media[0])

    def test_guest_optimized_never_original_url(self):
        self._pins()
        self.client.patch(f"/api/admin/galleries/{self.g['id']}/settings",
                          json={"client_download": "originals",
                                "guest_download": "optimized"}, headers=self.h)
        for pin, mode in (("4021", "originals"), ("2468", "optimized")):
            token = self._unlock(pin).get_json()["token"]
            data = self.client.get(
                f"/api/gallery/{self.g['slug']}/media",
                headers={"Authorization": f"Bearer {token}"}).get_json()
            self.assertEqual(data["download_mode"], mode)
            m = data["media"][0]
            self.assertEqual(m["download_mode"], mode)
            self.assertIn("full/", m["download_optimized_url"])
            if mode == "optimized":
                self.assertEqual(m["download_original_url"], "")
                self.assertNotIn("originals/", m["download_url"])
            else:
                self.assertIn("originals/", m["download_original_url"])

    def test_gallery_delete_requires_exact_name(self):
        bad = self.client.delete(f"/api/admin/galleries/{self.g['id']}",
                                 json={"confirm": "asha ravi"}, headers=self.h)
        self.assertEqual(bad.status_code, 400)
        self.assertIsNotNone(self.store.get_gallery(self.g["id"]))
        ok = self.client.delete(f"/api/admin/galleries/{self.g['id']}",
                                json={"confirm": "Asha Ravi"}, headers=self.h)
        # Async delete: 202 accepted (inline purge in tests).
        self.assertEqual(ok.status_code, 202, ok.get_json())
        self.assertTrue(ok.get_json()["deleting"])
        self.assertIsNone(self.store.get_gallery(self.g["id"]))

    def test_empty_folder_create_upload_target_delete(self):
        r = self.client.post(f"/api/admin/galleries/{self.g['id']}/folders",
                             json={"name": "Bride Entry"}, headers=self.h)
        self.assertEqual(r.status_code, 201, r.get_json())
        self.assertIn("Bride Entry", r.get_json()["folders"])
        listed = self.client.get("/api/admin/galleries", headers=self.h).get_json()
        self.assertIn("Bride Entry", listed["galleries"][0]["folders"])
        self._pins()
        token = self._unlock("2468").get_json()["token"]
        guest = self.client.get(f"/api/gallery/{self.g['slug']}/media",
                                headers={"Authorization": f"Bearer {token}"}).get_json()
        self.assertIn("Bride Entry", guest["folders"])
        bad = self.client.delete(f"/api/admin/galleries/{self.g['id']}/folder",
                                 json={"folder": "Bride Entry", "confirm": "bride"},
                                 headers=self.h)
        self.assertEqual(bad.status_code, 400)
        ok = self.client.delete(f"/api/admin/galleries/{self.g['id']}/folder",
                                json={"folder": "Bride Entry", "confirm": "Bride Entry"},
                                headers=self.h)
        self.assertEqual(ok.get_json()["deleted"], 0)
        self.assertNotIn("Bride Entry", ok.get_json()["folders"])

    def test_offline_and_expiry_block_guest_not_admin(self):
        self._pins()
        self.client.patch(f"/api/admin/galleries/{self.g['id']}/settings",
                          json={"is_online": False}, headers=self.h)
        self.assertEqual(self._unlock("4021").status_code, 403)
        admin = self.client.get(f"/api/admin/galleries/{self.g['id']}/media",
                                headers=self.h)
        self.assertEqual(admin.status_code, 200)
        self.client.patch(f"/api/admin/galleries/{self.g['id']}/settings",
                          json={"is_online": True, "expiry_date": "2020-01-01"},
                          headers=self.h)
        self.assertEqual(self._unlock("4021").status_code, 403)

    def test_folder_delete_bulk_move_reorder(self):
        bad = self.client.delete( f"/api/admin/galleries/{self.g['id']}/folder",
            json={"folder": "Haldi", "confirm": "haldi"}, headers=self.h)
        self.assertEqual(bad.status_code, 400)
        ok = self.client.delete( f"/api/admin/galleries/{self.g['id']}/folder",
            json={"folder": "Haldi", "confirm": "Haldi"}, headers=self.h)
        self.assertEqual(ok.get_json()["deleted"], 2)
        move = self.client.post(
            f"/api/admin/galleries/{self.g['id']}/media/bulk",
            json={"action": "move", "media_ids": [self.media[2].id],
                  "folder": "Reception"}, headers=self.h)
        self.assertEqual(move.get_json()["done"], 1)
        self.assertEqual(self.store.get_media(self.media[2].id).folder,
                         "Reception")
        order = self.client.put(
            f"/api/admin/galleries/{self.g['id']}/media/order",
            json={"media_ids": [self.media[2].id]}, headers=self.h)
        self.assertEqual(order.get_json()["media"][0]["id"], self.media[2].id)

    def test_media_edit_endpoint_regenerates_original_untouched(self):
        from test_moments_lambda import make_photo_bytes
        original = make_photo_bytes(800, 600)
        self.s3.objects[self.media[0].s3_key] = (original, "image/jpeg")
        r = self.client.put(
            f"/api/admin/gallery-media/{self.media[0].id}/edit",
            json={"edit": {"aspect": "1:1", "zoom": 1.5, "brightness": 1.1},
                  "size": 9, "position": "left"}, headers=self.h)
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(r.get_json()["media"]["edit"]["aspect"], "1:1")
        self.assertEqual(self.s3.objects[self.media[0].s3_key][0], original)
        from PIL import Image
        import io as _io
        preview = Image.open(_io.BytesIO(
            self.s3.objects[self.media[0].s3_preview_key][0]))
        self.assertEqual(preview.size[0], preview.size[1])  # square crop
        reset = self.client.put(
            f"/api/admin/gallery-media/{self.media[0].id}/edit",
            json={"edit": {}}, headers=self.h)
        self.assertEqual(reset.get_json()["media"]["edit"], {})

    def test_incorrect_pin_attempts_counted(self):
        self._pins()  # client 4021, guest 2468
        for pin in ("0000", "1111", "9999"):
            self.assertEqual(self._unlock(pin).status_code, 401)
        self.assertEqual(self._unlock("2468").status_code, 200)  # guest ok
        self.assertEqual(self._unlock("4021").status_code, 200)  # client ok
        settings = self.client.get(
            f"/api/admin/galleries/{self.g['id']}/settings",
            headers=self.h).get_json()
        self.assertEqual(
            settings["gallery"]["insights"]["incorrect_pin_attempts"], 3)
        # Never exposed to guests/public.
        public = self.client.get(f"/api/gallery/{self.g['slug']}").get_json()
        self.assertNotIn("incorrect_pin_attempts", str(public))

    def test_visitor_cta_insights_collaborator(self):
        self._pins()
        self.client.patch(f"/api/admin/galleries/{self.g['id']}/settings",
                          json={"visitor_form_enabled": True,
                                "cta_enabled": True, "cta_text": "Book us",
                                "cta_url": "https://example.com",
                                "gallery_date": "2026-12-20"}, headers=self.h)
        self.client.get(f"/api/gallery/{self.g['slug']}")
        token = self._unlock("2468").get_json()["token"]
        gh = {"Authorization": f"Bearer {token}"}
        media = self.client.get(f"/api/gallery/{self.g['slug']}/media",
                                headers=gh).get_json()
        self.assertEqual(media["cta"]["text"], "Book us")
        self.assertTrue(media["visitor_form_enabled"])
        v = self.client.post(f"/api/gallery/{self.g['slug']}/visitor",
                             json={"name": "Guest One",
                                   "email": "g@example.com",
                                   "phone": "+91 9999999999"}, headers=gh)
        self.assertEqual(v.status_code, 201)
        self.client.post(f"/api/gallery/{self.g['slug']}/download-count",
                         headers=gh)
        settings = self.client.get(
            f"/api/admin/galleries/{self.g['id']}/settings",
            headers=self.h).get_json()
        self.assertEqual(settings["visitors"][0]["name"], "Guest One")
        ins = settings["gallery"]["insights"]
        self.assertGreaterEqual(ins["views"], 1)
        self.assertGreaterEqual(ins["pin_opens"], 1)
        self.assertEqual(ins["downloads"], 1)
        # Collaborator: existing moments admin, view-only.
        other = User(name="Second", email="second@test.local",
                     role="admin", product="moments")
        other.set_password("second-pass-123")
        self.store.put_user(other)
        bad = self.client.patch(
            f"/api/admin/galleries/{self.g['id']}/settings",
            json={"collaborators": [{"email": "nobody@test.local",
                                     "role": "view"}]}, headers=self.h)
        self.assertEqual(bad.status_code, 400)
        self.client.patch(f"/api/admin/galleries/{self.g['id']}/settings",
                          json={"collaborators": [
                              {"email": "second@test.local", "role": "view"}]},
                          headers=self.h)
        login = self.client.post("/api/auth/login", json={
            "email": "second@test.local", "password": "second-pass-123"})
        oh = {"Authorization": f"Bearer {login.get_json()['token']}"}
        listed = self.client.get("/api/admin/galleries", headers=oh).get_json()
        self.assertEqual(listed["galleries"][0]["access"], "view")
        denied = self.client.patch(
            f"/api/admin/galleries/{self.g['id']}/settings",
            json={"is_online": False}, headers=oh)
        self.assertEqual(denied.status_code, 403)


    def test_gradient_theme_stored_and_validated(self):
        self._pins()
        r = self.client.patch(
            f"/api/admin/galleries/{self.g['id']}/settings",
            json={"theme": "wine-rose"}, headers=self.h)
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(r.get_json()["gallery"]["theme"], "wine-rose")
        public = self.client.get(f"/api/gallery/{self.g['slug']}").get_json()
        self.assertEqual(public["gallery"]["theme"], "wine-rose")
        # Existing (pre-gradient) theme ids still accepted.
        r = self.client.patch(
            f"/api/admin/galleries/{self.g['id']}/settings",
            json={"theme": "ivory"}, headers=self.h)
        self.assertEqual(r.status_code, 200, r.get_json())
        bad = self.client.patch(
            f"/api/admin/galleries/{self.g['id']}/settings",
            json={"theme": "not-a-theme"}, headers=self.h)
        self.assertEqual(bad.status_code, 400)


    def test_contact_number_stored_and_validated(self):
        r = self.client.patch(
            f"/api/admin/galleries/{self.g['id']}/settings",
            json={"contact_number": "98765 43210"}, headers=self.h)
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(r.get_json()["gallery"]["contact_number"],
                         "+919876543210")
        bad = self.client.patch(
            f"/api/admin/galleries/{self.g['id']}/settings",
            json={"contact_number": "abc"}, headers=self.h)
        self.assertEqual(bad.status_code, 400)

    def test_share_og_image_and_human_redirect(self):
        import io as _io
        from PIL import Image
        # Real JPEG at cover preview key (oldest photo = cover).
        buf = _io.BytesIO()
        Image.new("RGB", (1600, 1200), (120, 40, 60)).save(
            buf, format="JPEG", quality=95)
        self.s3.objects[self.media[0].s3_preview_key] = (
            buf.getvalue(), "image/jpeg")
        slug = self.g["slug"]
        # Pretty frontend-domain share link, never the execute-api host.
        self.assertTrue(self.g["share_url"].endswith(f"/g/{slug}"),
                        self.g["share_url"])
        self.assertNotIn("execute-api", self.g["share_url"])
        self.assertNotIn("/api/", self.g["share_url"])
        # WhatsApp crawler gets OG tags pointing at stable share.jpg.
        r = self.client.get(f"/api/gallery/{slug}/share", headers={
            "User-Agent": "WhatsApp/2.23.20.0"})
        self.assertEqual(r.status_code, 200)
        html = r.get_data(as_text=True)
        self.assertIn("og:title", html)
        self.assertIn(f"/api/gallery/{slug}/share.jpg", html)
        self.assertIn(f'property="og:url" content="https://'
                      f'dknott.dknottphotography.in/g/{slug}"', html)
        self.assertNotIn("originals/", html)
        # OG variant must never be CDN-cached for humans (same URL,
        # UA-based response) — cached OG page showed blank "Open".
        self.assertIn("no-store", r.headers.get("Cache-Control", ""))
        self.assertEqual(r.headers.get("Vary"), "User-Agent")
        # Human browser is redirected to the gallery page.
        r = self.client.get(f"/api/gallery/{slug}/share", headers={
            "User-Agent": "Mozilla/5.0"})
        self.assertEqual(r.status_code, 302)
        self.assertIn(f"/couple-gallery?gallery={slug}",
                      r.headers["Location"])
        self.assertIn("no-store", r.headers.get("Cache-Control", ""))
        self.assertEqual(r.headers.get("Vary"), "User-Agent")
        # share.jpg: 200 JPEG under WhatsApp's 300KB limit.
        r = self.client.get(f"/api/gallery/{slug}/share.jpg")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.mimetype, "image/jpeg")
        self.assertLess(len(r.data), 300_000)
        self.assertEqual(r.data[:2], b"\xff\xd8")
        # Legacy OG endpoint also uses the stable image now.
        og = self.client.get(
            f"/api/og/gallery?gallery={slug}").get_data(as_text=True)
        self.assertIn(f"/api/gallery/{slug}/share.jpg", og)
        self.assertNotIn(".svg", og)

    def test_dp_crop_saved_and_applied_to_share_image(self):
        import io as _io
        from PIL import Image
        # Left half red, right half blue: pan right must pick blue.
        img = Image.new("RGB", (1600, 800), (255, 0, 0))
        img.paste(Image.new("RGB", (800, 800), (0, 0, 255)), (800, 0))
        buf = _io.BytesIO(); img.save(buf, format="JPEG", quality=95)
        self.s3.objects[self.media[0].s3_preview_key] = (buf.getvalue(), "image/jpeg")
        crop = {"zoom": 1, "pan_x": 1, "pan_y": 0}
        r = self.client.put(f"/api/admin/galleries/{self.g['id']}/cover",
                            json={"media_id": self.media[0].id, "crop": crop},
                            headers=self.h)
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(r.get_json()["cover_crop"], crop)
        self.assertIn("cover_version", r.get_json())
        # Persisted + in admin payload.
        self.assertEqual(self.mod._gallery_cover_crop(
            self.store.get_gallery(self.g["id"])), crop)
        listed = self.client.get("/api/admin/galleries", headers=self.h).get_json()
        self.assertEqual(listed["galleries"][0]["cover_crop"], crop)
        # share.jpg is the square crop (blue side), <300KB.
        r = self.client.get(f"/api/gallery/{self.g['slug']}/share.jpg")
        self.assertEqual(r.status_code, 200)
        out = Image.open(_io.BytesIO(r.data))
        self.assertEqual(out.width, out.height)
        px = out.convert("RGB").getpixel((out.width // 2, out.height // 2))
        self.assertGreater(px[2], 150); self.assertLess(px[0], 100)
        # Full size image: whole photo, natural aspect, no crop.
        full = {"mode": "full", "zoom": 1, "pan_x": 1, "pan_y": 0}
        r = self.client.put(f"/api/admin/galleries/{self.g['id']}/cover",
                            json={"media_id": self.media[0].id,
                                  "crop": full}, headers=self.h)
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(r.get_json()["cover_crop"], full)
        listed = self.client.get("/api/admin/galleries", headers=self.h).get_json()
        self.assertEqual(listed["galleries"][0]["cover_crop"], full)
        r = self.client.get(f"/api/gallery/{self.g['slug']}/share.jpg")
        out = Image.open(_io.BytesIO(r.data))
        self.assertEqual((out.width, out.height), (1200, 600))
        left = out.convert("RGB").getpixel((100, 300))
        right = out.convert("RGB").getpixel((1100, 300))
        self.assertGreater(left[0], 150); self.assertLess(left[2], 100)
        self.assertGreater(right[2], 150); self.assertLess(right[0], 100)
        bad_mode = self.client.put(
            f"/api/admin/galleries/{self.g['id']}/cover",
            json={"media_id": self.media[0].id,
                  "crop": {"mode": "round"}}, headers=self.h)
        self.assertEqual(bad_mode.status_code, 400)
        # Invalid crop rejected; new DP without crop resets to centred.
        bad = self.client.put(f"/api/admin/galleries/{self.g['id']}/cover",
                              json={"media_id": self.media[0].id,
                                    "crop": {"zoom": 9}}, headers=self.h)
        self.assertEqual(bad.status_code, 400)
        r = self.client.put(f"/api/admin/galleries/{self.g['id']}/cover",
                            json={"media_id": self.media[1].id}, headers=self.h)
        self.assertIsNone(r.get_json()["cover_crop"])

    def test_account_default_contact_number(self):
        r = self.client.patch("/api/auth/me", headers=self.h, json={
            "default_contact_number": "98765 43210"})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(r.get_json()["user"]["default_contact_number"],
                         "+919876543210")
        me = self.client.get("/api/auth/me", headers=self.h).get_json()
        self.assertEqual(me["user"]["default_contact_number"],
                         "+919876543210")
        bad = self.client.patch("/api/auth/me", headers=self.h, json={
            "default_contact_number": "abc"})
        self.assertEqual(bad.status_code, 400)
        cleared = self.client.patch("/api/auth/me", headers=self.h, json={
            "default_contact_number": ""})
        # Clearing falls back to the seeded studio number.
        self.assertEqual(
            cleared.get_json()["user"]["default_contact_number"],
            "+919110708256")

    def test_logo_detection_synthetic(self):
        import io as _io
        from PIL import Image, ImageDraw
        import gallery_s3
        # Plain photo-like gradient: no logo.
        plain = Image.new("RGB", (1200, 800))
        d = ImageDraw.Draw(plain)
        for y in range(800):
            d.line([(0, y), (1200, y)], fill=(90 + y // 8, 70, 80))
        detected, score, _ = gallery_s3.detect_existing_logo(plain)
        self.assertFalse(detected, score)
        # Same image with our watermark printed bottom-left (9%).
        stamped = gallery_s3._apply_watermark(plain.copy(), "white", 9, "left")
        detected, score, pos = gallery_s3.detect_existing_logo(stamped)
        self.assertTrue(detected, score)
        self.assertEqual(pos, "left")
        # Black logo bottom-right on a bright photo.
        bright = Image.new("RGB", (1200, 800), (225, 215, 200))
        stamped2 = gallery_s3._apply_watermark(bright.copy(), "black", 11, "right")
        detected, score, pos = gallery_s3.detect_existing_logo(stamped2)
        self.assertTrue(detected, score)
        self.assertEqual(pos, "right")
        # Regression (22 Dec screenshot): existing BLACK logo on a
        # busy white/pink petal background, inset 3% by an external
        # editor, was missed and a white logo printed over it.
        import random as _random
        _random.seed(3)
        busy = Image.new("RGB", (900, 1200), (250, 240, 245))
        bd = ImageDraw.Draw(busy)
        for _ in range(500):
            x, y = _random.randrange(900), _random.randrange(1200)
            r = _random.randrange(8, 45)
            bd.ellipse([x, y, x + r, y + r // 2], fill=_random.choice(
                [(240, 80, 130), (250, 150, 180), (255, 255, 255),
                 (220, 40, 100)]))
        bd.rectangle([0, 1020, 450, 1200], fill=(60, 90, 140))
        detected, score, _ = gallery_s3.detect_existing_logo(busy)
        self.assertFalse(detected, score)  # busy negative, no logo
        logo = gallery_s3._load_logo("black")
        lw = int(900 * 0.13); lh = int(logo.height * lw / logo.width)
        logo = logo.resize((lw, lh))
        logo.putalpha(logo.getchannel("A").point(lambda a: int(a * 0.85)))
        m = int(900 * 0.03)
        busy.paste(logo, (m, 1200 - lh - m), logo)
        detected, score, pos = gallery_s3.detect_existing_logo(busy)
        self.assertTrue(detected, score)
        self.assertEqual(pos, "left")
        # Derivatives skip second printing when told to.
        buf = _io.BytesIO(); stamped.save(buf, format="JPEG")
        preview, full = gallery_s3.make_photo_derivatives(
            buf.getvalue(), "white", 9, "left", skip_watermark=True)
        self.assertTrue(preview and full)

    def test_logo_detection_full_frame_anywhere(self):
        # New logic: scan the whole image, logo anywhere -> skip;
        # no logo -> watermark. Positions the old corner/margin
        # search could never see (top, centre, sides).
        from PIL import Image, ImageDraw
        import gallery_s3

        def photo(w, h, base):
            im = Image.new("RGB", (w, h), base)
            d = ImageDraw.Draw(im)
            for y in range(h):
                d.line([(0, y), (w, y)], fill=tuple(
                    max(0, min(255, base[i] + y // max(1, h // 40) - 20))
                    for i in range(3)))
            return im

        def stamp(im, variant, pct, x, y):
            logo = gallery_s3._load_logo(variant)
            lw = int(im.width * pct / 100)
            lh = int(logo.height * lw / logo.width)
            logo = logo.resize((lw, lh))
            logo.putalpha(logo.getchannel("A").point(
                lambda a: int(a * 0.85)))
            im.paste(logo, (x, y), logo)
            return im

        cases = [
            # (image, expected_detected, expected_position_or_None)
            (photo(1200, 800, (90, 70, 80)), False, None),
            (photo(1200, 800, (225, 215, 200)), False, None),
            (stamp(photo(1200, 800, (225, 215, 200)),
                   "black", 11, 1043, 25), True, "top-right"),
            (stamp(photo(900, 1200, (55, 60, 75)),
                   "white", 13, 390, 520), True, None),
            (stamp(photo(900, 1200, (230, 225, 215)),
                   "black", 6, 30, 35), True, "top-left"),
            (stamp(photo(1600, 900, (45, 50, 65)),
                   "white", 20, 40, 300), True, None),
            (stamp(photo(1400, 900, (228, 222, 210)),
                   "black", 8, 1250, 400), True, None),
            (stamp(photo(1400, 900, (40, 45, 60)),
                   "white", 5, 650, 30), True, None),
        ]
        for im, expected, pos in cases:
            detected, score, got = gallery_s3.detect_existing_logo(im)
            self.assertEqual(detected, expected, (score, got))
            if pos:
                self.assertEqual(got, pos, score)

    def test_truncated_jpeg_salvaged(self):
        # Interrupted export: final JPEG bytes missing. Derivatives
        # salvage instead of failing the whole photo.
        import io as _io
        from PIL import Image
        import gallery_s3
        buf = _io.BytesIO()
        Image.new("RGB", (2000, 1500), (80, 120, 90)).save(buf, "JPEG")
        data = buf.getvalue()
        preview, full = gallery_s3.make_photo_derivatives(
            data[:len(data) // 2], "white")
        self.assertTrue(preview and full)

    def test_thumb_derivative_and_payload_fallback(self):
        import io as _io
        from PIL import Image
        buf = _io.BytesIO()
        Image.new("RGB", (900, 675), (40, 80, 120)).save(buf, "JPEG")
        thumb = gallery_s3.make_thumb_derivative(buf.getvalue())
        with Image.open(_io.BytesIO(thumb)) as img:
            self.assertLessEqual(max(img.size), 400)
        self.assertEqual(
            gallery_s3.thumb_key_for_preview(
                "previews/galleries/x/abc-p-preview.jpg"),
            "previews/galleries/x/abc-p-thumb.jpg")
        keys = gallery_s3.build_keys("a" * 32, "p.jpg", "photo", "slug")
        self.assertTrue(keys["s3_thumb_key"].endswith("-thumb.jpg"))
        # Legacy photo (no thumb key): thumb_url falls back to preview.
        payload = self.mod.gallery_media_payload(self.media[0])
        self.assertEqual(payload["thumb_url"], payload["display_url"])
        # With a thumb key: thumb_url presigns the thumb object.
        self.media[0].s3_thumb_key = "previews/p0-thumb.jpg"
        payload = self.mod.gallery_media_payload(self.media[0])
        self.assertIn("p0-thumb.jpg", payload["thumb_url"])

    def test_broken_photo_failed_state_fallback_and_reprocess(self):
        import io as _io
        from PIL import Image
        # photo1.jpg: corrupt bytes (e.g. HEIC renamed .jpg / truncated)
        m = GalleryMedia(gallery_id=self.g["id"], filename="photo1.jpg",
                         status="uploaded", folder="Pre-Wedding",
                         s3_key="originals/photo1.jpg",
                         s3_preview_key="previews/photo1-preview.jpg",
                         s3_full_key="previews/photo1-full.jpg")
        self.store.put_media(m)
        self.s3.objects[m.s3_key] = (b"not-a-jpeg", "image/jpeg")
        # Derivative Lambda records failed + reason, not stuck uploaded.
        # Reprocess endpoint records the same failure the Lambda does.
        r = self.client.post(f"/api/admin/gallery-media/{m.id}/reprocess",
                             headers=self.h)
        self.assertEqual(r.status_code, 422, r.get_json())
        self.assertIn("does not match its photo type", r.get_json()["error"])  # magic-byte rejection
        # C-01 permanent failure: original + row KEPT as failed,
        # filename in re-upload notice; guests never see it.
        kept = self.store.get_media(m.id)
        self.assertIsNotNone(kept)
        self.assertEqual(kept.status, "failed")
        self.assertIn(m.s3_key, self.s3.objects)
        payload = self.client.get(
            f"/api/admin/galleries/{self.g['id']}/media",
            headers=self.h).get_json()
        self.assertIn(m.id,[x["id"] for x in payload["media"]])
        self.assertIn("photo1.jpg",[e["filename"] for e in payload["reupload_files"]])
        # Guests never see removed photo.
        self._pins()
        token = self._unlock("4021").get_json()["token"]
        guest = self.client.get(
            f"/api/gallery/{self.g['slug']}/media",
            headers={"Authorization": f"Bearer {token}"}).get_json()
        self.assertNotIn(m.id, [x["id"] for x in guest["media"]])
        # Existing missing-original failed rows are KEPT on list.
        missing = GalleryMedia(gallery_id=self.g["id"], filename="DSC_6551.JPG",
            status="failed", folder="WEDDING",
            processing_error="Original file is missing from storage — re-upload this file.",
            s3_key="originals/DSC_6551.JPG",
            s3_preview_key="previews/DSC_6551-p.jpg",
            s3_full_key="previews/DSC_6551-f.jpg")
        self.store.put_media(missing)
        self.s3.objects[missing.s3_preview_key]=(b"x","image/jpeg")
        payload=self.client.get(f"/api/admin/galleries/{self.g['id']}/media",headers=self.h).get_json()
        self.assertIsNotNone(self.store.get_media(missing.id))
        self.assertIn(missing.s3_preview_key,self.s3.objects)
        self.assertEqual(payload["removed_filenames"],[])
        self.assertIn("DSC_6551.JPG",[e["filename"] for e in payload["reupload_files"]])
        # Transient exhausted after 3 rounds also kept on list.
        tired = GalleryMedia(gallery_id=self.g["id"], filename="tired.jpg",
            status="failed", processing_error="timeout", processing_attempts=3,
            s3_key="originals/tired.jpg")
        self.store.put_media(tired);self.s3.objects[tired.s3_key]=(b"x","image/jpeg")
        payload=self.client.get(f"/api/admin/galleries/{self.g['id']}/media",headers=self.h).get_json()
        self.assertIsNotNone(self.store.get_media(tired.id))
        self.assertIn(tired.s3_key,self.s3.objects)
        self.assertIn("tired.jpg",[e["filename"] for e in payload["reupload_files"]])


    def test_bulk_reprocess_failed_batches_and_excludes(self):
        import io as _io
        from PIL import Image
        buf = _io.BytesIO()
        Image.new("RGB", (400, 300), (40, 80, 120)).save(buf, format="JPEG")
        good = buf.getvalue()
        ids = []
        for i in range(3):
            m = GalleryMedia(gallery_id=self.g["id"], filename=f"bulk{i}.jpg",
                             status="failed", folder="Wedding",
                             processing_error="AccessDenied GetItem",
                             s3_key=f"originals/bulk{i}.jpg",
                             s3_preview_key=f"previews/bulk{i}-p.jpg",
                             s3_full_key=f"previews/bulk{i}-f.jpg")
            self.store.put_media(m)
            self.s3.objects[m.s3_key] = (good, "image/jpeg")
            ids.append(m.id)
        bad = GalleryMedia(gallery_id=self.g["id"], filename="bulkbad.jpg",
                           status="failed", folder="Wedding",
                           s3_key="originals/bulkbad.jpg",
                           s3_preview_key="previews/bulkbad-p.jpg",
                           s3_full_key="previews/bulkbad-f.jpg")
        self.store.put_media(bad)
        self.s3.objects[bad.s3_key] = (b"not-a-jpeg", "image/jpeg")
        other = GalleryMedia(gallery_id=self.g["id"], filename="other.jpg",
                             status="failed", folder="Reception",
                             s3_key="originals/other.jpg")
        self.store.put_media(other)
        url = f"/api/admin/galleries/{self.g['id']}/media/reprocess-failed"
        r = self.client.post(url, headers=self.h,
                             json={"folder": "Wedding", "limit": 2})
        self.assertEqual(r.status_code, 200, r.get_json())
        d = r.get_json()
        self.assertEqual(d["processed"], 2)
        self.assertEqual(d["remaining"], 2)
        self.assertEqual(d["failed_total"], 4)
        r = self.client.post(url, headers=self.h,
                             json={"folder": "Wedding", "limit": 5})
        d = r.get_json()
        self.assertEqual(d["remaining"], 0)
        self.assertIn("bulkbad.jpg",[e["filename"] for e in d["reupload_files"]])
        for mid in ids:
            self.assertEqual(self.store.get_media(mid).status, "ready")
        self.assertEqual(self.store.get_media(bad.id).status, "failed")  # C-01 kept
        self.assertIn(bad.s3_key, self.s3.objects)
        self.assertEqual(self.store.get_media(other.id).status, "failed")
        # Excluded failures are not retried again (loop terminates).
        r = self.client.post(url, headers=self.h, json={
            "folder": "Wedding", "exclude_ids": []})
        self.assertEqual(r.get_json()["processed"], 0)
        # Unauthenticated rejected.
        r = self.client.post(url, json={"folder": "Wedding"})
        self.assertIn(r.status_code, (401, 403))


    def test_async_reprocess_queues_202_and_no_double_queue(self):
        # HIGH 26 Dec 2026: inline reprocess in 29s API Lambda -> 502.
        # With DERIVATIVE_FUNCTION_NAME set, reprocess queues async
        # (202, status processing) and bulk skips recently-queued.
        import io as _io
        from PIL import Image
        buf = _io.BytesIO()
        Image.new("RGB", (400, 300), (10, 20, 30)).save(buf, format="JPEG")
        m = GalleryMedia(gallery_id=self.g["id"], filename="async.jpg",
                         status="failed", folder="Wedding",
                         processing_error="timeout",
                         s3_key="originals/async.jpg",
                         s3_preview_key="previews/async-p.jpg",
                         s3_full_key="previews/async-f.jpg")
        self.store.put_media(m)
        self.s3.objects[m.s3_key] = (buf.getvalue(), "image/jpeg")
        invoked = []
        real = self.mod._invoke_derivative
        self.mod._invoke_derivative = lambda ids: invoked.extend(ids)
        os.environ["DERIVATIVE_FUNCTION_NAME"] = "derivative-fn"
        try:
            r = self.client.post(
                f"/api/admin/gallery-media/{m.id}/reprocess", headers=self.h)
            self.assertEqual(r.status_code, 202, r.get_json())
            self.assertTrue(r.get_json()["queued"])
            self.assertEqual(r.get_json()["media"]["status"], "processing")
            self.assertEqual(invoked, [m.id])
            saved = self.store.get_media(m.id)
            self.assertEqual(saved.status, "processing")
            self.assertTrue(saved.reprocess_queued_at)
            self.assertIsNone(saved.processing_error)
            # Bulk must not double-queue the recently-queued item.
            r = self.client.post(
                f"/api/admin/galleries/{self.g['id']}/media/reprocess-failed",
                headers=self.h, json={"folder": "Wedding"})
            self.assertEqual(r.get_json()["processed"], 0)
            self.assertEqual(invoked, [m.id])
            # Derivative Lambda force-regenerates + clears queue stamp.
            from derivative_handler import derivative_handler
            out = derivative_handler({"reprocess_media_ids": [m.id]}, None)
            self.assertEqual(out["results"][0]["status"], "ready")
            saved = self.store.get_media(m.id)
            self.assertEqual(saved.status, "ready")
            self.assertIsNone(saved.reprocess_queued_at)
            self.assertIn(m.s3_preview_key, self.s3.objects)
            # Media list: single fetch (payload reuses items).
            calls = []
            real_list = self.store.list_media_by_gallery
            self.store.list_media_by_gallery = (
                lambda gid, fields=None: calls.append(gid)
                or real_list(gid, fields=fields))
            r = self.client.get(
                f"/api/admin/galleries/{self.g['id']}/media", headers=self.h)
            self.assertEqual(r.status_code, 200)
            self.assertEqual(len(calls), 1)
            # Throttled/failed media fetch -> clean 503, not 500.
            def boom(_gid, fields=None):
                raise Exception("ProvisionedThroughputExceededException")
            self.store.list_media_by_gallery = boom
            r = self.client.get(
                f"/api/admin/galleries/{self.g['id']}/media", headers=self.h)
            self.assertEqual(r.status_code, 503)
            self.assertIn("retry", r.get_json()["error"])
        finally:
            self.mod._invoke_derivative = real
            os.environ.pop("DERIVATIVE_FUNCTION_NAME", None)

    def test_filter_presets(self):
        import gallery_s3
        from PIL import Image
        img = Image.new("RGB", (60, 40), (180, 90, 60))
        for name in gallery_s3.FILTER_PRESETS:
            out = gallery_s3.apply_filter_preset(img.copy(), name)
            self.assertEqual(out.size, img.size, name)
        bw = gallery_s3.apply_filter_preset(img.copy(), "bw")
        r, g, b = bw.getpixel((0, 0))
        self.assertEqual(r, g); self.assertEqual(g, b)
        edit = gallery_s3.normalize_edit({"filter": "golden"})
        self.assertEqual(edit["filter"], "golden")
        self.assertEqual(gallery_s3.normalize_edit({"filter": "nope"}), {})



    def test_galleries_list_single_media_fetch_and_degrades(self):
        # Regression (26 Dec 2026): GET /api/admin/galleries 500'd
        # after the logo deploy / during Retry-all on a 258-photo
        # album. Payload queried the full media list 3x per gallery
        # (folders+cover+count) on a 2-RCU GSI; throttling killed
        # the whole list. Now: one fetch, and a failed fetch
        # degrades that gallery instead of 500ing the list.
        calls = []
        real = self.store.list_media_by_gallery
        self.store.list_media_by_gallery = (
            lambda gid, fields=None: calls.append(gid)
            or real(gid, fields=fields))
        r = self.client.get("/api/admin/galleries", headers=self.h)
        self.assertEqual(r.status_code, 200, r.get_json())
        listed = r.get_json()["galleries"]
        self.assertEqual(len(listed), 1)
        self.assertEqual(calls, [self.g["id"]])  # exactly one fetch
        self.assertEqual(listed[0]["media_count"], 3)
        self.assertIn("Haldi", listed[0]["folders"])
        self.assertTrue(listed[0]["cover_url"])
        # Throttled media fetch: list still 200, gallery still there.
        def boom(gid, fields=None):
            raise RuntimeError("ProvisionedThroughputExceededException")
        self.store.list_media_by_gallery = boom
        r = self.client.get("/api/admin/galleries", headers=self.h)
        self.assertEqual(r.status_code, 200, r.get_json())
        listed = r.get_json()["galleries"]
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["media_count"], 0)
        self.assertIsNone(listed[0]["cover_url"])

    def test_dynamo_throttle_retry(self):
        from unittest import mock

        class Throttled(Exception):
            response = {"Error": {
                "Code": "ProvisionedThroughputExceededException"}}

        class FakeTable:
            def __init__(self):
                self.calls = 0

            def query(self, **kwargs):
                self.calls += 1
                if self.calls < 3:
                    raise Throttled()
                return {"Items": []}

        table = FakeTable()

        class FakeResource:
            def Table(self, name):
                return table

        ds = DynamoStore(resource=FakeResource())
        with mock.patch("store.time.sleep", lambda *_: None):
            self.assertEqual(
                ds._query("media", "gallery-index", "gallery_id", "g1"), [])
        self.assertEqual(table.calls, 3)
        # Non-throttle errors are not retried.
        class Denied(Exception):
            response = {"Error": {"Code": "AccessDeniedException"}}
        table.query = lambda **kw: (_ for _ in ()).throw(Denied())
        with self.assertRaises(Denied):
            ds._query("media", "gallery-index", "gallery_id", "g1")

    def test_logo_settings_upload_reset_and_watermark(self):
        import io as _io
        from PIL import Image as _Image
        def png(color):
            buf = _io.BytesIO()
            _Image.new("RGBA", (200, 80), color).save(buf, format="PNG")
            return buf.getvalue()
        # defaults
        r = self.client.get("/api/admin/logo-settings", headers=self.h)
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(r.get_json()["settings"]["site_logo_url"], "")
        self.assertEqual(self.client.get("/api/branding").get_json()["site_logo_url"], "")
        # upload site + light watermark logos
        for kind, color in (("site", (82, 19, 36, 255)),
                            ("wm-white", (255, 0, 0, 255))):
            r = self.client.post(
                f"/api/admin/logo-settings/{kind}",
                data={"file": (_io.BytesIO(png(color)), "logo.png")},
                content_type="multipart/form-data", headers=self.h)
            self.assertEqual(r.status_code, 200, r.get_json())
        settings = r.get_json()["settings"]
        self.assertIn("/api/branding/", settings["site_logo_url"])
        self.assertIn("wm-white.png", settings["wm_white_url"])
        # public branding + served PNG
        pub = self.client.get("/api/branding").get_json()
        self.assertEqual(pub["site_logo_url"], settings["site_logo_url"])
        img = self.client.get(settings["site_logo_url"])
        self.assertEqual(img.status_code, 200)
        self.assertEqual(img.content_type, "image/png")
        # guest payload carries owner site logo
        public = self.client.get(f"/api/gallery/{self.g['slug']}").get_json()
        self.assertEqual(public["gallery"]["site_logo_url"],
                         settings["site_logo_url"])
        # custom watermark actually prints (red logo on dark photo)
        dark = _io.BytesIO()
        _Image.new("RGB", (400, 300), (10, 10, 10)).save(dark, format="JPEG")
        _prev, full = gallery_s3.make_photo_derivatives(
            dark.getvalue(), "white", 20, "left",
            logo_bytes=gallery_s3.get_object_bytes(
                [k for k in self.s3.objects if "wm-white" in k][0]))
        px = _Image.open(_io.BytesIO(full)).convert("RGB")
        self.assertGreater(px.getpixel((40, 270))[0], 150)  # red channel
        # defaults validation
        r = self.client.patch("/api/admin/logo-settings", headers=self.h,
                              json={"wm_default_size": 12,
                                    "wm_default_position": "right"})
        self.assertEqual(r.get_json()["settings"]["wm_default_size"], 12)
        bad = self.client.patch("/api/admin/logo-settings", headers=self.h,
                                json={"wm_default_size": 99})
        self.assertEqual(bad.status_code, 400)
        # security: svg / fake png / oversize rejected
        for name, data in (("logo.svg", b"<svg onload=alert(1)>"),
                           ("logo.png", b"not an image"),
                           ("logo.png", png((0, 0, 0, 255)) + b"x" * (2 * 1024 * 1024))):
            r = self.client.post(
                "/api/admin/logo-settings/site",
                data={"file": (_io.BytesIO(data), name)},
                content_type="multipart/form-data", headers=self.h)
            self.assertEqual(r.status_code, 400, name)
        # unauthenticated upload rejected
        r = self.client.post(
            "/api/admin/logo-settings/site",
            data={"file": (_io.BytesIO(png((0, 0, 0, 255))), "logo.png")},
            content_type="multipart/form-data")
        self.assertIn(r.status_code, (401, 403))
        # reset site logo
        r = self.client.delete("/api/admin/logo-settings/site", headers=self.h)
        self.assertEqual(r.get_json()["settings"]["site_logo_url"], "")
        self.assertEqual(self.client.get("/api/branding").get_json()["site_logo_url"], "")

if __name__ == "__main__":
    unittest.main()


class ImageEditTest(unittest.TestCase):
    def test_apply_edit_crop_rotate_adjust(self):
        from PIL import Image
        import gallery_s3 as gs
        img = Image.new("RGB", (800, 600), (100, 100, 100))
        out = gs.apply_image_edit(img, {"aspect": "1:1", "zoom": 2,
                                        "pan_x": 1, "brightness": 1.2})
        self.assertEqual(out.size, (300, 300))
        rot = gs.apply_image_edit(img, {"rotate": 90})
        self.assertEqual(rot.size, (600, 800))
        self.assertEqual(gs.normalize_edit({"aspect": "bogus", "zoom": 99})["zoom"], 3.0)
        self.assertEqual(gs.normalize_edit({}), {})
        free = gs.apply_image_edit(
            img, {"crop": {"x": 0.25, "y": 0.5, "w": 0.5, "h": 0.25}})
        self.assertEqual(free.size, (400, 150))
        clamped = gs.normalize_edit(
            {"crop": {"x": -1, "y": 0.9, "w": 3, "h": 3}})["crop"]
        self.assertEqual(clamped, {"x": 0.0, "y": 0.9, "w": 1.0, "h": 0.1})
        self.assertEqual(gs.normalize_edit(
            {"crop": {"x": 0, "y": 0, "w": 1, "h": 1}}), {})
        legacy = gs.normalize_edit({"filter": "warm", "brightness": 1.1,
                                    "crop": {"x": .1, "y": .1, "w": .8, "h": .8}})
        self.assertEqual(legacy["filter"], "warm")
        self.assertEqual(legacy["brightness"], 1.1)
