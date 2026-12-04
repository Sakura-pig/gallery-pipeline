# -*- coding: utf-8 -*-
"""E-Hentai search, gdata and torrent collection."""
from __future__ import annotations

import html as html_mod
import re
import time
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from ..config import Config
from ..http import HttpClient, ParseError, TorrentStaleError
from ..models import (
    GalleryMeta,
    TorrentMeta,
    candidate_score,
    parse_torrent,
    torrent_url,
)

PAIR_RE = re.compile(r"/g/(\d+)/([0-9a-f]{10})/")
NEXT_RE = re.compile(r'nexturl="([^"]*)"')


@dataclass
class SearchPage:
    pairs: list[tuple[int, str]]
    nexturl: str | None
    html: str
    status: int


@dataclass
class CollectedTorrent:
    infohash: str
    name: str
    fsize: int
    tsize: int
    added: int
    score: float
    valid: bool
    chosen: bool
    path: str | None = None
    meta: TorrentMeta | None = None
    error: str | None = None


class EhClient:
    def __init__(self, http: HttpClient, cfg: Config):
        self.http = http
        self.cfg = cfg
        self.search_interval = float(cfg.get("network.search_interval_s", 3.2))
        self.api_batch = int(cfg.get("network.api_batch_size", 25))
        self.api_pause_every = int(cfg.get("network.api_pause_every", 4))
        self.api_pause_s = float(cfg.get("network.api_pause_s", 5.5))
        self.http.rate.set_interval("e-hentai.org", self.search_interval)
        self.http.rate.set_interval("api.e-hentai.org", 0.0)

    # ----------------------------------------------------------------- search
    def search_url(self, query: str) -> str:
        return "https://e-hentai.org/?f_search=" + urllib.parse.quote(query)

    def fetch_search_page(self, url: str) -> SearchPage:
        resp = self.http.get(url)
        return SearchPage(
            pairs=self.parse_pairs(resp.text),
            nexturl=self.parse_next(resp.text),
            html=resp.text,
            status=resp.status,
        )

    @staticmethod
    def parse_pairs(text: str) -> list[tuple[int, str]]:
        out: list[tuple[int, str]] = []
        for m in PAIR_RE.finditer(text):
            p = (int(m.group(1)), m.group(2))
            if p not in out:
                out.append(p)
        return out

    @staticmethod
    def parse_next(text: str) -> str | None:
        m = NEXT_RE.search(text)
        if not m:
            return None
        return html_mod.unescape(m.group(1))

    def gdata(self, pairs: list[tuple[int, str]]) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        batches = [pairs[i : i + self.api_batch] for i in range(0, len(pairs), self.api_batch)]
        for idx, batch in enumerate(batches):
            if not batch:
                continue
            payload = {
                "method": "gdata",
                "gidlist": [[gid, token] for gid, token in batch],
                "namespace": 1,
            }
            resp = self.http.post_json("https://api.e-hentai.org/api.php", payload)
            data = resp.json()
            if not isinstance(data, dict) or "gmetadata" not in data:
                raise ParseError(f"gdata: unexpected response: {str(data)[:200]}")
            results.extend(data["gmetadata"])
            if idx + 1 < len(batches) and (idx + 1) % self.api_pause_every == 0:
                time.sleep(self.api_pause_s)
        return results

    def search(
        self,
        query: str,
        pages: int = 1,
        categories: set[str] | None = None,
        min_pages: int = 1,
        min_rating: float = 0.0,
        exclude_tags: set[str] | None = None,
        posted_after: int | None = None,
        posted_before: int | None = None,
        filter_fn: Callable[[GalleryMeta], bool] | None = None,
        stats: dict[str, int] | None = None,
        progress: Callable[[str], None] | None = None,
        stop_before: int | None = None,
    ) -> list[GalleryMeta]:
        url = self.search_url(query)
        seen: set[int] = set()
        out: list[GalleryMeta] = []
        stats = stats if stats is not None else {}
        for key in ("seen", "category", "pages", "rating", "time", "tag", "passed", "max_posted", "pages_fetched"):
            stats.setdefault(key, 0)
        for page_no in range(1, pages + 1):
            sp = self.fetch_search_page(url)
            stats["pages_fetched"] += 1
            if progress:
                progress(f"search page {page_no}: {len(sp.pairs)} galleries")
            fresh = [p for p in sp.pairs if p[0] not in seen]
            seen.update(p[0] for p in fresh)
            metas = self.gdata(fresh) if fresh else []
            page_posts: list[int] = []
            for g in metas:
                if not isinstance(g, dict) or g.get("error") or not g.get("gid"):
                    continue
                meta = GalleryMeta.from_gdata(g)
                page_posts.append(meta.posted_at)
                stats["seen"] += 1
                stats["max_posted"] = max(stats.get("max_posted", 0), meta.posted_at)
                if categories and meta.category not in categories:
                    stats["category"] += 1
                    continue
                if meta.page_count < min_pages:
                    stats["pages"] += 1
                    continue
                if meta.rating < min_rating:
                    stats["rating"] += 1
                    continue
                if exclude_tags and any(t in meta.tags for t in exclude_tags):
                    stats["tag"] += 1
                    continue
                if posted_after is not None and meta.posted_at < posted_after:
                    stats["time"] += 1
                    continue
                if posted_before is not None and meta.posted_at > posted_before:
                    stats["time"] += 1
                    continue
                if filter_fn is not None and not filter_fn(meta):
                    stats["tag"] += 1
                    continue
                stats["passed"] += 1
                out.append(meta)
            if stop_before is not None and page_posts:
                if max(page_posts) < stop_before:
                    break
            if not sp.nexturl:
                break
            url = sp.nexturl
        return out

    # ---------------------------------------------------------------- torrent
    def fetch_torrent(self, gid: int, infohash: str) -> tuple[TorrentMeta, Path]:
        url = torrent_url(gid, infohash)
        resp = self.http.get(url)
        ctype = resp.headers.get("Content-Type", "")
        # EHTracker sometimes omits Content-Type; magic bytes are the reliable check.
        valid = resp.content[:1] == b"d" and (
            not ctype or "bittorrent" in ctype.lower()
        )
        if not valid:
            snippet = resp.content[:160].decode("utf-8", "replace")
            raise TorrentStaleError(f"not a torrent ({ctype}): {snippet}")
        meta = parse_torrent(resp.content, infohash)
        out_dir = self.cfg.path("app.torrent_dir") / str(gid)
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / f"{infohash}.torrent"
        path.write_bytes(resp.content)
        return meta, path

    def collect_torrents(
        self,
        gallery: GalleryMeta,
        max_candidates: int = 3,
        progress: Callable[[str], None] | None = None,
    ) -> tuple[list[CollectedTorrent], CollectedTorrent | None]:
        now = int(time.time())
        candidates = [
            CollectedTorrent(
                infohash=str(t.get("hash") or ""),
                name=str(t.get("name") or ""),
                fsize=int(t.get("fsize") or 0),
                tsize=int(t.get("tsize") or 0),
                added=int(t.get("added") or 0),
                score=candidate_score(
                    int(t.get("fsize") or 0), int(t.get("added") or 0),
                    gallery.size_bytes, now, str(t.get("name") or ""),
                ),
                valid=False,
                chosen=False,
            )
            for t in gallery.torrents
            if isinstance(t, dict) and t.get("hash")
        ]
        candidates.sort(key=lambda c: c.score, reverse=True)
        chosen: CollectedTorrent | None = None
        for cand in candidates[:max_candidates]:
            try:
                meta, path = self.fetch_torrent(gallery.gid, cand.infohash)
                cand.valid = True
                cand.meta = meta
                cand.path = str(path)
                if chosen is None:
                    cand.chosen = True
                    chosen = cand
                if progress:
                    progress(f"torrent ok: {cand.infohash[:10]} ({meta.total_bytes} bytes)")
            except TorrentStaleError as exc:
                cand.error = str(exc)
                if progress:
                    progress(f"torrent stale: {cand.infohash[:10]}: {exc}")
            except Exception as exc:  # noqa: BLE001
                cand.error = f"{type(exc).__name__}: {exc}"
                if progress:
                    progress(f"torrent error: {cand.infohash[:10]}: {exc}")
        return candidates, chosen
