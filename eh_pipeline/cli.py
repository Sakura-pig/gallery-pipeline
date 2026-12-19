# -*- coding: utf-8 -*-
"""Command line interface for the E-Hentai pipeline."""
from __future__ import annotations

import argparse
import csv
import getpass
import json
import logging
import sys
import tempfile
from pathlib import Path

from .config import Config
from .db import Database
from .download.manager import DownloadManager, build_qb
from .eh.auth import EhAuth
from .eh.client import EhClient
from .http import AuthError, EhError, HttpClient, HttpError
from .models import GalleryMeta
from .organizer.pack import configured_zip_level

log = logging.getLogger("ehp")


def _positive_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be >= 1")
    return number


def setup_logging(cfg: Config) -> None:
    level = getattr(logging, str(cfg.get("logging.level", "INFO")).upper(), logging.INFO)
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stdout)]
    log_file = cfg.get("logging.file")
    if log_file:
        handlers.append(logging.FileHandler(cfg.path("logging.file"), encoding="utf-8"))
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=handlers,
        force=True,
    )


class Context:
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
        self.eh = EhClient(self.http, cfg)
        self.auth = EhAuth(self.http, cfg)

    def close(self) -> None:
        self.db.close()


def _gallery_meta(ctx: Context, gid: int) -> GalleryMeta:
    row = ctx.db.get_gallery(gid)
    if row is None:
        raise EhError(f"gallery {gid} not in DB; run scan first")
    try:
        raw = json.loads(row["raw_json"]) if row["raw_json"] else {}
    except (TypeError, ValueError):
        raw = {}
    if isinstance(raw, dict) and raw:
        return GalleryMeta.from_gdata(raw)
    data = ctx.eh.gdata([(gid, row["token"])])
    if not data:
        raise EhError(f"gallery {gid} metadata not found")
    return GalleryMeta.from_gdata(data[0])


def _upsert_gallery(ctx: Context, meta: GalleryMeta, state: str) -> None:
    ctx.db.upsert_gallery(
        {
            "gid": meta.gid,
            "token": meta.token,
            "title": meta.title,
            "title_jpn": meta.title_jpn,
            "category": meta.category,
            "uploader": meta.uploader,
            "posted_at": meta.posted_at,
            "page_count": meta.page_count,
            "size_bytes": meta.size_bytes,
            "rating": meta.rating,
            "tags": meta.tags,
            "raw": meta.raw,
            "state": state,
        }
    )


def _export_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("", encoding="utf-8-sig")
        return
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


# --------------------------------------------------------------------- commands
def cmd_init(ctx: Context, args: argparse.Namespace) -> int:
    print(f"data:  {ctx.cfg.path('app.data_dir')}")
    print(f"db:    {ctx.cfg.db_path}")
    print(f"work:  {ctx.cfg.path('app.work_dir')}")
    print(f"inbox: {ctx.cfg.path('app.inbox_dir')}")
    print(f"library: {ctx.cfg.path('app.library_dir')}")
    return 0


def cmd_auth(ctx: Context, args: argparse.Namespace) -> int:
    if ctx.auth.cookie_file.exists():
        ctx.auth.load()
    if args.action == "cookie":
        n = ctx.http.load_cookies(args.file)
        ctx.http.set_cookie("nw", "1")
        print(f"loaded {n} cookies")
    elif args.action == "login":
        user = args.user or input("username: ").strip()
        pwd = args.password or getpass.getpass("password: ")
        ctx.auth.login(user, pwd)
        print("login ok")
    elif args.action == "text":
        from .cookie_import import parse_cookie_text, summarize
        if args.file:
            text = Path(args.file).read_text(encoding="utf-8-sig")
        else:
            print("粘贴 Cookie 文本后按 Ctrl+Z 回车：")
            text = sys.stdin.read()
        cookies = parse_cookie_text(text)
        if not cookies:
            print("no cookies recognized", file=sys.stderr)
            return 2
        for c in cookies:
            ctx.http.set_cookie(
                str(c["name"]), str(c["value"]),
                str(c.get("domain") or ".e-hentai.org"),
            )
        ctx.http.set_cookie("nw", "1")
        print("recognized " + summarize(cookies))
    label = ctx.auth.validate()
    print(f"session ok: {label}")
    ctx.auth.save()
    print(f"cookies saved: {ctx.auth.cookie_file}")
    return 0


def cmd_scan(ctx: Context, args: argparse.Namespace) -> int:
    from .filters import FilterSet, TimeWindow, scan_state_key

    if args.categories:
        cats = {c.strip() for c in args.categories.split(",") if c.strip()}
    else:
        cats = set(ctx.cfg.get("search.categories") or [])
    min_pages = max(args.min_pages, int(ctx.cfg.get("search.min_pages", 1)))
    min_rating = max(args.min_rating, float(ctx.cfg.get("search.min_rating", 0)))
    filters_file = ctx.cfg.path("app.data_dir") / "filters.yaml"
    if filters_file.exists():
        import yaml
        raw = yaml.safe_load(filters_file.read_text(encoding="utf-8")) or {}
        ctx.cfg.raw["filters"] = raw.get("filters", raw)
    filters = FilterSet.from_config(ctx.cfg.get("filters"))
    from .mytags import MyTags
    mytags = MyTags(ctx.db, int(ctx.cfg.get("mytags.threshold", 0)))
    state_key = scan_state_key(args.query, cats, ctx.cfg.get("filters"))
    last_scan = ctx.db.get_setting(state_key)
    window = TimeWindow.from_config(
        ctx.cfg.get("filters.time"),
        int(last_scan) if last_scan else None,
    )
    stats: dict[str, int] = {}
    run = ctx.db.start_scan(args.query, args.pages)
    found = 0
    wanted: list[GalleryMeta] = []
    try:
        def progress(msg: str) -> None:
            print(f"[scan] {msg}")

        metas = ctx.eh.search(
            args.query,
            pages=args.pages,
            categories=cats,
            min_pages=min_pages,
            min_rating=min_rating,
            posted_after=window.after,
            posted_before=window.before,
            filter_fn=lambda m: filters.evaluate(m).allowed and mytags.evaluate(m).allowed,
            stats=stats,
            progress=progress,
        )
        found = len(metas)
        for meta in metas:
            has_torrent = bool(meta.torrents)
            state = "SCANNED" if has_torrent else "MANUAL"
            existing = ctx.db.get_gallery(meta.gid)
            _upsert_gallery(ctx, meta, state)
            preserve = bool(existing) and existing["state"] in (
                "READY", "QUEUED", "DOWNLOADING", "DOWNLOADED", "IMPORTED"
            )
            if not preserve:
                ctx.db.set_gallery_state(meta.gid, state)
            if not has_torrent:
                ctx.db.add_manual(
                    meta.gid, "NO_TORRENT",
                    {
                        "title": meta.title, "title_jpn": meta.title_jpn,
                        "url": meta.url, "pages": meta.page_count,
                        "size_bytes": meta.size_bytes, "rating": meta.rating,
                    },
                )
            wanted.append(meta)
    except Exception:
        ctx.db.finish_scan(run, found, len(wanted), "ERROR")
        raise
    ctx.db.finish_scan(run, found, len(wanted), "OK")
    cursor = max(
        stats.get("max_posted", 0),
        max((m.posted_at for m in wanted), default=0),
    )
    if cursor:
        ctx.db.set_setting(state_key, str(cursor))
        ctx.db.set_setting("last_scan_at", str(cursor))
    torrent_n = sum(1 for m in wanted if m.torrents)
    manual_n = len(wanted) - torrent_n
    print(
        f"[scan] seen={stats.get('seen', 0)} passed={stats.get('passed', 0)} "
        f"torrent={torrent_n} manual={manual_n} "
        f"rejected(category={stats.get('category', 0)},pages={stats.get('pages', 0)},"
        f"rating={stats.get('rating', 0)},time={stats.get('time', 0)},tag={stats.get('tag', 0)})"
    )
    if args.export_dir:
        out = Path(args.export_dir)
        base = {
            "gid": None, "category": None, "pages": None, "size_mb": None,
            "rating": None, "posted": None, "torrent_count": None,
            "title": None, "title_jpn": None, "url": None, "state": None,
        }
        rows = []
        for m in wanted:
            row = dict(base)
            row.update(
                gid=m.gid, category=m.category, pages=m.page_count,
                size_mb=round(m.size_bytes / 1024 / 1024, 1), rating=m.rating,
                posted=m.posted_at, torrent_count=len(m.torrents),
                title=m.title, title_jpn=m.title_jpn, url=m.url,
                state="TORRENT" if m.torrents else "MANUAL",
            )
            rows.append(row)
        _export_csv(out / "scan_all.csv", rows)
        _export_csv(out / "scan_manual.csv", [r for r in rows if r["state"] == "MANUAL"])
        print(f"[scan] exported: {out}")
    return 0


def cmd_collect(ctx: Context, args: argparse.Namespace) -> int:
    if args.gid:
        gids = [args.gid]
    else:
        gids = [row["gid"] for row in ctx.db.list_galleries("SCANNED", limit=args.limit)]
    if not gids:
        print("nothing to collect (run scan first, or pass --gid)")
        return 0
    for gid in gids:
        meta = _gallery_meta(ctx, gid)
        if not meta.torrents:
            ctx.db.add_manual(gid, "NO_TORRENT", {"url": meta.url})
            print(f"{gid}: no torrent -> manual")
            continue
        candidates, chosen = ctx.eh.collect_torrents(meta, progress=lambda m: print(f"  [{gid}] {m}"))
        for c in candidates:
            ctx.db.upsert_torrent(
                {
                    "infohash": c.infohash, "gid": gid, "name": c.name,
                    "fsize": c.fsize, "tsize": c.tsize, "added_at": c.added,
                    "file_count": c.meta.file_count if c.meta else None,
                    "files": c.meta.files if c.meta else None,
                    "torrent_path": c.path, "valid": c.valid,
                    "probe_state": "UNKNOWN", "chosen": c.chosen,
                }
            )
        if chosen:
            ctx.db.set_gallery_state(gid, "READY")
            ctx.db.resolve_manual(gid)
            print(f"{gid}: chosen {chosen.infohash[:10]} ({chosen.fsize} bytes)")
        else:
            ctx.db.set_gallery_state(gid, "MANUAL")
            ctx.db.add_manual(gid, "TORRENT_STALE", {"url": meta.url})
            print(f"{gid}: all candidates stale -> manual")
    return 0


def cmd_download(ctx: Context, args: argparse.Namespace) -> int:
    qb = build_qb(ctx.cfg)
    mgr = DownloadManager(ctx.cfg, ctx.db, qb)
    if args.gid:
        gids = [args.gid]
    else:
        gids = [row["gid"] for row in ctx.db.list_galleries("READY", limit=args.limit)]
    if not gids:
        print("nothing ready (run collect first, or pass --gid)")
        return 0
    qb_ok = False
    if not args.dry_run:
        if qb is None:
            print("qBittorrent not configured; use --dry-run or set download.qb.url")
            return 2
        try:
            qb.app_version()
            qb_ok = True
        except Exception as exc:  # noqa: BLE001
            print(f"qBittorrent unreachable: {exc}")
            print("start qBittorrent / enable WebUI, or use --dry-run")
            return 2
    ok = 0
    failed = 0
    for gid in gids:
        torrents = ctx.db.list_torrents(gid)
        chosen = next((t for t in torrents if t["chosen"] and t["valid"]), None)
        if not chosen:
            print(f"{gid}: no valid chosen torrent")
            failed += 1
            continue
        if args.dry_run:
            job_id = mgr.plan(gid, chosen["infohash"], chosen["torrent_path"])
            print(f"{gid}: planned job {job_id} -> {chosen['torrent_path']}")
            ok += 1
        else:
            try:
                job_id = mgr.enqueue(gid, chosen["infohash"], chosen["torrent_path"])
                print(f"{gid}: queued job {job_id}")
                ok += 1
            except Exception as exc:  # noqa: BLE001
                print(f"{gid}: enqueue failed: {exc}")
                failed += 1
    return 0 if ok else 1


def cmd_sync(ctx: Context, args: argparse.Namespace) -> int:
    qb = build_qb(ctx.cfg)
    if qb is None:
        print("qBittorrent not configured")
        return 2
    mgr = DownloadManager(ctx.cfg, ctx.db, qb)
    results = mgr.sync()
    for r in results:
        print(r)
    return 0


def cmd_organize(ctx: Context, args: argparse.Namespace) -> int:
    from .organizer.pipeline import Organizer

    path = args.path
    if not path:
        jobs = [j for j in ctx.db.list_jobs() if j["gid"] == args.gid and j["state"] == "COMPLETED"]
        if not jobs:
            print(f"no COMPLETED job for gid {args.gid}; pass --path")
            return 2
        path = jobs[0]["content_path"]
        if not path:
            print("completed job has no content_path")
            return 2
    org = Organizer(ctx.cfg, ctx.db)
    if args.library:
        ctx.cfg.raw.setdefault("app", {})["library_dir"] = args.library
    result = org.organize(args.gid, path, dry_run=args.dry_run)
    print(f"name:   {result.name}")
    print(f"pages:  {result.pages}")
    print(f"zip:    {result.zip_path}")
    if result.ingest:
        print(f"ingest: {result.ingest.state} -> {result.ingest.path}")
    else:
        print("dry-run: not copied to library")
    return 0


def cmd_archive(ctx: Context, args: argparse.Namespace) -> int:
    from .organizer.archive_pipeline import (
        extract_approved, pack_extracted, rename_approved, scan_archives,
    )

    root = Path(args.input) if args.input else ctx.cfg.path("archive_processing.input_dir")
    if not root.is_dir():
        print(f"input is not a directory: {root}", file=sys.stderr)
        return 2
    index = None
    index_dir = args.index or ctx.cfg.get("archive_processing.index_dir")
    if index_dir:
        from .organizer.archive_index import ArchiveIndex
        index_path = Path(index_dir)
        if not index_path.is_absolute() and not args.index:
            index_path = ctx.cfg.path("archive_processing.index_dir")
        if index_path.exists():
            try:
                index = ArchiveIndex.from_efu_dir(index_path)
            except Exception as exc:  # noqa: BLE001
                print(f"index read failed: {exc}; continuing without index", file=sys.stderr)
        else:
            print(f"index dir not found: {index_path}; continuing without index", file=sys.stderr)
    try:
        result = scan_archives(root, recursive=not getattr(args, "no_recursive", False), index=index)
    except OSError as exc:
        print(f"scan failed: {exc}", file=sys.stderr)
        return 2

    if args.archive_action in {"scan", "status"}:
        print(f"input: {root}")
        print(f"total={len(result.items)} auto={result.auto} review={result.review} "
              f"unparsed={result.unparsed} ignored={result.ignored} errors={len(result.errors)}")
        for err in result.errors[:10]:
            print(f"  {err}")
        return 0

    status = args.status
    rows = [item.row() for item in result.items
            if status == "ALL" or item.status == status]
    if not rows:
        print(f"no rows with status {status}", file=sys.stderr)
        return 2
    for row in rows:
        row["approved"] = "1"

    if args.archive_action == "rename":
        try:
            out = rename_approved(rows, root, dry_run=args.dry_run, limit=args.limit)
        except (ValueError, OSError) as exc:
            print(f"rename validation failed: {exc}", file=sys.stderr)
            return 2
        for r in out:
            print(f"{r.status}: {r.source.name} -> {r.target.name}" + (f" ({r.error})" if r.error else ""))
        return 0 if all(r.status in {"RENAMED", "WOULD_RENAME", "SKIPPED"} for r in out) else 1

    if args.archive_action == "extract":
        seven = ctx.cfg.get("archive.seven_zip")
        if not seven or not Path(seven).is_file():
            print("archive.seven_zip is not configured or missing", file=sys.stderr)
            return 2
        from .organizer.extract import SevenZip
        work = Path(args.work) if args.work else ctx.cfg.path("archive_processing.work_dir")
        try:
            out = extract_approved(rows, root, work, SevenZip(seven), limit=args.limit)
        except (ValueError, OSError) as exc:
            print(f"extract validation failed: {exc}", file=sys.stderr)
            return 2
        for r in out:
            print(f"{r.status}: {r.source} -> {r.destination}" + (f" ({r.error})" if r.error else ""))
        if args.pack:
            output_dir = Path(args.output) if args.output else ctx.cfg.path("archive_processing.output_dir")
            packed = pack_extracted(
                rows, output_dir,
                compression=str(ctx.cfg.get("pack.zip_compression", "deflate")),
                level=configured_zip_level(ctx.cfg),
            )
            for r in packed:
                print(f"{r.status}: {r.source} -> {r.output}" + (f" ({r.error})" if r.error else ""))
            if not all(r.status == "PACKED" for r in packed):
                return 1
        return 0 if all(r.status == "EXTRACTED" for r in out) else 1
    return 2


def cmd_workspace(ctx: Context, args: argparse.Namespace) -> int:
    from .workspace import apply_to_config, migrate

    new = Path(args.root).expanduser().resolve()
    old = str(ctx.cfg.get("app.workspace_dir") or "").strip()
    if args.migrate and old and Path(old).resolve() != new:
        result = migrate(old, new)
        print(f"migrated={result.moved} skipped={result.skipped}")
        for err in result.errors[:10]:
            print(f"  {err}", file=sys.stderr)
    paths = apply_to_config(ctx.cfg, new)
    ctx.cfg.save()
    print(f"workspace: {paths.root}")
    print(f"download:  {paths.input_dir}")
    print(f"pending:   {paths.work_dir}")
    print(f"archive:   {paths.output_dir}")
    print(f"torrents:  {paths.torrent_dir}")
    return 0


def cmd_nontorrent(ctx: Context, args: argparse.Namespace) -> int:
    from .download.no_torrent import (
        ArchiverBackend, GalleryDL, cookies_to_netscape,
    )
    from .organizer.naming import safe_name

    row = ctx.db.get_gallery(args.gid)
    if not row:
        print(f"gallery {args.gid} not in DB", file=sys.stderr)
        return 2
    token = row["token"] or ""
    if args.method == "archiver":
        req = ArchiverBackend().request(args.gid, token)
        print(req.url)
        if args.open:
            ArchiverBackend().open(req)
        else:
            print("未实际下载；请用浏览器打开该页，确认 GP/归档类型后再操作。")
        return 0

    if not token:
        print("gallery token missing; refresh gallery metadata first", file=sys.stderr)
        return 2
    ctx.auth.load()
    dest = Path(args.dest) if args.dest else ctx.cfg.path("archive_processing.input_dir")
    dest.mkdir(parents=True, exist_ok=True)
    title = safe_name(str(row["title"] or f"gid-{args.gid}"))
    out_zip = dest / f"{title}.zip"
    if out_zip.exists():
        print(f"output already exists: {out_zip}", file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory(prefix="ehp-gdl-cookie-") as tmp:
        cookie_file = cookies_to_netscape(ctx.http.cookies, Path(tmp) / "cookies.txt")
        backend = GalleryDL(
            exe=ctx.cfg.get("download.gallery_dl") or None,
            timeout=float(ctx.cfg.get("download.gallery_dl_timeout_s", 3600)),
        )
        result = backend.download_zip(
            f"https://e-hentai.org/g/{args.gid}/{token}/",
            out_zip,
            cookies_file=cookie_file,
            proxy=ctx.cfg.get("network.proxy") or None,
            range_spec=args.range,
            level=configured_zip_level(ctx.cfg),
        )
    if result.status != "PACKED":
        print(f"gallery-dl failed: {result.error}", file=sys.stderr)
        return 1
    print(f"downloaded: {result.output} ({result.files} files)")
    return 0


def cmd_filter(ctx: Context, args: argparse.Namespace) -> int:
    import json
    from .mytags import MyTags

    filters_cfg = ctx.cfg.get("filters") or {}
    excluded = {
        str(x).strip().casefold()
        for x in (filters_cfg.get("exclude_uploaders") or [])
        if isinstance(x, str) and str(x).strip()
    }
    mytags = MyTags(ctx.db, int(ctx.cfg.get("mytags.threshold", 0)))
    if args.gid:
        row = ctx.db.get_gallery(args.gid)
        if not row:
            print(f"gallery {args.gid} not in DB")
            return 2
        meta = _gallery_meta(ctx, args.gid)
    else:
        tags = [t.strip() for t in args.tags.split(",") if t.strip()]
        meta = GalleryMeta.from_gdata({"gid": 0, "token": "", "tags": tags})
    mt = mytags.evaluate(meta)
    uploader = str(meta.uploader or "").strip().casefold()
    excluded_hit = bool(uploader and uploader in excluded)
    allowed = mt.allowed and not excluded_hit
    print(json.dumps(
        {
            "gid": meta.gid,
            "allowed": allowed,
            "rule": "excluded_uploader" if excluded_hit else mt.reason,
            "mytags_score": mt.score,
            "watched": mt.watched,
            "tags": meta.tags,
        },
        ensure_ascii=False, indent=2,
    ))
    return 0


def cmd_sites(ctx: Context, args: argparse.Namespace) -> int:
    from .sites import load_sites

    specs = load_sites(ctx.cfg)
    print(f"{'key':<10} {'enabled':<8} {'backend':<12} {'auth':<8} {'rps':<5} name")
    for s in specs.values():
        print(
            f"{s.key:<10} {str(s.enabled):<8} {s.backend:<12} {s.auth:<8} "
            f"{s.rate_limit_rps:<5} {s.name}"
        )
    return 0


def cmd_tags(ctx: Context, args: argparse.Namespace) -> int:
    from .tags import TagDatabase, update_from_github

    dest = ctx.cfg.path("tags.db_file")
    if args.action == "update":
        print(f"downloading {dest} ...")
        update_from_github(dest, proxy=ctx.cfg.get("network.proxy"))
        print("updated")
    db = TagDatabase.load(dest)
    total = sum(len(v) for v in db.tags.values())
    print(f"namespaces: {len(db.namespaces)}  tags: {total}")
    for ns in sorted(db.tags):
        print(f"  {ns:<12} {len(db.tags[ns])}")
    return 0


def cmd_status(ctx: Context, args: argparse.Namespace) -> int:
    jobs = ctx.db.list_jobs()
    print(f"{'id':>4} {'gid':>8} {'state':<12} {'progress':>8} {'speed':>10}  error")
    for j in jobs:
        print(
            f"{j['id']:>4} {j['gid']:>8} {j['state']:<12} "
            f"{float(j['progress'] or 0):>7.1%} {int(j['speed'] or 0):>10}  {j['error'] or ''}"
        )
    manual = ctx.db.list_manual("TODO")
    print(f"\nmanual TODO: {len(manual)}")
    for m in manual[:20]:
        g = ctx.db.get_gallery(m["gid"])
        title = (g["title"] if g else "")[:60]
        print(f"  {m['gid']} {m['reason']:<14} {title}")
    return 0


def cmd_export(ctx: Context, args: argparse.Namespace) -> int:
    state = args.state
    if state == "manual":
        rows = []
        for m in ctx.db.list_manual(args.manual_state):
            g = ctx.db.get_gallery(m["gid"])
            rows.append(
                {
                    "gid": m["gid"], "reason": m["reason"], "state": m["state"],
                    "title": g["title"] if g else "",
                    "url": f"https://e-hentai.org/g/{m['gid']}/{g['token']}/" if g else "",
                    "pages": g["page_count"] if g else "",
                    "size_mb": round((g["size_bytes"] or 0) / 1024 / 1024, 1) if g else "",
                    "rating": g["rating"] if g else "",
                }
            )
        _export_csv(Path(args.out), rows)
    else:
        print(f"unsupported export state: {state}")
        return 2
    print(f"exported: {args.out}")
    return 0


# ------------------------------------------------------------------------ main
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="ehp", description="E-Hentai pipeline")
    p.add_argument("--config", default=None, help="config.yaml path")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="create dirs and DB")

    auth = sub.add_parser("auth", help="cookie import / password login / session check")
    auth.add_argument("action", choices=["cookie", "login", "check", "text"])
    auth.add_argument("--file", default=None, help="cookie file (JSON or Netscape)")
    auth.add_argument("--user", default=None)
    auth.add_argument("--password", default=None)

    scan = sub.add_parser("scan", help="search galleries and build the two lists")
    scan.add_argument("--query", default=None)
    scan.add_argument("--pages", type=int, default=1)
    scan.add_argument("--categories", default=None, help="comma separated")
    scan.add_argument("--min-pages", type=int, default=1)
    scan.add_argument("--min-rating", type=float, default=0.0)
    scan.add_argument("--export-dir", default=None)

    col = sub.add_parser("collect", help="collect and validate torrents")
    col.add_argument("--gid", type=int, default=None)
    col.add_argument("--limit", type=int, default=50)

    dl = sub.add_parser("download", help="enqueue chosen torrents to qBittorrent")
    dl.add_argument("--gid", type=int, default=None)
    dl.add_argument("--limit", type=int, default=20)
    dl.add_argument("--dry-run", action="store_true")

    sub.add_parser("sync", help="poll qBittorrent and update jobs")
    sub.add_parser("status", help="show jobs and manual TODO")
    sub.add_parser("gui", help="launch the PySide6 desktop UI")

    nt = sub.add_parser("nontorrent", help="no-torrent gallery: official archiver or gallery-dl")
    nt.add_argument("--gid", type=int, required=True)
    nt.add_argument("--method", choices=["archiver", "gp"], default="archiver")
    nt.add_argument("--dest", default=None, help="output/inbox directory")
    nt.add_argument("--range", default=None, help="gallery-dl page range, e.g. 1-50")
    nt.add_argument("--open", action="store_true", help="open archiver page in browser")

    ws = sub.add_parser("workspace", help="set the 下载/待处理/归档/种子 workspace")
    ws.add_argument("--root", required=True)
    ws.add_argument("--migrate", action="store_true", help="move old workspace contents first")

    org = sub.add_parser("organize", help="extract/name/pack/ingest a downloaded book")
    org.add_argument("--gid", type=int, required=True)
    org.add_argument("--path", default=None, help="downloaded zip/folder; default: latest completed job")
    org.add_argument("--dry-run", action="store_true", help="pack to work dir but do not copy to library")
    org.add_argument("--library", default=None, help="override library dir (testing)")

    exp = sub.add_parser("export", help="export lists to CSV")
    exp.add_argument("--state", choices=["manual"], required=True)
    exp.add_argument("--manual-state", default="TODO")
    exp.add_argument("--out", required=True)

    tags = sub.add_parser("tags", help="tag translation database")
    tags.add_argument("action", choices=["update", "check"])

    flt = sub.add_parser("filter", help="test tag rules against a gallery or tag list")
    flt.add_argument("--gid", type=int, default=None)
    flt.add_argument("--tags", default="", help="comma separated, e.g. language:chinese,f:furry")

    sub.add_parser("sites", help="list multi-site intake adapters and enabled state")

    archive = sub.add_parser("archive", help="scan/rename/extract archive package names")
    asub = archive.add_subparsers(dest="archive_action", required=True)
    ascan = asub.add_parser("scan", help="scan .zip/.7z names")
    ascan.add_argument("--input", default=None)
    ascan.add_argument("--index", default=None, help="directory containing Everything .efu listings")
    ascan.add_argument("--no-recursive", action="store_true")
    aext = asub.add_parser("extract", help="extract selected scan results")
    aext.add_argument("--input", default=None)
    aext.add_argument("--index", default=None)
    aext.add_argument("--status", choices=["AUTO", "REVIEW", "ALL"], default="REVIEW")
    aext.add_argument("--work", default=None)
    aext.add_argument("--pack", action="store_true", help="pack extracted images to output ZIPs")
    aext.add_argument("--output", default=None)
    aext.add_argument("--limit", type=_positive_int, default=None)
    aren = asub.add_parser("rename", help="rename selected scan results in place")
    aren.add_argument("--input", default=None)
    aren.add_argument("--index", default=None)
    aren.add_argument("--status", choices=["AUTO", "REVIEW", "ALL"], default="REVIEW")
    aren.add_argument("--dry-run", action="store_true")
    aren.add_argument("--limit", type=_positive_int, default=None)
    ast = asub.add_parser("status", help="show scan counts")
    ast.add_argument("--input", default=None)
    ast.add_argument("--index", default=None)
    ast.add_argument("--no-recursive", action="store_true")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    cfg = Config.load(args.config)
    cfg.ensure_dirs()
    setup_logging(cfg)
    if args.command == "gui":
        from .gui.app import run as run_gui
        return run_gui(args.config)
    ctx = Context(cfg)
    try:
        if args.command == "init":
            return cmd_init(ctx, args)
        if args.command == "auth":
            if args.action == "cookie" and not args.file:
                print("--file required for cookie import", file=sys.stderr)
                return 2
            return cmd_auth(ctx, args)
        if args.command == "scan":
            if args.query is None:
                args.query = str(cfg.get("search.default_query", "language:chinese"))
            return cmd_scan(ctx, args)
        if args.command == "collect":
            return cmd_collect(ctx, args)
        if args.command == "download":
            return cmd_download(ctx, args)
        if args.command == "sync":
            return cmd_sync(ctx, args)
        if args.command == "nontorrent":
            return cmd_nontorrent(ctx, args)
        if args.command == "workspace":
            return cmd_workspace(ctx, args)
        if args.command == "organize":
            return cmd_organize(ctx, args)
        if args.command == "status":
            return cmd_status(ctx, args)
        if args.command == "export":
            return cmd_export(ctx, args)
        if args.command == "tags":
            return cmd_tags(ctx, args)
        if args.command == "filter":
            return cmd_filter(ctx, args)
        if args.command == "sites":
            return cmd_sites(ctx, args)
        if args.command == "archive":
            return cmd_archive(ctx, args)
        return 2
    except (AuthError, HttpError, EhError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        ctx.close()


if __name__ == "__main__":
    raise SystemExit(main())
