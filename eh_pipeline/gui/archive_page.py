# -*- coding: utf-8 -*-
"""GUI page for archive package-name review, rename and approved extraction."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QThreadPool
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QLineEdit, QMessageBox, QPushButton, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from ..config import Config
from ..organizer.archive_index import ArchiveIndex
from ..organizer.archive_pipeline import (
    approved_rows, extract_approved, final_stem, is_approved,
    pack_extracted, rename_approved, scan_archives,
)
from ..organizer.extract import SevenZip
from ..organizer.pack import ZIP_LEVEL_LABELS, configured_zip_level, zip_level_label
from .ui_theme import hint, page_banner, primary, vsep
from .workers import Worker

COLS = ["状态", "原文件名", "建议名", "最终名", "原因", "通过", "冲突"]
STATUS_LABELS = {"AUTO": "自动", "REVIEW": "人工", "UNPARSED": "未解析", "EXTRACTED": "已解压", "PACKED": "已打包"}
STATUS_COLORS = {
    "AUTO": "#2e7d32",
    "REVIEW": "#b26a00",
    "UNPARSED": "#8a7b56",
    "EXTRACTED": "#1565c0",
    "PACKED": "#6a1b9a",
}
REASON_LABELS = {
    "no_circle_artist": "无社团/作者",
    "multiple_groups": "多社团/多组",
    "multi_paren": "多括号/别名",
    "no_title": "无标题",
    "artist_multiple_circles": "作者对应多个社团",
    "single_author_has_circle": "单作者在归档库中有社团",
    "index_error": "索引检查失败",
}


def reason_text(reason: str) -> str:
    if not reason:
        return ""
    return "；".join(REASON_LABELS.get(x, x) for x in reason.split("+") if x)


class ArchivePage(QWidget):
    def __init__(self, cfg: Config, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.pool = QThreadPool.globalInstance()
        self.rows: list[dict[str, str]] = []
        self.visible_rows: list[int] = []
        self._workers = set()
        self._busy = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        layout.addWidget(page_banner(
            "包名处理",
            "流程：扫描压缩包 → 审核/修改最终名并勾选“通过” → 重命名 → 解压。"
            "只有勾选“通过”的行会被处理；不会覆盖已有文件。",
        ))

        path_bar = QFrame()
        path_bar.setObjectName("pathBar")
        path_grid = QGridLayout(path_bar)
        path_grid.setContentsMargins(10, 6, 10, 6)
        path_grid.setHorizontalSpacing(16)
        path_grid.setVerticalSpacing(2)
        self.input_label = QLabel()
        self.index_label = QLabel()
        self.output_label = QLabel()
        for label in (self.input_label, self.index_label, self.output_label):
            label.setStyleSheet("color:#6b5d3e;")
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        path_grid.addWidget(self.input_label, 0, 0)
        path_grid.addWidget(self.output_label, 0, 1)
        path_grid.addWidget(self.index_label, 1, 0, 1, 2)
        path_grid.setColumnStretch(0, 1)
        path_grid.setColumnStretch(1, 1)
        layout.addWidget(path_bar)
        self.refresh_paths()

        filter_row = QHBoxLayout()
        filter_row.addWidget(QLabel("筛选"))
        self.filter = QComboBox()
        self.filter.addItems(["全部", "AUTO", "REVIEW", "UNPARSED", "已通过"])
        self.filter.setToolTip("按状态或“已通过”过滤表格")
        self.filter.currentTextChanged.connect(lambda _=None: self.fill_table())
        filter_row.addWidget(self.filter)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索原文件名 / 建议名 / 最终名")
        self.search.textChanged.connect(lambda _=None: self.fill_table())
        filter_row.addWidget(self.search, 1)
        self.count_label = QLabel("0 条")
        filter_row.addWidget(self.count_label)
        layout.addLayout(filter_row)

        # Row 1: scan + review approval group.
        review_row = QHBoxLayout()
        review_row.setSpacing(6)
        self.scan_btn = QPushButton("扫描压缩包")
        primary(self.scan_btn)
        self.scan_btn.setToolTip("扫描输入目录中的压缩包并解析包名")
        self.scan_btn.clicked.connect(self.on_scan)
        self.approve_btn = QPushButton("通过选中")
        self.approve_btn.setToolTip("勾选当前选中行")
        self.approve_btn.clicked.connect(lambda: self.set_selected(True))
        self.reject_btn = QPushButton("取消选中")
        self.reject_btn.setToolTip("取消勾选当前选中行")
        self.reject_btn.clicked.connect(lambda: self.set_selected(False))
        self.approve_all_btn = QPushButton("全部通过")
        self.approve_all_btn.setToolTip("勾选当前筛选出的所有行")
        self.approve_all_btn.clicked.connect(lambda: self.set_all(True))
        self.reject_all_btn = QPushButton("全部取消")
        self.reject_all_btn.setToolTip("取消勾选当前筛选出的所有行")
        self.reject_all_btn.clicked.connect(lambda: self.set_all(False))
        review_row.addWidget(self.scan_btn)
        review_row.addWidget(vsep())
        review_row.addWidget(self.approve_btn)
        review_row.addWidget(self.reject_btn)
        review_row.addWidget(vsep())
        review_row.addWidget(self.approve_all_btn)
        review_row.addWidget(self.reject_all_btn)
        review_row.addStretch(1)
        review_row.addWidget(hint("双击“最终名”可编辑；红字=冲突"))
        layout.addLayout(review_row)

        # Row 2: execution group, ordered by workflow.
        exec_row = QHBoxLayout()
        exec_row.setSpacing(6)
        self.preview_btn = QPushButton("预览重命名")
        self.preview_btn.setToolTip("查看通过行的改名结果，不修改文件")
        self.preview_btn.clicked.connect(self.on_preview)
        self.rename_btn = QPushButton("重命名已通过")
        primary(self.rename_btn)
        self.rename_btn.setToolTip("重命名勾选“通过”的源压缩包，不覆盖已有文件")
        self.rename_btn.clicked.connect(self.on_rename)
        self.extract_btn = QPushButton("解压已通过")
        self.extract_btn.setToolTip("把通过行解压到待处理目录（需要 7-Zip）")
        self.extract_btn.clicked.connect(self.on_extract)
        self.pack_btn = QPushButton("打包已通过")
        primary(self.pack_btn)
        self.pack_btn.setToolTip("把已解压并人工整理的目录打包到归档目录")
        self.pack_btn.clicked.connect(self.on_pack)
        exec_row.addWidget(self.preview_btn)
        exec_row.addWidget(vsep())
        exec_row.addWidget(self.rename_btn)
        exec_row.addWidget(self.extract_btn)
        exec_row.addWidget(self.pack_btn)
        exec_row.addWidget(QLabel("压缩"))
        self.zip_level_combo = QComboBox()
        for lv, text in ZIP_LEVEL_LABELS:
            self.zip_level_combo.addItem(text, lv)
        current_lv = configured_zip_level(self.cfg)
        idx = self.zip_level_combo.findData(current_lv)
        self.zip_level_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.zip_level_combo.setToolTip("仅影响 ZIP 打包：Level 0 仅存储最快；1-9 为 deflate 压缩")
        self.zip_level_combo.currentIndexChanged.connect(self._on_zip_level_changed)
        exec_row.addWidget(self.zip_level_combo)
        exec_row.addStretch(1)
        exec_row.addWidget(hint("顺序：重命名 → 解压 → 整理 → 打包"))
        layout.addLayout(exec_row)
        self.action_buttons = [
            self.scan_btn, self.approve_btn, self.reject_btn,
            self.approve_all_btn, self.reject_all_btn,
            self.preview_btn, self.rename_btn, self.extract_btn, self.pack_btn,
        ]

        self.table = QTableWidget(0, len(COLS))
        self.table.setHorizontalHeaderLabels(COLS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked
            | QAbstractItemView.EditTrigger.EditKeyPressed
        )
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        for c, width in enumerate((70, 330, 330, 330, 150, 55)):
            self.table.setColumnWidth(c, width)
        layout.addWidget(self.table, 1)

        self.status = QLabel("先扫描压缩包；只有“通过”的行会被重命名/解压。")
        self.status.setStyleSheet("color:#6b5d3e;")
        layout.addWidget(self.status)

    # ------------------------------------------------------------------ paths
    def refresh_paths(self) -> None:
        self.input_label.setText(f"输入（下载）：{self.cfg.path('archive_processing.input_dir')}")
        out = self.cfg.path("archive_processing.output_dir")
        index = str(self.cfg.get("archive_processing.index_dir") or "").strip()
        self.output_label.setText(f"输出（归档）：{out}")
        self.index_label.setText(f"索引：{index or '未设置（可在设置中配置）'}")

    # ------------------------------------------------------------------ data
    def on_scan(self) -> None:
        root = self.cfg.path("archive_processing.input_dir")
        if not root.is_dir():
            QMessageBox.warning(self, "扫描", f"输入目录不存在或不是目录：{root}")
            return
        index_dir = str(self.cfg.get("archive_processing.index_dir") or "").strip()
        index_path = self.cfg.path("archive_processing.index_dir") if index_dir else None
        notice = ""
        if index_path and not index_path.exists():
            notice = f"索引目录不存在：{index_path}；不使用索引"
            index_path = None

        def work():
            index = None
            index_error = ""
            if index_path and index_path.exists():
                try:
                    index = ArchiveIndex.from_efu_dir(index_path)
                except Exception as exc:  # noqa: BLE001
                    index_error = f"{type(exc).__name__}: {exc}"
            result = scan_archives(root, index=index)
            return result, index_error

        self.status.setText("扫描中…" + (f"（{notice}）" if notice else ""))
        self._run(work, self._scan_done)

    def _scan_done(self, result) -> None:
        scan, index_error = result
        self.rows = [item.row() for item in scan.items]
        self.table.setRowCount(0)
        self.fill_table(sync=False)
        msg = (
            f"共 {len(scan.items)} 条：自动 {scan.auto}，人工 {scan.review}，"
            f"忽略 {scan.ignored}"
        )
        if index_error:
            msg += f"；索引读取失败：{index_error}"
        if scan.errors:
            msg += f"；扫描错误 {len(scan.errors)} 条"
        self.status.setText(msg)

    # ------------------------------------------------------------------ table
    def _matches(self, row: dict[str, str]) -> bool:
        choice = self.filter.currentText()
        if choice == "已通过":
            if not is_approved(row.get("approved")):
                return False
        elif choice != "全部" and row.get("status") != choice:
            return False
        query = self.search.text().strip().casefold()
        if not query:
            return True
        return any(query in str(row.get(k, "")).casefold()
                   for k in ("original_name", "proposed_name", "final_name"))

    def _target(self, row: dict[str, str]) -> Path:
        source = Path(str(row.get("path", "")))
        stem = final_stem(str(row.get("final_name", "")), source.suffix)
        return source.with_name(f"{stem}{source.suffix.lower()}") if stem else source

    def _conflict(self, row: dict[str, str]) -> str:
        source = Path(str(row.get("path", "")))
        if not str(row.get("final_name", "")).strip():
            return "最终名为空"
        target = self._target(row)
        if target != source and target.exists():
            return "目标已存在"
        return ""
    def fill_table(self, sync: bool = True) -> None:
        if sync and self.rows and self.table.rowCount():
            self.sync_rows()
        self.visible_rows = []
        for i, row in enumerate(self.rows):
            if self._matches(row):
                self.visible_rows.append(i)
        self.table.setUpdatesEnabled(False)
        self.table.setRowCount(0)
        self.table.setRowCount(len(self.visible_rows))
        for table_i, row_i in enumerate(self.visible_rows):
            row = self.rows[row_i]
            values = [
                STATUS_LABELS.get(row.get("status", ""), row.get("status", "")),
                row.get("original_name", ""),
                row.get("proposed_name", ""), row.get("final_name", ""),
                reason_text(row.get("review_reason", "")),
            ]
            for c, value in enumerate(values):
                item = QTableWidgetItem(str(value or ""))
                item.setData(Qt.ItemDataRole.UserRole, row_i)
                item.setToolTip(str(value or ""))
                if c == 0:
                    color = STATUS_COLORS.get(row.get("status", ""))
                    if color:
                        item.setForeground(QColor(color))
                if c in (1, 2):
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.table.setItem(table_i, c, item)
            approved = QTableWidgetItem("")
            approved.setData(Qt.ItemDataRole.UserRole, row_i)
            approved.setFlags(
                Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled
                | Qt.ItemFlag.ItemIsSelectable
            )
            approved.setCheckState(
                Qt.CheckState.Checked if is_approved(row.get("approved")) else Qt.CheckState.Unchecked
            )
            self.table.setItem(table_i, 5, approved)
            conflict = QTableWidgetItem(
                self._conflict(row) if is_approved(row.get("approved")) else ""
            )
            conflict.setData(Qt.ItemDataRole.UserRole, row_i)
            if conflict.text():
                conflict.setForeground(Qt.GlobalColor.red)
            self.table.setItem(table_i, 6, conflict)
        if len(self.visible_rows) <= 400:
            self.table.resizeRowsToContents()
        else:
            self.table.verticalHeader().setDefaultSectionSize(26)
        self.table.setUpdatesEnabled(True)
        approved = sum(1 for r in self.rows if is_approved(r.get("approved")))
        self.count_label.setText(f"{len(self.visible_rows)} / {len(self.rows)} 条 · 通过 {approved}")

    def sync_rows(self) -> None:
        for table_i in range(self.table.rowCount()):
            first = self.table.item(table_i, 0)
            if first is None:
                continue
            row_i = first.data(Qt.ItemDataRole.UserRole)
            if row_i is None or not (0 <= int(row_i) < len(self.rows)):
                continue
            row = self.rows[int(row_i)]
            final = self.table.item(table_i, 3)
            row["final_name"] = final.text().strip() if final else ""
            check = self.table.item(table_i, 5)
            row["approved"] = "1" if check and check.checkState() == Qt.CheckState.Checked else ""

    def set_selected(self, approved: bool) -> None:
        selected = {i.row() for i in self.table.selectionModel().selectedRows()}
        if not selected:
            QMessageBox.information(self, "选择", "请先选择表格行")
            return
        for table_i in sorted(selected):
            item = self.table.item(table_i, 5)
            if item:
                item.setCheckState(
                    Qt.CheckState.Checked if approved else Qt.CheckState.Unchecked
                )
        self.sync_rows()
        self.fill_table()

    def set_all(self, approved: bool) -> None:
        if not self.visible_rows:
            QMessageBox.information(self, "筛选", "当前筛选没有行")
            return
        if approved and len(self.visible_rows) > 20:
            if QMessageBox.question(
                self, "批量通过",
                f"将通过当前筛选的 {len(self.visible_rows)} 条，继续？",
            ) != QMessageBox.StandardButton.Yes:
                return
        for table_i in range(self.table.rowCount()):
            item = self.table.item(table_i, 5)
            if item:
                item.setCheckState(
                    Qt.CheckState.Checked if approved else Qt.CheckState.Unchecked
                )
        self.sync_rows()
        self.fill_table()

    # ------------------------------------------------------------------ actions
    def _preview_lines(self, rows: list[dict[str, str]], limit: int = 30) -> str:
        lines = []
        for row in rows[:limit]:
            source = Path(str(row.get("path", "")))
            lines.append(f"{source.name}\n  → {self._target(row).name}")
        if len(rows) > limit:
            lines.append(f"… 其余 {len(rows) - limit} 条")
        return "\n".join(lines)

    def on_preview(self) -> None:
        self.sync_rows()
        rows = approved_rows(self.rows)
        if not rows:
            QMessageBox.information(self, "预览", "没有通过的行")
            return
        conflicts = [r for r in rows if self._conflict(r)]
        text = self._preview_lines(rows)
        if conflicts:
            text += f"\n\n有 {len(conflicts)} 条冲突，重命名时会被拒绝。"
        QMessageBox.information(self, "重命名预览", text)

    def on_rename(self) -> None:
        self.sync_rows()
        rows = approved_rows(self.rows)
        if not rows:
            QMessageBox.information(self, "重命名", "没有通过的行")
            return
        conflicts = [r for r in rows if self._conflict(r)]
        if conflicts:
            QMessageBox.warning(
                self, "存在冲突",
                f"有 {len(conflicts)} 条冲突，请先修正最终名或目标文件。\n"
                + "\n".join(self._preview_lines(conflicts, 10).split("\n")[:20]),
            )
            return
        if QMessageBox.question(
            self, "确认重命名",
            f"将重命名 {len(rows)} 个源压缩包；不会解压，不会覆盖已有文件。\n\n"
            + self._preview_lines(rows, 12),
        ) != QMessageBox.StandardButton.Yes:
            return
        root = self.cfg.path("archive_processing.input_dir")

        def work():
            return rename_approved(self.rows, root)

        self.status.setText("重命名中…")
        self._run(work, self._rename_done)

    def _rename_done(self, results) -> None:
        ok = sum(1 for r in results if r.status in {"RENAMED", "SKIPPED"})
        err = [r for r in results if r.status == "ERROR"]
        self.fill_table()
        msg = f"完成 {ok} 个"
        if err:
            msg += f"，失败 {len(err)} 个"
            QMessageBox.warning(self, "重命名结果", "\n".join(f"{r.source.name}: {r.error}" for r in err[:10]))
        self.status.setText(msg)

    def on_extract(self) -> None:
        self.sync_rows()
        rows = approved_rows(self.rows)
        if not rows:
            QMessageBox.information(self, "解压", "没有通过的行")
            return
        seven_exe = self.cfg.get("archive.seven_zip")
        if not seven_exe or not Path(seven_exe).is_file():
            QMessageBox.warning(self, "解压", "未配置 archive.seven_zip")
            return
        work_dir = self.cfg.path("archive_processing.work_dir")
        root = self.cfg.path("archive_processing.input_dir")

        def work():
            return extract_approved(self.rows, root, work_dir, SevenZip(seven_exe))

        self.status.setText("解压中…")
        self._run(work, self._extract_done)

    def _extract_done(self, results) -> None:
        ok = sum(1 for r in results if r.status == "EXTRACTED")
        err = [r for r in results if r.status == "ERROR"]
        by_source = {str(Path(str(r.source))): r for r in results}
        for row in self.rows:
            r = by_source.get(str(Path(str(row.get("path", "")))))
            if r and r.status == "EXTRACTED":
                row["extracted_dir"] = str(r.destination)
        self.fill_table()
        self.status.setText(f"解压完成 {ok} 个，失败 {len(err)} 个")
        if err:
            QMessageBox.warning(self, "解压结果", "\n".join(f"{r.source.name}: {r.error}" for r in err[:10]))

    def _on_zip_level_changed(self, _index: int) -> None:
        lv = int(self.zip_level_combo.currentData())
        self.cfg.raw.setdefault("pack", {})["zip_level"] = lv
        self.cfg.raw["pack"]["zip_compression"] = "stored" if lv == 0 else "deflate"
        try:
            self.cfg.save()
        except Exception:  # noqa: BLE001 - quick setting should not block packing
            pass

    def on_pack(self) -> None:
        self.sync_rows()
        rows = approved_rows(self.rows)
        if not rows:
            QMessageBox.information(self, "打包", "没有通过的行")
            return
        missing = [r for r in rows if not Path(str(r.get("extracted_dir", ""))).is_dir()]
        if missing:
            QMessageBox.warning(
                self, "打包", f"有 {len(missing)} 条尚未解压，请先执行“解压已通过”。"
            )
            return
        level = int(self.zip_level_combo.currentData()) if hasattr(self, "zip_level_combo") else configured_zip_level(self.cfg)
        if QMessageBox.question(
            self, "确认打包",
            "程序只压缩文件夹内的文件和子文件夹，ZIP 根目录不会包含外层文件夹。\n"
            "不会自动剥离广告/页脚，也不会重编号。\n"
            f"压缩程度：{zip_level_label(level)}\n"
            "请确认你已在解压目录中完成人工整理。继续？",
        ) != QMessageBox.StandardButton.Yes:
            return
        output_dir = self.cfg.path("archive_processing.output_dir")

        def work():
            return pack_extracted(
                self.rows, output_dir,
                compression=str(self.cfg.get("pack.zip_compression", "deflate")),
                level=level,
            )

        self.status.setText("打包中…")
        self._run(work, self._pack_done)

    def _pack_done(self, results) -> None:
        ok = sum(1 for r in results if r.status == "PACKED")
        err = [r for r in results if r.status == "ERROR"]
        self.fill_table()
        self.status.setText(f"打包完成 {ok} 个，失败 {len(err)} 个")
        if err:
            QMessageBox.warning(self, "打包结果", "\n".join(f"{r.source}: {r.error}" for r in err[:10]))

    # ------------------------------------------------------------------ worker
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
        worker.signals.done.connect(lambda result: self._done(worker, on_done, result))
        worker.signals.error.connect(lambda msg: self._error(worker, msg))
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
