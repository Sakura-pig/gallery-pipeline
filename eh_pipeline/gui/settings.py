# -*- coding: utf-8 -*-
"""Unified program settings, grouped by function.

Every live configuration key has a control here; dead keys are intentionally
not exposed.  Network/qB connection tests run off the GUI thread.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QThreadPool
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
    QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QPushButton, QScrollArea, QSpinBox, QTabWidget, QVBoxLayout,
    QWidget,
)

from ..download.qbittorrent import QbClient
from ..http import HttpClient
from ..workspace import apply_to_config, migrate
from .workers import Worker


def _set(raw: dict, dotted: str, value) -> None:
    cur = raw
    parts = dotted.split(".")
    for part in parts[:-1]:
        cur = cur.setdefault(part, {})
    cur[parts[-1]] = value


def _scroll(inner: QWidget) -> QScrollArea:
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setWidget(inner)
    return area


def _group(title: str) -> tuple[QGroupBox, QFormLayout]:
    box = QGroupBox(title)
    form = QFormLayout(box)
    return box, form


def _hint(text: str) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setStyleSheet("color:#8a7b56;")
    return label


class SettingsDialog(QDialog):
    def __init__(self, service, parent=None):
        super().__init__(parent)
        self.service = service
        self.cfg = service.cfg
        self._workers: set[Worker] = set()
        self.setWindowTitle("程序设置")
        self.resize(880, 680)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"配置文件：{self.cfg.source_path}"))
        warning = QLabel("保存后立即生效；数据目录/工作目录修改后建议重启程序。")
        warning.setWordWrap(True)
        warning.setStyleSheet("color:#8a5a00;")
        layout.addWidget(warning)
        tabs = QTabWidget()
        layout.addWidget(tabs, 1)
        self.path_edits: dict[str, QLineEdit] = {}

        tabs.addTab(_scroll(self._build_paths()), "路径与工作区")
        tabs.addTab(_scroll(self._build_search()), "搜索与标签")
        tabs.addTab(_scroll(self._build_network()), "网络与限速")
        tabs.addTab(_scroll(self._build_download()), "下载")
        tabs.addTab(_scroll(self._build_archive()), "归档与命名")
        tabs.addTab(_scroll(self._build_logging()), "日志")

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("保存并应用")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    # ------------------------------------------------------------------ tabs
    def _build_paths(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.setSpacing(10)

        ws, wf = _group("工作区（下载 / 待处理 / 归档 / 种子）")
        row = QHBoxLayout()
        self.workspace_edit = QLineEdit(str(self.cfg.get("app.workspace_dir") or ""))
        self.workspace_edit.setPlaceholderText("例如 F:\\工作区")
        row.addWidget(self.workspace_edit, 1)
        browse = QPushButton("选择")
        browse.clicked.connect(lambda: self._browse(self.workspace_edit, False))
        row.addWidget(browse)
        migrate_btn = QPushButton("迁移并保存")
        migrate_btn.setToolTip("把旧工作区内容移动到新目录；同名文件跳过，不覆盖")
        migrate_btn.clicked.connect(self.on_migrate_workspace)
        row.addWidget(migrate_btn)
        wf.addRow("工作区", row)
        wf.addRow("", _hint("设置后，归档输入/待处理/归档输出/种子缓存自动指向其子目录。"))
        v.addWidget(ws)

        data, df = _group("数据目录")
        for key, label in (
            ("app.data_dir", "数据目录"),
            ("app.work_dir", "工作目录"),
            ("app.library_dir", "入库目录"),
            ("app.torrent_dir", "种子缓存目录"),
            ("download.torrent_save_dir", "一键存种子默认目录"),
            ("auth.cookie_file", "Cookie 文件"),
        ):
            self._path_row(df, key, label, key.endswith("_file"))
        v.addWidget(data)

        arch, af = _group("归档流水线目录")
        for key, label in (
            ("archive_processing.input_dir", "归档下载输入目录"),
            ("archive_processing.work_dir", "待处理解压目录"),
            ("archive_processing.output_dir", "归档输出目录"),
            ("archive_processing.index_dir", "归档索引目录（可选）"),
        ):
            self._path_row(af, key, label, False)
        v.addWidget(arch)
        v.addStretch(1)
        return page

    def _build_search(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.setSpacing(10)
        s, sf = _group("搜索默认值")
        self.default_query = QLineEdit(str(self.cfg.get("search.default_query") or ""))
        sf.addRow("默认搜索词", self.default_query)
        self.categories = QLineEdit(", ".join(self.cfg.get("search.categories") or []))
        self.categories.setToolTip("逗号分隔，例如 Doujinshi, Manga")
        sf.addRow("默认分类", self.categories)
        self.min_pages = QSpinBox()
        self.min_pages.setRange(0, 10000)
        self.min_pages.setValue(int(self.cfg.get("search.min_pages", 1)))
        sf.addRow("最少页数", self.min_pages)
        self.min_rating = QDoubleSpinBox()
        self.min_rating.setRange(0, 5)
        self.min_rating.setDecimals(2)
        self.min_rating.setValue(float(self.cfg.get("search.min_rating", 0)))
        sf.addRow("最低评分", self.min_rating)
        self.max_pages = QSpinBox()
        self.max_pages.setRange(1, 50)
        self.max_pages.setValue(int(self.cfg.get("search.max_pages_per_run", 10)))
        self.max_pages.setToolTip("24h/7d/自定义模式按时间边界自动翻页的上限")
        sf.addRow("每次最多页数", self.max_pages)
        v.addWidget(s)

        t, tf = _group("标签")
        self._path_row(tf, "tags.db_file", "标签数据库", True)
        tf.addRow("", _hint("标签排序、下载分隔线、排除上传者在主界面“标签中心”维护。"))
        v.addWidget(t)
        v.addStretch(1)
        return page

    def _build_network(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.setSpacing(10)
        p, pf = _group("代理与超时")
        self.proxy = QLineEdit(str(self.cfg.get("network.proxy") or ""))
        self.proxy.setPlaceholderText("http://127.0.0.1:10808（留空=直连）")
        pf.addRow("HTTP 代理", self.proxy)
        self.require_proxy = QCheckBox("无代理时拒绝请求")
        self.require_proxy.setChecked(bool(self.cfg.get("network.require_proxy", True)))
        pf.addRow("", self.require_proxy)
        self.timeout = QSpinBox()
        self.timeout.setRange(5, 300)
        self.timeout.setValue(int(self.cfg.get("network.timeout_s", 30)))
        pf.addRow("超时（秒）", self.timeout)
        self.user_agent = QLineEdit(str(self.cfg.get("network.user_agent") or ""))
        pf.addRow("User-Agent", self.user_agent)
        test_row = QHBoxLayout()
        self.proxy_test_btn = QPushButton("测试代理连通")
        self.proxy_test_btn.clicked.connect(self.on_test_proxy)
        self.proxy_test_label = QLabel("")
        test_row.addWidget(self.proxy_test_btn)
        test_row.addWidget(self.proxy_test_label, 1)
        pf.addRow("", test_row)
        v.addWidget(p)

        r, rf = _group("限速（避免触发站点封禁）")
        self.search_interval = QDoubleSpinBox()
        self.search_interval.setRange(0.5, 30)
        self.search_interval.setDecimals(1)
        self.search_interval.setValue(float(self.cfg.get("network.search_interval_s", 3.2)))
        rf.addRow("搜索间隔（秒）", self.search_interval)
        self.api_batch = QSpinBox()
        self.api_batch.setRange(1, 25)
        self.api_batch.setValue(int(self.cfg.get("network.api_batch_size", 25)))
        rf.addRow("API 每批条数", self.api_batch)
        self.api_pause_every = QSpinBox()
        self.api_pause_every.setRange(1, 20)
        self.api_pause_every.setValue(int(self.cfg.get("network.api_pause_every", 4)))
        rf.addRow("每几批暂停", self.api_pause_every)
        self.api_pause_s = QDoubleSpinBox()
        self.api_pause_s.setRange(0, 60)
        self.api_pause_s.setDecimals(1)
        self.api_pause_s.setValue(float(self.cfg.get("network.api_pause_s", 5.5)))
        rf.addRow("暂停秒数", self.api_pause_s)
        v.addWidget(r)
        v.addStretch(1)
        return page

    def _build_download(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.setSpacing(10)

        q, qf = _group("qBittorrent")
        self.backend = QComboBox()
        self.backend.addItems(["qb", "thunder"])
        self.backend.setCurrentText(str(self.cfg.get("download.backend", "qb")))
        qf.addRow("下载后端", self.backend)
        self.qb_url = QLineEdit(str(self.cfg.get("download.qb.url") or ""))
        qf.addRow("WebUI 地址", self.qb_url)
        self.qb_user = QLineEdit(str(self.cfg.get("download.qb.username") or ""))
        qf.addRow("用户名", self.qb_user)
        pass_row = QHBoxLayout()
        self.qb_pass = QLineEdit(str(self.cfg.get("download.qb.password") or ""))
        self.qb_pass.setEchoMode(QLineEdit.EchoMode.Password)
        pass_row.addWidget(self.qb_pass, 1)
        self.qb_pass_toggle = QPushButton("显示")
        self.qb_pass_toggle.setCheckable(True)
        self.qb_pass_toggle.toggled.connect(
            lambda on: self.qb_pass.setEchoMode(
                QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password
            )
        )
        self.qb_pass_toggle.toggled.connect(
            lambda on: self.qb_pass_toggle.setText("隐藏" if on else "显示")
        )
        pass_row.addWidget(self.qb_pass_toggle)
        qf.addRow("密码", pass_row)
        self._path_row(qf, "download.qb.save_path", "qB 保存目录", False)
        self.qb_cat = QLineEdit(str(self.cfg.get("download.qb.category") or ""))
        qf.addRow("分类", self.qb_cat)
        self.qb_max = QSpinBox()
        self.qb_max.setRange(1, 20)
        self.qb_max.setValue(int(self.cfg.get("download.qb.max_active", 2)))
        qf.addRow("最大同时下载", self.qb_max)
        self.qb_stall = QSpinBox()
        self.qb_stall.setRange(60, 86400)
        self.qb_stall.setValue(int(self.cfg.get("download.qb.stall_timeout_s", 600)))
        self.qb_stall.setToolTip("无进度超过该秒数标记停滞，两倍标记死种")
        qf.addRow("停滞判定（秒）", self.qb_stall)
        self.qb_ratio = QDoubleSpinBox()
        self.qb_ratio.setRange(0, 100)
        self.qb_ratio.setDecimals(2)
        self.qb_ratio.setValue(float(self.cfg.get("download.qb.share_ratio", 0.2)))
        qf.addRow("完成后分享率", self.qb_ratio)
        self.qb_seed = QSpinBox()
        self.qb_seed.setRange(0, 100000)
        self.qb_seed.setValue(int(self.cfg.get("download.qb.seed_minutes", 60)))
        qf.addRow("完成后做种（分钟）", self.qb_seed)
        test_row = QHBoxLayout()
        self.qb_test_btn = QPushButton("测试连接")
        self.qb_test_btn.clicked.connect(self.on_test_qb)
        self.qb_test_label = QLabel("")
        test_row.addWidget(self.qb_test_btn)
        test_row.addWidget(self.qb_test_label, 1)
        qf.addRow("", test_row)
        v.addWidget(q)

        th, tf = _group("迅雷")
        self._path_row(tf, "download.thunder.exe", "Thunder.exe", True)
        self.thunder_dir = QLineEdit(str(self.cfg.get("download.thunder.download_dir") or ""))
        tf.addRow("迅雷默认下载目录（提示）", self.thunder_dir)
        tf.addRow("", _hint("迅雷 17 无公开本地 API：发送后打开“新建任务”窗口，需在迅雷里点下载。"))
        v.addWidget(th)

        g, gf = _group("gallery-dl / 官方归档")
        self._path_row(gf, "download.gallery_dl", "gallery-dl 可执行文件", True)
        gf.addRow("", _hint("留空则使用 python -m gallery_dl。"))
        self.gdl_timeout = QSpinBox()
        self.gdl_timeout.setRange(60, 86400)
        self.gdl_timeout.setValue(int(self.cfg.get("download.gallery_dl_timeout_s", 3600)))
        gf.addRow("gallery-dl 超时（秒）", self.gdl_timeout)
        self.archiver_max = QDoubleSpinBox()
        self.archiver_max.setRange(1, 10000)
        self.archiver_max.setDecimals(1)
        self.archiver_max.setValue(float(self.cfg.get("download.archiver_max_size_mb", 50)))
        self.archiver_max.setToolTip("批量归档时超过该大小的包会被跳过")
        gf.addRow("Archiver 单包上限（MiB）", self.archiver_max)
        v.addWidget(g)
        v.addStretch(1)
        return page

    def _build_archive(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.setSpacing(10)
        e, ef = _group("解压程序")
        self.extractor = QComboBox()
        self.extractor.addItems(["auto", "builtin", "7z", "winrar", "bandizip"])
        self.extractor.setCurrentText(str(self.cfg.get("archive.extractor", "auto")))
        self.extractor.setToolTip("auto 优先外部程序；builtin 仅支持 ZIP/CBZ")
        ef.addRow("解压程序", self.extractor)
        for key, label in (
            ("archive.seven_zip", "7-Zip 路径"),
            ("archive.winrar", "WinRAR 路径"),
            ("archive.bandizip", "Bandizip 路径"),
        ):
            self._path_row(ef, key, label, True)
        v.addWidget(e)

        n, nf = _group("命名")
        self.title_prefer = QComboBox()
        self.title_prefer.addItems(["jpn", "original"])
        self.title_prefer.setCurrentText(str(self.cfg.get("naming.title_prefer", "jpn")))
        self.title_prefer.setToolTip("jpn 优先日文标题；original 优先罗马字/英文")
        nf.addRow("标题偏好", self.title_prefer)
        self.img_width = QSpinBox()
        self.img_width.setRange(1, 8)
        self.img_width.setValue(int(self.cfg.get("naming.image_number_width", 5)))
        nf.addRow("图片编号位数", self.img_width)
        self.keep_uncensored = QCheckBox("保留“无修”标记")
        self.keep_uncensored.setChecked(bool(self.cfg.get("naming.keep_uncensored", True)))
        nf.addRow("", self.keep_uncensored)
        self._path_row(nf, "naming.aren_preset", "Advanced Renamer 预设", True)
        v.addWidget(n)

        p, pf = _group("打包")
        from ..organizer.pack import ZIP_LEVEL_LABELS, configured_zip_level
        self.zip_level = QComboBox()
        for lv, text in ZIP_LEVEL_LABELS:
            self.zip_level.addItem(text, lv)
        idx = self.zip_level.findData(configured_zip_level(self.cfg))
        self.zip_level.setCurrentIndex(idx if idx >= 0 else 0)
        self.zip_level.setToolTip("默认 Level 0 仅存储最快；Level 1-9 为 deflate，数值越大越慢、体积越小")
        pf.addRow("ZIP 压缩程度", self.zip_level)
        pf.addRow("", _hint("默认仅打包（Level 0）节省时间；需要更小体积时再选 1-9。"))
        v.addWidget(p)
        v.addStretch(1)
        return page

    def _build_logging(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        l, lf = _group("日志")
        self.log_level = QComboBox()
        self.log_level.addItems(["DEBUG", "INFO", "WARNING", "ERROR"])
        self.log_level.setCurrentText(str(self.cfg.get("logging.level", "INFO")).upper())
        lf.addRow("日志级别", self.log_level)
        self._path_row(lf, "logging.file", "日志文件", True)
        v.addWidget(l)
        v.addStretch(1)
        return page

    # ---------------------------------------------------------------- helpers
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

    def _run_test(self, btn: QPushButton, label: QLabel, fn) -> None:
        btn.setEnabled(False)
        label.setText("测试中…")
        worker = Worker(fn)
        self._workers.add(worker)

        def done(result):
            self._workers.discard(worker)
            btn.setEnabled(True)
            label.setText(str(result))

        def failed(msg):
            self._workers.discard(worker)
            btn.setEnabled(True)
            label.setText(f"失败：{msg.splitlines()[0][:120]}")

        worker.signals.done.connect(done)
        worker.signals.error.connect(failed)
        QThreadPool.globalInstance().start(worker)

    def on_test_proxy(self) -> None:
        proxy = self.proxy.text().strip()

        def work():
            client = HttpClient(proxy=proxy or None, timeout=8, require_proxy=False)
            client.preflight()
            return "代理可达" if proxy else "直连（未设代理）"

        self._run_test(self.proxy_test_btn, self.proxy_test_label, work)

    def on_test_qb(self) -> None:
        url = self.qb_url.text().strip()
        user = self.qb_user.text().strip()
        pwd = self.qb_pass.text()

        def work():
            if not url:
                return "未填写 WebUI 地址"
            client = QbClient(url, user, pwd, timeout=8)
            client.login()
            return f"连接成功：qB {client.app_version()}"

        self._run_test(self.qb_test_btn, self.qb_test_label, work)

    # ---------------------------------------------------------------- actions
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
        _set(raw, "network.user_agent", self.user_agent.text().strip())
        _set(raw, "network.search_interval_s", self.search_interval.value())
        _set(raw, "network.api_batch_size", self.api_batch.value())
        _set(raw, "network.api_pause_every", self.api_pause_every.value())
        _set(raw, "network.api_pause_s", self.api_pause_s.value())
        _set(raw, "download.backend", self.backend.currentText())
        _set(raw, "download.qb.url", self.qb_url.text().strip())
        _set(raw, "download.qb.username", self.qb_user.text().strip())
        _set(raw, "download.qb.password", self.qb_pass.text())
        _set(raw, "download.qb.category", self.qb_cat.text().strip())
        _set(raw, "download.qb.max_active", self.qb_max.value())
        _set(raw, "download.qb.stall_timeout_s", self.qb_stall.value())
        _set(raw, "download.qb.share_ratio", self.qb_ratio.value())
        _set(raw, "download.qb.seed_minutes", self.qb_seed.value())
        _set(raw, "download.gallery_dl_timeout_s", self.gdl_timeout.value())
        _set(raw, "download.archiver_max_size_mb", self.archiver_max.value())
        _set(raw, "download.thunder.download_dir", self.thunder_dir.text().strip())
        _set(raw, "archive.extractor", self.extractor.currentText())
        _set(raw, "naming.title_prefer", self.title_prefer.currentText())
        _set(raw, "naming.image_number_width", self.img_width.value())
        _set(raw, "naming.keep_uncensored", self.keep_uncensored.isChecked())
        lv = int(self.zip_level.currentData())
        _set(raw, "pack.zip_level", lv)
        _set(raw, "pack.zip_compression", "stored" if lv == 0 else "deflate")
        _set(raw, "search.default_query", self.default_query.text().strip())
        categories = [c.strip() for c in self.categories.text().split(",") if c.strip()]
        if not categories:
            QMessageBox.warning(self, "设置", "默认分类至少保留一个。")
            return
        _set(raw, "search.categories", categories)
        _set(raw, "search.min_pages", self.min_pages.value())
        _set(raw, "search.min_rating", self.min_rating.value())
        _set(raw, "search.max_pages_per_run", self.max_pages.value())
        _set(raw, "logging.level", self.log_level.currentText())
        try:
            self.cfg.save()
            self.service.reload()
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "保存失败", str(exc))
            return
        QMessageBox.information(self, "设置", "已保存并应用。")
        self.accept()
