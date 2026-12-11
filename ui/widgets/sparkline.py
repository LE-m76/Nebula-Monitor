"""历史曲线图：平滑曲线 + 渐变填充，支持多条序列、固定或自动量程、网格与悬停读数。

- ``HistoryChart``：通用多序列图表，用于概览页的大图与网络 / 磁盘 I/O 双线图。
- ``Sparkline``：单序列迷你图（0–100%），保留旧接口 push / set_color / set_capacity。

数据靠右对齐（最新值在最右侧），像任务管理器一样向左滚动；颜色在 paintEvent 里
按当前主题解析，切换深浅色只需 update()。
"""
from __future__ import annotations

from collections import deque
from typing import Callable

from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import (
    QPainter, QPen, QLinearGradient, QPainterPath, QFontMetricsF,
)
from PySide6.QtWidgets import QWidget, QToolTip

from .components import color_spec, resolve_color, num_font, ui_font


class _Series:
    __slots__ = ("label", "color", "data", "fill")

    def __init__(self, label: str, color: str, capacity: int, fill: bool):
        self.label = label
        self.color = color_spec(color)
        self.data: deque[float] = deque(maxlen=capacity)
        self.fill = fill


def _nice_ceil(v: float) -> float:
    """把自动量程上限取整到 1/2/2.5/5 × 10^n，刻度更好读。"""
    if v <= 0:
        return 1.0
    import math
    exp = math.floor(math.log10(v))
    base = 10 ** exp
    for m in (1, 2, 2.5, 5, 10):
        if v <= m * base:
            return m * base
    return 10 * base


class HistoryChart(QWidget):
    def __init__(self, capacity: int = 60, y_max: float | None = 100.0,
                 grid: bool = True, axis_labels: bool = False,
                 formatter: Callable[[float], str] | None = None,
                 placeholder: str = "", min_auto: float = 1.0, parent=None):
        super().__init__(parent)
        self._cap = max(2, int(capacity))
        self._y_max = y_max
        self._grid = grid
        self._axis = axis_labels
        self._fmt = formatter or (lambda v: f"{v:.0f}%")
        self._placeholder = placeholder
        self._min_auto = min_auto
        self._series: list[_Series] = []
        self._hover_x: float | None = None
        self._line_w = 2.0
        self._fill_alpha = 64
        self._axis_w = 0.0
        self.setMinimumHeight(60)
        self.setMouseTracking(True)

    # ---- 配置
    def add_series(self, label: str, color: str, fill: bool = True) -> int:
        self._series.append(_Series(label, color, self._cap, fill))
        return len(self._series) - 1

    def set_series_color(self, idx: int, color: str) -> None:
        spec = color_spec(color)
        if self._series[idx].color != spec:
            self._series[idx].color = spec
            self.update()

    def set_capacity(self, n: int) -> None:
        n = max(2, int(n))
        if n == self._cap:
            return
        self._cap = n
        for s in self._series:
            s.data = deque(s.data, maxlen=n)
        self.update()

    def set_placeholder(self, text: str) -> None:
        self._placeholder = text
        self.update()

    def set_line_width(self, w: float) -> None:
        self._line_w = w

    def set_fill_alpha(self, a: int) -> None:
        self._fill_alpha = a

    # ---- 数据
    def push_values(self, *values: float | None) -> None:
        for s, v in zip(self._series, values):
            if v is None:
                continue
            v = max(0.0, float(v))
            if self._y_max is not None:
                v = min(v, self._y_max)
            s.data.append(v)
        if self.isVisible():
            self.update()

    def clear(self) -> None:
        for s in self._series:
            s.data.clear()
        self.update()

    def last(self, idx: int = 0) -> float | None:
        d = self._series[idx].data if idx < len(self._series) else None
        return d[-1] if d else None

    # ---- 绘制
    def _plot_rect(self) -> QRectF:
        left = 4.0
        if self._axis:
            left = 4.0 + self._axis_w
        return QRectF(left, 6.0, self.width() - left - 4.0, self.height() - 12.0)

    def _scale_max(self) -> float:
        if self._y_max is not None:
            return self._y_max
        peak = max((max(s.data) for s in self._series if s.data), default=0.0)
        return _nice_ceil(max(peak * 1.15, self._min_auto))

    def _x_at(self, rect: QRectF, i: int, n: int) -> float:
        step = rect.width() / (self._cap - 1)
        return rect.right() - (n - 1 - i) * step

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)

        axis_font = num_font(11)
        self._axis_w = 0.0
        ymax = self._scale_max()
        if self._axis:
            m = QFontMetricsF(axis_font)
            self._axis_w = max(m.horizontalAdvance(self._fmt(ymax)),
                               m.horizontalAdvance(self._fmt(ymax / 2))) + 8
        rect = self._plot_rect()
        if rect.width() < 10 or rect.height() < 10:
            p.end()
            return

        has_data = any(len(s.data) >= 2 for s in self._series)
        # 网格：顶 / 中 / 底三条细线（显示占位文字时省略，避免文字压线）
        if self._grid and (has_data or not self._placeholder):
            grid = resolve_color("BORDER")
            pen = QPen(grid, 1)
            pen.setStyle(Qt.DashLine)
            pen.setDashPattern([3, 4])
            for frac in (0.0, 0.5):
                y = round(rect.top() + rect.height() * frac) + 0.5
                p.setPen(pen)
                p.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
            p.setPen(QPen(grid, 1))
            yb = round(rect.bottom()) + 0.5
            p.drawLine(QPointF(rect.left(), yb), QPointF(rect.right(), yb))
            if self._axis:
                p.setFont(axis_font)
                p.setPen(resolve_color("TEXT_FAINT"))
                for frac, val in ((0.0, ymax), (0.5, ymax / 2)):
                    y = rect.top() + rect.height() * frac
                    p.drawText(QRectF(0, y - 8, self._axis_w - 6, 16),
                               Qt.AlignRight | Qt.AlignVCenter, self._fmt(val))

        if not has_data:
            if self._placeholder:
                p.setFont(ui_font(12))
                p.setPen(resolve_color("TEXT_FAINT"))
                p.drawText(rect.adjusted(12, 0, -12, 0),
                           Qt.AlignCenter | Qt.TextWordWrap, self._placeholder)
            p.end()
            return

        p.save()
        p.setClipRect(rect.adjusted(-2, -4, 2, 2))
        for s in reversed(self._series):
            n = len(s.data)
            if n < 2:
                continue
            pts = [QPointF(self._x_at(rect, i, n),
                           rect.bottom() - rect.height() * min(v, ymax) / ymax)
                   for i, v in enumerate(s.data)]
            path = QPainterPath(pts[0])
            for a, b in zip(pts, pts[1:]):
                mx = (a.x() + b.x()) / 2
                path.cubicTo(QPointF(mx, a.y()), QPointF(mx, b.y()), b)
            color = resolve_color(s.color)
            if s.fill:
                fill = QPainterPath(path)
                fill.lineTo(pts[-1].x(), rect.bottom())
                fill.lineTo(pts[0].x(), rect.bottom())
                fill.closeSubpath()
                grad = QLinearGradient(0, rect.top(), 0, rect.bottom())
                grad.setColorAt(0, resolve_color(s.color, self._fill_alpha))
                grad.setColorAt(1, resolve_color(s.color, 4))
                p.setPen(Qt.NoPen)
                p.setBrush(grad)
                p.drawPath(fill)
            pen = QPen(color, self._line_w)
            pen.setCapStyle(Qt.RoundCap)
            pen.setJoinStyle(Qt.RoundJoin)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)
            # 末端点（带卡片色描边，更醒目）
            p.setPen(QPen(resolve_color("CARD"), 1.6))
            p.setBrush(color)
            r = self._line_w + 1.4
            p.drawEllipse(pts[-1], r, r)
        p.restore()

        # 悬停竖线
        if self._hover_x is not None and rect.left() <= self._hover_x <= rect.right():
            pen = QPen(resolve_color("TEXT_FAINT"), 1)
            p.setPen(pen)
            x = round(self._hover_x) + 0.5
            p.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
        p.end()

    # ---- 悬停读数
    def mouseMoveEvent(self, e) -> None:
        if not any(s.data for s in self._series):
            return
        rect = self._plot_rect()
        x = e.position().x()
        step = rect.width() / (self._cap - 1)
        back = round((rect.right() - x) / step)
        lines = []
        for s in self._series:
            n = len(s.data)
            i = n - 1 - back
            if 0 <= i < n:
                name = f"{s.label}：" if s.label else ""
                lines.append(f"{name}{self._fmt(s.data[i])}")
        if not lines:
            QToolTip.hideText()
            self._hover_x = None
            self.update()
            return
        self._hover_x = rect.right() - back * step
        secs = back
        head = "当前" if secs == 0 else f"{secs} 个采样前"
        QToolTip.showText(e.globalPosition().toPoint(),
                          head + "\n" + "\n".join(lines), self)
        self.update()

    def leaveEvent(self, e) -> None:
        self._hover_x = None
        self.update()
        super().leaveEvent(e)


class Sparkline(HistoryChart):
    """单序列 0–100% 迷你曲线（兼容旧接口）。"""

    def __init__(self, color: str = "PRIMARY", max_points: int = 60, parent=None,
                 grid: bool = False):
        super().__init__(capacity=max_points, y_max=100.0, grid=grid, parent=parent)
        self.add_series("", color)
        self.setMinimumHeight(28)

    def set_color(self, hex_color: str) -> None:
        self.set_series_color(0, hex_color)

    def push(self, value: float) -> None:
        self.push_values(value)
