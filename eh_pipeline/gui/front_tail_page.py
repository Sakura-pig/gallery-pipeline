# -*- coding: utf-8 -*-
"""首尾图片处理: show first/last N images of each pending folder.

Deleting a thumbnail moves the file to a recoverable per-folder trash; the
folder row keeps a "恢复已删除 (N)" button.  Every action refreshes the view
immediately.
"""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QFontMetrics, QImageReader, QPixmap
from PySide6.QtWidgets import (
    QComboBox, QFrame, QHBoxLayout, QLabel, QMessageBox, QPushButton,
    QScrollArea, QSizePolicy, QSpinBox, QToolButton, QVBoxLayout, QWidget,
)

from ..config import Config
from ..organizer.archive_ops import list_folders
from ..organizer.front_tail import TrashStore, list_folder_images, select_head_tail
from .ui_theme import hint, page_banner, vsep

THUMB_SIZES = [
    ("medium", "中缩略图（约 110×150）", 110, 150),
    ("large", "大缩略图（约 156×212，推荐）", 156, 212),
    ("xlarge", "超大缩略图（约 208×280）", 208, 280),
]
DEFAULT_THUMB = "large"


def _thumb_spec(name: str) -> tuple[str, str, int, int]:
    for spec in THUMB_SIZES:
        if spec[0] == name:
            return spec
    for spec in THUMB_SIZES:
        if spec[0] == DEFAULT_THUMB:
            return spec
    return THUMB_SIZES[1]


def load_thumbnail(path: Path, width: int, height: int) -> QPixmap:
    """Decode an image at thumbnail size (no full-size bitmap kept)."""
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    size = reader.size()
    if size.isValid():
        scaled = size.scaled(width, height, Qt.AspectRatioMode.KeepAspectRatio)
        reader.setScaledSize(scaled)
    image = reader.read()
    if image.isNull():
        return QPixmap()
    return QPixmap.fromImage(image)


class ThumbTile(QFrame):
    """One large thumbnail with a top-right delete button."""

    def __init__(self, page: "FrontTailPage", folder: Path, image: Path,
                 rel_text: str, thumb_w: int, thumb_h: int, parent=None):
        super().__init__(parent)
        self.page = page
        self.folder = folder
        self.image = image
        self.setObjectName("thumbTile")
        self.setStyleSheet(
            "QFrame#thumbTile { background:#fffdf5; border:1px solid #c9c1a8;"
            " border-radius:4px; }"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(5, 5, 5, 4)
        layout.setSpacing(3)
        self.image_label = QLabel("读取中…")
        self.image_label.setFixedSize(thumb_w, thumb_h)
        self.image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image_label.setStyleSheet("background:#e8e4d6; color:#888;")
        self.image_label.setToolTip(str(image))
        pixmap = load_thumbnail(image, thumb_w, thumb_h)
        if pixmap.isNull():
            self.image_label.setText("无法预览")
        else:
            self.image_label.setPixmap(pixmap)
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

    def _delete_clicked(self) -> None:
        self.page.delete_image(self.folder, self.image)


class FolderRow(QFrame):
    """One pending folder: header + restore button + head/tail thumbnails."""

    def __init__(self, page: "FrontTailPage", folder: Path, per_side: int,
                 thumb_w: int, thumb_h: int, parent=None):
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

        images = list_folder_images(folder)
        self.images = images
        head, tail = select_head_tail(images, per_side)
        self.head, self.tail = head, tail
        deleted = page.trash.count_deleted(folder)

        header = QHBoxLayout()
        header.setSpacing(8)
        name = QLabel(folder.name)
        name.setStyleSheet("font-weight:bold; font-size:13px; color:#3f331f;")
        name.setToolTip(str(folder))
        name.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        header.addWidget(name, 1)
        stats = QLabel(f"共 {len(images)} 张图 · 每端显示 {per_side} 张")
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

        if not images:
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
        if len(images) > len(head) + len(tail):
            note = hint(
                f"中间还有 {len(images) - len(head) - len(tail)} 张未显示；"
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

        self.status = QLabel("")
        self.status.setStyleSheet("color:#6b5d3e;")
        layout.addWidget(self.status)

        self.per_side_spin.valueChanged.connect(self._on_prefs_changed)
        self.thumb_combo.currentIndexChanged.connect(self._on_prefs_changed)
        self.refresh()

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

    # ---------------------------------------------------------------- display
    def refresh(self) -> None:
        work = self.cfg.path("archive_processing.work_dir")
        folders = list_folders(work) if work.is_dir() else []
        folders = [f for f in folders if not f.name.startswith(".")]
        bar = self.scroll.verticalScrollBar()
        scroll_pos = bar.value()
        while self._rows_layout.count():
            item = self._rows_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self.rows = []
        per_side = self.per_side_spin.value()
        _key, _label, tw, th = _thumb_spec(self.thumb_combo.currentData())
        total_images = 0
        total_deleted = 0
        if not folders:
            empty = QLabel(f"待处理目录为空：{work}\n先到“解压/打包”页把下载的压缩包解压到这里。")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setStyleSheet("color:#8a7b56; padding:40px;")
            empty.setWordWrap(True)
            self._rows_layout.addWidget(empty)
        for folder in folders:
            row = FolderRow(self, folder, per_side, tw, th)
            self.rows.append(row)
            self._rows_layout.addWidget(row)
            total_images += len(row.images)
            total_deleted += self.trash.count_deleted(folder)
        if folders:
            self._rows_layout.addStretch(1)
            self.status.setText(
                f"待处理文件夹 {len(folders)} 个 · 图片 {total_images} 张 · 已移出 {total_deleted} 张（可恢复）"
            )
        else:
            self._rows_layout.addStretch(1)
            self.status.setText("待处理文件夹 0 个")
        if scroll_pos:
            bar.setValue(min(scroll_pos, bar.maximum()))

    # ---------------------------------------------------------------- actions
    def delete_image(self, folder: Path, image: Path) -> None:
        try:
            self.trash.delete(folder, image)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "移出图片", str(exc))
            return
        self.refresh()
        self.status.setText(f"已移出：{image.name}（可在文件夹行“恢复已删除”找回）")

    def restore_folder(self, folder: Path) -> None:
        restored, errors = self.trash.restore_all(folder)
        self.refresh()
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
