"""Fast image delivery: WebP siblings + cache headers.

JPEG preview/thumb/full remain untouched as compatibility and
download/share fallbacks; WebP is additive and best-effort.
"""
import io
import os
import sys
import unittest
from types import SimpleNamespace

os.environ.setdefault("MOMENTS_DB", "memory")
os.environ.setdefault("S3_BUCKET", "dknott-moments-media")
os.environ.setdefault("AWS_REGION", "ap-southeast-2")
os.environ.setdefault("AWS_ACCESS_KEY_ID", "test-key")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "test-secret")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gallery_s3  # noqa: E402
from test_moments_lambda import FakeS3  # noqa: E402


def photo_bytes(w=900, h=600):
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (w, h), (90, 60, 80))
    draw = ImageDraw.Draw(img)
    for i in range(0, w, 17):
        draw.line((i, 0, w - i, h), fill=(i % 256, 140, 190), width=3)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=88)
    return buf.getvalue()


class FastImagesTest(unittest.TestCase):
    def setUp(self):
        self.s3 = FakeS3()
        gallery_s3.set_client_for_tests(self.s3)

    def tearDown(self):
        gallery_s3.set_client_for_tests(None)

    def test_webp_keys_and_variants(self):
        self.assertEqual(
            gallery_s3.webp_key_for_jpeg("previews/x-p-preview-v2.jpg"),
            "previews/x-p-preview-v2.webp")
        keys = gallery_s3.build_keys("a" * 32, "p.jpg", "photo", "slug")
        self.assertTrue(keys["s3_preview_webp_key"].endswith("-preview.webp"))
        self.assertTrue(keys["s3_thumb_webp_key"].endswith("-thumb.webp"))
        media = SimpleNamespace(
            s3_preview_key="previews/x-p-preview-v2.jpg",
            s3_thumb_key="previews/x-p-thumb-v2.jpg")
        gallery_s3.put_webp_variants(self.s3, media, photo_bytes())
        self.assertEqual(media.s3_preview_webp_key,
                         "previews/x-p-preview-v2.webp")
        self.assertEqual(media.s3_thumb_webp_key,
                         "previews/x-p-thumb-v2.webp")
        for key in (media.s3_preview_webp_key, media.s3_thumb_webp_key):
            data, ctype = self.s3.objects[key]
            self.assertEqual(ctype, "image/webp")
            self.assertTrue(data.startswith(b"RIFF"))
            self.assertEqual(data[8:12], b"WEBP")

    def test_stamp_rotates_webp_keys(self):
        media = SimpleNamespace(
            derivative_version=1, wm_printed=True,
            s3_preview_key="previews/x-preview-v1.jpg",
            s3_full_key="previews/x-full-v1.jpg",
            s3_thumb_key="previews/x-thumb-v1.jpg",
            s3_preview_webp_key="previews/x-preview-v1.webp",
            s3_thumb_webp_key="previews/x-thumb-v1.webp")
        old = gallery_s3.stamp_derivative_state(media, True)
        self.assertEqual(media.s3_preview_webp_key,
                         "previews/x-preview-v2.webp")
        self.assertIn("previews/x-preview-v1.webp", old)
        self.assertIn("previews/x-thumb-v1.webp", old)

    def test_cache_headers_versioned_only_and_presign(self):
        seen = {}

        class Client:
            def put_object(self, **kw):
                seen[kw["Key"]] = kw

            def generate_presigned_url(self, op, Params, ExpiresIn):
                seen["params"] = Params
                return "https://example.test/x"

        client = Client()
        gallery_s3._put_bytes(client, "previews/x-preview-v2.webp",
                              b"x", "image/webp", tier="preview")
        self.assertEqual(seen["previews/x-preview-v2.webp"]["CacheControl"],
                         "private, max-age=31536000, immutable")
        gallery_s3._put_bytes(client, "previews/x-preview.jpg",
                              b"x", "image/jpeg", tier="preview")
        self.assertNotIn("CacheControl", seen["previews/x-preview.jpg"])
        gallery_s3._client_override = client
        try:
            gallery_s3.presigned_url("previews/x-preview-v2.webp")
        finally:
            gallery_s3._client_override = self.s3
        self.assertEqual(seen["params"]["ResponseCacheControl"],
                         "private, max-age=3600, immutable")
        self.assertEqual(seen["params"]["ResponseContentType"],
                         "image/webp")


if __name__ == "__main__":
    unittest.main()
