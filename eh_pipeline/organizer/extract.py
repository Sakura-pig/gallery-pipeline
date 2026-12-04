# -*- coding: utf-8 -*-
"""7-Zip extraction wrapper with path-safety checks."""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

ARCHIVE_EXTS = {".zip", ".rar", ".7z", ".cbz", ".cbr"}


class ExtractError(RuntimeError):
    pass


class SevenZip:
    def __init__(self, exe: str | Path):
        self.exe = Path(exe)
        if not self.exe.exists():
            raise FileNotFoundError(self.exe)

    def extract(self, archive: str | Path, dest: str | Path) -> Path:
        archive = Path(archive)
        dest = Path(dest)
        dest.mkdir(parents=True, exist_ok=True)
        cmd = [
            str(self.exe), "x", "-y", "-bso0", "-bsp0",
            f"-o{dest}", str(archive),
        ]
        proc = subprocess.run(
            cmd, capture_output=True, text=True,
            encoding="utf-8", errors="replace",
        )
        if proc.returncode not in (0, 1):
            raise ExtractError(
                f"7z failed ({proc.returncode}): {proc.stderr[-500:] or proc.stdout[-500:]}"
            )
        self._check_paths(dest)
        return dest

    def list(self, archive: str | Path) -> list[dict[str, str]]:
        proc = subprocess.run(
            [str(self.exe), "l", "-slt", "-ba", str(archive)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        if proc.returncode not in (0, 1):
            raise ExtractError(f"7z list failed: {proc.stderr[-300:]}")
        entries: list[dict[str, str]] = []
        current: dict[str, str] = {}
        for line in proc.stdout.splitlines():
            if not line.strip():
                if current:
                    entries.append(current)
                    current = {}
                continue
            if " = " in line:
                k, v = line.split(" = ", 1)
                current[k.strip()] = v.strip()
        if current:
            entries.append(current)
        return entries

    @staticmethod
    def _check_paths(dest: Path) -> None:
        root = dest.resolve()
        for p in dest.rglob("*"):
            if p.is_symlink():
                raise ExtractError(f"symlink not allowed: {p}")
            if p.is_file():
                try:
                    p.resolve().relative_to(root)
                except ValueError as exc:
                    raise ExtractError(f"path escapes extract root: {p}") from exc

    @staticmethod
    def copy_tree(src: str | Path, dest: str | Path) -> Path:
        src = Path(src)
        dest = Path(dest)
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(src, dest)
        return dest


def is_archive(path: str | Path) -> bool:
    return Path(path).suffix.lower() in ARCHIVE_EXTS
