"""Check and install releases without leaving Settings."""
from PySide6.QtCore import QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from qfluentwidgets import CaptionLabel, MessageBoxBase, PlainTextEdit, PushButton, SubtitleLabel

from core import updates
from ui.common import TaskWorker


class UpdateDialog(MessageBoxBase):
    def __init__(self, parent):
        super().__init__(parent)
        self.details = None
        self.install_started = False
        self.worker = None
        self.viewLayout.addWidget(SubtitleLabel("检查更新"))
        self.current = CaptionLabel(f"当前版本 {updates.VERSION}")
        self.viewLayout.addWidget(self.current)
        self.status = CaptionLabel("正在查询 GitHub 最新正式版本…")
        self.status.setWordWrap(True)
        self.viewLayout.addWidget(self.status)
        self.notes = PlainTextEdit()
        self.notes.setReadOnly(True)
        self.notes.setFixedHeight(180)
        self.notes.hide()
        self.viewLayout.addWidget(self.notes)
        self.release_button = PushButton("打开 GitHub 发布页")
        self.release_button.clicked.connect(self.open_release)
        self.release_button.hide()
        self.viewLayout.addWidget(self.release_button)
        self.widget.setMinimumWidth(460)
        self.cancelButton.setText("关闭")
        self.yesButton.setText("下载并安装")
        self.yesButton.setEnabled(False)
        self.cancelButton.setEnabled(False)
        QTimer.singleShot(0, self.check)

    def reject(self):
        if self.worker is None:
            super().reject()

    def closeEvent(self, event):
        if self.worker is not None:
            event.ignore()
        else:
            super().closeEvent(event)

    def check(self):
        self.run_worker(updates.check_release, self.display)

    def run_worker(self, func, done, *, with_progress=False):
        self.yesButton.setEnabled(False)
        self.cancelButton.setEnabled(False)
        self.worker = TaskWorker(func, with_progress=with_progress, parent=self)
        self.worker.done.connect(done)
        self.worker.failed.connect(self.failed)
        self.worker.finished.connect(self.worker_finished)
        if with_progress:
            self.worker.progress.connect(self.status.setText)
        self.worker.start()

    def worker_finished(self):
        self.worker.deleteLater()
        self.worker = None
        self.cancelButton.setEnabled(True)
        if self.install_started:
            self.accept()
        elif self.details and self.details["new"] and self.details["asset"] and updates.can_install():
            self.yesButton.setEnabled(True)

    def display(self, data):
        self.details = data
        self.notes.setPlainText(data["body"])
        self.notes.show()
        self.release_button.setVisible(bool(data["url"]))
        note = data.get("note") or ""
        if data["new"]:
            text = f"发现新版本 {data['tag']}。"
            if note:
                text += note
            elif data["asset"] and updates.can_install():
                text += "安装时程序会关闭并重新启动。"
            else:
                text += "可打开发布页下载。"
            self.status.setText(text)
        elif data["url"]:
            self.status.setText(f"当前版本无需更新。GitHub 正式版本为 {data['tag']}。")
        else:
            self.status.setText("GitHub 暂无可用的正式版本。")

    def open_release(self):
        if self.details and self.details["url"]:
            QDesktopServices.openUrl(QUrl(self.details["url"]))

    def validate(self):
        # MessageBoxBase calls validate on the primary button. Keep the dialog open while downloading.
        if self.worker is None and self.details and self.details["asset"] and updates.can_install():
            from functools import partial
            self.status.setText("正在准备下载…")
            self.run_worker(partial(updates.stage_update, self.details["asset"]), self.start_install,
                            with_progress=True)
        return False

    def start_install(self, exe):
        try:
            updates.launch_installer(exe)
        except (OSError, RuntimeError) as error:
            from shutil import rmtree
            rmtree(exe.parent, ignore_errors=True)
            self.failed(str(error))
            return
        self.install_started = True
        self.status.setText("校验通过，正在安装更新…")

    def failed(self, message):
        text = str(message or "").strip()
        lowered = text.lower()
        if "rate limit" in lowered or "403" in lowered or "429" in lowered:
            text = "GitHub 接口暂时限流（未登录请求限 60 次/小时），请稍后再试，或到发布页手动下载。"
        elif "HTTPError" in text:
            text = text.replace("HTTPError: ", "").replace("HTTP Error ", "HTTP ")
        self.status.setText(f"更新失败。{text}")
        if not self.release_button.isVisible() and updates.RELEASE_ROOT:
            self.release_button.setVisible(True)
            if not self.details:
                self.details = {"url": updates.RELEASE_ROOT + "latest", "new": False, "asset": None}
