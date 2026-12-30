# -*- coding: utf-8 -*-
import os
import struct
import tempfile
import unittest
import zlib
from pathlib import Path

from eh_pipeline.organizer.rename_rules import (
    DEFAULT_RULESET_NAME, RenameRuleStore, ReplaceRule,
)
from eh_pipeline.organizer.simple_rename import (
    RuleError, apply_name_rules, apply_replacements, build_plan, validate_rules,
)


def _png() -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))
    raw = b"\x00\x10\x80\xc0"
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


class RuleStoreTests(unittest.TestCase):
    def test_default_store_created_and_persisted(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "data" / "rename_rulesets.json"
            store = RenameRuleStore(path)
            self.assertTrue(path.is_file())  # default rule set stored on first run
            self.assertEqual(store.names(), [DEFAULT_RULESET_NAME])
            rs = store.active()
            self.assertEqual(len(rs.rules), 4)
            self.assertEqual(rs.rules[0].pattern, "[Colorized]")
            self.assertTrue(rs.ignore_case)

    def test_add_rename_update_delete_reload(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "rename_rulesets.json"
            store = RenameRuleStore(path)
            rs2 = store.add()
            self.assertEqual(rs2.name, "规则集2")
            self.assertEqual(store.active_name, "规则集2")
            store.update_rules("规则集2", [
                ReplaceRule(r"\[x\]", "X", True),
                ReplaceRule("old", "new", False),
            ], False)
            store.rename("规则集2", "我的规则")
            self.assertEqual(store.active_name, "我的规则")
            store.save()
            again = RenameRuleStore(path)
            self.assertEqual(again.names(), ["规则集1", "我的规则"])
            self.assertEqual(again.active_name, "我的规则")
            rs = again.get("我的规则")
            self.assertFalse(rs.ignore_case)
            self.assertEqual(rs.rules[0].regex, True)
            self.assertEqual(rs.rules[1].pattern, "old")
            self.assertTrue(again.delete("我的规则"))
            self.assertEqual(again.active_name, "规则集1")
            self.assertFalse(again.delete("规则集1"))  # keep at least one
            with self.assertRaises(ValueError):
                again.rename("规则集1", "x")
                again.add("x")
                again.rename("规则集1", "x")


class CustomRuleApplyTests(unittest.TestCase):
    def test_mixed_literal_and_regex(self):
        rules = [
            ReplaceRule(r"\[Colorized\]", " 全彩", True),
            ReplaceRule("[AI]", "", False),
            ReplaceRule(r"foo(\d+)", r"bar\1", True),
        ]
        out = apply_replacements("Title [Colorized] [ai] foo12", rules)
        self.assertEqual(out, "Title  全彩  bar12")

    def test_regex_backreference_and_delete(self):
        rules = [
            ReplaceRule(r"^\(C\d+\)\s*", "", True),
            ReplaceRule(r"(\w+)-(\w+)", r"\2-\1", True),
            ReplaceRule(r"\s*\[删除\]", "", True),
        ]
        out = apply_replacements("(C99) hello-world [删除]", rules, ignore_case=True)
        self.assertEqual(out, "world-hello")

    def test_case_sensitivity(self):
        rules = [ReplaceRule("TEST", "X", False)]
        self.assertEqual(apply_replacements("test TEST", rules, ignore_case=True), "X X")
        self.assertEqual(apply_replacements("test TEST", rules, ignore_case=False), "test X")

    def test_literal_replacement_is_not_backref(self):
        rules = [ReplaceRule("[X]", r"\1", False)]
        self.assertEqual(apply_replacements("a [X] b", rules), "a \\1 b")

    def test_invalid_regex_detected(self):
        with self.assertRaises(RuleError):
            validate_rules([ReplaceRule("(", "x", True)])
        with self.assertRaises(RuleError):
            apply_replacements("abc", [ReplaceRule("(", "x", True)])

    def test_custom_rules_used_by_plan(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "pending"
            folder = work / "Book"
            folder.mkdir(parents=True)
            (folder / "[Circle] Title [Colorized].png").write_bytes(_png())
            rules = [ReplaceRule("[Colorized]", " 全彩", False), ReplaceRule("[AI]", "", False)]
            plan = build_plan(work, mode="files", clean=False, replace=True, renumber=False,
                              replace_rules=rules)
            self.assertEqual(plan.pairs[0].target.name, "[Circle] Title 全彩.png")
            # default preset list still works when replace_rules is omitted
            plan2 = build_plan(work, mode="files", clean=False, replace=True, renumber=False)
            self.assertEqual(plan2.pairs[0].target.name, "[Circle] Title 全彩.png")


if __name__ == "__main__":
    unittest.main()
