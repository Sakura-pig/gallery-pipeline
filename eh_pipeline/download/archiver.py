# -*- coding: utf-8 -*-
"""Official E-Hentai Archiver client.

The page has two kinds of downloads (original / resample).  Original archive
downloads can cost GP and unlock a one-time session; repeated attempts may be
rejected.  ``reset_sessions`` performs the page's "cancel" action so a user
can explicitly retry at the cost of another GP deduction.
"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from pathlib import Path

from ..http import HttpClient, HttpError


class ArchiverError(RuntimeError):
    pass


@dataclass
class ArchiverOption:
    kind: str
    label: str
    cost_gp: int | None
    size_bytes: int | None
    size_text: str
    button_value: str


@dataclass
class ArchiverPage:
    gid: int
    token: str
    url: str
    title: str = ""
    gp: int | None = None
    credits: int | None = None
    options: list[ArchiverOption] = field(default_factory=list)
    unlocked: bool = False


@dataclass
class ArchiverResult:
    status: str
    path: Path | None = None
    title: str = ""
    cost_gp: int | None = None
    error: str = ""


def _num(text: str) -> int | None:
    m = re.search(r"[\d,]+", text or "")
    return int(m.group(0).replace(",", "")) if m else None


def _size(text: str) -> int | None:
    m = re.search(r"([\d.]+)\s*(KiB|MiB|GiB|KB|MB|GB)", text or "", re.I)
    if not m:
        return None
    value = float(m.group(1))
    unit = m.group(2).lower()
    factor = {
        "kib": 1024, "mib": 1024 ** 2, "gib": 1024 ** 3,
        "kb": 1000, "mb": 1000 ** 2, "gb": 1000 ** 3,
    }[unit]
    return int(value * factor)


def parse_archiver_page(text: str, gid: int, token: str, url: str) -> ArchiverPage:
    page = ArchiverPage(gid=gid, token=token, url=url)
    m = re.search(r"<h1[^>]*>(.*?)</h1>", text, re.S | re.I)
    if m:
        page.title = html.unescape(re.sub(r"<[^>]+>", "", m.group(1))).strip()
    m = re.search(r"([\d,]+)\s*GP", text)
    if m:
        page.gp = _num(m.group(1))
    m = re.search(r"([\d,]+)\s*Credits", text, re.I)
    if m:
        page.credits = _num(m.group(1))
    page.unlocked = "invalidate_sessions" in text and (
        "You unlocked" in text or "已解锁" in text
    )
    # Each download form has a hidden dltype followed by a button and size.
    for fm in re.finditer(r"<form[^>]*>(.*?)</form>", text, re.S | re.I):
        block = fm.group(1)
        dm = re.search(r'name=["\']dltype["\'][^>]*value=["\']([^"\']+)', block, re.I)
        if not dm:
            continue
        kind = dm.group(1).strip()
        bm = re.search(r'<input[^>]*name=["\']dlcheck["\'][^>]*value=["\']([^"\']+)', block, re.I)
        button = html.unescape(bm.group(1)) if bm else ""
        cost_zone = text[max(0, fm.start() - 500):fm.end()]
        costs = re.findall(r"Download Cost:\s*(?:&nbsp;)?\s*<strong>(.*?)</strong>", cost_zone, re.S | re.I)
        if not costs:
            costs = re.findall(r"下载费用：\s*<strong>(.*?)</strong>", cost_zone, re.S | re.I)
        cost_text = html.unescape(re.sub(r"<[^>]+>", "", costs[-1])) if costs else ""
        cost = _num(cost_text) if "GP" in cost_text else (0 if "free" in cost_text.lower() or "免费" in cost_text else None)
        sm = re.search(
            r"Estimated Size:\s*(?:&nbsp;)?\s*<strong>(.*?)</strong>",
            text[fm.end():fm.end() + 700], re.S | re.I,
        )
        if not sm:
            sm = re.search(
                r"预计大小：\s*<strong>(.*?)</strong>",
                text[fm.end():fm.end() + 700], re.S | re.I,
            )
        size_text = html.unescape(re.sub(r"<[^>]+>", "", sm.group(1))) if sm else ""
        page.options.append(ArchiverOption(kind, button, cost, _size(size_text), size_text, button))
    return page


class ArchiverClient:
    def __init__(self, http: HttpClient):
        self.http = http

    @staticmethod
    def url(gid: int, token: str) -> str:
        return f"https://e-hentai.org/archiver.php?gid={gid}&token={token}"

    def fetch(self, gid: int, token: str) -> ArchiverPage:
        url = self.url(gid, token)
        try:
            r = self.http.get(url)
        except HttpError as exc:
            raise ArchiverError(str(exc)) from exc
        if r.status != 200:
            raise ArchiverError(f"archiver HTTP {r.status}")
        return parse_archiver_page(r.text, gid, token, url)

    def reset_sessions(self, page: ArchiverPage) -> None:
        if not page.unlocked:
            return
        try:
            r = self.http.post(page.url, {"invalidate_sessions": "1"})
        except HttpError as exc:
            raise ArchiverError(f"reset failed: {exc}") from exc
        if r.status not in (200, 302):
            raise ArchiverError(f"reset HTTP {r.status}")

    def download(self, page: ArchiverPage, kind: str, out_dir: str | Path,
                 confirmed: bool = False) -> ArchiverResult:
        option = next((o for o in page.options if o.kind == kind), None)
        if option is None:
            return ArchiverResult("ERROR", error=f"archive type not available: {kind}")
        if option.cost_gp is None:
            return ArchiverResult("ERROR", title=page.title, error="unknown GP cost")
        if option.cost_gp and not confirmed:
            return ArchiverResult(
                "CONFIRM", title=page.title, cost_gp=option.cost_gp,
                error=f"download costs {option.cost_gp} GP",
            )
        try:
            r = self.http.post(page.url, {
                "dltype": option.kind,
                "dlcheck": option.button_value,
            })
        except HttpError as exc:
            return ArchiverResult("ERROR", title=page.title, error=str(exc))
        if r.status not in (200, 302):
            return ArchiverResult("ERROR", title=page.title, error=f"HTTP {r.status}")
        content = r.content
        if content[:4] == b"PK\x03\x04":
            out = Path(out_dir)
            out.mkdir(parents=True, exist_ok=True)
            from ..organizer.naming import safe_name
            target = out / f"{safe_name(page.title or str(page.gid))}.zip"
            if target.exists():
                return ArchiverResult("ERROR", title=page.title, error=f"exists: {target}")
            target.write_bytes(content)
            return ArchiverResult("DOWNLOADED", path=target, title=page.title, cost_gp=option.cost_gp)
        # Some page variants return an HTML page containing the archive link.
        m = re.search(r'href=["\']([^"\']+\.zip[^"\']*)["\']', r.text, re.I)
        if m:
            link = html.unescape(m.group(1))
            try:
                z = self.http.get(link)
            except HttpError as exc:
                return ArchiverResult("ERROR", title=page.title, error=str(exc))
            if z.content[:4] == b"PK\x03\x04":
                out = Path(out_dir)
                out.mkdir(parents=True, exist_ok=True)
                from ..organizer.naming import safe_name
                target = out / f"{safe_name(page.title or str(page.gid))}.zip"
                if target.exists():
                    return ArchiverResult("ERROR", title=page.title, error=f"exists: {target}")
                target.write_bytes(z.content)
                return ArchiverResult("DOWNLOADED", path=target, title=page.title, cost_gp=option.cost_gp)
        return ArchiverResult(
            "ERROR", title=page.title,
            error="no ZIP in response; the site may require a retry/reset",
        )
