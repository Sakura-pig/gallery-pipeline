# -*- coding: utf-8 -*-
"""Archive filename scan, review and approved rename/extract.

The GUI keeps results in memory:

    scan -> GUI table -> approve/final name -> rename/extract

No CSV is required by the GUI or CLI. CSV helpers remain as an optional
export/legacy API for scripts and tests.
"""
from __future__ import annotations

import csv
import hashlib
import os
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from .archive_names import ArchiveName, parse_archive_name
from .archive_index import ArchiveIndex
from .extract import SevenZip, is_archive
from .naming import safe_name
from .pack import pack_directory

REVIEW_FIELDS = [
    "path", "original_name", "proposed_name", "final_name",
    "status", "review_reason", "approved",
    "event", "circle", "artist", "title", "language", "edition",
    "uncensored", "color", "scanlator",
]
TRUE = {"1", "true", "yes", "y", "是", "approved"}


def final_stem(final_name: str, suffix: str = "") -> str:
    """Return a safe target stem without treating dots in the title as extension."""
    name = str(final_name or "").strip()
    low = name.lower()
    suffix = suffix.lower()
    if suffix and low.endswith(suffix):
        name = name[: -len(suffix)]
    elif low.endswith(".zip") or low.endswith(".7z"):
        name = name[:-4]
    return safe_name(name)


@dataclass
class ArchiveItem:
    path: Path
    size: int
    parsed: ArchiveName
    status: str
    final_name: str
    review_reason: str = ""

    def row(self) -> dict[str, str]:
        a = self.parsed
        return {
            "path": str(self.path),
            "original_name": a.raw,
            "proposed_name": a.canonical_fallback(),
            "final_name": self.final_name,
            "status": self.status,
            "review_reason": self.review_reason,
            "approved": "",
            "event": a.event,
            "circle": a.circle,
            "artist": a.artist,
            "title": a.title,
            "language": a.language,
            "edition": a.edition,
            "uncensored": "1" if a.uncensored else "",
            "color": "1" if a.color else "",
            "scanlator": a.scanlator,
        }


@dataclass
class ExtractResult:
    source: Path
    destination: Path
    status: str
    error: str = ""


@dataclass
class RenameResult:
    source: Path
    target: Path
    status: str
    error: str = ""


@dataclass
class PackResult:
    source: Path
    output: Path
    pages: int
    status: str
    error: str = ""


@dataclass
class ScanResult:
    items: list[ArchiveItem] = field(default_factory=list)
    ignored: int = 0
    errors: list[str] = field(default_factory=list)

    @property
    def auto(self) -> int:
        return sum(1 for i in self.items if i.status == "AUTO")

    @property
    def review(self) -> int:
        return sum(1 for i in self.items if i.status == "REVIEW")

    @property
    def unparsed(self) -> int:
        return sum(1 for i in self.items if i.status == "UNPARSED")


def scan_archives(
    root: str | Path,
    recursive: bool = True,
    index: ArchiveIndex | None = None,
) -> ScanResult:
    root = Path(root)
    if not root.exists():
        raise FileNotFoundError(root)
    result = ScanResult()
    iterator = root.rglob("*") if recursive else root.iterdir()
    for p in sorted(iterator):
        if not p.is_file():
            continue
        if p.name.startswith(".") or p.name.lower().endswith(".xltd"):
            result.ignored += 1
            continue
        if not is_archive(p):
            continue
        try:
            parsed = parse_archive_name(p.name)
        except Exception as exc:  # noqa: BLE001
            result.errors.append(f"{p}: {type(exc).__name__}: {exc}")
            continue
        if parsed is None:
            result.ignored += 1
            continue
        reasons = []
        if parsed.needs_review:
            reasons.append(parsed.review_reason or "needs_review")
        if index is not None:
            try:
                reasons.extend(index.ambiguity(parsed))
            except Exception as exc:  # noqa: BLE001
                result.errors.append(f"{p}: index check failed: {type(exc).__name__}: {exc}")
                reasons.append("index_error")
        review_reason = "+".join(dict.fromkeys(r for r in reasons if r))
        status = "REVIEW" if review_reason else "AUTO"
        proposed = parsed.canonical_fallback()
        try:
            size = p.stat().st_size
        except OSError as exc:
            result.errors.append(f"{p}: stat failed: {exc}")
            continue
        result.items.append(
            ArchiveItem(
                path=p,
                size=size,
                parsed=parsed,
                status=status,
                final_name=proposed,
                review_reason=review_reason,
            )
        )
    return result


def write_review_csv(result: ScanResult, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    try:
        with tmp.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=REVIEW_FIELDS)
            writer.writeheader()
            for item in result.items:
                writer.writerow(item.row())
        os.replace(tmp, path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    return path


def read_review_csv(path: str | Path) -> list[dict[str, str]]:
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(path)
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        required = {"path", "original_name", "proposed_name", "final_name", "approved"}
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"review CSV missing columns: {', '.join(sorted(missing))}")
        rows = list(reader)
    return rows


def write_rows_csv(rows: list[dict[str, str]], path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    try:
        with tmp.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=REVIEW_FIELDS, extrasaction="ignore")
            writer.writeheader()
            for row in rows:
                writer.writerow({k: row.get(k, "") for k in REVIEW_FIELDS})
        os.replace(tmp, path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    return path


def is_approved(value: object) -> bool:
    return str(value or "").strip().lower() in TRUE


def _is_approved(row: dict[str, str]) -> bool:
    return is_approved(row.get("approved"))


def approved_rows(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    return [r for r in rows if _is_approved(r)]


def validate_approved(rows: list[dict[str, str]], input_dir: str | Path) -> list[str]:
    """Return validation errors; do not mutate files."""
    input_root = Path(input_dir).resolve()
    errors: list[str] = []
    seen: dict[str, str] = {}
    for row in approved_rows(rows):
        raw_path = str(row.get("path", "")).strip()
        final_name = str(row.get("final_name", "")).strip()
        if not raw_path:
            errors.append("approved row without path")
            continue
        if not final_name:
            errors.append(f"approved row without final_name: {raw_path}")
        p = Path(raw_path)
        try:
            p.resolve().relative_to(input_root)
        except ValueError:
            errors.append(f"path outside input: {raw_path}")
        if not p.is_file() or not is_archive(p):
            errors.append(f"not an archive: {raw_path}")
        stem = final_stem(final_name, p.suffix)
        if stem:
            key = f"{stem.casefold()}{p.suffix.lower()}"
            if key in seen:
                errors.append(f"duplicate final_name: {final_name}")
            seen[key] = raw_path
    return errors


def rename_approved(
    rows: list[dict[str, str]],
    input_dir: str | Path,
    dry_run: bool = False,
    limit: int | None = None,
) -> list[RenameResult]:
    """Rename only approved rows inside their current directory (no overwrite)."""
    errors = validate_approved(rows, input_dir)
    if errors:
        raise ValueError("; ".join(errors[:10]))
    out: list[RenameResult] = []
    for row in approved_rows(rows):
        if limit is not None and len(out) >= limit:
            break
        source = Path(row["path"])
        final = str(row.get("final_name", "")).strip()
        stem = final_stem(final, source.suffix)
        if not stem:
            out.append(RenameResult(source, source, "ERROR", "empty final_name"))
            continue
        target = source.with_name(f"{stem}{source.suffix.lower()}")
        if target == source:
            out.append(RenameResult(source, target, "SKIPPED"))
            continue
        if target.exists():
            out.append(RenameResult(source, target, "ERROR", "target already exists"))
            continue
        if dry_run:
            out.append(RenameResult(source, target, "WOULD_RENAME"))
            continue
        try:
            source.rename(target)
        except OSError as exc:
            out.append(RenameResult(source, target, "ERROR", str(exc)))
            continue
        row["path"] = str(target)
        row["final_name"] = target.stem
        out.append(RenameResult(source, target, "RENAMED"))
    return out


def extract_approved(
    rows: list[dict[str, str]],
    input_dir: str | Path,
    work_dir: str | Path,
    seven: SevenZip,
    limit: int | None = None,
) -> list[ExtractResult]:
    """Extract only approved review rows. Never touches source archives."""
    errors = validate_approved(rows, input_dir)
    if errors:
        raise ValueError("; ".join(errors[:10]))
    work = Path(work_dir)
    work.mkdir(parents=True, exist_ok=True)
    out: list[ExtractResult] = []
    for row in approved_rows(rows):
        if limit is not None and len(out) >= limit:
            break
        source = Path(row["path"])
        digest = hashlib.sha1(str(source.resolve()).encode("utf-8")).hexdigest()[:10]
        label = final_stem(str(row.get("final_name", "")), source.suffix)[:80] or "untitled"
        base = work / f"{label}-{digest}"
        dest = base
        serial = 1
        while dest.exists():
            dest = work / f"{label}-{digest}-{serial}"
            serial += 1
        tmp = Path(tempfile.mkdtemp(prefix=f".extract-{digest}-", dir=work))
        try:
            seven.extract(source, tmp)
            tmp.rename(dest)
            row["extracted_dir"] = str(dest)
            out.append(ExtractResult(source=source, destination=dest, status="EXTRACTED"))
        except Exception as exc:  # noqa: BLE001
            shutil.rmtree(tmp, ignore_errors=True)
            out.append(ExtractResult(source=source, destination=base, status="ERROR", error=str(exc)))
    return out


def pack_extracted(
    rows: list[dict[str, str]],
    output_dir: str | Path,
    compression: str = "deflate",
    limit: int | None = None,
    level: int | None = None,
) -> list[PackResult]:
    """Pack extracted directories into output ZIPs; never overwrite output."""
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    out: list[PackResult] = []
    for row in approved_rows(rows):
        if limit is not None and len(out) >= limit:
            break
        source_text = str(row.get("extracted_dir", "")).strip()
        source = Path(source_text) if source_text else Path("")
        final = str(row.get("final_name", "")).strip()
        if not source_text or not source.is_dir():
            out.append(PackResult(source, output_dir, 0, "ERROR", "not extracted"))
            continue
        stem = final_stem(final, Path(str(row.get("path", ""))).suffix)
        target = output_dir / f"{stem}.zip"
        if not stem:
            out.append(PackResult(source, target, 0, "ERROR", "empty final_name"))
            continue
        if target.exists():
            out.append(PackResult(source, target, 0, "ERROR", "target already exists"))
            continue
        try:
            info = pack_directory(source, target, compression=compression, level=level)
            row["packed_zip"] = str(target)
            row["pages"] = str(info["pages"])
            out.append(PackResult(source, target, int(info["pages"]), "PACKED"))
        except Exception as exc:  # noqa: BLE001
            out.append(PackResult(source, target, 0, "ERROR", str(exc)))
    return out


def review_counts(rows: list[dict[str, str]]) -> dict[str, int]:
    return {
        "total": len(rows),
        "approved": len(approved_rows(rows)),
        "auto": sum(1 for r in rows if r.get("status") == "AUTO"),
        "review": sum(1 for r in rows if r.get("status") == "REVIEW"),
        "unparsed": sum(1 for r in rows if r.get("status") == "UNPARSED"),
    }
