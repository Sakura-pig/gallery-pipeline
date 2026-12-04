# -*- coding: utf-8 -*-
"""Pure filename/page-order helpers for the organizer (prep, not yet wired)."""
from __future__ import annotations

import re
from pathlib import Path

# The reference downloader prefixes every page with 17 and a 4-6 digit sequence.
PREFIX_RE = re.compile(r"^17(\d{4,6})$")
LEADING_RE = re.compile(r"^(\d{1,6})[ _.\-]+")
TAIL_RE = re.compile(r"^[A-Za-z_]+(\d+)$")
TIMESTAMP_RE = re.compile(r"^IMG_(\d{8})_(\d{6})$", re.I)


def page_number(name: str) -> int | None:
    """Return the page sequence encoded in a filename, if unambiguous."""
    stem = Path(name).stem
    m = PREFIX_RE.match(stem)
    if m:
        return int(m.group(1))
    m = LEADING_RE.match(stem)
    if m:
        return int(m.group(1))
    m = TAIL_RE.match(stem)
    if m:
        return int(m.group(1))
    return None


def natural_key(name: str) -> list:
    return [int(p) if p.isdigit() else p.casefold() for p in re.split(r"(\d+)", Path(name).name)]


def ordered(names: list[str]) -> list[str]:
    """Order names by explicit page number, then naturally; timestamps fall back to natural order."""
    decorated = [(page_number(n), n) for n in names]
    if all(n is not None for n, _ in decorated):
        decorated.sort(key=lambda item: (item[0], natural_key(item[1])))
        return [n for _, n in decorated]
    return sorted(names, key=natural_key)


def plan_targets(names: list[str], width: int = 5) -> list[str]:
    """Preview target names: flat, 1-based, fixed width, original extensions."""
    result = []
    for idx, name in enumerate(ordered(names), 1):
        result.append(f"{idx:0{width}d}{Path(name).suffix.lower()}")
    return result
