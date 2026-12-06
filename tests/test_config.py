# -*- coding: utf-8 -*-
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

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

    def test_save_does_not_persist_expanded_env_secret(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.yaml"
            path.write_text(
                'download:\n  qb:\n    password: "${EHP_TEST_SECRET}"\n',
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {"EHP_TEST_SECRET": "dummy-secret-value"}):
                cfg = Config.load(path)
                self.assertEqual(cfg.get("download.qb.password"), "dummy-secret-value")
                cfg.save()
                saved = path.read_text(encoding="utf-8")
            self.assertNotIn("dummy-secret-value", saved)
            self.assertIn("${EHP_TEST_SECRET}", saved)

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
