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


def pack_images(
    src: str | Path,
    out_zip: str | Path,
    width: int = 5,
    compression: str = "deflate",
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
    method = zipfile.ZIP_DEFLATED if compression == "deflate" else zipfile.ZIP_STORED
    kwargs = {"compression": method}
    if method == zipfile.ZIP_DEFLATED:
        kwargs["compresslevel"] = 6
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
    method = zipfile.ZIP_DEFLATED if compression == "deflate" else zipfile.ZIP_STORED
    kwargs = {"compression": method}
    if method == zipfile.ZIP_DEFLATED:
        kwargs["compresslevel"] = 6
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
