# -*- coding: utf-8 -*-
import os
import time
import unittest
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication
except ImportError:  # pragma: no cover
    QApplication = None

from eh_pipeline.gui.widgets import GalleryList, GalleryRow


def _rows(n: int) -> list[dict]:
    return [
        {
            "gid": i + 1, "title": f"Gallery {i + 1}", "category": "Doujinshi",
            "pages": 20, "size_mb": 10.0, "rating": 4.0, "posted": 1765000000,
            "torrents": 1, "tags": [], "uploader": "u", "thumb": "", "watched": False,
        }
        for i in range(n)
    ]


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class GalleryListBatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _make(self):
        service = SimpleNamespace(mytags=SimpleNamespace(prefs={}))
        gl = GalleryList(service, None, lambda gid: None, lambda gid: None, lambda gid: None)
        gl.set_mode("最小化")
        return gl

    def test_large_result_is_rendered_in_batches(self):
        gl = self._make()
        rows = _rows(500)
        t0 = time.perf_counter()
        gl.set_rows(rows)
        elapsed = time.perf_counter() - t0
        # set_rows must return after at most the first batch, not build 500 rows.
        self.assertEqual(len(gl.rows), 500)
        self.assertLessEqual(gl._batch_index, gl._batch_size)
        self.assertLess(gl._batch_index, 500)
        self.assertLess(elapsed, 2.0)
        # Remaining batches complete through the event loop.
        end = time.time() + 15
        while time.time() < end and gl._batch_index < 500:
            self.app.processEvents()
            time.sleep(0.001)
        self.assertEqual(gl._batch_index, 500)
        self.assertEqual(len(gl.widget().findChildren(GalleryRow)), 500)
        gl.close()

    def test_new_rows_cancel_pending_batches(self):
        gl = self._make()
        gl.set_rows(_rows(300))
        self.assertLess(gl._batch_index, 300)
        gl.set_rows(_rows(10))
        end = time.time() + 5
        while time.time() < end and gl._batch_index < 10:
            self.app.processEvents()
            time.sleep(0.001)
        self.assertEqual(gl._batch_index, 10)
        self.assertEqual(len(gl.widget().findChildren(GalleryRow)), 10)
        gl.close()


if __name__ == "__main__":
    unittest.main()
