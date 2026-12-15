"""CPU 各逻辑处理器：自适应网格小卡片（类似任务管理器的逻辑处理器视图）。

一个控件绘制全部卡片，性能开销极小：每张卡片显示「核心 N」、当前占用（按负载着色）
和该核心最近一段时间的迷你面积图；列数随宽度在 4–8 列之间自适应，并尽量让每行
数量均衡；悬停高亮并显示「当前 / 平均 / 峰值」提示。

``CoreBars`` 为旧名，保留以兼容；新代码可用 ``CoreGrid``。
"""
from __future__ import annotations

import math
from collections import deque

from PySide6.QtCore import Qt, QRectF, QPointF, QSize
from PySide6.QtGui import QColor, QPainter, QPen, QPainterPath, QLinearGradient, QFont, QFontMetricsF
from PySide6.QtWidgets import QWidget, QToolTip, QSizePolicy
from qfluentwidgets import isDarkTheme

from .components import color_spec, resolve_color, num_font, ui_font, status_spec


class CoreGrid(QWidget):
    TILE_H = 76
    GAP = 8
    MIN_TILE_W = 120
    MIN_COLS = 4
    MAX_COLS = 8

    def __init__(self, color: str = "CHART_CPU", capacity: int = 40, parent=None):
        super().__init__(parent)
        self._color = color_spec(color)
        self._cap = capacity
        self._hist: list[deque[float]] = []
        self._hover = -1
        self.setMouseTracking(True)
        sp = QSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        sp.setHeightForWidth(True)
        self.setSizePolicy(sp)
        self._label_font = ui_font(12)
        self._value_font = num_font(14, QFont.Weight.DemiBold)
        self._unit_font = num_font(11)

    # ---- 接口
    def set_values(self, values: list[float]) -> None:
        n = len(values)
        if n != len(self._hist):
            self._hist = [deque(maxlen=self._cap) for _ in range(n)]
            self.updateGeometry()
        for d, v in zip(self._hist, values):
            d.append(max(0.0, min(100.0, float(v))))
        if self.isVisible():
            self.update()

    def set_capacity(self, n: int) -> None:
        n = max(8, int(n))
        if n == self._cap:
            return
        self._cap = n
        self._hist = [deque(d, maxlen=n) for d in self._hist]
        self.update()

    def set_color(self, color: str) -> None:
        self._color = color_spec(color)
        self.update()

    def clear(self) -> None:
        for d in self._hist:
            d.clear()
        self.update()

    # ---- 布局
    def _cols_for(self, width: int, n: int) -> int:
        if n <= 0:
            return 1
        fit = int((width + self.GAP) // (self.MIN_TILE_W + self.GAP))
        max_cols = max(1, min(n, self.MAX_COLS, max(self.MIN_COLS, fit)))
        rows = math.ceil(n / max_cols)
        return math.ceil(n / rows)          # 行数最少前提下，让每行尽量均衡

    def heightForWidth(self, w: int) -> int:  # noqa: N802
        n = max(1, len(self._hist))
        cols = self._cols_for(w, n)
        rows = math.ceil(n / cols)
        return rows * self.TILE_H + (rows - 1) * self.GAP

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def sizeHint(self) -> QSize:
        w = max(self.width(), 600)
        return QSize(w, self.heightForWidth(w))

    def minimumSizeHint(self) -> QSize:
        return QSize(200, self.heightForWidth(self.width() or 600))

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        h = self.heightForWidth(self.width())
        if self.minimumHeight() != h:
            self.setMinimumHeight(h)

    def _rects(self) -> list[QRectF]:
        n = len(self._hist)
        if n == 0:
            return []
        cols = self._cols_for(self.width(), n)
        tw = (self.width() - self.GAP * (cols - 1)) / cols
        out = []
        for i in range(n):
            r, c = divmod(i, cols)
            out.append(QRectF(c * (tw + self.GAP), r * (self.TILE_H + self.GAP),
                              tw, self.TILE_H))
        return out

    # ---- 绘制
    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)

        rects = self._rects()
        if not rects:
            p.setFont(ui_font(12))
            p.setPen(resolve_color("TEXT_FAINT"))
            p.drawText(self.rect(), Qt.AlignCenter, "正在读取处理器数据…")
            p.end()
            return

        # 深色下用半透明白叠加，与 Fluent 卡片的中性灰保持一致
        bg = QColor(255, 255, 255, 9) if isDarkTheme() else resolve_color("CARD_ALT")
        border = resolve_color("BORDER")
        hover_border = resolve_color("PRIMARY")
        sub = resolve_color("TEXT_SUB")
        text = resolve_color("TEXT")
        grid = resolve_color("BORDER")
        fm_v = QFontMetricsF(self._value_font)
        fm_u = QFontMetricsF(self._unit_font)
        fm_l = QFontMetricsF(self._label_font)

        for i, rect in enumerate(rects):
            hist = self._hist[i]
            cur = hist[-1] if hist else 0.0
            level = status_spec(cur)
            line_spec = self._color if level == "GREEN" else level

            tile = rect.adjusted(0.5, 0.5, -0.5, -0.5)
            p.setPen(QPen(hover_border if i == self._hover else border, 1))
            p.setBrush(bg)
            p.drawRoundedRect(tile, 7, 7)

            pad = 10.0
            # 标题行：核心 N  ……  45 %
            top = rect.top() + 8
            lh = fm_l.height()
            # 名称与数值共用同一条基线
            base = round(top + lh / 2 + fm_v.capHeight() / 2)
            p.setFont(self._label_font)
            p.setPen(sub)
            p.drawText(QPointF(rect.left() + pad, base), f"核心 {i}")
            val = f"{cur:.0f}"
            wu = fm_u.horizontalAdvance("%")
            wv = fm_v.horizontalAdvance(val)
            xr = rect.right() - pad
            p.setFont(self._unit_font)
            p.setPen(sub)
            p.drawText(QPointF(xr - wu, base), "%")
            p.setFont(self._value_font)
            p.setPen(text if level == "GREEN" else resolve_color(level))
            p.drawText(QPointF(xr - wu - 1.5 - wv, base), val)

            # 迷你面积图
            chart = QRectF(rect.left() + 1, top + lh + 6, rect.width() - 2,
                           rect.bottom() - (top + lh + 6) - 1)
            p.setPen(QPen(grid, 1, Qt.DotLine))
            ym = round(chart.top() + chart.height() / 2) + 0.5
            p.drawLine(QPointF(chart.left() + pad, ym), QPointF(chart.right() - pad, ym))
            n = len(hist)
            if n >= 2:
                step = chart.width() / (self._cap - 1)
                # 曲线距卡片底边留 5 px，0% 时不会被圆角裁掉；填充仍延伸到底边
                pts = [QPointF(chart.right() - (n - 1 - k) * step,
                               chart.bottom() - 5 - (chart.height() - 7) * v / 100.0)
                       for k, v in enumerate(hist)]
                path = QPainterPath(pts[0])
                for a, b in zip(pts, pts[1:]):
                    mx = (a.x() + b.x()) / 2
                    path.cubicTo(QPointF(mx, a.y()), QPointF(mx, b.y()), b)
                fill = QPainterPath(path)
                fill.lineTo(pts[-1].x(), chart.bottom())
                fill.lineTo(pts[0].x(), chart.bottom())
                fill.closeSubpath()
                p.save()
                clip = QPainterPath()
                clip.addRoundedRect(tile, 7, 7)
                p.setClipPath(clip)
                grad = QLinearGradient(0, chart.top(), 0, chart.bottom())
                grad.setColorAt(0, resolve_color(line_spec, 90))
                grad.setColorAt(1, resolve_color(line_spec, 10))
                p.setPen(Qt.NoPen)
                p.setBrush(grad)
                p.drawPath(fill)
                pen = QPen(resolve_color(line_spec), 1.5)
                pen.setJoinStyle(Qt.RoundJoin)
                p.setPen(pen)
                p.setBrush(Qt.NoBrush)
                p.drawPath(path)
                p.restore()
        p.end()

    # ---- 交互
    def _index_at(self, pos: QPointF) -> int:
        for i, r in enumerate(self._rects()):
            if r.contains(pos):
                return i
        return -1

    def mouseMoveEvent(self, event) -> None:
        idx = self._index_at(event.position())
        if idx != self._hover:
            self._hover = idx
            self.update()
        if idx < 0:
            QToolTip.hideText()
            return
        hist = self._hist[idx]
        if not hist:
            return
        avg = sum(hist) / len(hist)
        QToolTip.showText(
            event.globalPosition().toPoint(),
            f"逻辑处理器 {idx}\n当前　{hist[-1]:.0f}%\n平均　{avg:.0f}%\n峰值　{max(hist):.0f}%",
            self,
        )

    def leaveEvent(self, e) -> None:
        if self._hover != -1:
            self._hover = -1
            self.update()
        super().leaveEvent(e)


# 兼容旧名
CoreBars = CoreGrid
