# -*- coding: utf-8 -*-
"""Configuration loading and path resolution."""
from __future__ import annotations

import copy
import os
import re
from pathlib import Path
from typing import Any

import yaml

_ENV_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")


def _expand(value: Any) -> Any:
    if isinstance(value, str):
        def repl(m: re.Match) -> str:
            name, default = m.group(1), m.group(2)
            return os.environ.get(name, default if default is not None else "")

        return _ENV_RE.sub(repl, value)
    if isinstance(value, list):
        return [_expand(v) for v in value]
    if isinstance(value, dict):
        return {k: _expand(v) for k, v in value.items()}
    return value


def _restore_env_placeholders(value: Any, template: Any) -> Any:
    """Keep ``${VAR}`` source text when saving expanded runtime config.

    ``Config.load`` expands environment variables for runtime use.  Saving the
    expanded tree would persist secrets (for example a qB password) in
    ``config.yaml``.  Preserve the original placeholder at exactly those paths.
    """
    if isinstance(template, str) and _ENV_RE.search(template):
        return template
    if isinstance(value, dict):
        source = template if isinstance(template, dict) else {}
        return {
            k: _restore_env_placeholders(v, source.get(k))
            for k, v in value.items()
        }
    if isinstance(value, list):
        source = template if isinstance(template, list) else []
        return [
            _restore_env_placeholders(v, source[i] if i < len(source) else None)
            for i, v in enumerate(value)
        ]
    return value


class Config:
    def __init__(self, raw: dict, base_dir: Path, source_path: Path | None = None,
                 template_raw: dict | None = None):
        self.raw = raw
        self.base_dir = base_dir
        self.source_path = source_path
        self._template_raw = copy.deepcopy(template_raw) if template_raw is not None else None
        self._ensure_defaults()

    @classmethod
    def load(cls, path: str | Path | None = None) -> "Config":
        if path is None:
            path = Path(__file__).resolve().parent.parent / "config.yaml"
            if not path.exists():
                path = Path(__file__).resolve().parent.parent / "config.example.yaml"
        path = Path(path).expanduser().resolve()
        if not path.exists():
            raise FileNotFoundError(f"config not found: {path}")
        template = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        return cls(_expand(template), path.parent, path, template_raw=template)

    def save(self, path: str | Path | None = None) -> Path:
        target = Path(path) if path else self.source_path
        if target is None or Path(target).name == "config.example.yaml":
            target = self.base_dir / "config.yaml"
        target = Path(target).expanduser()
        if not target.is_absolute():
            target = (self.base_dir / target).resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        payload = (
            _restore_env_placeholders(self.raw, self._template_raw)
            if self._template_raw is not None else self.raw
        )
        try:
            tmp.write_text(
                yaml.safe_dump(payload, allow_unicode=True, sort_keys=False),
                encoding="utf-8",
            )
            os.replace(tmp, target)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise
        self.source_path = target
        self._template_raw = copy.deepcopy(payload)
        return target

    def _ensure_defaults(self) -> None:
        d = self.raw
        if not isinstance(d, dict):
            d = {}
            self.raw = d
        for key in ("app", "network", "auth", "search", "download",
                    "naming", "pack", "tags", "mytags", "logging",
                    "archive_processing", "archive", "sites", "front_tail"):
            if not isinstance(d.get(key), dict):
                d[key] = {}
        for key in ("qb", "thunder"):
            if not isinstance(d["download"].get(key), dict):
                d["download"][key] = {}
        d["app"].setdefault("data_dir", "data")
        d["app"].setdefault("workspace_dir", "")
        d["app"].setdefault("work_dir", "data/work")
        d["app"].setdefault("inbox_dir", "data/inbox")
        d["app"].setdefault("quarantine_dir", "data/quarantine")
        d["app"].setdefault("torrent_dir", "data/torrents")
        d["app"].setdefault("library_dir", "data/library")
        d["network"].setdefault("timeout_s", 30)
        d["network"].setdefault("search_interval_s", 3.2)
        d["network"].setdefault("api_batch_size", 25)
        d["network"].setdefault("api_pause_every", 4)
        d["network"].setdefault("api_pause_s", 5.5)
        d["search"].setdefault("categories", ["Doujinshi", "Manga", "Artist CG", "Game CG"])
        if not isinstance(d["search"].get("categories"), list):
            d["search"]["categories"] = ["Doujinshi", "Manga", "Artist CG", "Game CG"]
        d["search"].setdefault("min_pages", 1)
        d["search"].setdefault("min_rating", 0)
        d["download"]["qb"].setdefault("max_active", 2)
        d["download"]["qb"].setdefault("stall_timeout_s", 600)
        d["download"].setdefault("gallery_dl", "")
        d["download"].setdefault("gallery_dl_timeout_s", 3600)
        d["download"].setdefault("archiver_max_size_mb", 50)
        d["download"].setdefault("torrent_save_dir", "data/torrents/all")
        d["naming"].setdefault("image_number_width", 5)
        d["archive"].setdefault("extractor", "auto")
        d["archive"].setdefault("seven_zip", "")
        d["archive"].setdefault("winrar", "")
        d["archive"].setdefault("bandizip", "")
        d["pack"].setdefault("zip_compression", "deflate")
        d["pack"].setdefault("zip_level", 0)
        d["tags"].setdefault("db_file", "data/tags/db.text.json.gz")
        d["archive_processing"].setdefault("input_dir", "inbox/archives")
        d["archive_processing"].setdefault("work_dir", "work/archives")
        d["archive_processing"].setdefault("output_dir", "output")
        d["archive_processing"].setdefault("other_dir", "other")
        d["archive_processing"].setdefault("index_dir", "")
        d["mytags"].setdefault("threshold", 0)
        d["front_tail"].setdefault("per_side", 3)
        d["front_tail"].setdefault("thumb_size", "large")
        workspace = str(d["app"].get("workspace_dir") or "").strip()
        if workspace:
            root = Path(workspace).expanduser()
            d["archive_processing"]["input_dir"] = str(root / "下载")
            d["archive_processing"]["work_dir"] = str(root / "待处理")
            d["archive_processing"]["output_dir"] = str(root / "归档")
            d["app"]["torrent_dir"] = str(root / "种子")

    def get(self, dotted: str, default: Any = None) -> Any:
        cur: Any = self.raw
        for part in dotted.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur

    def path(self, dotted: str, default: str | None = None) -> Path:
        value = self.get(dotted, default)
        if value is None:
            raise KeyError(dotted)
        p = Path(os.path.expandvars(str(value))).expanduser()
        if not p.is_absolute():
            p = (self.base_dir / p).resolve()
        return p

    def ensure_dirs(self) -> None:
        for key in (
            "app.data_dir",
            "app.work_dir",
            "app.inbox_dir",
            "app.quarantine_dir",
            "app.torrent_dir",
            "archive_processing.input_dir",
            "archive_processing.work_dir",
            "archive_processing.output_dir",
            "archive_processing.other_dir",
        ):
            self.path(key).mkdir(parents=True, exist_ok=True)
        log_file = self.get("logging.file")
        if log_file:
            self.path("logging.file").parent.mkdir(parents=True, exist_ok=True)

    @property
    def db_path(self) -> Path:
        return self.path("app.data_dir") / "eh.db"
