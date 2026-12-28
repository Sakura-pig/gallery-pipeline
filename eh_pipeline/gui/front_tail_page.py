# -*- coding: utf-8 -*-
"""首尾图片处理: show first/last N images of each pending folder.

Deleting a thumbnail moves the file to a recoverable per-folder trash; the
folder row keeps a "恢复已删除 (N)" button.  Every action refreshes the view
immediately.

Large batches: scanning runs in a worker thread, thumbnails decode
asynchronously in a small thread pool, and delete/restore only rebuild the
affected folder row (never re-scan every folder).
"""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import Qt, QThreadPool
from PySide6.QtGui import QFontMetrics, QImage, QImageReader, QPixmap
from PySide6.QtWidgets import (
    QComboBox, QFrame, QHBoxLayout, QLabel, QMessageBox, QPushButton,
    QScrollArea, QSizePolicy, QSpinBox, QToolButton, QVBoxLayout, QWidget,
)

from ..config import Config
from ..organizer.archive_ops import list_folders
from ..organizer.front_tail import TrashStore, list_folder_images, select_head_tail
from .ui_theme import hint, page_banner, vsep
from .workers import Worker

THUMB_SIZES = [
    ("medium", "中缩略图（约 110×150）", 110, 150),
    ("large", "大缩略图（约 156×212，推荐）", 156, 212),
    ("xlarge", "超大缩略图（约 208×280）", 208, 280),
]
DEFAULT_THUMB = "large"
_PIX_CACHE_LIMIT = 600


def _thumb_spec(name: str) -> tuple[str, str, int, int]:
    for spec in THUMB_SIZES:
        if spec[0] == name:
            return spec
    for spec in THUMB_SIZES:
        if spec[0] == DEFAULT_THUMB:
            return spec
    return THUMB_SIZES[1]


def load_thumbnail_image(path: str | Path, width: int, height: int) -> QImage:
    """Decode an image at thumbnail size (thread-safe QImage, no full bitmap kept)."""
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    size = reader.size()
    if size.isValid():
        scaled = size.scaled(width, height, Qt.AspectRatioMode.KeepAspectRatio)
        reader.setScaledSize(scaled)
    return reader.read()


def load_thumbnail(path: Path, width: int, height: int) -> QPixmap:
    """Synchronous convenience helper (GUI thread); workers use QImage."""
    image = load_thumbnail_image(path, width, height)
    return QPixmap() if image.isNull() else QPixmap.fromImage(image)


class ThumbTile(QFrame):
    """One large thumbnail with a top-right delete button."""

    def __init__(self, page: "FrontTailPage", folder: Path, image: Path,
                 rel_text: str, thumb_w: int, thumb_h: int, parent=None):
        super().__init__(parent)
        self.page = page
        self.folder = folder
        self.image = image
        self.thumb_w = thumb_w
        self.thumb_h = thumb_h
        self.setObjectName("thumbTile")
        self.setStyleSheet(
            "QFrame#thumbTile { background:#fffdf5; border:1px solid #c9c1a8;"
            " border-radius:4px; }"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(5, 5, 5, 4)
        layout.setSpacing(3)
        self.image_label = QLabel("加载中…")
        self.image_label.setFixedSize(thumb_w, thumb_h)
        self.image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image_label.setStyleSheet("background:#e8e4d6; color:#888;")
        self.image_label.setToolTip(str(image))
        layout.addWidget(self.image_label)
        metrics = QFontMetrics(self.font())
        short = metrics.elidedText(rel_text, Qt.TextElideMode.ElideMiddle, thumb_w)
        self.name_label = QLabel(short)
        self.name_label.setFixedWidth(thumb_w)
        self.name_label.setToolTip(rel_text)
        self.name_label.setStyleSheet("color:#5a4a2f; font-size:11px;")
        layout.addWidget(self.name_label)
        # Delete button overlaid on the top-right corner of the thumbnail.
        self.delete_btn = QToolButton(self.image_label)
        self.delete_btn.setText("✕")
        self.delete_btn.setToolTip("从文件夹中移除此图片（可在文件夹行恢复）")
        self.delete_btn.setFixedSize(24, 24)
        self.delete_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.delete_btn.setStyleSheet(
            "QToolButton { background:#b3261e; color:#fff; border:1px solid #7a1712;"
            " border-radius:12px; font-weight:bold; padding:0; }"
            "QToolButton:hover { background:#d32f2f; }"
        )
        self.delete_btn.move(thumb_w - 24 - 3, 3)
        self.delete_btn.raise_()
        self.delete_btn.clicked.connect(self._delete_clicked)
        # Thumbnail decoding is asynchronous; cached pixmaps are reused at once.
        key = page.thumb_key(image, thumb_w, thumb_h)
        cached = page.pix_cache.get(key)
        if cached is not None and not cached.isNull():
            self.set_pixmap(cached)
        else:
            page.request_thumbnail(self, key)

    def set_pixmap(self, pixmap: QPixmap) -> None:
        try:
            self.image_label.setPixmap(pixmap)
            self.image_label.setText("")
        except RuntimeError:
            pass  # tile was rebuilt while the thumbnail was decoding

    def set_unavailable(self) -> None:
        try:
            self.image_label.setText("无法预览")
        except RuntimeError:
            pass

    def _delete_clicked(self) -> None:
        self.page.delete_image(self.folder, self.image)


class FolderRow(QFrame):
    """One pending folder: header + restore button + head/tail thumbnails."""

    def __init__(self, page: "FrontTailPage", folder: Path, per_side: int,
                 thumb_w: int, thumb_h: int, parent=None,
                 images: list[Path] | None = None,
                 deleted: int | None = None):
        super().__init__(parent)
        self.page = page
        self.folder = folder
        self.per_side = per_side
        self.tiles: list[ThumbTile] = []
        self.setObjectName("folderRow")
        self.setStyleSheet(
            "QFrame#folderRow { background:#f8f5ea; border:1px solid #d6cfb8;"
            " border-radius:5px; }"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 8)
        layout.setSpacing(5)

        if images is None:
            images = list_folder_images(folder)
        if deleted is None:
            deleted = page.trash.count_deleted(folder)
        self.images = list(images)
        self.deleted_count = int(deleted)
        head, tail = select_head_tail(self.images, per_side)
        self.head, self.tail = head, tail

        header = QHBoxLayout()
        header.setSpacing(8)
        name = QLabel(folder.name)
        name.setStyleSheet("font-weight:bold; font-size:13px; color:#3f331f;")
        name.setToolTip(str(folder))
        name.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        header.addWidget(name, 1)
        stats = QLabel(f"共 {len(self.images)} 张图 · 每端显示 {per_side} 张")
        stats.setStyleSheet("color:#6b5d3e;")
        header.addWidget(stats)
        if deleted:
            badge = QLabel(f"已移出 {deleted} 张")
            badge.setStyleSheet("color:#b3261e; font-weight:bold;")
            header.addWidget(badge)
        self.restore_btn = QPushButton(f"恢复已删除 ({deleted})")
        self.restore_btn.setEnabled(deleted > 0)
        self.restore_btn.setToolTip("把该文件夹移出的图片全部移回原位置")
        self.restore_btn.clicked.connect(lambda: page.restore_folder(folder))
        header.addWidget(self.restore_btn)
        open_btn = QPushButton("打开文件夹")
        open_btn.setToolTip("在资源管理器中打开该文件夹")
        open_btn.clicked.connect(lambda: page.open_folder(folder))
        header.addWidget(open_btn)
        layout.addLayout(header)

        if not self.images:
            layout.addWidget(hint("文件夹内没有可预览的图片（jpg/png/webp/gif）。"))
            return
        # Head and tail columns side by side to halve the vertical height.
        columns = QHBoxLayout()
        columns.setSpacing(10)
        self.head_section = self._make_section(
            f"首 {len(head)} 张", head, thumb_w, thumb_h
        )
        columns.addWidget(self.head_section)
        if tail:
            columns.addWidget(vsep())
            self.tail_section = self._make_section(
                f"尾 {len(tail)} 张", tail, thumb_w, thumb_h
            )
            columns.addWidget(self.tail_section)
        else:
            self.tail_section = None
        columns.addStretch(1)
        layout.addLayout(columns)
        if len(self.images) > len(head) + len(tail):
            note = hint(
                f"中间还有 {len(self.images) - len(head) - len(tail)} 张未显示；"
                "调大“每端显示”可查看更多。"
            )
            layout.addWidget(note)

    def _make_section(self, title: str, files: list[Path],
                      thumb_w: int, thumb_h: int) -> QWidget:
        box = QWidget()
        box.setObjectName("frontTailSection")
        vbox = QVBoxLayout(box)
        vbox.setContentsMargins(0, 0, 0, 0)
        vbox.setSpacing(4)
        label = QLabel(title)
        label.setStyleSheet("color:#5a4a2f; font-weight:bold;")
        vbox.addWidget(label)
        strip = QHBoxLayout()
        strip.setSpacing(8)
        for image in files:
            try:
                rel = image.relative_to(self.folder).as_posix()
            except ValueError:
                rel = image.name
            tile = ThumbTile(self.page, self.folder, image, rel, thumb_w, thumb_h)
            self.tiles.append(tile)
            strip.addWidget(tile)
        strip.addStretch(1)
        vbox.addLayout(strip)
        return box


class FrontTailPage(QWidget):
    def __init__(self, cfg: Config, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.trash = TrashStore(cfg.path("app.data_dir") / "trash" / "front_tail")
        self.rows: list[FolderRow] = []
        self._scans: set[Worker] = set()
        self._thumbs: set[Worker] = set()
        self._scan_generation = 0
        self._thumb_waiters: dict[tuple, list[ThumbTile]] = {}
        self._thumb_inflight: set[tuple] = set()
        self._thumb_failed: set[tuple] = set()
        self.pix_cache: dict[tuple, QPixmap] = {}
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(2)
        self.thumb_pool = QThreadPool(self)
        self.thumb_pool.setMaxThreadCount(4)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        layout.addWidget(page_banner(
            "首尾图片处理",
            "把待处理区每个文件夹的首尾各若干张图片以大缩略图显示；点缩略图右上角的 ✕ 可把不需要的页面移出，"
            "文件夹行右侧的“恢复已删除”可随时找回。移出的文件不进 ZIP 包。",
        ))

        bar = QHBoxLayout()
        bar.setSpacing(6)
        refresh = QPushButton("刷新")
        refresh.setToolTip("重新扫描待处理目录并刷新缩略图")
        refresh.clicked.connect(self.refresh)
        bar.addWidget(refresh)
        bar.addWidget(QLabel("每端显示"))
        self.per_side_spin = QSpinBox()
        self.per_side_spin.setRange(1, 12)
        self.per_side_spin.setValue(self._cfg_per_side())
        self.per_side_spin.setToolTip("首部和尾部各显示多少张（图片少时自动去重）")
        bar.addWidget(self.per_side_spin)
        bar.addWidget(QLabel("缩略图"))
        self.thumb_combo = QComboBox()
        for key, label, _w, _h in THUMB_SIZES:
            self.thumb_combo.addItem(label, key)
        idx = self.thumb_combo.findData(self._cfg_thumb())
        self.thumb_combo.setCurrentIndex(idx if idx >= 0 else 1)
        self.thumb_combo.setToolTip("缩略图尺寸；默认大图，保证看得清内容")
        bar.addWidget(self.thumb_combo)
        bar.addStretch(1)
        layout.addLayout(bar)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._inner = QWidget()
        self._rows_layout = QVBoxLayout(self._inner)
        self._rows_layout.setContentsMargins(2, 2, 2, 2)
        self._rows_layout.setSpacing(8)
        self.scroll.setWidget(self._inner)
        layout.addWidget(self.scroll, 1)

        self.status = QLabel("切换到本页时加载待处理文件夹。")
        self.status.setStyleSheet("color:#6b5d3e;")
        layout.addWidget(self.status)

        self.per_side_spin.valueChanged.connect(self._on_prefs_changed)
        self.thumb_combo.currentIndexChanged.connect(self._on_prefs_changed)
        # Lazy: do NOT scan/decode in the constructor so app startup stays fast.

    # ------------------------------------------------------------ preferences
    def _cfg_per_side(self) -> int:
        try:
            return max(1, min(12, int(self.cfg.get("front_tail.per_side", 3))))
        except (TypeError, ValueError):
            return 3

    def _cfg_thumb(self) -> str:
        value = str(self.cfg.get("front_tail.thumb_size", DEFAULT_THUMB))
        return value if any(s[0] == value for s in THUMB_SIZES) else DEFAULT_THUMB

    def _on_prefs_changed(self, *_args) -> None:
        self.cfg.raw.setdefault("front_tail", {})["per_side"] = self.per_side_spin.value()
        self.cfg.raw["front_tail"]["thumb_size"] = self.thumb_combo.currentData()
        try:
            self.cfg.save()
        except Exception:  # noqa: BLE001 - preference save must not block viewing
            pass
        self.refresh()

    # ------------------------------------------------------------ thumbnails
    @staticmethod
    def thumb_key(image: Path, width: int, height: int) -> tuple:
        try:
            mtime = image.stat().st_mtime_ns
        except OSError:
            mtime = 0
        return (str(image), mtime, int(width), int(height))

    def request_thumbnail(self, tile: ThumbTile, key: tuple) -> None:
        if key in self._thumb_failed:
            tile.set_unavailable()
            return
        if key in self.pix_cache:
            tile.set_pixmap(self.pix_cache[key])
            return
        if key in self._thumb_inflight:
            self._thumb_waiters.setdefault(key, []).append(tile)
            return
        self._thumb_inflight.add(key)
        self._thumb_waiters[key] = [tile]
        worker = Worker(load_thumbnail_image, tile.image, tile.thumb_w, tile.thumb_h)
        self._thumbs.add(worker)

        def done(image, w=worker, k=key):
            self._thumbs.discard(w)
            self._thumb_inflight.discard(k)
            waiters = self._thumb_waiters.pop(k, [])
            if not isinstance(image, QImage) or image.isNull():
                self._thumb_failed.add(k)
                for t in waiters:
                    t.set_unavailable()
                return
            pixmap = QPixmap.fromImage(image)
            if len(self.pix_cache) >= _PIX_CACHE_LIMIT:
                self.pix_cache.clear()
            self.pix_cache[k] = pixmap
            for t in waiters:
                t.set_pixmap(pixmap)

        def failed(_msg, w=worker, k=key):
            self._thumbs.discard(w)
            self._thumb_inflight.discard(k)
            self._thumb_failed.add(k)
            for t in self._thumb_waiters.pop(k, []):
                t.set_unavailable()

        worker.signals.done.connect(done)
        worker.signals.error.connect(failed)
        self.thumb_pool.start(worker)

    # ---------------------------------------------------------------- display
    def refresh(self) -> None:
        """Rescan folders in a worker thread; never blocks the GUI."""
        self._scan_generation += 1
        generation = self._scan_generation
        self.status.setText("正在扫描待处理文件夹…")
        work = self.cfg.path("archive_processing.work_dir")

        def scan():
            folders = []
            if work.is_dir():
                folders = [f for f in list_folders(work) if not f.name.startswith(".")]
            models = []
            for folder in folders:
                try:
                    images = list_folder_images(folder)
                except OSError:
                    images = []
                try:
                    deleted = self.trash.count_deleted(folder)
                except OSError:
                    deleted = 0
                models.append((folder, images, deleted))
            return models

        worker = Worker(scan)
        self._scans.add(worker)
        worker.signals.done.connect(
            lambda models, w=worker, g=generation: self._scan_done(w, g, models)
        )
        worker.signals.error.connect(lambda msg, w=worker: self._scan_error(w, msg))
        self.pool.start(worker)

    def _scan_error(self, worker: Worker, message: str) -> None:
        self._scans.discard(worker)
        self.status.setText("扫描失败：" + message.splitlines()[0][:120])

    def _scan_done(self, worker: Worker, generation: int, models: list) -> None:
        self._scans.discard(worker)
        if generation != self._scan_generation:
            return  # a newer refresh superseded this scan
        self._render_models(models)

    def _clear_rows(self) -> None:
        while self._rows_layout.count():
            item = self._rows_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self.rows = []

    def _render_models(self, models: list) -> None:
        self._inner.setUpdatesEnabled(False)
        self._clear_rows()
        per_side = self.per_side_spin.value()
        _key, _label, tw, th = _thumb_spec(self.thumb_combo.currentData())
        if not models:
            work = self.cfg.path("archive_processing.work_dir")
            empty = QLabel(f"待处理目录为空：{work}\n先到“解压/打包”页把下载的压缩包解压到这里。")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setStyleSheet("color:#8a7b56; padding:40px;")
            empty.setWordWrap(True)
            self._rows_layout.addWidget(empty)
            self._rows_layout.addStretch(1)
            self._inner.setUpdatesEnabled(True)
            self.status.setText("待处理文件夹 0 个")
            return
        for folder, images, deleted in models:
            row = FolderRow(self, folder, per_side, tw, th,
                            images=images, deleted=deleted)
            self.rows.append(row)
            self._rows_layout.addWidget(row)
        self._rows_layout.addStretch(1)
        self._inner.setUpdatesEnabled(True)
        self._update_status()

    def _update_status(self) -> None:
        total_images = sum(len(r.images) for r in self.rows)
        total_deleted = sum(r.deleted_count for r in self.rows)
        self.status.setText(
            f"待处理文件夹 {len(self.rows)} 个 · 图片 {total_images} 张 · "
            f"已移出 {total_deleted} 张（可恢复）"
        )

    def _replace_row(self, old_row: FolderRow, images: list[Path], deleted: int) -> None:
        """Rebuild only one folder row after delete/restore (no full rescan)."""
        try:
            idx = self.rows.index(old_row)
        except ValueError:
            self.refresh()
            return
        per_side = self.per_side_spin.value()
        _key, _label, tw, th = _thumb_spec(self.thumb_combo.currentData())
        new_row = FolderRow(self, old_row.folder, per_side, tw, th,
                            images=images, deleted=deleted)
        self.rows[idx] = new_row
        self._rows_layout.insertWidget(idx, new_row)
        old_row.hide()
        old_row.setParent(None)
        old_row.deleteLater()
        self._update_status()
        if idx < 0 or idx >= len(self.rows):
            self.refresh()

    # ---------------------------------------------------------------- actions
    def delete_image(self, folder: Path, image: Path) -> None:
        try:
            self.trash.delete(folder, image)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "移出图片", str(exc))
            return
        row = next((r for r in self.rows if r.folder == folder), None)
        if row is None:
            self.refresh()
        else:
            target = image.resolve() if hasattr(image, "resolve") else image
            remaining = [p for p in row.images if p != target]
            deleted = self.trash.count_deleted(folder)
            self._replace_row(row, remaining, deleted)
        self.status.setText(f"已移出：{image.name}（可在文件夹行“恢复已删除”找回）")

    def restore_folder(self, folder: Path) -> None:
        restored, errors = self.trash.restore_all(folder)
        row = next((r for r in self.rows if r.folder == folder), None)
        if row is None:
            self.refresh()
        else:
            images = list_folder_images(folder)
            deleted = self.trash.count_deleted(folder)
            self._replace_row(row, images, deleted)
        if errors:
            QMessageBox.warning(
                self, "恢复已删除",
                f"已恢复 {restored} 张，{len(errors)} 张未能恢复（不会覆盖已有文件）：\n"
                + "\n".join(errors[:10]),
            )
        else:
            self.status.setText(f"已恢复 {restored} 张图片到 {folder.name}")

    def open_folder(self, folder: Path) -> None:
        try:
            if folder.is_dir():
                os.startfile(str(folder))  # noqa: S606
            else:
                QMessageBox.information(self, "打开文件夹", f"目录不存在：{folder}")
        except OSError as exc:
            QMessageBox.warning(self, "打开文件夹", str(exc))

    def shutdown(self) -> None:
        """Best-effort wait for background thumbnail/scan jobs on app close."""
        self.pool.clear()
        self.thumb_pool.clear()
        self.pool.waitForDone(800)
        self.thumb_pool.waitForDone(800)
