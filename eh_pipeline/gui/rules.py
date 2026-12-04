# -*- coding: utf-8 -*-
"""Visual filter-rule builder (Chinese compact UI)."""
from __future__ import annotations

import copy
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QGroupBox,
    QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton, QSpinBox,
    QSplitter, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

KIND = Qt.UserRole
DATA = Qt.UserRole + 1

NS_CHOICES = [
    "language", "female", "male", "mixed", "other", "parody",
    "character", "group", "artist", "cosplayer", "location", "reclass",
]
CATEGORIES = [
    "Doujinshi", "Manga", "Artist CG", "Game CG", "Image Set",
    "Western", "Non-H", "Cosplay", "Misc",
]


class TagPicker(QDialog):
    def __init__(self, service, parent=None):
        super().__init__(parent)
        self.setWindowTitle("选择标签")
        self.resize(620, 520)
        self.service = service
        self.entries: list[tuple[str, str, str]] = []
        if service.tags_db:
            for ns, tags in service.tags_db.tags.items():
                for tag, info in tags.items():
                    self.entries.append((ns, tag, info.get("name", tag)))
        self.entries.sort(key=lambda x: (x[0], x[2]))
        self.selected: str | None = None

        layout = QVBoxLayout(self)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索中文 / 英文 / 命名空间…")
        self.search.textChanged.connect(self.refill)
        layout.addWidget(self.search)
        self.list = QListWidget()
        self.list.itemDoubleClicked.connect(lambda _: self.accept())
        layout.addWidget(self.list, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("选择")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.refill("")

    def refill(self, text: str) -> None:
        q = text.strip().lower()
        self.list.clear()
        shown = 0
        for ns, tag, name in self.entries:
            hay = f"{ns}:{tag} {name}".lower()
            if q and q not in hay:
                continue
            item = QListWidgetItem(f"{name}   [{ns}:{tag}]")
            item.setData(Qt.UserRole, f"{ns}:{tag}")
            self.list.addItem(item)
            shown += 1
            if shown >= 400:
                break

    def accept(self) -> None:
        item = self.list.currentItem()
        if item is None:
            return
        self.selected = item.data(Qt.UserRole)
        super().accept()


class ConditionTree(QTreeWidget):
    def __init__(self, service, parent=None):
        super().__init__(parent)
        self.service = service
        self.setColumnCount(4)
        self.setHeaderLabels(["类型", "值", "权重", "NOT"])
        self.setColumnWidth(0, 90)
        self.setColumnWidth(1, 300)
        self.setColumnWidth(2, 70)
        self.root = QTreeWidgetItem(["组", "ALL", "", ""])
        self.root.setData(0, KIND, "group")
        self.root.setData(0, DATA, {"match": "all", "min": 10})
        self.addTopLevelItem(self.root)
        self.root.setExpanded(True)

    def current_group(self) -> QTreeWidgetItem:
        item = self.currentItem() or self.root
        while item is not None and item.data(0, KIND) != "group":
            item = item.parent()
        return item or self.root

    def add_group(self, parent: QTreeWidgetItem | None = None, match: str = "all",
                  minimum: int = 10) -> QTreeWidgetItem:
        parent = parent or self.current_group()
        item = QTreeWidgetItem(["组", match.upper(), "", ""])
        item.setData(0, KIND, "group")
        item.setData(0, DATA, {"match": match, "min": minimum})
        parent.addChild(item)
        item.setExpanded(True)
        self.setCurrentItem(item)
        return item

    def add_tag(self, tag: str, weight: int = 10,
                parent: QTreeWidgetItem | None = None) -> QTreeWidgetItem:
        parent = parent or self.current_group()
        label = self.service.tag_display(tag)[0] if self.service else tag
        item = QTreeWidgetItem(["标签", label, str(weight), ""])
        item.setData(0, KIND, "tag")
        item.setData(0, DATA, tag)
        item.setFlags(item.flags() | Qt.ItemIsEditable)
        item.setCheckState(3, Qt.Unchecked)
        self._style_tag(item, tag)
        parent.addChild(item)
        parent.setExpanded(True)
        self.setCurrentItem(item)
        return item

    def _style_tag(self, item: QTreeWidgetItem, tag: str) -> None:
        if not self.service:
            return
        name, color, tip = self.service.tag_display(tag)
        item.setText(1, name)
        item.setToolTip(0, tag)
        item.setToolTip(1, f"{tag}\n{tip}")
        qcolor = QColor(color)
        if qcolor.isValid():
            item.setBackground(1, QBrush(qcolor))
            item.setForeground(1, QBrush(QColor("#111111" if qcolor.lightness() > 140 else "#ffffff")))

    def add_leaf(self, kind: str, value: str,
                 parent: QTreeWidgetItem | None = None) -> QTreeWidgetItem:
        parent = parent or self.current_group()
        label = {"namespace": "命名空间", "text": "标题", "category": "分类"}.get(kind, kind)
        item = QTreeWidgetItem([label, value, "", ""])
        item.setData(0, KIND, kind)
        item.setData(0, DATA, value)
        item.setFlags(item.flags() | Qt.ItemIsEditable)
        item.setCheckState(3, Qt.Unchecked)
        parent.addChild(item)
        parent.setExpanded(True)
        self.setCurrentItem(item)
        return item

    def delete_current(self) -> None:
        item = self.currentItem()
        if item is None or item is self.root:
            return
        parent = item.parent()
        if parent:
            parent.removeChild(item)

    def move_current(self, delta: int) -> None:
        item = self.currentItem()
        if item is None or item.parent() is None:
            return
        parent = item.parent()
        idx = parent.indexOfChild(item)
        new = idx + delta
        if 0 <= new < parent.childCount():
            parent.takeChild(idx)
            parent.insertChild(new, item)
            self.setCurrentItem(item)

    def set_group_mode(self, match: str, minimum: int) -> None:
        item = self.current_group()
        data = dict(item.data(0, DATA) or {})
        data.update({"match": match, "min": minimum})
        item.setData(0, DATA, data)
        item.setText(1, match.upper())
        item.setText(2, str(minimum) if match == "weighted" else "")

    def to_condition(self) -> dict[str, Any]:
        return self._item_condition(self.root) or {}

    def _item_condition(self, item: QTreeWidgetItem) -> dict[str, Any] | None:
        kind = item.data(0, KIND)
        negate = item.checkState(3) == Qt.Checked
        if kind == "group":
            data = item.data(0, DATA) or {}
            match = data.get("match", "all")
            children = [c for c in (self._item_condition(ch) for ch in self._children(item)) if c]
            if not children:
                return None
            if match == "weighted":
                tags = []
                for ch in self._children(item):
                    if ch.data(0, KIND) == "tag":
                        tags.append({"tag": ch.data(0, DATA), "weight": _int(ch.text(2), 10)})
                body: dict[str, Any] = {"weighted": {"min": int(data.get("min", 10)), "tags": tags}}
            elif len(children) == 1:
                body = children[0]
            else:
                body = {match: children}
        else:
            body = {kind: item.data(0, DATA)}
        return {"not": body} if negate else body

    @staticmethod
    def _children(item: QTreeWidgetItem) -> list[QTreeWidgetItem]:
        return [item.child(i) for i in range(item.childCount())]

    def load_condition(self, cond: dict[str, Any] | None) -> None:
        self.clear()
        self.root = QTreeWidgetItem(["组", "ALL", "", ""])
        self.root.setData(0, KIND, "group")
        self.root.setData(0, DATA, {"match": "all", "min": 10})
        self.addTopLevelItem(self.root)
        self.root.setExpanded(True)
        if cond:
            self._load_into(self.root, cond)
        self.expandAll()

    def _load_into(self, parent: QTreeWidgetItem, cond: dict[str, Any]) -> None:
        if "not" in cond:
            cond = cond["not"]
            negate = True
        else:
            negate = False
        if "weighted" in cond:
            spec = cond["weighted"] or {}
            parent.setData(0, DATA, {"match": "weighted", "min": int(spec.get("min", 10))})
            parent.setText(1, "WEIGHTED")
            parent.setText(2, str(spec.get("min", 10)))
            for item in spec.get("tags") or []:
                tag = item.get("tag") if isinstance(item, dict) else item
                weight = item.get("weight", 10) if isinstance(item, dict) else 10
                child = QTreeWidgetItem(["标签", str(tag), str(weight), ""])
                child.setData(0, KIND, "tag")
                child.setData(0, DATA, str(tag))
                child.setCheckState(3, Qt.Checked if negate else Qt.Unchecked)
                self._style_tag(child, str(tag))
                parent.addChild(child)
            return
        for key in ("all", "any"):
            if key in cond:
                parent.setData(0, DATA, {"match": key, "min": 10})
                parent.setText(1, key.upper())
                for sub in cond[key]:
                    group = QTreeWidgetItem(["组", "ALL", "", ""])
                    group.setData(0, KIND, "group")
                    group.setData(0, DATA, {"match": "all", "min": 10})
                    parent.addChild(group)
                    self._load_into(group, sub)
                return
        for key in ("tag", "namespace", "text", "category"):
            if key in cond:
                label = {"tag": "标签", "namespace": "命名空间", "text": "标题",
                         "category": "分类"}[key]
                child = QTreeWidgetItem([label, str(cond[key]), "", ""])
                child.setData(0, KIND, key)
                child.setData(0, DATA, str(cond[key]))
                child.setCheckState(3, Qt.Checked if negate else Qt.Unchecked)
                parent.addChild(child)
                return


def _int(text: str, default: int) -> int:
    try:
        return int(text)
    except (TypeError, ValueError):
        return default


class RuleBuilderDialog(QDialog):
    def __init__(self, service, parent=None, embedded: bool = False):
        super().__init__(parent)
        self.service = service
        self.embedded = embedded
        self.setWindowTitle("过滤规则")
        self.resize(1100, 700)
        self.data = copy.deepcopy(service.filters_cfg or {})
        self.data.setdefault("default_action", "allow")
        self.data.setdefault("rules", [])
        self.data.setdefault("exclude_uploaders", [])
        self.current = -1

        layout = QVBoxLayout(self)
        tip = QLabel("优先级越高越先判断；命中第一条即结束。排除上传者优先于所有规则。")
        tip.setStyleSheet("color:#6b5d3e;")
        layout.addWidget(tip)
        split = QSplitter()

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.addWidget(QLabel("规则（优先级从高到低）"))
        self.rule_list = QListWidget()
        self.rule_list.currentRowChanged.connect(self.on_select_rule)
        left_layout.addWidget(self.rule_list, 1)
        row = QHBoxLayout()
        for text, fn in (("新增", self.add_rule), ("删除", self.del_rule),
                         ("上移", lambda: self.move_rule(-1)),
                         ("下移", lambda: self.move_rule(1))):
            b = QPushButton(text)
            b.clicked.connect(fn)
            row.addWidget(b)
        left_layout.addLayout(row)
        split.addWidget(left)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        form = QFormLayout()
        self.rid = QLineEdit()
        self.action = QComboBox()
        self.action.addItem("允许下载", "allow")
        self.action.addItem("拒绝下载", "deny")
        self.priority = QSpinBox()
        self.priority.setRange(-10000, 10000)
        self.priority.setValue(100)
        form.addRow("规则 ID", self.rid)
        form.addRow("动作", self.action)
        form.addRow("优先级", self.priority)
        right_layout.addLayout(form)

        uploader_box = QGroupBox("排除上传者")
        uploader_layout = QVBoxLayout(uploader_box)
        uploader_tip = QLabel("每行一个用户名；无论搜索条件如何，这些上传者的图库都不会出现。")
        uploader_tip.setWordWrap(True)
        uploader_layout.addWidget(uploader_tip)
        self.exclude_uploaders = QPlainTextEdit()
        self.exclude_uploaders.setPlaceholderText("每行一个用户名，例如：\nbad_uploader\nanother_user")
        uploader_layout.addWidget(self.exclude_uploaders, 1)

        cond_box = QGroupBox("条件组")
        cond_layout = QVBoxLayout(cond_box)
        tools = QHBoxLayout()
        for text, fn in (
            ("+ 标签", self.add_tag), ("+ 命名空间", self.add_namespace),
            ("+ 标题", self.add_text), ("+ 分类", self.add_category),
            ("+ 子组", self.add_group), ("删除", self.del_cond),
            ("↑", lambda: self.tree.move_current(-1)),
            ("↓", lambda: self.tree.move_current(1)),
        ):
            b = QPushButton(text)
            b.clicked.connect(fn)
            tools.addWidget(b)
        cond_layout.addLayout(tools)
        mode_row = QHBoxLayout()
        mode_row.addWidget(QLabel("当前组模式"))
        self.match = QComboBox()
        self.match.addItem("全部满足", "all")
        self.match.addItem("任一满足", "any")
        self.match.addItem("权重", "weighted")
        self.min_weight = QSpinBox()
        self.min_weight.setRange(0, 100)
        self.min_weight.setValue(10)
        apply_btn = QPushButton("应用到组")
        apply_btn.clicked.connect(
            lambda: self.tree.set_group_mode(self.match.currentData(), self.min_weight.value())
        )
        mode_row.addWidget(self.match)
        mode_row.addWidget(QLabel("最低权重"))
        mode_row.addWidget(self.min_weight)
        mode_row.addWidget(apply_btn)
        cond_layout.addLayout(mode_row)
        self.tree = ConditionTree(service)
        self.tree.currentItemChanged.connect(self.on_cond_selected)
        cond_layout.addWidget(self.tree, 1)
        parallel = QSplitter(Qt.Horizontal)
        parallel.addWidget(cond_box)
        parallel.addWidget(uploader_box)
        parallel.setSizes([720, 260])
        right_layout.addWidget(parallel, 1)

        preview_row = QHBoxLayout()
        preview = QPushButton("预览命中")
        preview.clicked.connect(self.preview)
        self.preview_label = QLabel("未预览")
        preview_row.addWidget(preview)
        preview_row.addWidget(self.preview_label, 1)
        right_layout.addLayout(preview_row)
        self.preview_list = QListWidget()
        self.preview_list.setMaximumHeight(120)
        right_layout.addWidget(self.preview_list)
        split.addWidget(right)
        split.setSizes([260, 840])
        layout.addWidget(split, 1)

        if not self.embedded:
            buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
            buttons.button(QDialogButtonBox.Save).setText("保存")
            buttons.button(QDialogButtonBox.Cancel).setText("取消")
            buttons.accepted.connect(self.save)
            buttons.rejected.connect(self.reject)
            layout.addWidget(buttons)

        self._load_uploaders()
        self.refresh_rules()

    def _load_uploaders(self) -> None:
        values = self.data.get("exclude_uploaders") or []
        if isinstance(values, list):
            self.exclude_uploaders.setPlainText("\n".join(str(v) for v in values))

    def _collect_uploaders(self) -> list[str]:
        raw = self.exclude_uploaders.toPlainText().replace("，", "\n").replace(",", "\n")
        seen, out = set(), []
        for line in raw.splitlines():
            name = line.strip()
            if name and name.casefold() not in seen:
                seen.add(name.casefold())
                out.append(name)
        return out

    # ------------------------------------------------------------------ rules
    def refresh_rules(self) -> None:
        self.rule_list.blockSignals(True)
        self.rule_list.clear()
        for r in self.data["rules"]:
            action = "允许" if r.get("action") == "allow" else "拒绝"
            self.rule_list.addItem(
                f"{r.get('id')}  [{action}] p={r.get('priority')}"
            )
        self.rule_list.blockSignals(False)
        if self.data["rules"]:
            self.rule_list.setCurrentRow(0)
        else:
            self.on_select_rule(-1)

    def on_select_rule(self, row: int) -> None:
        self.sync_current()
        self.current = row
        if row < 0 or row >= len(self.data["rules"]):
            self.rid.clear()
            self.tree.load_condition(None)
            return
        r = self.data["rules"][row]
        self.rid.setText(str(r.get("id", "")))
        idx = self.action.findData(str(r.get("action", "allow")))
        self.action.setCurrentIndex(idx if idx >= 0 else 0)
        self.priority.setValue(int(r.get("priority", 100)))
        self.tree.load_condition(r.get("when") or {})
        self.on_cond_selected(self.tree.root, None)

    def sync_current(self) -> None:
        if 0 <= self.current < len(self.data["rules"]):
            self.data["rules"][self.current] = {
                "id": self.rid.text().strip() or f"rule_{self.current}",
                "action": self.action.currentData() or "allow",
                "priority": self.priority.value(),
                "when": self.tree.to_condition(),
            }
        self.data["exclude_uploaders"] = self._collect_uploaders()

    def add_rule(self) -> None:
        self.sync_current()
        self.data["rules"].append({
            "id": f"rule_{len(self.data['rules']) + 1}",
            "action": "allow", "priority": 100, "when": {},
        })
        self.refresh_rules()

    def del_rule(self) -> None:
        row = self.rule_list.currentRow()
        if 0 <= row < len(self.data["rules"]):
            del self.data["rules"][row]
            self.current = -1
            self.refresh_rules()

    def move_rule(self, delta: int) -> None:
        row = self.rule_list.currentRow()
        new = row + delta
        if 0 <= row < len(self.data["rules"]) and 0 <= new < len(self.data["rules"]):
            self.sync_current()
            self.data["rules"][row], self.data["rules"][new] = (
                self.data["rules"][new], self.data["rules"][row]
            )
            self.current = new
            self.refresh_rules()

    # -------------------------------------------------------------- conditions
    def add_tag(self) -> None:
        picker = TagPicker(self.service, self)
        if picker.exec() and picker.selected:
            self.tree.add_tag(picker.selected)

    def add_namespace(self) -> None:
        value, ok = QInputDialog.getItem(self, "命名空间", "选择", NS_CHOICES, 0, False)
        if ok and value:
            self.tree.add_leaf("namespace", value)

    def add_text(self) -> None:
        value, ok = QInputDialog.getText(self, "标题包含", "文本")
        if ok and value.strip():
            self.tree.add_leaf("text", value.strip())

    def add_category(self) -> None:
        value, ok = QInputDialog.getItem(self, "分类", "选择", CATEGORIES, 0, False)
        if ok and value:
            self.tree.add_leaf("category", value)

    def add_group(self) -> None:
        value, ok = QInputDialog.getItem(self, "子组", "模式", ["all", "any", "weighted"], 0, False)
        if ok:
            self.tree.add_group(match=value)

    def del_cond(self) -> None:
        self.tree.delete_current()

    def on_cond_selected(self, item, _prev) -> None:
        if item is None:
            return
        data = item.data(0, DATA) or {}
        if item.data(0, KIND) == "group":
            idx = self.match.findData(data.get("match", "all"))
            self.match.setCurrentIndex(idx if idx >= 0 else 0)
            self.min_weight.setValue(int(data.get("min", 10)))

    # ---------------------------------------------------------------- preview
    def preview(self) -> None:
        self.sync_current()
        result = self.service.preview_filters({
            "default_action": self.data.get("default_action", "allow"),
            "rules": self.data["rules"],
            "exclude_uploaders": self.data["exclude_uploaders"],
        })
        self.preview_label.setText(f"命中 {result['allowed']} / {result['total']}")
        self.preview_list.clear()
        for s in result["samples"]:
            self.preview_list.addItem(f"{s['gid']}  [{s['rule']}]  {s['title'][:80]}")

    def save(self) -> bool:
        self.sync_current()
        data = copy.deepcopy(self.data)
        self.service.set_filters(data)
        if not self.embedded:
            self.accept()
        return True
