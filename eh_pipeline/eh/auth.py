# -*- coding: utf-8 -*-
"""E-Hentai session handling: cookie import, password login, validation."""
from __future__ import annotations

from pathlib import Path

from ..config import Config
from ..http import AuthError, CaptchaError, HttpClient, HttpError


class EhAuth:
    def __init__(self, http: HttpClient, cfg: Config):
        self.http = http
        self.cfg = cfg
        self.cookie_file = cfg.path("auth.cookie_file", "secrets/cookies.json")

    def load(self) -> int:
        return self.http.load_cookies(self.cookie_file)

    def save(self) -> None:
        self.http.save_cookies(self.cookie_file)

    def login(self, username: str, password: str) -> None:
        url = "https://forums.e-hentai.org/index.php?act=Login&CODE=01"
        data = {
            "CookieDate": "1",
            "b": "d",
            "bt": "1-1",
            "UserName": username,
            "PassWord": password,
            "ipb_login_submit": "Login!",
        }
        headers = {
            "Referer": "https://e-hentai.org/bounce_login.php?b=d&bt=1-1",
            "Origin": "https://e-hentai.org",
            "Content-Type": "application/x-www-form-urlencoded",
        }
        try:
            resp = self.http.post(url, data, headers=headers)
        except HttpError as exc:
            if exc.status == 403:
                raise AuthError(
                    "forums 返回 403（通常是 Cloudflare 拦截脚本登录）。"
                    "请改用 Cookie 文件或“从 Ehentai 客户端导入”。"
                ) from exc
            raise AuthError(f"login HTTP {exc.status}") from exc
        body = resp.text
        if "You are now logged in as:" in body:
            # Collect additional cookies (igneous etc.) from the gallery domain.
            try:
                self.http.get("https://e-hentai.org/favorites.php")
            except HttpError:
                pass
            self.http.set_cookie("nw", "1")
            self.save()
            return
        if "captcha was not entered correctly" in body.lower():
            raise CaptchaError("login requires a captcha; use cookie import instead")
        raise AuthError("login failed (check username/password or captcha)")

    def validate(self) -> str:
        """Return account label (or empty) if the session is usable."""
        try:
            resp = self.http.get("https://e-hentai.org/home.php")
        except HttpError as exc:
            if exc.status in (401, 403):
                raise AuthError("session expired or blocked") from exc
            raise
        text = resp.text
        if "Image Limits" not in text:
            raise AuthError("not logged in: /home.php has no Image Limits")
        # Try to extract the username from the page; not critical.
        for needle in ("Logged in as", "Welcome back"):
            idx = text.find(needle)
            if idx >= 0:
                return text[idx : idx + 80].strip()
        return "logged-in"

    def ensure(self) -> None:
        """Load cookies if present, then validate. Does not perform password login."""
        if self.cookie_file.exists():
            self.load()
        self.validate()
