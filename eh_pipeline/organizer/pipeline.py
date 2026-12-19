# -*- coding: utf-8 -*-
"""End-to-end organizer: extract -> canonical name -> pack -> ingest."""
from __future__ import annotations

import json
import shutil
import time
from dataclasses import dataclass
from pathlib import Path

from ..config import Config
from ..db import Database
from ..models import GalleryMeta
from .aren import ArenPreset
from .extract import SevenZip, is_archive
from .ingest import IngestResult, ingest_zip
from .naming import canonical_name
from .pack import configured_zip_level, pack_images


@dataclass
class OrganizeResult:
    gid: int
    name: str
    pages: int
    zip_path: str
    ingest: IngestResult | None
    dry_run: bool


class Organizer:
    def __init__(self, cfg: Config, db: Database):
        self.cfg = cfg
        self.db = db
        preset_path = cfg.get("naming.aren_preset")
        self.preset = ArenPreset.load(preset_path) if preset_path and Path(preset_path).exists() else None
        seven = cfg.get("archive.seven_zip")
        self.seven = SevenZip(seven) if seven and Path(seven).exists() else None

    def organize(self, gid: int, content_path: str | Path, dry_run: bool = False) -> OrganizeResult:
        content = Path(content_path)
        if not content.exists():
            raise FileNotFoundError(content)
        row = self.db.get_gallery(gid)
        if not row:
            raise ValueError(f"gallery {gid} not in DB")
        raw = json.loads(row["raw_json"]) if row["raw_json"] else {}
        if not raw:
            raise ValueError(f"gallery {gid} has no metadata")
        meta = GalleryMeta.from_gdata(raw)

        work = self.cfg.path("app.work_dir") / str(gid)
        if work.exists():
            shutil.rmtree(work)
        extract_dir = work / "extract"
        extract_dir.mkdir(parents=True, exist_ok=True)

        if content.is_dir():
            shutil.copytree(content, extract_dir, dirs_exist_ok=True)
        elif is_archive(content):
            if not self.seven:
                raise RuntimeError("archive.seven_zip is not configured")
            self.seven.extract(content, extract_dir)
        else:
            raise ValueError(f"unsupported content: {content}")

        name = canonical_name(
            meta, self.preset,
            prefer_jpn=str(self.cfg.get("naming.title_prefer", "jpn")) == "jpn",
            keep_uncensored=bool(self.cfg.get("naming.keep_uncensored", True)),
        )
        out_zip = work / f"{name}.zip"
        packed = pack_images(
            extract_dir, out_zip,
            width=int(self.cfg.get("naming.image_number_width", 5)),
            compression=str(self.cfg.get("pack.zip_compression", "deflate")),
            level=configured_zip_level(self.cfg),
        )
        ingest = None
        if not dry_run:
            ingest = ingest_zip(
                out_zip, name, self.cfg.path("app.library_dir"), self.db,
                gid=gid, infohash=None, page_count=packed["pages"],
            )
            self.db.set_gallery_state(gid, "IMPORTED")
            self.db.audit("INGESTED", gid=gid, detail=ingest.path)
        return OrganizeResult(
            gid=gid, name=name, pages=packed["pages"],
            zip_path=str(out_zip), ingest=ingest, dry_run=dry_run,
        )
