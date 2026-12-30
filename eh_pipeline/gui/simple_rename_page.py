# -*- coding: utf-8 -*-
"""简单重命名: preview/apply/undo the "常用.aren" rule set on pending folders."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QThreadPool, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QGroupBox, QHBoxLayout, QLabel, QMessageBox,
    QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from ..config import Config
from ..organizer.simple_rename import (
    PRESET_NOTE, RenamePlan, apply_rules, build_plan, undo_batch,
)
from .ui_theme import hint, page_banner, primary
from .workers import Worker

STATUS_TEXT = {"RENAME": "将改名", "CONFLICT": "冲突", "UNCHANGED": "不变"}
STATUS_COLOR = {"RENAME": "#1565c0", "CONFLICT": "#b3261e", "UNCHANGED": "#8a7b56"}
MAX_PREVIEW_ROWS = 1000


class SimpleRenamePage(QWidget):
    def __init__(self, cfg: Config, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.plan: RenamePlan | None = None
        self._generation = 0
        self._workers: set[Worker] = set()
        self._busy = False
        self._loaded = False
        self._undo_stack: list[list[tuple[str, str]]] = []
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(250)
        self._debounce.timeout.connect(self.refresh_preview)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        layout.addWidget(page_banner(
            "简单重命名",
            "用 Advanced Renamer「常用.aren」的三条规则处理待处理区：清理标记 → 替换标记 → 按目录重新编号。"
            "先预览再应用；冲突时拒绝执行，不覆盖已有文件；支持撤销上一次操作。",
        ))

        opts = QHBoxLayout()
        opts.setSpacing(6)
        opts.addWidget(QLabel("对象"))
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("待处理文件夹内的图片", "files")
        self.mode_combo.addItem("待处理文件夹名", "folders")
        self.mode_combo.setToolTip("图片模式处理每个待处理文件夹内的图片；文件夹模式只重命名文件夹本身")
        opts.addWidget(self.mode_combo)
        self.preview_btn = QPushButton("刷新预览")
        self.preview_btn.setToolTip("重新扫描待处理目录并生成改名预览")
        self.preview_btn.clicked.connect(self.refresh_preview)
        opts.addWidget(self.preview_btn)
        self.apply_btn = QPushButton("应用重命名")
        primary(self.apply_btn)
        self.apply_btn.setToolTip("按当前预览执行重命名；有冲突时不会执行")
        self.apply_btn.clicked.connect(self.apply_current)
        opts.addWidget(self.apply_btn)
        self.undo_btn = QPushButton("撤销上次")
        self.undo_btn.setToolTip("撤销本页上一次成功应用的重命名")
        self.undo_btn.clicked.connect(self.undo_last)
        opts.addWidget(self.undo_btn)
        opts.addStretch(1)
        layout.addLayout(opts)

        rules = QGroupBox("规则（常用.aren 顺序）")
        rl = QVBoxLayout(rules)
        rl.setSpacing(4)
        row = QHBoxLayout()
        row.setSpacing(14)
        self.clean_chk = QCheckBox("① 清理标记（removepattern）")
        self.clean_chk.setChecked(True)
        self.clean_chk.setToolTip("移除 (C99)、杂志括号、[汉化]/[DL版]/[Digital] 等标记；首个 [社团/画师] 括号受保护")
        self.replace_chk = QCheckBox("② 替换标记（listreplace）")
        self.replace_chk.setChecked(True)
        self.replace_chk.setToolTip("[Colorized]→ 全彩，[無修正]→ 无修，[Uncensored]/[AI] 移除（忽略大小写）")
        self.renumber_chk = QCheckBox("③ 重新编号（newname）")
        self.renumber_chk.setChecked(True)
        self.renumber_chk.setToolTip("对应 000<Inc NrDir:1>：每个目录各自从起始号连续编号；会覆盖前两步的名称结果")
        row.addWidget(self.clean_chk)
        row.addWidget(self.replace_chk)
        row.addWidget(self.renumber_chk)
        row.addStretch(1)
        rl.addLayout(row)
        numrow = QHBoxLayout()
        numrow.addWidget(QLabel("起始编号"))
        self.start_spin = QSpinBox()
        self.start_spin.setRange(0, 9999)
        self.start_spin.setValue(1)
        numrow.addWidget(self.start_spin)
        numrow.addWidget(QLabel("位数"))
        self.width_spin = QSpinBox()
        self.width_spin.setRange(1, 6)
        self.width_spin.setValue(3)
        numrow.addWidget(self.width_spin)
        numrow.addWidget(hint("重新编号会覆盖前两步（与常用.aren 一致）：001.ext、002.ext… 每个子目录分别计数"))
        numrow.addStretch(1)
        rl.addLayout(numrow)
        rl.addWidget(hint(PRESET_NOTE))
        layout.addWidget(rules)

        self.summary = QLabel("尚未生成预览")
        self.summary.setStyleSheet("color:#5a4a2f; font-weight:bold;")
        layout.addWidget(self.summary)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["状态", "位置", "原名称", "新名称", "说明"])
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        for c, w in enumerate((70, 220, 330, 330, 160)):
            self.table.setColumnWidth(c, w)
        layout.addWidget(self.table, 1)

        self.status = QLabel("切换到本页时生成预览；当前不会修改任何文件。")
        self.status.setStyleSheet("color:#6b5d3e;")
        layout.addWidget(self.status)

        self.mode_combo.currentIndexChanged.connect(self._on_options_changed)
        self.clean_chk.toggled.connect(self._on_options_changed)
        self.replace_chk.toggled.connect(self._on_options_changed)
        self.renumber_chk.toggled.connect(self._on_options_changed)
        self.start_spin.valueChanged.connect(self._on_options_changed)
        self.width_spin.valueChanged.connect(self._on_options_changed)
        self._update_controls()

    # ---------------------------------------------------------------- options
    def _options(self) -> dict:
        return {
            "mode": self.mode_combo.currentData(),
            "clean": self.clean_chk.isChecked(),
            "replace": self.replace_chk.isChecked(),
            "renumber": self.renumber_chk.isChecked() and self.mode_combo.currentData() == "files",
            "start": self.start_spin.value(),
            "width": self.width_spin.value(),
        }

    def _update_controls(self) -> None:
        is_files = self.mode_combo.currentData() == "files"
        self.renumber_chk.setEnabled(is_files)
        renumber_on = is_files and self.renumber_chk.isChecked()
        self.start_spin.setEnabled(renumber_on)
        self.width_spin.setEnabled(renumber_on)
        busy = self._busy
        self.preview_btn.setEnabled(not busy)
        self.mode_combo.setEnabled(not busy)
        self.clean_chk.setEnabled(not busy)
        self.replace_chk.setEnabled(not busy)
        self.renumber_chk.setEnabled(not busy and is_files)
        self.undo_btn.setEnabled(not busy and bool(self._undo_stack))
        has_changes = bool(self.plan and self.plan.changed > 0 and self.plan.conflicts == 0)
        self.apply_btn.setEnabled(not busy and has_changes)

    def _on_options_changed(self, *_args) -> None:
        self._update_controls()
        if self._loaded:
            self._debounce.start()

    # ---------------------------------------------------------------- preview
    def refresh_preview(self) -> None:
        self._debounce.stop()
        self._loaded = True
        if self._busy:
            return
        self._generation += 1
        generation = self._generation
        work = self.cfg.path("archive_processing.work_dir")
        opts = self._options()
        self.status.setText("正在分析待处理文件…")
        self.apply_btn.setEnabled(False)

        worker = Worker(build_plan, work, **opts)
        self._workers.add(worker)

        def done(plan, w=worker, g=generation):
            self._workers.discard(w)
            if g != self._generation:
                return
            self.plan = plan
            self._show_plan(plan)
            self._update_controls()

        def failed(msg, w=worker):
            self._workers.discard(w)
            self.status.setText("分析失败：" + msg.splitlines()[0][:160])
            self.apply_btn.setEnabled(False)

        worker.signals.done.connect(done)
        worker.signals.error.connect(failed)
        self.pool.start(worker)

    def _show_plan(self, plan: RenamePlan) -> None:
        rows = [p for p in plan.pairs if p.status != "UNCHANGED"]
        shown = rows[:MAX_PREVIEW_ROWS]
        self.table.setUpdatesEnabled(False)
        self.table.setRowCount(len(shown))
        for i, p in enumerate(shown):
            status = QTableWidgetItem(STATUS_TEXT.get(p.status, p.status))
            color = STATUS_COLOR.get(p.status)
            if color:
                status.setForeground(QColor(color))
            self.table.setItem(i, 0, status)
            loc = QTableWidgetItem(p.location)
            loc.setToolTip(p.location)
            self.table.setItem(i, 1, loc)
            old = QTableWidgetItem(p.source.name)
            old.setToolTip(str(p.source))
            self.table.setItem(i, 2, old)
            new = QTableWidgetItem(p.target.name)
            new.setToolTip(str(p.target))
            self.table.setItem(i, 3, new)
            self.table.setItem(i, 4, QTableWidgetItem(p.note))
        self.table.setUpdatesEnabled(True)
        text = (
            f"共 {plan.total} 个对象 · 将改名 {plan.changed} · 不变 {plan.unchanged} · 冲突 {plan.conflicts}"
        )
        if len(rows) > len(shown):
            text += f"（仅显示前 {len(shown)} 条，应用仍处理全部）"
        self.summary.setText(text)
        if plan.conflicts:
            self.status.setText(f"有 {plan.conflicts} 个冲突，修正/处理后再应用；不会覆盖文件。")
        elif plan.changed:
            self.status.setText("预览已更新：确认无误后点“应用重命名”。")
        else:
            self.status.setText("没有需要改名的对象。")

    # ------------------------------------------------------------------ apply
    def apply_current(self) -> None:
        if self._busy or not self.plan:
            return
        if self.plan.conflicts:
            QMessageBox.warning(self, "简单重命名", "存在冲突，不能应用。请先处理冲突项。")
            return
        if not self.plan.changed:
            QMessageBox.information(self, "简单重命名", "没有需要改名的对象。")
            return
        opts = self._options()
        if QMessageBox.question(
            self, "确认重命名",
            f"将重命名 {self.plan.changed} 个对象（共 {self.plan.total} 个）。\n"
            f"{PRESET_NOTE}\n\n继续？",
        ) != QMessageBox.StandardButton.Yes:
            return
        self._busy = True
        self._update_controls()
        self.status.setText("正在重命名…")
        work = self.cfg.path("archive_processing.work_dir")
        worker = Worker(apply_rules, work, **opts)
        self._workers.add(worker)

        def done(result, w=worker):
            self._workers.discard(w)
            plan, count, errors = result
            self._busy = False
            if count > 0:
                batch = [(str(p.source), str(p.target)) for p in plan.changed_pairs]
                self._undo_stack.append(batch)
            self.status.setText(f"重命名完成 {count} 个" + (f"，失败 {len(errors)} 个" if errors else ""))
            self._update_controls()
            if errors:
                QMessageBox.warning(
                    self, "重命名结果",
                    f"已改名 {count} 个，{len(errors)} 个问题：\n" + "\n".join(errors[:10]),
                )
            else:
                QMessageBox.information(self, "重命名完成", f"已重命名 {count} 个对象。")
            # Rebuild preview against the new file names.
            self.refresh_preview()

        def failed(msg, w=worker):
            self._workers.discard(w)
            self._busy = False
            self.status.setText("重命名失败：" + msg.splitlines()[0][:160])
            self._update_controls()

        worker.signals.done.connect(done)
        worker.signals.error.connect(failed)
        self.pool.start(worker)

    def undo_last(self) -> None:
        if self._busy or not self._undo_stack:
            return
        batch = self._undo_stack[-1]
        self._busy = True
        self._update_controls()
        self.status.setText("正在撤销上次重命名…")
        worker = Worker(undo_batch, batch)
        self._workers.add(worker)

        def done(result, w=worker):
            self._workers.discard(w)
            count, errors = result
            self._busy = False
            if count > 0:
                self._undo_stack.pop()
            self.status.setText(f"已撤销 {count} 个" + (f"，{len(errors)} 个未能撤销" if errors else ""))
            self._update_controls()
            if errors:
                QMessageBox.warning(
                    self, "撤销结果",
                    f"已撤销 {count} 个，{len(errors)} 个未能撤销：\n" + "\n".join(errors[:10]),
                )
            self.refresh_preview()

        def failed(msg, w=worker):
            self._workers.discard(w)
            self._busy = False
            self.status.setText("撤销失败：" + msg.splitlines()[0][:160])
            self._update_controls()

        worker.signals.done.connect(done)
        worker.signals.error.connect(failed)
        self.pool.start(worker)

    def shutdown(self) -> None:
        self._debounce.stop()
        self.pool.clear()
        self.pool.waitForDone(800)
