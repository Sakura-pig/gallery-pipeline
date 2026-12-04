# -*- coding: utf-8 -*-
import time
import unittest

from eh_pipeline.filters import FilterSet, TimeWindow, normalize_tag, scan_state_key
from eh_pipeline.models import GalleryMeta


def meta(tags, title="Title", category="Doujinshi", posted=0, uploader="u"):
    return GalleryMeta.from_gdata({
        "gid": 1, "token": "t", "title": title, "title_jpn": "",
        "category": category, "uploader": uploader, "posted": posted,
        "tags": tags,
    })


CFG = {
    "default_action": "allow",
    "rules": [
        {"id": "only_chinese", "action": "deny", "priority": 1000,
         "when": {"not": {"tag": "language:chinese"}}},
        {"id": "deny_furry", "action": "deny", "priority": 100,
         "when": {"tag": "f:furry"}},
        {"id": "allow_yaoi_cross", "action": "allow", "priority": 200,
         "when": {"all": [
             {"tag": "m:yaoi"},
             {"any": [{"tag": "m:crossdressing"}, {"tag": "m:otokonoko"}]},
         ]}},
    ],
}


class FilterTests(unittest.TestCase):
    def setUp(self):
        self.fs = FilterSet.from_config(CFG)

    def test_normalize(self):
        self.assertEqual(normalize_tag("f:furry"), "female:furry")
        self.assertEqual(normalize_tag("Female:Furry"), "female:furry")

    def test_exclude_uploaders_case_insensitive(self):
        fs = FilterSet.from_config({
            "default_action": "allow",
            "exclude_uploaders": ["BadUser"],
            "rules": [],
        })
        self.assertFalse(fs.evaluate(meta(["language:chinese"], uploader="baduser")).allowed)
        self.assertTrue(fs.evaluate(meta(["language:chinese"], uploader="gooduser")).allowed)

    def test_chinese_only(self):
        d = self.fs.evaluate(meta(["language:english"]))
        self.assertFalse(d.allowed)
        self.assertEqual(d.rule_id, "only_chinese")

    def test_furry_denied(self):
        d = self.fs.evaluate(meta(["language:chinese", "female:furry"]))
        self.assertFalse(d.allowed)
        self.assertEqual(d.rule_id, "deny_furry")

    def test_yaoi_cross_overrides_furry(self):
        d = self.fs.evaluate(meta([
            "language:chinese", "female:furry",
            "male:yaoi", "male:crossdressing",
        ]))
        self.assertTrue(d.allowed)
        self.assertEqual(d.rule_id, "allow_yaoi_cross")

    def test_default(self):
        d = self.fs.evaluate(meta(["language:chinese"]))
        self.assertTrue(d.allowed)
        self.assertEqual(d.rule_id, "default")


WCFG = {
    "default_action": "deny",
    "rules": [
        {"id": "only_chinese", "action": "deny", "priority": 1000,
         "when": {"not": {"tag": "language:chinese"}}},
        {"id": "allow_crossdress_over_yaoi", "action": "allow", "priority": 200,
         "when": {"weighted": {"min": 10, "tags": [
             {"tag": "m:crossdressing", "weight": 10},
             {"tag": "m:yaoi", "weight": 5},
         ]}}},
        {"id": "deny_yaoi_only", "action": "deny", "priority": 150,
         "when": {"tag": "m:yaoi"}},
    ],
}


class WeightedTests(unittest.TestCase):
    def setUp(self):
        self.fs = FilterSet.from_config(WCFG)

    def test_both_allows(self):
        d = self.fs.evaluate(meta(["language:chinese", "m:yaoi", "m:crossdressing"]))
        self.assertTrue(d.allowed)
        self.assertEqual(d.rule_id, "allow_crossdress_over_yaoi")

    def test_only_yaoi_denies(self):
        d = self.fs.evaluate(meta(["language:chinese", "m:yaoi"]))
        self.assertFalse(d.allowed)
        self.assertEqual(d.rule_id, "deny_yaoi_only")

    def test_no_tag_denies_default(self):
        d = self.fs.evaluate(meta(["language:chinese"]))
        self.assertFalse(d.allowed)
        self.assertEqual(d.rule_id, "default")

    def test_order_matters(self):
        cfg = {
            "default_action": "deny",
            "rules": [
                {"id": "allow", "action": "allow", "priority": 200,
                 "when": {"weighted": {"min": 10, "tags": [
                     {"tag": "m:yaoi", "weight": 5},
                     {"tag": "m:crossdressing", "weight": 10},
                 ]}}},
                {"id": "deny_yaoi", "action": "deny", "priority": 100,
                 "when": {"tag": "m:yaoi"}},
            ],
        }
        d = FilterSet.from_config(cfg).evaluate(
            meta(["language:chinese", "m:yaoi", "m:crossdressing"])
        )
        self.assertFalse(d.allowed)
        self.assertEqual(d.rule_id, "deny_yaoi")

    def test_malformed_weighted_tag_is_ignored(self):
        cfg = {"rules": [{"id": "x", "action": "allow", "when": {
            "weighted": {"min": 1, "tags": [None, {"tag": "m:yaoi"}]}
        }}]}
        d = FilterSet.from_config(cfg).evaluate(meta(["m:yaoi"]))
        self.assertTrue(d.allowed)
        self.assertEqual(d.rule_id, "x")

    def test_malformed_rule_is_ignored(self):
        fs = FilterSet.from_config({
            "default_action": "deny",
            "rules": [None, {"id": "bad", "when": "not-a-dict"}],
        })
        d = fs.evaluate(meta(["language:chinese"]))
        self.assertFalse(d.allowed)
        self.assertEqual(d.rule_id, "default")

    def test_malformed_boolean_group_is_false(self):
        fs = FilterSet.from_config({
            "default_action": "deny",
            "rules": [{"id": "bad", "action": "allow",
                       "when": {"all": "not-a-list"}}],
        })
        d = fs.evaluate(meta(["language:chinese"]))
        self.assertFalse(d.allowed)
        self.assertEqual(d.rule_id, "default")

    def test_non_string_tag_is_ignored(self):
        fs = FilterSet.from_config({
            "rules": [{"id": "x", "action": "allow",
                       "when": {"tag": "m:yaoi"}}],
        })
        d = fs.evaluate(meta([None, 1, "m:yaoi"]))
        self.assertTrue(d.allowed)


class TimeTests(unittest.TestCase):
    def test_since_last(self):
        w = TimeWindow.from_config({"mode": "since_last_scan"}, 1000, now=5000)
        self.assertEqual(w.after, 1000)
        self.assertTrue(w.contains(1000))
        self.assertFalse(w.contains(999))

    def test_hours(self):
        w = TimeWindow.from_config({"mode": "hours", "hours": 2}, None, now=10000)
        self.assertEqual(w.after, 10000 - 7200)

    def test_absolute(self):
        w = TimeWindow.from_config(
            {"mode": "absolute", "after": "2026-11-01", "before": "2026-12-01"},
            None,
        )
        self.assertIsNotNone(w.after)
        self.assertIsNotNone(w.before)
        self.assertLess(w.after, w.before)

    def test_scan_key_per_query(self):
        k1 = scan_state_key("language:chinese", {"Doujinshi"}, CFG)
        k2 = scan_state_key("language:english", {"Doujinshi"}, CFG)
        self.assertNotEqual(k1, k2)
        self.assertTrue(k1.startswith("last_scan_at:"))


if __name__ == "__main__":
    unittest.main()
