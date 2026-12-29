import csv
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import uploader as u

class Response:
    def __init__(self,status=200,body=None,headers=None):
        self.status_code=status
        self.body=body or {}
        self.headers=headers or {}
    def json(self):
        return self.body

class FakeYouTube:
    def __init__(self):
        self.uploads=0
        self.offset=0
        self.thumbnail=False
        self.status={"privacyStatus":"private"}
        self.break_once=False
        self.vid="mockVideo"
        self.uri="https://www.googleapis.com/upload/youtube/v3/videos?upload_id=mock"
        self.calls=[]
    def request(self,method,url,**kw):
        self.calls.append((method,url))
        if method=="POST" and url==u.UPLOAD+"/videos":
            self.uploads+=1
            assert kw["json"]["status"]["privacyStatus"]=="private"
            return Response(headers={"Location":self.uri})
        if url==self.uri:
            range_=kw["headers"]["Content-Range"]
            total=int(range_.split("/")[-1])
            if range_.startswith("bytes */"):
                if self.offset==total:
                    return Response(201,{"id":self.vid})
                return Response(308,headers={"Range":f"bytes=0-{self.offset-1}"} if self.offset else {})
            start=int(range_.split()[1].split("-")[0])
            assert start==self.offset
            self.offset+=len(kw["data"])
            if self.break_once:
                self.break_once=False
                raise OSError("simulated disconnect after acceptance")
            if self.offset==total:
                return Response(201,{"id":self.vid})
            return Response(308,headers={"Range":f"bytes=0-{self.offset-1}"})
        if method=="GET" and url==u.API+"/videos":
            return Response(body={"items":[{"id":self.vid,"status":self.status,
                   "snippet":{"channelId":"UCtest"},"processingDetails":{"processingStatus":"succeeded"}}]})
        if method=="POST" and url==u.UPLOAD+"/thumbnails/set":
            self.thumbnail=True
            return Response()
        if method=="PUT" and url==u.API+"/videos":
            assert self.thumbnail
            self.status=kw["json"]["status"]
            return Response(body={"id":self.vid})
        raise AssertionError((method,url))

class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)
        self.v=self.root/"test.mp4"; self.v.write_bytes(b"0123456789")
        self.t=self.root/"test.png"; self.t.write_bytes(b"\x89PNG\r\n\x1a\n"+b"test")
        self.csv=self.root/"metadata.csv"
        self.row=dict(video="test.mp4",thumbnail="",title="Test",description="Sample",tags="one|two",
                    category_id="28",made_for_kids="false",visibility="private",publish_at="",short="false")
    def tearDown(self):
        self.tmp.cleanup()
    def write(self,*rows):
        with self.csv.open("w",newline="") as f:
            w=csv.DictWriter(f,fieldnames=u.FIELDS);w.writeheader();w.writerows(rows)
    def job(self,**changes):
        self.write(dict(self.row,**changes))
        return u.load_jobs(self.csv,self.root)[0]
    def test_timezone(self):
        self.assertEqual(u.schedule("2027-01-03 17:00"),"2027-01-03T16:00:00Z")
        self.assertEqual(u.schedule("2027-07-03 17:00"),"2027-07-03T15:00:00Z")
    def test_dst(self):
        for s in ("2027-03-28 02:30","2027-10-31 02:30"):
            with self.assertRaises(u.Problem): u.schedule(s)
        self.assertEqual(u.schedule("2027-10-31T02:30+01:00"),"2027-10-31T01:30:00Z")
    def test_expired(self):
        with self.assertRaises(u.Problem): u.check_future("2000-01-01T00:00:00Z")
    def test_matching(self):
        self.assertEqual(self.job().thumb,self.t)
        (self.root/"test.jpg").write_bytes(b"\xff\xd8\xffx")
        with self.assertRaises(u.Problem): self.job()
    def test_duplicate(self):
        self.write(self.row,self.row)
        with self.assertRaisesRegex(u.Problem,"Duplicate"): u.load_jobs(self.csv,self.root)
    def test_invalid_kids(self):
        with self.assertRaises(u.Problem): self.job(made_for_kids="")
    def test_dry_run_no_auth(self):
        self.job()
        with patch("uploader.auth",side_effect=AssertionError("network forbidden")):
            self.assertEqual(u.main(["--csv",str(self.csv),"--thumbnails",str(self.root)]),0)
    def test_live_requires_channel(self):
        self.job()
        with patch("uploader.auth",side_effect=AssertionError("network forbidden")):
            self.assertEqual(u.main(["--execute","--csv",str(self.csv),"--thumbnails",str(self.root)]),1)
    def test_public_requires_permission(self):
        self.job(visibility="public")
        with patch("uploader.auth") as auth:
            self.assertEqual(u.main(["--execute","--channel-id","UCtest","--csv",str(self.csv),"--thumbnails",str(self.root)]),1)
            auth.assert_not_called()
    def test_resume_and_duplicate(self):
        j=self.job(visibility="public")
        f=FakeYouTube();f.break_once=True
        db=self.root/"db.sqlite"
        a=u.Journal(db)
        with patch("uploader.CHUNK",4):
            with self.assertRaises(u.Problem): u.run_job(f,a,"UCtest",j,0)
            a.close()
            a=u.Journal(db)
            u.run_job(f,a,"UCtest",j,0)
            self.assertEqual(a.get("UCtest",j.digest)["stage"],"done")
            self.assertTrue(f.thumbnail)
            self.assertEqual(f.status["privacyStatus"],"public")
            u.run_job(f,a,"UCtest",j,0)
            self.assertEqual(f.uploads,1)
        a.close()
    def test_unknown_start_blocks(self):
        j=self.job()
        a=u.Journal(self.root/"db.sqlite");a.reserve("UCtest",j)
        f=FakeYouTube()
        with self.assertRaisesRegex(u.Problem,"uncertain"): u.run_job(f,a,"UCtest",j,0)
        self.assertEqual(f.uploads,0); a.close()
    def test_private_before_thumbnail_error(self):
        j=self.job(visibility="public")
        a=u.Journal(self.root/"db.sqlite");f=FakeYouTube()
        old=f.request
        def fail(method,url,**kw):
            if url==u.UPLOAD+"/thumbnails/set":return Response(403)
            return old(method,url,**kw)
        f.request=fail
        with self.assertRaises(u.Problem):u.run_job(f,a,"UCtest",j,0)
        self.assertEqual(a.get("UCtest",j.digest)["stage"],"uploaded")
        self.assertEqual(f.status["privacyStatus"],"private")
        f.request=old
        u.run_job(f,a,"UCtest",j,0)
        self.assertEqual(f.uploads,1);a.close()
    def test_final_response_lost(self):
        j=self.job()
        a=u.Journal(self.root/"db.sqlite");f=FakeYouTube();f.break_once=True
        with self.assertRaises(u.Problem):u.run_job(f,a,"UCtest",j,0)
        u.run_job(f,a,"UCtest",j,0)
        self.assertEqual(f.uploads,1); a.close()
    def test_schedule(self):
        j=self.job(visibility="scheduled",publish_at="2099-01-01 17:00")
        a=u.Journal(self.root/"db.sqlite");f=FakeYouTube()
        u.run_job(f,a,"UCtest",j,0)
        self.assertEqual(f.status["privacyStatus"],"private")
        self.assertEqual(f.status["publishAt"],"2099-01-01T16:00:00Z")
        a.close()
    def test_expired_schedule_does_not_publish(self):
        j=self.job(visibility="scheduled",publish_at="2000-01-01 17:00")
        a=u.Journal(self.root/"db.sqlite");f=FakeYouTube()
        a.reserve("UCtest",j);a.set("UCtest",j.digest,"thumbnail",video_id=f.vid)
        u.run_job(f,a,"UCtest",j,0)
        self.assertEqual(a.get("UCtest",j.digest)["stage"],"schedule_pending")
        self.assertEqual(f.status["privacyStatus"],"private")
        u.run_job(f,a,"UCtest",j,0)
        self.assertEqual(f.uploads,0)
        a.close()
    def test_expired_new_upload_stops_before_api(self):
        j=self.job(visibility="scheduled",publish_at="2000-01-01 17:00")
        a=u.Journal(self.root/"db.sqlite");f=FakeYouTube()
        with self.assertRaisesRegex(u.Problem,"expired"): u.run_job(f,a,"UCtest",j,0)
        self.assertEqual(f.uploads,0)
        self.assertIsNone(a.get("UCtest",j.digest))
        a.close()
    def test_schedule_not_confirmed(self):
        j=self.job(visibility="scheduled",publish_at="2099-01-01 17:00")
        a=u.Journal(self.root/"db.sqlite");f=FakeYouTube()
        old=f.request
        def not_confirmed(method,url,**kw):
            if method=="PUT" and url==u.API+"/videos": return Response()
            return old(method,url,**kw)
        f.request=not_confirmed
        u.run_job(f,a,"UCtest",j,0)
        self.assertEqual(a.get("UCtest",j.digest)["stage"],"schedule_pending")
        u.run_job(f,a,"UCtest",j,0)
        self.assertEqual(f.uploads,1)
        a.close()
    def test_playlist_existing_member_skips_insert(self):
        session=FakeYouTube()
        u.add_playlist_video(session,("PLtest",{"already"}),"already")
        self.assertEqual(session.calls,[])
    def test_playlist_add_only_once(self):
        class PlaylistAPI:
            def __init__(self): self.insertions=0
            def request(self,method,url,**kw):
                assert method=="POST" and url==u.API+"/playlistItems"
                assert kw["json"]["snippet"]["resourceId"]["videoId"]=="new"
                self.insertions+=1
                return Response(201)
        f=PlaylistAPI()
        playlist=("PLtest",set())
        u.add_playlist_video(f,playlist,"new")
        u.add_playlist_video(f,playlist,"new")
        self.assertEqual(f.insertions,1)
    def test_max_videos_skips_journaled_entries(self):
        first=self.job()
        second_path=self.root/"second.mp4"; second_path.write_bytes(b"second")
        third_path=self.root/"third.mp4"; third_path.write_bytes(b"third")
        self.write(self.row,dict(self.row,video="second.mp4",thumbnail="test.png"),
                   dict(self.row,video="third.mp4",thumbnail="test.png"))
        jobs=u.load_jobs(self.csv,self.root)
        state=self.root/".state";state.mkdir()
        a=u.Journal(state/"uploads.sqlite3")
        a.reserve("UCtest",first);a.set("UCtest",first.digest,"done",video_id="already")
        a.close()
        f=FakeYouTube()
        with patch("uploader.auth",return_value=f), patch("uploader.identify",return_value=("UCtest","Test")):
            result=u.main(["--execute","--channel-id","UCtest","--max-videos","1","--csv",str(self.csv),
                           "--thumbnails",str(self.root),"--state-dir",str(state)])
        self.assertEqual(result,0)
        a=u.Journal(state/"uploads.sqlite3")
        self.assertEqual(a.get("UCtest",jobs[1].digest)["stage"],"done")
        self.assertIsNone(a.get("UCtest",jobs[2].digest))
        a.close()
        self.assertEqual(f.uploads,1)
    def test_quota_rejected_start_can_retry_without_duplicate(self):
        j=self.job()
        a=u.Journal(self.root/"db.sqlite");f=FakeYouTube()
        original=f.request
        def deny(method,url,**kw):
            if method=="POST" and url==u.UPLOAD+"/videos":
                return Response(403,{"error":{"errors":[{"reason":"quotaExceeded"}]}})
            return original(method,url,**kw)
        f.request=deny
        with self.assertRaisesRegex(u.Problem,"explicitly rejected"):
            u.run_job(f,a,"UCtest",j,0)
        self.assertIsNone(a.get("UCtest",j.digest))
        f.request=original
        u.run_job(f,a,"UCtest",j,0)
        self.assertEqual(f.uploads,1)
        a.close()
    def test_ambiguous_network_start_still_blocks_retry(self):
        j=self.job()
        a=u.Journal(self.root/"db.sqlite");f=FakeYouTube()
        original=f.request
        def fail(method,url,**kw):
            if method=="POST" and url==u.UPLOAD+"/videos": raise OSError("Uncertain response")
            return original(method,url,**kw)
        f.request=fail
        with self.assertRaises(u.Problem): u.run_job(f,a,"UCtest",j,0)
        self.assertEqual(a.get("UCtest",j.digest)["stage"],"starting")
        f.request=original
        with self.assertRaisesRegex(u.Problem,"uncertain"):u.run_job(f,a,"UCtest",j,0)
        self.assertEqual(f.uploads,0)
        a.close()
    def test_bad_uri(self):
        with self.assertRaises(u.Problem):u.validate_uri("https://example.com/upload")
    def test_fingerprint_blocks_changed_metadata(self):
        j=self.job()
        a=u.Journal(self.root/"db.sqlite");f=FakeYouTube()
        u.run_job(f,a,"UCtest",j,0)
        j2=self.job(title="Changed")
        with self.assertRaises(u.Problem):u.run_job(f,a,"UCtest",j2,0)
        self.assertEqual(f.uploads,1);a.close()

if __name__=="__main__":unittest.main()
