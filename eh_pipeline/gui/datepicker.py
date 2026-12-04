# -*- coding: utf-8 -*-
"""Date input with a click-to-open calendar popup."""
from __future__ import annotations

from PySide6.QtCore import QDate, QLocale, QPoint, Qt, Signal
from PySide6.QtWidgets import (
    QCalendarWidget, QFrame, QHBoxLayout, QLineEdit, QPushButton,
    QToolButton, QVBoxLayout, QWidget,
)


class _CalendarPopup(QFrame):
    picked = Signal(QDate)

    def __init__(self, parent=None):
        super().__init__(parent, Qt.Popup | Qt.FramelessWindowHint)
        self.setObjectName("calendarPopup")
        self.setStyleSheet(
            "QFrame#calendarPopup { background:#fffdf5; border:1px solid #b9ad8d; }"
            "QCalendarWidget QWidget { background:#fffdf5; color:#222; }"
            "QCalendarWidget QAbstractItemView:enabled { selection-background-color:#3b5b8c; }"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        self.calendar = QCalendarWidget()
        self.calendar.setLocale(QLocale(QLocale.Chinese, QLocale.China))
        self.calendar.setFirstDayOfWeek(Qt.Monday)
        self.calendar.setVerticalHeaderFormat(QCalendarWidget.NoVerticalHeader)
        self.calendar.setGridVisible(False)
        self.calendar.clicked.connect(self._picked)
        layout.addWidget(self.calendar)
        bottom = QHBoxLayout()
        today = QPushButton("今天")
        today.clicked.connect(lambda: self._picked(QDate.currentDate()))
        clear = QPushButton("清除")
        clear.clicked.connect(lambda: self.picked.emit(QDate()))
        bottom.addWidget(today)
        bottom.addWidget(clear)
        bottom.addStretch(1)
        layout.addLayout(bottom)

    def _picked(self, date: QDate) -> None:
        self.picked.emit(date)
        self.close()


class DatePicker(QWidget):
    """Line edit + calendar button; empty means no bound."""

    changed = Signal(str)

    def __init__(self, placeholder: str = "YYYY-MM-DD", parent=None):
        super().__init__(parent)
        self.edit = QLineEdit()
        self.edit.setPlaceholderText(placeholder)
        self.edit.setMaximumWidth(108)
        self.edit.textChanged.connect(self.changed)
        self.button = QToolButton()
        self.button.setText("日")
        self.button.setToolTip("点击选择日期")
        self.button.setFixedWidth(26)
        self.button.clicked.connect(self.open_calendar)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        layout.addWidget(self.edit)
        layout.addWidget(self.button)

    def text(self) -> str:
        return self.edit.text().strip()

    def setText(self, value: str) -> None:
        self.edit.setText(value)

    def clear(self) -> None:
        self.edit.clear()

    def open_calendar(self) -> None:
        popup = _CalendarPopup(self)
        self._popup = popup
        selected = QDate.fromString(self.text()[:10], "yyyy-MM-dd")
        popup.calendar.setSelectedDate(selected if selected.isValid() else QDate.currentDate())

        def apply(date: QDate) -> None:
            self.edit.setText(date.toString("yyyy-MM-dd") if date.isValid() else "")

        popup.picked.connect(apply)
        popup.adjustSize()
        pos = self.button.mapToGlobal(QPoint(0, self.button.height()))
        popup.move(pos)
        popup.show()
