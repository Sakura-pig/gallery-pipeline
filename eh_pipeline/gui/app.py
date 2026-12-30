# -*- coding: utf-8 -*-
"""PySide6 GUI styled after the E-Hentai gallery list."""
from __future__ import annotations

import sys
import webbrowser
from typing import Any, Callable

from PySide6.QtCore import QDate, QThreadPool, QTimer, Qt
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDialogButtonBox, QDockWidget,
    QDoubleSpinBox, QFileDialog, QFormLayout, QFrame, QHBoxLayout,
    QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox, QPlainTextEdit,
    QPushButton, QSpinBox, QStatusBar, QTabWidget, QTableWidget,
    QTableWidgetItem, QToolButton, QVBoxLayout, QWidget,
)

from ..config import Config
from .archive_page import ArchivePage
from .datepicker import DatePicker
from .extract_pack_page import ExtractPackPage
from .front_tail_page import FrontTailPage
from .login import LoginDialog
from .service import Service
from .settings import SettingsDialog
from .simple_rename_page import SimpleRenamePage
from .tagcenter import TagCenterDialog
from .ui_theme import (
    APP_QSS, danger, data_table, page_banner, primary, toolbar_row, vsep,
)
from .widgets import GalleryList, ThumbCache
from .workers import Worker

CATEGORY_BUTTONS = [
    ("同人志", "Doujinshi", "#e53935"),
    ("漫画", "Manga", "#fb8c00"),
    ("画师CG", "Artist CG", "#fdd835"),
    ("游戏CG", "Game CG", "#43a047"),
    ("杂项", "Misc", "#607d8b"),
]

STYLE = APP_QSS

# Workflow order shown on the tabs; tooltips explain each stage.
TAB_STEPS = [
    ("① 画廊", "搜索画廊、按标签/分类/时间过滤，收集种子或加入下载"),
    ("② 下载", "qBittorrent 任务队列：同步进度、批量加入、挂起迅雷"),
    ("③ 无种待办", "没有种子的画廊：打开归档页（GP）或 gallery-dl 采集"),
    ("④ 包名处理", "扫描压缩包 → 人工审核包名 → 重命名/解压"),
    ("⑤ 解压/打包", "下载目录解压到待处理；人工整理后打包到归档"),
    ("⑥ 首尾图片", "以大缩略图查看待处理文件夹的首尾图片：移出不需要的页面或恢复已移出图片"),
    ("⑦ 简单重命名", "按 常用.aren 规则清理标记/替换标记/重新编号：先预览，再应用，可撤销"),
]

JOB_STATE_COLORS = {
    "COMPLETED": "#2e7d32",
    "DOWNLOADING": "#1565c0",
    "QUEUED": "#6b5d3e",
    "PLANNED": "#6b5d3e",
    "STALLED": "#b26a00",
    "FAILED": "#a33a2a",
    "DEAD": "#a33a2a",
}


def _table(headers: list[str]) -> QTableWidget:
    return data_table(headers)


class TagCell(QWidget):
    def __init__(self, tags: list[str], service, limit: int = 6):
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(3)
        for tag in tags[:limit]:
            text, color, tip = service.tag_display(tag)
            lab = QLabel(text)
            lab.setToolTip(tip)
            lab.setStyleSheet(
                f"background:{color}; color:#111; border-radius:3px;"
                " padding:1px 4px; font-size:11px;"
            )
            layout.addWidget(lab)
        layout.addStretch(1)


class _PickGalleryDialog(QDialog):
    """Pick a gallery from the current manual TODO list (no raw gid typing)."""

    def __init__(self, parent, rows: list[dict], title: str, with_method: bool = False):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(560, 220 if with_method else 140)
        self.gid = 0
        self.method = "archiver"
        self.range_spec = ""
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.combo = QComboBox()
        for r in rows:
            self.combo.addItem(f"{r['gid']}  {str(r.get('title') or '')[:60]}", int(r["gid"]))
        form.addRow("选择画廊", self.combo)
        if with_method:
            self.method_combo = QComboBox()
            self.method_combo.addItem("归档页（官方，手动 GP）", "archiver")
            self.method_combo.addItem("gallery-dl 采集", "gp")
            form.addRow("方式", self.method_combo)
            self.range_edit = QLineEdit()
            self.range_edit.setPlaceholderText("可空，例如 1-50")
            self.range_edit.setEnabled(False)
            self.method_combo.currentIndexChanged.connect(
                lambda i: self.range_edit.setEnabled(self.method_combo.itemData(i) == "gp")
            )
            form.addRow("页范围", self.range_edit)
        layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("确定")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self._ok)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _ok(self) -> None:
        if self.combo.count() == 0:
            QMessageBox.information(self, "选择", "当前没有无种待办")
            return
        self.gid = int(self.combo.currentData())
        if hasattr(self, "method_combo"):
            self.method = self.method_combo.currentData()
            self.range_spec = self.range_edit.text().strip()
        self.accept()


class MainWindow(QMainWindow):
    def __init__(self, cfg: Config):
        super().__init__()
        self.cfg = cfg
        self.service = Service(cfg)
        self.pool = QThreadPool.globalInstance()
        self._workers: set[Worker] = set()
        self.thumbs = ThumbCache(self.service, self)
        self.setWindowTitle("E-Hentai Pipeline")
        self.resize(1500, 920)
        self.setStyleSheet(STYLE)

        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_header())
        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)
        self.setCentralWidget(central)
        self._build_search()
        self._build_downloads()
        self._build_manual()
        self.archive_page = ArchivePage(cfg, self)
        self.tabs.addTab(self.archive_page, TAB_STEPS[3][0])
        self.extract_pack_page = ExtractPackPage(cfg, self)
        self.tabs.addTab(self.extract_pack_page, TAB_STEPS[4][0])
        self.front_tail_page = FrontTailPage(cfg, self)
        self.tabs.addTab(self.front_tail_page, TAB_STEPS[5][0])
        self.simple_rename_page = SimpleRenamePage(cfg, self)
        self.tabs.addTab(self.simple_rename_page, TAB_STEPS[6][0])
        self.tabs.currentChanged.connect(self._on_tab_changed)
        for i, (_, tip) in enumerate(TAB_STEPS):
            self.tabs.setTabToolTip(i, tip)

        self.log_box = QPlainTextEdit()
        self.log_box.setReadOnly(True)
        self.log_dock = QDockWidget("运行日志", self)
        self.log_dock.setWidget(self.log_box)
        self.log_dock.setFeatures(
            QDockWidget.DockWidgetMovable | QDockWidget.DockWidgetFloatable
        )
        self.addDockWidget(Qt.BottomDockWidgetArea, self.log_dock)
        self.log_dock.setMinimumHeight(120)
        # Hidden by default so the data area gets the space; header button toggles.
        self.log_dock.hide()
        self.log_btn.toggled.connect(self.log_dock.setVisible)
        self.log_dock.visibilityChanged.connect(self.log_btn.setChecked)

        self.setStatusBar(QStatusBar())
        self.status_counts = QLabel("")
        self.statusBar().addPermanentWidget(self.status_counts)
        self.statusBar().showMessage("就绪")
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh_jobs)
        self.timer.start(5000)
        self.refresh_jobs()
        self.refresh_manual()

    # ------------------------------------------------------------------ header
    def _build_header(self) -> QWidget:
        bar = QFrame()
        bar.setObjectName("header")
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(14, 8, 14, 8)
        title = QLabel("E-Hentai Pipeline")
        title.setStyleSheet("font-size:19px; font-weight:700; color:#5a4a2f;")
        sub = QLabel("搜索 → 下载 → 无种待办 → 包名处理 → 解压/打包")
        sub.setStyleSheet("color:#8a7b56;")
        layout.addWidget(title)
        layout.addWidget(sub)
        layout.addStretch(1)
        self.auth_label = QLabel(self.service.auth_hint())
        self.auth_label.setStyleSheet("color:#6b5d3e;")
        login = QPushButton("登录")
        login.setToolTip("导入 Cookie / 登录账号")
        login.clicked.connect(self.on_login)
        settings = QPushButton("设置")
        settings.setToolTip("路径、网络、下载后端等程序设置")
        settings.clicked.connect(self.on_settings)
        self.log_btn = QToolButton()
        self.log_btn.setText("日志")
        self.log_btn.setCheckable(True)
        self.log_btn.setToolTip("显示/隐藏底部运行日志")
        layout.addWidget(self.auth_label)
        layout.addWidget(vsep())
        layout.addWidget(login)
        layout.addWidget(settings)
        layout.addWidget(self.log_btn)
        return bar

    # ------------------------------------------------------------------ search
    def _build_search(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        layout.addWidget(page_banner(
            "画廊搜索",
            "输入关键词扫描 → 用分类/页数/评分/时间过滤 → 对结果收集种子或加入下载。"
            "标签下载规则在“标签中心”维护。",
        ))

        bar = QFrame()
        bar.setObjectName("filterBar")
        bar_layout = QVBoxLayout(bar)
        bar_layout.setContentsMargins(8, 6, 8, 6)
        bar_layout.setSpacing(6)

        # Row 1: query + pages + scan + tag center.
        row1 = QHBoxLayout()
        self.query = QLineEdit(str(self.cfg.get("search.default_query", "language:chinese")))
        self.query.setMinimumWidth(360)
        self.query.setPlaceholderText("搜索词，例如 language:chinese")
        self.query.returnPressed.connect(self.on_scan)
        self.pages = QSpinBox()
        self.pages.setRange(1, 50)
        self.pages.setValue(1)
        self.pages.setToolTip("24h/7d/自定义会按时间边界自动翻页，最多到这里")
        scan = QPushButton("扫描")
        primary(scan)
        scan.setToolTip("按当前条件扫描画廊（回车同效）")
        scan.clicked.connect(self.on_scan)
        tags = QPushButton("标签中心")
        tags.setToolTip("标签排序、下载分隔线、排除上传者")
        tags.clicked.connect(self.on_tag_center)
        row1.addWidget(QLabel("搜索"))
        row1.addWidget(self.query, 1)
        row1.addWidget(QLabel("最多页"))
        row1.addWidget(self.pages)
        row1.addWidget(scan)
        row1.addWidget(vsep())
        row1.addWidget(tags)
        bar_layout.addLayout(row1)

        # Row 2: categories + numeric filters.
        row2 = QHBoxLayout()
        row2.addWidget(QLabel("分类"))
        self.cat_buttons: dict[str, QPushButton] = {}
        default_cats = set(self.cfg.get("search.categories") or [])
        for label, value, color in CATEGORY_BUTTONS:
            b = QPushButton(label)
            b.setCheckable(True)
            b.setChecked(value in default_cats)
            b.setToolTip(f"{value}：点击切换是否参与扫描")
            b.setStyleSheet(
                f"QPushButton {{ background:{color}; color:#111; border:1px solid #b9ad8d; }}"
                f"QPushButton:checked {{ border:2px solid #5a4a2f; font-weight:bold; }}"
            )
            b.setFixedHeight(26)
            self.cat_buttons[value] = b
            row2.addWidget(b)
        row2.addWidget(vsep())
        self.min_pages = QSpinBox()
        self.min_pages.setRange(0, 10000)
        self.min_pages.setValue(int(self.cfg.get("search.min_pages", 1)))
        self.min_pages.setToolTip("页数少于该值的画廊会被过滤")
        self.min_rating = QDoubleSpinBox()
        self.min_rating.setRange(0, 5)
        self.min_rating.setDecimals(2)
        self.min_rating.setToolTip("评分低于该值的画廊会被过滤")
        row2.addWidget(QLabel("最少页"))
        row2.addWidget(self.min_pages)
        row2.addWidget(QLabel("评分≥"))
        row2.addWidget(self.min_rating)
        row2.addStretch(1)
        bar_layout.addLayout(row2)

        # Row 3: time window + display mode.
        row3 = QHBoxLayout()
        self.time_mode = QComboBox()
        self.time_mode.addItems(["自上次扫描", "最近 24h", "最近 7d", "自定义"])
        self.time_mode.setToolTip("按发布时间过滤；自定义需填写起止日期")
        self.after = DatePicker("YYYY-MM-DD")
        self.before = DatePicker("YYYY-MM-DD")
        self.display_mode = QComboBox()
        self.display_mode.addItems(list(GalleryList.MODES))
        self.display_mode.setCurrentText("紧凑 + 标签")
        self.display_mode.setToolTip("结果列表的显示密度")
        row3.addWidget(QLabel("时间"))
        row3.addWidget(self.time_mode)
        row3.addWidget(QLabel("起"))
        row3.addWidget(self.after)
        row3.addWidget(QLabel("止"))
        row3.addWidget(self.before)
        row3.addStretch(1)
        row3.addWidget(QLabel("显示"))
        row3.addWidget(self.display_mode)
        bar_layout.addLayout(row3)
        layout.addWidget(bar)

        self.gallery_list = GalleryList(
            self.service, self.thumbs,
            on_collect=self.on_collect,
            on_download=self.on_enqueue,
            on_open=self.on_open,
        )
        self.display_mode.currentTextChanged.connect(self.gallery_list.set_mode)
        layout.addWidget(self.gallery_list, 1)

        bottom = QHBoxLayout()
        self.result_label = QLabel("尚未扫描")
        bottom.addWidget(self.result_label, 1)
        save_torrents = QPushButton("一键存种子")
        save_torrents.setToolTip("把所有扫描结果的 .torrent 存到设置里的默认目录")
        save_torrents.clicked.connect(lambda: self.on_save_torrents(False))
        save_as = QPushButton("存到…")
        save_as.setToolTip("选择目标文件夹后保存所有 .torrent")
        save_as.clicked.connect(lambda: self.on_save_torrents(True))
        clear = QPushButton("清空结果")
        danger(clear)
        clear.setToolTip("只清空当前列表显示，不删除数据库记录")
        clear.clicked.connect(lambda: self.gallery_list.set_rows([]))
        bottom.addWidget(save_torrents)
        bottom.addWidget(save_as)
        bottom.addWidget(vsep())
        bottom.addWidget(clear)
        layout.addLayout(bottom)
        self.tabs.addTab(page, TAB_STEPS[0][0])

    # --------------------------------------------------------------- downloads
    def _build_downloads(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        layout.addWidget(page_banner(
            "下载队列",
            "管理 qBittorrent 任务：同步进度、把 READY 画廊批量加入下载，"
            "或将扫描结果批量送入迅雷任务组。清空列表不会删除 qB 任务或文件。",
        ))
        sync = QPushButton("同步 qB")
        sync.setToolTip("从 qBittorrent 拉取最新进度/状态")
        sync.clicked.connect(self.on_sync)
        refresh = QPushButton("刷新")
        refresh.setToolTip("重新读取本地任务记录")
        refresh.clicked.connect(self.refresh_jobs)
        all_btn = QPushButton("全部加入下载")
        primary(all_btn)
        all_btn.setToolTip("把所有 READY 状态的画廊加入 qB 下载队列")
        all_btn.clicked.connect(self.on_enqueue_all)
        batch_thunder = QPushButton("批量挂起迅雷")
        batch_thunder.setToolTip("把当前扫描结果中所有有种子的画廊批量送入迅雷任务组")
        batch_thunder.clicked.connect(self.on_batch_thunder)
        clear = QToolButton()
        clear.setText("清空列表")
        clear.setToolTip("只清空界面/数据库记录，不删除 qB 任务或文件")
        clear.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(clear)
        menu.addAction("清空已完成/失败", lambda: self.on_clear_jobs(False))
        menu.addAction("清空全部（不删 qB 任务）", lambda: self.on_clear_jobs(True))
        clear.setMenu(menu)
        self.job_count_label = QLabel("")
        self.job_count_label.setObjectName("hint")
        bar = toolbar_row(sync, refresh, None, all_btn, batch_thunder, None, clear)
        bar.addStretch(1)
        bar.addWidget(self.job_count_label)
        layout.addLayout(bar)
        self.job_table = _table(["ID", "GID", "标题", "状态", "进度", "速度", "错误"])
        self.job_table.setColumnWidth(0, 44)
        self.job_table.setColumnWidth(1, 70)
        self.job_table.setColumnWidth(2, 480)
        self.job_table.setColumnWidth(3, 110)
        self.job_table.setColumnWidth(4, 70)
        self.job_table.setColumnWidth(5, 90)
        layout.addWidget(self.job_table, 1)
        self.tabs.addTab(page, TAB_STEPS[1][0])

    # ------------------------------------------------------------------ manual
    def _build_manual(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        layout.addWidget(page_banner(
            "无种待办",
            "没有可用种子的画廊在这里处理：打开官方归档页（消耗 GP）或 gallery-dl 采集。"
            "下载成功后自动移出待办；“批量归档”会先预览大小和 GP 再确认。",
        ))
        bar = QHBoxLayout()
        bar.addWidget(QLabel("显示"))
        self.manual_mode = QComboBox()
        self.manual_mode.addItems(list(GalleryList.MODES))
        self.manual_mode.setCurrentText("紧凑 + 标签")
        self.manual_mode.setToolTip("待办列表的显示密度")
        bar.addWidget(self.manual_mode)
        bar.addStretch(1)
        nontorrent = QPushButton("无种下载…")
        nontorrent.setToolTip("按 gid 手动选择：归档页或 gallery-dl 单本采集")
        nontorrent.clicked.connect(self.on_nontorrent)
        batch_archiver = QPushButton("批量归档")
        primary(batch_archiver)
        batch_archiver.setToolTip("批量检查官方 Archiver 大小/GP，确认后下载")
        batch_archiver.clicked.connect(self.on_archiver_batch)
        retry_archiver = QPushButton("重试归档")
        retry_archiver.setToolTip("重置已解锁会话后重试，可能再次消耗 GP")
        retry_archiver.clicked.connect(self.on_archiver_retry)
        export = QPushButton("导出 CSV")
        export.setToolTip("导出当前待办到 data/exports/manual.csv")
        export.clicked.connect(self.on_export_manual)
        refresh = QPushButton("刷新")
        refresh.clicked.connect(self.refresh_manual)
        clear = QPushButton("清空待办")
        danger(clear)
        clear.setToolTip("只清空当前 TODO 待办，不删除已下载/已跳过的历史")
        clear.clicked.connect(self.on_clear_manual)
        for w in (nontorrent, batch_archiver, retry_archiver, None,
                  export, refresh, None, clear):
            bar.addWidget(vsep() if w is None else w)
        layout.addLayout(bar)
        self.manual_list = GalleryList(
            self.service, self.thumbs,
            on_collect=lambda gid: None,
            on_download=lambda gid: None,
            on_open=self.on_open_manual,
            action_mode="manual",
            on_secondary=self.on_manual_secondary,
            on_nontorrent=self.on_manual_nontorrent,
        )
        self.manual_mode.currentTextChanged.connect(self.manual_list.set_mode)
        layout.addWidget(self.manual_list, 1)
        self.manual_label = QLabel("")
        self.manual_label.setObjectName("hint")
        layout.addWidget(self.manual_label)
        self.tabs.addTab(page, TAB_STEPS[2][0])

    # ------------------------------------------------------------- utilities
    def _on_tab_changed(self, index: int) -> None:
        widget = self.tabs.widget(index)
        if widget is self.front_tail_page:
            self.front_tail_page.refresh()
        elif widget is self.simple_rename_page:
            self.simple_rename_page.refresh_preview()
        elif widget is self.extract_pack_page:
            self.extract_pack_page.refresh()

    def log(self, message: str) -> None:
        self.log_box.appendPlainText(message)
        self.statusBar().showMessage(message[:120])

    def _run(self, fn: Callable[..., Any], *args: Any,
             on_done: Callable[[Any], None] | None = None) -> None:
        worker = Worker(fn, *args)
        self._workers.add(worker)

        def done(r):
            self._workers.discard(worker)
            self.log("完成")
            if on_done:
                on_done(r)

        def failed(e):
            self._workers.discard(worker)
            self.log(f"错误: {e}")
            QMessageBox.warning(self, "错误", e[:800])

        worker.signals.done.connect(done)
        worker.signals.error.connect(failed)
        self.pool.start(worker)

    def selected_categories(self) -> set[str]:
        return {v for v, b in self.cat_buttons.items() if b.isChecked()}

    def _url(self, gid: int) -> str:
        row = self.service.db.get_gallery(gid)
        return f"https://e-hentai.org/g/{gid}/{row['token']}/" if row else ""

    # ---------------------------------------------------------------- actions
    def on_scan(self) -> None:
        cats = self.selected_categories()
        mode = ["since_last_scan", "24h", "7d", "custom"][self.time_mode.currentIndex()]
        if mode == "custom":
            for label, picker in (("after", self.after), ("before", self.before)):
                text = picker.text().strip()
                if text and not QDate.fromString(text, "yyyy-MM-dd").isValid():
                    QMessageBox.warning(self, "日期格式", f"{label} 需要 YYYY-MM-DD")
                    return
        self.log(f"扫描: {self.query.text()} / {self.pages.value()} 页 / {mode}")
        self._run(
            self.service.scan,
            self.query.text(), self.pages.value(), cats,
            self.min_pages.value(), self.min_rating.value(),
            mode, self.after.text().strip(), self.before.text().strip(),
            on_done=self.fill_search,
        )

    def fill_search(self, result: dict[str, Any]) -> None:
        rows = result.get("rows", [])
        stats = result.get("stats", {})
        self.gallery_list.set_rows(rows)
        self.result_label.setText(
            f"命中 {len(rows)} 个 · seen {stats.get('seen', 0)} · "
            f"页 {stats.get('pages_fetched', 0)} · "
            f"tag拒绝 {stats.get('tag', 0)} · time拒绝 {stats.get('time', 0)}"
        )
        self.log(f"扫描完成: {len(rows)} 个")
        self.refresh_manual()
        self.tabs.setCurrentIndex(0)

    def on_collect(self, gid: int) -> None:
        self.log(f"收集种子: {gid}")
        self._run(self.service.collect, gid, on_done=lambda r: self.log(f"结果: {r}"))

    def on_enqueue(self, gid: int) -> None:
        self.log(f"加入下载: {gid}")
        self._run(self.service.enqueue, gid,
                  on_done=lambda r: (self.log(f"job: {r}"), self.refresh_jobs()))

    def on_batch_thunder(self) -> None:
        if not self.service.thunder or not self.service.thunder.available:
            QMessageBox.warning(self, "批量迅雷", "未配置可用的 Thunder.exe，请先在设置里填写。")
            return
        rows = [r for r in self.gallery_list.rows if int(r.get("torrents") or 0) > 0]
        if not rows:
            QMessageBox.information(self, "批量迅雷", "当前扫描结果中没有带种子的画廊。")
            return
        answer = QMessageBox.question(
            self, "批量挂起迅雷",
            f"把 {len(rows)} 个有种子画廊批量发送到迅雷？\n"
            "迅雷会打开一个任务组窗口；点“稍后查看”可批量挂起，点“立即下载”直接开始。",
        )
        if answer != QMessageBox.Yes:
            return
        gids = [int(r["gid"]) for r in rows]
        self.log(f"批量迅雷: {len(gids)} 个")
        self._run(
            self.service.send_batch_to_thunder, gids,
            on_done=self._on_batch_thunder_done,
        )

    def _on_batch_thunder_done(self, result: dict[str, Any]) -> None:
        self.log(
            f"迅雷批量完成: ok {result['ok']} / skip {result['skip']} "
            f"/ fail {result['fail']}"
        )
        msg = (
            f"已发送 {result['ok']} 个，跳过 {result['skip']} 个，失败 {result['fail']} 个。\n"
            "迅雷里会显示一个任务组；点“稍后查看”批量挂起，或“立即下载”。"
        )
        if result["errors"]:
            msg += "\n\n" + "\n".join(result["errors"][:5])
        QMessageBox.information(self, "批量挂起迅雷", msg)

    def on_thunder(self, gid: int) -> None:
        self.log(f"发送到迅雷: {gid}")
        self._run(
            self.service.send_to_thunder, gid,
            on_done=lambda r: (
                self.log(f"迅雷已打开: {r['name'][:50]} ({r['infohash'][:8]})"),
                QMessageBox.information(
                    self, "发送到迅雷",
                    "已打开迅雷“新建任务”窗口。\n"
                    "请在迅雷里确认文件并点“下载”。\n"
                    "保存目录使用迅雷自身的默认目录设置。",
                ),
            ),
        )

    def on_open(self, gid: int) -> None:
        webbrowser.open(self._url(gid))

    def on_login(self) -> None:
        dlg = LoginDialog(self.service, self)
        if dlg.exec():
            self.auth_label.setText(f"已登录：{dlg.account or 'ok'}")
            self.thumbs.refresh_http()
        else:
            self.auth_label.setText(self.service.auth_hint())

    def on_tag_center(self) -> None:
        dlg = TagCenterDialog(self.service, self)
        if dlg.exec() and dlg.saved:
            self.log("标签中心已保存")
            self.refresh_manual()

    def on_settings(self) -> None:
        dlg = SettingsDialog(self.service, self)
        if dlg.exec():
            self.log("程序设置已更新")
            self.thumbs.refresh_http()
            self.refresh_jobs()
            self.refresh_manual()
            self.archive_page.refresh_paths()
            self.extract_pack_page.refresh_paths()
            self.extract_pack_page.refresh()
            self.front_tail_page.refresh()
            self.simple_rename_page.refresh_preview()
            self.auth_label.setText(self.service.auth_hint())

    def on_save_torrents(self, choose_dir: bool) -> None:
        gids = [int(r["gid"]) for r in self.gallery_list.rows
                if int(r.get("torrents") or 0) > 0]
        if not gids:
            self.log("没有带种子的扫描结果可保存")
            return
        target = None
        if choose_dir:
            path = QFileDialog.getExistingDirectory(
                self, "选择种子保存文件夹",
                str(self.cfg.path("download.torrent_save_dir")),
            )
            if not path:
                return
            target = path
        self.log(f"保存种子: {len(gids)} 个画廊 → {target or '默认目录'}")
        self._run(
            self.service.save_torrents, gids, target,
            on_done=lambda r: self._on_saved_torrents(r),
        )

    def _on_saved_torrents(self, result: dict[str, Any]) -> None:
        self.log(
            f"种子保存完成: ok {result['ok']} / skip {result['skip']} / fail {result['fail']} "
            f"→ {result['dir']}"
        )
        if result["errors"]:
            self.log("失败样例: " + " | ".join(result["errors"][:5]))
        QMessageBox.information(
            self, "保存种子",
            f"成功 {result['ok']} 个，跳过 {result['skip']} 个，失败 {result['fail']} 个。\n"
            f"目录：{result['dir']}",
        )

    # --------------------------------------------------------------- downloads
    def refresh_jobs(self) -> None:
        rows = self.service.jobs()
        t = self.job_table
        t.setUpdatesEnabled(False)
        t.setRowCount(len(rows))
        active = 0
        for i, r in enumerate(rows):
            state = str(r["state"])
            if state in {"QUEUED", "DOWNLOADING", "STALLED", "PLANNED"}:
                active += 1
            vals = [
                r["id"], r["gid"], r["title"], state,
                f"{r['progress'] * 100:.1f}%", f"{r['speed'] / 1024:.0f} KB/s", r["error"],
            ]
            for j, v in enumerate(vals):
                item = QTableWidgetItem(str(v))
                item.setToolTip(str(v))
                if j == 3:
                    color = JOB_STATE_COLORS.get(state)
                    if color:
                        item.setForeground(QColor(color))
                if j in (4, 5):
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                t.setItem(i, j, item)
        t.setUpdatesEnabled(True)
        self.job_count_label.setText(f"共 {len(rows)} 条 · 进行中 {active}")
        self._update_status_counts()

    def _update_status_counts(self) -> None:
        try:
            jobs = self.service.jobs()
            active = sum(
                1 for j in jobs if j["state"] in {"QUEUED", "DOWNLOADING", "STALLED"}
            )
            todo = len(self.service.db.list_manual("TODO"))
            self.status_counts.setText(f"下载中 {active} · 无种待办 {todo}")
        except Exception:  # noqa: BLE001
            pass

    def on_sync(self) -> None:
        self.log("同步 qB...")
        self._run(self.service.sync,
                  on_done=lambda r: (self.log(f"同步: {len(r)} 条"), self.refresh_jobs()))

    def on_clear_jobs(self, all_jobs: bool) -> None:
        if all_jobs:
            answer = QMessageBox.question(
                self, "清空下载列表",
                "清空所有下载记录？\n只清空界面/数据库记录，不会删除 qBittorrent 里的任务或文件。",
            )
            if answer != QMessageBox.Yes:
                return
        n = self.service.clear_jobs(all_jobs)
        self.log(f"清空下载列表: {n} 条")
        self.refresh_jobs()

    def on_enqueue_all(self) -> None:
        gids = self.service.ready_galleries()
        if not gids:
            self.log("没有 READY 的画廊")
            return

        def work():
            out = []
            for gid in gids:
                try:
                    out.append((gid, self.service.enqueue(gid)))
                except Exception as exc:  # noqa: BLE001
                    out.append((gid, str(exc)))
            return out

        self.log(f"批量加入: {len(gids)} 个")
        self._run(work, on_done=lambda r: (self.log(f"批量完成: {r}"), self.refresh_jobs()))

    # ------------------------------------------------------------------ manual
    def refresh_manual(self) -> None:
        rows = self.service.manual()
        self.manual_list.set_rows(rows)
        self.manual_label.setText(f"待办 {len(rows)} 条 · 下载成功或标记已下载后自动移出")
        self._update_status_counts()

    def on_open_manual(self, gid: int) -> None:
        webbrowser.open(self._url(gid))

    def on_nontorrent(self) -> None:
        rows = self.service.manual()
        if not rows:
            QMessageBox.information(self, "无种下载", "当前没有无种待办")
            return
        dlg = _PickGalleryDialog(self, rows, "无种下载", with_method=True)
        if not dlg.exec():
            return
        gid = dlg.gid
        if dlg.method == "archiver":
            try:
                url = self.service.open_archiver(gid)
                self.log(f"打开归档页: {url}")
            except Exception as exc:  # noqa: BLE001
                QMessageBox.warning(self, "归档页", str(exc))
            return
        self.log(f"gallery-dl 开始: {gid}")
        self._run(
            self.service.download_no_torrent, gid,
            dlg.range_spec or None,
            on_done=lambda r: self._nontorrent_done(gid, r),
        )

    def _nontorrent_done(self, gid: int, result) -> None:
        self.service.remove_manual(gid)
        self.log(f"无种下载完成，已从待办删除: {gid} -> {result.get('path')}")
        self.refresh_manual()

    def on_manual_secondary(self, gid: int, action: str) -> None:
        if action == "downloaded":
            self.service.mark_downloaded(gid)
            self.service.remove_manual(gid)
            self.log(f"已下载并删除待办: {gid}")
        elif action == "skip":
            self.service.skip_manual(gid)
            self.log(f"跳过: {gid}")
        self.refresh_manual()

    def on_manual_nontorrent(self, gid: int, method: str) -> None:
        if method == "archiver":
            try:
                url = self.service.open_archiver(gid)
                self.log(f"打开归档页: {url}")
            except Exception as exc:  # noqa: BLE001
                QMessageBox.warning(self, "归档页", str(exc))
            return
        if method != "gp":
            return
        self.log(f"gallery-dl 开始: {gid}")
        self._run(
            self.service.download_no_torrent, gid, None,
            on_done=lambda r: self._manual_nontorrent_done(gid, r),
        )

    def _manual_nontorrent_done(self, gid: int, result) -> None:
        self.service.remove_manual(gid)
        self.log(f"无种下载完成，已从待办删除: {gid} -> {result.get('path')}")
        self.refresh_manual()

    def on_archiver_batch(self) -> None:
        gids = [int(r["gid"]) for r in self.service.manual()]
        if not gids:
            QMessageBox.information(self, "批量归档", "当前没有无种待办")
            return
        max_mb = float(self.cfg.get("download.archiver_max_size_mb", 50))
        self.log(f"检查 Archiver：{len(gids)} 条，上限 {max_mb} MiB")
        self._run(
            self.service.archiver_preview, gids, max_mb,
            on_done=lambda preview: self._archiver_preview_done(gids, max_mb, preview),
        )

    def _archiver_preview_done(self, gids: list[int], max_mb: float, preview: dict) -> None:
        items = preview.get("items") or []
        ready = [i for i in items if i.get("status") == "READY"]
        if not ready:
            QMessageBox.information(self, "批量归档", "没有可下载的原始归档")
            return
        lines = []
        for i in items[:30]:
            title = str(i.get("title") or i.get("gid"))
            if i.get("status") == "READY":
                lines.append(f"{title}\n  {i.get('size','?')} · {i.get('cost_gp',0)} GP")
            elif i.get("status") == "SKIP":
                lines.append(f"{title}\n  跳过：{i.get('error','')} ({i.get('size','?')})")
        if len(items) > 30:
            lines.append(f"… 其余 {len(items)-30} 条")
        text = (
            f"可下载 {len(ready)} 条，预计 {preview.get('total_gp',0)} GP。\n\n"
            + "\n\n".join(lines)
            + "\n\n继续将消耗 GP 并下载原始归档；失败项保留待办。"
        )
        if QMessageBox.question(self, "确认批量归档", text) != QMessageBox.StandardButton.Yes:
            return
        self._run(
            self.service.archiver_batch, gids, max_mb,
            on_done=self._archiver_batch_done,
        )

    def _archiver_batch_done(self, results: list[dict]) -> None:
        ok = sum(1 for r in results if r.get("status") == "DOWNLOADED")
        fail = [r for r in results if r.get("status") not in {"DOWNLOADED", "SKIP"}]
        self.log(f"批量归档完成 {ok} 条，失败 {len(fail)} 条")
        if fail:
            QMessageBox.warning(
                self, "批量归档",
                "\n".join(f"{r.get('gid')}: {r.get('error','')}" for r in fail[:10])
                + "\n\n可对失败项使用“重试归档”：会重置已解锁会话，可能再次消耗 GP。",
            )
        self.refresh_manual()

    def on_archiver_retry(self) -> None:
        rows = [dict(r) for r in self.service.db.list_galleries(limit=200)]
        if not rows:
            QMessageBox.information(self, "重试归档", "数据库中没有画廊记录")
            return
        dlg = _PickGalleryDialog(self, rows, "重试归档")
        if not dlg.exec():
            return
        gid = dlg.gid
        if QMessageBox.question(
            self, "确认重试归档",
            "将先取消当前已解锁的归档会话，再重新下载原始档案。\n"
            "这可能再次消耗 GP，确认继续？",
        ) != QMessageBox.StandardButton.Yes:
            return
        self.log(f"重试归档: {gid}")
        self._run(
            self.service.archiver_retry, gid,
            on_done=lambda r: self._archiver_retry_done(gid, r),
        )

    def _archiver_retry_done(self, gid: int, result: dict) -> None:
        self.log(f"重试归档完成: {gid} -> {result.get('path')} ({result.get('error','')})")
        self.refresh_manual()

    def on_clear_manual(self) -> None:
        answer = QMessageBox.question(
            self, "清空待办",
            "清空当前所有 TODO 待办？\n不会删除已下载/已跳过的历史记录。",
        )
        if answer != QMessageBox.Yes:
            return
        n = self.service.clear_manual(False)
        self.log(f"清空待办: {n} 条")
        self.refresh_manual()

    def on_export_manual(self) -> None:
        path = self.cfg.path("app.data_dir") / "exports" / "manual.csv"
        path.parent.mkdir(parents=True, exist_ok=True)
        n = self.service.export_manual(str(path))
        self.log(f"导出 {n} 条 -> {path}")

    def closeEvent(self, event) -> None:  # noqa: N802
        self.timer.stop()
        self.front_tail_page.shutdown()
        self.simple_rename_page.shutdown()
        self.thumbs.pool.waitForDone(1500)
        done = self.pool.waitForDone(5000)
        # Never close sqlite under a still-running scan worker.
        if done:
            self.service.close()
        super().closeEvent(event)


def _setup_font(app: QApplication) -> None:
    # Let Qt resolve the system UI font; avoid hard-coded Windows font paths.
    app.setFont(QFont("Microsoft YaHei", 9))
    _setup_translator(app)


def _setup_translator(app: QApplication) -> None:
    """Localize Qt standard buttons (OK/Cancel/Yes/No) to Chinese."""
    import os

    import PySide6
    from PySide6.QtCore import QTranslator

    path = os.path.join(
        os.path.dirname(PySide6.__file__), "translations", "qtbase_zh_CN.qm"
    )
    translator = QTranslator(app)
    if translator.load(path):
        app.installTranslator(translator)


def run(config_path: str | None = None) -> int:
    cfg = Config.load(config_path)
    app = QApplication(sys.argv)
    _setup_font(app)
    win = MainWindow(cfg)
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(run())
