# -*- coding: utf-8 -*-
"""Advanced Renamer (.aren) preset compiler, with the known false-positive fix."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

EVENT_RE = re.compile(r"^\s*\(C\d{2,3}\)\s*", re.I)
FIRST_BRACKET_RE = re.compile(r"^\s*(\[[^\]]*\])(.*)$", re.S)


@dataclass
class ArenPreset:
    path: Path
    patterns: list[re.Pattern]

    @classmethod
    def load(cls, path: str | Path) -> "ArenPreset":
        p = Path(path)
        data = json.loads(p.read_text(encoding="utf-8-sig"))
        patterns = []
        for method in data.get("methods", []):
            if method.get("methodname") == "removepattern" and method.get("active"):
                patterns.append(re.compile(method["pattern"], re.I))
        return cls(p, patterns)

    def clean(self, name: str) -> str:
        """Normalize a raw folder/archive name.

        Invariant: the first bracket group (circle/artist) is never removed.
        This protects e.g. ``[Digital Lover (なかじまゆか)]`` from the
        ``Digital`` quality-marker rule.
        """
        name = EVENT_RE.sub("", name).strip()
        m = FIRST_BRACKET_RE.match(name)
        if m:
            head, tail = m.group(1), m.group(2)
        else:
            head, tail = "", name
        for pattern in self.patterns:
            tail = _safe_sub(pattern, tail)
        return (head + tail).strip()

    def clean_component(self, text: str) -> str:
        """Clean a title component; no leading bracket protection needed."""
        for pattern in self.patterns:
            text = _safe_sub(pattern, text)
        return text.strip()


def _safe_sub(pattern: re.Pattern, text: str) -> str:
    def repl(m: re.Match) -> str:
        segment = m.group(0)
        # A bracket group containing parentheses is a circle+artist, not a tag.
        if "[" in segment and ("(" in segment or ")" in segment):
            return segment
        return ""

    return pattern.sub(repl, text)


def default_preset_path() -> Path:
    return Path("presets") / "常用.aren"
