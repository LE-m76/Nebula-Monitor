"""圆弧仪表：270° 圆弧进度 + 中心「数值 + 单位」，可关闭动画以降低 CPU 占用。

颜色在 paintEvent 中解析，随深浅色主题切换；中心文字按控件尺寸计算字号，
数值与单位基线对齐、使用等宽数字，刷新时不抖动。
"""
from __future__ import annotations

import re

from PySide6.QtCore import Qt, QTimer, QRectF
from PySide6.QtGui import QPainter, QPen, QFont
from PySide6.QtWidgets import QWidget

from .components import (
    color_spec, resolve_color, num_font, ui_font, draw_value_unit,
)

_START = 225.0      # 圆弧起点（度，Qt 逆时针为正）
_SPAN = 270.0       # 圆弧总跨度
_NUM_RE = re.compile(r"^([-+]?[\d.,]+)\s*(.*)$")


class RadialGauge(QWidget):
    def __init__(self, title: str = "", color: str = "PRIMARY",
                 size: int = 170, parent=None):
        super().__init__(parent)
        self._title = title
        self._color = color_spec(color)
        self._target = 0.0
        self._value = 0.0
        self._center_text = ""
        self._sub_text = ""
        self._animated = True
        self._dim = False
        self.setFixedSize(size, size)

        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)

    # ---- 接口
    def set_animated(self, on: bool) -> None:
        self._animated = on
        if not on:
            self._timer.stop()
            self._value = self._target
            self.update()

    def set_color(self, hex_color: str) -> None:
        spec = color_spec(hex_color)
        if spec != self._color:
            self._color = spec
            self.update()

    def set_title(self, title: str) -> None:
        if title != self._title:
            self._title = title
            self.update()

    def set_dim(self, dim: bool) -> None:
        """无数据时淡化显示（例如未检测到显卡）。"""
        if dim != self._dim:
            self._dim = dim
            self.update()

    def set_value(self, percent: float, center: str = "", sub: str = "") -> None:
        target = max(0.0, min(100.0, float(percent)))
        changed = False
        if abs(target - self._target) > 0.05:
            self._target = target
            changed = True
        if center != self._center_text and center:
            self._center_text = center
            changed = True
        if sub != self._sub_text and sub:
            self._sub_text = sub
            changed = True
        if not changed:
            return
        if not self._animated or not self.isVisible():
            self._value = self._target
            self.update()
            return
        if not self._timer.isActive():
            self._timer.start()

    def value(self) -> float:
        return self._target

    def _tick(self) -> None:
        diff = self._target - self._value
        if abs(diff) < 0.15:
            self._value = self._target
            self._timer.stop()
        else:
            self._value += diff * 0.18
        self.update()

    # ---- 绘制
    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)

        w = float(min(self.width(), self.height()))
        stroke = max(6.0, w * 0.075)
        margin = stroke / 2 + 2
        rect = QRectF(margin, margin, w - 2 * margin, w - 2 * margin)

        track = QPen(resolve_color("TRACK"), stroke)
        track.setCapStyle(Qt.RoundCap)
        p.setPen(track)
        p.drawArc(rect, int(_START * 16), int(-_SPAN * 16))

        if self._value > 0.3 and not self._dim:
            pen = QPen(resolve_color(self._color), stroke)
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            p.drawArc(rect, int(_START * 16), int(-_SPAN * self._value / 100.0 * 16))

        # 中心数值：拆成数字 + 单位
        text = self._center_text or f"{self._value:.0f}%"
        m = _NUM_RE.match(text)
        if m:
            val, unit = m.group(1), m.group(2)
        else:
            val, unit = text, ""
        vsize = w * (0.22 if len(val) <= 3 else 0.17)
        vfont = num_font(vsize, QFont.Weight.DemiBold)
        ufont = num_font(max(10.0, vsize * 0.48))
        cy = w * 0.47
        draw_value_unit(
            p, QRectF(0, cy - vsize * 0.6, w, vsize * 1.2), val, unit, vfont, ufont,
            resolve_color("TEXT_FAINT" if self._dim else "TEXT"),
            resolve_color("TEXT_SUB"), Qt.AlignHCenter, gap=1.5,
        )

        small = max(10.0, w * 0.075)
        if self._title:
            p.setFont(ui_font(small))
            p.setPen(resolve_color("TEXT_SUB"))
            p.drawText(QRectF(w * 0.2, cy - vsize * 0.6 - small * 1.7, w * 0.6, small * 1.5),
                       Qt.AlignHCenter | Qt.AlignBottom, self._title)
        if self._sub_text:
            p.setFont(ui_font(small))
            p.setPen(resolve_color("TEXT_FAINT"))
            fm = p.fontMetrics()
            sub = fm.elidedText(self._sub_text, Qt.ElideRight, int(w * 0.6))
            p.drawText(QRectF(w * 0.2, cy + vsize * 0.62, w * 0.6, small * 1.6),
                       Qt.AlignHCenter | Qt.AlignTop, sub)
        p.end()
