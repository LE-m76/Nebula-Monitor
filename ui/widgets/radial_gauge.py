"""圆形仪表盘：环形进度 + 中心数值；可关闭动画以降低 CPU 占用。"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, QRectF
from PySide6.QtGui import QPainter, QColor, QPen, QFont
from PySide6.QtWidgets import QWidget

from ui import theme


class RadialGauge(QWidget):
    def __init__(self, title: str = "", color: str = theme.PRIMARY,
                 size: int = 170, parent=None):
        super().__init__(parent)
        self._title = title
        self._color = color
        self._target = 0.0
        self._value = 0.0
        self._center_text = ""
        self._sub_text = ""
        self._animated = True
        self.setFixedSize(size, size)

        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)

    def set_animated(self, on: bool) -> None:
        self._animated = on
        if not on:
            self._timer.stop()
            self._value = self._target
            self.update()

    def set_color(self, hex_color: str) -> None:
        if hex_color != self._color:
            self._color = hex_color
            self.update()

    def set_value(self, percent: float, center: str = "", sub: str = "") -> None:
        target = max(0.0, min(100.0, float(percent)))
        changed = False
        if abs(target - self._target) > 0.05:
            self._target = target
            changed = True
        if center and center != self._center_text:
            self._center_text = center
            changed = True
        if sub and sub != self._sub_text:
            self._sub_text = sub
            changed = True
        if not changed:
            return
        if not self._animated:
            self._value = self._target
            self.update()
            return
        if not self._timer.isActive():
            self._timer.start()

    def _tick(self) -> None:
        diff = self._target - self._value
        if abs(diff) < 0.4:
            self._value = self._target
            self._timer.stop()
        else:
            self._value += diff * 0.22
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)

        w = self.width()
        margin = w * 0.11
        rect = QRectF(margin, margin, w - 2 * margin, w - 2 * margin)

        track_pen = QPen(QColor(theme.TRACK))
        track_pen.setWidthF(w * 0.082)
        track_pen.setCapStyle(Qt.RoundCap)
        p.setPen(track_pen)
        p.drawArc(rect, 0, 360 * 16)

        pen = QPen(QColor(self._color))
        pen.setWidthF(w * 0.082)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.drawArc(rect, 90 * 16, int(-self._value * 3.6 * 16))

        if self._title:
            p.setPen(QColor(theme.TEXT_FAINT))
            f = QFont(p.font())
            f.setPointSizeF(max(7.0, w * 0.068))
            p.setFont(f)
            p.drawText(
                QRectF(0, w * 0.17, w, w * 0.16),
                Qt.AlignHCenter | Qt.AlignBottom,
                self._title,
            )

        p.setPen(QColor(theme.TEXT))
        f = QFont(p.font())
        f.setPointSizeF(max(12.0, w * 0.155))
        f.setBold(True)
        p.setFont(f)
        p.drawText(self.rect(), Qt.AlignCenter, self._center_text or f"{self._value:.0f}%")

        if self._sub_text:
            p.setPen(QColor(theme.TEXT_SUB))
            f = QFont(p.font())
            f.setPointSizeF(max(7.0, w * 0.068))
            f.setBold(False)
            p.setFont(f)
            p.drawText(
                QRectF(0, w * 0.62, w, w * 0.18),
                Qt.AlignHCenter | Qt.AlignTop,
                self._sub_text,
            )
        p.end()
