# -*- coding: utf-8 -*-
"""Extraction and packing page for the manual workspace.

Two side-by-side panels mirror the workflow:
left  = download archives  → extract into the work directory;
right = reviewed folders   → pack into the archive directory.
"""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import Qt, QThreadPool
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QGroupBox, QHBoxLayout, QLabel, QMessageBox,
    QPushButton, QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout,
    QWidget,
)

from ..config import Config
from ..organizer.archive_ops import (
    list_folders, list_packages, extract_archive, pack_folder,
)
from ..organizer.pack import ZIP_LEVEL_LABELS, configured_zip_level, zip_level_label
from .ui_theme import page_banner, primary
from .workers import Worker


class ExtractPackPage(QWidget):
    def __init__(self, cfg: Config, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.pool = QThreadPool.globalInstance()
        self._workers = set()
        self._refresh_workers = set()
        self._refresh_generation = 0
        self._busy = False
        self.packages: list[Path] = []
        self.folders: list[Path] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        layout.addWidget(page_banner(
            "解压 / 打包",
            "左侧把“下载”目录的压缩包解压到“待处理”；人工整理后，右侧把文件夹打包到“归档”。"
            "程序不做内容审核，不改图片名，不覆盖已有目标。",
        ))

        split = QSplitter(Qt.Orientation.Horizontal)

        # ---- left panel: extract
        left = QGroupBox("① 解压：下载 → 待处理")
        left_layout = QVBoxLayout(left)
        left_layout.setSpacing(6)
        self.input_path_label = QLabel()
        self.input_path_label.setObjectName("hint")
        self.input_path_label.setWordWrap(True)
        self.input_path_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        left_layout.addWidget(self.input_path_label)
        bar = QHBoxLayout()
        self.refresh_btn = QPushButton("刷新")
        self.refresh_btn.setToolTip("重新读取两个目录")
        self.refresh_btn.clicked.connect(self.refresh)
        self.extract_sel_btn = QPushButton("解压选中")
        primary(self.extract_sel_btn)
        self.extract_sel_btn.setToolTip("把选中的压缩包解压到 待处理/<包名>/")
        self.extract_sel_btn.clicked.connect(lambda: self.on_extract(False))
        self.extract_all_btn = QPushButton("解压全部")
        self.extract_all_btn.setToolTip("解压列表中的全部压缩包")
        self.extract_all_btn.clicked.connect(lambda: self.on_extract(True))
        open_in = QPushButton("打开目录")
        open_in.setToolTip("在资源管理器中打开下载目录")
        open_in.clicked.connect(
            lambda: self._open_dir(self.cfg.path("archive_processing.input_dir"))
        )
        for b in (self.refresh_btn, self.extract_sel_btn, self.extract_all_btn, open_in):
            bar.addWidget(b)
        bar.addStretch(1)
        left_layout.addLayout(bar)
        self.pkg_table = QTableWidget(0, 2)
        self.pkg_table.setHorizontalHeaderLabels(["文件名", "大小"])
        self.pkg_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.pkg_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.pkg_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.pkg_table.setAlternatingRowColors(True)
        self.pkg_table.setWordWrap(False)
        self.pkg_table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.pkg_table.verticalHeader().setVisible(False)
        self.pkg_table.horizontalHeader().setStretchLastSection(True)
        self.pkg_table.setColumnWidth(0, 380)
        left_layout.addWidget(self.pkg_table, 1)
        self.pkg_count_label = QLabel("")
        self.pkg_count_label.setObjectName("hint")
        left_layout.addWidget(self.pkg_count_label)
        split.addWidget(left)

        # ---- right panel: pack
        right = QGroupBox("② 打包：待处理 → 归档")
        right_layout = QVBoxLayout(right)
        right_layout.setSpacing(6)
        self.work_path_label = QLabel()
        self.work_path_label.setObjectName("hint")
        self.work_path_label.setWordWrap(True)
        self.work_path_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        right_layout.addWidget(self.work_path_label)
        self.output_path_label = QLabel()
        self.output_path_label.setObjectName("hint")
        self.output_path_label.setWordWrap(True)
        self.output_path_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        right_layout.addWidget(self.output_path_label)
        bar2 = QHBoxLayout()
        self.pack_sel_btn = QPushButton("打包选中")
        primary(self.pack_sel_btn)
        self.pack_sel_btn.setToolTip("把选中文件夹压缩为 归档/<文件夹名>.zip")
        self.pack_sel_btn.clicked.connect(lambda: self.on_pack(False))
        self.pack_all_btn = QPushButton("打包全部")
        self.pack_all_btn.setToolTip("打包列表中的全部文件夹")
        self.pack_all_btn.clicked.connect(lambda: self.on_pack(True))
        self.zip_level_combo = QComboBox()
        for lv, text in ZIP_LEVEL_LABELS:
            self.zip_level_combo.addItem(text, lv)
        idx = self.zip_level_combo.findData(configured_zip_level(self.cfg))
        self.zip_level_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.zip_level_combo.setToolTip("ZIP 压缩程度：Level 0 仅存储最快；1-9 deflate 递增")
        self.zip_level_combo.currentIndexChanged.connect(self._on_zip_level_changed)
        open_work = QPushButton("打开目录")
        open_work.setToolTip("在资源管理器中打开待处理目录")
        open_work.clicked.connect(
            lambda: self._open_dir(self.cfg.path("archive_processing.work_dir"))
        )
        for b in (self.pack_sel_btn, self.pack_all_btn):
            bar2.addWidget(b)
        bar2.addWidget(QLabel("压缩"))
        bar2.addWidget(self.zip_level_combo)
        bar2.addWidget(open_work)
        bar2.addStretch(1)
        right_layout.addLayout(bar2)
        self.folder_table = QTableWidget(0, 2)
        self.folder_table.setHorizontalHeaderLabels(["文件夹", "文件数"])
        self.folder_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.folder_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.folder_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.folder_table.setAlternatingRowColors(True)
        self.folder_table.setWordWrap(False)
        self.folder_table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.folder_table.verticalHeader().setVisible(False)
        self.folder_table.horizontalHeader().setStretchLastSection(True)
        self.folder_table.setColumnWidth(0, 380)
        right_layout.addWidget(self.folder_table, 1)
        self.folder_count_label = QLabel("")
        self.folder_count_label.setObjectName("hint")
        right_layout.addWidget(self.folder_count_label)
        split.addWidget(right)
        split.setSizes([1, 1])
        layout.addWidget(split, 1)

        self.status = QLabel("选择压缩包解压，或选择文件夹打包。程序不做内容审核。")
        self.status.setStyleSheet("color:#6b5d3e;")
        layout.addWidget(self.status)
        self.action_buttons = [
            self.refresh_btn, self.extract_sel_btn, self.extract_all_btn,
            self.pack_sel_btn, self.pack_all_btn,
        ]
        self.refresh_paths()
        self.refresh()

    def refresh_paths(self) -> None:
        self.input_path_label.setText(
            f"输入：{self.cfg.path('archive_processing.input_dir')}"
        )
        self.work_path_label.setText(
            f"输入：{self.cfg.path('archive_processing.work_dir')}"
        )
        self.output_path_label.setText(
            f"输出：{self.cfg.path('archive_processing.output_dir')}"
        )

    def _open_dir(self, path: Path) -> None:
        try:
            if path.is_dir():
                os.startfile(str(path))  # noqa: S606 (Windows explorer)
            else:
                QMessageBox.information(self, "打开目录", f"目录不存在：{path}")
        except OSError as exc:
            QMessageBox.warning(self, "打开目录", str(exc))

    def refresh(self) -> None:
        """Scan both directories off the GUI thread (large batches stay responsive)."""
        self._refresh_generation += 1
        generation = self._refresh_generation
        input_dir = self.cfg.path("archive_processing.input_dir")
        work_dir = self.cfg.path("archive_processing.work_dir")
        self.status.setText("正在扫描目录…")

        def scan():
            packages = []
            for p in list_packages(input_dir):
                try:
                    size = p.stat().st_size
                except OSError:
                    size = 0
                packages.append((p, size))
            folders = []
            for p in list_folders(work_dir):
                if p.name.startswith("."):
                    continue
                try:
                    count = sum(1 for x in p.rglob("*") if x.is_file())
                except OSError:
                    count = 0
                folders.append((p, count))
            return packages, folders

        worker = Worker(scan)
        self._refresh_workers.add(worker)
        worker.signals.done.connect(
            lambda res, w=worker, g=generation: self._refresh_done(w, g, res)
        )
        worker.signals.error.connect(lambda msg, w=worker: self._refresh_error(w, msg))
        self.pool.start(worker)

    def _refresh_error(self, worker, message: str) -> None:
        self._refresh_workers.discard(worker)
        self.status.setText("扫描目录失败：" + message.splitlines()[0][:120])

    def _refresh_done(self, worker, generation: int, result) -> None:
        self._refresh_workers.discard(worker)
        if generation != self._refresh_generation:
            return  # superseded by a newer refresh
        packages, folders = result
        self.packages = [p for p, _ in packages]
        self.folders = [p for p, _ in folders]
        self.pkg_table.setUpdatesEnabled(False)
        self.folder_table.setUpdatesEnabled(False)
        self.pkg_table.setRowCount(len(packages))
        for i, (p, size) in enumerate(packages):
            name = QTableWidgetItem(p.name)
            name.setToolTip(str(p))
            self.pkg_table.setItem(i, 0, name)
            sz = QTableWidgetItem(f"{size / 1024 / 1024:.1f} MiB")
            sz.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.pkg_table.setItem(i, 1, sz)
        self.folder_table.setRowCount(len(folders))
        for i, (p, count) in enumerate(folders):
            name = QTableWidgetItem(p.name)
            name.setToolTip(str(p))
            self.folder_table.setItem(i, 0, name)
            num = QTableWidgetItem(str(count))
            num.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.folder_table.setItem(i, 1, num)
        self.pkg_table.setUpdatesEnabled(True)
        self.folder_table.setUpdatesEnabled(True)
        self.pkg_count_label.setText(f"压缩包 {len(self.packages)} 个")
        self.folder_count_label.setText(f"文件夹 {len(self.folders)} 个")
        self.status.setText(
            f"压缩包 {len(self.packages)} 个，文件夹 {len(self.folders)} 个"
        )

    def _selected(self, table, items: list[Path], all_items: bool) -> list[Path]:
        if all_items:
            return list(items)
        return [items[i.row()] for i in table.selectionModel().selectedRows()
                if 0 <= i.row() < len(items)]

    def on_extract(self, all_items: bool) -> None:
        items = self._selected(self.pkg_table, self.packages, all_items)
        if not items:
            QMessageBox.information(self, "解压", "请先在左侧选择压缩包")
            return
        if all_items and len(items) > 10:
            if QMessageBox.question(
                self, "解压全部",
                f"将解压 {len(items)} 个压缩包到待处理目录，继续？",
            ) != QMessageBox.StandardButton.Yes:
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

    def _on_zip_level_changed(self, _index: int) -> None:
        lv = int(self.zip_level_combo.currentData())
        self.cfg.raw.setdefault("pack", {})["zip_level"] = lv
        self.cfg.raw["pack"]["zip_compression"] = "stored" if lv == 0 else "deflate"
        try:
            self.cfg.save()
        except Exception:  # noqa: BLE001
            pass

    def on_pack(self, all_items: bool) -> None:
        items = self._selected(self.folder_table, self.folders, all_items)
        if not items:
            QMessageBox.information(self, "打包", "请先在右侧选择文件夹")
            return
        out = self.cfg.path("archive_processing.output_dir")
        level = int(self.zip_level_combo.currentData())
        if QMessageBox.question(
            self, "确认打包",
            "程序只压缩文件夹内的文件和子文件夹，ZIP 根目录不会包含外层文件夹。\n"
            "不会处理/重编号图片。\n"
            f"压缩程度：{zip_level_label(level)}\n"
            "请确认已完成人工整理，继续？",
        ) != QMessageBox.StandardButton.Yes:
            return
        self.status.setText("打包中…")
        self._run(lambda: [pack_folder(p, out, level=level) for p in items], self._pack_done)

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

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        for b in self.action_buttons:
            b.setEnabled(not busy)

    def _run(self, fn, on_done) -> None:
        if self._busy:
            QMessageBox.information(self, "请稍候", "当前操作还未完成")
            return
        worker = Worker(fn)
        self._workers.add(worker)
        self._set_busy(True)
        worker.signals.done.connect(lambda r: self._done(worker, on_done, r))
        worker.signals.error.connect(lambda e: self._error(worker, e))
        self.pool.start(worker)

    def _done(self, worker, on_done, result) -> None:
        self._workers.discard(worker)
        self._set_busy(False)
        on_done(result)

    def _error(self, worker, message: str) -> None:
        self._workers.discard(worker)
        self._set_busy(False)
        self.status.setText("操作失败")
        QMessageBox.warning(self, "操作失败", message)
