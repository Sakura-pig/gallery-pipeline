# -*- coding: utf-8 -*-
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from eh_pipeline.config import Config
from eh_pipeline.gui.service import Service
from eh_pipeline.http import Response
from eh_pipeline.models import GalleryMeta


class _FakeEh:
    def __init__(self, meta):
        self.meta = meta

    def search(self, *args, **kwargs):
        return [self.meta]


class ServiceScanTests(unittest.TestCase):
    def test_service_loads_saved_cookie_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "secrets").mkdir()
            (root / "secrets" / "cookies.json").write_text(
                '{"cookies":[{"name":"ipb_member_id","value":"1",'
                '"domain":".e-hentai.org","path":"/"}]}',
                encoding="utf-8",
            )
            cfg = Config({
                "app": {
                    "data_dir": str(root / "data"),
                    "work_dir": str(root / "work"),
                    "inbox_dir": str(root / "inbox"),
                    "quarantine_dir": str(root / "quarantine"),
                    "torrent_dir": str(root / "torrents"),
                },
                "download": {"qb": {"url": ""}},
                "tags": {"db_file": str(root / "missing.gz")},
            }, root)
            service = Service(cfg)
            try:
                self.assertIn("ipb_member_id", {c.name for c in service.http.cookies})
            finally:
                service.close()

    def test_null_gallery_title_does_not_crash_views(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = Config({
                "app": {
                    "data_dir": str(root / "data"),
                    "work_dir": str(root / "work"),
                    "inbox_dir": str(root / "inbox"),
                    "quarantine_dir": str(root / "quarantine"),
                    "torrent_dir": str(root / "torrents"),
                },
                "download": {"qb": {"url": ""}},
                "tags": {"db_file": str(root / "missing.gz")},
            }, root)
            service = Service(cfg)
            try:
                service.db.upsert_gallery({
                    "gid": 1, "token": "t", "title": None,
                    "state": "READY",
                })
                service.db.create_job(1, "h", "QB", "save", "QUEUED")
                service.db.add_manual(1, "NO_TORRENT")
                self.assertEqual(service.jobs()[0]["title"], "")
                self.assertEqual(service.manual()[0]["title"], "")
            finally:
                service.close()

    def test_archiver_preview_skips_unknown_size(self):
        html = """
        <h1>Unknown Size</h1>
        <p>Current Funds:</p><p>100 GP</p>
        <form action="https://e-hentai.org/archiver.php?gid=1&amp;token=t" method="post">
        <input type="hidden" name="dltype" value="org" />
        <input type="submit" name="dlcheck" value="Download Original Archive" />
        </form>
        """
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = Config({
                "app": {
                    "data_dir": str(root / "data"),
                    "work_dir": str(root / "work"),
                    "inbox_dir": str(root / "inbox"),
                    "quarantine_dir": str(root / "quarantine"),
                    "torrent_dir": str(root / "torrents"),
                },
                "download": {"qb": {"url": ""}},
                "tags": {"db_file": str(root / "missing.gz")},
            }, root)
            service = Service(cfg)
            try:
                service.db.upsert_gallery({
                    "gid": 1, "token": "t", "title": "x", "state": "MANUAL",
                })
                with mock.patch.object(
                    service.http, "get",
                    return_value=Response(200, "u", {}, html.encode()),
                ):
                    preview = service.archiver_preview([1], 50)
                self.assertEqual(preview["items"][0]["status"], "SKIP")
                self.assertIn("unknown size", preview["items"][0]["error"])
            finally:
                service.close()

    def test_scan_does_not_resolve_manual_without_valid_torrent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = Config({
                "app": {
                    "data_dir": str(root / "data"),
                    "work_dir": str(root / "work"),
                    "inbox_dir": str(root / "inbox"),
                    "quarantine_dir": str(root / "quarantine"),
                    "torrent_dir": str(root / "torrents"),
                },
                "download": {"qb": {"url": ""}},
                "tags": {"db_file": str(root / "missing.gz")},
            }, root)
            service = Service(cfg)
            try:
                service.db.add_manual(1, "NO_TORRENT")
                service.eh = _FakeEh(GalleryMeta.from_gdata({
                    "gid": 1, "token": "t", "title": "x", "category": "Doujinshi",
                    "posted": 1, "filecount": 1, "filesize": 1,
                    "tags": ["language:chinese"],
                    "torrents": [{"hash": "bad"}],
                }))
                service.scan("language:chinese", 1, {"Doujinshi"}, 1, 0, "24h")
                self.assertEqual(len(service.db.list_manual("TODO")), 1)
            finally:
                service.close()


if __name__ == "__main__":
    unittest.main()
