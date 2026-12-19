# -*- coding: utf-8 -*-
"""No-torrent download backends.

A) Archiver: build/open the official archiver page.  Actual download/GP
interaction is intentionally not automated yet.

B) Gallery-DL: optional external backend for page-image collection.  It is
used only when explicitly requested; no automatic bulk downloads.
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
import urllib.parse
import webbrowser
from dataclasses import dataclass
from pathlib import Path

from ..http import HttpClient
from ..organizer.pack import pack_directory


class NoTorrentError(RuntimeError):
    pass


@dataclass
class ArchiverRequest:
    gid: int
    token: str
    url: str


class ArchiverBackend:
    """Official e-hentai archiver page; user confirms GP/download manually."""

    BASE = "https://e-hentai.org/archiver.php?gid={gid}"

    def request(self, gid: int, token: str = "") -> ArchiverRequest:
        url = self.BASE.format(gid=gid)
        if token:
            url += "&token=" + urllib.parse.quote(token, safe="")
        return ArchiverRequest(gid=gid, token=token, url=url)

    def open(self, request: ArchiverRequest) -> None:
        webbrowser.open(request.url)


@dataclass
class GalleryDLResult:
    status: str
    output: Path | None = None
    files: int = 0
    error: str = ""


class GalleryDL:
    """Thin wrapper around the gallery-dl repository/CLI.

    Chosen over small one-off EHentaiDownloader scripts because gallery-dl is
    actively maintained, supports cookie/proxy/range/retry options and
    partial downloads.
    """

    def __init__(
        self,
        exe: str | Path | None = None,
        python: str | Path | None = None,
        timeout: float = 3600,
    ):
        self.exe = str(exe) if exe else ""
        self.python = str(python or sys.executable)
        self.timeout = timeout

    def command(self, url: str, dest: Path, cookie_file: Path | None = None,
                proxy: str | None = None, range_spec: str | None = None) -> list[str]:
        if self.exe:
            cmd = [self.exe]
        else:
            cmd = [self.python, "-m", "gallery_dl"]
        cmd += ["-D", str(dest), "--no-mtime", "--retries", "3"]
        if cookie_file:
            cmd += ["--cookies", str(cookie_file)]
        if proxy:
            cmd += ["--proxy", proxy]
        if range_spec:
            cmd += ["--range", range_spec]
        cmd.append(url)
        return cmd

    def download(
        self,
        url: str,
        dest: str | Path,
        cookie_file: str | Path | None = None,
        proxy: str | None = None,
        range_spec: str | None = None,
    ) -> GalleryDLResult:
        dest = Path(dest)
        dest.mkdir(parents=True, exist_ok=True)
        cmd = self.command(
            url, dest,
            Path(cookie_file) if cookie_file else None,
            proxy, range_spec,
        )
        try:
            proc = subprocess.run(
                cmd, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=self.timeout,
            )
        except FileNotFoundError as exc:
            return GalleryDLResult("ERROR", error=f"gallery-dl not found: {exc}")
        except subprocess.TimeoutExpired:
            return GalleryDLResult("ERROR", error="gallery-dl timed out")
        if proc.returncode != 0:
            return GalleryDLResult(
                "ERROR",
                error=f"gallery-dl failed ({proc.returncode}): "
                      f"{(proc.stderr or proc.stdout)[-1200:]}",
            )
        files = sum(1 for p in dest.rglob("*") if p.is_file())
        return GalleryDLResult("DOWNLOADED", files=files)

    def download_zip(
        self,
        url: str,
        out_zip: str | Path,
        cookies_file: str | Path | None = None,
        proxy: str | None = None,
        range_spec: str | None = None,
        level: int | None = None,
    ) -> GalleryDLResult:
        out_zip = Path(out_zip)
        with tempfile.TemporaryDirectory(prefix="ehp-gdl-") as tmp:
            work = Path(tmp)
            result = self.download(url, work, cookies_file, proxy, range_spec)
            if result.status != "DOWNLOADED":
                return result
            files = [p for p in work.rglob("*") if p.is_file()]
            if not files:
                return GalleryDLResult("ERROR", error="gallery-dl downloaded no files")
            try:
                info = pack_directory(work, out_zip, level=level)
            except Exception as exc:  # noqa: BLE001
                return GalleryDLResult("ERROR", error=str(exc))
        return GalleryDLResult("PACKED", output=out_zip, files=int(info["files"]))


def cookies_to_netscape(cookies, path: str | Path) -> Path:
    """Convert HttpClient cookie jar to Netscape cookies.txt for gallery-dl."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["# Netscape HTTP Cookie File"]
    for c in cookies:
        domain = c.domain or ""
        if not domain:
            continue
        include_sub = "TRUE" if domain.startswith(".") else "FALSE"
        secure = "TRUE" if c.secure else "FALSE"
        expires = int(c.expires or 0)
        lines.append(
            "\t".join([domain, include_sub, c.path or "/", secure,
                       str(expires), c.name, c.value or ""])
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def default_cookie_file(http: HttpClient, work: str | Path) -> Path | None:
    cookies = list(http.cookies)
    if not cookies:
        return None
    return cookies_to_netscape(cookies, Path(work) / "gallery-dl-cookies.txt")
