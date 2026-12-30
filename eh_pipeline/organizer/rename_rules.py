# -*- coding: utf-8 -*-
"""Stored, user-editable replacement rule sets for 简单重命名.

Each rule is either a literal find/replace pair or a regular expression (the
replacement may be empty to delete matches).  Rule sets are named
规则集1, 规则集2, … and stored as JSON inside the app data directory.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class ReplaceRule:
    pattern: str
    replacement: str = ""
    regex: bool = False

    def to_dict(self) -> dict:
        return {"pattern": self.pattern, "replacement": self.replacement,
                "regex": bool(self.regex)}

    @classmethod
    def from_dict(cls, data: dict) -> "ReplaceRule":
        return cls(
            pattern=str(data.get("pattern", "")),
            replacement=str(data.get("replacement", "")),
            regex=bool(data.get("regex", False)),
        )


@dataclass
class RuleSet:
    name: str
    rules: list[ReplaceRule] = field(default_factory=list)
    ignore_case: bool = True

    def to_dict(self) -> dict:
        return {"name": self.name,
                "ignore_case": bool(self.ignore_case),
                "rules": [r.to_dict() for r in self.rules]}

    @classmethod
    def from_dict(cls, data: dict, fallback_name: str) -> "RuleSet":
        rules = []
        for item in data.get("rules") or []:
            if isinstance(item, dict):
                rules.append(ReplaceRule.from_dict(item))
        return cls(
            name=str(data.get("name") or fallback_name),
            rules=rules,
            ignore_case=bool(data.get("ignore_case", True)),
        )


DEFAULT_RULESET_NAME = "规则集1"
DEFAULT_RULES: list[ReplaceRule] = [
    ReplaceRule("[Colorized]", " 全彩", False),
    ReplaceRule("[無修正]", " 无修", False),
    ReplaceRule("[Uncensored]", "", False),
    ReplaceRule("[AI]", "", False),
]


def default_rulesets() -> list[RuleSet]:
    return [RuleSet(DEFAULT_RULESET_NAME, [ReplaceRule(r.pattern, r.replacement, r.regex)
                                           for r in DEFAULT_RULES], True)]


class RenameRuleStore:
    """JSON-backed store with atomic saves; always keeps at least one rule set."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.rulesets: list[RuleSet] = []
        self.active_name: str = DEFAULT_RULESET_NAME
        self.load_error: str = ""
        self.load()

    # ------------------------------------------------------------- persistence
    def load(self) -> None:
        self.rulesets = []
        self.load_error = ""
        existed = self.path.is_file()
        if existed:
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                items = data.get("rulesets") if isinstance(data, dict) else None
                if isinstance(items, list):
                    for i, item in enumerate(items):
                        if not isinstance(item, dict):
                            continue
                        rs = RuleSet.from_dict(item, f"规则集{i + 1}")
                        if rs.name and all(r.name != rs.name for r in self.rulesets):
                            self.rulesets.append(rs)
                    active = str(data.get("active") or "")
                    if any(r.name == active for r in self.rulesets):
                        self.active_name = active
            except (OSError, ValueError) as exc:
                self.load_error = str(exc)
                self.rulesets = []
        if not self.rulesets:
            self.rulesets = default_rulesets()
            self.active_name = self.rulesets[0].name
            if not existed:
                try:
                    self.save()  # create the default stored rule set on first run
                except OSError:
                    pass
        if not any(r.name == self.active_name for r in self.rulesets):
            self.active_name = self.rulesets[0].name

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "active": self.active_name,
            "rulesets": [r.to_dict() for r in self.rulesets],
        }
        tmp = self.path.with_name(self.path.name + ".tmp")
        try:
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, self.path)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise

    # ----------------------------------------------------------------- queries
    def names(self) -> list[str]:
        return [r.name for r in self.rulesets]

    def get(self, name: str) -> RuleSet | None:
        return next((r for r in self.rulesets if r.name == name), None)

    def active(self) -> RuleSet:
        rs = self.get(self.active_name)
        return rs if rs is not None else self.rulesets[0]

    def set_active(self, name: str) -> None:
        if any(r.name == name for r in self.rulesets):
            self.active_name = name

    def next_name(self) -> str:
        existing = set(self.names())
        i = 1
        while f"规则集{i}" in existing:
            i += 1
        return f"规则集{i}"

    # ----------------------------------------------------------------- editing
    def add(self, name: str | None = None) -> RuleSet:
        name = (name or "").strip() or self.next_name()
        if any(r.name == name for r in self.rulesets):
            raise ValueError(f"规则集已存在：{name}")
        rs = RuleSet(name, [], True)
        self.rulesets.append(rs)
        self.active_name = name
        return rs

    def delete(self, name: str) -> bool:
        if len(self.rulesets) <= 1:
            return False
        before = len(self.rulesets)
        self.rulesets = [r for r in self.rulesets if r.name != name]
        if len(self.rulesets) == before:
            return False
        if self.active_name == name:
            self.active_name = self.rulesets[0].name
        return True

    def rename(self, old: str, new: str) -> bool:
        new = new.strip()
        if not new or new == old:
            return new == old
        if any(r.name == new for r in self.rulesets):
            raise ValueError(f"规则集已存在：{new}")
        rs = self.get(old)
        if rs is None:
            return False
        rs.name = new
        if self.active_name == old:
            self.active_name = new
        return True

    def update_rules(self, name: str, rules: list[ReplaceRule], ignore_case: bool) -> RuleSet:
        rs = self.get(name)
        if rs is None:
            rs = RuleSet(name, [], ignore_case)
            self.rulesets.append(rs)
        rs.rules = [ReplaceRule(r.pattern, r.replacement, bool(r.regex)) for r in rules]
        rs.ignore_case = bool(ignore_case)
        return rs
