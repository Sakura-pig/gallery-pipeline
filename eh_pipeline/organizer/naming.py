# -*- coding: utf-8 -*-
"""Canonical book names and image numbering."""
from __future__ import annotations

import re
import unicodedata
from pathlib import Path

from ..models import GalleryMeta
from .aren import ArenPreset

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
ILLEGAL = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
NUM_RE = re.compile(r"^(\d+)$")


def safe_name(name: str, max_len: int = 180) -> str:
    name = unicodedata.normalize("NFC", name)
    name = ILLEGAL.sub(" ", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    if not name:
        name = "untitled"
    stem = name.split(".", 1)[0].upper()
    if stem in {
        "CON", "PRN", "AUX", "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }:
        name = "_" + name
    if len(name) > max_len:
        name = name[:max_len].rstrip(" .")
    return name


def _first(tags: dict[str, list[str]], ns: str) -> str:
    values = tags.get(ns) or []
    return values[0] if values else ""


def _looks_like_circle(candidate: str, circle: str, artist: str) -> bool:
    inner = candidate.strip("[] ").strip()
    if not inner:
        return False
    low = inner.lower()
    if circle and (circle.lower() in low or low in circle.lower()):
        return True
    if artist and (artist.lower() in low or low in artist.lower()):
        return True
    if "(" in inner or ")" in inner:
        return True
    # A bare leading bracket that is not a known language/quality marker is
    # almost always the circle name in EH titles.
    return not re.search(
        r"汉化|漢化|中国翻訳|Chinese|English|DL版|Digital|Decensored|Uncensored|"
        r"COMIC|WEEKLY|コミック|Web|倶楽部|ダンジョン",
        inner, re.I,
    )


def canonical_name(
    meta: GalleryMeta,
    preset: ArenPreset | None = None,
    prefer_jpn: bool = True,
    keep_uncensored: bool = True,
) -> str:
    tags = meta.tags_ns()
    circle = _first(tags, "group")
    artist = _first(tags, "artist")
    parody = _first(tags, "parody")
    title = (meta.title_jpn if prefer_jpn and meta.title_jpn else meta.title) or meta.title
    title = title.strip()

    display_circle = ""
    m = re.match(r"^\s*(\[[^\]]*\])\s*(.+)$", title, re.S)
    if m and _looks_like_circle(m.group(1), circle, artist):
        display_circle = m.group(1)
        title = m.group(2).strip()

    uncensored = keep_uncensored and (
        any(t == "uncensored" or t.endswith(":uncensored") for t in meta.tags)
        or "无修" in title
        or "無修" in title
    )
    if keep_uncensored:
        title = title.replace("无修", "").replace("無修", "").strip()

    if preset:
        title = preset.clean_component(title) or title

    if display_circle:
        prefix = display_circle
    elif circle and artist:
        prefix = f"[{circle} ({artist})]"
    elif circle:
        prefix = f"[{circle}]"
    elif artist:
        prefix = f"[{artist}]"
    else:
        prefix = f"[{meta.uploader or 'unknown'}]"

    name = f"{prefix} {title}".strip()
    if parody:
        name += f" ({parody})"
    if uncensored:
        name += " 无修"
    return safe_name(name)


def natural_key(name: str):
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", name)]


def is_image(name: str | Path) -> bool:
    return Path(name).suffix.lower() in IMAGE_EXTS


def list_images(root: str | Path) -> list[Path]:
    root = Path(root)
    return sorted(
        (p for p in root.rglob("*") if p.is_file() and is_image(p.name)),
        key=lambda p: natural_key(p.name),
    )


def plan_image_names(names: list[str], width: int = 5) -> list[str]:
    """Return target image names for a flat archive.

    If all stems are numeric and contiguous, preserve the original names
    (including their zero-padding width). Otherwise renumber from 1 with
    ``width`` digits.
    """
    stems = [Path(n).stem for n in names]
    nums: list[int] = []
    for stem in stems:
        m = NUM_RE.match(stem)
        if not m:
            nums = []
            break
        nums.append(int(m.group(1)))
    if nums and min(nums) == 1 and sorted(nums) == list(range(1, 1 + len(nums))):
        return names
    out = []
    for idx, name in enumerate(names, 1):
        out.append(f"{idx:0{width}d}{Path(name).suffix.lower()}")
    return out
