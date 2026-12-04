# -*- coding: utf-8 -*-
"""EH-style tags: display weight / watch / hide / color.

Positive weight = download tag; negative weight = non-download tag.
Order/weight is for display sorting only; the separator decides download.
"""
from __future__ import annotations

from dataclasses import dataclass

from .db import Database
from .filters import normalize_tag, normalize_tags
from .models import GalleryMeta


@dataclass
class TagPref:
    tag: str
    weight: int = 10
    watch: bool = False
    hide: bool = False
    color: str = ""


@dataclass
class MyTagsDecision:
    allowed: bool
    reason: str
    score: int
    watched: bool


class MyTags:
    def __init__(self, db: Database, threshold: int = 0):
        self.db = db
        try:
            self.threshold = int(threshold)
        except (TypeError, ValueError):
            self.threshold = 0
        self.prefs: dict[str, TagPref] = {}
        self.reload()

    def reload(self) -> None:
        self.prefs = {}
        for row in self.db.list_tag_prefs():
            tag = normalize_tag(row["tag"])
            try:
                weight = int(row["weight"])
            except (TypeError, ValueError):
                weight = 10
            self.prefs[tag] = TagPref(
                tag=tag,
                weight=weight,
                watch=bool(row["watch"]),
                hide=bool(row["hide"]),
                color=str(row["color"] or ""),
            )

    def evaluate(self, meta: GalleryMeta) -> MyTagsDecision:
        tags = normalize_tags(meta.tags)
        score = 0
        watched = False
        download_match = False
        nondownload_match = False
        for tag in tags:
            pref = self.prefs.get(tag)
            if not pref:
                continue
            if pref.hide:
                return MyTagsDecision(False, f"mytags_hide:{tag}", score, watched)
            score += pref.weight
            watched = watched or pref.watch
            if pref.weight > 0:
                download_match = True
            else:
                nondownload_match = True
        if download_match:
            return MyTagsDecision(True, "mytags_download", score, watched)
        if nondownload_match:
            return MyTagsDecision(False, "mytags_nondownload", score, watched)
        return MyTagsDecision(True, "mytags_ok", score, watched)

    def color(self, tag: str) -> str | None:
        pref = self.prefs.get(normalize_tag(tag))
        return pref.color if pref and pref.color else None
