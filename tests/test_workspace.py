# -*- coding: utf-8 -*-
import tempfile
import unittest
from pathlib import Path

from eh_pipeline.config import Config
from eh_pipeline.workspace import WorkspacePaths, apply_to_config, migrate


class WorkspaceTests(unittest.TestCase):
    def test_layout_and_apply(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config({"app": {}, "archive_processing": {}}, Path(tmp))
            root = Path(tmp) / "ws"
            paths = apply_to_config(cfg, root)
            self.assertEqual(paths.input_dir, root / "下载")
            self.assertEqual(paths.work_dir, root / "待处理")
            self.assertEqual(paths.output_dir, root / "归档")
            self.assertEqual(paths.torrent_dir, root / "种子")
            for p in (paths.input_dir, paths.work_dir, paths.output_dir, paths.torrent_dir):
                self.assertTrue(p.is_dir())
            self.assertEqual(cfg.get("archive_processing.input_dir"), str(paths.input_dir))

    def test_migrate_moves_and_skips_collision(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = Path(tmp) / "old"
            new = Path(tmp) / "new"
            (old / "下载").mkdir(parents=True)
            (old / "待处理").mkdir()
            (old / "下载" / "a.zip").write_bytes(b"a")
            (old / "待处理" / "b").mkdir()
            (old / "待处理" / "b" / "x.txt").write_text("x", encoding="utf-8")
            (new / "下载").mkdir(parents=True)
            (new / "下载" / "a.zip").write_bytes(b"keep")
            result = migrate(old, new)
            self.assertEqual(result.moved, 1)
            self.assertEqual(result.skipped, 1)
            self.assertEqual((new / "待处理" / "b" / "x.txt").read_text(encoding="utf-8"), "x")
            self.assertEqual((new / "下载" / "a.zip").read_bytes(), b"keep")


if __name__ == "__main__":
    unittest.main()
