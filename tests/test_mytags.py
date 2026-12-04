# -*- coding: utf-8 -*-
import tempfile
import unittest
from pathlib import Path

from eh_pipeline.db import Database
from eh_pipeline.models import GalleryMeta
from eh_pipeline.mytags import MyTags


def meta(tags):
    return GalleryMeta.from_gdata({"gid": 1, "token": "t", "tags": tags})


class MyTagsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "db.sqlite")
        self.db.replace_tag_prefs([
            {"tag": "f:furry", "weight": -50, "hide": True},
            {"tag": "m:yaoi", "weight": 10, "watch": True, "color": "#123456"},
        ])
        self.mt = MyTags(self.db, threshold=0)

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def test_hide(self):
        d = self.mt.evaluate(meta(["language:chinese", "female:furry"]))
        self.assertFalse(d.allowed)
        self.assertTrue(d.reason.startswith("mytags_hide"))

    def test_watch_color(self):
        d = self.mt.evaluate(meta(["language:chinese", "male:yaoi"]))
        self.assertTrue(d.allowed)
        self.assertTrue(d.watched)
        self.assertEqual(d.score, 10)
        self.assertEqual(self.mt.color("m:yaoi"), "#123456")

    def test_download_tag_wins_over_nondownload(self):
        self.db.replace_tag_prefs([
            {"tag": "male:yaoi", "weight": 10},
            {"tag": "female:furry", "weight": -50},
        ])
        self.mt.reload()
        d = self.mt.evaluate(meta(["male:yaoi", "female:furry"]))
        self.assertTrue(d.allowed)
        self.assertEqual(d.reason, "mytags_download")

    def test_nondownload_only_is_denied(self):
        self.db.replace_tag_prefs([{"tag": "female:furry", "weight": -1}])
        self.mt.reload()
        d = self.mt.evaluate(meta(["female:furry"]))
        self.assertFalse(d.allowed)
        self.assertEqual(d.reason, "mytags_nondownload")

    def test_no_match_is_allowed(self):
        d = self.mt.evaluate(meta(["language:chinese"]))
        self.assertTrue(d.allowed)


if __name__ == "__main__":
    unittest.main()
