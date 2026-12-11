"""实时迷你折线图：带渐变填充的平滑曲线，维护固定长度历史。"""
from __future__ import annotations

from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import QPainter, QColor, QPen, QLinearGradient, QPolygonF
from PySide6.QtWidgets import QWidget

from ui import theme


class Sparkline(QWidget):
    def __init__(self, color: str = theme.PRIMARY, max_points: int = 60, parent=None):
        super().__init__(parent)
        self._color = color
        self._max = max_points
        self._data: list[float] = []
        self.setMinimumHeight(90)

    def set_color(self, hex_color: str) -> None:
        self._color = hex_color
        self.update()

    def set_capacity(self, n: int) -> None:
        self._max = n

    def push(self, value: float) -> None:
        self._data.append(max(0.0, min(100.0, float(value))))
        if len(self._data) > self._max:
            self._data = self._data[-self._max:]
        self.update()

    def clear(self) -> None:
        self._data = []
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        w, h = self.width(), self.height()
        pad = 4

        if len(self._data) < 2:
            p.end()
            return

        n = len(self._data)
        def x_at(i):
            return pad + (w - 2 * pad) * i / max(self._max - 1, 1)
        def y_at(v):
            return h - pad - (h - 2 * pad) * v / 100.0

        points = QPolygonF([QPointF(x_at(i), y_at(v)) for i, v in enumerate(self._data)])

        # 渐变填充
        grad = QLinearGradient(0, 0, 0, h)
        c = QColor(self._color)
        grad.setColorAt(0, theme.with_alpha(self._color, 70))
        grad.setColorAt(1, theme.with_alpha(self._color, 0))
        fill = QPolygonF(points)
        fill.append(QPointF(x_at(n - 1), h - pad))
        fill.append(QPointF(x_at(0), h - pad))
        p.setPen(Qt.NoPen)
        p.setBrush(grad)
        p.drawPolygon(fill)

        # 线
        pen = QPen(QColor(self._color))
        pen.setWidthF(2)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawPolyline(points)

        # 末端点
        last = points.at(points.count() - 1)
        p.setBrush(QColor(self._color))
        p.setPen(Qt.NoPen)
        p.drawEllipse(last, 3.2, 3.2)

        p.end()
