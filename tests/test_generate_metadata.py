import csv
import tempfile
import unittest
from pathlib import Path
from PIL import Image
import generate_metadata as g
import uploader as u


class MetadataTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.videos = self.root/"videos"; self.videos.mkdir()
        self.thumbs = self.root/"thumbnails"; self.thumbs.mkdir()
        self.out = self.root/"metadata.csv"
        for n in (10, 2, 1, 3):
            (self.videos/f"Trip_{n}.mp4").write_bytes(str(n).encode())
            Image.new("RGB",(30,60)).save(self.thumbs/f"Trip_{n}.png")
        self.args = ["--videos",str(self.videos),"--thumbnails",str(self.thumbs),
                     "--output",str(self.out),"--made-for-kids","false"]
    def tearDown(self):
        self.temp.cleanup()
    def test_private_defaults_and_order(self):
        self.assertEqual(g.main(self.args),0)
        jobs=u.load_jobs(self.out,self.thumbs)
        self.assertEqual([j.video.stem for j in jobs],["Trip_1","Trip_2","Trip_3","Trip_10"])
        self.assertTrue(all(j.visibility=="private" for j in jobs))
        self.assertEqual(g.main(self.args),1)
    def test_three_daily_slots_and_prepared_images(self):
        self.assertEqual(g.main(self.args+["--visibility","scheduled","--start","2099-01-01",
                                           "--prepare-thumbnails"]),0)
        with self.out.open(newline="") as f: rows=list(csv.DictReader(f))
        self.assertEqual([r["publish_at"] for r in rows],["2099-01-01 10:00","2099-01-01 13:00",
                                                         "2099-01-01 17:00","2099-01-02 10:00"])
        self.assertTrue(all(j.thumb.suffix==".jpg" for j in u.load_jobs(self.out,self.thumbs)))
    def test_missing_thumbnail_blocks_queue(self):
        (self.thumbs/"Trip_1.png").unlink()
        self.assertEqual(g.main(self.args),1)
        self.assertFalse(self.out.exists())
    def test_title_mapping(self):
        path=self.root/"titles.csv"
        with path.open("w",newline="") as f:
            w=csv.writer(f);w.writerow(["video_filename","title"])
            for v in self.videos.iterdir():w.writerow([v.name,"Title "+v.stem])
        self.assertEqual(g.main(self.args+["--titles",str(path)]),0)
        self.assertTrue(all(j.snippet["title"].startswith("Title ") for j in u.load_jobs(self.out,self.thumbs)))

if __name__=="__main__":
    unittest.main()
