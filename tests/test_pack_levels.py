# -*- coding: utf-8 -*-
import tempfile
import unittest
import zipfile
from pathlib import Path

from eh_pipeline.config import Config
from eh_pipeline.organizer.archive_ops import pack_folder
from eh_pipeline.organizer.pack import (
    configured_zip_level, pack_directory, pack_images, resolve_zip_method,
)


class ZipLevelTests(unittest.TestCase):
    def test_resolve_methods(self):
        self.assertEqual(resolve_zip_method("deflate", 0)[0], zipfile.ZIP_STORED)
        self.assertEqual(resolve_zip_method("deflate", None)[0], zipfile.ZIP_STORED)
        self.assertEqual(resolve_zip_method("deflate", 1), (zipfile.ZIP_DEFLATED, 1))
        self.assertEqual(resolve_zip_method("deflate", 9), (zipfile.ZIP_DEFLATED, 9))
        self.assertEqual(resolve_zip_method("stored", 9)[0], zipfile.ZIP_STORED)

    def test_default_config_level_is_store(self):
        cfg = Config({}, Path(tempfile.gettempdir()))
        self.assertEqual(cfg.get("pack.zip_level"), 0)
        self.assertEqual(configured_zip_level(cfg), 0)
        cfg2 = Config({"pack": {"zip_level": 7}}, Path(tempfile.gettempdir()))
        self.assertEqual(configured_zip_level(cfg2), 7)

    def test_pack_directory_stores_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "book"
            src.mkdir()
            (src / "001.png").write_bytes(b"A" * 5000)
            out0 = root / "store.zip"
            pack_directory(src, out0)
            with zipfile.ZipFile(out0) as z:
                info = z.infolist()[0]
                self.assertEqual(info.compress_type, zipfile.ZIP_STORED)
                self.assertEqual(len(z.read(info.filename)), 5000)

            out9 = root / "max.zip"
            pack_directory(src, out9, level=9)
            with zipfile.ZipFile(out9) as z:
                info = z.infolist()[0]
                self.assertEqual(info.compress_type, zipfile.ZIP_DEFLATED)
                self.assertLess(info.compress_size, 5000)
                self.assertEqual(len(z.read(info.filename)), 5000)

    def test_pack_images_and_folder_accept_level(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "book"
            src.mkdir()
            (src / "1.png").write_bytes(b"B" * 4000)
            out = root / "flat.zip"
            pack_images(src, out, level=0)
            with zipfile.ZipFile(out) as z:
                self.assertEqual(z.infolist()[0].compress_type, zipfile.ZIP_STORED)
            outdir = root / "out"
            outdir.mkdir()
            result = pack_folder(src, outdir, level=9)
            self.assertEqual(result.status, "PACKED")
            with zipfile.ZipFile(result.target) as z:
                self.assertEqual(z.infolist()[0].compress_type, zipfile.ZIP_DEFLATED)


if __name__ == "__main__":
    unittest.main()
