# -*- coding: utf-8 -*-
import base64
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from eh_pipeline.db import Database
from eh_pipeline.models import GalleryMeta
from eh_pipeline.organizer.aren import ArenPreset
from eh_pipeline.organizer.extract import SevenZip
from eh_pipeline.organizer.ingest import ingest_zip
from eh_pipeline.organizer.naming import canonical_name, plan_image_names, safe_name
from eh_pipeline.organizer.pack import pack_images

AREN = Path(os.environ["EHP_AREN_PRESET"]) if os.environ.get("EHP_AREN_PRESET") else None
SEVEN = Path(os.environ["EHP_SEVEN_ZIP"]) if os.environ.get("EHP_SEVEN_ZIP") else None
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/p9sAAAAASUVORK5CYII="
)


class ArenTests(unittest.TestCase):
    def setUp(self):
        if AREN is None or not AREN.is_file():
            self.skipTest("EHP_AREN_PRESET not configured")
        self.preset = ArenPreset.load(AREN)

    def test_protect_circle(self):
        raw = "[Digital Lover (なかじまゆか)] Title 无修"
        self.assertEqual(self.preset.clean(raw), raw)

    def test_strip_language(self):
        raw = "(C99) [Circle (Artist)] Title [中国翻訳] [DL版]"
        self.assertEqual(self.preset.clean(raw), "[Circle (Artist)] Title")

    def test_strip_magazine_paren(self):
        raw = "[Circle] Title (COMIC X)"
        self.assertEqual(self.preset.clean(raw), "[Circle] Title")


class NamingTests(unittest.TestCase):
    def test_canonical(self):
        meta = GalleryMeta.from_gdata({
            "gid": 1, "token": "t", "title": "Title", "title_jpn": "タイトル",
            "category": "Doujinshi", "uploader": "u",
            "tags": ["group:Circle", "artist:Artist", "parody:Series", "other:uncensored"],
        })
        name = canonical_name(meta, None)
        self.assertEqual(name, "[Circle (Artist)] タイトル (Series) 无修")

    def test_plan_preserve(self):
        names = ["0001.jpg", "0002.jpg", "0003.jpg"]
        self.assertEqual(plan_image_names(names), names)

    def test_plan_renumber(self):
        names = ["10.jpg", "2.jpg"]
        self.assertEqual(plan_image_names(names, 5), ["00001.jpg", "00002.jpg"])

    def test_safe_name_reserved_device_with_extension(self):
        self.assertTrue(safe_name("CON.txt").startswith("_CON.txt"))
        self.assertTrue(safe_name("com1.webp").startswith("_com1.webp"))
        self.assertEqual(safe_name("normal.zip"), "normal.zip")


class PackTests(unittest.TestCase):
    def test_pack_flat(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            (src / "sub").mkdir(parents=True)
            (src / "10.png").write_bytes(PNG)
            (src / "2.png").write_bytes(PNG)
            (src / "sub" / "3.png").write_bytes(PNG)
            out = Path(tmp) / "out.zip"
            info = pack_images(src, out, width=5)
            self.assertEqual(info["pages"], 3)
            with zipfile.ZipFile(out) as z:
                names = z.namelist()
            self.assertEqual(names, ["00001.png", "00002.png", "00003.png"])

    def test_pack_failure_removes_tmp(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            src.mkdir()
            (src / "1.png").write_bytes(PNG)
            out = Path(tmp) / "out.zip"
            with mock.patch.object(zipfile.ZipFile, "write", side_effect=OSError("boom")):
                with self.assertRaises(OSError):
                    pack_images(src, out)
            self.assertFalse((Path(tmp) / "out.zip.tmp").exists())

    def test_extract(self):
        if SEVEN is None or not SEVEN.is_file():
            self.skipTest("EHP_SEVEN_ZIP not configured")
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            src.mkdir()
            (src / "1.jpg").write_bytes(PNG)
            archive = Path(tmp) / "a.zip"
            with zipfile.ZipFile(archive, "w") as z:
                z.write(src / "1.jpg", "1.jpg")
            out = Path(tmp) / "out"
            SevenZip(SEVEN).extract(archive, out)
            self.assertTrue((out / "1.jpg").exists())

    def test_ingest_duplicate(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            src.mkdir()
            (src / "1.jpg").write_bytes(PNG)
            out = Path(tmp) / "out.zip"
            pack_images(src, out)
            lib = Path(tmp) / "lib"
            db = Database(Path(tmp) / "db.sqlite")
            r1 = ingest_zip(out, "Test", lib, db, gid=1, page_count=1)
            r2 = ingest_zip(out, "Test", lib, db, gid=1, page_count=1)
            self.assertEqual(r1.state, "INGESTED")
            self.assertEqual(r2.state, "DUPLICATE")
            db.close()

    def test_ingest_name_cannot_escape_library(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            src.mkdir()
            (src / "1.jpg").write_bytes(PNG)
            out = Path(tmp) / "out.zip"
            pack_images(src, out)
            lib = Path(tmp) / "lib"
            db = Database(Path(tmp) / "db.sqlite")
            result = ingest_zip(out, "../escape", lib, db, gid=1, page_count=1)
            self.assertEqual(Path(result.path).parent, lib)
            self.assertFalse((Path(tmp) / "escape.zip").exists())
            db.close()


if __name__ == "__main__":
    unittest.main()
