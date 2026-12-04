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
from eh_pipeline.gui.service import Service
from eh_pipeline.gui.tagcenter import RAW, TagCenterDialog, normalize_color


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class TagCenterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_color_normalize(self):
        self.assertEqual(normalize_color("ff0000"), "#FF0000")
        self.assertEqual(normalize_color("#0a0b0c"), "#0A0B0C")
        self.assertEqual(normalize_color("bad"), "")
        self.assertEqual(normalize_color(""), "")

    def test_weight_order_and_uploaders(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = Config({
                "app": {
                    "data_dir": str(root / "data"),
                    "work_dir": str(root / "work"),
                    "inbox_dir": str(root / "in"),
                    "quarantine_dir": str(root / "q"),
                    "torrent_dir": str(root / "t"),
                },
                "download": {"qb": {"url": ""}},
                "tags": {"db_file": str(root / "missing.gz")},
            }, root)
            service = Service(cfg)
            try:
                service.db.replace_tag_prefs([
                    {"tag": "f:furry", "weight": -5},
                    {"tag": "language:chinese", "weight": 20},
                    {"tag": "m:yaoi", "weight": 10},
                ])
                service.mytags.reload()
                dlg = TagCenterDialog(service)
                tags = [
                    dlg.table.item(i, 0).data(RAW)
                    for i in range(dlg.table.rowCount())
                    if dlg.table.item(i, 0).data(RAW) is not None
                ]
                self.assertEqual(tags, ["language:chinese", "male:yaoi", "female:furry"])
                self.assertEqual(dlg.cutoff, 2)
                # Move the last (non-download) tag above the separator.
                dlg.table.selectRow(3)
                dlg.set_selected_side(True)
                self.assertEqual(dlg.cutoff, 3)
                self.assertEqual(
                    [r["tag"] for r in dlg.rows],
                    ["language:chinese", "male:yaoi", "female:furry"],
                )
                dlg.exclude_uploaders.setPlainText("BadUser\nbaduser\nOther")
                self.assertEqual(dlg._uploaders(), ["BadUser", "Other"])
                dlg.close()
            finally:
                service.close()


if __name__ == "__main__":
    unittest.main()
