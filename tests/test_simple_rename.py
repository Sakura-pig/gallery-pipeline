# -*- coding: utf-8 -*-
import os
import struct
import tempfile
import time
import unittest
import zlib
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication
except ImportError:  # pragma: no cover
    QApplication = None

from eh_pipeline.organizer.simple_rename import (
    apply_name_rules, apply_rules, build_plan, clean_markers, undo_batch,
)


def _png(w: int = 4, h: int = 4) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))
    raw = b"".join(b"\x00" + b"\x10\x80\xc0" * w for _ in range(h))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def make(folder: Path, names: list[str]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for n in names:
        (folder / n).write_bytes(_png())


class SimpleRenameRuleTests(unittest.TestCase):
    def test_clean_and_replace_match_common_preset(self):
        self.assertEqual(
            apply_name_rules("(C99) [Circle (Artist)] Title [Chinese] [DL版]"),
            "[Circle (Artist)] Title",
        )
        # leading [Digital ... (Artist)] bracket stays protected
        self.assertEqual(
            apply_name_rules("[Digital Lover (Artist)] Title [Uncensored]"),
            "[Digital Lover (Artist)] Title",
        )
        self.assertEqual(apply_name_rules("[Circle] Title [Colorized] [AI]"), "[Circle] Title 全彩")
        self.assertEqual(apply_name_rules("Title [無修正]"), "Title 无修")
        self.assertEqual(clean_markers("[Circle] Title (COMIC X)"), "[Circle] Title")

    def test_renumber_per_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "pending"
            book = work / "Book"
            make(book, ["x.png", "y.png"])
            make(book / "sub", ["a.png", "b.png"])
            plan = build_plan(work, mode="files", renumber=True, start=1, width=3)
            targets = {p.source.relative_to(book).as_posix(): p.target.name for p in plan.pairs}
            self.assertEqual(targets["x.png"], "001.png")
            self.assertEqual(targets["y.png"], "002.png")
            self.assertEqual(targets["sub/a.png"], "001.png")
            self.assertEqual(targets["sub/b.png"], "002.png")
            self.assertEqual(plan.conflicts, 0)

    def test_clean_only_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "pending"
            book = work / "Book"
            make(book, ["(C99) [Circle (Artist)] Title [Chinese] [Colorized].png"])
            plan = build_plan(work, mode="files", clean=True, replace=True, renumber=False)
            self.assertEqual(len(plan.pairs), 1)
            self.assertEqual(plan.pairs[0].target.name, "[Circle (Artist)] Title 全彩.png")
            self.assertEqual(plan.changed, 1)

    def test_conflict_blocks_apply(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "pending"
            book = work / "Book"
            make(book, ["[Circle] Title.png", "(C99) [Circle] Title.png", "1.png"])
            plan = build_plan(work, mode="files", clean=True, replace=True, renumber=False)
            # "(C99) [Circle] Title.png" would become "[Circle] Title.png" which exists (unchanged)
            self.assertEqual(plan.conflicts, 1)
            plan2, count, errors = apply_rules(work, mode="files", renumber=False)
            self.assertEqual(count, 0)
            self.assertTrue(errors)
            self.assertTrue((book / "(C99) [Circle] Title.png").exists())

    def test_apply_and_undo(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "pending"
            book = work / "Book"
            make(book, ["x.png", "y.png"])
            plan, count, errors = apply_rules(work, mode="files", renumber=True, start=1, width=3)
            self.assertEqual((count, errors), (2, []))
            self.assertEqual(sorted(p.name for p in book.iterdir()), ["001.png", "002.png"])
            batch = [(str(p.source), str(p.target)) for p in plan.changed_pairs]
            undone, uerrors = undo_batch(batch)
            self.assertEqual((undone, uerrors), (2, []))
            self.assertEqual(sorted(p.name for p in book.iterdir()), ["x.png", "y.png"])

    def test_folder_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "pending"
            make(work / "(C99) [Circle] Title [Chinese]", ["1.png"])
            plan = build_plan(work, mode="folders")
            self.assertEqual(len(plan.pairs), 1)
            self.assertEqual(plan.pairs[0].target.name, "[Circle] Title")
            self.assertEqual(plan.changed, 1)


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class SimpleRenamePageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _wait(self, cond, timeout=6.0):
        end = time.time() + timeout
        while time.time() < end:
            self.app.processEvents()
            if cond():
                return True
            time.sleep(0.01)
        return bool(cond())

    def test_page_preview_controls(self):
        from eh_pipeline.config import Config
        from eh_pipeline.gui.simple_rename_page import SimpleRenamePage

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root / "pending"
            make(work / "Book", ["x.png", "y.png"])
            cfg = Config({
                "app": {"data_dir": str(root / "data")},
                "archive_processing": {"work_dir": str(work), "output_dir": str(root / "out")},
            }, root)
            page = SimpleRenamePage(cfg)
            self.assertIsNone(page.plan)  # lazy: no scan in constructor
            page.refresh_preview()
            self.assertTrue(self._wait(lambda: page.plan is not None and page.plan.total == 2))
            app = self.app
            app.processEvents()
            self.assertEqual(page.table.rowCount(), 2)
            self.assertTrue(page.apply_btn.isEnabled())
            self.assertFalse(page.undo_btn.isEnabled())
            # ruleset editor is visible only while "② 替换 / 删除" is checked
            self.assertFalse(page.rules_panel.isHidden())
            page.replace_chk.setChecked(False)
            app.processEvents()
            self.assertTrue(page.rules_panel.isHidden())
            page.replace_chk.setChecked(True)
            app.processEvents()
            self.assertFalse(page.rules_panel.isHidden())
            self.assertFalse(page.rules_body.isHidden())
            # collapsible header: body hides, header (panel) stays visible
            page.rules_toggle_btn.setChecked(False)
            app.processEvents()
            self.assertTrue(page.rules_body.isHidden())
            self.assertFalse(page.rules_panel.isHidden())
            page.rules_toggle_btn.setChecked(True)
            app.processEvents()
            self.assertFalse(page.rules_body.isHidden())
            # turning renumber off -> debounced auto preview shows cleaned names instead
            page.renumber_chk.setChecked(False)
            self.assertTrue(self._wait(lambda: page.plan is not None and page.plan.changed == 0))
            app.processEvents()
            self.assertEqual(page.table.rowCount(), 0)
            self.assertFalse(page.apply_btn.isEnabled())
            # folder mode disables renumber control
            page.mode_combo.setCurrentIndex(page.mode_combo.findData("folders"))
            app.processEvents()
            self.assertFalse(page.renumber_chk.isEnabled())
            page.shutdown()
            page.close()

    def test_ruleset_add_edit_persist_and_switch(self):
        from eh_pipeline.config import Config
        from eh_pipeline.gui.simple_rename_page import SimpleRenamePage
        from eh_pipeline.organizer.rename_rules import RenameRuleStore

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root / "pending"
            make(work / "Book", ["x.png"])
            cfg = Config({
                "app": {"data_dir": str(root / "data")},
                "archive_processing": {"work_dir": str(work), "output_dir": str(root / "out")},
            }, root)
            page = SimpleRenamePage(cfg)
            self.assertEqual(page.ruleset_combo.count(), 1)
            self.assertEqual(page.rules_table.rowCount(), 4)  # default 常用 rules
            # new rule set with one mixed rule
            page._new_ruleset()
            self.assertEqual(page.ruleset_combo.count(), 2)
            self.assertEqual(page.rules_table.rowCount(), 1)
            page.renumber_chk.setChecked(False)
            page.rules_table.item(0, 0).setText("x")
            page.rules_table.item(0, 1).setText("renamed")
            page._rules_save_timer.stop()
            page._save_ruleset(False)
            stored = RenameRuleStore(cfg.path("app.data_dir") / "rename_rulesets.json")
            self.assertEqual(stored.names(), ["规则集1", "规则集2"])
            self.assertEqual(stored.active_name, "规则集2")
            self.assertEqual(stored.active().rules[0].pattern, "x")
            self.assertEqual(stored.active().rules[0].replacement, "renamed")
            self.assertFalse(stored.active().rules[0].regex)
            page.refresh_preview()
            self.assertTrue(self._wait(
                lambda: page.plan is not None and page.plan.changed == 1
                and page.plan.pairs[0].target.name == "renamed.png"
            ))
            # switch back to rule set 1 -> default [Colorized] etc., no "x" rule
            idx = page.ruleset_combo.findData("规则集1")
            page.ruleset_combo.setCurrentIndex(idx)
            self.assertEqual(page.rules_table.rowCount(), 4)
            self.assertEqual(page.rules_table.item(0, 0).text(), "[Colorized]")
            page.shutdown()
            page.close()


if __name__ == "__main__":
    unittest.main()
