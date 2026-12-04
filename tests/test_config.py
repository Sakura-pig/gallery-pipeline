# -*- coding: utf-8 -*-
import tempfile
import unittest
from pathlib import Path

from eh_pipeline.config import Config


class ConfigSaveTests(unittest.TestCase):
    def test_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.yaml"
            path.write_text("app:\n  data_dir: data\nsearch:\n  min_pages: 1\n", encoding="utf-8")
            cfg = Config.load(path)
            cfg.raw["search"]["min_pages"] = 3
            cfg.raw.setdefault("download", {})["torrent_save_dir"] = "seeds"
            out = cfg.save()
            self.assertEqual(out, path)
            again = Config.load(path)
            self.assertEqual(again.get("search.min_pages"), 3)
            self.assertEqual(again.get("download.torrent_save_dir"), "seeds")

    def test_null_sections_are_normalized(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.yaml"
            path.write_text(
                "download:\n  qb:\nsearch:\n  categories:\n", encoding="utf-8"
            )
            cfg = Config.load(path)
            self.assertIsInstance(cfg.raw["download"]["qb"], dict)
            self.assertEqual(cfg.get("search.categories")[0], "Doujinshi")


if __name__ == "__main__":
    unittest.main()
