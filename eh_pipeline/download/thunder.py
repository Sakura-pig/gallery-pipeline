# -*- coding: utf-8 -*-
"""Thunder (迅雷) hand-off.

Thunder 17 has no supported local API; the reliable integration is to invoke
Thunder.exe with a magnet and let its "新建任务" dialog confirm the download.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

from ..config import Config


class ThunderError(RuntimeError):
    pass


class ThunderClient:
    def __init__(self, exe: str | Path, download_dir: str | Path = ""):
        self.exe = Path(exe)
        self.download_dir = Path(download_dir) if download_dir else None

    @property
    def available(self) -> bool:
        return self.exe.is_file()

    def command_for_magnet(self, magnet: str) -> list[str]:
        return [str(self.exe), str(magnet), "-StartType:magnet"]

    def send_magnet(self, magnet: str) -> int:
        if not self.available:
            raise ThunderError(f"Thunder.exe not found: {self.exe}")
        if not magnet.startswith("magnet:"):
            raise ThunderError("not a magnet link")
        try:
            proc = subprocess.Popen(
                self.command_for_magnet(magnet),
                cwd=str(self.exe.parent),
                close_fds=True,
            )
        except OSError as exc:
            raise ThunderError(f"无法启动 Thunder: {exc}") from exc
        return int(proc.pid)


def build_thunder(cfg: Config) -> ThunderClient | None:
    exe = str(cfg.get("download.thunder.exe") or "").strip()
    if not exe:
        return None
    return ThunderClient(exe, str(cfg.get("download.thunder.download_dir") or ""))
