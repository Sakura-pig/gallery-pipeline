# -*- coding: utf-8 -*-
"""EhTagTranslation database loader + namespace colors."""
from __future__ import annotations

import gzip
import json
import os
import re
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .filters import normalize_tag

NS_COLORS = {
    "language": "#00c853",
    "female": "#ff9800",
    "male": "#4a7dff",
    "mixed": "#9c27b0",
    "other": "#9e9e9e",
    "parody": "#e91e63",
    "character": "#00bcd4",
    "group": "#f44336",
    "artist": "#ff5722",
    "cosplayer": "#ff4081",
    "location": "#009688",
    "reclass": "#795548",
}

RELEASE_API = "https://api.github.com/repos/EhTagTranslation/Database/releases/latest"
ASSET_NAME = "db.text.json.gz"


@dataclass
class TagInfo:
    namespace: str
    tag: str
    name: str
    intro: str = ""


class TagDatabase:
    def __init__(self) -> None:
        self.namespaces: dict[str, str] = {}
        self.tags: dict[str, dict[str, dict[str, str]]] = {}

    @classmethod
    def load(cls, path: str | Path) -> "TagDatabase":
        p = Path(path)
        if not p.exists():
            raise FileNotFoundError(p)
        opener = gzip.open if p.suffix == ".gz" else open
        with opener(p, "rt", encoding="utf-8") as f:  # type: ignore[arg-type]
            raw = json.load(f)
        return cls.from_dict(raw)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "TagDatabase":
        db = cls()
        for block in raw.get("data", []):
            ns = str(block.get("namespace") or "")
            if not ns:
                continue
            data = block.get("data") or {}
            if ns == "rows":
                db.namespaces = {
                    str(k): str((v or {}).get("name") or k) for k, v in data.items()
                }
                continue
            if isinstance(data, dict):
                db.tags[ns] = {
                    str(k).lower(): {
                        "name": str((v or {}).get("name") or k),
                        "intro": str((v or {}).get("intro") or ""),
                    }
                    for k, v in data.items()
                }
        return db

    def lookup(self, tag: str) -> TagInfo:
        norm = normalize_tag(tag)
        ns, _, value = norm.partition(":")
        entry = (self.tags.get(ns) or {}).get(value)
        if entry:
            return TagInfo(ns, norm, entry.get("name") or value, entry.get("intro") or "")
        return TagInfo(ns, norm, value or tag, "")

    def translate(self, tag: str) -> str:
        return self.lookup(tag).name

    def namespace_name(self, ns: str) -> str:
        return self.namespaces.get(ns, ns)

    @staticmethod
    def color(tag_or_ns: str) -> str:
        ns = tag_or_ns.partition(":")[0] if ":" in tag_or_ns else tag_or_ns
        return NS_COLORS.get(ns, "#607d8b")


def update_from_github(dest: str | Path, proxy: str | None = None) -> Path:
    """Download the latest db.text.json.gz release asset."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    handlers: list[urllib.request.BaseHandler] = []
    if proxy:
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    opener = urllib.request.build_opener(*handlers)
    req = urllib.request.Request(
        RELEASE_API,
        headers={"User-Agent": "eh-pipeline", "Accept": "application/vnd.github+json"},
    )
    with opener.open(req, timeout=60) as resp:
        release = json.load(resp)
    asset = next((a for a in release.get("assets", []) if a.get("name") == ASSET_NAME), None)
    if not asset:
        raise RuntimeError(f"asset {ASSET_NAME} not found in latest release")
    req = urllib.request.Request(asset["browser_download_url"], headers={"User-Agent": "eh-pipeline"})
    with opener.open(req, timeout=120) as resp:
        data = resp.read()
    tmp = dest.with_name(dest.name + ".tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, dest)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    return dest
