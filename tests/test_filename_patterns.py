# -*- coding: utf-8 -*-
import json
import unittest
from pathlib import Path

from eh_pipeline.organizer.filename_patterns import ordered, plan_targets

FIXTURES = Path(__file__).parent / "fixtures" / "filename_order_cases.json"


class FilenamePatternTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = json.loads(FIXTURES.read_text(encoding="utf-8"))

    def test_fixture_cases(self):
        for case in self.cases:
            if "files" not in case:
                continue
            with self.subTest(case["id"]):
                self.assertEqual(ordered(case["files"]), case["expected_order"])
                self.assertEqual(plan_targets(case["files"]), case["expected_targets"])

    def test_prefix17_is_not_kept_in_target(self):
        targets = plan_targets(["1700001.jpg", "1700002.jpg"])
        self.assertEqual(targets, ["00001.jpg", "00002.jpg"])

    def test_page_number_timestamp_is_unknown(self):
        from eh_pipeline.organizer.filename_patterns import page_number
        self.assertIsNone(page_number("IMG_20210422_125813.jpg"))


if __name__ == "__main__":
    unittest.main()
