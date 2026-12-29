# -*- coding: utf-8 -*-
"""EH-like gallery list widgets with display modes."""
from __future__ import annotations

import html
import time
from typing import Any, Callable

from PySide6.QtCore import QObject, QPoint, QRect, QSize, QRunnable, QThreadPool, QTimer, Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QLayout, QLayoutItem, QPushButton,
    QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from ..http import HttpClient

def _is_image_bytes(data: bytes) -> bool:
    return (
        data[:2] == b"\xff\xd8"
        or data[:8] == b"\x89PNG\r\n\x1a\n"
        or data[:3] == b"GIF"
        or (data[:4] == b"RIFF" and data[8:12] == b"WEBP")
    )


CATEGORY_COLORS = {    "Doujinshi": ("#e53935", "#ffffff"),
    "Manga": ("#fb8c00", "#ffffff"),
    "Artist CG": ("#fdd835", "#222222"),
    "Game CG": ("#43a047", "#ffffff"),
    "Western": ("#7cb342", "#ffffff"),
    "Non-H": ("#039be5", "#ffffff"),
    "Image Set": ("#8e24aa", "#ffffff"),
    "Cosplay": ("#d81b60", "#ffffff"),
    "Misc": ("#607d8b", "#ffffff"),
    "Private": ("#424242", "#ffffff"),
}


def human_time(ts: int) -> str:
    if not ts:
        return ""
    delta = max(0, int(time.time()) - int(ts))
    if delta < 3600:
        return f"{delta // 60} 分钟前"
    if delta < 86400:
        return f"{delta // 3600} 小时前"
    if delta < 86400 * 30:
        return f"{delta // 86400} 天前"
    return time.strftime("%Y-%m-%d", time.localtime(ts))


def stars(rating: float) -> str:
    full = max(0, min(5, int(round(float(rating or 0)))))
    return "★" * full + "☆" * (5 - full)


def tag_html(tags: list[str], service, limit: int = 10) -> str:
    parts = []
    for tag in tags[:limit]:
        text, color, tip = service.tag_display(tag)
        parts.append(
            f'<span style="background-color:{color}; color:#111; '
            f'border-radius:3px; padding:1px 4px;" title="{html.escape(tip)}">'
            f"{html.escape(text)}</span>"
        )
    if len(tags) > limit:
        parts.append(f'<span style="color:#777;">+{len(tags) - limit}</span>')
    return " ".join(parts)


class _ThumbSignals(QObject):
    done = Signal(int, bytes)


class _ThumbTask(QRunnable):
    def __init__(self, gid: int, url: str, cache: "ThumbCache"):
        super().__init__()
        self.gid = gid
        self.url = url
        self.cache = cache

    def run(self) -> None:
        data = b""
        path = self.cache.dir / f"{self.gid}.jpg"
        if path.exists():
            data = path.read_bytes()
        elif self.url:
            try:
                resp = self.cache.http.get(self.url)
                data = resp.content
                if data and _is_image_bytes(data):
                    path.write_bytes(data)
                else:
                    data = b""
            except Exception:
                data = b""
        try:
            self.cache.signals.done.emit(self.gid, data)
        except RuntimeError:
            # Window closed while thumbnails were still loading.
            pass

class ThumbCache(QObject):
    def __init__(self, service, parent=None):
        super().__init__(parent)
        self.service = service
        self.http = self._make_http()
        self.dir = service.cfg.path("app.data_dir") / "cache" / "thumbs"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(2)
        self.signals = _ThumbSignals()
        self.pixmaps: dict[int, QPixmap] = {}
        self.pending: set[int] = set()
        self.callbacks: dict[int, list[Callable[[bytes], None]]] = {}
        self.signals.done.connect(self._on_done)

    def _make_http(self) -> HttpClient:
        cfg = self.service.cfg
        client = HttpClient(
            proxy=cfg.get("network.proxy"),
            user_agent=str(cfg.get("network.user_agent")),
            timeout=float(cfg.get("network.timeout_s", 30)),
            require_proxy=bool(cfg.get("network.require_proxy", True)),
        )
        for cookie in self.service.http.cookies:
            client.cookies.set_cookie(cookie)
        return client

    def refresh_http(self) -> None:
        self.http = self._make_http()

    def get(self, gid: int, url: str, callback: Callable[[bytes], None]) -> None:
        if gid in self.pixmaps:
            callback(b"")
            return
        self.callbacks.setdefault(gid, []).append(callback)
        if gid in self.pending:
            return
        self.pending.add(gid)
        self.pool.start(_ThumbTask(gid, url, self))

    def _on_done(self, gid: int, data: bytes) -> None:
        self.pending.discard(gid)
        if data:
            pm = QPixmap()
            if pm.loadFromData(data):
                self.pixmaps[gid] = pm
        for cb in self.callbacks.pop(gid, []):
            cb(data)

    def pixmap(self, gid: int) -> QPixmap | None:
        return self.pixmaps.get(gid)


class FlowLayout(QLayout):
    def __init__(self, parent=None, margin=0, hspacing=8, vspacing=8):
        super().__init__(parent)
        self._items: list[QLayoutItem] = []
        self._h = hspacing
        self._v = vspacing
        self.setContentsMargins(margin, margin, margin, margin)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, index):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index):
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientations()

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._do_layout(QRect(0, 0, width, 0), True)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._do_layout(rect, False)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        return size + QSize(m.left() + m.right(), m.top() + m.bottom())

    def _do_layout(self, rect, test_only):
        m = self.contentsMargins()
        effective = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x, y, line_h = effective.x(), effective.y(), 0
        for item in self._items:
            hint = item.sizeHint()
            next_x = x + hint.width() + self._h
            if next_x - self._h > effective.right() and line_h > 0:
                x = effective.x()
                y = y + line_h + self._v
                next_x = x + hint.width() + self._h
                line_h = 0
            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), hint))
            x = next_x
            line_h = max(line_h, hint.height())
        return y + line_h - rect.y()


def _badge(category: str, width: int, height: int) -> QLabel:
    bg, fg = CATEGORY_COLORS.get(category, ("#607d8b", "#ffffff"))
    label = QLabel(category.replace(" ", "\n"))
    label.setFixedSize(width, height)
    label.setAlignment(Qt.AlignCenter)
    label.setStyleSheet(
        f"background:{bg}; color:{fg}; border-radius:3px; font-weight:bold;"
    )
    return label


def _title(data: dict, size: int = 14, wrap: bool = True) -> QLabel:
    label = QLabel(
        f'<a href="{html.escape(data.get("url") or "")}" '
        f'style="color:#3b5b8c; text-decoration:none; font-size:{size}px; font-weight:600;">'
        f"{html.escape(data.get('title') or '')}</a>"
    )
    label.setOpenExternalLinks(True)
    label.setWordWrap(wrap)
    label.setMinimumWidth(0)
    label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
    return label


def _meta(data: dict, compact: bool = False) -> QLabel:
    bits = [
        f'<span style="color:#666;">{html.escape(data.get("uploader") or "")}</span>',
        f'{data.get("pages", 0)} 页',
        f'{data.get("size_mb", 0)} MB',
        f'<span style="color:#c99a00;">{stars(data.get("rating", 0))}</span>',
        human_time(data.get("posted", 0)),
        f'种子 {data.get("torrents", 0)}',
    ]
    if data.get("watched"):
        bits.append('<span style="color:#c99a00;">★ 关注</span>')
    if data.get("reason"):
        reason = {
            "NO_TORRENT": "无种",
            "TORRENT_DEAD": "死种",
            "TORRENT_STALE": "种子失效",
        }.get(str(data["reason"]), str(data["reason"]))
        bits.append(f'<span style="color:#b26a00; font-weight:bold;">{reason}</span>')
    label = QLabel(" · ".join(bits))
    label.setTextFormat(Qt.RichText)
    label.setStyleSheet("font-size:11px;" if compact else "")
    label.setMinimumWidth(0)
    label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
    return label


def _tags(data: dict, service, limit: int = 8, watched_only: bool = False) -> QLabel:
    tags = data.get("tags") or []
    if watched_only and service.mytags.prefs:
        tags = [t for t in tags if t in service.mytags.prefs and service.mytags.prefs[t].watch]
    label = QLabel(tag_html(tags, service, limit))
    label.setTextFormat(Qt.RichText)
    label.setWordWrap(True)
    label.setMinimumHeight(20)
    label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
    label.setToolTip(" ".join(data.get("tags") or []))
    return label


def _actions(data, on_collect, on_download, on_open, compact=False,
             action_mode: str = "gallery", on_secondary=None, on_thunder=None,
             on_nontorrent=None) -> QHBoxLayout:
    gid = int(data["gid"])
    box = QHBoxLayout()
    box.setSpacing(4)
    if action_mode == "manual":
        items = [
            ("EH" if compact else "打开 EH", lambda: on_open(gid),
             "在浏览器中打开画廊页"),
            ("归档" if compact else "打开归档页",
             lambda: on_nontorrent(gid, "archiver") if on_nontorrent else None,
             "打开官方归档页，手动确认 GP 下载"),
            ("GP" if compact else "GP 采集",
             lambda: on_nontorrent(gid, "gp") if on_nontorrent else None,
             "用 gallery-dl 采集图片并打包，成功后自动移出待办"),
            ("已下载" if compact else "标记已下载",
             lambda: on_secondary(gid, "downloaded") if on_secondary else None,
             "人工确认已下载，移出待办"),
            ("跳过", lambda: on_secondary(gid, "skip") if on_secondary else None,
             "跳过该画廊，保留历史记录"),
        ]
    else:
        items = [
            ("种子" if compact else "收集种子", lambda: on_collect(gid),
             "下载并保存该画廊的 .torrent"),
            ("下载" if compact else "加入下载", lambda: on_download(gid),
             "加入 qBittorrent 下载队列"),
            ("EH" if compact else "打开 EH", lambda: on_open(gid),
             "在浏览器中打开画廊页"),
        ]
        if on_thunder is not None:
            items.append(("迅雷", lambda: on_thunder(gid),
                          "发送到迅雷“新建任务”窗口"))
    for text, fn, tip in items:
        b = QPushButton(text)
        b.setToolTip(tip)
        b.setFixedHeight(22 if compact else 24)
        b.clicked.connect(fn)
        box.addWidget(b)
    box.addStretch(1)
    return box


class GalleryRow(QFrame):
    def __init__(self, data, service, thumbs: ThumbCache,
                 on_collect, on_download, on_open, mode: str = "compact",
                 action_mode: str = "gallery", on_secondary=None, on_thunder=None,
                 on_nontorrent=None):
        super().__init__()
        self.data = data
        self.thumbs = thumbs
        self.thumb: QLabel | None = None
        self.setObjectName("galleryRow")
        self.setFrameShape(QFrame.NoFrame)
        root = QHBoxLayout(self)
        root.setSpacing(8)

        if mode == "minimal" or mode == "minimal_watch":
            root.setContentsMargins(8, 3, 8, 3)
            self.setMinimumHeight(36)
            root.addWidget(_badge(data.get("category") or "Misc", 58, 24), 0, Qt.AlignVCenter)
            body = QVBoxLayout()
            body.setSpacing(1)
            body.addWidget(_title(data, 13, True))
            body.addWidget(_meta(data, compact=True))
            if mode == "minimal_watch":
                tags = _tags(data, service, limit=6, watched_only=True)
                if tags.text():
                    body.addWidget(tags)
            root.addLayout(body, 1)
            root.addLayout(_actions(data, on_collect, on_download, on_open, compact=True, action_mode=action_mode, on_secondary=on_secondary, on_thunder=on_thunder, on_nontorrent=on_nontorrent))
            return

        if mode == "expanded":
            root.setContentsMargins(8, 7, 8, 7)
            self.setMinimumHeight(176)
            root.addWidget(_badge(data.get("category") or "Misc", 72, 54), 0, Qt.AlignTop)
            self.thumb = QLabel("加载中")
            self.thumb.setFixedSize(112, 156)
            root.addWidget(self.thumb, 0, Qt.AlignTop)
            body = QVBoxLayout()
            body.setSpacing(3)
            body.setSizeConstraint(QLayout.SetMinimumSize)
            body.addWidget(_title(data, 14, True))
            body.addWidget(_meta(data))
            body.addWidget(_tags(data, service, 8))
            body.addLayout(_actions(data, on_collect, on_download, on_open, action_mode=action_mode, on_secondary=on_secondary, on_thunder=on_thunder, on_nontorrent=on_nontorrent))
            root.addLayout(body, 1)
        else:  # compact + tags
            root.setContentsMargins(7, 5, 7, 5)
            self.setMinimumHeight(92)
            root.addWidget(_badge(data.get("category") or "Misc", 58, 38), 0, Qt.AlignTop)
            self.thumb = QLabel("加载中")
            self.thumb.setFixedSize(64, 88)
            root.addWidget(self.thumb, 0, Qt.AlignTop)
            body = QVBoxLayout()
            body.setSpacing(2)
            body.setSizeConstraint(QLayout.SetMinimumSize)
            body.addWidget(_title(data, 13, True))
            body.addWidget(_meta(data, compact=True))
            body.addWidget(_tags(data, service, 6))
            root.addLayout(body, 1)
            root.addLayout(_actions(data, on_collect, on_download, on_open, compact=True, action_mode=action_mode, on_secondary=on_secondary, on_thunder=on_thunder, on_nontorrent=on_nontorrent))

        if self.thumb is not None:
            self.thumb.setAlignment(Qt.AlignCenter)
            self.thumb.setStyleSheet(
                "background:#e8e4d6; border:1px solid #c9c1a8; color:#888;"
            )
            thumbs.get(int(data["gid"]), str(data.get("thumb") or ""), self._set_thumb)

    def _set_thumb(self, data: bytes) -> None:
        try:
            if self.thumb is None:
                return
            gid = int(self.data["gid"])
            pm = self.thumbs.pixmap(gid)
            if pm is None and data:
                pm = QPixmap()
                pm.loadFromData(data)
            if pm and not pm.isNull():
                self.thumb.setPixmap(
                    pm.scaled(self.thumb.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
                )
                self.thumb.setText("")
            else:
                self.thumb.setText("无封面")
        except RuntimeError:
            pass


class GalleryCard(QFrame):
    def __init__(self, data, service, thumbs: ThumbCache,
                 on_collect, on_download, on_open,
                 action_mode: str = "gallery", on_secondary=None, on_thunder=None,
                 on_nontorrent=None):
        super().__init__()
        self.data = data
        self.thumbs = thumbs
        self.setObjectName("galleryCard")
        self.setFrameShape(QFrame.NoFrame)
        self.setFixedSize(188, 336)
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(4)
        cat = data.get("category") or "Misc"
        bg, fg = CATEGORY_COLORS.get(cat, ("#607d8b", "#ffffff"))
        badge = QLabel(cat)
        badge.setFixedHeight(20)
        badge.setAlignment(Qt.AlignCenter)
        badge.setStyleSheet(f"background:{bg}; color:{fg}; border-radius:3px; font-size:11px;")
        head = QHBoxLayout()
        head.setSpacing(4)
        head.addWidget(badge, 1)
        if data.get("reason"):
            reason = {
                "NO_TORRENT": "无种",
                "TORRENT_DEAD": "死种",
                "TORRENT_STALE": "失效",
            }.get(str(data["reason"]), str(data["reason"]))
            r = QLabel(reason)
            r.setFixedHeight(20)
            r.setAlignment(Qt.AlignCenter)
            r.setStyleSheet(
                "background:#b26a00; color:#fff; border-radius:3px;"
                " padding:0 5px; font-size:11px;"
            )
            head.addWidget(r)
        root.addLayout(head)
        self.thumb = QLabel("加载中")
        self.thumb.setFixedSize(172, 228)
        self.thumb.setAlignment(Qt.AlignCenter)
        self.thumb.setStyleSheet("background:#e8e4d6; border:1px solid #c9c1a8; color:#888;")
        root.addWidget(self.thumb)
        title = _title(data, 12, True)
        title.setFixedHeight(36)
        root.addWidget(title)
        meta = _meta(data, compact=True)
        meta.setFixedHeight(30)
        root.addWidget(meta)
        tags = _tags(data, service, 3)
        tags.setFixedHeight(40)
        root.addWidget(tags)
        root.addStretch(1)
        root.addLayout(_actions(data, on_collect, on_download, on_open, compact=True, action_mode=action_mode, on_secondary=on_secondary, on_thunder=on_thunder, on_nontorrent=on_nontorrent))
        thumbs.get(int(data["gid"]), str(data.get("thumb") or ""), self._set_thumb)

    def _set_thumb(self, data: bytes) -> None:
        try:
            gid = int(self.data["gid"])
            pm = self.thumbs.pixmap(gid)
            if pm is None and data:
                pm = QPixmap()
                pm.loadFromData(data)
            if pm and not pm.isNull():
                self.thumb.setPixmap(
                    pm.scaled(self.thumb.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
                )
                self.thumb.setText("")
            else:
                self.thumb.setText("无封面")
        except RuntimeError:
            pass


class GalleryList(QScrollArea):
    MODES = {
        "最小化": "minimal",
        "最小化 + 关注标签": "minimal_watch",
        "紧凑 + 标签": "compact",
        "扩展": "expanded",
        "缩略图": "grid",
    }

    def __init__(self, service, thumbs: ThumbCache,
                 on_collect, on_download, on_open,
                 action_mode: str = "gallery", on_secondary=None, on_thunder=None,
                 on_nontorrent=None):
        super().__init__()
        self.service = service
        self.thumbs = thumbs
        self.on_collect = on_collect
        self.on_download = on_download
        self.on_open = on_open
        self.action_mode = action_mode
        self.on_secondary = on_secondary
        self.on_thunder = on_thunder
        self.on_nontorrent = on_nontorrent
        self.rows: list[dict[str, Any]] = []
        self.mode = "compact"
        # Rows are added in small batches so hundreds/thousands of results do
        # not freeze the GUI; the window can paint between batches.
        self._batch_size = 25
        self._render_gen = 0
        self._pending: list[dict[str, Any]] = []
        self._batch_index = 0
        self._render_layout = None
        self._render_mode = "compact"
        self._batch_timer = QTimer(self)
        self._batch_timer.setSingleShot(True)
        self._batch_timer.timeout.connect(self._render_next_batch)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._render()

    def set_mode(self, label: str) -> None:
        self.mode = self.MODES.get(label, "compact")
        self._render()

    def set_rows(self, rows: list[dict[str, Any]]) -> None:
        self.rows = list(rows)
        self._render()

    def _render(self) -> None:
        self._render_gen += 1
        self._batch_timer.stop()
        scroll_value = self.verticalScrollBar().value()
        old = self.takeWidget()
        if old is not None:
            old.deleteLater()
        inner = QWidget()
        if self.mode == "grid":
            layout = FlowLayout(inner, margin=6, hspacing=8, vspacing=8)
        else:
            layout = QVBoxLayout(inner)
            layout.setContentsMargins(6, 6, 6, 6)
            layout.setSpacing(4)
        self.setWidget(inner)
        self._render_layout = layout
        self._render_mode = self.mode
        self._pending = list(self.rows)
        self._batch_index = 0
        self._restore_scroll = scroll_value
        self._render_next_batch()

    def _make_row_widget(self, data: dict[str, Any]):
        if self._render_mode == "grid":
            return GalleryCard(
                data, self.service, self.thumbs,
                self.on_collect, self.on_download, self.on_open,
                action_mode=self.action_mode, on_secondary=self.on_secondary,
                on_thunder=self.on_thunder, on_nontorrent=self.on_nontorrent,
            )
        return GalleryRow(
            data, self.service, self.thumbs,
            self.on_collect, self.on_download, self.on_open,
            mode=self._render_mode, action_mode=self.action_mode,
            on_secondary=self.on_secondary, on_thunder=self.on_thunder,
            on_nontorrent=self.on_nontorrent,
        )

    def _render_next_batch(self) -> None:
        layout = self._render_layout
        if layout is None:
            return
        end = min(self._batch_index + self._batch_size, len(self._pending))
        try:
            for i in range(self._batch_index, end):
                layout.addWidget(self._make_row_widget(self._pending[i]))
        except RuntimeError:
            return  # list widget was closed while batches were pending
        self._batch_index = end
        if self._batch_index < len(self._pending):
            self._batch_timer.start(0)
            return
        if self._render_mode != "grid":
            layout.addStretch(1)
        pos = getattr(self, "_restore_scroll", 0)
        if pos:
            QTimer.singleShot(0, lambda p=pos: self._restore_scroll_pos(p))

    def _restore_scroll_pos(self, pos: int) -> None:
        try:
            bar = self.verticalScrollBar()
            bar.setValue(min(pos, bar.maximum()))
        except RuntimeError:
            pass
