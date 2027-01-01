"""Simple photographer-choice watermark logic.

Apply ON/Add logo adds; Apply OFF/Logo OFF adds none. No
 existing-logo detection. Memory store + FakeS3, no AWS."""
import io
import os
import random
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
from store import GalleryMedia, MemoryStore, set_store_for_tests  # noqa: E402
from test_moments_lambda import FakeS3  # noqa: E402


def photo(w=1200, h=800, base=(60, 55, 70)):
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (w, h), base)
    d = ImageDraw.Draw(im)
    for y in range(h):
        d.line([(0, y), (w, y)],
               fill=tuple(min(255, base[i] + y // 16) for i in range(3)))
    return im


def jpeg(im):
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=92)
    return buf.getvalue()


def stamp(im, variant="white", pct=9, opacity=0.85, x=None, y=None):
    logo = gallery_s3._load_logo(variant)
    lw = int(im.width * pct / 100)
    lh = int(logo.height * lw / logo.width)
    logo = logo.resize((lw, lh))
    logo.putalpha(logo.getchannel("A").point(lambda a: int(a * opacity)))
    if x is None:
        x = int(im.width * 0.015)
    if y is None:
        y = im.height - lh - int(im.width * 0.015)
    im.paste(logo, (x, y), logo)
    return im


class UploadWatermarkTest(unittest.TestCase):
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

    def tearDown(self):
        gallery_s3.set_client_for_tests(None)

    def _media(self, im, **kw):
        m = GalleryMedia(
            gallery_id=self.g["id"], filename="p.jpg", status="uploaded",
            s3_key="originals/p.jpg", s3_preview_key="previews/p.jpg",
            s3_full_key="full/p.jpg", **kw)
        self.s3.objects[m.s3_key] = (jpeg(im), "image/jpeg")
        return m

    def _preview_logo_visible(self, m):
        from PIL import Image
        data = self.s3.objects[m.s3_preview_key][0]
        img = Image.open(io.BytesIO(data))
        return gallery_s3.verify_logo_visible(img, None)

    # ---- panel choice parsing / storage
    def test_parse_upload_watermark(self):
        parse = self.mod._parse_upload_watermark
        self.assertEqual(parse({}, 9),
                         {"apply": True, "size": 9.0, "opacity": 0.85,
                          "position": "left"})
        # Logo Settings default position flows when panel absent.
        self.assertEqual(parse({}, 12, "right")["position"], "right")
        self.assertEqual(
            parse({"watermark": {"apply": False, "opacity": 40,
                                 "size": 15, "position": "right"}}, 9),
            {"apply": False, "size": 15.0, "opacity": 0.40,
             "position": "right"})
        for bad in ({"watermark": {"apply": "yes"}},
                    {"watermark": {"opacity": 5}},
                    {"watermark": {"opacity": 101}},
                    {"watermark": {"size": 3}},
                    {"watermark": {"size": 30}},
                    {"watermark": {"opacity": True}},
                    {"watermark": {"position": "top"}},
                    {"watermark": {"position": 3}},
                    {"watermark": "x"}):
            with self.assertRaises(ValueError):
                parse(bad, 9)

    def test_presign_stores_choice_per_photo(self):
        r = self.client.post(
            f"/api/admin/galleries/{self.g['id']}/media/presign",
            headers=self.h, json={
                "folder": "Wedding",
                "watermark": {"apply": False, "opacity": 40, "size": 15,
                              "position": "right"},
                "files": [{"filename": "a.jpg", "size": 1000,
                           "client_index": 0}]})
        self.assertEqual(r.status_code, 201, r.get_json())
        media = self.store.list_media_by_gallery(self.g["id"])
        self.assertEqual(len(media), 1)
        self.assertFalse(media[0].wm_apply)
        self.assertEqual(media[0].wm_opacity, 0.40)
        self.assertEqual(media[0].wm_size, 15.0)
        self.assertEqual(media[0].wm_position, "right")
        bad = self.client.post(
            f"/api/admin/galleries/{self.g['id']}/media/presign",
            headers=self.h, json={
                "watermark": {"opacity": 500},
                "files": [{"filename": "b.jpg", "size": 1000,
                           "client_index": 0}]})
        self.assertEqual(bad.status_code, 400)

    # ---- derivative honours opacity / size / off / existing
    def test_opacity_and_size_change_pixels(self):
        base = photo()
        faint = gallery_s3._apply_watermark(
            base.copy(), "white", 9, "left", opacity=0.10)
        strong = gallery_s3._apply_watermark(
            base.copy(), "white", 9, "left", opacity=1.0)
        region = (0, 650, 220, 800)
        def mean(im):
            px = list(im.crop(region).getdata())
            return sum(sum(p) for p in px) / (len(px) * 3)
        self.assertGreater(mean(strong), mean(faint) + 5)
        big = gallery_s3._apply_watermark(base.copy(), "white", 25, "left")
        small = gallery_s3._apply_watermark(base.copy(), "white", 5, "left")
        self.assertGreater(mean(big), mean(small))

    def test_apply_off_adds_no_logo(self):
        m = self._media(photo(), wm_apply=False, wm_opacity=0.4,
                        wm_size=15)
        gallery_s3.generate_derivatives(m)
        self.assertFalse(m.has_logo)
        self.assertFalse(self._preview_logo_visible(m)["detected"])

    def test_apply_on_adds_visible_logo(self):
        m = self._media(photo(), wm_apply=True, wm_opacity=0.85,
                        wm_size=9)
        gallery_s3.generate_derivatives(m)
        self.assertFalse(m.has_logo)  # added, not pre-existing
        self.assertFalse(m.logo_needs_review)
        self.assertTrue(self._preview_logo_visible(m)["detected"])

    def test_existing_logo_apply_on_still_adds_logo(self):
        m = self._media(stamp(photo()), wm_apply=True, wm_size=9)
        gallery_s3.generate_derivatives(m)
        self.assertFalse(m.has_logo)
        self.assertEqual(m.logo_position, "")
        self.assertEqual(m.logo_score, 0)
        self.assertFalse(m.logo_needs_review)
        self.assertTrue(self._preview_logo_visible(m)["detected"])

    def test_bottom_logo_not_cropped_in_preview(self):
        # Logo hard against the bottom edge: preview must keep it.
        im = photo(900, 1200, (55, 60, 75))
        logo = gallery_s3._load_logo("white")
        lh = int(logo.height * 117 / logo.width)
        stamp(im, pct=13, x=10, y=1200 - lh - 4)
        m = self._media(im, wm_apply=True, wm_size=9)
        gallery_s3.generate_derivatives(m)
        self.assertFalse(m.has_logo)
        self.assertTrue(self._preview_logo_visible(m)["detected"])

    # ---- the reported bug: said has-logo, preview showed none
    def test_busy_photo_apply_on_adds_logo(self):
        from PIL import Image, ImageDraw
        random.seed(7)
        busy = Image.new("RGB", (900, 1200), (250, 240, 245))
        d = ImageDraw.Draw(busy)
        for _ in range(700):
            x, y = random.randrange(900), random.randrange(1200)
            r = random.randrange(8, 60)
            d.ellipse([x, y, x + r, y + r // 2], fill=random.choice(
                [(240, 80, 130), (250, 150, 180), (255, 255, 255),
                 (220, 40, 100), (255, 255, 255)]))
        m = self._media(busy, wm_apply=True, wm_size=9)
        gallery_s3.generate_derivatives(m)
        self.assertTrue(self._preview_logo_visible(m)["detected"])
        self.assertFalse(m.has_logo)
        self.assertFalse(m.logo_needs_review)

    def test_crop_apply_on_adds_logo(self):
        # Crop cuts original bottom logo off; Apply ON still adds.
        import json
        m = self._media(
            stamp(photo()), wm_apply=True, wm_size=9,
            edit_json=json.dumps(
                {"crop": {"x": 0, "y": 0, "w": 1, "h": 0.7}}))
        gallery_s3.generate_derivatives(m)
        self.assertFalse(m.has_logo)
        self.assertFalse(m.logo_needs_review)
        self.assertTrue(self._preview_logo_visible(m)["detected"])

    def test_faint_existing_logo_apply_on_adds_logo(self):
        # Faint original logo does not matter: Apply ON adds.
        m = self._media(stamp(photo(), opacity=0.12),
                        wm_apply=True, wm_size=9)
        gallery_s3.generate_derivatives(m)
        self.assertTrue(self._preview_logo_visible(m)["detected"])
        self.assertFalse(m.has_logo)
        self.assertFalse(m.logo_needs_review)

    def test_apply_off_adds_none_even_with_existing_logo(self):
        import json
        m = self._media(
            stamp(photo()), wm_apply=False, wm_size=9,
            edit_json=json.dumps(
                {"crop": {"x": 0, "y": 0, "w": 1, "h": 0.7}}))
        gallery_s3.generate_derivatives(m)
        self.assertFalse(m.has_logo)
        self.assertFalse(m.logo_needs_review)
        # Apply OFF honoured; crop removed original logo too.
        self.assertFalse(self._preview_logo_visible(m)["detected"])

    def test_manual_toggle_wins_and_keeps_opacity(self):
        # Upload OFF, then Add logo (force) at stored size/opacity.
        m = self._media(photo(), wm_apply=False, wm_opacity=0.4,
                        wm_size=15, logo_override="force")
        gallery_s3.generate_derivatives(m)
        # Test-only known-box check confirms faint added logo.
        self.assertFalse(m.logo_needs_review)
        from PIL import Image
        preview = Image.open(io.BytesIO(
            self.s3.objects[m.s3_preview_key][0]))
        box = gallery_s3.added_logo_box(preview.size, "white", 15, "left")
        self.assertTrue(gallery_s3.verify_logo_at_box(
            preview, "white", box)["detected"])
        # Logo OFF adds none; original printed logo remains in pixels.
        m2 = self._media(stamp(photo()), wm_apply=False,
                         logo_override="none")
        gallery_s3.generate_derivatives(m2)
        self.assertFalse(m2.has_logo)
        self.assertEqual(m2.logo_position, "")

    def test_add_logo_action_forces_even_with_existing_logo(self):
        # Add logo adds another; Logo OFF removes only added one.
        m = self._media(stamp(photo()), wm_apply=True, wm_opacity=0.85,
                        wm_size=9, logo_override="force")
        gallery_s3.generate_derivatives(m)
        self.assertFalse(m.has_logo)
        self.assertTrue(self._preview_logo_visible(m)["detected"])
        m.logo_override = "none"
        gallery_s3.generate_derivatives(m)
        self.assertFalse(m.has_logo)
        self.assertTrue(self._preview_logo_visible(m)["detected"])

    def test_toggle_while_processing_conflicts(self):
        m = GalleryMedia(gallery_id=self.g["id"], filename="p.jpg",
                         status="processing", media_type="photo")
        self.store.put_media(m)
        r = self.client.put(
            f"/api/admin/gallery-media/{m.id}/edit", headers=self.h,
            json={"edit": {}, "logo_override": "force"})
        self.assertEqual(r.status_code, 409)

    def test_legacy_detection_fields_cleared_in_payload(self):
        state = gallery_s3.normalize_logo_state(True, 0.32, True)
        self.assertEqual(state, {
            "has_logo": False, "logo_verified": False,
            "logo_stale": False, "logo_score": 0.0,
            "logo_needs_review": False})
        m = self._media(photo(), has_logo=True, logo_score=0.32,
                        logo_position="left", logo_needs_review=True,
                        wm_apply=True, wm_size=9)
        m.status = "ready"
        self.store.put_media(m)
        payload = self.mod.gallery_media_payload(m, admin=True)
        self.assertFalse(payload["has_logo"])
        self.assertFalse(payload["logo_stale"])
        self.assertFalse(payload["logo_needs_review"])
        self.assertEqual(payload["logo_score"], 0)
        self.assertEqual(payload["logo_position"], "")
        # Add logo reprocesses only this photo and adds watermark.
        r = self.client.put(
            f"/api/admin/gallery-media/{m.id}/edit", headers=self.h,
            json={"edit": {}, "logo_override": "force"})
        self.assertEqual(r.status_code, 200, r.get_json())
        m = self.store.get_media(m.id)
        self.assertTrue(m.wm_printed)
        self.assertFalse(r.get_json()["media"]["logo_repair_needed"])
        self.assertTrue(self._preview_logo_visible(m)["detected"])
        # Logo OFF reprocesses and removes added watermark.
        r = self.client.put(
            f"/api/admin/gallery-media/{m.id}/edit", headers=self.h,
            json={"edit": {}, "logo_override": "none"})
        self.assertEqual(r.status_code, 200, r.get_json())
        m = self.store.get_media(m.id)
        self.assertFalse(m.wm_printed)
        self.assertFalse(self._preview_logo_visible(m)["detected"])

    def test_stale_logo_on_no_print_repairs_once(self):
        # Legacy ready photo: UI defaults Logo ON (wm_apply True)
        # but old detection skipped printing; no printed-state meta.
        m = self._media(photo(), wm_apply=True, wm_size=9)
        m.status = "ready"
        self.s3.objects[m.s3_preview_key] = (jpeg(photo()), "image/jpeg")
        self.assertTrue(gallery_s3.logo_repair_needed(m))
        payload = self.mod.gallery_media_payload(m, admin=True)
        self.assertTrue(payload["logo_repair_needed"])
        self.assertFalse(payload["wm_printed"])
        # Bounded lazy queue: exactly this stale row, once.
        queued = []
        old_env = os.environ.get("DERIVATIVE_FUNCTION_NAME")
        old_queue = self.mod._queue_reprocess
        os.environ["DERIVATIVE_FUNCTION_NAME"] = "fn"
        self.mod._queue_reprocess = lambda items, g: queued.extend(items)
        try:
            gallery = self.store.get_gallery(self.g["id"])
            self.assertEqual(
                [x.id for x in self.mod._repair_stale_logo_media(
                    [m], gallery)], [m.id])
        finally:
            self.mod._queue_reprocess = old_queue
            if old_env is None:
                os.environ.pop("DERIVATIVE_FUNCTION_NAME", None)
            else:
                os.environ["DERIVATIVE_FUNCTION_NAME"] = old_env
        self.assertEqual([x.id for x in queued], [m.id])
        # Repair generation prints, stamps truth, rotates keys
        # (cache-bust), deletes stale derivative, no second repair.
        old_key = m.s3_preview_key
        gallery_s3.generate_derivatives(m)
        self.assertTrue(m.wm_printed)
        self.assertEqual(m.wm_state_version, 1)
        self.assertEqual(m.derivative_version, 1)
        self.assertIn("-v1", m.s3_preview_key)
        self.assertNotIn(old_key, self.s3.objects)
        self.assertTrue(self._preview_logo_visible(m)["detected"])
        self.assertFalse(gallery_s3.logo_repair_needed(m))
        # OFF -> ON again: version bumps, old versioned key removed.
        v1_key = m.s3_preview_key
        m.logo_override = "none"
        gallery_s3.generate_derivatives(m)
        self.assertFalse(m.wm_printed)
        self.assertFalse(self._preview_logo_visible(m)["detected"])
        self.assertNotIn(v1_key, self.s3.objects)
        m.logo_override = "force"
        gallery_s3.generate_derivatives(m)
        self.assertTrue(m.wm_printed)
        self.assertEqual(m.derivative_version, 3)
        self.assertTrue(self._preview_logo_visible(m)["detected"])

    def test_repair_needed_mismatch_and_processing_race(self):
        # Desired OFF but derivative printed -> repair; manual OFF wins.
        m = self._media(photo(), wm_apply=False, wm_printed=True,
                        wm_state_version=1, derivative_version=1)
        m.status = "ready"
        self.assertTrue(gallery_s3.logo_repair_needed(m))
        gallery_s3.generate_derivatives(m)
        self.assertFalse(m.wm_printed)
        self.assertFalse(gallery_s3.logo_repair_needed(m))
        # Processing rows never repair-queue (toggle 409 covers race).
        m.status = "processing"
        m.wm_state_version = 0
        self.assertFalse(gallery_s3.logo_repair_needed(m))

    def test_right_position_prints_bottom_right_only(self):
        from PIL import Image
        m = self._media(photo(), wm_apply=True, wm_opacity=0.85,
                        wm_size=15, wm_position="right")
        gallery_s3.generate_derivatives(m)
        preview = Image.open(io.BytesIO(
            self.s3.objects[m.s3_preview_key][0]))
        right_box = gallery_s3.added_logo_box(
            preview.size, "white", 15, "right")
        left_box = gallery_s3.added_logo_box(
            preview.size, "white", 15, "left")
        self.assertTrue(gallery_s3.verify_logo_at_box(
            preview, "white", right_box)["detected"])
        self.assertFalse(gallery_s3.verify_logo_at_box(
            preview, "white", left_box)["detected"])
        self.assertTrue(m.wm_printed)

    def test_per_photo_apply_position_opacity_size(self):
        # Album Settings Apply: one photo, manual choice persists,
        # derivative prints exactly that, repair metadata truthful.
        m = self._media(photo(), wm_apply=False, wm_opacity=0.85,
                        wm_size=9, wm_position="left",
                        logo_override="none")
        m.status = "ready"
        self.store.put_media(m)
        r = self.client.put(
            f"/api/admin/gallery-media/{m.id}/watermark",
            headers=self.h,
            json={"position": "right", "opacity": 40, "size": 15,
                  "logo_override": "force"})
        self.assertEqual(r.status_code, 200, r.get_json())
        m = self.store.get_media(m.id)
        self.assertEqual((m.wm_position, m.wm_opacity, m.wm_size),
                         ("right", 0.40, 15.0))
        self.assertTrue(m.wm_apply)
        self.assertTrue(m.wm_printed)
        self.assertFalse(gallery_s3.logo_repair_needed(m))
        payload = r.get_json()["media"]
        self.assertEqual(payload["wm_position"], "right")
        self.assertEqual(payload["wm_opacity"], 0.40)
        self.assertEqual(payload["wm_size"], 15.0)
        from PIL import Image
        preview = Image.open(io.BytesIO(
            self.s3.objects[m.s3_preview_key][0]))
        box = gallery_s3.added_logo_box(preview.size, "white", 15, "right")
        self.assertTrue(gallery_s3.verify_logo_at_box(
            preview, "white", box)["detected"])
        # Bad values rejected, stored choice untouched.
        for bad in ({"position": "top"}, {"opacity": 5},
                    {"size": 30}):
            r = self.client.put(
                f"/api/admin/gallery-media/{m.id}/watermark",
                headers=self.h, json=bad)
            self.assertEqual(r.status_code, 400, bad)
        m = self.store.get_media(m.id)
        self.assertEqual((m.wm_position, m.wm_opacity, m.wm_size),
                         ("right", 0.40, 15.0))
        # Processing race still 409.
        m.status = "processing"
        self.store.put_media(m)
        r = self.client.put(
            f"/api/admin/gallery-media/{m.id}/watermark",
            headers=self.h, json={"position": "left"})
        self.assertEqual(r.status_code, 409)

    def test_bulk_timing_simulation(self):
        # 12 photos, no detection; report timing, assert bounded.
        times = []
        for i in range(12):
            im = stamp(photo(base=(50 + i * 3, 55, 70))) if i % 2 \
                else photo(base=(50 + i * 3, 55, 70))
            m = self._media(im, wm_apply=True, wm_size=9)
            start = time.perf_counter()
            gallery_s3.generate_derivatives(m)
            times.append(time.perf_counter() - start)
        avg = sum(times) / len(times)
        print(f"\n[bulk-sim] 12 photos avg {avg:.3f}s/photo "
              f"max {max(times):.3f}s total {sum(times):.2f}s")
        self.assertLess(avg, 2.5)


if __name__ == "__main__":
    unittest.main()
