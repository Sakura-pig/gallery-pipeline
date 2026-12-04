# -*- coding: utf-8 -*-
"""Tag/time filter engine for gallery selection.

Supports mixed boolean tag rules, e.g.:

    default_action: allow
    rules:
      - id: deny_furry
        action: deny
        priority: 100
        when: {tag: "f:furry"}
      - id: allow_yaoi_cross
        action: allow
        priority: 200
        when:
          all:
            - tag: "m:yaoi"
            - any:
                - tag: "m:crossdressing"
                - tag: "m:otokonoko"

Higher priority wins; first matching rule is final.
"""
from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from .models import GalleryMeta

NS_ALIASES = {
    "a": "artist", "artist": "artist",
    "c": "character", "char": "character", "character": "character",
    "cos": "cosplayer", "cosplayer": "cosplayer",
    "f": "female", "female": "female",
    "g": "group", "circle": "group", "group": "group",
    "l": "language", "lang": "language", "language": "language",
    "loc": "location", "location": "location",
    "m": "male", "male": "male",
    "x": "mixed", "mixed": "mixed",
    "o": "other", "other": "other",
    "p": "parody", "series": "parody", "parody": "parody",
    "r": "reclass", "reclass": "reclass",
}


def normalize_tag(tag: str) -> str:
    tag = tag.strip().lower()
    if ":" not in tag:
        return tag
    ns, _, value = tag.partition(":")
    return f"{NS_ALIASES.get(ns, ns)}:{value.strip()}"


def normalize_tags(tags: list[str]) -> set[str]:
    return {normalize_tag(t) for t in tags if isinstance(t, str) and t}


@dataclass
class Decision:
    allowed: bool
    rule_id: str
    reasons: list[str] = field(default_factory=list)


@dataclass
class Rule:
    id: str
    action: str          # allow | deny
    priority: int
    when: dict[str, Any]

    def matches(self, tags: set[str], meta: GalleryMeta) -> bool:
        return _eval(self.when, tags, meta)


def _eval(cond: dict[str, Any], tags: set[str], meta: GalleryMeta) -> bool:
    if not isinstance(cond, dict):
        return False
    if "all" in cond:
        values = cond["all"]
        return isinstance(values, list) and all(_eval(c, tags, meta) for c in values)
    if "any" in cond:
        values = cond["any"]
        return isinstance(values, list) and any(_eval(c, tags, meta) for c in values)
    if "not" in cond:
        return isinstance(cond["not"], dict) and not _eval(cond["not"], tags, meta)
    if "weighted" in cond:
        spec = cond["weighted"] or {}
        if not isinstance(spec, dict):
            return False
        try:
            minimum = float(spec.get("min", 1))
        except (TypeError, ValueError):
            minimum = 1.0
        # The list is ordered: the first matching tag decides. This makes
        # manual ordering (e.g. crossdressing > yaoi) meaningful.
        for item in spec.get("tags") or []:
            if isinstance(item, str):
                tag, weight = item, 1.0
            elif isinstance(item, dict):
                tag = item.get("tag", "")
                try:
                    weight = float(item.get("weight", 1))
                except (TypeError, ValueError):
                    weight = 1.0
            else:
                continue
            if normalize_tag(str(tag)) in tags:
                return weight >= minimum
        return False

    matched = True
    if "tag" in cond:
        text = str(cond["tag"])
        if text.endswith(":*"):
            ns = normalize_tag(text[:-2])
            matched = matched and any(t.startswith(ns + ":") for t in tags)
        else:
            matched = matched and normalize_tag(text) in tags
    if "tag_any" in cond:
        wanted = {normalize_tag(str(x)) for x in cond["tag_any"]}
        matched = matched and bool(wanted & tags)
    if "tag_all" in cond:
        wanted = {normalize_tag(str(x)) for x in cond["tag_all"]}
        matched = matched and wanted.issubset(tags)
    if "namespace" in cond:
        ns = NS_ALIASES.get(str(cond["namespace"]).lower(), str(cond["namespace"]).lower())
        matched = matched and any(t.startswith(ns + ":") for t in tags)
    if "text" in cond:
        needle = str(cond["text"]).casefold()
        hay = f"{meta.title} {meta.title_jpn}".casefold()
        matched = matched and needle in hay
    if "category" in cond:
        matched = matched and meta.category == str(cond["category"])
    return matched


class FilterSet:
    def __init__(
        self,
        default_action: str = "allow",
        rules: list[Rule] | None = None,
        exclude_uploaders: list[str] | None = None,
    ):
        self.default_action = default_action if default_action in ("allow", "deny") else "allow"
        self.rules = sorted(rules or [], key=lambda r: r.priority, reverse=True)
        self.exclude_uploaders = {
            str(u).strip().casefold()
            for u in (exclude_uploaders or [])
            if isinstance(u, str) and str(u).strip()
        }

    @classmethod
    def from_config(cls, cfg: dict[str, Any] | None) -> "FilterSet":
        cfg = cfg or {}
        rules = []
        for i, raw in enumerate(cfg.get("rules") or []):
            if not isinstance(raw, dict):
                continue
            action = str(raw.get("action", "deny")).lower()
            if action not in ("allow", "deny"):
                continue
            when = raw.get("when") or {}
            if not isinstance(when, dict):
                continue
            try:
                priority = int(raw.get("priority", 100))
            except (TypeError, ValueError):
                priority = 100
            rules.append(Rule(
                id=str(raw.get("id") or f"rule_{i}"),
                action=action,
                priority=priority,
                when=when,
            ))
        uploaders = cfg.get("exclude_uploaders") or []
        if not isinstance(uploaders, list):
            uploaders = []
        return cls(
            str(cfg.get("default_action", "allow")),
            rules,
            uploaders,
        )

    def evaluate(self, meta: GalleryMeta) -> Decision:
        uploader = str(meta.uploader or "").strip().casefold()
        if uploader and uploader in self.exclude_uploaders:
            return Decision(False, "excluded_uploader", ["excluded_uploader"])
        tags = normalize_tags(meta.tags)
        for rule in self.rules:
            if rule.matches(tags, meta):
                return Decision(rule.action == "allow", rule.id, [rule.id])
        return Decision(self.default_action == "allow", "default", ["default"])


@dataclass
class TimeWindow:
    after: int | None = None
    before: int | None = None

    @classmethod
    def from_config(
        cls,
        cfg: dict[str, Any] | None,
        last_scan_at: int | None,
        now: int | None = None,
    ) -> "TimeWindow":
        cfg = cfg or {}
        now = int(now if now is not None else time.time())
        mode = str(cfg.get("mode", "since_last_scan")).lower()
        if mode == "since_last_scan":
            if last_scan_at:
                return cls(after=int(last_scan_at), before=None)
            hours = int(cfg.get("initial_lookback_hours", 24))
            return cls(after=now - hours * 3600, before=None)
        if mode == "hours":
            return cls(after=now - int(cfg.get("hours", 24)) * 3600, before=None)
        if mode == "days":
            return cls(after=now - int(cfg.get("days", 7)) * 86400, before=None)
        if mode == "absolute":
            return cls(
                after=_parse_ts(cfg.get("after")),
                before=_parse_ts(cfg.get("before")),
            )
        return cls()

    def contains(self, posted_at: int) -> bool:
        if self.after is not None and posted_at < self.after:
            return False
        if self.before is not None and posted_at > self.before:
            return False
        return True


def _parse_ts(value: Any) -> int | None:
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).strip()
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp())


def scan_state_key(query: str, categories: set[str] | list[str] | None,
                   filters_cfg: dict[str, Any] | None) -> str:
    """Incremental cursor is per query + category set + tag rules."""
    payload = json.dumps(
        {
            "query": query,
            "categories": sorted(categories or []),
            "filters": filters_cfg or {},
        },
        ensure_ascii=False, sort_keys=True,
    )
    digest = hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]
    return f"last_scan_at:{digest}"
