"""Server-side bulk ZIP: one archive, PIN-role permissions, album /
all-photos / all-videos scopes, job reuse, locked albums, missing
originals skipped. Memory store + FakeS3 (multipart), no AWS."""
import io
import os
import sys
import unittest
import zipfile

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
import zip_export  # noqa: E402
from store import GalleryMedia, MemoryStore, set_store_for_tests  # noqa: E402
from test_moments_lambda import FakeS3  # noqa: E402


class ZipExportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import app as app_module
        cls.mod = app_module
        cls.app = app_module.app

    def setUp(self):
        os.environ.pop("DERIVATIVE_FUNCTION_NAME", None)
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
                             json={"name": "Ram Yash"}, headers=self.h)
        self.g = g.get_json()["gallery"]
        self.client.put(f"/api/admin/galleries/{self.g['id']}/passcode",
                        json={"passcode": "4021", "guest_passcode": "2468"},
                        headers=self.h)
        # 3 photos (2 Wedding incl. duplicate name, 1 Haldi), 1 video.
        specs = [
            ("DSC_1.jpg", "photo", "Wedding", b"original-1"),
            ("DSC_1.jpg", "photo", "Wedding", b"original-2"),
            ("DSC_2.jpg", "photo", "Haldi", b"original-3"),
            ("film.mp4", "video", "", b"video-bytes"),
        ]
        self.media = []
        for i, (name, kind, folder, data) in enumerate(specs):
            m = GalleryMedia(
                gallery_id=self.g["id"], filename=name, media_type=kind,
                status="ready", folder=folder,
                s3_key=f"originals/{i}-{name}",
                s3_preview_key=f"previews/{i}-preview.jpg",
                s3_full_key=f"previews/{i}-full.jpg",
                size_bytes=len(data))
            self.store.put_media(m)
            self.s3.objects[m.s3_key] = (data, "application/octet-stream")
            self.s3.objects[m.s3_full_key] = (b"optimized-%d" % i, "image/jpeg")
            self.media.append(m)

    def tearDown(self):
        gallery_s3.set_client_for_tests(None)

    def _token(self, pin):
        resp = self.client.post(f"/api/gallery/{self.g['slug']}/unlock",
                                json={"passcode": pin})
        self.assertEqual(resp.status_code, 200, resp.get_json())
        return {"Authorization": f"Bearer {resp.get_json()['token']}"}

    def _set_modes(self, client_mode, guest_mode):
        gallery = self.store.get_gallery(self.g["id"])
        gallery.client_download = client_mode
        gallery.guest_download = guest_mode

    def _zip_names(self, payload):
        self.assertEqual(payload["state"], "ready", payload)
        self.assertIn("download_url", payload)
        self.assertEqual(payload["download_expires_in"], 3600)
        zip_key, _ = zip_export.export_keys(self.g["id"], payload["job_id"])
        data, ctype = self.s3.objects[zip_key]
        self.assertEqual(ctype, "application/zip")
        archive = zipfile.ZipFile(io.BytesIO(data))
        self.assertIsNone(archive.testzip())
        return archive

    def test_all_photos_one_zip_optimized_for_guest(self):
        self._set_modes("originals", "optimized")
        resp = self.client.post(f"/api/gallery/{self.g['slug']}/zip",
                                json={"kind": "photo"},
                                headers=self._token("2468"))
        self.assertEqual(resp.status_code, 200, resp.get_json())
        archive = self._zip_names(resp.get_json())
        self.assertEqual(sorted(archive.namelist()), [
            "Haldi/DSC_2.jpg", "Wedding/DSC_1 (2).jpg", "Wedding/DSC_1.jpg"])
        # Optimized copies, never the originals, for the guest PIN.
        self.assertTrue(archive.read("Wedding/DSC_1.jpg").startswith(b"optimized"))
        self.assertEqual(resp.get_json()["file_count"], 3)
        self.assertEqual(resp.get_json()["percent"], 100)

    def test_album_zip_originals_for_client_flat_names(self):
        self._set_modes("originals", "optimized")
        resp = self.client.post(
            f"/api/gallery/{self.g['slug']}/zip",
            json={"kind": "photo", "album": "Wedding"},
            headers=self._token("4021"))
        archive = self._zip_names(resp.get_json())
        self.assertEqual(sorted(archive.namelist()),
                         ["DSC_1 (2).jpg", "DSC_1.jpg"])
        self.assertEqual(
            {archive.read(n) for n in archive.namelist()},
            {b"original-1", b"original-2"})
        self.assertIn("Wedding", resp.get_json()["filename"])

    def test_all_videos_zip(self):
        self._set_modes("optimized", "optimized")
        resp = self.client.post(f"/api/gallery/{self.g['slug']}/zip",
                                json={"kind": "video"},
                                headers=self._token("2468"))
        archive = self._zip_names(resp.get_json())
        self.assertEqual(archive.namelist(), ["Wedding Videos/film.mp4"])
        self.assertEqual(archive.read("Wedding Videos/film.mp4"), b"video-bytes")

    def test_downloads_off_and_no_token_refused(self):
        self._set_modes("off", "off")
        resp = self.client.post(f"/api/gallery/{self.g['slug']}/zip",
                                json={"kind": "photo"},
                                headers=self._token("4021"))
        self.assertEqual(resp.status_code, 403)
        resp = self.client.post(f"/api/gallery/{self.g['slug']}/zip",
                                json={"kind": "photo"})
        self.assertEqual(resp.status_code, 401)

    def test_guest_cannot_collect_client_zip(self):
        self._set_modes("originals", "optimized")
        created = self.client.post(f"/api/gallery/{self.g['slug']}/zip",
                                   json={"kind": "photo"},
                                   headers=self._token("4021")).get_json()
        resp = self.client.get(
            f"/api/gallery/{self.g['slug']}/zip/{created['job_id']}",
            headers=self._token("2468"))
        self.assertEqual(resp.status_code, 404)
        resp = self.client.get(
            f"/api/gallery/{self.g['slug']}/zip/{created['job_id']}",
            headers=self._token("4021"))
        self.assertEqual(resp.status_code, 200)
        self.assertIn("download_url", resp.get_json())

    def test_same_selection_reuses_one_build(self):
        self._set_modes("optimized", "optimized")
        headers = self._token("2468")
        first = self.client.post(f"/api/gallery/{self.g['slug']}/zip",
                                 json={"kind": "photo"}, headers=headers)
        zip_key, _ = zip_export.export_keys(
            self.g["id"], first.get_json()["job_id"])
        built = self.s3.objects[zip_key]
        second = self.client.post(f"/api/gallery/{self.g['slug']}/zip",
                                  json={"kind": "photo"}, headers=headers)
        self.assertEqual(second.get_json()["job_id"],
                         first.get_json()["job_id"])
        self.assertIs(self.s3.objects[zip_key], built)  # not rebuilt

    def test_locked_album_excluded_and_refused(self):
        self._set_modes("originals", "originals")
        gallery = self.store.get_gallery(self.g["id"])
        gallery.album_meta_json = '{"Haldi": {"locked": true}}'
        resp = self.client.post(f"/api/gallery/{self.g['slug']}/zip",
                                json={"kind": "photo"},
                                headers=self._token("4021"))
        archive = self._zip_names(resp.get_json())
        self.assertNotIn("Haldi/DSC_2.jpg", archive.namelist())
        resp = self.client.post(
            f"/api/gallery/{self.g['slug']}/zip",
            json={"kind": "photo", "album": "Haldi"},
            headers=self._token("4021"))
        self.assertEqual(resp.status_code, 403)

    def test_missing_original_skipped_not_corrupt(self):
        self._set_modes("originals", "originals")
        del self.s3.objects[self.media[2].s3_key]  # Haldi original gone
        resp = self.client.post(f"/api/gallery/{self.g['slug']}/zip",
                                json={"kind": "photo"},
                                headers=self._token("4021"))
        payload = resp.get_json()
        archive = self._zip_names(payload)
        self.assertEqual(payload["file_count"], 2)
        self.assertEqual(payload["skipped_count"], 1)
        self.assertNotIn("Haldi/DSC_2.jpg", archive.namelist())

    def test_worker_refuses_after_downloads_turned_off(self):
        self._set_modes("originals", "originals")
        gallery = self.store.get_gallery(self.g["id"])
        entries = zip_export.select_entries(
            gallery, self.store.list_media_by_gallery(gallery.id),
            "photo", None, "originals")
        job_id = zip_export.job_id_for(gallery.id, "client", "photo",
                                       None, "originals", entries)
        zip_export.write_status(gallery.id, job_id, zip_export.new_status(
            gallery, job_id, "client", "photo", None, "originals", entries))
        gallery.client_download = "off"  # photographer revokes mid-build
        result = zip_export.build_zip(self.store, {
            "gallery_id": gallery.id, "job_id": job_id, "role": "client",
            "kind": "photo", "album": "", "mode": "originals"})
        self.assertEqual(result["state"], "failed")
        zip_key, _ = zip_export.export_keys(gallery.id, job_id)
        self.assertNotIn(zip_key, self.s3.objects)

    def test_zip64_framing_for_large_entry(self):
        # Header/descriptor/central framing only (no 4 GB fixture):
        # a >=4 GiB entry must carry ZIP64 extras Python can parse
        # back from the central directory structure.
        dos_time, dos_date = zip_export._dos_datetime()
        header, zip64 = zip_export._local_header(
            b"big.jpg", 5 * 1024 ** 3, 0, dos_time, dos_date)
        self.assertTrue(zip64)
        self.assertIn(b"\x01\x00\x10\x00", header)  # zip64 extra, 16 bytes
        descriptor = zip_export._descriptor(123, 5 * 1024 ** 3, True)
        self.assertEqual(len(descriptor), 24)
        central = zip_export._central_directory(
            [{"name_bytes": b"big.jpg", "crc": 123,
              "size": 5 * 1024 ** 3, "offset": 0}], dos_time, dos_date)
        self.assertIn(b"\x01\x00\x10\x00", central)
        eocd = zip_export._end_of_central(1, len(central), 5 * 1024 ** 3)
        self.assertGreater(len(eocd), 22)  # ZIP64 EOCD + locator present

    def test_worker_status_role_survives_unreadable_status(self):
        # Live 28 Dec: Derivative IAM lacked s3:GetObject exports/*,
        # read_status returned None, worker overwrote status without
        # role, polling then returned ZIP not found.
        self._set_modes("originals", "optimized")
        gallery = self.store.get_gallery(self.g["id"])
        entries = zip_export.select_entries(
            gallery, self.store.list_media_by_gallery(gallery.id),
            "photo", None, "originals")
        job_id = zip_export.job_id_for(gallery.id, "client", "photo",
                                       None, "originals", entries)
        original = zip_export.read_status
        zip_export.read_status = lambda *_: None
        try:
            result = zip_export.build_zip(self.store, {
                "gallery_id": gallery.id, "job_id": job_id,
                "role": "client", "kind": "photo", "album": "",
                "mode": "originals"})
        finally:
            zip_export.read_status = original
        self.assertEqual(result["state"], "ready")
        status = zip_export.read_status(gallery.id, job_id)
        self.assertEqual(status["role"], "client")
        resp = self.client.get(
            f"/api/gallery/{self.g['slug']}/zip/{job_id}",
            headers=self._token("4021"))
        self.assertEqual(resp.status_code, 200, resp.get_json())


if __name__ == "__main__":
    unittest.main()
