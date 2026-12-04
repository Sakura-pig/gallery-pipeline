# -*- coding: utf-8 -*-
"""Extraction and packing page for the manual workspace."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QThreadPool
from PySide6.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QLabel, QMessageBox, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from ..config import Config
from ..organizer.archive_ops import (
    list_folders, list_packages, extract_archive, pack_folder,
)
from .workers import Worker


class ExtractPackPage(QWidget):
    def __init__(self, cfg: Config, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.pool = QThreadPool.globalInstance()
        self._workers = set()
        self.packages: list[Path] = []
        self.folders: list[Path] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        self.paths_label = QLabel()
        self.paths_label.setStyleSheet("color:#6b5d3e;")
        layout.addWidget(self.paths_label)
        self.refresh_paths()

        bar = QHBoxLayout()
        refresh = QPushButton("刷新")
        refresh.clicked.connect(self.refresh)
        extract_sel = QPushButton("解压选中")
        extract_sel.clicked.connect(lambda: self.on_extract(False))
        extract_all = QPushButton("解压全部")
        extract_all.clicked.connect(lambda: self.on_extract(True))
        pack_sel = QPushButton("打包选中")
        pack_sel.clicked.connect(lambda: self.on_pack(False))
        pack_all = QPushButton("打包全部")
        pack_all.clicked.connect(lambda: self.on_pack(True))
        for b in (refresh, extract_sel, extract_all, pack_sel, pack_all):
            bar.addWidget(b)
        bar.addStretch(1)
        layout.addLayout(bar)

        layout.addWidget(QLabel("下载/待解压压缩包"))
        self.pkg_table = QTableWidget(0, 2)
        self.pkg_table.setHorizontalHeaderLabels(["文件名", "大小"])
        self.pkg_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.pkg_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        layout.addWidget(self.pkg_table, 1)

        layout.addWidget(QLabel("待处理/待打包文件夹"))
        self.folder_table = QTableWidget(0, 2)
        self.folder_table.setHorizontalHeaderLabels(["文件夹", "文件数"])
        self.folder_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.folder_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        layout.addWidget(self.folder_table, 1)

        self.status = QLabel("选择压缩包解压，或选择文件夹打包。程序不做内容审核。")
        self.status.setStyleSheet("color:#6b5d3e;")
        layout.addWidget(self.status)
        self.refresh()

    def refresh_paths(self) -> None:
        self.paths_label.setText(
            f"下载：{self.cfg.path('archive_processing.input_dir')}    "
            f"待处理：{self.cfg.path('archive_processing.work_dir')}    "
            f"归档：{self.cfg.path('archive_processing.output_dir')}"
        )

    def refresh(self) -> None:
        self.packages = list_packages(self.cfg.path("archive_processing.input_dir"))
        self.folders = list_folders(self.cfg.path("archive_processing.work_dir"))
        self.pkg_table.setRowCount(len(self.packages))
        for i, p in enumerate(self.packages):
            self.pkg_table.setItem(i, 0, QTableWidgetItem(p.name))
            self.pkg_table.setItem(i, 1, QTableWidgetItem(f"{p.stat().st_size / 1024 / 1024:.1f} MiB"))
        self.folder_table.setRowCount(len(self.folders))
        for i, p in enumerate(self.folders):
            count = sum(1 for x in p.rglob("*") if x.is_file())
            self.folder_table.setItem(i, 0, QTableWidgetItem(p.name))
            self.folder_table.setItem(i, 1, QTableWidgetItem(str(count)))
        self.status.setText(f"压缩包 {len(self.packages)} 个，文件夹 {len(self.folders)} 个")

    def _selected(self, table, items: list[Path], all_items: bool) -> list[Path]:
        if all_items:
            return list(items)
        return [items[i.row()] for i in table.selectionModel().selectedRows()
                if 0 <= i.row() < len(items)]

    def on_extract(self, all_items: bool) -> None:
        items = self._selected(self.pkg_table, self.packages, all_items)
        if not items:
            QMessageBox.information(self, "解压", "请选择压缩包")
            return
        dest_root = self.cfg.path("archive_processing.work_dir")

        def work():
            return [extract_archive(p, dest_root / p.stem, self.cfg) for p in items]

        self.status.setText("解压中…")
        self._run(work, self._extract_done)

    def _extract_done(self, results) -> None:
        ok = sum(1 for r in results if r.status == "EXTRACTED")
        err = [r for r in results if r.status == "ERROR"]
        self.refresh()
        self.status.setText(f"解压完成 {ok}，失败 {len(err)}")
        if err:
            QMessageBox.warning(
                self, "解压结果",
                "\n".join(f"{r.source.name}: {r.error}" for r in err[:10]),
            )

    def on_pack(self, all_items: bool) -> None:
        items = self._selected(self.folder_table, self.folders, all_items)
        if not items:
            QMessageBox.information(self, "打包", "请选择文件夹")
            return
        out = self.cfg.path("archive_processing.output_dir")
        if QMessageBox.question(
            self, "确认打包",
            "程序只压缩文件夹内的文件和子文件夹，ZIP 根目录不会包含外层文件夹。\n"
            "不会处理/重编号图片。请确认已完成人工整理，继续？",
        ) != QMessageBox.StandardButton.Yes:
            return
        self.status.setText("打包中…")
        self._run(lambda: [pack_folder(p, out) for p in items], self._pack_done)

    def _pack_done(self, results) -> None:
        ok = sum(1 for r in results if r.status == "PACKED")
        err = [r for r in results if r.status == "ERROR"]
        self.refresh()
        self.status.setText(f"打包完成 {ok}，失败 {len(err)}")
        if err:
            QMessageBox.warning(
                self, "打包结果",
                "\n".join(f"{r.source.name}: {r.error}" for r in err[:10]),
            )

    def _run(self, fn, on_done) -> None:
        worker = Worker(fn)
        self._workers.add(worker)
        worker.signals.done.connect(lambda r: self._done(worker, on_done, r))
        worker.signals.error.connect(lambda e: self._error(worker, e))
        self.pool.start(worker)

    def _done(self, worker, on_done, result) -> None:
        self._workers.discard(worker)
        on_done(result)

    def _error(self, worker, message: str) -> None:
        self._workers.discard(worker)
        self.status.setText("操作失败")
        QMessageBox.warning(self, "操作失败", message)
