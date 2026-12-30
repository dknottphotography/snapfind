import os, sys, unittest
os.environ.setdefault("MOMENTS_DB","memory"); os.environ.setdefault("S3_BUCKET","dknott-moments-media")
os.environ.setdefault("AWS_REGION","ap-southeast-2"); os.environ.setdefault("AWS_ACCESS_KEY_ID","test-key")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY","test-secret"); os.environ.setdefault("ADMIN_EMAIL","admin@test.local")
os.environ.setdefault("ADMIN_PASSWORD","admin-pass-123"); os.environ.setdefault("JWT_SECRET","test-jwt-secret")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gallery_s3
from store import GalleryMedia, MemoryStore, User, set_store_for_tests
from test_moments_lambda import FakeS3
import zip_export

class AlbumFolderEndpointsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import app as m; cls.mod=m; cls.app=m.app
    def setUp(self):
        self.store=MemoryStore(); set_store_for_tests(self.store); self.mod._admin_ensured=False
        self.s3=FakeS3(); gallery_s3.set_client_for_tests(self.s3); self.client=self.app.test_client()
        r=self.client.post("/api/auth/login",json={"email":"admin@test.local","password":"admin-pass-123"})
        self.h={"Authorization":f"Bearer {r.get_json()['token']}"}
        self.g=self.client.post("/api/admin/galleries",json={"name":"Asha Ravi"},headers=self.h).get_json()["gallery"]
        self.media=[]
        for i,folder in enumerate(["Haldi","Haldi","Wedding"]):
            m=GalleryMedia(gallery_id=self.g["id"],filename=f"p{i}.jpg",status="ready",folder=folder,s3_key=f"originals/p{i}.jpg",s3_preview_key=f"previews/p{i}.jpg",s3_full_key=f"full/p{i}.jpg")
            self.store.put_media(m); self.s3.objects[m.s3_key]=(b"x","image/jpeg"); self.media.append(m)
        self.client.put(f"/api/admin/galleries/{self.g['id']}/passcode",json={"passcode":"4021"},headers=self.h)
    def tearDown(self): gallery_s3.set_client_for_tests(None)
    def url(self,suffix): return f"/api/admin/galleries/{self.g['id']}/folder/{suffix}"
    def guest(self):
        token=self.client.post(f"/api/gallery/{self.g['slug']}/unlock",json={"passcode":"4021"}).get_json()["token"]
        return self.client.get(f"/api/gallery/{self.g['slug']}/media",headers={"Authorization":f"Bearer {token}"}).get_json()

    def test_cover_set_reset_invalid_cross_album(self):
        r=self.client.put(self.url("cover"),json={"folder":"Haldi","media_id":self.media[1].id},headers=self.h)
        self.assertEqual(r.status_code,200,r.get_json())
        self.assertEqual(r.get_json()["gallery"]["album_meta"]["Haldi"]["cover_media_id"],self.media[1].id)
        listed=self.client.get("/api/admin/galleries",headers=self.h).get_json()["galleries"][0]
        self.assertEqual(listed["album_meta"]["Haldi"]["cover_media_id"],self.media[1].id)
        cross=self.client.put(self.url("cover"),json={"folder":"Haldi","media_id":self.media[2].id},headers=self.h)
        self.assertEqual(cross.status_code,400)
        missing=self.client.put(self.url("cover"),json={"folder":"Nope","media_id":None},headers=self.h)
        self.assertEqual(missing.status_code,404)
        reset=self.client.put(self.url("cover"),json={"folder":"Haldi","media_id":None},headers=self.h)
        self.assertIsNone(reset.get_json()["cover_media_id"])

    def test_lock_guest_and_zip_exclusion_download(self):
        self.client.put(self.url("cover"),json={"folder":"Wedding","media_id":self.media[2].id},headers=self.h)
        r=self.client.post(self.url("lock"),json={"folder":"Haldi","locked":True},headers=self.h)
        self.assertEqual(r.status_code,200,r.get_json())
        guest=self.guest()
        self.assertEqual(guest["locked_folders"],["Haldi"])
        self.assertEqual([m["filename"] for m in guest["media"]],["p2.jpg"])
        self.assertNotIn("Haldi",guest["folders"])
        self.assertEqual(guest["album_meta"]["Wedding"]["cover_media_id"],self.media[2].id)
        self.assertEqual(guest["counts"]["total"],1)
        gallery=self.store.get_gallery(self.g["id"])
        entries=zip_export.select_entries(gallery,self.media,"photo",None,"optimized")
        self.assertEqual([e["media_id"] for e in entries],[self.media[2].id])
        with self.assertRaises(zip_export.ZipExportError):
            zip_export.select_entries(gallery,self.media,"photo","Haldi","optimized")
        dl=self.client.get(self.url("download")+"?folder=Haldi",headers=self.h)
        self.assertEqual(dl.status_code,200,dl.get_json())
        self.assertEqual(len(dl.get_json()["files"]),2)
        self.assertTrue(all(f["download_url"] for f in dl.get_json()["files"]))

    def test_rename_moves_media_meta_and_validates(self):
        self.client.post(self.url("lock"),json={"folder":"Haldi","locked":True},headers=self.h)
        r=self.client.patch(self.url("rename"),json={"folder":"Haldi","new_name":"Turmeric"},headers=self.h)
        self.assertEqual(r.status_code,200,r.get_json())
        self.assertEqual(self.store.get_media(self.media[0].id).folder,"Turmeric")
        self.assertTrue(r.get_json()["gallery"]["album_meta"]["Turmeric"]["locked"])
        dup=self.client.patch(self.url("rename"),json={"folder":"Turmeric","new_name":"Wedding"},headers=self.h)
        self.assertEqual(dup.status_code,409)
        general=self.client.patch(self.url("rename"),json={"folder":"General","new_name":"X"},headers=self.h)
        self.assertIn(general.status_code,(400,404))

    def test_view_only_and_unauth_blocked(self):
        other=User(name="Second",email="second@test.local",role="admin",product="moments")
        other.set_password("second-pass-123"); self.store.put_user(other)
        self.client.patch(f"/api/admin/galleries/{self.g['id']}/settings",json={"collaborators":[{"email":"second@test.local","role":"view"}]},headers=self.h)
        login=self.client.post("/api/auth/login",json={"email":"second@test.local","password":"second-pass-123"})
        oh={"Authorization":f"Bearer {login.get_json()['token']}"}
        for method,suffix,body in [("put","cover",{"folder":"Haldi","media_id":self.media[0].id}),("post","lock",{"folder":"Haldi","locked":True}),("patch","rename",{"folder":"Haldi","new_name":"X"})]:
            r=getattr(self.client,method)(self.url(suffix),json=body,headers=oh)
            self.assertEqual(r.status_code,403,(suffix,r.get_json()))
        self.assertEqual(self.client.get(self.url("download")+"?folder=Haldi",headers=oh).status_code,403)
        self.assertEqual(self.client.put(self.url("cover"),json={"folder":"Haldi","media_id":None}).status_code,401)
        self.assertEqual(self.client.get(self.url("download")+"?folder=Haldi").status_code,401)

if __name__=="__main__": unittest.main()
