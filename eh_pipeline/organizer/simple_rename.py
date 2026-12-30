# -*- coding: utf-8 -*-
"""Simple rename rules mirroring Advanced Renamer's "常用.aren" preset.

The preset has three sequential methods, all applied to the name stem:
1. ``removepattern`` – regex removal of event codes, magazine and quality tags
   (first bracket group is protected so circle/artist names are kept);
2. ``listreplace`` – case-insensitive literal replacements
   ([Colorized]→ 全彩, [無修正]→ 无修, [Uncensored]/[AI]→ removed);
3. ``newname`` – ``000<Inc NrDir:1>``: per-directory sequential numbering,
   starting at 001, zero-padded to 3 digits.

This module is Qt-free so the plan/apply logic can be unit-tested directly.
"""
from __future__ import annotations

import os
import re
import uuid
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from .archive_ops import list_folders
from .naming import safe_name
from .rename_rules import DEFAULT_RULES, ReplaceRule

PRESET_NOTE = "规则来源：Advanced Renamer「常用.aren」的 removepattern + listreplace；图片顺序编号对应 000<Inc NrDir:1>（按目录计数）"

# Exact removepattern regex from 常用.aren (applyto=name, case-insensitive).
REMOVE_PATTERN = re.compile(
    r"(?:^\s*\(C\d{2,3}\)\s*)"
    r"|(?:\s*\([^)]*?(?:異世快楽天|COMIC|WEEKLY|コミック|Web|倶楽部|ダンジョン)[^)]*?\)\s*)"
    r"|(?:\s*\[[^\]]*?(?:汉化|漢化|渣翻|個漢|翻訳|机翻|機翻|翻译|翻譯|DL版|重嵌|嵌字|渣嵌|"
    r"Chinese|Digital|Translate|Uncensored|Decensored|中国语|中国語|中訳|中文|去碼|去码|疏碼|"
    r"ページ欠落|蕪菁堂|酸菜魚|天堂)[^\]]*?\]\s*)",
    re.I,
)
_EVENT_RE = re.compile(r"^\s*\(C\d{2,3}\)\s*", re.I)
_FIRST_BRACKET_RE = re.compile(r"^\s*(\[[^\]]*\])(.*)$", re.S)
class RuleError(ValueError):
    pass


def validate_rules(rules: list[ReplaceRule]) -> None:
    """Raise RuleError for invalid regex patterns (empty rows are skipped)."""
    for i, rule in enumerate(rules or []):
        if not rule.pattern:
            continue
        if rule.regex:
            try:
                re.compile(rule.pattern)
            except re.error as exc:
                raise RuleError(f"第 {i + 1} 条规则正则无效：{exc}") from exc


def apply_replacements(text: str, rules: list[ReplaceRule] | None = None,
                       ignore_case: bool = True) -> str:
    """Apply literal / regex replacement rules in order.

    A literal rule replaces exact text (case-insensitive when ignore_case);
    a regex rule uses Python re syntax and may use backreferences in the
    replacement.  An empty replacement deletes the matched text.
    """
    name = text
    flags = re.I if ignore_case else 0
    for i, rule in enumerate(rules if rules is not None else DEFAULT_RULES):
        pattern = rule.pattern
        if not pattern:
            continue
        try:
            if rule.regex:
                name = re.sub(pattern, rule.replacement, name, flags=flags)
            else:
                name = re.sub(
                    re.escape(pattern),
                    lambda _m, rep=rule.replacement: rep,
                    name,
                    flags=flags,
                )
        except re.error as exc:
            raise RuleError(f"第 {i + 1} 条规则无效：{exc}") from exc
    return name


def replace_markers(stem: str, rules: list[ReplaceRule] | None = None,
                    ignore_case: bool = True) -> str:
    """Apply replacement rules (default: the 常用.aren listreplace set)."""
    return apply_replacements(stem, rules if rules is not None else DEFAULT_RULES, ignore_case)


def apply_name_rules(stem: str, clean: bool = True, replace: bool = True,
                     replace_rules: list[ReplaceRule] | None = None,
                     ignore_case: bool = True) -> str:
    """Apply clean/replace to a name stem; never return an empty name."""
    name = stem
    if clean:
        name = clean_markers(name)
    if replace:
        name = apply_replacements(name, replace_rules, ignore_case)
    name = re.sub(r"\s+", " ", name).strip(" .")
    if not name:
        return stem
    return safe_name(name, max_len=180)


def _safe_sub(pattern: re.Pattern, text: str) -> str:
    """Do not remove a bracket group that looks like [Circle (Artist)]."""
    def repl(m: re.Match) -> str:
        segment = m.group(0)
        if "[" in segment and ("(" in segment or ")" in segment):
            return segment
        return ""

    return pattern.sub(repl, text)


def clean_markers(stem: str) -> str:
    """Apply the preset's removepattern method (first bracket protected)."""
    name = _EVENT_RE.sub("", stem).strip()
    m = _FIRST_BRACKET_RE.match(name)
    if m:
        head, tail = m.group(1), m.group(2)
    else:
        head, tail = "", name
    tail = _safe_sub(REMOVE_PATTERN, tail)
    return (head + tail).strip()


def renumber_stem(number: int, width: int = 3) -> str:
    return f"{int(number):0{max(1, int(width))}d}"


@dataclass
class RenamePair:
    source: Path
    target: Path
    location: str
    note: str = ""
    status: str = "RENAME"     # RENAME | UNCHANGED | CONFLICT


@dataclass
class RenamePlan:
    pairs: list[RenamePair] = field(default_factory=list)
    conflicts: int = 0
    changed: int = 0
    unchanged: int = 0
    total: int = 0

    @property
    def conflict_pairs(self) -> list[RenamePair]:
        return [p for p in self.pairs if p.status == "CONFLICT"]

    @property
    def changed_pairs(self) -> list[RenamePair]:
        return [p for p in self.pairs if p.status == "RENAME"]


def _validate_plan(plan: RenamePlan) -> None:
    changed = plan.changed_pairs
    source_keys = {os.path.normcase(str(p.source)) for p in changed}
    counts = Counter(os.path.normcase(str(p.target)) for p in changed)
    conflicts = 0
    for p in changed:
        reason = ""
        target_key = os.path.normcase(str(p.target))
        if counts[target_key] > 1:
            reason = "目标重名"
        elif p.target.exists() and target_key not in source_keys:
            if target_key != os.path.normcase(str(p.source)):
                reason = "目标已存在"
        if reason:
            p.status = "CONFLICT"
            p.note = reason
            conflicts += 1
    plan.conflicts = conflicts
    plan.changed = sum(1 for p in plan.pairs if p.status == "RENAME")
    plan.unchanged = sum(1 for p in plan.pairs if p.status == "UNCHANGED")


def build_plan(
    work_dir: str | Path,
    mode: str = "files",
    clean: bool = True,
    replace: bool = True,
    renumber: bool = True,
    start: int = 1,
    width: int = 3,
    replace_rules: list[ReplaceRule] | None = None,
    ignore_case: bool = True,
    input_dir: str | Path | None = None,
) -> RenamePlan:
    """Build a rename plan.

    mode:
      - ``images``/``files``: images inside pending folders; optional per-directory
        sequential renumbering (0001, 0002, ...) and/or clean/replace on stems;
      - ``folders``: names of pending folders (clean/replace only);
      - ``archives``: archive file names in the download area (clean/replace only).
    """
    work = Path(work_dir)
    plan = RenamePlan()
    if replace and replace_rules is not None:
        validate_rules(replace_rules)

    if mode == "archives":
        root = Path(input_dir) if input_dir else work
        if root.is_dir():
            from .archive_ops import list_packages

            for archive in list_packages(root):
                new_stem = apply_name_rules(archive.stem, clean=clean, replace=replace,
                                            replace_rules=replace_rules, ignore_case=ignore_case)
                target = archive.with_name(new_stem + archive.suffix)
                status = "UNCHANGED" if str(target) == str(archive) else "RENAME"
                plan.pairs.append(RenamePair(archive, target, "下载区", "", status))
        plan.total = len(plan.pairs)
        _validate_plan(plan)
        return plan

    if not work.is_dir():
        return plan
    folders = [f for f in list_folders(work) if not f.name.startswith(".")]

    if mode == "folders":
        for folder in folders:
            new_stem = apply_name_rules(folder.name, clean=clean, replace=replace,
                                        replace_rules=replace_rules, ignore_case=ignore_case)
            # Folder names keep dots as part of the name (e.g. "Title.v2").
            target = folder.with_name(new_stem) if new_stem != folder.name else folder
            status = "UNCHANGED" if target == folder else "RENAME"
            plan.pairs.append(RenamePair(folder, target, work.name, "", status))
    else:
        from .front_tail import list_folder_images

        for folder in folders:
            images = list_folder_images(folder)
            counters: dict[Path, int] = {}
            for image in images:
                parent = image.parent
                if renumber:
                    n = counters.get(parent, int(start))
                    counters[parent] = n + 1
                    new_stem = renumber_stem(n, width)
                else:
                    new_stem = apply_name_rules(image.stem, clean=clean, replace=replace,
                                                replace_rules=replace_rules, ignore_case=ignore_case)
                target = image.with_name(new_stem + image.suffix)
                if str(target) == str(image):
                    status = "UNCHANGED"
                else:
                    status = "RENAME"
                try:
                    location = parent.relative_to(work).as_posix()
                except ValueError:
                    location = parent.name
                plan.pairs.append(RenamePair(image, target, location, "", status))

    plan.total = len(plan.pairs)
    _validate_plan(plan)
    return plan


def _rename_sequence(pairs: list[tuple[Path, Path]]) -> tuple[int, list[str]]:
    """Two-phase rename; never overwrites and rolls back on failure."""
    errors: list[str] = []
    if not pairs:
        return 0, errors
    source_keys = {os.path.normcase(str(s)) for s, _ in pairs}
    seen_targets: set[str] = set()
    for src, dst in pairs:
        if not src.exists():
            errors.append(f"源不存在：{src}")
        key = os.path.normcase(str(dst))
        if key in seen_targets:
            errors.append(f"目标重名：{dst.name}")
        seen_targets.add(key)
    for src, dst in pairs:
        key = os.path.normcase(str(dst))
        if key != os.path.normcase(str(src)) and dst.exists() and key not in source_keys:
            errors.append(f"目标已存在：{dst}")
    if errors:
        return 0, errors

    staged: list[tuple[Path, Path, Path]] = []
    finalized: list[tuple[Path, Path, Path]] = []
    try:
        for src, dst in pairs:
            tmp = src.with_name(f".{src.name}.ehp-rename-{uuid.uuid4().hex[:8]}.tmp")
            src.rename(tmp)
            staged.append((src, dst, tmp))
        for src, dst, tmp in staged:
            tmp.rename(dst)
            finalized.append((src, dst, tmp))
    except OSError as exc:
        for src, dst, tmp in reversed(finalized):
            try:
                if dst.exists() and not src.exists():
                    dst.rename(src)
            except OSError:
                pass
        for src, dst, tmp in reversed(staged):
            try:
                if tmp.exists() and not src.exists():
                    tmp.rename(src)
            except OSError:
                pass
        return 0, [f"重命名失败，已尝试回滚：{exc}"]
    return len(pairs), []


def apply_rules(
    work_dir: str | Path,
    mode: str = "files",
    clean: bool = True,
    replace: bool = True,
    renumber: bool = True,
    start: int = 1,
    width: int = 3,
    replace_rules: list[ReplaceRule] | None = None,
    ignore_case: bool = True,
    input_dir: str | Path | None = None,
) -> tuple[RenamePlan, int, list[str]]:
    """Recompute the plan against the current filesystem and apply it."""
    plan = build_plan(work_dir, mode, clean, replace, renumber, start, width,
                      replace_rules=replace_rules, ignore_case=ignore_case,
                      input_dir=input_dir)
    if plan.conflicts:
        errs = [f"{p.location}/{p.source.name}: {p.note}" for p in plan.conflict_pairs]
        return plan, 0, errs
    pairs = [(p.source, p.target) for p in plan.changed_pairs]
    count, errors = _rename_sequence(pairs)
    return plan, count, errors


def undo_batch(batch: list[tuple[str, str]]) -> tuple[int, list[str]]:
    """Undo a previously applied batch: (old_source, new_target) pairs."""
    pairs = [(Path(new), Path(old)) for old, new in reversed(batch)]
    return _rename_sequence(pairs)
