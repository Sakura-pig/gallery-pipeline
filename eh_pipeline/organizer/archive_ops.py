# -*- coding: utf-8 -*-
"""Extraction and packing for the manual workspace.

Built-in ZIP support uses Python's zipfile.  External extractors are optional
and selected explicitly (or auto-detected); no program is installed or
downloaded automatically.
"""
from __future__ import annotations

import shutil
import subprocess
import zipfile
from dataclasses import dataclass
from pathlib import Path

from ..config import Config
from .pack import pack_directory

ARCHIVE_EXTS = {".zip", ".7z", ".rar", ".cbz", ".cbr"}


class ArchiveOpError(RuntimeError):
    pass


@dataclass
class OpResult:
    source: Path
    target: Path
    status: str
    error: str = ""


def _safe_dest(root: Path, name: str) -> Path:
    dest = (root / name).resolve()
    try:
        dest.relative_to(root.resolve())
    except ValueError as exc:
        raise ArchiveOpError(f"path escapes destination: {name}") from exc
    return dest


def builtin_extract_zip(archive: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    root = dest.resolve()
    try:
        with zipfile.ZipFile(archive) as z:
            for info in z.infolist():
                target = _safe_dest(root, info.filename)
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with z.open(info) as src, open(target, "wb") as out:
                    shutil.copyfileobj(src, out)
    except (zipfile.BadZipFile, OSError) as exc:
        raise ArchiveOpError(f"zip extract failed: {exc}") from exc


def external_extract(archive: Path, dest: Path, exe: str, mode: str) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    if mode == "7z":
        cmd = [exe, "x", "-y", f"-o{dest}", str(archive)]
    elif mode == "winrar":
        cmd = [exe, "x", "-y", "-o+", str(archive), str(dest) + "\\"]
    elif mode == "bandizip":
        cmd = [exe, "x", "-y", f"-o:{dest}", str(archive)]
    else:
        raise ArchiveOpError(f"unsupported extractor mode: {mode}")
    proc = subprocess.run(
        cmd, capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    if proc.returncode not in (0, 1):
        raise ArchiveOpError(
            f"{mode} failed ({proc.returncode}): "
            f"{(proc.stderr or proc.stdout)[-600:]}"
        )


def detect_extractor(cfg: Config) -> tuple[str, str]:
    mode = str(cfg.get("archive.extractor", "auto") or "auto").lower()
    paths = {
        "7z": str(cfg.get("archive.seven_zip") or ""),
        "winrar": str(cfg.get("archive.winrar") or ""),
        "bandizip": str(cfg.get("archive.bandizip") or ""),
    }
    if mode in paths and paths[mode] and Path(paths[mode]).is_file():
        return mode, paths[mode]
    if mode == "builtin":
        return "builtin", ""
    if mode != "auto":
        # configured mode but path missing: report it rather than falling back
        if mode in paths:
            raise ArchiveOpError(f"extractor path missing for {mode}")
        raise ArchiveOpError(f"unknown extractor mode: {mode}")
    for name in ("7z", "winrar", "bandizip"):
        if paths[name] and Path(paths[name]).is_file():
            return name, paths[name]
    for name, candidates in (
        ("7z", ("7z", "7za", "7zr")),
        ("winrar", ("WinRAR", "rar")),
        ("bandizip", ("Bandizip", "bz")),
    ):
        for candidate in candidates:
            exe = shutil.which(candidate)
            if exe:
                return name, exe
    return "builtin", ""


def extract_archive(archive: str | Path, dest: str | Path, cfg: Config) -> OpResult:
    archive = Path(archive)
    dest = Path(dest)
    if not archive.is_file():
        return OpResult(archive, dest, "ERROR", "archive not found")
    if dest.exists():
        return OpResult(archive, dest, "ERROR", "destination already exists")
    try:
        mode, exe = detect_extractor(cfg)
        if archive.suffix.lower() in {".zip", ".cbz"} and mode == "builtin":
            builtin_extract_zip(archive, dest)
        else:
            if mode == "builtin":
                raise ArchiveOpError(f"built-in extractor does not support {archive.suffix}")
            external_extract(archive, dest, exe, mode)
    except Exception as exc:  # noqa: BLE001
        if dest.exists():
            shutil.rmtree(dest, ignore_errors=True)
        return OpResult(archive, dest, "ERROR", str(exc))
    return OpResult(archive, dest, "EXTRACTED")


def pack_folder(src: str | Path, output_dir: str | Path, level: int | None = None) -> OpResult:
    src = Path(src)
    output_dir = Path(output_dir)
    if not src.is_dir():
        return OpResult(src, output_dir, "ERROR", "source directory not found")
    target = output_dir / f"{src.name}.zip"
    if target.exists():
        return OpResult(src, target, "ERROR", "target already exists")
    try:
        pack_directory(src, target, level=level)
    except Exception as exc:  # noqa: BLE001
        return OpResult(src, target, "ERROR", str(exc))
    return OpResult(src, target, "PACKED")


def list_packages(folder: str | Path) -> list[Path]:
    folder = Path(folder)
    if not folder.is_dir():
        return []
    return sorted(
        p for p in folder.iterdir()
        if p.is_file() and p.suffix.lower() in ARCHIVE_EXTS
    )


def list_folders(folder: str | Path) -> list[Path]:
    folder = Path(folder)
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.iterdir() if p.is_dir())
