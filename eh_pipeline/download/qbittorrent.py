# -*- coding: utf-8 -*-
"""qBittorrent Web API v2 client (stdlib only)."""
from __future__ import annotations

import json
import urllib.parse
from pathlib import Path
from typing import Any

from ..http import EhError, HttpClient, HttpError


class QbError(EhError):
    pass


def _multipart(fields: dict[str, str], files: dict[str, Path]) -> tuple[bytes, str]:
    boundary = "----ehp" + str(abs(hash(tuple(files.values()))))[:16]
    out = bytearray()
    for name, value in fields.items():
        out += f"--{boundary}\r\n".encode()
        out += f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode()
        out += str(value).encode() + b"\r\n"
    for name, path in files.items():
        out += f"--{boundary}\r\n".encode()
        out += (
            f'Content-Disposition: form-data; name="{name}"; filename="{path.name}"\r\n'
            "Content-Type: application/x-bittorrent\r\n\r\n"
        ).encode()
        out += path.read_bytes() + b"\r\n"
    out += f"--{boundary}--\r\n".encode()
    return bytes(out), f"multipart/form-data; boundary={boundary}"


class QbClient:
    def __init__(self, base_url: str, username: str = "", password: str = "",
                 timeout: float = 15.0):
        self.base_url = base_url.rstrip("/")
        self.username = username
        self.password = password
        self.http = HttpClient(proxy=None, timeout=timeout, require_proxy=False)
        self.logged_in = False

    def _url(self, path: str) -> str:
        return self.base_url + path

    def login(self) -> None:
        self.logged_in = False
        # Drop a stale SID so a failed re-login cannot look successful.
        for c in list(self.http.cookies):
            if c.name.startswith("QBT_SID"):
                self.http.cookies.clear(c.domain, c.path, c.name)
        try:
            resp = self.http.post(
                self._url("/api/v2/auth/login"),
                {"username": self.username, "password": self.password},
                headers={"Referer": self.base_url, "Origin": self.base_url},
            )
        except HttpError as exc:
            raise QbError(f"qB login HTTP {exc.status}") from exc
        body = resp.text.strip()
        has_sid = any(c.name.startswith("QBT_SID") for c in self.http.cookies)
        # qB 4.x returns "Ok."; qB 5.3 returns 204 No Content + QBT_SID cookie.
        if body == "Ok." or (resp.status in (200, 204) and has_sid):
            self.logged_in = True
            return
        raise QbError(f"qB login failed: HTTP {resp.status} {body[:100]}")

    def ensure_login(self) -> None:
        if not self.logged_in:
            self.login()

    def app_version(self) -> str:
        self.ensure_login()
        return self.http.get(self._url("/api/v2/app/version")).text.strip()

    def torrents_info(self, hashes: list[str] | None = None) -> list[dict[str, Any]]:
        self.ensure_login()
        url = self._url("/api/v2/torrents/info")
        if hashes:
            url += "?hashes=" + "|".join(hashes)
        return json.loads(self.http.get(url).content)

    def add_torrent(
        self,
        torrent_path: str | Path,
        save_path: str,
        category: str = "",
        tags: str = "",
        paused: bool = False,
    ) -> None:
        self.ensure_login()
        fields = {
            "savepath": save_path,
            "category": category,
            "tags": tags,
            "paused": "true" if paused else "false",
            "autoTMM": "false",
        }
        body, ctype = _multipart(fields, {"torrents": Path(torrent_path)})
        resp = self.http.post(
            self._url("/api/v2/torrents/add"),
            body,
            headers={"Content-Type": ctype, "Referer": self.base_url},
        )
        if resp.text.strip().lower().startswith("fails"):
            raise QbError(f"qBittorrent rejected torrent: {resp.text.strip()[:200]}")

    def pause(self, hashes: list[str]) -> None:
        self.ensure_login()
        try:
            self.http.post(self._url("/api/v2/torrents/pause"), {"hashes": "|".join(hashes)})
        except HttpError as exc:
            if exc.status != 404:
                raise
            # qB 5.3 renamed pause/resume to stop/start.
            self.http.post(self._url("/api/v2/torrents/stop"), {"hashes": "|".join(hashes)})

    def resume(self, hashes: list[str]) -> None:
        self.ensure_login()
        try:
            self.http.post(self._url("/api/v2/torrents/resume"), {"hashes": "|".join(hashes)})
        except HttpError as exc:
            if exc.status != 404:
                raise
            self.http.post(self._url("/api/v2/torrents/start"), {"hashes": "|".join(hashes)})

    def delete(self, hashes: list[str], delete_files: bool = False) -> None:
        self.ensure_login()
        self.http.post(
            self._url("/api/v2/torrents/delete"),
            {"hashes": "|".join(hashes), "deleteFiles": "true" if delete_files else "false"},
        )

    def set_share_limits(self, hashes: list[str], ratio: float = 0.2,
                         seed_minutes: int = 60) -> None:
        self.ensure_login()
        self.http.post(
            self._url("/api/v2/torrents/setShareLimits"),
            {
                "hashes": "|".join(hashes),
                "ratioLimit": str(ratio),
                "seedingTimeLimit": str(seed_minutes),
                "inactiveSeedingTimeLimit": "-2",
                "shareLimitsMode": "0",
                "shareLimitAction": "Pause",
            },
        )

    def reannounce(self, hashes: list[str]) -> None:
        self.ensure_login()
        self.http.post(self._url("/api/v2/torrents/reannounce"), {"hashes": "|".join(hashes)})

    def transfer_info(self) -> dict[str, Any]:
        self.ensure_login()
        return json.loads(self.http.get(self._url("/api/v2/transfer/info")).content)
