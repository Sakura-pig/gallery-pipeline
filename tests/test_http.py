# -*- coding: utf-8 -*-
import tempfile
import unittest
from pathlib import Path

from eh_pipeline.http import HttpClient


class HttpCookieTests(unittest.TestCase):
    def test_netscape_httponly(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "cookies.txt"
            p.write_text(
                "# Netscape HTTP Cookie File\n"
                "#HttpOnly_.e-hentai.org\tTRUE\t/\tTRUE\t0\tipb_member_id\t123\n",
                encoding="utf-8",
            )
            client = HttpClient()
            self.assertEqual(client.load_cookies(p), 1)
            self.assertEqual(
                {c.name: c.value for c in client.cookies}["ipb_member_id"], "123"
            )


if __name__ == "__main__":
    unittest.main()
