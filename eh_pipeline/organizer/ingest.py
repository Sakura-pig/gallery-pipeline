# -*- coding: utf-8 -*-
"""Atomic ingest of a packed ZIP into the library."""
from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path

from ..db import Database
from .naming import safe_name
from .pack import sha256_file


@dataclass
class IngestResult:
    state: str          # INGESTED / DUPLICATE
    path: str
    pages: int
    sha256: str


def ingest_zip(
    zip_path: str | Path,
    name: str,
    library_dir: str | Path,
    db: Database,
    gid: int | None = None,
    infohash: str | None = None,
    page_count: int | None = None,
) -> IngestResult:
    zip_path = Path(zip_path)
    library = Path(library_dir)
    library.mkdir(parents=True, exist_ok=True)
    name = safe_name(name)
    digest = sha256_file(zip_path)

    target = library / f"{name}.zip"
    suffix = 2
    while target.exists():
        existing = sha256_file(target)
        if existing == digest:
            db.catalog_add({
                "path": str(target), "name": target.name,
                "size_bytes": target.stat().st_size, "sha256": digest,
                "page_count": page_count, "gid": gid, "infohash": infohash,
                "normalized_name": name,
            })
            return IngestResult("DUPLICATE", str(target), page_count or 0, digest)
        target = library / f"{name} ({suffix}).zip"
        suffix += 1

    tmp = library / (target.name + ".tmp")
    shutil.copy2(zip_path, tmp)
    os.replace(tmp, target)
    db.catalog_add({
        "path": str(target), "name": target.name,
        "size_bytes": target.stat().st_size, "sha256": digest,
        "page_count": page_count, "gid": gid, "infohash": infohash,
        "normalized_name": name,
    })
    return IngestResult("INGESTED", str(target), page_count or 0, digest)
