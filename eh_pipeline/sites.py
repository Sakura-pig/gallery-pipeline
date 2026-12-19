# -*- coding: utf-8 -*-
"""Site adapter registry for multi-source gallery intake.

This module only describes *how* each site can be reached and which backend
should download it.  It performs no network I/O.  Adapters are disabled by
default; users opt in per site via ``config.yaml`` ``sites:`` overrides.

Backends:
- ``gallery-dl`` : reuse the existing GalleryDL wrapper (nhentai, hitomi).
- ``jmcomic``    : external JMComic-Crawler-Python library (18comic).
- ``html``       : custom HTML scraper to be implemented (wnacg).
- ``metadata``   : search/metadata bridge only; download delegated (chaika).
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any


@dataclass(frozen=True)
class SiteSpec:
    key: str
    name: str
    base_url: str
    kind: str                 # gallery | metadata
    gallery_url: str          # template with {id}
    search_url: str           # template with {query} / {page}
    auth: str                 # none | cookie | api_key | login
    backend: str              # gallery-dl | jmcomic | html | metadata
    rate_limit_rps: float = 1.0
    enabled: bool = False
    options: dict = field(default_factory=dict)
    notes: str = ""

    def url_for(self, gallery_id: int | str) -> str:
        return self.gallery_url.format(id=gallery_id)

    def search_for(self, query: str, page: int = 1) -> str:
        return self.search_url.format(query=query, page=page)


SITES: dict[str, SiteSpec] = {
    "nhentai": SiteSpec(
        key="nhentai", name="nhentai", base_url="https://nhentai.net",
        kind="gallery",
        gallery_url="https://nhentai.net/g/{id}/",
        search_url="https://nhentai.net/api/galleries/search?query={query}&page={page}",
        auth="cookie", backend="gallery-dl", rate_limit_rps=2.0,
        options={"api_key": "", "cf_clearance": ""},
        notes="Cloudflare cf_clearance cookie for HTML; API v2 optional key; "
              "gallery-dl extractor 'nhentai' supports api-key.",
    ),
    "18comic": SiteSpec(
        key="18comic", name="禁漫天堂 (18comic)", base_url="https://18comic.vip",
        kind="gallery",
        gallery_url="https://18comic.vip/album/{id}/",
        search_url="https://18comic.vip/search/photos?search_query={query}&page={page}",
        auth="login", backend="jmcomic", rate_limit_rps=1.0,
        options={"client_impl": "api", "domain": ""},
        notes="No gallery-dl extractor; use jmcomic lib (APP api impl). "
              "Images are slice-scrambled and need de-obfuscation; API domains rotate.",
    ),
    "chaika": SiteSpec(
        key="chaika", name="Chaika (panda)", base_url="https://panda.chaika.moe",
        kind="metadata",
        gallery_url="https://panda.chaika.moe/gallery/{id}/",
        search_url="https://panda.chaika.moe/search/?title={query}&page={page}",
        auth="none", backend="metadata", rate_limit_rps=1.0,
        options={"type": "archive"},
        notes="Metadata/archive index, not an image host. Maps to E-Hentai/ExHentai "
              "galleries or archive packs; delegate download to those adapters.",
    ),
    "hitomi": SiteSpec(
        key="hitomi", name="Hitomi", base_url="https://hitomi.la",
        kind="gallery",
        gallery_url="https://hitomi.la/galleries/{id}.html",
        search_url="https://hitomi.la/search.html?{query}",
        auth="none", backend="gallery-dl", rate_limit_rps=1.0,
        options={"format": "webp", "language": "chinese"},
        notes="No public API: binary nozomi indexes + galleries/{id}.js + gg.js "
              "image URL algorithm. gallery-dl extractor 'hitomi' (webp/avif).",
    ),
    "wnacg": SiteSpec(
        key="wnacg", name="绅士漫画 (wnacg)", base_url="https://www.wnacg.com",
        kind="gallery",
        gallery_url="https://www.wnacg.com/photos-index-aid-{id}.html",
        search_url="https://www.wnacg.com/albums-index-page-{page}-cate-0.html?keyword={query}",
        auth="none", backend="html", rate_limit_rps=1.0,
        options={"category": "0"},
        notes="HTML listing .gallary_item; aid from /photos-index-aid-(\\d+).html; "
              "zip packs via /download-index-aid-{id}.html a.down_btn. No login for search.",
    ),
}


def load_sites(cfg: Any) -> dict[str, SiteSpec]:
    """Merge ``cfg.get('sites')`` overrides onto the built-in registry."""
    overrides = cfg.get("sites") or {}
    out: dict[str, SiteSpec] = {}
    for key, spec in SITES.items():
        ov = overrides.get(key) or {}
        if not isinstance(ov, dict):
            ov = {}
        opts = dict(spec.options)
        opts.update(ov.get("options") or {})
        out[key] = replace(
            spec,
            enabled=bool(ov.get("enabled", spec.enabled)),
            base_url=str(ov.get("base_url") or spec.base_url),
            rate_limit_rps=float(ov.get("rate_limit_rps", spec.rate_limit_rps)),
            options=opts,
        )
    return out


def enabled_sites(cfg: Any) -> list[SiteSpec]:
    return [s for s in load_sites(cfg).values() if s.enabled]


def gallery_dl_sites(cfg: Any) -> list[SiteSpec]:
    """Enabled sites whose download can reuse the gallery-dl wrapper."""
    return [s for s in enabled_sites(cfg) if s.backend == "gallery-dl"]
