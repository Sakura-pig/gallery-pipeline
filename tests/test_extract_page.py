# -*- coding: utf-8 -*-
import os
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication
except ImportError:  # pragma: no cover
    QApplication = None

from eh_pipeline.config import Config


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class ExtractPackPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _wait(self, cond, timeout: float = 5.0) -> bool:
        end = time.time() + timeout
        while time.time() < end:
            self.app.processEvents()
            if cond():
                return True
            time.sleep(0.01)
        return bool(cond())

    def test_refresh_is_async_and_populates_tables(self):
        from eh_pipeline.gui.extract_pack_page import ExtractPackPage

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            inp = root / "in"
            work = root / "pending"
            inp.mkdir(parents=True)
            work.mkdir(parents=True)
            (inp / "a.zip").write_bytes(b"x")
            (inp / "b.zip").write_bytes(b"y")
            folder = work / "book"
            folder.mkdir()
            (folder / "1.png").write_bytes(b"x")
            (folder / "2.png").write_bytes(b"y")
            cfg = Config({
                "app": {"data_dir": str(root / "data")},
                "archive_processing": {
                    "input_dir": str(inp), "work_dir": str(work),
                    "output_dir": str(root / "out"),
                },
            }, root)
            page = ExtractPackPage(cfg)
            # refresh() is scheduled, not blocking the constructor
            self.assertTrue(self._wait(lambda: len(page.packages) == 2 and len(page.folders) == 1))
            self.assertEqual(page.pkg_table.rowCount(), 2)
            self.assertEqual(page.folder_table.rowCount(), 1)
            self.assertEqual(page.folder_table.item(0, 1).text(), "2")
            page.close()


if __name__ == "__main__":
    unittest.main()
