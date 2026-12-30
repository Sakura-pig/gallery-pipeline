# -*- coding: utf-8 -*-
"""简单重命名: preview/apply/undo the "常用.aren" rule set on pending folders."""
from __future__ import annotations

from pathlib import Path
import time

from PySide6.QtCore import Qt, QThreadPool, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QGroupBox, QHBoxLayout, QInputDialog, QLabel,
    QMessageBox, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem,
    QToolButton, QVBoxLayout, QWidget,
)

from ..config import Config
from ..organizer.rename_rules import RenameRuleStore, ReplaceRule
from ..organizer.simple_rename import (
    PRESET_NOTE, RuleError, RenamePlan, apply_rules, build_plan, undo_batch,
    validate_rules,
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
        self.rule_store = RenameRuleStore(
            cfg.path("app.data_dir") / "rename_rulesets.json"
        )
        self._rules_loading = False
        self._current_ruleset = self.rule_store.active_name
        self._rules_save_timer = QTimer(self)
        self._rules_save_timer.setSingleShot(True)
        self._rules_save_timer.setInterval(350)
        self._rules_save_timer.timeout.connect(lambda: self._save_ruleset(trigger_preview=True))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        layout.addWidget(page_banner(
            "重命名",
            "统一下载区压缩包名 / 待处理文件夹名 / 待处理图片：名称用 ① 清理标记 + ② 替换/删除规则集；"
            "图片只需顺序编号 0001、0002、0003…… 先预览再应用；冲突拒绝执行、不覆盖；支持撤销上一次操作。",
        ))

        opts = QHBoxLayout()
        opts.setSpacing(6)
        opts.addWidget(QLabel("处理对象"))
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("下载区压缩包名（.zip/.7z/.rar/.cbz/.cbr）", "archives")
        self.mode_combo.addItem("待处理文件夹名", "folders")
        self.mode_combo.addItem("待处理文件夹内图片（仅顺序编号 0001…）", "images")
        self.mode_combo.setToolTip("压缩包名/文件夹名：清理+替换标记；图片：仅按目录顺序编号")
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

        rules = QGroupBox("规则")
        rl = QVBoxLayout(rules)
        rl.setSpacing(4)
        # ---- name modes (archives / folders): clean + editable replacement ruleset
        self.name_row_widget = QWidget()
        name_row = QHBoxLayout(self.name_row_widget)
        name_row.setContentsMargins(0, 0, 0, 0)
        name_row.setSpacing(14)
        self.clean_chk = QCheckBox("① 清理标记（removepattern）")
        self.clean_chk.setChecked(True)
        self.clean_chk.setToolTip("移除 (C99)、杂志括号、[汉化]/[DL版]/[Digital] 等标记；首个 [社团/画师] 括号受保护")
        self.replace_chk = QCheckBox("② 替换 / 删除（当前规则集）")
        self.replace_chk.setChecked(True)
        self.replace_chk.setToolTip("按下表中的规则依次替换/删除文本；规则集可新建、切换、编辑并保存在应用内")
        name_row.addWidget(self.clean_chk)
        name_row.addWidget(self.replace_chk)
        name_row.addStretch(1)
        rl.addWidget(self.name_row_widget)

        # ---- image mode: sequential numbering only (0001, 0002, 0003 ...)
        self.number_row_widget = QWidget()
        numrow = QHBoxLayout(self.number_row_widget)
        numrow.setContentsMargins(0, 0, 0, 0)
        numrow.setSpacing(6)
        numrow.addWidget(QLabel("顺序编号"))
        numrow.addWidget(QLabel("起始"))
        self.start_spin = QSpinBox()
        self.start_spin.setRange(0, 9999)
        self.start_spin.setValue(1)
        numrow.addWidget(self.start_spin)
        numrow.addWidget(QLabel("位数"))
        self.width_spin = QSpinBox()
        self.width_spin.setRange(1, 6)
        self.width_spin.setValue(4)
        numrow.addWidget(self.width_spin)
        numrow.addWidget(hint("图片模式只做顺序编号：0001、0002、0003…… 每个子目录分别从起始号计数；不清理/替换名称"))
        numrow.addStretch(1)
        rl.addWidget(self.number_row_widget)

        # Ruleset editor is shown only while ② 替换 / 删除 is checked, and can be
        # collapsed with its header button to give the preview table more room.
        self.rules_panel = QWidget()
        rpanel = QVBoxLayout(self.rules_panel)
        rpanel.setContentsMargins(0, 0, 0, 0)
        rpanel.setSpacing(4)
        self.rules_toggle_btn = QToolButton()
        self.rules_toggle_btn.setCheckable(True)
        self.rules_toggle_btn.setChecked(True)
        self.rules_toggle_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.rules_toggle_btn.setArrowType(Qt.ArrowType.DownArrow)
        self.rules_toggle_btn.setToolTip("展开或收起规则集编辑区")
        self.rules_toggle_btn.toggled.connect(self._set_rules_expanded)
        rpanel.addWidget(self.rules_toggle_btn)
        self.rules_body = QWidget()
        body = QVBoxLayout(self.rules_body)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(4)
        self._set_rules_expanded(True)

        setrow = QHBoxLayout()
        setrow.setSpacing(6)
        setrow.addWidget(QLabel("替换规则集"))
        self.ruleset_combo = QComboBox()
        self.ruleset_combo.setMinimumWidth(150)
        self.ruleset_combo.setToolTip("选择要编辑/使用的规则集（规则集1、规则集2……）")
        self.ruleset_combo.currentIndexChanged.connect(self._on_ruleset_selected)
        setrow.addWidget(self.ruleset_combo)
        self.new_set_btn = QPushButton("新建")
        self.new_set_btn.setToolTip("新建一个空的规则集（规则集N）")
        self.new_set_btn.clicked.connect(self._new_ruleset)
        setrow.addWidget(self.new_set_btn)
        self.rename_set_btn = QPushButton("重命名")
        self.rename_set_btn.setToolTip("重命名当前规则集")
        self.rename_set_btn.clicked.connect(self._rename_ruleset)
        setrow.addWidget(self.rename_set_btn)
        self.delete_set_btn = QPushButton("删除")
        self.delete_set_btn.setToolTip("删除当前规则集（至少保留一个）")
        self.delete_set_btn.clicked.connect(self._delete_ruleset)
        setrow.addWidget(self.delete_set_btn)
        self.ignore_case_chk = QCheckBox("忽略大小写")
        self.ignore_case_chk.setChecked(True)
        self.ignore_case_chk.setToolTip("对文本/正则匹配统一生效；正则内也可用 (?-i) 单独控制")
        self.ignore_case_chk.toggled.connect(self._on_rules_edited)
        setrow.addWidget(self.ignore_case_chk)
        setrow.addStretch(1)
        self.rules_saved_label = QLabel("")
        self.rules_saved_label.setStyleSheet("color:#8a7b56;")
        setrow.addWidget(self.rules_saved_label)
        body.addLayout(setrow)

        rulebar = QHBoxLayout()
        rulebar.setSpacing(6)
        self.add_rule_btn = QPushButton("＋ 添加规则")
        self.add_rule_btn.setToolTip("在列表末尾添加一行：查找文本 → 替换为（替换为空 = 删除）")
        self.add_rule_btn.clicked.connect(self._add_rule_row)
        rulebar.addWidget(self.add_rule_btn)
        self.del_rule_btn = QPushButton("－ 删除选中规则")
        self.del_rule_btn.setToolTip("删除表中选中的规则行")
        self.del_rule_btn.clicked.connect(self._delete_rule_rows)
        rulebar.addWidget(self.del_rule_btn)
        rulebar.addWidget(hint("「文本」按字面查找替换；「正则」支持 Python 正则与 \\1 反向引用；替换为留空即删除。可混合使用。"))
        rulebar.addStretch(1)
        body.addLayout(rulebar)

        self.rules_table = QTableWidget(0, 3)
        self.rules_table.setHorizontalHeaderLabels(["查找（文本或正则）", "替换为（留空 = 删除）", "方式"])
        self.rules_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.rules_table.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        self.rules_table.setEditTriggers(
            QTableWidget.EditTrigger.DoubleClicked
            | QTableWidget.EditTrigger.EditKeyPressed
            | QTableWidget.EditTrigger.AnyKeyPressed
        )
        self.rules_table.setAlternatingRowColors(True)
        self.rules_table.setWordWrap(False)
        self.rules_table.verticalHeader().setVisible(False)
        self.rules_table.horizontalHeader().setStretchLastSection(True)
        self.rules_table.setColumnWidth(0, 300)
        self.rules_table.setColumnWidth(1, 300)
        self.rules_table.setColumnWidth(2, 90)
        self.rules_table.setMinimumHeight(120)
        self.rules_table.setMaximumHeight(190)
        self.rules_table.itemChanged.connect(self._on_rules_edited)
        body.addWidget(self.rules_table)
        body.addWidget(hint(PRESET_NOTE))
        rpanel.addWidget(self.rules_body)
        rl.addWidget(self.rules_panel)

        self._reload_rulesets_ui()
        self._update_rules_visibility()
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
        self.replace_chk.toggled.connect(self._on_replace_toggled)
        self.start_spin.valueChanged.connect(self._on_options_changed)
        self.width_spin.valueChanged.connect(self._on_options_changed)
        self._update_controls()

    # ---------------------------------------------------------------- options
    def _is_images_mode(self) -> bool:
        return self.mode_combo.currentData() in ("images", "files")

    def _options(self) -> dict:
        mode = self.mode_combo.currentData()
        if mode in ("images", "files"):
            # Images: sequential numbering only (0001, 0002, 0003 ...).
            clean, replace, renumber = False, False, True
            rules: list[ReplaceRule] = []
        else:
            clean = self.clean_chk.isChecked()
            replace = self.replace_chk.isChecked()
            renumber = False
            rules = self._current_rules_from_table()
        return {
            "mode": mode,
            "clean": clean,
            "replace": replace,
            "renumber": renumber,
            "start": self.start_spin.value(),
            "width": self.width_spin.value(),
            "replace_rules": rules,
            "ignore_case": self.ignore_case_chk.isChecked(),
        }

    def _update_controls(self) -> None:
        is_images = self._is_images_mode()
        if hasattr(self, "rules_panel"):
            self.rules_panel.setVisible(False)  # updated by _update_rules_visibility
        if hasattr(self, "name_row_widget"):
            self.name_row_widget.setVisible(not is_images)
        if hasattr(self, "number_row_widget"):
            self.number_row_widget.setVisible(is_images)
        if hasattr(self, "rules_panel"):
            self._update_rules_visibility()
        busy = self._busy
        self.preview_btn.setEnabled(not busy)
        self.mode_combo.setEnabled(not busy)
        self.clean_chk.setEnabled(not busy and not is_images)
        self.replace_chk.setEnabled(not busy and not is_images)
        self.start_spin.setEnabled(not busy and is_images)
        self.width_spin.setEnabled(not busy and is_images)
        self.undo_btn.setEnabled(not busy and bool(self._undo_stack))
        has_changes = bool(self.plan and self.plan.changed > 0 and self.plan.conflicts == 0)
        self.apply_btn.setEnabled(not busy and has_changes)

    def _invalidate_preview(self, message: str = "设置已变更，正在刷新预览…") -> None:
        """Drop a stale plan immediately so Apply cannot use old options."""
        self.plan = None
        self.apply_btn.setEnabled(False)
        if message:
            self.summary.setText(message)

    def _on_options_changed(self, *_args) -> None:
        self._update_controls()
        if self._loaded:
            self._invalidate_preview()
            self._debounce.start()

    # ------------------------------------------------------------- collapsible ruleset
    def _set_rules_expanded(self, expanded: bool) -> None:
        expanded = bool(expanded)
        self.rules_body.setVisible(expanded)
        self.rules_toggle_btn.setArrowType(
            Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow
        )
        self.rules_toggle_btn.setText(
            "替换 / 删除规则集（点击折叠）" if expanded
            else "替换 / 删除规则集（已折叠，点击展开）"
        )

    def _update_rules_visibility(self) -> None:
        checked = (not self._is_images_mode()) and self.replace_chk.isChecked()
        self.rules_panel.setVisible(checked)
        if checked:
            self._set_rules_expanded(self.rules_toggle_btn.isChecked())
        else:
            self.rules_body.setVisible(False)

    def _on_replace_toggled(self, checked: bool) -> None:
        if checked:
            self.rules_toggle_btn.setChecked(True)
        self._update_rules_visibility()

    # ------------------------------------------------------------- rule sets
    def _make_mode_combo(self, regex: bool) -> QComboBox:
        cb = QComboBox()
        cb.addItem("文本", "literal")
        cb.addItem("正则", "regex")
        idx = cb.findData("regex" if regex else "literal")
        cb.setCurrentIndex(idx if idx >= 0 else 0)
        cb.currentIndexChanged.connect(lambda _=0: self._on_rules_edited())
        return cb

    def _current_rules_from_table(self) -> list[ReplaceRule]:
        rules: list[ReplaceRule] = []
        for r in range(self.rules_table.rowCount()):
            p_item = self.rules_table.item(r, 0)
            rep_item = self.rules_table.item(r, 1)
            combo = self.rules_table.cellWidget(r, 2)
            regex = isinstance(combo, QComboBox) and combo.currentData() == "regex"
            rules.append(ReplaceRule(
                p_item.text() if p_item else "",
                rep_item.text() if rep_item else "",
                regex,
            ))
        return rules

    def _reload_rulesets_ui(self) -> None:
        self._rules_loading = True
        try:
            self.ruleset_combo.blockSignals(True)
            self.ruleset_combo.clear()
            for name in self.rule_store.names():
                self.ruleset_combo.addItem(name, name)
            active = self.rule_store.active_name
            idx = self.ruleset_combo.findData(active)
            self.ruleset_combo.setCurrentIndex(idx if idx >= 0 else 0)
            self.ruleset_combo.blockSignals(False)
            self._current_ruleset = active
            rs = self.rule_store.active()
            self._load_rules_table(rs)
        finally:
            self._rules_loading = False

    def _load_rules_table(self, rs) -> None:
        self._rules_loading = True
        try:
            self.rules_table.blockSignals(True)
            self.rules_table.setRowCount(len(rs.rules))
            for i, rule in enumerate(rs.rules):
                self.rules_table.setItem(i, 0, QTableWidgetItem(rule.pattern))
                self.rules_table.setItem(i, 1, QTableWidgetItem(rule.replacement))
                self.rules_table.setCellWidget(i, 2, self._make_mode_combo(rule.regex))
            self.rules_table.blockSignals(False)
            self.ignore_case_chk.blockSignals(True)
            self.ignore_case_chk.setChecked(rs.ignore_case)
            self.ignore_case_chk.blockSignals(False)
            self.rules_saved_label.setText("")
        finally:
            self._rules_loading = False

    def _on_rules_edited(self, *_args) -> None:
        if self._rules_loading:
            return
        self.rules_saved_label.setText("未保存…")
        self._rules_save_timer.start()
        if self._loaded and self.replace_chk.isChecked() and not self._is_images_mode():
            self._invalidate_preview("规则已修改，正在刷新预览…")
            self._debounce.start()

    def _save_ruleset(self, trigger_preview: bool = False) -> None:
        if self._rules_loading:
            return
        name = self._current_ruleset
        rules = [r for r in self._current_rules_from_table() if r.pattern]
        self.rule_store.update_rules(name, rules, self.ignore_case_chk.isChecked())
        self.rule_store.set_active(name)
        try:
            self.rule_store.save()
            self.rules_saved_label.setText("已保存 " + time.strftime("%H:%M:%S"))
        except Exception as exc:  # noqa: BLE001
            self.rules_saved_label.setText("保存失败")
            self.status.setText(f"规则集保存失败：{exc}")
        if trigger_preview and self._loaded:
            self.refresh_preview()

    def _on_ruleset_selected(self, index: int) -> None:
        if self._rules_loading:
            return
        name = self.ruleset_combo.itemData(index)
        if not name or name == self._current_ruleset:
            return
        self._rules_save_timer.stop()
        self._save_ruleset(False)
        self.rule_store.set_active(name)
        self._current_ruleset = name
        try:
            self.rule_store.save()
        except Exception:  # noqa: BLE001
            pass
        self._load_rules_table(self.rule_store.get(name))
        self._invalidate_preview("正在切换规则集…")
        if self._loaded:
            self.refresh_preview()

    def _new_ruleset(self) -> None:
        self._rules_save_timer.stop()
        self._save_ruleset(False)
        rs = self.rule_store.add()
        self.rule_store.save()
        self._reload_rulesets_ui()
        self._add_rule_row()
        self.status.setText(f"已新建 {rs.name}，请在下方添加查找/替换规则（自动保存到应用数据目录）。")
        self._update_controls()

    def _rename_ruleset(self) -> None:
        self._rules_save_timer.stop()
        self._save_ruleset(False)
        old = self._current_ruleset
        new, ok = QInputDialog.getText(self, "重命名规则集", "新名称：", text=old)
        if not ok or not new.strip() or new.strip() == old:
            return
        try:
            self.rule_store.rename(old, new.strip())
        except ValueError as exc:
            QMessageBox.warning(self, "重命名规则集", str(exc))
            return
        self.rule_store.save()
        self._reload_rulesets_ui()
        if self._loaded:
            self.refresh_preview()

    def _delete_ruleset(self) -> None:
        if len(self.rule_store.names()) <= 1:
            QMessageBox.information(self, "删除规则集", "至少保留一个规则集。")
            return
        name = self._current_ruleset
        if QMessageBox.question(
            self, "删除规则集", f"删除规则集「{name}」？此操作不可撤销。"
        ) != QMessageBox.StandardButton.Yes:
            return
        self._rules_save_timer.stop()
        self.rule_store.delete(name)
        self.rule_store.save()
        self._reload_rulesets_ui()
        self.status.setText(f"已删除规则集 {name}")
        if self._loaded:
            self.refresh_preview()

    def _add_rule_row(self) -> None:
        row = self.rules_table.rowCount()
        self.rules_table.blockSignals(True)
        self.rules_table.insertRow(row)
        self.rules_table.setItem(row, 0, QTableWidgetItem(""))
        self.rules_table.setItem(row, 1, QTableWidgetItem(""))
        self.rules_table.setCellWidget(row, 2, self._make_mode_combo(False))
        self.rules_table.blockSignals(False)
        self.rules_table.setCurrentCell(row, 0)
        self._on_rules_edited()

    def _delete_rule_rows(self) -> None:
        rows = sorted({i.row() for i in self.rules_table.selectionModel().selectedRows()}, reverse=True)
        if not rows:
            QMessageBox.information(self, "删除规则", "请先在规则表中选中要删除的行。")
            return
        self.rules_table.blockSignals(True)
        for r in rows:
            self.rules_table.removeRow(r)
        self.rules_table.blockSignals(False)
        self._on_rules_edited()

    # ---------------------------------------------------------------- preview
    def refresh_preview(self) -> None:
        self._debounce.stop()
        self._loaded = True
        if self._busy:
            return
        self._generation += 1
        generation = self._generation
        work = self.cfg.path("archive_processing.work_dir")
        input_dir = self.cfg.path("archive_processing.input_dir")
        opts = self._options()
        if opts["replace"]:
            try:
                validate_rules(opts["replace_rules"])
            except RuleError as exc:
                self.plan = None
                self.table.setRowCount(0)
                self.summary.setText("规则有误，未生成预览")
                self.status.setText(str(exc))
                self.apply_btn.setEnabled(False)
                return
        self.status.setText("正在分析…")
        self.apply_btn.setEnabled(False)

        worker = Worker(build_plan, work, input_dir=input_dir, **opts)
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
        self._rules_save_timer.stop()
        self._save_ruleset(False)
        opts = self._options()
        if opts["replace"]:
            try:
                validate_rules(opts["replace_rules"])
            except RuleError as exc:
                QMessageBox.warning(self, "规则有误", str(exc))
                return
        if self._is_images_mode():
            detail = (f"将把 {self.plan.changed} 张图片顺序编号（每目录从 {opts['start']} 开始，"
                      f"{opts['width']} 位）：0001、0002……\n继续？")
        else:
            target_label = "下载区压缩包名" if opts["mode"] == "archives" else "待处理文件夹名"
            detail = (f"将重命名 {self.plan.changed} 个对象（共 {self.plan.total} 个）——{target_label}。\n"
                      f"规则集：{self._current_ruleset}\n{PRESET_NOTE}\n继续？")
        if QMessageBox.question(self, "确认重命名", detail) != QMessageBox.StandardButton.Yes:
            return
        self._busy = True
        self._update_controls()
        self.status.setText("正在重命名…")
        work = self.cfg.path("archive_processing.work_dir")
        input_dir = self.cfg.path("archive_processing.input_dir")
        worker = Worker(apply_rules, work, input_dir=input_dir, **opts)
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
        self._rules_save_timer.stop()
        try:
            self._save_ruleset(False)
        except Exception:  # noqa: BLE001
            pass
        self.pool.clear()
        self.pool.waitForDone(800)
