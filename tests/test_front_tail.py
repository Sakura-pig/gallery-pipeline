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

from eh_pipeline.config import Config
from eh_pipeline.organizer.front_tail import (
    TrashStore, list_folder_images, select_head_tail,
)

def _png(w: int = 8, h: int = 8) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))
    raw = b"".join(b"\x00" + b"".join(bytes([(x * 31) % 256, 120, 200])
                                      for x in range(w)) for _ in range(h))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


PNG = _png()


def make_images(folder: Path, count: int) -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    out = []
    for i in range(1, count + 1):
        p = folder / f"{i:03d}.png"
        p.write_bytes(PNG)
        out.append(p)
    return out


class FrontTailLogicTests(unittest.TestCase):
    def test_select_head_tail_unique(self):
        imgs = [Path(f"{i:03d}.png") for i in range(1, 11)]
        head, tail = select_head_tail(imgs, 3)
        self.assertEqual(head, imgs[:3])
        self.assertEqual(tail, imgs[-3:])
        self.assertFalse(set(head) & set(tail))

    def test_short_folder_has_no_duplicates(self):
        imgs = [Path(f"{i:03d}.png") for i in range(1, 5)]
        head, tail = select_head_tail(imgs, 3)
        self.assertEqual(head + tail, imgs)
        two = [Path("1.png"), Path("2.png")]
        head, tail = select_head_tail(two, 3)
        self.assertEqual(head, two)
        self.assertEqual(tail, [])

    def test_list_folder_images_natural_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "book"
            make_images(folder, 12)
            (folder / "readme.txt").write_text("x", encoding="utf-8")
            names = [p.name for p in list_folder_images(folder)]
            self.assertEqual(names, [f"{i:03d}.png" for i in range(1, 13)])

    def test_trash_delete_and_restore(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "book"
            imgs = make_images(folder, 5)
            store = TrashStore(root / "trash")
            rel = store.delete(folder, imgs[0])
            self.assertEqual(rel, "001.png")
            self.assertFalse(imgs[0].exists())
            self.assertEqual(store.list_deleted(folder), ["001.png"])
            restored, errors = store.restore_all(folder)
            self.assertEqual((restored, errors), (1, []))
            self.assertTrue(imgs[0].exists())
            self.assertEqual(store.count_deleted(folder), 0)

    def test_restore_does_not_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "book"
            imgs = make_images(folder, 2)
            store = TrashStore(root / "trash")
            store.delete(folder, imgs[0])
            imgs[0].write_bytes(b"new content")
            restored, errors = store.restore_all(folder)
            self.assertEqual(restored, 0)
            self.assertTrue(errors)
            self.assertEqual(imgs[0].read_bytes(), b"new content")
            self.assertEqual(store.count_deleted(folder), 1)

    def test_delete_rejects_outside_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "book"
            imgs = make_images(folder, 1)
            outside = root / "outside.png"
            outside.write_bytes(PNG)
            store = TrashStore(root / "trash")
            with self.assertRaises(ValueError):
                store.delete(folder, outside)
            self.assertTrue(outside.exists())
            self.assertTrue(imgs[0].exists())


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class FrontTailPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _make(self, tmp: str):
        root = Path(tmp)
        cfg = Config({
            "app": {"data_dir": str(root / "data")},
            "archive_processing": {
                "input_dir": str(root / "in"),
                "work_dir": str(root / "pending"),
                "output_dir": str(root / "out"),
            },
        }, root)
        a = root / "pending" / "Album A"
        b = root / "pending" / "Album B"
        make_images(a, 8)
        make_images(b, 2)
        return cfg, a, b

    def _wait(self, cond, timeout: float = 6.0) -> bool:
        end = time.time() + timeout
        while time.time() < end:
            self.app.processEvents()
            if cond():
                return True
            time.sleep(0.01)
        return bool(cond())

    def _tiles_ready(self, page) -> bool:
        if not page.rows:
            return False
        for row in page.rows:
            for tile in row.tiles:
                pm = tile.image_label.pixmap()
                if pm is None or pm.isNull():
                    return False
        return True

    def test_rows_tiles_prefs_delete_restore(self):
        from eh_pipeline.gui.front_tail_page import FrontTailPage

        with tempfile.TemporaryDirectory() as tmp:
            cfg, a, b = self._make(tmp)
            page = FrontTailPage(cfg)
            # loading is lazy + asynchronous: nothing is decoded in the constructor
            self.assertEqual(page.rows, [])
            page.refresh()
            # refresh() only schedules the scan and returns immediately
            self.assertEqual(page.rows, [])
            self.assertTrue(self._wait(lambda: len(page.rows) == 2 and self._tiles_ready(page)))
            self.assertEqual([r.folder.name for r in page.rows], ["Album A", "Album B"])
            row_a, row_b = page.rows
            self.assertEqual(len(row_a.tiles), 6)   # 3 head + 3 tail
            self.assertEqual(len(row_b.tiles), 2)   # short folder: no duplicates
            self.assertFalse(row_a.restore_btn.isEnabled())
            # thumbnail actually decodes and is shown large
            pm = row_a.tiles[0].image_label.pixmap()
            self.assertIsNotNone(pm)
            self.assertFalse(pm.isNull())
            # head and tail columns are placed side by side (same top, tail to the right)
            page.resize(1400, 900)
            page.show()
            self.app.processEvents()
            row_a = page.rows[0]
            self.assertIsNotNone(row_a.head_section)
            self.assertIsNotNone(row_a.tail_section)
            self.assertGreater(row_a.tail_section.x(), row_a.head_section.x())
            self.assertLess(abs(row_a.tail_section.y() - row_a.head_section.y()), 8)
            page.hide()

            # more/fewer control refreshes (async) immediately
            page.per_side_spin.setValue(2)
            self.assertTrue(self._wait(
                lambda: len(page.rows) == 2 and len(page.rows[0].tiles) == 4
                and self._tiles_ready(page)
            ))
            self.assertEqual(cfg.get("front_tail.per_side"), 2)
            page.thumb_combo.setCurrentIndex(page.thumb_combo.findData("xlarge"))
            self.assertTrue(self._wait(
                lambda: page.rows and page.rows[0].tiles[0].image_label.width() == 208
                and self._tiles_ready(page)
            ))

            # delete first head image -> file gone, refresh, restore button enabled
            page.per_side_spin.setValue(3)
            self.assertTrue(self._wait(
                lambda: page.rows and len(page.rows[0].tiles) == 6 and self._tiles_ready(page)
            ))
            page.thumb_combo.setCurrentIndex(page.thumb_combo.findData("large"))
            self.assertTrue(self._wait(
                lambda: page.rows and page.rows[0].tiles[0].image_label.width() == 156
                and self._tiles_ready(page)
            ))
            first = page.rows[0].tiles[0].image
            page.rows[0].tiles[0].delete_btn.click()
            self.assertFalse(first.exists())
            row_a = page.rows[0]
            self.assertTrue(row_a.restore_btn.isEnabled())
            self.assertIn("(1)", row_a.restore_btn.text())
            self.assertEqual(len(row_a.tiles), 6)
            self.assertNotIn(first, row_a.images)
            self.assertTrue(self._wait(lambda: self._tiles_ready(page)))

            # restore -> file back, button disabled
            page.restore_folder(a)
            self.assertTrue(first.exists())
            row_a = page.rows[0]
            self.assertFalse(row_a.restore_btn.isEnabled())
            self.assertIn(first.name, [p.name for p in row_a.images])
            self.assertTrue(self._wait(lambda: self._tiles_ready(page)))
            page.shutdown()
            page.close()


if __name__ == "__main__":
    unittest.main()
