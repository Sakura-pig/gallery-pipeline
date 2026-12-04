# -*- coding: utf-8 -*-
import json
import unittest
from pathlib import Path

from eh_pipeline.organizer.archive_names import parse_archive_name

FIXTURES = Path(__file__).parent / "fixtures" / "archive_name_cases.json"


class ArchiveNameTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = json.loads(FIXTURES.read_text(encoding="utf-8"))

    def test_cases(self):
        for case in self.cases:
            with self.subTest(case["file"]):
                parsed = parse_archive_name(case["file"])
                if case.get("excluded"):
                    self.assertIsNone(parsed)
                    continue
                self.assertIsNotNone(parsed)
                for key in ("event", "circle", "artist", "title",
                            "language", "edition", "scanlator",
                            "needs_review", "review_reason"):
                    if key in case:
                        self.assertEqual(getattr(parsed, key), case[key], key)
                for key in ("uncensored", "color"):
                    if key in case:
                        self.assertEqual(getattr(parsed, key), case[key])

    def test_canonical_fallback(self):
        parsed = parse_archive_name(
            "[Circle (Artist)] Title (Series) [無修正].zip"
        )
        self.assertEqual(parsed.canonical_fallback(), "[Circle (Artist)] Title (Series) 无修")

    def test_flags_order_and_dl_removed(self):
        parsed = parse_archive_name("[C] Title [全彩] [無修正] [DL版].zip")
        self.assertEqual(parsed.canonical_fallback(), "[C] Title 无修 全彩")

    def test_temp_file_excluded(self):
        self.assertIsNone(parse_archive_name("x.zip.bt.xltd"))
        self.assertIsNone(parse_archive_name("x.mp4"))


if __name__ == "__main__":
    unittest.main()
