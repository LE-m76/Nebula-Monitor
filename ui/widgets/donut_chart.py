"""环形占比图：多分段环 + 中心总量，右侧可带图例。"""
from __future__ import annotations

from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QPainter, QColor, QPen, QFont
from PySide6.QtWidgets import QWidget

from ui import theme


class DonutChart(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._segments: list[tuple[str, float, str]] = []
        self._center_top = ""
        self._center_bottom = ""
        self.setMinimumHeight(200)

    def set_data(
        self,
        segments: list[tuple[str, float, str]],
        center_top: str = "",
        center_bottom: str = "",
    ) -> None:
        self._segments = segments
        self._center_top = center_top
        self._center_bottom = center_bottom
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        h = self.height()
        diameter = min(h * 0.92, self.width() * 0.55)
        d = diameter
        x = (self.width() - d) / 2
        y = (h - d) / 2
        rect = QRectF(x, y, d, d)

        total = sum(v for _, v, _ in self._segments) or 1.0

        # 轨道
        track = QPen(QColor(theme.TRACK))
        track.setWidthF(d * 0.14)
        p.setPen(track)
        p.drawArc(rect, 0, 360 * 16)

        pen = QPen()
        pen.setWidthF(d * 0.14)
        pen.setCapStyle(Qt.FlatCap)
        start = 90 * 16
        for label, value, color in self._segments:
            pen.setColor(QColor(color))
            p.setPen(pen)
            span = int(-value / total * 360 * 16)
            p.drawArc(rect, start, span)
            start += span

        # 中心文字
        if self._center_top:
            p.setPen(QColor(theme.TEXT))
            f = QFont()
            f.setPointSizeF(d * 0.13)
            f.setBold(True)
            p.setFont(f)
            cr = QRectF(x, y + d * 0.32, d, d * 0.22)
            p.drawText(cr, Qt.AlignCenter, self._center_top)
        if self._center_bottom:
            p.setPen(QColor(theme.TEXT_SUB))
            f2 = QFont()
            f2.setPointSizeF(d * 0.075)
            p.setFont(f2)
            cr2 = QRectF(x, y + d * 0.52, d, d * 0.16)
            p.drawText(cr2, Qt.AlignCenter, self._center_bottom)

        p.end()
