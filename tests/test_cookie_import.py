# -*- coding: utf-8 -*-
import json
import tempfile
import unittest
from pathlib import Path

from eh_pipeline.cookie_import import (
    from_ehentai_client, from_har, from_har_dict, parse_cookie_text,
)


class CookieImportTests(unittest.TestCase):
    def test_har(self):
        har = {"log": {"entries": [
            {"request": {"url": "https://e-hentai.org/", "cookies": [
                {"name": "ipb_member_id", "value": "1", "domain": ".e-hentai.org", "path": "/"},
            ], "headers": [{"name": "Cookie", "value": "nw=1; foo=bar"}]},
             "response": {"cookies": [
                 {"name": "ipb_pass_hash", "value": "x", "domain": ".e-hentai.org", "path": "/"},
             ]}},
        ]}}
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "x.har"
            p.write_text(json.dumps(har), encoding="utf-8")
            cookies = {c["name"]: c["value"] for c in from_har(p)}
        self.assertEqual(cookies["ipb_member_id"], "1")
        self.assertEqual(cookies["ipb_pass_hash"], "x")
        self.assertEqual(cookies["nw"], "1")

    def test_client(self):
        ini = "[Other]\nIpbMemberId=123\nIpbPassHash=abc\n"
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "config.ini"
            p.write_text(ini, encoding="utf-8")
            cookies = {c["name"]: c["value"] for c in from_ehentai_client(p)}
        self.assertEqual(cookies["ipb_member_id"], "123")
        self.assertEqual(cookies["ipb_pass_hash"], "abc")


    def test_malformed_har_sections_do_not_crash(self):
        self.assertEqual(from_har_dict({"log": None}), [])
        self.assertEqual(from_har_dict({"log": {"entries": [None, 1]}}), [])
        self.assertEqual(from_har_dict([]), [])


class TextCookieTests(unittest.TestCase):
    def names(self, text):
        return {c["name"]: c["value"] for c in parse_cookie_text(text)}

    def test_cookie_header(self):
        c = self.names("ipb_member_id=1; ipb_pass_hash=abc; nw=1")
        self.assertEqual(c["ipb_member_id"], "1")
        self.assertEqual(c["ipb_pass_hash"], "abc")

    def test_set_cookie(self):
        c = self.names("Set-Cookie: ipb_member_id=1; Path=/; Domain=.e-hentai.org; Secure")
        self.assertEqual(c["ipb_member_id"], "1")

    def test_document_cookie(self):
        c = self.names('document.cookie = "ipb_member_id=1; ipb_pass_hash=abc"')
        self.assertEqual(c["ipb_member_id"], "1")

    def test_curl(self):
        c = self.names("curl -H 'Cookie: ipb_member_id=1; ipb_pass_hash=abc' https://e-hentai.org/")
        self.assertEqual(c["ipb_member_id"], "1")

    def test_json_list(self):
        c = self.names('[{"name":"ipb_member_id","value":"1","domain":".e-hentai.org"}]')
        self.assertEqual(c["ipb_member_id"], "1")

    def test_devtools_table(self):
        c = self.names("ipb_member_id\t1\nipb_pass_hash\tabc\n")
        self.assertEqual(c["ipb_member_id"], "1")
        self.assertEqual(c["ipb_pass_hash"], "abc")


if __name__ == "__main__":
    unittest.main()
