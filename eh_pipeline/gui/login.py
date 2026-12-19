# -*- coding: utf-8 -*-
"""Login dialog: cookie import or username/password."""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QThreadPool
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
    QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton,
    QVBoxLayout,
)

from ..cookie_import import (
    from_browser, from_ehentai_client, from_har, parse_cookie_text, summarize,
)
from ..http import CaptchaError
from .workers import Worker


def _async_call(parent, buttons, status, fn, on_ok) -> None:
    """Run a blocking auth call off the GUI thread; re-enable buttons after."""
    if not hasattr(parent, "_workers"):
        parent._workers = set()
    for b in buttons:
        if b is not None:
            b.setEnabled(False)
    if status is not None:
        status.setText("处理中…")
    worker = Worker(fn)
    parent._workers.add(worker)

    def done(result):
        parent._workers.discard(worker)
        for b in buttons:
            if b is not None:
                b.setEnabled(True)
        try:
            on_ok(result)
        except RuntimeError:
            pass

    def failed(msg):
        parent._workers.discard(worker)
        for b in buttons:
            if b is not None:
                b.setEnabled(True)
        if status is not None:
            status.setText("")
        try:
            QMessageBox.warning(parent, "失败", msg.splitlines()[0][:300])
        except RuntimeError:
            pass

    worker.signals.done.connect(done)
    worker.signals.error.connect(failed)
    QThreadPool.globalInstance().start(worker)


class CookieTextDialog(QDialog):
    """Paste any cookie representation and import it."""

    def __init__(self, service, parent=None):
        super().__init__(parent)
        self.service = service
        self.account = ""
        self.setWindowTitle("文本识别导入 Cookie")
        self.resize(720, 460)
        layout = QVBoxLayout(self)
        tip = QLabel(
            "支持：Cookie 请求头、Set-Cookie、document.cookie、JSON、"
            "Netscape cookies.txt、cURL -H 'Cookie: ...'、DevTools 表格粘贴。"
        )
        tip.setWordWrap(True)
        layout.addWidget(tip)
        self.editor = QPlainTextEdit()
        self.editor.setPlaceholderText(
            "示例：\nipb_member_id=123456; ipb_pass_hash=abcdef; nw=1"
        )
        layout.addWidget(self.editor, 1)
        self.status = QLabel("")
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("解析并导入")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self.import_text)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def import_text(self) -> None:
        text = self.editor.toPlainText()
        cookies = parse_cookie_text(text)
        if not cookies:
            QMessageBox.warning(
                self, "文本识别",
                "没有识别出 Cookie。请粘贴 name=value、Cookie 头、JSON 或 cookies.txt。",
            )
            return
        self.status.setText("识别到 " + summarize(cookies) + "，验证中…")
        buttons = [self.findChild(QDialogButtonBox)]
        _async_call(
            self, buttons, self.status,
            lambda: self.service.import_cookies(cookies),
            lambda label: self._success(label, len(cookies)),
        )

    def _success(self, label: str, count: int) -> None:
        self.account = label
        QMessageBox.information(
            self, "登录成功", f"识别到 {count} 条 Cookie，会话有效：{label}",
        )
        self.accept()


class LoginDialog(QDialog):
    def __init__(self, service, parent=None):
        super().__init__(parent)
        self.service = service
        self.setWindowTitle("登录 E-Hentai")
        self.resize(620, 330)
        self.account = ""
        layout = QVBoxLayout(self)
        self.status = QLabel(service.auth_hint())
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        cookie_box = QFormLayout()
        self.cookie_path = QLineEdit(str(service.auth.cookie_file))
        browse = QPushButton("浏览")
        browse.clicked.connect(self.browse)
        row = QHBoxLayout()
        row.addWidget(self.cookie_path, 1)
        row.addWidget(browse)
        cookie_box.addRow("Cookie 文件", row)
        import_btn = QPushButton("导入并测试")
        import_btn.clicked.connect(self.import_cookie)
        cookie_box.addRow("", import_btn)
        extra = QHBoxLayout()
        client_btn = QPushButton("从 Ehentai 客户端导入")
        client_btn.clicked.connect(self.import_client)
        har_btn = QPushButton("从 HAR 导入")
        har_btn.clicked.connect(self.import_har)
        browser_btn = QPushButton("从 Edge 导入")
        browser_btn.clicked.connect(self.import_browser)
        text_btn = QPushButton("文本识别导入")
        text_btn.clicked.connect(self.import_text)
        extra.addWidget(client_btn)
        extra.addWidget(har_btn)
        extra.addWidget(browser_btn)
        extra.addWidget(text_btn)
        cookie_box.addRow("", extra)
        layout.addLayout(cookie_box)

        layout.addWidget(QLabel("—— 或者使用账号密码（可能触发验证码）——"))
        pwd_box = QFormLayout()
        self.username = QLineEdit()
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.Password)
        pwd_box.addRow("用户名", self.username)
        pwd_box.addRow("密码", self.password)
        login_btn = QPushButton("登录")
        login_btn.clicked.connect(self.login_password)
        pwd_box.addRow("", login_btn)
        layout.addLayout(pwd_box)

        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.button(QDialogButtonBox.Close).setText("关闭")
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._workers: set = set()
        self._action_buttons = self.findChildren(QPushButton)

    def browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "选择 Cookie 文件", str(Path.home()),
            "Cookie (*.json *.txt);;All files (*.*)",
        )
        if path:
            self.cookie_path.setText(path)

    def import_cookie(self) -> None:
        path = self.cookie_path.text().strip()
        if not path or not Path(path).exists():
            QMessageBox.warning(self, "Cookie", "文件不存在")
            return
        _async_call(
            self, self._action_buttons, self.status,
            lambda: self.service.login_cookie(path),
            lambda label: self._login_ok(label),
        )

    def _login_ok(self, label: str) -> None:
        self.account = label
        self.status.setText(f"已登录：{label}")
        QMessageBox.information(self, "登录成功", f"会话有效：{label}")
        self.accept()

    def _import(self, cookies: list[dict], source: str) -> None:
        if not cookies:
            QMessageBox.warning(
                self, source,
                f"{source} 中没有找到 e-hentai Cookie。\n"
                "HAR 导出时请勾选“包含 Cookie/敏感数据”，或改用客户端/Cookie 文件。",
            )
            return
        _async_call(
            self, self._action_buttons, self.status,
            lambda: self.service.import_cookies(cookies),
            lambda label: self._import_ok(label, source),
        )

    def _import_ok(self, label: str, source: str) -> None:
        self.account = label
        self.status.setText(f"已登录：{label}")
        QMessageBox.information(self, "登录成功", f"已从 {source} 导入，会话有效：{label}")
        self.accept()

    def import_client(self) -> None:
        env = os.environ.get("EHP_CLIENT_CONFIG", "").strip()
        path = Path(env) if env else None
        if path is None or not path.is_file():
            chosen, _ = QFileDialog.getOpenFileName(
                self, "选择 Ehentai config.ini", str(Path.home()),
                "INI (*.ini);;All files (*.*)",
            )
            if not chosen:
                return
            path = Path(chosen)
        try:
            cookies = from_ehentai_client(path)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Ehentai 客户端", f"读取失败：{exc}")
            return
        self._import(cookies, "Ehentai 客户端")

    def import_har(self) -> None:
        chosen, _ = QFileDialog.getOpenFileName(
            self, "选择 HAR", str(Path.home()),
            "HAR (*.har);;All files (*.*)",
        )
        if not chosen:
            return
        path = Path(chosen)
        try:
            cookies = from_har(path)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "HAR", f"HAR 解析失败：{exc}")
            return
        self._import(cookies, "HAR")

    def import_browser(self) -> None:
        try:
            cookies = from_browser("edge")
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(
                self, "Edge Cookie",
                "读取 Edge Cookie 失败（Edge 正在运行或需要管理员权限）。\n"
                "请关闭 Edge 后重试，或使用“从 Ehentai 客户端导入”/Cookie 文件。\n\n"
                f"{type(exc).__name__}: {exc}",
            )
            return
        self._import(cookies, "Edge")

    def import_text(self) -> None:
        dlg = CookieTextDialog(self.service, self)
        if dlg.exec():
            self.account = dlg.account
            self.status.setText(f"已登录：{dlg.account}")
            self.accept()

    def login_password(self) -> None:
        user = self.username.text().strip()
        pwd = self.password.text()
        if not user or not pwd:
            QMessageBox.warning(self, "登录", "请输入用户名和密码")
            return

        def work():
            try:
                return self.service.login_password(user, pwd)
            except CaptchaError:
                raise RuntimeError("需要验证码：请改用浏览器登录后导出 Cookie")

        _async_call(
            self, self._action_buttons, self.status, work,
            lambda label: self._login_ok(label),
        )
