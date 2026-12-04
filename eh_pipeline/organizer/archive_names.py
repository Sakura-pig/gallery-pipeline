# -*- coding: utf-8 -*-
"""Archive package-name parser (prep; not yet wired into the organizer).

Rules intentionally protect the first bracket group from the supplied cleanup
regex: ``[Digital Lover (...)]`` is a circle, not a ``Digital`` tag.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

ARCHIVE_EXTS = {".zip", ".7z"}

EVENT_RE = re.compile(
    r"^\s*\((C\d{2,3}|[^)]*(?:サンクリ|同人CG集|成年コミック|COMITIA|例大祭|コミティア)[^)]*)\)\s*",
    re.I,
)
MAGAZINE_RE = re.compile(
    r"\s*\([^)]*?(?:異世快楽天|COMIC|WEEKLY|コミック|Web|倶楽部|ダンジョン)[^)]*?\)\s*",
    re.I,
)
LANG_RE = re.compile(r"(?:中国翻訳|中国語翻訳|中国语|中国語|中訳|中文|chinese|^[漢汉]化$)", re.I)
EDITION_RE = re.compile(r"^(?:DL版|Digital|DL)$", re.I)
UNCENSORED_RE = re.compile(r"^(?:無修正|无修|Uncensored|Decensored)$", re.I)
COLOR_RE = re.compile(r"^(?:全彩|全彩色|彩色|Colorized|Color)$", re.I)
SCANLATOR_RE = re.compile(
    r"(?:汉化|漢化|渣翻|個漢|翻訳|机翻|機翻|翻译|翻譯|重嵌|嵌字|渣嵌|"
    r"translate|整合|個人|个人|组|renyuns|零食|不咕鸟|鬼畜王|蕪菁堂|酸菜魚|天堂)",
    re.I,
)
TAG_WORDS = re.compile(
    r"(?:汉化|漢化|渣翻|個漢|翻訳|机翻|機翻|翻译|翻譯|DL版|重嵌|嵌字|渣嵌|"
    r"Chinese|Digital|Translate|Colorized|Uncensored|Decensored|中国语|中国語|"
    r"中訳|中文|去碼|去码|無修正|疏碼|ページ欠落|蕪菁堂|酸菜魚|天堂)",
    re.I,
)
STANDALONE_FLAGS = re.compile(r"\s*(?:無修正|无修|全彩|全彩色|Colorized)\s*", re.I)
QUALITY_TEXT_RE = re.compile(r"(?:HD|高清晰度|高畫質|高解析|高清|画质|畫質|修復版|修复版)", re.I)


@dataclass
class Group:
    circle: str = ""
    artists: list[str] = field(default_factory=list)
    raw: str = ""
    multi_paren: bool = False

    def display(self) -> str:
        if self.circle and self.artists:
            return f"[{self.circle} ({', '.join(self.artists)})]"
        if self.circle:
            return f"[{self.circle}]"
        if self.artists:
            return f"[{', '.join(self.artists)}]"
        return ""


@dataclass
class ArchiveName:
    raw: str
    stem: str
    event: str = ""
    groups: list[Group] = field(default_factory=list)
    title: str = ""
    language: str = ""
    edition: str = ""
    uncensored: bool = False
    color: bool = False
    scanlator: str = ""
    volume: str = ""
    needs_review: bool = False
    review_reason: str = ""

    @property
    def circle(self) -> str:
        return self.groups[0].circle if self.groups else ""

    @property
    def artist(self) -> str:
        return ", ".join(self.groups[0].artists) if self.groups else ""

    @property
    def group_prefix(self) -> str:
        return " / ".join(g.display() for g in self.groups if g.display())

    def canonical_fallback(self) -> str:
        from .naming import safe_name

        name = " ".join(p for p in (self.group_prefix, self.title) if p)
        if self.uncensored:
            name += " 无修"
        if self.color:
            name += " 全彩"
        return safe_name(name)


def parse_archive_name(filename: str | Path) -> ArchiveName | None:
    """Parse a .zip/.7z package name. Return None for temp/non-archive files."""
    raw = Path(str(filename)).name
    low = raw.lower()
    if low.endswith(".xltd") or ".bt." in low:
        return None
    if Path(raw).suffix.lower() not in ARCHIVE_EXTS:
        return None
    stem = unicodedata.normalize("NFC", Path(raw).stem).strip()
    out = ArchiveName(raw=raw, stem=stem)

    m = EVENT_RE.match(stem)
    if m:
        out.event = m.group(1).strip()
        stem = stem[m.end():].strip()

    # Consume all leading bracket groups. The first bracket is protected from
    # the tag regex; additional leading brackets are groups or known tags.
    while True:
        m = re.match(r"^\s*\[([^\]]*)\]\s*", stem)
        if not m:
            break
        inner = m.group(1).strip()
        if _is_standalone_tag(inner):
            _classify_tag(inner, out)
        else:
            out.groups.extend(_parse_group_bracket(inner))
        stem = stem[m.end():].strip()

    # Remaining brackets are trailing tags.
    def bracket_repl(match: re.Match) -> str:
        text = match.group(1).strip()
        if _is_standalone_tag(text) or TAG_WORDS.search(text):
            _classify_tag(text, out)
            return " "
        # Unknown trailing bracket: keep it rather than silently dropping data.
        return match.group(0)

    stem = re.sub(r"\[([^\]]*)\]", bracket_repl, stem)

    def fullwidth_repl(match: re.Match) -> str:
        text = match.group(1).strip()
        return " " if QUALITY_TEXT_RE.search(text) else match.group(0)

    stem = re.sub(r"【([^】]*)】", fullwidth_repl, stem)
    stem = MAGAZINE_RE.sub(" ", stem)

    # Flags outside brackets (e.g. "... 无修").
    if re.search(r"(?:無修正|无修|Uncensored|Decensored)", stem, re.I):
        out.uncensored = True
    if re.search(r"(?:全彩|全彩色|Colorized)", stem, re.I):
        out.color = True
    stem = STANDALONE_FLAGS.sub(" ", stem)

    out.title = re.sub(r"\s+", " ", stem).strip(" -_")

    if not out.groups:
        out.needs_review = True
        out.review_reason = "no_circle_artist"
    elif len(out.groups) > 1:
        out.needs_review = True
        out.review_reason = "multiple_groups"
    elif any(g.multi_paren for g in out.groups):
        out.needs_review = True
        out.review_reason = "multi_paren"
    if not out.title:
        out.needs_review = True
        out.review_reason = "no_title" if not out.review_reason else out.review_reason + "+no_title"
    return out


def _is_standalone_tag(text: str) -> bool:
    if not text:
        return True
    if text.startswith("[") or text.endswith("]"):
        return False
    if LANG_RE.fullmatch(text) or EDITION_RE.fullmatch(text) or UNCENSORED_RE.fullmatch(text) or COLOR_RE.fullmatch(text):
        return True
    # A bracket containing a name plus parentheses is never a bare tag.
    if "(" in text or ")" in text:
        return False
    return False


def _classify_tag(text: str, out: ArchiveName) -> None:
    if LANG_RE.search(text):
        out.language = text
    elif UNCENSORED_RE.match(text):
        out.uncensored = True
    elif COLOR_RE.match(text):
        out.color = True
    elif EDITION_RE.match(text):
        out.edition = text
    elif SCANLATOR_RE.search(text):
        out.scanlator = text
    elif TAG_WORDS.search(text):
        # Unknown tag-like text: keep in extra rather than losing it silently.
        pass


def _parse_group_bracket(inner: str) -> list[Group]:
    groups = []
    for part in _split_top_level(inner, "、"):
        part = part.strip()
        if not part:
            continue
        m = re.match(r"^(.*?)\s*\(([^()]*)\)\s*$", part)
        if m:
            circle = m.group(1).strip()
            artists = [x.strip() for x in re.split(r"[、,，]", m.group(2)) if x.strip()]
            groups.append(Group(circle=circle, artists=artists, raw=part,
                                multi_paren=circle.count("(") > 0))
        else:
            names = [x.strip() for x in re.split(r"[、,，]", part) if x.strip()]
            if len(names) > 1:
                groups.append(Group(artists=names, raw=part, multi_paren="(" in part or ")" in part))
            else:
                groups.append(Group(circle=part, raw=part, multi_paren="(" in part or ")" in part))
    return groups


def _split_top_level(text: str, sep: str) -> list[str]:
    out, depth, start = [], 0, 0
    for i, ch in enumerate(text):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        elif ch == sep and depth == 0:
            out.append(text[start:i])
            start = i + 1
    out.append(text[start:])
    return out
