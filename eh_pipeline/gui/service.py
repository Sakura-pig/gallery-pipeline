# -*- coding: utf-8 -*-
"""Service facade used by the Qt GUI (keeps Qt out of the core)."""
from __future__ import annotations

import copy
import json
import shutil
import tempfile
from pathlib import Path
from typing import Any

import yaml

from ..config import Config
from ..db import Database
from ..download.archiver import ArchiverClient
from ..download.manager import DownloadManager, build_qb
from ..download.no_torrent import (
    ArchiverBackend, GalleryDL, cookies_to_netscape,
)
from ..download.thunder import ThunderClient, build_thunder
from ..eh.auth import EhAuth
from ..eh.client import EhClient
from ..filters import FilterSet, TimeWindow, scan_state_key
from ..http import HttpClient
from ..models import GalleryMeta
from ..mytags import MyTags
from ..organizer.naming import safe_name
from ..organizer.pack import configured_zip_level
from ..tags import TagDatabase


class Service:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        cfg.ensure_dirs()
        self.http = HttpClient(
            proxy=cfg.get("network.proxy"),
            user_agent=str(cfg.get("network.user_agent")),
            timeout=float(cfg.get("network.timeout_s", 30)),
            require_proxy=bool(cfg.get("network.require_proxy", True)),
        )
        self.db = Database(cfg.db_path)
        self.mytags = MyTags(self.db, int(cfg.get("mytags.threshold", 0)))
        self.eh = EhClient(self.http, cfg)
        self.auth = EhAuth(self.http, cfg)
        if self.auth.cookie_file.is_file():
            try:
                self.auth.load()
            except Exception:
                pass
        self.qb = build_qb(cfg)
        self.thunder = build_thunder(cfg)
        self.manager = DownloadManager(cfg, self.db, self.qb)
        self.filters_file = cfg.path("app.data_dir") / "filters.yaml"
        if self.filters_file.exists():
            try:
                raw = yaml.safe_load(self.filters_file.read_text(encoding="utf-8")) or {}
                cfg.raw["filters"] = raw.get("filters", raw)
            except Exception:
                pass
        self.filters = FilterSet.from_config(cfg.get("filters"))
        self.filters_cfg = copy.deepcopy(cfg.get("filters") or {})
        self.tags_db: TagDatabase | None = None
        try:
            self.tags_db = TagDatabase.load(cfg.path("tags.db_file"))
        except Exception:
            self.tags_db = None

    def close(self) -> None:
        self.db.close()

    def reload(self) -> None:
        """Rebuild network/qB clients after settings change (DB is kept)."""
        self.cfg.ensure_dirs()
        self.http = HttpClient(
            proxy=self.cfg.get("network.proxy"),
            user_agent=str(self.cfg.get("network.user_agent")),
            timeout=float(self.cfg.get("network.timeout_s", 30)),
            require_proxy=bool(self.cfg.get("network.require_proxy", True)),
        )
        self.mytags = MyTags(self.db, int(self.cfg.get("mytags.threshold", 0)))
        self.eh = EhClient(self.http, self.cfg)
        self.auth = EhAuth(self.http, self.cfg)
        if self.auth.cookie_file.is_file():
            try:
                self.auth.load()
            except Exception:
                pass
        self.qb = build_qb(self.cfg)
        self.thunder = build_thunder(self.cfg)
        self.manager = DownloadManager(self.cfg, self.db, self.qb)
        self.filters_file = self.cfg.path("app.data_dir") / "filters.yaml"
        if self.filters_file.exists():
            try:
                raw = yaml.safe_load(self.filters_file.read_text(encoding="utf-8")) or {}
                self.cfg.raw["filters"] = raw.get("filters", raw)
            except Exception:
                pass
        self.filters = FilterSet.from_config(self.cfg.get("filters"))
        self.filters_cfg = copy.deepcopy(self.cfg.get("filters") or {})
        try:
            self.tags_db = TagDatabase.load(self.cfg.path("tags.db_file"))
        except Exception:
            self.tags_db = None

    # ------------------------------------------------------------------ scan
    def _filter_meta(self, meta: GalleryMeta) -> bool:
        """Unified tag-center filter: uploader exclusion + download tags."""
        excluded = {
            str(x).strip().casefold()
            for x in (self.filters_cfg.get("exclude_uploaders") or [])
            if isinstance(x, str) and str(x).strip()
        }
        uploader = str(meta.uploader or "").strip().casefold()
        if uploader and uploader in excluded:
            return False
        return self.mytags.evaluate(meta).allowed

    def scan(
        self,
        query: str,
        pages: int,
        categories: set[str],
        min_pages: int,
        min_rating: float,
        time_mode: str = "since_last_scan",
        after: str = "",
        before: str = "",
    ) -> dict[str, Any]:
        time_cfg = dict(self.cfg.get("filters.time") or {})
        if time_mode == "24h":
            time_cfg = {"mode": "hours", "hours": 24}
        elif time_mode == "7d":
            time_cfg = {"mode": "days", "days": 7}
        elif time_mode == "custom":
            before_value = before
            if len(str(before)) == 10:
                before_value = f"{before}T23:59:59"
            time_cfg = {"mode": "absolute", "after": after, "before": before_value}
        else:
            time_cfg["mode"] = "since_last_scan"
        state_key = scan_state_key(query, categories, self.cfg.get("filters"))
        last_scan = self.db.get_setting(state_key)
        try:
            last_scan_ts = int(last_scan) if last_scan else None
        except (TypeError, ValueError):
            last_scan_ts = None
        window = TimeWindow.from_config(
            time_cfg, last_scan_ts,
        )
        stats: dict[str, int] = {}
        scan_pages = pages
        if time_mode in ("24h", "7d", "custom"):
            try:
                max_pages = int(self.cfg.get("search.max_pages_per_run", 10))
            except (TypeError, ValueError):
                max_pages = 10
            scan_pages = max(pages, max_pages)
        metas = self.eh.search(
            query, pages=scan_pages, categories=categories,
            min_pages=min_pages, min_rating=min_rating,
            posted_after=window.after, posted_before=window.before,
            stop_before=window.after if time_mode in ("24h", "7d", "custom") else None,
            filter_fn=self._filter_meta,
            stats=stats,
        )
        out = []
        for meta in metas:
            existing = self.db.get_gallery(meta.gid)
            state = "SCANNED" if meta.torrents else "MANUAL"
            self.db.upsert_gallery({
                "gid": meta.gid, "token": meta.token, "title": meta.title,
                "title_jpn": meta.title_jpn, "category": meta.category,
                "uploader": meta.uploader, "posted_at": meta.posted_at,
                "page_count": meta.page_count, "size_bytes": meta.size_bytes,
                "rating": meta.rating, "tags": meta.tags, "raw": meta.raw,
                "state": state,
            })
            preserve = bool(existing) and existing["state"] in (
                "READY", "QUEUED", "DOWNLOADING", "DOWNLOADED", "IMPORTED"
            )
            if not preserve:
                self.db.set_gallery_state(meta.gid, state)
            if not meta.torrents:
                self.db.add_manual(meta.gid, "NO_TORRENT", {
                    "title": meta.title, "url": meta.url,
                    "pages": meta.page_count, "size_bytes": meta.size_bytes,
                }, reactivate=True)
            out.append({
                "gid": meta.gid, "category": meta.category,
                "pages": meta.page_count,
                "size_mb": round(meta.size_bytes / 1024 / 1024, 1),
                "rating": meta.rating,
                "torrents": len(meta.torrents),
                "state": "TORRENT" if meta.torrents else "MANUAL",
                "title": meta.title, "title_jpn": meta.title_jpn,
                "url": meta.url, "tags": meta.tags,
                "uploader": meta.uploader, "posted": meta.posted_at,
                "thumb": str((meta.raw or {}).get("thumb") or ""),
                "watched": self.mytags.evaluate(meta).watched,
            })
        cursor = max(
            stats.get("max_posted", 0),
            max((m.posted_at for m in metas), default=0),
        )
        if cursor:
            self.db.set_setting(state_key, str(cursor))
            self.db.set_setting("last_scan_at", str(cursor))
        return {"rows": out, "stats": stats}

    # --------------------------------------------------------------- collect
    def collect(self, gid: int) -> dict[str, Any]:
        row = self.db.get_gallery(gid)
        if not row:
            raise ValueError(f"gallery {gid} not in DB")
        raw = {}
        if row["raw_json"]:
            try:
                raw = json.loads(row["raw_json"])
            except (TypeError, ValueError):
                raw = {}
        meta = GalleryMeta.from_gdata(raw) if isinstance(raw, dict) and raw else None
        if meta is None:
            data = self.eh.gdata([(gid, row["token"])])
            if not data:
                raise ValueError(f"metadata not found: {gid}")
            meta = GalleryMeta.from_gdata(data[0])
        if not meta.torrents:
            self.db.add_manual(gid, "NO_TORRENT", {"url": meta.url})
            return {"gid": gid, "state": "MANUAL", "reason": "NO_TORRENT"}
        candidates, chosen = self.eh.collect_torrents(meta)
        for c in candidates:
            self.db.upsert_torrent({
                "infohash": c.infohash, "gid": gid, "name": c.name,
                "fsize": c.fsize, "tsize": c.tsize, "added_at": c.added,
                "file_count": c.meta.file_count if c.meta else None,
                "files": c.meta.files if c.meta else None,
                "torrent_path": c.path, "valid": c.valid,
                "probe_state": "UNKNOWN", "chosen": c.chosen,
            })
        if chosen:
            self.db.set_gallery_state(gid, "READY")
            self.db.resolve_manual(gid)
            return {
                "gid": gid, "state": "READY", "infohash": chosen.infohash,
                "fsize": chosen.fsize, "name": chosen.name,
            }
        self.db.set_gallery_state(gid, "MANUAL")
        self.db.add_manual(gid, "TORRENT_STALE", {"url": meta.url})
        return {"gid": gid, "state": "MANUAL", "reason": "TORRENT_STALE"}

    # --------------------------------------------------------------- enqueue
    def enqueue(self, gid: int) -> int:
        chosen = next(
            (t for t in self.db.list_torrents(gid)
             if t["chosen"] and t["valid"] and t["torrent_path"]),
            None,
        )
        if not chosen:
            self.collect(gid)
            chosen = next(
                (t for t in self.db.list_torrents(gid)
                 if t["chosen"] and t["valid"] and t["torrent_path"]),
                None,
            )
        if not chosen:
            raise ValueError("该画廊没有可用种子，已加入无种待办")
        return self.manager.enqueue(gid, chosen["infohash"], chosen["torrent_path"])

    def send_to_thunder(self, gid: int) -> dict[str, Any]:
        from ..download.thunder import ThunderError
        from ..models import parse_torrent

        if not self.thunder or not self.thunder.available:
            raise ThunderError("未配置 Thunder.exe（设置 → 迅雷）")
        row = self.db.get_gallery(gid)
        if not row:
            raise ThunderError(f"画廊 {gid} 不在数据库")
        raw = {}
        if row["raw_json"]:
            try:
                raw = json.loads(row["raw_json"])
            except (TypeError, ValueError):
                raw = {}
        meta = GalleryMeta.from_gdata(raw) if isinstance(raw, dict) and raw else None
        if meta is not None and not meta.torrents:
            self.db.add_manual(gid, "NO_TORRENT", {
                "title": row["title"], "url": meta.url,
                "pages": row["page_count"], "size_bytes": row["size_bytes"],
            }, reactivate=True)
            raise ThunderError("该画廊没有种子，已加入无种待办")
        chosen = next(
            (t for t in self.db.list_torrents(gid)
             if t["chosen"] and t["valid"] and t["torrent_path"]),
            None,
        )
        if not chosen:
            self.collect(gid)
            chosen = next(
                (t for t in self.db.list_torrents(gid)
                 if t["chosen"] and t["valid"] and t["torrent_path"]),
                None,
            )
        if not chosen:
            self.db.add_manual(gid, "TORRENT_STALE", {
                "title": row["title"], "url": meta.url if meta else "",
            })
            raise ThunderError("该画廊种子已失效，已加入无种待办")
        try:
            meta = parse_torrent(Path(chosen["torrent_path"]).read_bytes(), chosen["infohash"])
        except Exception as exc:  # noqa: BLE001
            raise ThunderError(f"种子文件不可读/解析失败：{exc}") from exc
        pid = self.thunder.send_magnet(meta.magnet)
        self.db.audit("THUNDER", gid=gid, infohash=chosen["infohash"],
                      detail=f"pid={pid}")
        return {"gid": gid, "infohash": chosen["infohash"],
                "name": meta.name, "pid": pid}

    def send_batch_to_thunder(self, gids: list[int],
                              delay_s: float = 0.35) -> dict[str, Any]:
        import time as _time
        from ..download.thunder import ThunderError

        ok = skip = fail = 0
        errors: list[str] = []
        sent: list[int] = []
        for gid in gids:
            try:
                self.send_to_thunder(gid)
                ok += 1
                sent.append(gid)
                _time.sleep(delay_s)
            except ThunderError as exc:
                if "没有种子" in str(exc) or "失效" in str(exc):
                    skip += 1
                else:
                    fail += 1
                errors.append(f"{gid}: {exc}")
            except Exception as exc:  # noqa: BLE001
                fail += 1
                errors.append(f"{gid}: {exc}")
        return {"ok": ok, "skip": skip, "fail": fail,
                "sent": sent, "errors": errors[:20]}

    def save_torrents(self, gids: list[int], target_dir: str | Path | None = None) -> dict[str, Any]:
        """Collect and copy every valid .torrent for the given galleries."""
        from ..organizer.naming import safe_name

        target = Path(target_dir) if target_dir else self.cfg.path("download.torrent_save_dir")
        target.mkdir(parents=True, exist_ok=True)
        ok = skip = fail = 0
        errors: list[str] = []
        for gid in gids:
            row = self.db.get_gallery(gid)
            if not row:
                fail += 1
                errors.append(f"{gid}: not in DB")
                continue
            torrents = self.db.list_torrents(gid)
            if not any(t["valid"] for t in torrents):
                try:
                    self.collect(gid)
                except Exception as exc:  # noqa: BLE001
                    fail += 1
                    errors.append(f"{gid}: {exc}")
                    continue
                torrents = self.db.list_torrents(gid)
            valid = [t for t in torrents if t["valid"] and t["torrent_path"]]
            if not valid:
                fail += 1
                errors.append(f"{gid}: no valid torrent")
                continue
            title = safe_name(str(row["title"] or ""), 80)
            for t in valid:
                src = Path(t["torrent_path"])
                if not src.exists():
                    fail += 1
                    errors.append(f"{gid}: missing {src.name}")
                    continue
                name = f"{gid}_{title}_{str(t['infohash'])[:8]}.torrent"
                dst = target / name
                if dst.exists():
                    skip += 1
                    continue
                try:
                    shutil.copy2(src, dst)
                    ok += 1
                except OSError as exc:
                    fail += 1
                    errors.append(f"{gid}: copy {src.name}: {exc}")
        return {"ok": ok, "skip": skip, "fail": fail,
                "dir": str(target), "errors": errors[:20]}

    def clear_jobs(self, all_jobs: bool = False) -> int:
        states = None if all_jobs else ("COMPLETED", "DEAD", "STALLED", "FAILED")
        return self.db.clear_jobs(states)

    def sync(self) -> list[dict[str, Any]]:
        return self.manager.sync()

    # ------------------------------------------------------------------ views
    def jobs(self) -> list[dict[str, Any]]:
        rows = []
        for j in self.db.list_jobs():
            g = self.db.get_gallery(j["gid"])
            rows.append({
                "id": j["id"], "gid": j["gid"],
                "title": str(g["title"] or "")[:80] if g else "",
                "state": j["state"], "progress": float(j["progress"] or 0),
                "speed": int(j["speed"] or 0),
                "error": j["error"] or "",
            })
        return rows

    def manual(self) -> list[dict[str, Any]]:
        rows = []
        for m in self.db.list_manual("TODO"):
            g = self.db.get_gallery(m["gid"])
            try:
                tags = json.loads(g["tags_json"]) if g and g["tags_json"] else []
                raw = json.loads(g["raw_json"]) if g and g["raw_json"] else {}
            except Exception:
                tags, raw = [], {}
            if not isinstance(tags, list):
                tags = []
            if not isinstance(raw, dict):
                raw = {}
            rows.append({
                "gid": m["gid"], "reason": m["reason"],
                "title": str(g["title"] or "")[:100] if g else "",
                "title_jpn": str(g["title_jpn"] or "") if g else "",
                "category": str(g["category"] or "Misc") if g else "Misc",
                "uploader": str(g["uploader"] or "") if g else "",
                "posted": int(g["posted_at"] or 0) if g else 0,
                "pages": g["page_count"] if g else "",
                "size_mb": round((g["size_bytes"] or 0) / 1024 / 1024, 1) if g else "",
                "rating": g["rating"] if g else "",
                "tags": tags,
                "thumb": str((raw or {}).get("thumb") or ""),
                "torrents": 0,
                "watched": self.mytags.evaluate(
                    GalleryMeta.from_gdata({
                        "gid": m["gid"], "token": (g["token"] if g else ""),
                        "tags": tags,
                    })
                ).watched if g else False,
                "url": (f"https://e-hentai.org/g/{m['gid']}/{g['token']}/"
                        if g else ""),
            })
        return rows

    def archiver_url(self, gid: int) -> str:
        row = self.db.get_gallery(gid)
        if not row:
            raise ValueError(f"gallery {gid} not in DB")
        return ArchiverBackend().request(gid, row["token"] or "").url

    def open_archiver(self, gid: int) -> str:
        row = self.db.get_gallery(gid)
        if not row:
            raise ValueError(f"gallery {gid} not in DB")
        backend = ArchiverBackend()
        req = backend.request(gid, row["token"] or "")
        backend.open(req)
        return req.url

    def _load_auth_if_present(self) -> None:
        if self.auth.cookie_file.is_file():
            self.auth.load()

    def archiver_preview(self, gids: list[int], max_size_mb: float) -> dict[str, Any]:
        self._load_auth_if_present()
        client = ArchiverClient(self.http)
        items = []
        total_gp = 0
        for gid in gids:
            row = self.db.get_gallery(gid)
            if not row or not row["token"]:
                items.append({"gid": gid, "status": "ERROR", "error": "missing token"})
                continue
            try:
                page = client.fetch(gid, row["token"])
            except Exception as exc:  # noqa: BLE001
                items.append({"gid": gid, "status": "ERROR", "error": str(exc)})
                continue
            opt = next((o for o in page.options if o.kind == "org"), None)
            if opt is None:
                items.append({"gid": gid, "status": "ERROR", "error": "no original archive"})
                continue
            if opt.size_bytes is None:
                items.append({
                    "gid": gid, "title": page.title, "status": "SKIP",
                    "cost_gp": opt.cost_gp or 0, "error": "unknown size",
                })
                continue
            if opt.cost_gp is None:
                items.append({
                    "gid": gid, "title": page.title, "status": "SKIP",
                    "size_bytes": opt.size_bytes, "size": opt.size_text,
                    "error": "unknown GP cost",
                })
                continue
            if opt.size_bytes > max_size_mb * 1024 * 1024:
                items.append({
                    "gid": gid, "title": page.title, "status": "SKIP",
                    "size_bytes": opt.size_bytes, "size": opt.size_text,
                    "cost_gp": opt.cost_gp or 0, "error": "over size limit",
                })
                continue
            total_gp += int(opt.cost_gp or 0)
            items.append({
                "gid": gid, "title": page.title, "status": "READY",
                "size_bytes": opt.size_bytes, "size": opt.size_text,
                "cost_gp": opt.cost_gp or 0, "gp": page.gp,
                "unlocked": page.unlocked,
            })
        return {"items": items, "total_gp": total_gp}

    def archiver_batch(
        self, gids: list[int], max_size_mb: float,
    ) -> list[dict[str, Any]]:
        self._load_auth_if_present()
        client = ArchiverClient(self.http)
        target = self.cfg.path("archive_processing.input_dir")
        out = []
        for gid in gids:
            row = self.db.get_gallery(gid)
            if not row or not row["token"]:
                out.append({"gid": gid, "status": "ERROR", "error": "missing token"})
                continue
            try:
                page = client.fetch(gid, row["token"])
                opt = next((o for o in page.options if o.kind == "org"), None)
                if opt is None:
                    raise ValueError("no original archive")
                if opt.size_bytes is None:
                    out.append({"gid": gid, "title": page.title, "status": "SKIP",
                                "error": "unknown size"})
                    continue
                if opt.cost_gp is None:
                    out.append({"gid": gid, "title": page.title, "status": "SKIP",
                                "error": "unknown GP cost"})
                    continue
                if opt.size_bytes > max_size_mb * 1024 * 1024:
                    out.append({"gid": gid, "title": page.title, "status": "SKIP"})
                    continue
                result = client.download(page, "org", target, confirmed=True)
                out.append({
                    "gid": gid, "title": page.title, "status": result.status,
                    "path": str(result.path) if result.path else "",
                    "cost_gp": result.cost_gp or 0, "error": result.error,
                })
                if result.status == "DOWNLOADED":
                    self.db.remove_manual(gid)
            except Exception as exc:  # noqa: BLE001
                out.append({"gid": gid, "title": "", "status": "ERROR", "error": str(exc)})
        return out

    def archiver_retry(self, gid: int) -> dict[str, Any]:
        """Reset an unlocked archive session, then retry; may consume GP again."""
        row = self.db.get_gallery(gid)
        if not row or not row["token"]:
            raise ValueError(f"gallery {gid} missing token")
        self._load_auth_if_present()
        client = ArchiverClient(self.http)
        target = self.cfg.path("archive_processing.input_dir")
        page = client.fetch(gid, row["token"])
        if page.unlocked:
            client.reset_sessions(page)
            page = client.fetch(gid, row["token"])
        opt = next((o for o in page.options if o.kind == "org"), None)
        if opt is None:
            raise ValueError("no original archive")
        result = client.download(page, "org", target, confirmed=True)
        if result.status == "DOWNLOADED":
            self.db.remove_manual(gid)
        return {
            "status": result.status,
            "path": str(result.path) if result.path else "",
            "cost_gp": result.cost_gp or 0,
            "error": result.error,
        }

    def download_no_torrent(
        self, gid: int, range_spec: str | None = None,
        dest: str | Path | None = None,
    ) -> dict[str, Any]:
        row = self.db.get_gallery(gid)
        if not row:
            raise ValueError(f"gallery {gid} not in DB")
        token = row["token"] or ""
        if not token:
            raise ValueError("gallery token missing")
        self._load_auth_if_present()
        target_dir = Path(dest) if dest else self.cfg.path("archive_processing.input_dir")
        target_dir.mkdir(parents=True, exist_ok=True)
        title = safe_name(str(row["title"] or f"gid-{gid}"))
        out_zip = target_dir / f"{title}.zip"
        if out_zip.exists():
            raise FileExistsError(out_zip)
        with tempfile.TemporaryDirectory(prefix="ehp-gdl-cookie-") as tmp:
            cookie_file = cookies_to_netscape(self.http.cookies, Path(tmp) / "cookies.txt")
            backend = GalleryDL(
                exe=self.cfg.get("download.gallery_dl") or None,
                timeout=float(self.cfg.get("download.gallery_dl_timeout_s", 3600)),
            )
            result = backend.download_zip(
                f"https://e-hentai.org/g/{gid}/{token}/",
                out_zip,
                cookies_file=cookie_file,
                proxy=self.cfg.get("network.proxy") or None,
                range_spec=range_spec,
                level=configured_zip_level(self.cfg),
            )
        if result.status != "PACKED":
            raise RuntimeError(result.error or result.status)
        return {"path": str(out_zip), "files": result.files}

    def mark_downloaded(self, gid: int) -> None:
        self.db.set_gallery_state(gid, "DOWNLOADED")
        self.db.resolve_manual(gid, "DOWNLOADED")

    def remove_manual(self, gid: int) -> int:
        return self.db.remove_manual(gid)

    def skip_manual(self, gid: int) -> None:
        self.db.resolve_manual(gid, "SKIPPED")

    def clear_manual(self, include_all: bool = False) -> int:
        return self.db.clear_manual(include_all)

    def ready_galleries(self) -> list[int]:
        return [r["gid"] for r in self.db.list_galleries("READY", limit=500)]

    def export_manual(self, path: str) -> int:
        import csv
        rows = self.manual()
        if not rows:
            return 0
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)
        return len(rows)

    def auth_status(self) -> str:
        try:
            if self.auth.cookie_file.is_file():
                self.auth.load()
            return self.auth.validate()
        except Exception as exc:  # noqa: BLE001
            return f"未登录/不可用：{exc}"

    def auth_hint(self) -> str:
        return "Cookie 已导入" if self.auth.cookie_file.is_file() else "未登录"

    def login_cookie(self, path: str) -> str:
        self.http.load_cookies(path)
        label = self.auth.validate()
        self.auth.save()
        return label

    def import_cookies(self, cookies: list[dict]) -> str:
        for cookie in cookies:
            self.http.set_cookie(
                str(cookie["name"]), str(cookie.get("value", "")),
                str(cookie.get("domain") or ".e-hentai.org"),
            )
        self.http.set_cookie("nw", "1")
        label = self.auth.validate()
        self.auth.save()
        return label

    def login_password(self, username: str, password: str) -> str:
        self.auth.login(username, password)
        return self.auth.validate()

    def set_filters(self, data: dict[str, Any]) -> None:
        self.filters = FilterSet.from_config(data)
        self.filters_cfg = copy.deepcopy(data)
        self.cfg.raw["filters"] = data
        self.filters_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.filters_file.with_name(self.filters_file.name + ".tmp")
        try:
            tmp.write_text(
                yaml.safe_dump({"filters": data}, allow_unicode=True, sort_keys=False),
                encoding="utf-8",
            )
            tmp.replace(self.filters_file)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise

    def preview_filters(self, data: dict[str, Any], limit: int = 5000) -> dict[str, Any]:
        fs = FilterSet.from_config(data)
        total = 0
        allowed = 0
        samples = []
        for row in self.db.list_galleries(limit=limit):
            total += 1
            try:
                tags = json.loads(row["tags_json"]) if row["tags_json"] else []
            except Exception:
                tags = []
            meta = GalleryMeta.from_gdata({
                "gid": row["gid"], "token": row["token"],
                "title": row["title"], "title_jpn": row["title_jpn"],
                "category": row["category"], "uploader": row["uploader"],
                "posted": row["posted_at"], "filecount": row["page_count"],
                "filesize": row["size_bytes"], "rating": row["rating"],
                "tags": tags,
            })
            d = fs.evaluate(meta)
            mt = self.mytags.evaluate(meta)
            if d.allowed and mt.allowed:
                allowed += 1
                if len(samples) < 20:
                    samples.append({
                        "gid": row["gid"], "title": row["title"],
                        "rule": d.rule_id if d.rule_id != "default" else mt.reason,
                        "tags": tags,
                    })
        return {"allowed": allowed, "total": total, "samples": samples}

    def tag_display(self, tag: str) -> tuple[str, str, str]:
        if not self.tags_db:
            return tag, self.mytags.color(tag) or "#607d8b", tag
        info = self.tags_db.lookup(tag)
        color = self.mytags.color(tag) or TagDatabase.color(info.namespace)
        tooltip = f"{info.namespace}:{info.tag.partition(':')[2]}"
        if info.intro:
            tooltip += f"\n{info.intro}"
        return info.name, color, tooltip

