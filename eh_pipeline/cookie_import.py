# -*- coding: utf-8 -*-
"""Cookie import helpers: HAR, E-Hentai desktop client, local browser, pasted text."""
from __future__ import annotations

import configparser
import json
import re
import urllib.parse
from pathlib import Path

COOKIE_NAME = re.compile(r"^[A-Za-z0-9_.\-]+$")


def _cookie(name: str, value: str, domain: str = ".e-hentai.org", path: str = "/") -> dict | None:
    name = str(name).strip()
    value = str(value).strip()
    if not name or not COOKIE_NAME.match(name):
        return None
    if not value:
        return None
    return {"name": name, "value": value, "domain": domain or ".e-hentai.org", "path": path or "/"}


def from_har(path: str | Path) -> list[dict]:
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    return from_har_dict(data)


def from_har_dict(data: dict) -> list[dict]:
    out: dict[tuple[str, str, str], dict] = {}
    if not isinstance(data, dict):
        return []
    log = data.get("log")
    if not isinstance(log, dict):
        return []
    entries = log.get("entries")
    if not isinstance(entries, list):
        return []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        req = entry.get("request") or {}
        if not isinstance(req, dict):
            req = {}
        resp = entry.get("response") or {}
        if not isinstance(resp, dict):
            resp = {}
        url = req.get("url", "")
        for cookie in req.get("cookies", []) or []:
            _add_har(out, cookie, url)
        for cookie in resp.get("cookies", []) or []:
            _add_har(out, cookie, url)
        for header in req.get("headers", []) or []:
            if not isinstance(header, dict):
                continue
            name = str(header.get("name", "")).lower()
            if name == "cookie":
                for c in parse_cookie_text(str(header.get("value", ""))):
                    out[(c["name"], c["domain"], c["path"])] = c
        for header in resp.get("headers", []) or []:
            if not isinstance(header, dict):
                continue
            if str(header.get("name", "")).lower() == "set-cookie":
                for c in parse_cookie_text(str(header.get("value", ""))):
                    out[(c["name"], c["domain"], c["path"])] = c
    return list(out.values())


def _add_har(out: dict, cookie: dict, url: str) -> None:
    if not isinstance(cookie, dict):
        return
    name = str(cookie.get("name") or "").strip()
    if not name:
        return
    host = str(cookie.get("domain") or "").strip()
    if not host:
        host = urllib.parse.urlsplit(url).hostname or ".e-hentai.org"
    path = str(cookie.get("path") or "/")
    out[(name, host, path)] = {
        "name": name,
        "value": str(cookie.get("value") or ""),
        "domain": host,
        "path": path,
    }


def from_ehentai_client(path: str | Path) -> list[dict]:
    """Read cookies from an E-Hentai desktop client config.ini."""
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read(path, encoding="utf-8-sig")
    if not cfg.has_section("Other"):
        return []
    values = {k.lower(): v for k, v in cfg.items("Other")}
    mapping = {
        "ipbmemberid": "ipb_member_id",
        "ipbpasshash": "ipb_pass_hash",
        "igneous": "igneous",
    }
    out = []
    for key, name in mapping.items():
        value = values.get(key, "").strip()
        if value:
            out.append({
                "name": name, "value": value,
                "domain": ".e-hentai.org", "path": "/",
            })
    return out


def from_browser(browser: str = "edge") -> list[dict]:
    """Read cookies from a local browser profile via browser_cookie3."""
    import browser_cookie3 as bc

    fn = {
        "edge": bc.edge,
        "chrome": bc.chrome,
        "firefox": bc.firefox,
        "brave": bc.brave,
    }.get(browser.lower())
    if fn is None:
        return []
    jar = fn(domain_name="e-hentai.org")
    return [
        {
            "name": c.name, "value": c.value,
            "domain": c.domain or ".e-hentai.org", "path": c.path or "/",
        }
        for c in jar
    ]


def parse_cookie_text(text: str) -> list[dict]:
    """Recognize cookies from JSON / Netscape / Cookie header / Set-Cookie / cURL / plain text."""
    text = (text or "").strip()
    if not text:
        return []

    # JSON / HAR / EditThisCookie export.
    if text[:1] in "{[":
        try:
            data = json.loads(text)
            return _from_json(data)
        except Exception:
            pass

    out: dict[str, dict] = {}
    lines = [ln.strip() for ln in text.replace("\r\n", "\n").split("\n") if ln.strip()]
    for line in lines:
        low = line.lower()
        if low.startswith("cookie:"):
            line = line.split(":", 1)[1].strip()
        elif low.startswith("set-cookie:"):
            line = line.split(":", 1)[1].strip()
        elif "cookie:" in low and ("curl" in low or "-h" in low):
            line = re.split(r"cookie:", line, maxsplit=1, flags=re.I)[1].strip().strip("'\"")
        elif line.lower().startswith("document.cookie"):
            line = line.split("=", 1)[1].strip() if "=" in line else ""
            line = line.strip("'\"; ")

        # Netscape cookies.txt: domain \t flag \t path \t secure \t expiry \t name \t value
        parts = line.split("\t")
        if len(parts) >= 7 and ("." in parts[0] or parts[0].isdigit()
                                or parts[0].startswith("#HttpOnly_")):
            if parts[0].startswith("#HttpOnly_"):
                parts[0] = parts[0][len("#HttpOnly_"):]
            c = _cookie(parts[5], parts[6], parts[0], parts[2] or "/")
            if c:
                out[c["name"]] = c
            continue

        # Set-Cookie attributes: a=b; Path=/; Domain=.e-hentai.org; Secure
        # or a raw Cookie header with several name=value pairs.
        if ";" in line and "=" in line:
            segments = [s.strip() for s in line.split(";") if s.strip()]
            attrs = {"path", "domain", "expires", "max-age", "secure",
                     "httponly", "samesite", "priority"}
            has_attr = any(
                seg.partition("=")[0].strip().lower() in attrs
                for seg in segments[1:]
            )
            if not has_attr:
                for seg in segments:
                    if "=" not in seg:
                        continue
                    name, value = seg.split("=", 1)
                    c = _cookie(name, value)
                    if c:
                        out[c["name"]] = c
                continue
            first = segments[0]
            if "=" in first:
                name, value = first.split("=", 1)
                domain, path = ".e-hentai.org", "/"
                for seg in segments[1:]:
                    key, _, val = seg.partition("=")
                    if key.strip().lower() == "domain" and val:
                        domain = val.strip()
                    elif key.strip().lower() == "path" and val:
                        path = val.strip()
                c = _cookie(name, value, domain, path)
                if c:
                    out[c["name"]] = c
                continue

        # One or more name=value pairs.
        if "=" in line:
            pairs = [p.strip() for p in line.split(";") if "=" in p]
            for pair in pairs:
                name, value = pair.split("=", 1)
                c = _cookie(name, value)
                if c:
                    out[c["name"]] = c
            continue

        # DevTools/table paste: name<TAB>value or name  value.
        cols = re.split(r"\t+|\s{2,}", line)
        if len(cols) >= 2:
            c = _cookie(cols[0], cols[1])
            if c:
                out[c["name"]] = c
            continue
        if ":" in line:
            name, value = line.split(":", 1)
            c = _cookie(name, value)
            if c:
                out[c["name"]] = c

    return list(out.values())


def _from_json(data) -> list[dict]:
    if isinstance(data, dict) and "log" in data:
        return from_har_dict(data)
    if isinstance(data, dict) and "cookies" in data:
        data = data["cookies"]
    if isinstance(data, dict):
        return [
            c for k, v in data.items()
            if (c := _cookie(str(k), str(v))) is not None
        ]
    if isinstance(data, list):
        out = []
        for item in data:
            if not isinstance(item, dict):
                continue
            name = item.get("name") or item.get("Name")
            value = item.get("value") or item.get("Value")
            if not name or value is None:
                continue
            c = _cookie(
                str(name), str(value),
                str(item.get("domain") or item.get("Domain") or ".e-hentai.org"),
                str(item.get("path") or item.get("Path") or "/"),
            )
            if c:
                out.append(c)
        return out
    return []


def summarize(cookies: list[dict]) -> str:
    names = [c["name"] for c in cookies]
    return f"{len(cookies)} 条：{', '.join(names[:12])}" + (" …" if len(names) > 12 else "")
