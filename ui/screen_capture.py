"""多显示器框选截图。仅在用户明确确认选区后发出图片，取消时释放所有快照。"""
from __future__ import annotations

from PySide6.QtCore import QObject, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QImage, QPainter, QPen, QRegion
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QPushButton, QWidget


def _snapshots():
    # 所有屏幕先取图再显示遮罩，避免另一块屏幕的窗口出现在截图中。
    for screen in QApplication.screens():
        image = screen.grabWindow(0).toImage()
        if not image.isNull():
            image.setDevicePixelRatio(1)
            yield screen, screen.geometry(), image


def _pixel_rect(selection: QRect, bounds: QRect, image: QImage) -> QRect:
    """选区为显示器内的逻辑坐标。按实际像素尺寸映射，兼容不同屏幕缩放和取整。"""
    rect = selection.intersected(bounds)
    if rect.isEmpty():
        return QRect()
    sx = image.width() / bounds.width()
    sy = image.height() / bounds.height()
    x, y = rect.x() - bounds.x(), rect.y() - bounds.y()
    x0, y0 = round(x * sx), round(y * sy)
    return QRect(x0, y0, round((x + rect.width()) * sx) - x0, round((y + rect.height()) * sy) - y0)


class ScreenCapture(QObject):
    """全局热键不改变原窗口状态，工具内按钮可指定临时隐藏主窗口。"""

    captured = Signal(QImage)
    cancelled = Signal()
    _current = None

    def __init__(self, parent: QWidget, *, translate=True):
        super().__init__(parent)
        self.translate = translate
        self.error = ""
        self._hidden = []
        self._overlays = []
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._show_overlays)

    @property
    def active(self):
        return ScreenCapture._current is self

    def start(self, *, hide_window=False):
        if ScreenCapture._current is not None:
            return False
        ScreenCapture._current = self
        self.error = ""
        QApplication.instance().screenRemoved.connect(self.cancel)
        if hide_window:
            window = self.parent().window()
            for w in (window, getattr(window, "floating", None)):
                if w is not None and w.isVisible() and not w.isMinimized():
                    self._hidden.append(w)
                    w.hide()
        # 等待 Windows 合成器移除主窗口和悬停提示。
        self._timer.start(160 if self._hidden else 0)
        return True

    def _show_overlays(self):
        try:
            current = None
            for screen, geometry, image in _snapshots():
                overlay = _Overlay(self, image)
                self._overlays.append(overlay)
                if screen is not None:
                    overlay.setScreen(screen)
                overlay.setGeometry(geometry)
                if geometry.contains(QCursor.pos()):
                    current = overlay
            if not self._overlays:
                self.error = "无法截取屏幕，请检查显示器状态或改用粘贴图片。"
                self.cancel()
                return
            for overlay in self._overlays:
                overlay.show()
            (current or self._overlays[0]).activateWindow()
        except (OSError, RuntimeError):
            self.error = "截图失败，请重试或改用粘贴图片。"
            self.cancel()

    def cancel(self):
        self._finish(None)

    def _finish(self, image):
        if not self.active:
            return
        self._timer.stop()
        QApplication.instance().screenRemoved.disconnect(self.cancel)
        for overlay in self._overlays:
            overlay.hide()
            overlay.image = QImage()
            overlay.deleteLater()
        self._overlays.clear()
        if not getattr(self.parent().window(), "_closing", False):
            for w in self._hidden:
                w.show()
            if self._hidden:
                self._hidden[0].activateWindow()
        self._hidden.clear()
        ScreenCapture._current = None
        if image is None or image.isNull():
            self.cancelled.emit()
        else:
            self.captured.emit(image)


class _Overlay(QWidget):
    """每块屏幕使用独立遮罩，框选范围始终限制在起始屏幕内。"""

    def __init__(self, controller, image):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_QuitOnClose, False)
        self.setCursor(Qt.CrossCursor)
        self.controller = controller
        self.image = image
        self.anchor = None
        self.selection = QRect()
        self.bar = QFrame(self)
        self.bar.setObjectName("actions")
        self.bar.setCursor(Qt.ArrowCursor)
        self.bar.setStyleSheet("""
            QFrame#actions { background: #202632; border-radius: 9px; }
            QLabel, QPushButton { color: white; font-size: 13px; }
            QPushButton { background: #3a4250; border: none; border-radius: 5px; padding: 7px 12px; }
            QPushButton:hover { background: #515c70; }
            QPushButton#confirm { background: #2463eb; }
            QPushButton#confirm:hover { background: #3978fa; }
        """)
        row = QHBoxLayout(self.bar)
        row.setContentsMargins(14, 8, 8, 8)
        row.setSpacing(10)
        note = "仅在本机识别图片文字"
        if controller.translate:
            from core.config import get_settings
            from core.translation import destination
            note = destination(get_settings())
        row.addWidget(QLabel(note))
        self.cancel_btn = QPushButton("取消 (Esc)")
        self.confirm_btn = QPushButton("确认翻译" if controller.translate else "确认识别")
        self.confirm_btn.setObjectName("confirm")
        self.cancel_btn.clicked.connect(controller.cancel)
        self.confirm_btn.clicked.connect(self._confirm)
        for button in (self.cancel_btn, self.confirm_btn):
            button.setCursor(Qt.PointingHandCursor)
            row.addWidget(button)
        self.bar.hide()

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.drawImage(self.rect(), self.image)
            p.save()
            p.setClipRegion(QRegion(self.rect()).subtracted(QRegion(self.selection)))
            p.fillRect(self.rect(), QColor(8, 16, 30, 112))
            p.restore()
            if not self.selection.isEmpty():
                p.setPen(QPen(QColor("#5599ff"), 2))
                p.drawRect(self.selection.adjusted(0, 0, -1, -1))
            elif self.anchor is None:
                hint = "拖动框选文字区域  ·  Enter 确认  ·  Esc 取消"
                p.setRenderHint(QPainter.Antialiasing)
                r = QRect(0, 24, p.fontMetrics().horizontalAdvance(hint) + 40, 40)
                r.moveLeft((self.width() - r.width()) // 2)
                p.setPen(Qt.NoPen)
                p.setBrush(QColor("#202632"))
                p.drawRoundedRect(r, 9, 9)
                p.setPen(Qt.white)
                p.drawText(r, Qt.AlignCenter, hint)

    def mousePressEvent(self, event):
        if event.button() == Qt.RightButton:
            self.controller.cancel()
        elif event.button() == Qt.LeftButton:
            for overlay in self.controller._overlays:
                overlay.bar.hide()
                overlay.selection = QRect()
                overlay.update()
            self.setFocus()
            self.anchor = event.position().toPoint()

    def _select(self, point):
        start = self.anchor
        self.selection = QRect(min(start.x(), point.x()), min(start.y(), point.y()),
                               abs(point.x() - start.x()), abs(point.y() - start.y())).intersected(self.rect())
        self.update()

    def mouseMoveEvent(self, event):
        if self.anchor is not None:
            self._select(event.position().toPoint())

    def mouseReleaseEvent(self, event):
        if self.anchor is None or event.button() != Qt.LeftButton:
            return
        self._select(event.position().toPoint())
        self.anchor = None
        r = self.selection
        if min(r.width(), r.height()) < 4:
            self.selection = QRect()
            return
        self.bar.adjustSize()
        x = min(self.width() - self.bar.width() - 8, r.right() - self.bar.width() + 1)
        y = r.bottom() + 10
        if y + self.bar.height() > self.height() - 8:
            y = r.top() - self.bar.height() - 10
        self.bar.move(max(8, x), max(8, y))
        self.bar.show()

    def _confirm(self):
        # 仅在选区已完成、用户能看到发送提示时接受确认。
        if self.bar.isVisible():
            rect = _pixel_rect(self.selection, self.rect(), self.image)
            if not rect.isEmpty():
                self.controller._finish(self.image.copy(rect))

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.controller.cancel()
        elif event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self._confirm()
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event):
        self.controller.cancel()
        event.accept()
