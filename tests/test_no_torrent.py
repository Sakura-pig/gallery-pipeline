# -*- coding: utf-8 -*-
import base64
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from eh_pipeline.download.no_torrent import (
    ArchiverBackend, GalleryDL, cookies_to_netscape,
)

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/p9sAAAAASUVORK5CYII="
)


class _Cookie:
    def __init__(self, name, value, domain=".e-hentai.org"):
        self.name = name
        self.value = value
        self.domain = domain
        self.path = "/"
        self.secure = True
        self.expires = 0


class NoTorrentTests(unittest.TestCase):
    def test_archiver_url_is_official(self):
        req = ArchiverBackend().request(123)
        self.assertEqual(req.url, "https://e-hentai.org/archiver.php?gid=123")

    def test_archiver_url_includes_token(self):
        req = ArchiverBackend().request(123, "a b/c")
        self.assertEqual(
            req.url,
            "https://e-hentai.org/archiver.php?gid=123&token=a%20b%2Fc",
        )

    def test_cookie_netscape(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = cookies_to_netscape(
                [_Cookie("ipb_member_id", "1")], Path(tmp) / "cookies.txt"
            )
            text = p.read_text(encoding="utf-8")
            self.assertIn("# Netscape HTTP Cookie File", text)
            self.assertIn("ipb_member_id\t1", text)
            self.assertIn(".e-hentai.org\tTRUE\t/\tTRUE\t0", text)

    def test_gallery_dl_command(self):
        cmd = GalleryDL(exe="gallery-dl").command(
            "https://e-hentai.org/g/1/t/", Path("out"),
            Path("cookies.txt"), "http://127.0.0.1:10808", "1-5",
        )
        self.assertEqual(cmd[0], "gallery-dl")
        self.assertIn("-D", cmd)
        self.assertIn("--cookies", cmd)
        self.assertIn("--proxy", cmd)
        self.assertIn("--range", cmd)
        self.assertEqual(cmd[-1], "https://e-hentai.org/g/1/t/")

    def test_download_zip_mock(self):
        def fake_run(cmd, **kwargs):
            dest = Path(cmd[cmd.index("-D") + 1])
            (dest / "001.png").write_bytes(PNG)
            return subprocess.CompletedProcess(cmd, 0, "ok", "")

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "book.zip"
            with mock.patch("subprocess.run", side_effect=fake_run):
                result = GalleryDL(exe="gallery-dl").download_zip(
                    "https://e-hentai.org/g/1/t/", out
                )
            self.assertEqual(result.status, "PACKED")
            self.assertTrue(out.is_file())

    def test_download_failure(self):
        def fake_run(cmd, **kwargs):
            return subprocess.CompletedProcess(cmd, 1, "", "bad")

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch("subprocess.run", side_effect=fake_run):
                result = GalleryDL(exe="gallery-dl").download(
                    "https://e-hentai.org/g/1/t/", Path(tmp)
                )
            self.assertEqual(result.status, "ERROR")
            self.assertIn("bad", result.error)


if __name__ == "__main__":
    unittest.main()
