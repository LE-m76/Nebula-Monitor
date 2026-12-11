"""环形占比图：多分段环（段间留缝）+ 中心总量，颜色随主题解析。"""
from __future__ import annotations

from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QPainter, QPen, QFont
from PySide6.QtWidgets import QWidget

from .components import color_spec, resolve_color, num_font, ui_font


class DonutChart(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._segments: list[tuple[str, float, str]] = []
        self._center_top = ""
        self._center_bottom = ""
        self.setMinimumHeight(160)

    def set_data(
        self,
        segments: list[tuple[str, float, str]],
        center_top: str = "",
        center_bottom: str = "",
    ) -> None:
        self._segments = [(lab, float(v), color_spec(c)) for lab, v, c in segments]
        self._center_top = center_top
        self._center_bottom = center_bottom
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        h = self.height()
        d = min(h * 0.92, self.width() * 0.92)
        stroke = max(8.0, d * 0.12)
        d -= stroke
        x = (self.width() - d) / 2
        y = (h - d) / 2
        rect = QRectF(x, y, d, d)

        total = sum(v for _, v, _ in self._segments) or 1.0

        track = QPen(resolve_color("TRACK"), stroke)
        p.setPen(track)
        p.drawArc(rect, 0, 360 * 16)

        visible = [s for s in self._segments if s[1] > 0]
        gap = 2.0 if len(visible) > 1 else 0.0
        pen = QPen()
        pen.setWidthF(stroke)
        pen.setCapStyle(Qt.FlatCap)
        start = 90.0
        for _label, value, color in visible:
            span = value / total * 360.0
            draw = max(0.0, span - gap)
            if draw > 0:
                pen.setColor(resolve_color(color))
                p.setPen(pen)
                p.drawArc(rect, int((start - gap / 2) * 16), int(-draw * 16))
            start -= span

        if self._center_top:
            p.setPen(resolve_color("TEXT"))
            p.setFont(num_font(d * 0.16, QFont.Weight.DemiBold))
            p.drawText(QRectF(x, y + d * 0.28, d, d * 0.26), Qt.AlignCenter, self._center_top)
        if self._center_bottom:
            p.setPen(resolve_color("TEXT_SUB"))
            p.setFont(ui_font(max(10.0, d * 0.08)))
            p.drawText(QRectF(x, y + d * 0.54, d, d * 0.16), Qt.AlignCenter, self._center_bottom)
        p.end()
