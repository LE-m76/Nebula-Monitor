"""CPU 各核心占用：网格状迷你竖条，带悬停数值提示。"""
from __future__ import annotations

from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QPainter, QColor, QPen
from PySide6.QtWidgets import QWidget, QToolTip

from ui import theme


class CoreBars(QWidget):
    def __init__(self, color: str = theme.CHART_CPU, parent=None):
        super().__init__(parent)
        self._values: list[float] = []
        self._color = color
        self.setMinimumHeight(120)
        self.setMouseTracking(True)

    def set_values(self, values: list[float]) -> None:
        self._values = list(values)
        self.update()

    def _geometry(self):
        n = len(self._values)
        if n == 0:
            return [], 0
        # 每行尽量多放，按宽度决定列数
        cols = min(n, max(4, self.width() // 46))
        rows = (n + cols - 1) // cols
        gap = 10
        usable_w = self.width()
        bar_w = min(26, (usable_w - gap * (cols - 1)) / cols)
        row_h = (self.height() - gap * (rows - 1)) / rows
        rects = []
        for i in range(n):
            r, c = divmod(i, cols)
            x = c * (bar_w + gap)
            y = r * (row_h + gap)
            rects.append(QRectF(x, y, bar_w, row_h))
        return rects, cols

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        rects, _ = self._geometry()
        for i, rect in enumerate(rects):
            v = self._values[i]
            # 轨道
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(theme.TRACK))
            p.drawRoundedRect(rect, 5, 5)
            # 填充
            fill_h = rect.height() * v / 100.0
            fr = QRectF(rect.x(), rect.bottom() - fill_h, rect.width(), fill_h)
            p.setBrush(QColor(theme.status_color(v) if v >= 65 else self._color))
            p.drawRoundedRect(fr, 5, 5)
        p.end()

    def mouseMoveEvent(self, event) -> None:
        rects, _ = self._geometry()
        for i, rect in enumerate(rects):
            if rect.contains(event.position()):
                QToolTip.showText(event.globalPosition().toPoint(),
                                  f"核心 {i}：{self._values[i]:.0f}%")
                return
