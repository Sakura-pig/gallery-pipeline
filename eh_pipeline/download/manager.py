# -*- coding: utf-8 -*-
"""Download orchestration: qBittorrent queue, polling and dead-torrent handling."""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from ..config import Config
from ..db import Database
from ..http import EhError
from .qbittorrent import QbClient, QbError

ACTIVE_STATES = {"QUEUED", "DOWNLOADING", "STALLED"}
QB_DOWNLOADING = {"downloading", "stalledDL", "queuedDL", "checkingDL", "allocating",
                  "metaDL", "forcedDL", "pausedDL"}
QB_ACTIVE = {"downloading", "queuedDL", "checkingDL", "allocating", "metaDL", "forcedDL"}
QB_COMPLETED = {"uploading", "stalledUP", "queuedUP", "pausedUP", "forcedUP", "checkingUP"}
QB_ERROR = {"error", "missingFiles"}


def build_qb(cfg: Config) -> QbClient | None:
    qb = cfg.get("download.qb", {}) or {}
    url = str(qb.get("url") or "").strip()
    if not url:
        return None
    return QbClient(
        url,
        str(qb.get("username") or ""),
        str(qb.get("password") or ""),
    )


class DownloadManager:
    def __init__(self, cfg: Config, db: Database, qb: QbClient | None = None):
        self.cfg = cfg
        self.db = db
        self.qb = qb
        self.save_path = str(cfg.get("download.qb.save_path") or cfg.path("app.work_dir"))
        self.stall_timeout = int(cfg.get("download.qb.stall_timeout_s", 600))
        self.share_ratio = float(cfg.get("download.qb.share_ratio", 0.2))
        self.seed_minutes = int(cfg.get("download.qb.seed_minutes", 60))

    # ------------------------------------------------------------------ plan
    def plan(self, gid: int, infohash: str, torrent_path: str | Path,
             backend: str = "qb") -> int:
        job_id = self.db.create_job(gid, infohash, backend, self.save_path, "PLANNED")
        plan_dir = self.cfg.path("app.data_dir") / "plans"
        plan_dir.mkdir(parents=True, exist_ok=True)
        (plan_dir / f"{gid}.json").write_text(
            json.dumps(
                {
                    "gid": gid,
                    "infohash": infohash,
                    "torrent_path": str(torrent_path),
                    "save_path": self.save_path,
                    "backend": backend,
                    "created_at": int(time.time()),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        self.db.audit("PLAN", gid=gid, infohash=infohash, detail=str(torrent_path))
        return job_id

    # --------------------------------------------------------------- enqueue
    def enqueue(self, gid: int, infohash: str, torrent_path: str | Path) -> int:
        job_id = self.db.create_job(gid, infohash, "QB", self.save_path, "QUEUED")
        self.db.update_job(job_id, infohash=infohash, backend="QB",
                           save_path=self.save_path, error=None)
        if not self.qb:
            self.db.update_job(job_id, state="FAILED", error="qBittorrent not configured")
            raise QbError("qBittorrent not configured (download.qb.url)")
        try:
            self.qb.login()
            self.qb.add_torrent(
                torrent_path,
                self.save_path,
                category=str(self.cfg.get("download.qb.category", "eh")),
                tags="eh-pipeline",
                paused=False,
            )
        except QbError as exc:
            self.db.update_job(job_id, state="FAILED", error=str(exc))
            raise
        except Exception as exc:  # noqa: BLE001
            self.db.update_job(job_id, state="FAILED",
                               error=f"{type(exc).__name__}: {exc}")
            raise
        self.db.update_job(job_id, state="QUEUED", error=None)
        self.db.set_gallery_state(gid, "QUEUED")
        self.db.audit("ENQUEUE", gid=gid, infohash=infohash, detail=self.save_path)
        return job_id

    # ------------------------------------------------------------------ sync
    def sync(self) -> list[dict[str, Any]]:
        jobs = [
            dict(j) for j in self.db.list_jobs()
            if j["state"] in ACTIVE_STATES
        ]
        if not jobs:
            return []
        if not self.qb:
            return [{"error": "qBittorrent not configured"}]
        try:
            self.qb.login()
            hashes = [j["infohash"] for j in jobs if j["infohash"]]
            info = {t["hash"].lower(): t for t in self.qb.torrents_info(hashes)}
        except (QbError, EhError) as exc:
            return [{"error": str(exc)}]
        except Exception as exc:  # noqa: BLE001
            return [{"error": f"{type(exc).__name__}: {exc}"}]

        results: list[dict[str, Any]] = []
        now = int(time.time())
        for job in jobs:
            h = (job["infohash"] or "").lower()
            t = info.get(h)
            if not t:
                # qB may not know it yet; leave QUEUED for a while.
                results.append({"job": job["id"], "state": job["state"], "missing": True})
                continue
            progress = float(t.get("progress") or 0)
            state = str(t.get("state") or "")
            peers = int(t.get("num_leechs") or 0) + int(t.get("num_seeds") or 0)
            fields: dict[str, Any] = {
                "progress": round(progress, 4),
                "downloaded": int(t.get("downloaded") or 0),
                "total": int(t.get("size") or 0),
                "speed": int(t.get("dlspeed") or 0),
                "content_path": t.get("content_path") or "",
                "last_peers": peers,
            }
            if progress > float(job["progress"] or 0) or peers > 0:
                fields["last_progress_at"] = now
            if progress >= 0.999:
                fields["state"] = "COMPLETED"
                self.db.set_gallery_state(job["gid"], "DOWNLOADED")
                self.db.audit("DOWNLOADED", gid=job["gid"], infohash=h,
                              detail=str(t.get("content_path") or ""))
                try:
                    self.qb.set_share_limits([h], self.share_ratio, self.seed_minutes)
                except Exception:
                    # Share-limit API differs across qB versions; never block completion.
                    pass
            elif state in QB_ERROR:
                fields["state"] = "FAILED"
                fields["error"] = f"qB state: {state}"
                self.db.set_gallery_state(job["gid"], "MANUAL")
                self.db.add_manual(job["gid"], "TORRENT_DEAD", {"qB_state": state, "infohash": h})
            else:
                last = int(job["last_progress_at"] or job["created_at"] or now)
                elapsed = now - last
                if state in QB_ACTIVE or progress > 0:
                    fields["state"] = "DOWNLOADING"
                elif peers == 0 and elapsed >= self.stall_timeout * 2:
                    fields["state"] = "DEAD"
                    self.db.set_gallery_state(job["gid"], "MANUAL")
                    self.db.add_manual(
                        job["gid"], "TORRENT_DEAD",
                        {"infohash": h, "progress": progress, "stalled_s": elapsed},
                    )
                    self.db.audit("DEAD", gid=job["gid"], infohash=h,
                                  detail=f"no progress for {elapsed}s")
                    try:
                        self.qb.pause([h])
                    except Exception:
                        pass
                elif peers == 0 and elapsed >= self.stall_timeout:
                    fields["state"] = "STALLED"
                else:
                    fields["state"] = "DOWNLOADING"
            self.db.update_job(job["id"], **fields)
            results.append({"job": job["id"], "gid": job["gid"], "state": fields["state"],
                            "progress": progress, "speed": fields["speed"]})
        return results
