# -*- coding: utf-8 -*-
"""Unified EH-style tag center with an automatic weight order.

Rows above the separator are download tags; rows below it are non-download
tags.  The displayed order is the weight: no manual weight entry.
"""
from __future__ import annotations

import copy
import re

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QDialogButtonBox, QGridLayout, QGroupBox,
    QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton,
    QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .rules import TagPicker
from .ui_theme import vsep

RAW = Qt.UserRole + 1
SEP = "__threshold__"
PRESET_COLORS = [
    ("默认", ""), ("黄", "#FFFB17"), ("红", "#E53935"),
    ("橙", "#FB8C00"), ("金", "#FFD600"), ("绿", "#43A047"),
    ("青", "#00ACC1"), ("蓝", "#1E88E5"), ("紫", "#8E24AA"),
    ("粉", "#EC407A"), ("棕", "#8D6E63"), ("灰", "#757575"),
    ("黑", "#000000"), ("白", "#FFFFFF"),
]


def normalize_color(text: str) -> str:
    value = str(text or "").strip()
    if not value:
        return ""
    if not value.startswith("#"):
        value = "#" + value
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
        return ""
    return value.upper()


class ColorPickerDialog(QDialog):
    def __init__(self, current: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle("选择标签颜色")
        self.resize(420, 300)
        self.selected_color = normalize_color(current)
        layout = QVBoxLayout(self)
        grid = QGridLayout()
        for i, (name, color) in enumerate(PRESET_COLORS):
            btn = QPushButton(name)
            btn.setMinimumHeight(34)
            btn.setToolTip(color or "使用标签命名空间默认颜色")
            if color:
                btn.setStyleSheet(
                    f"background:{color}; color:{'#111' if QColor(color).lightness() > 140 else '#fff'};"
                    " border:1px solid #9a8f73; border-radius:3px;"
                )
            btn.clicked.connect(lambda _=False, c=color: self._choose(c))
            grid.addWidget(btn, i // 5, i % 5)
        layout.addLayout(grid)
        row = QHBoxLayout()
        row.addWidget(QLabel("自定义颜色码"))
        self.hex = QLineEdit(self.selected_color)
        self.hex.setPlaceholderText("#RRGGBB")
        row.addWidget(self.hex, 1)
        self.preview = QLabel("预览")
        self.preview.setFixedSize(72, 26)
        row.addWidget(self.preview)
        layout.addLayout(row)
        clear = QPushButton("清除颜色（用默认）")
        clear.clicked.connect(lambda: self._choose(""))
        layout.addWidget(clear)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("确定")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._choose(self.selected_color)

    def _choose(self, color: str) -> None:
        color = normalize_color(color)
        self.hex.setText(color)
        self._preview(color)

    def _preview(self, color: str) -> None:
        if color:
            self.preview.setStyleSheet(
                f"background:{color}; border:1px solid #777; border-radius:3px;"
            )
            self.preview.setText("")
        else:
            self.preview.setStyleSheet(
                "background:#e8e4d6; border:1px dashed #777; border-radius:3px;"
            )
            self.preview.setText("默认")

    def accept(self) -> None:
        value = self.hex.text().strip()
        color = normalize_color(value)
        if value and not color:
            QMessageBox.warning(self, "颜色", "请输入 #RRGGBB 格式的颜色码")
            return
        self.selected_color = color
        super().accept()


class TagCenterDialog(QDialog):
    def __init__(self, service, parent=None):
        super().__init__(parent)
        self.service = service
        self.saved = False
        self._loading = False
        self.rows: list[dict] = []
        self.cutoff = 0
        self.sep_row = -1
        self.setWindowTitle("标签中心")
        self.resize(1080, 760)
        self.setStyleSheet(
            "QTableWidget { font-size:11pt; background:#fffdf4; alternate-background-color:#f7f3e5; } "
            "QTableWidget::item { padding:6px; } "
            "QTableWidget::item:selected { background:#cfe3ff; color:#111111; } "
            "QHeaderView::section { padding:6px; font-weight:bold; background:#e8e0c8; } "
            "QPlainTextEdit { font-size:11pt; background:#fffdf4; border:1px solid #b9ad8d; padding:6px; } "
            "QPushButton { min-height:26px; padding:2px 8px; }"
        )
        layout = QVBoxLayout(self)
        tip = QLabel(
            "标签按显示顺序排列；分隔线以上=下载标签，以下=不下载标签。"
            "权重只用于显示排序，不参与下载计算。"
        )
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#5a4a2f; padding:2px;")
        layout.addWidget(tip)

        top = QHBoxLayout()
        top.setSpacing(6)
        add = QPushButton("添加标签")
        add.setToolTip("从标签库选择并加入列表")
        add.clicked.connect(self.add)
        remove = QPushButton("删除选中")
        remove.setToolTip("从列表移除选中标签")
        remove.clicked.connect(self.remove)
        up = QPushButton("上移")
        up.setToolTip("提高显示排序")
        up.clicked.connect(lambda: self.move_selected(-1))
        down = QPushButton("下移")
        down.setToolTip("降低显示排序")
        down.clicked.connect(lambda: self.move_selected(1))
        download = QPushButton("设为下载")
        download.setToolTip("移到分隔线以上（下载标签）")
        download.clicked.connect(lambda: self.set_selected_side(True))
        nodownload = QPushButton("设为不下载")
        nodownload.setToolTip("移到分隔线以下（不下载标签）")
        nodownload.clicked.connect(lambda: self.set_selected_side(False))
        color = QPushButton("设置颜色")
        color.setToolTip("预设色或自定义 #RRGGBB")
        color.clicked.connect(self.set_selected_color)
        for b in (add, remove, None, up, down, None, download, nodownload, None, color):
            if b is None:
                top.addWidget(vsep())
            else:
                b.setMinimumHeight(28)
                top.addWidget(b)
        top.addStretch(1)
        layout.addLayout(top)

        split = QSplitter(Qt.Horizontal)
        left = QWidget()
        left_layout = QVBoxLayout(left)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["标签", "关注", "隐藏", "颜色"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked
            | QAbstractItemView.EditTrigger.EditKeyPressed
        )
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.setColumnWidth(0, 420)
        self.table.setColumnWidth(1, 60)
        self.table.setColumnWidth(2, 60)
        self.table.setColumnWidth(3, 110)
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.cellDoubleClicked.connect(self._on_cell_double_clicked)
        left_layout.addWidget(self.table, 1)
        left_layout.addWidget(QLabel("提示：拖动不可用，使用“上移/下移/设为下载/设为不下载”。"))
        split.addWidget(left)

        right = QGroupBox("排除上传者")
        right_layout = QVBoxLayout(right)
        label = QLabel("每行一个用户名；优先于所有标签规则。")
        label.setWordWrap(True)
        right_layout.addWidget(label)
        self.exclude_uploaders = QPlainTextEdit()
        values = (service.filters_cfg or {}).get("exclude_uploaders") or []
        if isinstance(values, list):
            self.exclude_uploaders.setPlainText("\n".join(str(v) for v in values))
        right_layout.addWidget(self.exclude_uploaders, 1)
        split.addWidget(right)
        split.setSizes([780, 280])
        layout.addWidget(split, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Close)
        buttons.button(QDialogButtonBox.Save).setText("保存全部")
        buttons.button(QDialogButtonBox.Close).setText("关闭")
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.reload()

    def reload(self) -> None:
        self._loading = True
        prefs = sorted(
            self.service.mytags.prefs.values(),
            key=lambda p: (-p.weight, p.tag.casefold()),
        )
        self.rows = [
            {"tag": p.tag, "watch": p.watch, "hide": p.hide, "color": p.color}
            for p in prefs
        ]
        index_cfg = self.service.cfg.get("mytags.threshold_index")
        if isinstance(index_cfg, int) and 0 <= index_cfg <= len(self.rows):
            self.cutoff = index_cfg
        else:
            self.cutoff = sum(1 for p in prefs if p.weight > 0)
        self._render()
        self._loading = False

    def _render(self) -> None:
        self.table.setUpdatesEnabled(False)
        try:
            self.table.clearSpans()
            self.table.setRowCount(len(self.rows) + 1)
            tag_i = 0
            for row_i in range(len(self.rows) + 1):
                if row_i == self.cutoff:
                    self._render_separator(row_i)
                    self.sep_row = row_i
                    continue
                if tag_i >= len(self.rows):
                    break
                self._render_tag(row_i, self.rows[tag_i])
                tag_i += 1
        finally:
            self.table.setUpdatesEnabled(True)

    def _render_separator(self, row: int) -> None:
        item = QTableWidgetItem("────────  下载分隔线：以上下载 / 以下不下载  ────────")
        item.setFlags(Qt.ItemFlag.NoItemFlags)
        item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        item.setBackground(QBrush(QColor("#d9d3bf")))
        item.setForeground(QBrush(QColor("#5a4a2f")))
        self.table.setItem(row, 0, item)
        self.table.setSpan(row, 0, 1, 4)
        self.table.setRowHeight(row, 30)

    def _render_tag(self, row: int, data: dict) -> None:
        tag = data["tag"]
        name, default_color, tip = self.service.tag_display(tag)
        item = QTableWidgetItem(name)
        item.setData(RAW, tag)
        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
        item.setToolTip(f"{tag}\n{tip}")
        color = QColor(data.get("color") or default_color)
        if color.isValid():
            item.setBackground(QBrush(color))
            item.setForeground(QBrush(QColor("#111111" if color.lightness() > 140 else "#ffffff")))
        self.table.setItem(row, 0, item)
        watch = QTableWidgetItem()
        watch.setCheckState(Qt.CheckState.Checked if data["watch"] else Qt.CheckState.Unchecked)
        watch.setToolTip("关注：列表高亮")
        self.table.setItem(row, 1, watch)
        hide = QTableWidgetItem()
        hide.setCheckState(Qt.CheckState.Checked if data["hide"] else Qt.CheckState.Unchecked)
        hide.setToolTip("隐藏：硬过滤")
        self.table.setItem(row, 2, hide)
        color_value = data.get("color") or ""
        color_item = QTableWidgetItem(color_value or "默认")
        color_item.setData(RAW, color_value)
        color_item.setFlags(color_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
        color_item.setToolTip("双击此单元格或使用顶部“设置颜色”")
        if color_value:
            qc = QColor(color_value)
            if qc.isValid():
                color_item.setBackground(QBrush(qc))
                color_item.setForeground(QBrush(QColor("#111111" if qc.lightness() > 140 else "#ffffff")))
        self.table.setItem(row, 3, color_item)

    def _tag_row(self, row: int) -> int | None:
        item = self.table.item(row, 0)
        if item is None or item.data(RAW) is None:
            return None
        return row

    def _selected_tag_row(self) -> int | None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return None
        return self._tag_row(rows[0].row())

    def _sync_rows(self) -> None:
        new_rows = []
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is None or item.data(RAW) is None:
                continue
            tag = str(item.data(RAW))
            watch = self.table.item(row, 1).checkState() == Qt.CheckState.Checked
            hide = self.table.item(row, 2).checkState() == Qt.CheckState.Checked
            color_item = self.table.item(row, 3)
            color = str(color_item.data(RAW) or "") if color_item else ""
            color = normalize_color(color)
            new_rows.append({"tag": tag, "watch": watch, "hide": hide, "color": color})
        self.rows = new_rows

    def move_selected(self, delta: int) -> None:
        row = self._selected_tag_row()
        if row is None:
            return
        self._sync_rows()
        tag = self.table.item(row, 0).data(RAW)
        idx = next(i for i, x in enumerate(self.rows) if x["tag"] == tag)
        new = idx + delta
        if not (0 <= new < len(self.rows)):
            return
        self.rows[idx], self.rows[new] = self.rows[new], self.rows[idx]
        # Keep the separator at the same count of tags above it.
        self._render()
        self._select_tag(tag)

    def set_selected_side(self, download: bool) -> None:
        row = self._selected_tag_row()
        if row is None:
            return
        self._sync_rows()
        tag = self.table.item(row, 0).data(RAW)
        idx = next(i for i, x in enumerate(self.rows) if x["tag"] == tag)
        item = self.rows.pop(idx)
        if download:
            self.cutoff = min(self.cutoff, len(self.rows))
            self.rows.insert(self.cutoff, item)
            self.cutoff += 1
        else:
            self.rows.insert(self.cutoff, item)
        self._render()
        self._select_tag(tag)

    def set_selected_color(self) -> None:
        row = self._selected_tag_row()
        if row is None:
            QMessageBox.information(self, "颜色", "请先选择一个标签")
            return
        self._sync_rows()
        tag = self.table.item(row, 0).data(RAW)
        idx = next(i for i, x in enumerate(self.rows) if x["tag"] == tag)
        dlg = ColorPickerDialog(self.rows[idx].get("color") or "", self)
        if dlg.exec():
            self.rows[idx]["color"] = dlg.selected_color
            self._render()
            self._select_tag(tag)

    def _on_cell_double_clicked(self, row: int, column: int) -> None:
        if column == 3 and self._tag_row(row) is not None:
            self.table.selectRow(row)
            self.set_selected_color()

    def _select_tag(self, tag: str) -> None:
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item and item.data(RAW) == tag:
                self.table.selectRow(row)
                return

    def add(self) -> None:
        picker = TagPicker(self.service, self)
        if not (picker.exec() and picker.selected):
            return
        tag = picker.selected
        if any(x["tag"] == tag for x in self.rows):
            return
        self.rows.insert(self.cutoff, {"tag": tag, "watch": False, "hide": False, "color": ""})
        self.cutoff += 1
        self._render()
        self._select_tag(tag)

    def remove(self) -> None:
        row = self._selected_tag_row()
        if row is None:
            return
        self._sync_rows()
        tag = self.table.item(row, 0).data(RAW)
        idx = next(i for i, x in enumerate(self.rows) if x["tag"] == tag)
        if idx < self.cutoff:
            self.cutoff -= 1
        self.rows.pop(idx)
        self._render()

    def _uploaders(self) -> list[str]:
        raw = self.exclude_uploaders.toPlainText().replace("，", "\n").replace(",", "\n")
        seen, out = set(), []
        for line in raw.splitlines():
            name = line.strip()
            if name and name.casefold() not in seen:
                seen.add(name.casefold())
                out.append(name)
        return out

    def save(self) -> None:
        try:
            self._sync_rows()
            total = len(self.rows)
            items = []
            for i, row in enumerate(self.rows):
                if i < self.cutoff:
                    weight = total - i
                else:
                    weight = -(i - self.cutoff + 1)
                items.append({
                    "tag": row["tag"], "weight": weight,
                    "watch": row["watch"], "hide": row["hide"], "color": row["color"],
                })
            self.service.db.replace_tag_prefs(items)
            self.service.mytags.reload()
            self.service.mytags.threshold = 0
            self.service.cfg.raw.setdefault("mytags", {})["threshold"] = 0
            self.service.cfg.raw["mytags"]["threshold_index"] = self.cutoff
            data = copy.deepcopy(self.service.filters_cfg or {})
            data["exclude_uploaders"] = self._uploaders()
            self.service.set_filters(data)
            self.service.cfg.save()
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "保存失败", str(exc))
            return
        self.saved = True
        QMessageBox.information(self, "标签中心", "标签顺序、下载分隔线和排除上传者已保存。")
        self.accept()
