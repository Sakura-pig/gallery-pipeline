# -*- coding: utf-8 -*-
import tempfile
import unittest
import zipfile
from pathlib import Path

from eh_pipeline.config import Config
from eh_pipeline.organizer.archive_ops import (
    extract_archive, pack_folder,
)


class ArchiveOpsTests(unittest.TestCase):
    def _cfg(self, tmp):
        return Config({"archive": {"extractor": "builtin"}}, Path(tmp))

    def test_builtin_extract_and_pack(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src"
            src.mkdir()
            (src / "001.png").write_bytes(b"x")
            (src / "sub").mkdir()
            (src / "sub" / "002.png").write_bytes(b"y")
            archive = root / "book.zip"
            with zipfile.ZipFile(archive, "w") as z:
                z.write(src / "001.png", "001.png")
                z.write(src / "sub" / "002.png", "sub/002.png")
            dest = root / "work" / "book"
            result = extract_archive(archive, dest, self._cfg(tmp))
            self.assertEqual(result.status, "EXTRACTED")
            self.assertTrue((dest / "001.png").is_file())
            out = root / "archive"
            out.mkdir()
            packed = pack_folder(dest, out)
            self.assertEqual(packed.status, "PACKED")
            self.assertEqual(packed.target.name, "book.zip")

    def test_pack_does_not_add_error_suffix(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "work" / "Book"
            src.mkdir(parents=True)
            (src / "1.png").write_bytes(b"x")
            out = root / "archive"
            out.mkdir()
            result = pack_folder(src, out)
            self.assertEqual(result.target.name, "Book.zip")
            with zipfile.ZipFile(result.target) as z:
                names = z.namelist()
            self.assertIn("1.png", names)
            self.assertFalse(any(n.startswith("Book/") for n in names))

    def test_existing_destination_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "a.zip"
            archive.write_bytes(b"x")
            dest = root / "a"
            dest.mkdir()
            result = extract_archive(archive, dest, self._cfg(tmp))
            self.assertEqual(result.status, "ERROR")

    def test_builtin_extract_rejects_zip_slip(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "evil.zip"
            with zipfile.ZipFile(archive, "w") as z:
                z.writestr("../escape.txt", b"x")
            dest = root / "work" / "evil"
            result = extract_archive(archive, dest, self._cfg(tmp))
            self.assertEqual(result.status, "ERROR")
            self.assertFalse((root / "escape.txt").exists())


if __name__ == "__main__":
    unittest.main()
