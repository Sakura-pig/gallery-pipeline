# -*- coding: utf-8 -*-
"""EH-style My Tags editor."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QDialogButtonBox, QHBoxLayout, QLabel,
    QMessageBox, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from .rules import TagPicker

RAW = Qt.UserRole + 1


class MyTagsDialog(QDialog):
    def __init__(self, service, parent=None, embedded: bool = False):
        super().__init__(parent)
        self.service = service
        self.embedded = embedded
        self.setWindowTitle("我的标签")
        self.resize(820, 600)
        layout = QVBoxLayout(self)
        tip = QLabel(
            f"权重范围 -99~99（默认 10）；关注=高亮，隐藏=硬过滤；"
            f"软过滤阈值 {service.mytags.threshold}（权重和低于阈值则隐藏）。"
        )
        tip.setWordWrap(True)
        layout.addWidget(tip)

        bar = QHBoxLayout()
        for text, fn in (("添加标签", self.add), ("删除", self.remove),
                         ("刷新", self.reload)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            bar.addWidget(b)
        bar.addStretch(1)
        layout.addLayout(bar)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["标签", "权重", "关注", "隐藏", "颜色"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked
            | QAbstractItemView.EditTrigger.EditKeyPressed
        )
        self.table.verticalHeader().setVisible(False)
        self.table.setColumnWidth(0, 360)
        self.table.setColumnWidth(1, 70)
        self.table.setColumnWidth(2, 60)
        self.table.setColumnWidth(3, 60)
        self.table.setColumnWidth(4, 100)
        layout.addWidget(self.table, 1)

        if not self.embedded:
            buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
            buttons.button(QDialogButtonBox.Save).setText("保存")
            buttons.button(QDialogButtonBox.Cancel).setText("取消")
            buttons.accepted.connect(self.save)
            buttons.rejected.connect(self.reject)
            layout.addWidget(buttons)
        self.reload()

    def _tag_item(self, tag: str) -> QTableWidgetItem:
        name, color, tip = self.service.tag_display(tag)
        item = QTableWidgetItem(name)
        item.setData(RAW, tag)
        item.setFlags(item.flags() & ~Qt.ItemIsEditable)
        item.setToolTip(f"{tag}\n{tip}")
        qcolor = QColor(color)
        if qcolor.isValid():
            item.setBackground(QBrush(qcolor))
            item.setForeground(QBrush(QColor("#111111" if qcolor.lightness() > 140 else "#ffffff")))
        return item

    def reload(self) -> None:
        prefs = self.service.mytags.prefs
        self.table.setRowCount(0)
        for tag, pref in sorted(prefs.items()):
            i = self.table.rowCount()
            self.table.insertRow(i)
            item = self._tag_item(tag)
            item.setData(Qt.UserRole, pref)
            self.table.setItem(i, 0, item)
            self.table.setItem(i, 1, QTableWidgetItem(str(pref.weight)))
            watch = QTableWidgetItem()
            watch.setCheckState(Qt.Checked if pref.watch else Qt.Unchecked)
            self.table.setItem(i, 2, watch)
            hide = QTableWidgetItem()
            hide.setCheckState(Qt.Checked if pref.hide else Qt.Unchecked)
            self.table.setItem(i, 3, hide)
            color = QTableWidgetItem(pref.color or "")
            self.table.setItem(i, 4, color)

    def add(self) -> None:
        picker = TagPicker(self.service, self)
        if not (picker.exec() and picker.selected):
            return
        tag = picker.selected
        for i in range(self.table.rowCount()):
            if self.table.item(i, 0).data(RAW) == tag:
                return
        i = self.table.rowCount()
        self.table.insertRow(i)
        self.table.setItem(i, 0, self._tag_item(tag))
        self.table.setItem(i, 1, QTableWidgetItem("10"))
        for col in (2, 3):
            item = QTableWidgetItem()
            item.setCheckState(Qt.Unchecked)
            self.table.setItem(i, col, item)
        self.table.setItem(i, 4, QTableWidgetItem(""))

    def remove(self) -> None:
        row = self.table.currentRow()
        if row >= 0:
            self.table.removeRow(row)

    def save(self) -> bool:
        items = []
        for i in range(self.table.rowCount()):
            tag = self.table.item(i, 0).data(RAW) or ""
            tag = str(tag).strip()
            if not tag:
                continue
            try:
                weight = int(self.table.item(i, 1).text())
            except (TypeError, ValueError):
                weight = 10
            weight = max(-99, min(99, weight))
            watch = self.table.item(i, 2).checkState() == Qt.Checked
            hide = self.table.item(i, 3).checkState() == Qt.Checked
            color = self.table.item(i, 4).text().strip()
            if color and not color.startswith("#"):
                color = ""
            items.append({"tag": tag, "weight": weight, "watch": watch,
                          "hide": hide, "color": color})
        self.service.db.replace_tag_prefs(items)
        self.service.mytags.reload()
        if not self.embedded:
            self.accept()
        return True
