# -*- coding: utf-8 -*-
"""Workspace layout and safe migration.

Reference layout (F:\\工作区):
    下载      downloaded zip/7z packages; archive rename input
    待处理    extracted/manual-review working directories
    归档      final packed zip archives
    种子      torrent cache
"""
from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path

from .config import Config

LAYOUT = {
    "下载": "input_dir",
    "待处理": "work_dir",
    "归档": "output_dir",
    "种子": "torrent_dir",
}


@dataclass
class WorkspacePaths:
    root: Path
    input_dir: Path
    work_dir: Path
    output_dir: Path
    torrent_dir: Path

    @classmethod
    def from_root(cls, root: str | Path) -> "WorkspacePaths":
        root = Path(root).expanduser().resolve()
        return cls(
            root=root,
            input_dir=root / "下载",
            work_dir=root / "待处理",
            output_dir=root / "归档",
            torrent_dir=root / "种子",
        )

    def ensure(self) -> None:
        for p in (self.input_dir, self.work_dir, self.output_dir, self.torrent_dir):
            p.mkdir(parents=True, exist_ok=True)


@dataclass
class MigrationResult:
    moved: int = 0
    skipped: int = 0
    errors: list[str] = field(default_factory=list)


def apply_to_config(cfg: Config, root: str | Path) -> WorkspacePaths:
    paths = WorkspacePaths.from_root(root)
    paths.ensure()
    raw = cfg.raw
    raw.setdefault("app", {})["workspace_dir"] = str(paths.root)
    raw.setdefault("archive_processing", {})["input_dir"] = str(paths.input_dir)
    raw["archive_processing"]["work_dir"] = str(paths.work_dir)
    raw["archive_processing"]["output_dir"] = str(paths.output_dir)
    raw["app"]["torrent_dir"] = str(paths.torrent_dir)
    return paths


def _merge_move(src: Path, dst: Path, result: MigrationResult) -> None:
    if not src.exists():
        return
    dst.mkdir(parents=True, exist_ok=True)
    for item in list(src.iterdir()):
        target = dst / item.name
        if target.exists():
            result.skipped += 1
            result.errors.append(f"target exists, skipped: {target}")
            continue
        try:
            shutil.move(str(item), str(target))
            result.moved += 1
        except OSError as exc:
            result.errors.append(f"{item}: {exc}")


def migrate(old_root: str | Path, new_root: str | Path) -> MigrationResult:
    old = WorkspacePaths.from_root(old_root)
    new = WorkspacePaths.from_root(new_root)
    if old.root == new.root:
        return MigrationResult()
    new.ensure()
    result = MigrationResult()
    for key in LAYOUT:
        _merge_move(getattr(old, LAYOUT[key]), getattr(new, LAYOUT[key]), result)
    return result
