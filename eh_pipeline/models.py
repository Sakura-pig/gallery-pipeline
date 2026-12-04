# -*- coding: utf-8 -*-
"""Domain models and torrent parsing."""
from __future__ import annotations

import hashlib
import html
import re
import urllib.parse
from dataclasses import dataclass, field
from typing import Any

from .bencode import bdecode, bencode


@dataclass
class GalleryMeta:
    gid: int
    token: str
    title: str = ""
    title_jpn: str = ""
    category: str = ""
    uploader: str = ""
    posted_at: int = 0
    page_count: int = 0
    size_bytes: int = 0
    rating: float = 0.0
    tags: list[str] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)
    torrents: list[dict[str, Any]] = field(default_factory=list)

    @classmethod
    def from_gdata(cls, g: dict[str, Any]) -> "GalleryMeta":
        def as_int(v: Any) -> int:
            try:
                return int(v)
            except (TypeError, ValueError):
                return 0

        def as_float(v: Any) -> float:
            try:
                return float(v)
            except (TypeError, ValueError):
                return 0.0

        return cls(
            gid=as_int(g.get("gid")),
            token=str(g.get("token") or ""),
            title=html.unescape(str(g.get("title") or "")),
            title_jpn=html.unescape(str(g.get("title_jpn") or "")),
            category=str(g.get("category") or ""),
            uploader=str(g.get("uploader") or ""),
            posted_at=as_int(g.get("posted")),
            page_count=as_int(g.get("filecount")),
            size_bytes=as_int(g.get("filesize")),
            rating=as_float(g.get("rating")),
            tags=list(g.get("tags") or []),
            raw=g,
            torrents=list(g.get("torrents") or []),
        )

    @property
    def url(self) -> str:
        return f"https://e-hentai.org/g/{self.gid}/{self.token}/"

    def tags_ns(self) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for tag in self.tags:
            if not isinstance(tag, str):
                continue
            ns, _, value = tag.partition(":")
            out.setdefault(ns or "tag", []).append(value)
        return out


@dataclass
class TorrentMeta:
    infohash: str
    name: str
    total_bytes: int
    file_count: int
    files: list[dict[str, Any]]
    announce: str = ""
    comment: str = ""
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def magnet(self) -> str:
        dn = urllib.parse.quote(self.name)
        tr = urllib.parse.quote(self.announce, safe="")
        base = f"magnet:?xt=urn:btih:{self.infohash}&dn={dn}"
        return f"{base}&tr={tr}" if tr else base


def parse_torrent(blob: bytes, expected_infohash: str | None = None) -> TorrentMeta:
    meta = bdecode(blob)
    if not isinstance(meta, dict) or b"info" not in meta:
        raise ValueError("not a torrent: missing info")
    info = meta[b"info"]
    if not isinstance(info, dict):
        raise ValueError("not a torrent: info is not a dict")
    infohash = hashlib.sha1(bencode(info)).hexdigest()
    if expected_infohash and infohash.lower() != expected_infohash.lower():
        raise ValueError(f"infohash mismatch: {infohash} != {expected_infohash}")

    name_raw = info.get(b"name", b"")
    name = name_raw.decode("utf-8", "replace") if isinstance(name_raw, bytes) else str(name_raw)

    files: list[dict[str, Any]] = []
    if b"files" in info:
        for f in info[b"files"]:
            path = "/".join(
                p.decode("utf-8", "replace") if isinstance(p, bytes) else str(p)
                for p in f.get(b"path", [])
            )
            files.append({"path": path, "length": int(f.get(b"length") or 0)})
    elif b"length" in info:
        files.append({"path": name, "length": int(info[b"length"] or 0)})

    announce_raw = meta.get(b"announce", b"")
    announce = announce_raw.decode("utf-8", "replace") if isinstance(announce_raw, bytes) else ""
    comment_raw = meta.get(b"comment", b"")
    comment = comment_raw.decode("utf-8", "replace") if isinstance(comment_raw, bytes) else ""

    return TorrentMeta(
        infohash=infohash,
        name=name,
        total_bytes=sum(f["length"] for f in files),
        file_count=len(files),
        files=files,
        announce=announce,
        comment=comment,
        raw=meta,
    )


def torrent_url(gid: int, infohash: str) -> str:
    return f"https://ehtracker.org/get/{gid}/{infohash}.torrent"


def candidate_score(
    fsize: int,
    added: int,
    gallery_size: int,
    now: int,
    name: str = "",
) -> float:
    ratio = fsize / max(gallery_size, 1)
    if 0.35 <= ratio <= 1.15:
        size_fit = 1.0
    else:
        size_fit = max(0.0, 1 - abs(ratio - 1) / 0.65)
    recency = 1 - min(max(now - added, 0) / (365 * 86400), 1.0)
    name_q = 1.0 if re.search(r"\.(zip|rar|7z)$", name, re.I) else 0.5
    return 0.55 * size_fit + 0.35 * recency + 0.10 * name_q
