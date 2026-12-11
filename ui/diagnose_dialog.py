"""网络诊断弹窗：逐项播放检测动画，边检测边出结果。

- 关闭主窗口时不影响诊断线程，弹窗关闭会请求线程尽快退出。
- 每一项至少展示 ``STEP_MS`` 的检测动画，然后依次进入下一项，视觉上"逐项检测"。
"""
from __future__ import annotations

import time

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QRectF, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QDialog, QFrame, QGraphicsDropShadowEffect, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget,
)
from qfluentwidgets import (
    BodyLabel, CaptionLabel, FluentIcon as FIF, PrimaryPushButton, ProgressBar,
    PushButton, StrongBodyLabel, TransparentToolButton, qconfig,
)

from core import network_tools
from ui import theme

STEP_MS = 620          # 每项最少展示时长
TIMEOUT_MS = 14000     # 单步无结果视为超时


class _DiagWorker(QThread):
    row = Signal(object)
    finishedAll = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._stop = False

    def stop(self):
        self._stop = True

    def run(self):
        try:
            rows = network_tools.diagnose_stream(
                step=lambda row: self.row.emit(row), should_stop=lambda: self._stop)
            self.finishedAll.emit(rows)
        except Exception as exc:  # noqa: BLE001
            self.finishedAll.emit([{"name": "诊断异常", "result": str(exc), "ok": False}])


class _StageIcon(QWidget):
    """待检测：灰点；检测中：旋转弧；完成：勾 / 叉。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(34, 34)
        self._state = "pending"
        self._angle = 0
        self._timer = QTimer(self, interval=16, timeout=self._spin)
        qconfig.themeChanged.connect(self.update)

    def state(self, name: str):
        self._state = name
        if name == "active":
            self._timer.start()
        else:
            self._timer.stop()
        self.update()

    def _spin(self):
        self._angle = (self._angle + 5) % 360
        self.update()

    def paintEvent(self, _e):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(3, 3, 28, 28)
        pal = theme.palette()
        if self._state == "pending":
            pen = QPen(QColor(pal["BORDER_STRONG"]))
            pen.setWidthF(1.6)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(r)
        elif self._state == "active":
            pen = QPen(QColor(theme.accent()))
            pen.setWidthF(2.4)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawArc(r, int(-self._angle * 16), 220 * 16)
        else:
            token = "RED" if self._state == "fail" else "GREEN"
            soft = QColor(pal[token + "_SOFT"])
            p.setPen(Qt.NoPen)
            p.setBrush(soft)
            p.drawEllipse(r)
            pen = QPen(QColor(pal[token]))
            pen.setWidthF(2.2)
            p.setPen(pen)
            if self._state == "fail":
                p.drawLine(11, 11, 23, 23)
                p.drawLine(23, 11, 11, 23)
            else:
                p.drawLine(10, 17, 15, 22)
                p.drawLine(15, 22, 24, 12)
        p.end()


class _StageRow(QWidget):
    def __init__(self, title: str, hint: str, parent=None):
        super().__init__(parent)
        self.title_text = title
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 4, 0, 4)
        lay.setSpacing(12)
        self.icon = _StageIcon()
        lay.addWidget(self.icon, 0, Qt.AlignVCenter)
        box = QVBoxLayout()
        box.setSpacing(1)
        self.title = StrongBodyLabel(title)
        box.addWidget(self.title)
        self.hint = CaptionLabel(hint)
        self.hint.setTextColor(QColor(theme.TEXT_FAINT))
        box.addWidget(self.hint)
        lay.addLayout(box, 1)
        self.detail = CaptionLabel("")
        self.detail.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.detail.setMinimumWidth(150)
        self.detail.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        self.detail.setTextColor(QColor(theme.TEXT_FAINT))
        lay.addWidget(self.detail, 0)
        self.setVisible(False)

    def activate(self):
        self.setVisible(True)
        self.icon.state("active")
        self.detail.setTextColor(QColor(theme.TEXT_FAINT))
        self.detail.setText("检测中…")

    def finish(self, ok: bool, text: str):
        self.icon.state("ok" if ok else "fail")
        token = "GREEN" if ok else "RED"
        self.detail.setTextColor(QColor(theme.palette()[token]))
        self.detail.setText(text)


class DiagnoseDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setModal(True)
        self.setWindowTitle("网络诊断")

        self._queue: list[dict] = []
        self._index = -1
        self._step_at = 0.0
        self._result_rows: list[dict] = []
        self._worker: _DiagWorker | None = None
        self._worker_done = False
        self._all_rows: list[dict] = []
        self._drag = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 22, 22, 22)
        self.shell = QWidget(self)
        self.shell.setObjectName("diagShell")
        self.shell.setStyleSheet(
            f"#diagShell {{ background: {theme.color('CARD')};"
            f" border: 1px solid {theme.color('BORDER')}; border-radius: 14px; }}")
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(38)
        shadow.setOffset(0, 10)
        shadow.setColor(QColor(15, 23, 42, 70))
        self.shell.setGraphicsEffect(shadow)
        outer.addWidget(self.shell)

        lay = QVBoxLayout(self.shell)
        lay.setContentsMargins(26, 20, 26, 20)
        lay.setSpacing(6)

        head = QHBoxLayout()
        title = StrongBodyLabel("网络诊断")
        f = title.font()
        f.setPixelSize(19)
        title.setFont(f)
        head.addWidget(title)
        head.addStretch(1)
        close = TransparentToolButton(FIF.CLOSE)
        close.setFixedSize(32, 32)
        close.clicked.connect(self.reject)
        head.addWidget(close)
        lay.addLayout(head)

        self.subtitle = CaptionLabel("依次检测网关、DNS 与互联网连通性")
        self.subtitle.setTextColor(QColor(theme.TEXT_SUB))
        lay.addWidget(self.subtitle)
        lay.addSpacing(8)

        self.frame = QFrame()
        self.frame.setStyleSheet(
            f"QFrame {{ background: {theme.color('CARD_ALT')}; border-radius: 10px; }}")
        rows_box = QVBoxLayout(self.frame)
        rows_box.setContentsMargins(16, 12, 16, 12)
        rows_box.setSpacing(6)
        self.rows: list[_StageRow] = []
        for name, hint in network_tools.DIAG_STAGES:
            row = _StageRow(name, hint)
            self.rows.append(row)
            rows_box.addWidget(row)
            sep = QFrame()
            sep.setFixedHeight(1)
            sep.setStyleSheet(f"QFrame {{ background: {theme.color('GRID')}; }}")
            sep.setVisible(False)
            row.sep = sep
            rows_box.addWidget(sep)
        lay.addWidget(self.frame)
        lay.addSpacing(12)

        foot = QHBoxLayout()
        foot.setSpacing(12)
        self.progress = ProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setValue(0)
        foot.addWidget(self.progress, 1)
        self.summary = CaptionLabel("准备检测…")
        self.summary.setTextColor(QColor(theme.TEXT_SUB))
        foot.addWidget(self.summary, 0, Qt.AlignVCenter)
        lay.addLayout(foot)
        lay.addSpacing(10)

        btns = QHBoxLayout()
        btns.addStretch(1)
        self.retry_btn = PushButton(FIF.SYNC, "重新检测")
        self.retry_btn.clicked.connect(self.restart)
        self.retry_btn.setVisible(False)
        btns.addWidget(self.retry_btn)
        self.ok_btn = PrimaryPushButton("检测中…")
        self.ok_btn.clicked.connect(self.accept)
        self.ok_btn.setEnabled(False)
        btns.addWidget(self.ok_btn)
        lay.addLayout(btns)

        self.setMinimumWidth(620)
        self._tick = QTimer(self, interval=40, timeout=self._advance)
        self._tick.start()
        QTimer.singleShot(0, self.restart)

    # ------------------------------------------------------------ 流程
    def restart(self):
        self._queue.clear()
        self._result_rows.clear()
        self._all_rows = []
        self._worker_done = False
        self._index = -1
        self.progress.setValue(0)
        self.summary.setText("准备检测…")
        self.subtitle.setText("依次检测网关、DNS 与互联网连通性")
        self.ok_btn.setEnabled(False)
        self.ok_btn.setText("检测中…")
        self.retry_btn.setVisible(False)
        for row in self.rows:
            row.setVisible(False)
            row.icon.state("pending")
            row.detail.setText("")
            row.sep.setVisible(False)
        if self._worker is not None:
            self._worker.stop()
            self._worker.wait(400)
            self._worker = None
        self._worker = _DiagWorker(self)
        self._worker.row.connect(self._on_row)
        self._worker.finishedAll.connect(self._on_all)
        self._worker.start()
        self._next()

    def _next(self):
        self._index += 1
        if self._index >= len(self.rows):
            return
        row = self.rows[self._index]
        row.sep.setVisible(self._index > 0)
        row.activate()
        self._step_at = time.perf_counter()
        self.summary.setText(f"正在检测 {self._index + 1}/{len(self.rows)}：{row.title_text}")
        self.progress.setValue(int(self._index * 1000 / len(self.rows)))

    def _on_row(self, row: dict):
        self._queue.append(row)

    def _advance(self):
        if self._index < 0 or self._index >= len(self.rows):
            return
        row = self.rows[self._index]
        elapsed = (time.perf_counter() - self._step_at) * 1000
        match = None
        for item in list(self._queue):
            if item.get("name") == row.title_text:
                match = item
                break
        if match is None and self._worker_done and elapsed >= STEP_MS:
            match = {"name": row.title_text, "result": "未检测（诊断中断）", "ok": False}
        if match is None and elapsed > TIMEOUT_MS:
            match = {"name": row.title_text, "result": "检测超时", "ok": False}
        if match is not None and elapsed >= STEP_MS:
            if match in self._queue:
                self._queue.remove(match)
            self._result_rows.append(match)
            row.finish(bool(match.get("ok")), str(match.get("result", "")))
            self._next()
            if self._index >= len(self.rows):
                self._finish_view()

    def _on_all(self, rows):
        # 线程已结束：此后若某步没有拿到结果，直接按"未检测"收尾，不再苦等超时
        self._worker_done = True
        self._all_rows = rows or []

    def _finish_view(self):
        self.progress.setValue(1000)
        self._tick.stop()
        self.ok_btn.setEnabled(True)
        self.ok_btn.setText("完成")
        self.retry_btn.setVisible(True)
        bad = [r["name"] for r in self._result_rows if r.get("ok") is False]
        if bad:
            self.subtitle.setText(f"发现 {len(bad)} 项异常：" + "、".join(bad))
            self.summary.setText("可尝试「刷新 DNS 缓存」或「续租 IP 地址」")
        else:
            self.subtitle.setText("全部检测通过，网络连接正常")
            self.summary.setText(time.strftime("完成于 %H:%M"))

    # ------------------------------------------------------------ 交互
    def results(self) -> list[dict]:
        return list(self._result_rows)

    def mousePressEvent(self, e):  # noqa: N802
        if e.button() == Qt.LeftButton and self.shell.geometry().contains(e.position().toPoint()):
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):  # noqa: N802
        if self._drag is not None and e.buttons() & Qt.LeftButton:
            self.move(e.globalPosition().toPoint() - self._drag)
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):  # noqa: N802
        self._drag = None
        super().mouseReleaseEvent(e)

    def closeEvent(self, e):  # noqa: N802
        self._tick.stop()
        if self._worker is not None:
            self._worker.stop()
            self._worker.wait(600)
        super().closeEvent(e)
