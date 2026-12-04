# -*- coding: utf-8 -*-
import tempfile
import unittest
from pathlib import Path

from eh_pipeline.download.archiver import (
    ArchiverClient, parse_archiver_page,
)
from eh_pipeline.http import Response

HTML = """
<h1>Test Gallery</h1>
<p>Current Funds:</p><p>1,234 GP &nbsp; 56 Credits</p>
<div>Download Cost: &nbsp; <strong>153 GP</strong></div>
<form action="https://e-hentai.org/archiver.php?gid=1&amp;token=t" method="post">
<input type="hidden" name="dltype" value="org" />
<div><input type="submit" name="dlcheck" value="Download Original Archive" /></div>
</form>
<p>Estimated Size: <strong>7.29 MiB</strong></p>
<div>Download Cost: &nbsp; <strong>11 GP</strong></div>
<form action="https://e-hentai.org/archiver.php?gid=1&amp;token=t" method="post">
<input type="hidden" name="dltype" value="res" />
<div><input type="submit" name="dlcheck" value="Download Resample Archive" /></div>
</form>
<p>Estimated Size: <strong>501.8 KiB</strong></p>
<form id="invalidate_form" action="https://e-hentai.org/archiver.php?gid=1&amp;token=t" method="post"><input type="hidden" id="invalidate_sessions" name="invalidate_sessions" value="0" /></form>
<p>You unlocked an <strong>original</strong> download of this archive on <strong>now</strong> [<a href="#">cancel</a>]</p>
"""


class FakeHttp:
    def __init__(self):
        self.posts = []

    def get(self, url, **kwargs):
        return Response(200, url, {}, HTML.encode())

    def post(self, url, data=None, **kwargs):
        self.posts.append(data)
        if data and data.get("invalidate_sessions"):
            return Response(200, url, {}, b"ok")
        return Response(200, url, {}, b"PK\x03\x04zip")


class ArchiverTests(unittest.TestCase):
    def test_parse_options_and_funds(self):
        page = parse_archiver_page(HTML, 1, "t", "https://e-hentai.org/archiver.php?gid=1&token=t")
        self.assertEqual(page.title, "Test Gallery")
        self.assertEqual(page.gp, 1234)
        self.assertEqual(page.credits, 56)
        self.assertTrue(page.unlocked)
        self.assertEqual([o.kind for o in page.options], ["org", "res"])
        self.assertEqual(page.options[0].cost_gp, 153)
        self.assertEqual(page.options[0].size_bytes, int(7.29 * 1024 ** 2))
        self.assertEqual(page.options[1].cost_gp, 11)
        self.assertEqual(page.options[1].size_bytes, int(501.8 * 1024))

    def test_download_confirm_and_zip(self):
        with tempfile.TemporaryDirectory() as tmp:
            http = FakeHttp()
            client = ArchiverClient(http)
            page = client.fetch(1, "t")
            result = client.download(page, "org", tmp)
            self.assertEqual(result.status, "CONFIRM")
            result = client.download(page, "org", tmp, confirmed=True)
            self.assertEqual(result.status, "DOWNLOADED")
            self.assertTrue(result.path.is_file())
            self.assertEqual(result.path.read_bytes(), b"PK\x03\x04zip")

    def test_reset_sessions(self):
        http = FakeHttp()
        client = ArchiverClient(http)
        page = client.fetch(1, "t")
        client.reset_sessions(page)
        self.assertEqual(http.posts[-1], {"invalidate_sessions": "1"})

    def test_unknown_cost_is_not_downloaded(self):
        page = parse_archiver_page(
            HTML.replace("153 GP", "").replace("11 GP", ""),
            1, "t", "https://e-hentai.org/archiver.php?gid=1&token=t",
        )
        with tempfile.TemporaryDirectory() as tmp:
            result = ArchiverClient(FakeHttp()).download(page, "org", tmp, confirmed=True)
        self.assertEqual(result.status, "ERROR")
        self.assertIn("unknown GP", result.error)


if __name__ == "__main__":
    unittest.main()
