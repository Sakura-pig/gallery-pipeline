# -*- coding: utf-8 -*-
"""Local archive-name index for author/circle ambiguity checks.

The index is built from Everything .efu listings (filenames only) and is
optional; it never reads or modifies the referenced files.
"""
from __future__ import annotations

import csv
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from .archive_names import ArchiveName, parse_archive_name


def norm_name(value: str) -> str:
    value = unicodedata.normalize("NFC", value).casefold()
    return " ".join(value.split())


@dataclass
class ArchiveIndex:
    artist_to_circles: dict[str, set[str]] = field(default_factory=dict)

    @classmethod
    def from_efu_dir(cls, root: str | Path) -> "ArchiveIndex":
        root = Path(root)
        index = cls()
        for p in sorted(root.glob("*.efu")):
            with p.open("r", encoding="utf-8-sig", newline="") as f:
                reader = csv.reader(f)
                next(reader, None)
                for row in reader:
                    if not row:
                        continue
                    name = Path(row[0]).name
                    if Path(name).suffix.lower() not in {".zip", ".7z"}:
                        continue
                    parsed = parse_archive_name(name)
                    if parsed:
                        index.add(parsed)
        return index

    def add(self, parsed: ArchiveName) -> None:
        for group in parsed.groups:
            circle = norm_name(group.circle)
            for artist in group.artists:
                a = norm_name(artist)
                if not a:
                    continue
                index = self.artist_to_circles.setdefault(a, set())
                if circle:
                    index.add(circle)

    def ambiguity(self, parsed: ArchiveName) -> list[str]:
        reasons: list[str] = []
        for group in parsed.groups:
            if group.artists:
                for artist in group.artists:
                    circles = self.artist_to_circles.get(norm_name(artist), set())
                    if len(circles) > 1:
                        reasons.append("artist_multiple_circles")
                        break
            else:
                name = norm_name(group.circle)
                circles = self.artist_to_circles.get(name, set())
                if circles and any(c != name for c in circles):
                    reasons.append("single_author_has_circle")
        return sorted(set(reasons))
