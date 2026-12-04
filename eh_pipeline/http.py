# -*- coding: utf-8 -*-
"""HTTP client: proxy, cookies, rate limiting and E-Hentai error detection."""
from __future__ import annotations

import http.cookiejar
import json
import os
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Python 3.13 on Windows warns about a malformed cert-store entry while still
# validating successfully; it is noise for this tool.
warnings.filterwarnings("ignore", message="Bad certificate in Windows certificate store.*")

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)


class EhError(Exception):
    """Base error for the pipeline."""


class ProxyError(EhError):
    pass


class HttpError(EhError):
    def __init__(self, status: int, url: str, body: bytes = b""):
        self.status = status
        self.url = url
        self.body = body
        snippet = body[:200].decode("utf-8", "replace")
        super().__init__(f"HTTP {status} {url} :: {snippet}")


class AuthError(EhError):
    pass


class CaptchaError(AuthError):
    pass


class RateLimitError(EhError):
    pass


class IpBanError(EhError):
    pass


class ParseError(EhError):
    pass


class TorrentStaleError(EhError):
    pass


@dataclass
class Response:
    status: int
    url: str
    headers: dict[str, str]
    content: bytes

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", "replace")

    def json(self) -> Any:
        return json.loads(self.content)


class RateLimiter:
    def __init__(self, default_interval: float = 1.0):
        self.default_interval = default_interval
        self._last: dict[str, float] = {}
        self._intervals: dict[str, float] = {}

    def set_interval(self, host: str, seconds: float) -> None:
        self._intervals[host] = seconds

    def wait(self, host: str, interval: float | None = None) -> None:
        need = interval if interval is not None else self._intervals.get(host, self.default_interval)
        last = self._last.get(host)
        if last is not None:
            delay = need - (time.monotonic() - last)
            if delay > 0:
                time.sleep(delay)
        self._last[host] = time.monotonic()


def _host(url: str) -> str:
    return urllib.parse.urlsplit(url).netloc.lower()


class HttpClient:
    def __init__(
        self,
        proxy: str | None = None,
        user_agent: str = DEFAULT_UA,
        timeout: float = 30.0,
        require_proxy: bool = False,
    ):
        self.proxy = proxy or None
        self.user_agent = user_agent
        self.timeout = timeout
        self.require_proxy = require_proxy
        self.cookies = http.cookiejar.CookieJar()
        self.rate = RateLimiter(default_interval=1.0)
        self._lock = threading.RLock()
        self._opener = self._build_opener()

    def _build_opener(self) -> urllib.request.OpenerDirector:
        handlers: list[urllib.request.BaseHandler] = [
            urllib.request.HTTPCookieProcessor(self.cookies),
        ]
        if self.proxy:
            handlers.append(urllib.request.ProxyHandler({"http": self.proxy, "https": self.proxy}))
        else:
            handlers.append(urllib.request.ProxyHandler({}))
        ctx = ssl.create_default_context()
        handlers.append(urllib.request.HTTPSHandler(context=ctx))
        return urllib.request.build_opener(*handlers)

    # ------------------------------------------------------------- preflight
    def preflight(self) -> None:
        if not self.proxy:
            if self.require_proxy:
                raise ProxyError("proxy is required but not configured")
            return
        parsed = urllib.parse.urlsplit(self.proxy)
        host = parsed.hostname
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        if not host:
            raise ProxyError(f"invalid proxy: {self.proxy}")
        try:
            with socket.create_connection((host, port), timeout=5):
                pass
        except OSError as exc:
            raise ProxyError(f"proxy unreachable {host}:{port}: {exc}") from exc

    # --------------------------------------------------------------- cookies
    def set_cookie(self, name: str, value: str, domain: str = ".e-hentai.org") -> None:
        cookie = http.cookiejar.Cookie(
            version=0, name=name, value=value, port=None, port_specified=False,
            domain=domain, domain_specified=True, domain_initial_dot=domain.startswith("."),
            path="/", path_specified=True, secure=True, expires=None, discard=False,
            comment=None, comment_url=None, rest={}, rfc2109=False,
        )
        with self._lock:
            self.cookies.set_cookie(cookie)

    def load_cookies(self, path: str | Path) -> int:
        p = Path(path)
        if not p.exists():
            raise FileNotFoundError(f"cookie file not found: {p}")
        text = p.read_text(encoding="utf-8-sig")
        count = 0
        if p.suffix.lower() == ".json" or text.lstrip().startswith(("{", "[")):
            data = json.loads(text)
            if isinstance(data, dict) and "cookies" in data:
                data = data["cookies"]
            if isinstance(data, dict):
                for name, value in data.items():
                    self.set_cookie(str(name), str(value))
                    count += 1
            elif isinstance(data, list):
                for item in data:
                    if isinstance(item, dict) and "name" in item:
                        self.set_cookie(
                            str(item["name"]), str(item.get("value", "")),
                            str(item.get("domain", ".e-hentai.org")),
                        )
                        count += 1
        else:
            for line in text.splitlines():
                if not line:
                    continue
                if line.startswith("#HttpOnly_"):
                    line = line[len("#HttpOnly_"):]
                elif line.startswith("#"):
                    continue
                parts = line.split("\t")
                if len(parts) >= 7:
                    self.set_cookie(parts[5], parts[6], parts[0])
                    count += 1
        self.set_cookie("nw", "1")
        return count

    def save_cookies(self, path: str | Path) -> None:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            items = [
                {
                    "name": c.name, "value": c.value, "domain": c.domain,
                    "path": c.path, "secure": c.secure,
                    "expires": c.expires,
                }
                for c in self.cookies
            ]
        tmp = p.with_name(p.name + ".tmp")
        try:
            tmp.write_text(
                json.dumps({"cookies": items}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            os.replace(tmp, p)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise


    # -------------------------------------------------------------- requests
    def request(
        self,
        method: str,
        url: str,
        data: bytes | None = None,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
        interval: float | None = None,
    ) -> Response:
        host = _host(url)
        with self._lock:
            self.rate.wait(host, interval)
            hdrs = {
                "User-Agent": self.user_agent,
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            }
            if headers:
                hdrs.update(headers)
            req = urllib.request.Request(url, data=data, headers=hdrs, method=method.upper())
            try:
                with self._opener.open(req, timeout=timeout or self.timeout) as resp:
                    body = resp.read()
                    result = Response(resp.status, resp.geturl(), dict(resp.headers), body)
            except urllib.error.HTTPError as exc:
                body = exc.read()
                raise HttpError(exc.code, url, body) from exc
            except urllib.error.URLError as exc:
                reason = getattr(exc, "reason", exc)
                if isinstance(reason, ssl.SSLError):
                    raise EhError(f"TLS error: {reason}") from exc
                raise EhError(f"network error: {reason}") from exc
        self._check_soft_errors(result)
        return result

    def get(self, url: str, **kwargs: Any) -> Response:
        return self.request("GET", url, **kwargs)

    def post(self, url: str, data: bytes | dict[str, Any], **kwargs: Any) -> Response:
        headers = kwargs.pop("headers", {}) or {}
        if isinstance(data, dict):
            data = urllib.parse.urlencode(data).encode()
            headers.setdefault("Content-Type", "application/x-www-form-urlencoded")
        return self.request("POST", url, data=data, headers=headers, **kwargs)

    def post_json(self, url: str, payload: Any, **kwargs: Any) -> Response:
        headers = kwargs.pop("headers", {}) or {}
        headers["Content-Type"] = "application/json"
        return self.request(
            "POST", url, data=json.dumps(payload).encode(), headers=headers, **kwargs
        )

    def get_json(self, url: str, **kwargs: Any) -> Any:
        return self.get(url, **kwargs).json()

    @staticmethod
    def _check_soft_errors(resp: Response) -> None:
        low = resp.text.lower()
        if "temporarily banned" in low or "excessive pageloads" in low:
            raise IpBanError("IP temporarily banned by E-Hentai")
        if "opening pages too fast" in low:
            raise RateLimitError("E-Hentai asked to slow down")
        if "captcha was not entered correctly" in low:
            raise CaptchaError("captcha required")
