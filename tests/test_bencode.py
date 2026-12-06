# -*- coding: utf-8 -*-
import hashlib
import unittest

from eh_pipeline.bencode import BencodeError, bdecode, bencode
from eh_pipeline.models import candidate_score, parse_torrent


class BencodeTests(unittest.TestCase):
    def test_roundtrip(self):
        obj = {b"a": 1, b"b": [b"x", 2], b"c": {b"d": b"y"}}
        self.assertEqual(bdecode(bencode(obj)), obj)

    def test_trailing(self):
        with self.assertRaises(BencodeError):
            bdecode(b"i1eX")

    def test_bad(self):
        with self.assertRaises(BencodeError):
            bdecode(b"i1")

    def test_boolean_is_not_valid_bencode(self):
        with self.assertRaises(BencodeError):
            bencode(True)


class TorrentTests(unittest.TestCase):
    def _blob(self):
        info = {
            b"name": b"book.zip",
            b"piece length": 16384,
            b"pieces": b"0" * 20,
            b"length": 12345,
        }
        meta = {b"announce": b"http://ehtracker.org/123/announce", b"info": info}
        return bencode(meta), hashlib.sha1(bencode(info)).hexdigest()

    def test_parse_single_file(self):
        blob, infohash = self._blob()
        t = parse_torrent(blob, infohash)
        self.assertEqual(t.name, "book.zip")
        self.assertEqual(t.total_bytes, 12345)
        self.assertEqual(t.file_count, 1)
        self.assertIn(infohash, t.magnet)
        self.assertIn("ehtracker.org", t.magnet)

    def test_infohash_mismatch(self):
        blob, _ = self._blob()
        with self.assertRaises(ValueError):
            parse_torrent(blob, "0" * 40)

    def test_size_fit(self):
        now = 1_800_000_000
        exact = candidate_score(1000, now - 86400, 1000, now, "a.zip")
        tiny = candidate_score(100, now - 86400, 1000, now, "a.zip")
        self.assertGreater(exact, tiny)


if __name__ == "__main__":
    unittest.main()
