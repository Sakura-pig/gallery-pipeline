# -*- coding: utf-8 -*-
"""First/last image selection and a recoverable trash for pending folders.

Used by the "首尾图片处理" page: each folder under the work directory shows
its first N and last N images; deleting a thumbnail moves the file into a
per-folder trash so it can be restored from the folder row.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path

from .naming import IMAGE_EXTS, natural_key


def list_folder_images(folder: str | Path) -> list[Path]:
    """Return image files under *folder* ordered naturally by relative path."""
    root = Path(folder)
    if not root.is_dir():
        return []
    files = [
        p for p in root.rglob("*")
        if p.is_file() and p.suffix.lower() in IMAGE_EXTS
    ]

    def key(p: Path):
        rel = p.relative_to(root).as_posix().lower()
        return natural_key(rel)

    return sorted(files, key=key)


def select_head_tail(images: list[Path], per_side: int = 3) -> tuple[list[Path], list[Path]]:
    """Return (head, tail) with no duplicates when the folder is short."""
    n = max(1, int(per_side))
    if not images:
        return [], []
    head = list(images[:n])
    head_set = set(head)
    tail = [p for p in images[-n:] if p not in head_set]
    return head, tail


def _norm_folder(folder: str | Path) -> Path:
    return Path(folder).expanduser().resolve()


class TrashStore:
    """Per-folder recoverable trash stored outside the work directory.

    Layout::

        root/<folder-key>/meta.json       {"folder": "<abs path>", "items": ["001.png"]}
        root/<folder-key>/files/<relative path>
    """

    def __init__(self, root: str | Path):
        self.root = Path(root)

    def _key(self, folder: str | Path) -> str:
        text = os.path.normcase(str(_norm_folder(folder)))
        return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]

    def _dir(self, folder: str | Path) -> Path:
        return self.root / self._key(folder)

    def _meta_path(self, folder: str | Path) -> Path:
        return self._dir(folder) / "meta.json"

    def _read_meta(self, folder: str | Path) -> dict:
        meta_path = self._meta_path(folder)
        if not meta_path.is_file():
            return {"folder": str(_norm_folder(folder)), "items": []}
        try:
            data = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"folder": str(_norm_folder(folder)), "items": []}
        if not isinstance(data, dict) or not isinstance(data.get("items"), list):
            return {"folder": str(_norm_folder(folder)), "items": []}
        return data

    def _write_meta(self, folder: str | Path, meta: dict) -> None:
        d = self._dir(folder)
        d.mkdir(parents=True, exist_ok=True)
        tmp = d / "meta.json.tmp"
        tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, d / "meta.json")

    @staticmethod
    def _entries(meta: dict) -> list[dict]:
        out = []
        for item in meta.get("items", []):
            if isinstance(item, str):
                out.append({"rel": item, "stored": item})
            elif isinstance(item, dict) and item.get("rel"):
                out.append({"rel": str(item["rel"]),
                            "stored": str(item.get("stored") or item["rel"])})
        return out

    def list_deleted(self, folder: str | Path) -> list[str]:
        meta = self._read_meta(folder)
        d = self._dir(folder)
        return [
            e["rel"] for e in self._entries(meta)
            if (d / "files" / e["stored"]).is_file()
        ]

    def count_deleted(self, folder: str | Path) -> int:
        return len(self.list_deleted(folder))

    def delete(self, folder: str | Path, image: str | Path) -> str:
        """Move *image* into trash; return the relative path used as key."""
        root = _norm_folder(folder)
        img = Path(image).expanduser().resolve()
        try:
            rel = img.relative_to(root).as_posix()
        except ValueError as exc:
            raise ValueError(f"image is outside folder: {img}") from exc
        if not img.is_file():
            raise FileNotFoundError(str(img))
        d = self._dir(root)
        dest = d / "files" / rel
        if dest.exists():
            base = d / "files" / ".dups"
            seq = 1
            while (base / str(seq) / rel).exists():
                seq += 1
            dest = base / str(seq) / rel
        stored = dest.relative_to(d / "files").as_posix()
        dest.parent.mkdir(parents=True, exist_ok=True)
        meta = self._read_meta(root)
        meta["folder"] = str(root)
        entries = self._entries(meta)
        entries.append({"rel": rel, "stored": stored})
        meta["items"] = entries
        # Write metadata first so a crash after the move can still be restored.
        self._write_meta(root, meta)
        shutil.move(str(img), str(dest))
        return rel

    def restore_all(self, folder: str | Path) -> tuple[int, list[str]]:
        """Move all trashed images back; never overwrite existing files.

        Returns (restored_count, errors). Items that could not be restored
        stay in the trash so the restore button remains available.
        """
        root = _norm_folder(folder)
        meta = self._read_meta(root)
        d = self._dir(root)
        restored = 0
        errors: list[str] = []
        remaining: list[dict] = []
        for entry in self._entries(meta):
            rel = entry["rel"]
            src = d / "files" / entry["stored"]
            if not src.is_file():
                continue
            target = (root / rel).resolve()
            try:
                target.relative_to(root)
            except ValueError:
                errors.append(f"unsafe trash entry: {rel}")
                remaining.append(entry)
                continue
            if target.exists():
                errors.append(f"target exists: {rel}")
                remaining.append(entry)
                continue
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src), str(target))
                restored += 1
            except OSError as exc:
                errors.append(f"{rel}: {exc}")
                remaining.append(entry)
        meta["items"] = remaining
        if remaining:
            self._write_meta(root, meta)
        else:
            meta_path = self._meta_path(root)
            meta_path.unlink(missing_ok=True)
            shutil.rmtree(d, ignore_errors=True)
        return restored, errors
