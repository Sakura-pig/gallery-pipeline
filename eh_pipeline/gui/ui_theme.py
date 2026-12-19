# -*- coding: utf-8 -*-
"""Shared UI theme and small layout helpers.

Keeps one visual language across all pages:
- ``kind="primary"``  : the single main action of a group (dark, bold);
- ``kind="danger"``   : destructive actions (clear/delete), red text;
- ``pageBanner``      : title + one-line description at the top of a page;
- ``toolGroup``       : visually grouped toolbar buttons;
- ``vsep``            : thin vertical separator between toolbar groups.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QFrame, QHBoxLayout, QHeaderView, QLabel, QPushButton,
    QTableWidget, QVBoxLayout, QWidget,
)

APP_QSS = """
QMainWindow, QWidget { background:#f4f1e6; color:#222; font-size:12px; }
QFrame#header { background:#e8e3d3; border-bottom:1px solid #c9c1a8; }
QFrame#filterBar { background:#eee9da; border:1px solid #d6cfb8; border-radius:4px; }
QFrame#pathBar { background:#eee9da; border:1px solid #d6cfb8; border-radius:4px; }
QFrame#pageBanner { background:#e8e3d3; border:1px solid #d6cfb8; border-radius:4px; }
QFrame#galleryRow { background:#fffdf5; border-bottom:1px solid #d8d0b8; }
QFrame#galleryCard { background:#fffdf5; border:1px solid #d8d0b8; border-radius:4px; }
QFrame#vsep { background:#c9c1a8; max-width:1px; }
QLabel#pageTitle { font-size:14px; font-weight:700; color:#5a4a2f; }
QLabel#pageDesc { color:#6b5d3e; }
QLabel#hint { color:#8a7b56; }
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QDateEdit {
  background:#fffdf5; border:1px solid #c9c1a8; border-radius:3px; padding:4px;
}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {
  border:1px solid #8a7b56;
}
QPushButton {
  background:#e8e3d3; border:1px solid #c9c1a8; border-radius:3px;
  padding:5px 12px;
}
QPushButton:hover { background:#ded7c4; }
QPushButton:pressed { background:#d2c9b2; }
QPushButton:disabled { color:#a09a88; background:#efece1; }
QPushButton:checked { border:2px solid #8a7b56; }
QPushButton[kind="primary"] {
  background:#5a4a2f; color:#fffdf5; font-weight:bold; border:1px solid #4a3d26;
}
QPushButton[kind="primary"]:hover { background:#6b5a3c; }
QPushButton[kind="primary"]:pressed { background:#4a3d26; }
QPushButton[kind="primary"]:disabled { background:#b3ab97; color:#efece1; }
QPushButton[kind="danger"] { color:#a33a2a; }
QPushButton[kind="danger"]:hover { background:#f0ddd6; }
QToolButton {
  background:#e8e3d3; border:1px solid #c9c1a8; border-radius:3px; padding:5px 10px;
}
QToolButton:hover { background:#ded7c4; }
QToolButton:checked { border:2px solid #8a7b56; font-weight:bold; }
QToolButton::menu-indicator { subcontrol-position:right center; padding-right:2px; }
QTabWidget::pane { border:1px solid #c9c1a8; background:#f4f1e6; }
QTabBar::tab { background:#e8e3d3; padding:8px 18px; border:1px solid #d6cfb8; }
QTabBar::tab:selected { background:#fffdf5; color:#3b5b8c; font-weight:bold; }
QTabBar::tab:hover:!selected { background:#ded7c4; }
QTableWidget {
  background:#fffdf5; alternate-background-color:#faf7ec;
  gridline-color:#e0d8c2; selection-background-color:#dbe6f3;
  selection-color:#222; border:1px solid #d6cfb8;
}
QHeaderView::section {
  background:#e8e3d3; padding:6px; border:0;
  border-right:1px solid #d6cfb8; border-bottom:1px solid #d6cfb8; font-weight:bold;
}
QPlainTextEdit { background:#fffdf5; color:#333; border:1px solid #d6cfb8; }
QScrollArea { border:0; }
QGroupBox {
  border:1px solid #d6cfb8; border-radius:4px; margin-top:10px;
  padding-top:6px; font-weight:bold; background:#f8f5ea;
}
QGroupBox::title { subcontrol-origin:margin; left:10px; padding:0 4px; color:#5a4a2f; }
QSplitter::handle { background:#d6cfb8; }
QScrollBar:vertical { background:#efece1; width:12px; }
QScrollBar::handle:vertical { background:#c9c1a8; border-radius:5px; min-height:24px; }
QScrollBar:horizontal { background:#efece1; height:12px; }
QScrollBar::handle:horizontal { background:#c9c1a8; border-radius:5px; min-width:24px; }
QStatusBar { background:#e8e3d3; color:#5a4a2f; }
QToolTip { background:#fffdf5; color:#222; border:1px solid #c9c1a8; padding:4px; }
QMenu { background:#fffdf5; border:1px solid #c9c1a8; }
QMenu::item:selected { background:#dbe6f3; }
"""


def mark(button: QPushButton, kind: str) -> QPushButton:
    """Tag a button as primary/danger; QSS picks it up via [kind=...]."""
    button.setProperty("kind", kind)
    style = button.style()
    style.unpolish(button)
    style.polish(button)
    return button


def primary(button: QPushButton) -> QPushButton:
    return mark(button, "primary")


def danger(button: QPushButton) -> QPushButton:
    return mark(button, "danger")


def hint(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("hint")
    label.setWordWrap(True)
    return label


def vsep() -> QFrame:
    line = QFrame()
    line.setObjectName("vsep")
    line.setFrameShape(QFrame.VLine)
    line.setFixedWidth(1)
    line.setMinimumHeight(20)
    return line


def page_banner(title: str, description: str) -> QFrame:
    """Top-of-page banner: what this page does, in one line."""
    frame = QFrame()
    frame.setObjectName("pageBanner")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(10, 6, 10, 6)
    layout.setSpacing(2)
    title_label = QLabel(title)
    title_label.setObjectName("pageTitle")
    desc_label = QLabel(description)
    desc_label.setObjectName("pageDesc")
    desc_label.setWordWrap(True)
    layout.addWidget(title_label)
    layout.addWidget(desc_label)
    return frame


def toolbar_row(*widgets: QWidget, stretch_at: int | None = None) -> QHBoxLayout:
    """Horizontal toolbar; None entries become vertical separators."""
    row = QHBoxLayout()
    row.setSpacing(6)
    for i, w in enumerate(widgets):
        if stretch_at is not None and i == stretch_at:
            row.addStretch(1)
        row.addWidget(vsep() if w is None else w)
    return row


def data_table(headers: list[str], multi_select: bool = False) -> QTableWidget:
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    t.setSelectionMode(
        QAbstractItemView.SelectionMode.ExtendedSelection if multi_select
        else QAbstractItemView.SelectionMode.SingleSelection
    )
    t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    t.setAlternatingRowColors(True)
    t.setWordWrap(False)
    t.setTextElideMode(Qt.TextElideMode.ElideRight)
    t.verticalHeader().setVisible(False)
    t.verticalHeader().setDefaultSectionSize(26)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
    t.horizontalHeader().setStretchLastSection(True)
    return t
