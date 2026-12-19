# -*- coding: utf-8 -*-
"""Flatten images into a library-style ZIP."""
from __future__ import annotations

import hashlib
import os
import zipfile
from pathlib import Path

from .naming import list_images, plan_image_names


class PackError(RuntimeError):
    pass


# Compression levels mirror the familiar 7-Zip 0-9 scale; zlib max is 9.
ZIP_LEVEL_LABELS: list[tuple[int, str]] = [
    (0, "Level 0 · 仅存储（最快，推荐）"),
    (1, "Level 1 · 极速压缩"),
    (2, "Level 2 · 轻压缩"),
    (3, "Level 3 · 快速压缩"),
    (4, "Level 4 · 较快压缩"),
    (5, "Level 5 · 标准压缩"),
    (6, "Level 6 · 标准增强"),
    (7, "Level 7 · 最大压缩"),
    (8, "Level 8 · 更强压缩"),
    (9, "Level 9 · 极限压缩"),
]
DEFAULT_ZIP_LEVEL = 0


def resolve_zip_method(compression: str = "deflate", level: int | None = None) -> tuple[int, int | None]:
    """Map (legacy compression, level) to (zipfile method, compresslevel).

    Level 0 means ZIP_STORED (no CPU spent compressing); 1-9 use deflate.
    Legacy ``compression="stored"`` still forces store-only.
    """
    if str(compression or "").lower() == "stored":
        return zipfile.ZIP_STORED, None
    lv = DEFAULT_ZIP_LEVEL if level is None else int(level)
    lv = max(0, min(9, lv))
    if lv == 0:
        return zipfile.ZIP_STORED, None
    return zipfile.ZIP_DEFLATED, lv


def configured_zip_level(cfg) -> int:
    try:
        return max(0, min(9, int(cfg.get("pack.zip_level", DEFAULT_ZIP_LEVEL))))
    except (TypeError, ValueError):
        return DEFAULT_ZIP_LEVEL


def zip_level_label(level: int) -> str:
    for lv, text in ZIP_LEVEL_LABELS:
        if lv == int(level):
            return text
    return f"Level {level}"


def _zip_kwargs(compression: str, level: int | None) -> dict:
    method, clevel = resolve_zip_method(compression, level)
    kwargs: dict = {"compression": method}
    if method == zipfile.ZIP_DEFLATED:
        kwargs["compresslevel"] = clevel
    return kwargs


def pack_images(
    src: str | Path,
    out_zip: str | Path,
    width: int = 5,
    compression: str = "deflate",
    level: int | None = None,
) -> dict:
    src = Path(src)
    out_zip = Path(out_zip)
    images = list_images(src)
    if not images:
        raise PackError(f"no images under {src}")
    names = [p.name for p in images]
    targets = plan_image_names(names, width)
    if len(set(t.lower() for t in targets)) != len(targets):
        targets = [f"{i:0{width}d}{p.suffix.lower()}" for i, p in enumerate(images, 1)]

    out_zip.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_zip.with_name(out_zip.name + ".tmp")
    kwargs = _zip_kwargs(compression, level)
    try:
        with zipfile.ZipFile(tmp, "w", **kwargs) as z:
            for path, target in zip(images, targets):
                z.write(path, arcname=target)
        with zipfile.ZipFile(tmp) as z:
            bad = z.testzip()
            if bad:
                raise PackError(f"zip CRC failed at {bad}")
        os.replace(tmp, out_zip)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    return {
        "path": str(out_zip),
        "pages": len(images),
        "size_bytes": out_zip.stat().st_size,
        "sha256": sha256_file(out_zip),
    }


def pack_directory(
    src: str | Path,
    out_zip: str | Path,
    compression: str = "deflate",
    level: int | None = None,
) -> dict:
    """Compress a manually reviewed directory's contents as-is.

    Entries are written relative to ``src``, so the ZIP does not contain an
    outer ``src.name/`` directory.  Names and nested paths are preserved.
    """
    src = Path(src)
    out_zip = Path(out_zip)
    skip_names = {".DS_Store", "Thumbs.db"}
    files = [
        p for p in src.rglob("*")
        if p.is_file()
        and p.name not in skip_names
        and "__MACOSX" not in p.parts
    ]
    if not files:
        raise PackError(f"no files under {src}")
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_zip.with_name(out_zip.name + ".tmp")
    kwargs = _zip_kwargs(compression, level)
    try:
        with zipfile.ZipFile(tmp, "w", **kwargs) as z:
            for path in files:
                z.write(path, arcname=path.relative_to(src).as_posix())
        with zipfile.ZipFile(tmp) as z:
            bad = z.testzip()
            if bad:
                raise PackError(f"zip CRC failed at {bad}")
        os.replace(tmp, out_zip)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    return {
        "path": str(out_zip),
        "pages": len(list_images(src)),
        "files": len(files),
        "size_bytes": out_zip.stat().st_size,
        "sha256": sha256_file(out_zip),
    }


def sha256_file(path: str | Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def count_images(path: str | Path) -> int:
    return len(list_images(path))
