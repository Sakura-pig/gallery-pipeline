# -*- coding: utf-8 -*-
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication
except ImportError:  # pragma: no cover
    QApplication = None

from eh_pipeline.config import Config


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class ArchivePageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_filter_and_empty_final(self):
        from eh_pipeline.gui.archive_page import ArchivePage

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "in"
            root.mkdir()
            cfg = Config(
                {"archive_processing": {
                    "input_dir": str(root),
                    "review_file": str(Path(tmp) / "review.csv"),
                }},
                Path(tmp),
            )
            page = ArchivePage(cfg)
            page.rows = [
                {"status": "AUTO", "original_name": "a.zip", "proposed_name": "a",
                 "final_name": "a", "review_reason": "", "approved": "1", "path": str(root / "a.zip")},
                {"status": "REVIEW", "original_name": "b.zip", "proposed_name": "b",
                 "final_name": "b", "review_reason": "multiple_groups", "approved": "", "path": str(root / "b.zip")},
            ]
            page.fill_table()
            page.filter.setCurrentText("REVIEW")
            self.assertEqual(page.table.rowCount(), 1)
            page.table.item(0, 3).setText("")
            page.sync_rows()
            self.assertEqual(page.rows[1]["final_name"], "")
            self.assertEqual(page.rows[0]["final_name"], "a")
            page.table.item(0, 3).setText("b-new")
            page.filter.setCurrentText("全部")
            self.assertEqual(page.rows[1]["final_name"], "b-new")

    def test_target_keeps_dot(self):
        from eh_pipeline.gui.archive_page import ArchivePage

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "in"
            root.mkdir()
            cfg = Config({"archive_processing": {"input_dir": str(root)}}, Path(tmp))
            page = ArchivePage(cfg)
            row = {"path": str(root / "old.zip"), "final_name": "Vol.1", "approved": "1"}
            self.assertEqual(page._target(row).name, "Vol.1.zip")


if __name__ == "__main__":
    unittest.main()
