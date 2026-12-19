# -*- coding: utf-8 -*-
"""Unified program settings."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
    QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QPushButton, QScrollArea, QSpinBox, QTabWidget, QVBoxLayout,
    QWidget,
)

from ..workspace import apply_to_config, migrate


def _set(raw: dict, dotted: str, value) -> None:
    cur = raw
    parts = dotted.split(".")
    for part in parts[:-1]:
        cur = cur.setdefault(part, {})
    cur[parts[-1]] = value


class SettingsDialog(QDialog):
    def __init__(self, service, parent=None):
        super().__init__(parent)
        self.service = service
        self.cfg = service.cfg
        self.setWindowTitle("程序设置")
        self.resize(820, 620)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"配置文件：{self.cfg.source_path}"))
        warning = QLabel("网络/qB/搜索/标签设置保存后立即生效；数据目录/工作目录修改后建议重启程序。")
        warning.setWordWrap(True)
        warning.setStyleSheet("color:#8a5a00;")
        layout.addWidget(warning)
        tabs = QTabWidget()
        layout.addWidget(tabs, 1)

        # ---- paths (grouped, scrollable)
        paths_inner = QWidget()
        pv = QVBoxLayout(paths_inner)
        pv.setContentsMargins(8, 8, 8, 8)
        pv.setSpacing(10)
        self.path_edits: dict[str, QLineEdit] = {}

        ws_group = QGroupBox("工作区（下载 / 待处理 / 归档 / 种子）")
        ws_form = QFormLayout(ws_group)
        ws_row = QHBoxLayout()
        self.workspace_edit = QLineEdit(str(self.cfg.get("app.workspace_dir") or ""))
        self.workspace_edit.setPlaceholderText("例如 F:\\工作区（下载/待处理/归档/种子）")
        ws_row.addWidget(self.workspace_edit, 1)
        ws_browse = QPushButton("选择")
        ws_browse.clicked.connect(lambda: self._browse(self.workspace_edit, False))
        ws_row.addWidget(ws_browse)
        ws_migrate = QPushButton("迁移并保存")
        ws_migrate.setToolTip("把旧工作区内容移动到新目录；同名文件跳过，不覆盖")
        ws_migrate.clicked.connect(self.on_migrate_workspace)
        ws_row.addWidget(ws_migrate)
        ws_form.addRow("工作区", ws_row)
        ws_hint = QLabel("设置工作区后，归档输入/待处理/归档输出/种子缓存会自动指向其子目录。")
        ws_hint.setWordWrap(True)
        ws_hint.setStyleSheet("color:#8a7b56;")
        ws_form.addRow("", ws_hint)
        pv.addWidget(ws_group)

        data_group = QGroupBox("数据目录")
        df = QFormLayout(data_group)
        for key, label in (
            ("app.data_dir", "数据目录"),
            ("app.work_dir", "工作目录"),
            ("app.library_dir", "入库目录"),
            ("app.torrent_dir", "种子缓存目录"),
            ("download.torrent_save_dir", "一键存种子默认目录"),
            ("auth.cookie_file", "Cookie 文件"),
        ):
            self._path_row(df, key, label, key.endswith("_file"))
        pv.addWidget(data_group)

        archive_group = QGroupBox("归档流水线")
        af = QFormLayout(archive_group)
        for key, label in (
            ("archive_processing.input_dir", "归档下载输入目录"),
            ("archive_processing.work_dir", "待处理解压目录"),
            ("archive_processing.output_dir", "归档输出目录"),
            ("archive_processing.index_dir", "归档索引目录（可选）"),
        ):
            self._path_row(af, key, label, False)
        self.archiver_max = QDoubleSpinBox()
        self.archiver_max.setRange(1, 10000)
        self.archiver_max.setDecimals(1)
        self.archiver_max.setValue(float(self.cfg.get("download.archiver_max_size_mb", 50)))
        self.archiver_max.setToolTip("批量归档时超过该大小的包会被跳过")
        af.addRow("Archiver 单包上限（MiB）", self.archiver_max)
        pv.addWidget(archive_group)

        tool_group = QGroupBox("解压 / 采集工具")
        tf2 = QFormLayout(tool_group)
        self.extractor = QComboBox()
        self.extractor.addItems(["auto", "builtin", "7z", "winrar", "bandizip"])
        self.extractor.setCurrentText(str(self.cfg.get("archive.extractor", "auto")))
        self.extractor.setToolTip("auto 优先外部程序；builtin 仅支持 ZIP/CBZ")
        tf2.addRow("解压程序", self.extractor)
        for key, label in (
            ("archive.seven_zip", "7-Zip 路径"),
            ("archive.winrar", "WinRAR 路径"),
            ("archive.bandizip", "Bandizip 路径"),
        ):
            self._path_row(tf2, key, label, True)
        self.gallery_dl_edit = QLineEdit(str(self.cfg.get("download.gallery_dl") or ""))
        self.gallery_dl_edit.setPlaceholderText("留空则使用 python -m gallery_dl")
        gd_row = QHBoxLayout()
        gd_row.addWidget(self.gallery_dl_edit, 1)
        gd_browse = QPushButton("浏览")
        gd_browse.clicked.connect(lambda: self._browse(self.gallery_dl_edit, True))
        gd_row.addWidget(gd_browse)
        tf2.addRow("gallery-dl 可执行文件", gd_row)
        pv.addWidget(tool_group)
        pv.addStretch(1)

        paths_scroll = QScrollArea()
        paths_scroll.setWidgetResizable(True)
        paths_scroll.setWidget(paths_inner)
        tabs.addTab(paths_scroll, "路径")

        # ---- network
        net = QWidget()
        nf = QFormLayout(net)
        self.proxy = QLineEdit(str(self.cfg.get("network.proxy") or ""))
        nf.addRow("HTTP 代理", self.proxy)
        self.require_proxy = QCheckBox("无代理时拒绝请求")
        self.require_proxy.setChecked(bool(self.cfg.get("network.require_proxy", True)))
        nf.addRow("", self.require_proxy)
        self.timeout = QSpinBox()
        self.timeout.setRange(5, 300)
        self.timeout.setValue(int(self.cfg.get("network.timeout_s", 30)))
        nf.addRow("超时（秒）", self.timeout)
        self.search_interval = QDoubleSpinBox()
        self.search_interval.setRange(0.5, 30)
        self.search_interval.setDecimals(1)
        self.search_interval.setValue(float(self.cfg.get("network.search_interval_s", 3.2)))
        nf.addRow("搜索间隔（秒）", self.search_interval)
        tabs.addTab(net, "网络")

        # ---- qB
        qb = QWidget()
        qf = QFormLayout(qb)
        self.backend = QComboBox()
        self.backend.addItems(["qb", "thunder"])
        self.backend.setCurrentText(str(self.cfg.get("download.backend", "qb")))
        qf.addRow("下载后端", self.backend)
        self.qb_url = QLineEdit(str(self.cfg.get("download.qb.url") or ""))
        self.qb_user = QLineEdit(str(self.cfg.get("download.qb.username") or ""))
        self.qb_pass = QLineEdit(str(self.cfg.get("download.qb.password") or ""))
        self.qb_pass.setEchoMode(QLineEdit.Password)
        self.qb_save = QLineEdit(str(self.cfg.get("download.qb.save_path") or ""))
        self.qb_cat = QLineEdit(str(self.cfg.get("download.qb.category") or ""))
        self.qb_max = QSpinBox()
        self.qb_max.setRange(1, 20)
        self.qb_max.setValue(int(self.cfg.get("download.qb.max_active", 2)))
        qf.addRow("WebUI 地址", self.qb_url)
        qf.addRow("用户名", self.qb_user)
        qf.addRow("密码", self.qb_pass)
        qf.addRow("qB 保存目录", self.qb_save)
        qf.addRow("分类", self.qb_cat)
        qf.addRow("最大同时下载", self.qb_max)
        tabs.addTab(qb, "qBittorrent")

        # ---- thunder
        thunder = QWidget()
        tf = QFormLayout(thunder)
        self.thunder_exe = QLineEdit(str(self.cfg.get("download.thunder.exe") or ""))
        self.thunder_dir = QLineEdit(str(self.cfg.get("download.thunder.download_dir") or ""))
        exe_row = QHBoxLayout()
        exe_row.addWidget(self.thunder_exe, 1)
        exe_browse = QPushButton("浏览")
        exe_browse.clicked.connect(lambda: self._browse(self.thunder_exe, True))
        exe_row.addWidget(exe_browse)
        tf.addRow("Thunder.exe", exe_row)
        tf.addRow("迅雷默认下载目录（提示）", self.thunder_dir)
        tf.addRow("", QLabel(
            "迅雷 17 没有公开本地 API：发送后会打开“新建任务”窗口，需要在迅雷里点下载。"
        ))
        tabs.addTab(thunder, "迅雷")

        # ---- search
        search = QWidget()
        sf = QFormLayout(search)
        self.default_query = QLineEdit(str(self.cfg.get("search.default_query") or ""))
        self.categories = QLineEdit(", ".join(self.cfg.get("search.categories") or []))
        self.min_pages = QSpinBox()
        self.min_pages.setRange(0, 10000)
        self.min_pages.setValue(int(self.cfg.get("search.min_pages", 1)))
        self.min_rating = QDoubleSpinBox()
        self.min_rating.setRange(0, 5)
        self.min_rating.setDecimals(2)
        self.min_rating.setValue(float(self.cfg.get("search.min_rating", 0)))
        self.max_pages = QSpinBox()
        self.max_pages.setRange(1, 50)
        self.max_pages.setValue(int(self.cfg.get("search.max_pages_per_run", 10)))
        sf.addRow("默认搜索", self.default_query)
        sf.addRow("默认分类（逗号分隔）", self.categories)
        sf.addRow("最少页数", self.min_pages)
        sf.addRow("最低评分", self.min_rating)
        sf.addRow("每次最多页数", self.max_pages)
        tabs.addTab(search, "搜索")

        # ---- tags
        tags = QWidget()
        tf = QFormLayout(tags)
        self.tags_file = QLineEdit(str(self.cfg.get("tags.db_file") or ""))
        tf.addRow("标签数据库", self.tags_file)
        self.threshold = QSpinBox()
        self.threshold.setRange(-99, 99)
        self.threshold.setValue(int(self.cfg.get("mytags.threshold", 0)))
        tf.addRow("My Tags 软过滤阈值", self.threshold)
        tabs.addTab(tags, "标签")

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("保存并应用")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _path_row(self, form: QFormLayout, key: str, label: str, is_file: bool) -> None:
        edit = QLineEdit(str(self.cfg.get(key) or ""))
        self.path_edits[key] = edit
        row = QHBoxLayout()
        row.addWidget(edit, 1)
        browse = QPushButton("浏览")
        browse.clicked.connect(lambda: self._browse(edit, is_file))
        row.addWidget(browse)
        form.addRow(label, row)

    def _browse(self, edit: QLineEdit, is_file: bool) -> None:
        start = edit.text().strip() or str(Path.home())
        if is_file:
            path, _ = QFileDialog.getOpenFileName(self, "选择文件", start)
        else:
            path = QFileDialog.getExistingDirectory(self, "选择目录", start)
        if path:
            edit.setText(path)

    def on_migrate_workspace(self) -> None:
        new = self.workspace_edit.text().strip()
        if not new:
            QMessageBox.warning(self, "工作区", "请先选择新的工作区目录。")
            return
        old = str(self.cfg.get("app.workspace_dir") or "").strip()
        if old and Path(old).resolve() != Path(new).resolve():
            answer = QMessageBox.question(
                self, "迁移工作区",
                f"将把旧工作区内容移动到：\n{new}\n\n"
                "目标已存在的同名文件会跳过，不会覆盖。继续？",
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            result = migrate(old, new)
            if result.errors:
                QMessageBox.warning(
                    self, "迁移结果",
                    f"移动 {result.moved} 项，跳过 {result.skipped} 项。\n"
                    + "\n".join(result.errors[:8]),
                )
        try:
            apply_to_config(self.cfg, new)
            self.cfg.save()
            self.service.reload()
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "工作区", str(exc))
            return
        QMessageBox.information(self, "工作区", "工作区已应用并保存。")

    def save(self) -> None:
        raw = self.cfg.raw
        for key, edit in self.path_edits.items():
            _set(raw, key, edit.text().strip())
        workspace = self.workspace_edit.text().strip()
        if workspace:
            apply_to_config(self.cfg, workspace)
        _set(raw, "network.proxy", self.proxy.text().strip())
        _set(raw, "network.require_proxy", self.require_proxy.isChecked())
        _set(raw, "network.timeout_s", self.timeout.value())
        _set(raw, "network.search_interval_s", self.search_interval.value())
        _set(raw, "download.backend", self.backend.currentText())
        _set(raw, "download.qb.url", self.qb_url.text().strip())
        _set(raw, "download.qb.username", self.qb_user.text().strip())
        _set(raw, "download.qb.password", self.qb_pass.text())
        _set(raw, "download.qb.save_path", self.qb_save.text().strip())
        _set(raw, "download.qb.category", self.qb_cat.text().strip())
        _set(raw, "download.qb.max_active", self.qb_max.value())
        _set(raw, "download.gallery_dl", self.gallery_dl_edit.text().strip())
        _set(raw, "download.archiver_max_size_mb", self.archiver_max.value())
        _set(raw, "archive.extractor", self.extractor.currentText())
        _set(raw, "download.thunder.exe", self.thunder_exe.text().strip())
        _set(raw, "download.thunder.download_dir", self.thunder_dir.text().strip())
        _set(raw, "search.default_query", self.default_query.text().strip())
        categories = [
            c.strip() for c in self.categories.text().split(",") if c.strip()
        ]
        if not categories:
            QMessageBox.warning(self, "设置", "默认分类至少保留一个。")
            return
        _set(raw, "search.categories", categories)
        _set(raw, "search.min_pages", self.min_pages.value())
        _set(raw, "search.min_rating", self.min_rating.value())
        _set(raw, "search.max_pages_per_run", self.max_pages.value())
        _set(raw, "tags.db_file", self.tags_file.text().strip())
        _set(raw, "mytags.threshold", self.threshold.value())
        try:
            self.cfg.save()
            self.service.reload()
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "保存失败", str(exc))
            return
        QMessageBox.information(self, "设置", "已保存并应用。")
        self.accept()
