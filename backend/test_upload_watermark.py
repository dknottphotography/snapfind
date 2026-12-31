"""ve.ai-style upload watermark panel + logo visibility verification.

Regression for: system said "already has logo" but gallery preview
showed none (false positive / cropped-out / washed-out logo).
Memory store + FakeS3, no AWS."""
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
        gallery_s3._DETECT_CACHE.clear()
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
                         {"apply": True, "size": 9.0, "opacity": 0.85})
        self.assertEqual(
            parse({"watermark": {"apply": False, "opacity": 40,
                                 "size": 15}}, 9),
            {"apply": False, "size": 15.0, "opacity": 0.40})
        for bad in ({"watermark": {"apply": "yes"}},
                    {"watermark": {"opacity": 5}},
                    {"watermark": {"opacity": 101}},
                    {"watermark": {"size": 3}},
                    {"watermark": {"size": 30}},
                    {"watermark": {"opacity": True}},
                    {"watermark": "x"}):
            with self.assertRaises(ValueError):
                parse(bad, 9)

    def test_presign_stores_choice_per_photo(self):
        r = self.client.post(
            f"/api/admin/galleries/{self.g['id']}/media/presign",
            headers=self.h, json={
                "folder": "Wedding",
                "watermark": {"apply": False, "opacity": 40, "size": 15},
                "files": [{"filename": "a.jpg", "size": 1000,
                           "client_index": 0}]})
        self.assertEqual(r.status_code, 201, r.get_json())
        media = self.store.list_media_by_gallery(self.g["id"])
        self.assertEqual(len(media), 1)
        self.assertFalse(media[0].wm_apply)
        self.assertEqual(media[0].wm_opacity, 0.40)
        self.assertEqual(media[0].wm_size, 15.0)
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

    def test_existing_logo_skips_and_is_visible(self):
        m = self._media(stamp(photo()), wm_apply=True, wm_size=9)
        gallery_s3.generate_derivatives(m)
        self.assertTrue(m.has_logo)
        self.assertEqual(m.logo_position, "left")
        self.assertGreater(m.logo_score, 0.44)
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
        self.assertTrue(m.has_logo, m.logo_score)
        self.assertTrue(self._preview_logo_visible(m)["detected"])

    # ---- the reported bug: said has-logo, preview showed none
    def test_busy_false_positive_never_silently_skips(self):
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
        det = gallery_s3.detect_existing_logo_detailed(busy)
        m = self._media(busy, wm_apply=True, wm_size=9)
        gallery_s3.generate_derivatives(m)
        # Whatever the scan said, the delivered preview must show a
        # logo (added if the "existing" one was not really visible),
        # and state must not claim a visible existing logo falsely.
        visible = self._preview_logo_visible(m)
        self.assertTrue(visible["detected"],
                        (det, m.has_logo, m.logo_needs_review))
        if not det["detected"]:
            self.assertFalse(m.has_logo)

    def test_cropped_out_logo_reprocessed_with_watermark(self):
        # Existing bottom logo + free crop that cuts the bottom off:
        # derivative would show no logo -> must add watermark and
        # flag review, never silently skip.
        import json
        m = self._media(
            stamp(photo()), wm_apply=True, wm_size=9,
            edit_json=json.dumps(
                {"crop": {"x": 0, "y": 0, "w": 1, "h": 0.7}}))
        gallery_s3.generate_derivatives(m)
        self.assertFalse(m.has_logo)
        self.assertTrue(m.logo_needs_review)
        self.assertTrue(self._preview_logo_visible(m)["detected"])

    def test_faint_existing_logo_not_claimed_visible(self):
        # Very faint existing logo (washed out): either verified
        # visible, or watermark added + review. Never has_logo with
        # an invisible preview.
        m = self._media(stamp(photo(), opacity=0.12),
                        wm_apply=True, wm_size=9)
        gallery_s3.generate_derivatives(m)
        visible = self._preview_logo_visible(m)["detected"]
        self.assertTrue(visible, (m.has_logo, m.logo_needs_review))
        if m.has_logo:
            self.assertTrue(visible)

    def test_apply_off_existing_invisible_flags_review(self):
        import json
        m = self._media(
            stamp(photo()), wm_apply=False, wm_size=9,
            edit_json=json.dumps(
                {"crop": {"x": 0, "y": 0, "w": 1, "h": 0.7}}))
        gallery_s3.generate_derivatives(m)
        self.assertFalse(m.has_logo)
        self.assertTrue(m.logo_needs_review)
        # Apply OFF is honoured: no logo added either.
        self.assertFalse(self._preview_logo_visible(m)["detected"])

    def test_manual_toggle_wins_and_keeps_opacity(self):
        # Upload OFF at 40% opacity, then Album Logo ON (force):
        # reprints at stored size/opacity; has_logo stays truthful.
        m = self._media(photo(), wm_apply=False, wm_opacity=0.4,
                        wm_size=15, logo_override="force")
        gallery_s3.generate_derivatives(m)
        # 40% opacity is below the strict full-scan colour gate, but
        # targeted known-box verification must confirm it visible.
        self.assertFalse(m.logo_needs_review)
        from PIL import Image
        preview = Image.open(io.BytesIO(
            self.s3.objects[m.s3_preview_key][0]))
        box = gallery_s3.added_logo_box(preview.size, "white", 15, "left")
        self.assertTrue(gallery_s3.verify_logo_at_box(
            preview, "white", box)["detected"])
        # Toggle OFF on a photo with an original logo: state must
        # still record the original logo (not erased).
        m2 = self._media(stamp(photo()), wm_apply=False,
                         logo_override="none")
        gallery_s3.generate_derivatives(m2)
        self.assertTrue(m2.has_logo)
        self.assertEqual(m2.logo_position, "left")

    def test_toggle_while_processing_conflicts(self):
        m = GalleryMedia(gallery_id=self.g["id"], filename="p.jpg",
                         status="processing", media_type="photo")
        self.store.put_media(m)
        r = self.client.put(
            f"/api/admin/gallery-media/{m.id}/edit", headers=self.h,
            json={"edit": {}, "logo_override": "force"})
        self.assertEqual(r.status_code, 409)

    # ---- stale pre-0.44 state: "32% match, adding skipped", no logo
    def test_stale_32pct_state_not_verified(self):
        state = gallery_s3.normalize_logo_state(True, 0.32, False)
        self.assertFalse(state["has_logo"])
        self.assertFalse(state["logo_verified"])
        self.assertTrue(state["logo_stale"])
        self.assertTrue(state["logo_needs_review"])
        self.assertEqual(state["logo_score"], 0.32)
        # Verified state passes through; no-logo state is untouched.
        ok = gallery_s3.normalize_logo_state(True, 0.82, False)
        self.assertTrue(ok["has_logo"] and ok["logo_verified"])
        self.assertFalse(ok["logo_stale"] or ok["logo_needs_review"])
        none = gallery_s3.normalize_logo_state(False, 0.32, False)
        self.assertFalse(none["has_logo"] or none["logo_stale"]
                         or none["logo_needs_review"])

    def test_stale_payload_and_one_photo_toggle_recheck(self):
        # DSC_5084-style row: processed under old 0.32 threshold,
        # preview shows no logo. Payload must not claim existing
        # logo; Logo ON reprocesses only this photo and adds it.
        m = self._media(photo(), has_logo=True,
                        logo_score=0.32, logo_position="left",
                        wm_apply=True, wm_size=9)
        m.status = "ready"
        self.store.put_media(m)
        payload = self.mod.gallery_media_payload(m, admin=True)
        self.assertFalse(payload["has_logo"])
        self.assertTrue(payload["logo_stale"])
        self.assertTrue(payload["logo_needs_review"])
        self.assertFalse(payload["logo_verified"])
        r = self.client.put(
            f"/api/admin/gallery-media/{m.id}/edit", headers=self.h,
            json={"edit": {}, "logo_override": "force"})
        self.assertEqual(r.status_code, 200, r.get_json())
        media = r.get_json()["media"]
        self.assertFalse(media["logo_stale"])
        self.assertTrue(self._preview_logo_visible(m)["detected"])

    def test_stale_crop_recheck_adds_logo(self):
        # Applying a crop also rechecks one stale photo: rescan at
        # the verified threshold finds no logo, so watermark prints.
        m = self._media(photo(), has_logo=True,
                        logo_score=0.32, wm_apply=True, wm_size=9)
        m.status = "ready"
        self.store.put_media(m)
        r = self.client.put(
            f"/api/admin/gallery-media/{m.id}/edit", headers=self.h,
            json={"edit": {"crop": {"x": 0, "y": 0, "w": 1, "h": 0.9}}})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertFalse(r.get_json()["media"]["logo_stale"])
        self.assertTrue(self._preview_logo_visible(m)["detected"])

    def test_detect_cache_idempotent(self):
        im = stamp(photo())
        sha = gallery_s3.sha256_bytes(jpeg(im))
        a = gallery_s3.detect_cached(im, sha)
        b = gallery_s3.detect_cached(photo(), sha)  # same key: cached
        self.assertEqual(a, b)
        self.assertTrue(a["detected"])
        self.assertIsNotNone(a["box"])

    def test_bulk_timing_simulation(self):
        # 12 photos scan+verify; report timing, assert bounded.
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
