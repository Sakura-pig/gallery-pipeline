# -*- coding: utf-8 -*-
import tempfile
import unittest
from pathlib import Path

from eh_pipeline.config import Config
from eh_pipeline.db import Database
from eh_pipeline.download.manager import DownloadManager


class _BadQb:
    def login(self):
        pass

    def add_torrent(self, *args, **kwargs):
        raise FileNotFoundError("missing.torrent")


class _GoodQb:
    def login(self):
        pass

    def add_torrent(self, *args, **kwargs):
        pass


class ManagerTests(unittest.TestCase):
    def test_enqueue_failure_marks_job_failed(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "t.db")
            try:
                manager = DownloadManager(Config.load(), db, _BadQb())
                with self.assertRaises(FileNotFoundError):
                    manager.enqueue(1, "h", "missing.torrent")
                job = db.list_jobs()[0]
                self.assertEqual(job["state"], "FAILED")
                self.assertIn("missing.torrent", job["error"])
            finally:
                db.close()

    def test_enqueue_reuses_job_with_new_infohash(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "t.db")
            try:
                old = db.create_job(1, "old", "QB", "save", "QUEUED")
                manager = DownloadManager(Config.load(), db, _GoodQb())
                new = manager.enqueue(1, "new", "x.torrent")
                self.assertEqual(old, new)
                self.assertEqual(db.get_job(new)["infohash"], "new")
            finally:
                db.close()


if __name__ == "__main__":
    unittest.main()
