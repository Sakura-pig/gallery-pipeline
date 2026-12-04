# -*- coding: utf-8 -*-
import tempfile
import threading
import unittest
from pathlib import Path

from eh_pipeline.db import Database
from eh_pipeline.eh.client import EhClient
from eh_pipeline.models import GalleryMeta


SAMPLE_HTML = """
<a href="https://e-hentai.org/g/100/aaaaaaaaaa/">one</a>
<a href="https://e-hentai.org/g/101/bbbbbbbbbb/">two</a>
<a href="https://e-hentai.org/g/100/aaaaaaaaaa/">dup</a>
<p id="pane" nexturl="https://e-hentai.org/?next=99"></p>
"""


class ParseTests(unittest.TestCase):
    def test_pairs(self):
        pairs = EhClient.parse_pairs(SAMPLE_HTML)
        self.assertEqual(pairs, [(100, "aaaaaaaaaa"), (101, "bbbbbbbbbb")])

    def test_next(self):
        self.assertEqual(
            EhClient.parse_next(SAMPLE_HTML),
            "https://e-hentai.org/?next=99",
        )

    def test_gallery_meta(self):
        g = {
            "gid": 100, "token": "aaaaaaaaaa", "title": "A &amp; B",
            "title_jpn": "あ", "category": "Doujinshi", "uploader": "u",
            "posted": "1700000000", "filecount": "20", "filesize": 1234,
            "rating": "4.5", "tags": ["language:chinese"], "torrents": [],
        }
        m = GalleryMeta.from_gdata(g)
        self.assertEqual(m.gid, 100)
        self.assertEqual(m.title, "A & B")
        self.assertEqual(m.page_count, 20)
        self.assertEqual(m.tags_ns()["language"], ["chinese"])


class DbTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "test.db")

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def test_gallery_and_job(self):
        self.db.upsert_gallery({
            "gid": 1, "token": "t", "title": "x", "posted_at": 1,
            "page_count": 10, "size_bytes": 100, "state": "READY",
        })
        self.assertEqual(self.db.get_gallery(1)["title"], "x")
        job = self.db.create_job(1, "hash", "QB", "save")
        self.db.update_job(job, state="DOWNLOADING", progress=0.5)
        self.assertEqual(self.db.get_job(job)["state"], "DOWNLOADING")
        self.db.add_manual(1, "NO_TORRENT")
        self.assertEqual(len(self.db.list_manual("TODO")), 1)
        self.db.resolve_manual(1)
        self.assertEqual(len(self.db.list_manual("TODO")), 0)

    def test_thread_local_connection(self):
        self.db.set_setting("k", "v")
        result = {}

        def work():
            result["v"] = self.db.get_setting("k")
            self.db.close()

        t = threading.Thread(target=work)
        t.start()
        t.join()
        self.assertEqual(result["v"], "v")

    def test_clear_jobs(self):
        self.db.create_job(1, "h1", "qb", "x", "COMPLETED")
        self.db.create_job(2, "h2", "qb", "x", "DOWNLOADING")
        self.assertEqual(self.db.clear_jobs(), 1)
        states = {r["state"] for r in self.db.list_jobs()}
        self.assertEqual(states, {"DOWNLOADING"})

    def test_manual_reactivate_and_clear(self):
        self.db.add_manual(1, "NO_TORRENT")
        self.db.resolve_manual(1, "SKIPPED")
        self.assertEqual(len(self.db.list_manual("TODO")), 0)
        self.db.add_manual(1, "NO_TORRENT", reactivate=True)
        self.assertEqual(len(self.db.list_manual("TODO")), 1)
        self.assertEqual(self.db.clear_manual(), 1)
        self.assertEqual(len(self.db.list_manual("TODO")), 0)

    def test_remove_single_manual(self):
        self.db.add_manual(1, "NO_TORRENT")
        self.db.add_manual(2, "NO_TORRENT")
        self.assertEqual(self.db.remove_manual(1), 1)
        self.assertEqual([r["gid"] for r in self.db.list_manual("TODO")], [2])


if __name__ == "__main__":
    unittest.main()
