"""历史记录页的时间轴图表：真实时间刻度、0–100% 纵轴、断档不连线、悬停读数。

``TimeChart.set_data(times, columns)``：``times`` 为 Unix 时间戳列表，``columns`` 与
``add_series`` 的顺序对应，值可为 None（如没有 GPU 数据）。按绘图区宽度分桶，
每桶取最大值以保留峰值；相邻采样间隔明显超过采样周期时断开曲线，避免关机期间被
画成一条斜线。颜色都在 ``paintEvent`` 里按当前主题解析。
"""
from __future__ import annotations

import time
from bisect import bisect_left
from itertools import pairwise
from datetime import datetime

from PySide6.QtCore import Qt, QPointF, QRectF, Signal
from PySide6.QtGui import (
    QColor, QFont, QFontMetricsF, QLinearGradient, QPainter, QPainterPath, QPen,
)
from PySide6.QtWidgets import QSizePolicy, QWidget
from qfluentwidgets import isDarkTheme, qconfig

from ui.widgets import num_font, resolve_color, ui_font

_TICK_STEPS = (60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200, 86400, 172800)


def _utc_offset(ts: float) -> float:
    try:
        return datetime.fromtimestamp(ts).astimezone().utcoffset().total_seconds()
    except (OverflowError, OSError, ValueError):
        return -time.timezone


class TimeChart(QWidget):
    LEFT = 40.0
    RIGHT = 10.0
    TOP = 10.0
    BOTTOM = 26.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self._series: list[dict] = []
        self._times: list[float] = []
        self._cols: list[list] = []
        self._bins: list[dict] = []
        self._bins_key = None
        self._hover: int | None = None
        self._empty_title = "数据不足，再等几分钟"
        self._empty_text = "性能数据每 15 秒记录一次，积累几个采样后会在这里画出曲线"
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("历史采样曲线，按左右键查看相邻读数")
        self.setToolTip("移动鼠标或按左右键查看读数，Home / End 跳到首尾")
        self.setMinimumHeight(240)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        qconfig.themeChanged.connect(self.update)

    # ---------------------------------------------------------- 配置 / 数据
    def add_series(self, label: str, color: str) -> int:
        self._series.append(dict(label=label, color=color, visible=True))
        return len(self._series) - 1

    def set_series_visible(self, idx: int, visible: bool) -> None:
        self._series[idx]["visible"] = visible
        self.update()

    def series_has_data(self, idx: int) -> bool:
        return idx < len(self._cols) and any(v is not None for v in self._cols[idx])

    def set_data(self, times: list[float], columns: list[list]) -> None:
        self._times = list(times)
        self._gap = self._gap_limit()
        self._cols = [list(c) for c in columns]
        self._bins_key = None
        self._hover = None
        self.update()

    def has_data(self) -> bool:
        return len(self._times) >= 2

    # ---------------------------------------------------------- 几何
    def _plot(self) -> QRectF:
        return QRectF(self.LEFT, self.TOP, max(1.0, self.width() - self.LEFT - self.RIGHT),
                      max(1.0, self.height() - self.TOP - self.BOTTOM))

    def _span(self) -> tuple[float, float]:
        t0, t1 = self._times[0], self._times[-1]
        if t1 - t0 < 60:
            t1 = t0 + 60
        return t0, t1

    def _x(self, rect: QRectF, t: float) -> float:
        t0, t1 = self._span()
        return rect.left() + (t - t0) / (t1 - t0) * rect.width()

    def _gap_limit(self) -> float:
        ts = self._times
        if len(ts) < 3:
            return float("inf")
        diffs = sorted(b - a for a, b in pairwise(ts))
        median = diffs[len(diffs) // 2]
        return max(90.0, median * 4)

    def _binned(self, rect: QRectF) -> list[dict]:
        """按约 3px 一桶聚合（取最大值），记录桶内首尾时间用于判断断档。"""
        key = (round(rect.width()), len(self._times), id(self._cols))
        if key == self._bins_key:
            return self._bins
        n = len(self._times)
        t0, t1 = self._span()
        nb = max(2, min(n, int(rect.width() / 3)))
        width = (t1 - t0) / nb
        bins: dict[int, dict] = {}
        for i, t in enumerate(self._times):
            k = i if n <= nb else min(nb - 1, int((t - t0) / width))
            b = bins.get(k)
            if b is None:
                b = bins[k] = dict(first=t, last=t, tsum=0.0, n=0, vals=[None] * len(self._cols))
            b["last"] = t
            b["tsum"] += t
            b["n"] += 1
            for s, col in enumerate(self._cols):
                v = col[i]
                if v is not None and (b["vals"][s] is None or v > b["vals"][s]):
                    b["vals"][s] = v
        out = []
        for k in sorted(bins):
            b = bins[k]
            b["t"] = b["tsum"] / b["n"] if n > nb else b["first"]
            out.append(b)
        self._bins, self._bins_key = out, key
        return out

    # ---------------------------------------------------------- 刻度
    def _ticks(self, rect: QRectF) -> tuple[list[float], int]:
        t0, t1 = self._span()
        span = t1 - t0
        max_ticks = max(2, int(rect.width() / 96))
        step = next((s for s in _TICK_STEPS if span / s <= max_ticks), _TICK_STEPS[-1])
        off = _utc_offset(t0)
        first = ((t0 + off) // step + 1) * step - off
        ticks = []
        t = first
        while t <= t1:
            ticks.append(t)
            t += step
        return ticks, step

    @staticmethod
    def _tick_label(t: float, step: int) -> str:
        d = datetime.fromtimestamp(t)
        if step >= 86400:
            return d.strftime("%m-%d")
        if d.hour == 0 and d.minute == 0:
            return d.strftime("%m-%d")
        return d.strftime("%H:%M")

    # ---------------------------------------------------------- 绘制
    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        rect = self._plot()
        border = resolve_color("BORDER")
        faint = resolve_color("TEXT_FAINT")
        axis_font = num_font(11)
        has = self.has_data()

        # 纵轴网格 0 / 25 / 50 / 75 / 100
        dash = QPen(border, 1)
        dash.setStyle(Qt.DashLine)
        dash.setDashPattern([3, 4])
        p.setFont(axis_font)
        for v in (100, 75, 50, 25, 0):
            y = round(rect.bottom() - rect.height() * v / 100) + 0.5
            p.setPen(QPen(border, 1) if v == 0 else dash)
            p.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
            if has or v in (0, 100):
                p.setPen(faint)
                p.drawText(QRectF(0, y - 8, self.LEFT - 8, 16), Qt.AlignRight | Qt.AlignVCenter, f"{v}%")

        if not has:
            self._paint_empty(p, rect)
            p.end()
            return

        # 横轴时间刻度
        ticks, step = self._ticks(rect)
        fm = QFontMetricsF(axis_font)
        last_right = -1e9
        p.setFont(axis_font)
        for t in ticks:
            x = self._x(rect, t)
            label = self._tick_label(t, step)
            w = fm.horizontalAdvance(label)
            if x - w / 2 < last_right + 8 or x + w / 2 > self.width() - 2:
                continue
            p.setPen(QPen(border, 1))
            p.drawLine(QPointF(round(x) + .5, rect.bottom()), QPointF(round(x) + .5, rect.bottom() + 4))
            p.setPen(faint)
            p.drawText(QRectF(x - w / 2 - 2, rect.bottom() + 6, w + 4, 16), Qt.AlignCenter, label)
            last_right = x + w / 2

        bins = self._binned(rect)
        gap = self._gap
        p.save()
        p.setClipRect(rect.adjusted(-3, -4, 3, 1))
        for s in reversed(range(len(self._series))):
            meta = self._series[s]
            if not meta["visible"] or s >= len(self._cols):
                continue
            color = resolve_color(meta["color"])
            segments, cur, prev = [], [], None
            for b in bins:
                v = b["vals"][s]
                broken = prev is not None and b["first"] - prev["last"] > gap
                if v is None or broken:
                    if cur:
                        segments.append(cur)
                    cur = []
                if v is not None:
                    cur.append(QPointF(self._x(rect, b["t"]),
                                       rect.bottom() - rect.height() * min(100.0, max(0.0, v)) / 100))
                prev = b
            if cur:
                segments.append(cur)
            for pts in segments:
                if len(pts) == 1:
                    p.setPen(Qt.NoPen)
                    p.setBrush(color)
                    p.drawEllipse(pts[0], 2.5, 2.5)
                    continue
                path = QPainterPath(pts[0])
                for pt in pts[1:]:
                    path.lineTo(pt)
                fill = QPainterPath(path)
                fill.lineTo(pts[-1].x(), rect.bottom())
                fill.lineTo(pts[0].x(), rect.bottom())
                fill.closeSubpath()
                grad = QLinearGradient(0, rect.top(), 0, rect.bottom())
                grad.setColorAt(0, resolve_color(meta["color"], 54 if s == 0 else 30))
                grad.setColorAt(1, resolve_color(meta["color"], 2))
                p.setPen(Qt.NoPen)
                p.setBrush(grad)
                p.drawPath(fill)
                pen = QPen(color, 1.8)
                pen.setJoinStyle(Qt.RoundJoin)
                pen.setCapStyle(Qt.RoundCap)
                p.setPen(pen)
                p.setBrush(Qt.NoBrush)
                p.drawPath(path)
        p.restore()

        if self._hover is not None and 0 <= self._hover < len(bins):
            self._paint_hover(p, rect, bins[self._hover])
        p.end()

    def _paint_empty(self, p: QPainter, rect: QRectF) -> None:
        tf, sf = ui_font(14, QFont.Weight.DemiBold), ui_font(12)
        th, sh = QFontMetricsF(tf).height(), QFontMetricsF(sf).height()
        box_w = min(rect.width() - 24, max(QFontMetricsF(sf).horizontalAdvance(self._empty_text),
                                           QFontMetricsF(tf).horizontalAdvance(self._empty_title)) + 48)
        box = QRectF(rect.center().x() - box_w / 2, rect.center().y() - (th + sh + 30) / 2,
                     box_w, th + sh + 30)
        p.setPen(Qt.NoPen)
        p.setBrush(resolve_color("CARD"))
        p.drawRoundedRect(box, 8, 8)
        p.setFont(tf)
        p.setPen(resolve_color("TEXT_SUB"))
        p.drawText(QRectF(box.left(), box.top() + 12, box.width(), th), Qt.AlignCenter, self._empty_title)
        p.setFont(sf)
        p.setPen(resolve_color("TEXT_FAINT"))
        p.drawText(QRectF(box.left() + 8, box.top() + 18 + th, box.width() - 16, sh), Qt.AlignCenter,
                   QFontMetricsF(sf).elidedText(self._empty_text, Qt.ElideRight, box.width() - 16))

    def _paint_hover(self, p: QPainter, rect: QRectF, b: dict) -> None:
        x = self._x(rect, b["t"])
        p.setPen(QPen(resolve_color("TEXT_FAINT"), 1))
        p.drawLine(QPointF(round(x) + .5, rect.top()), QPointF(round(x) + .5, rect.bottom()))
        lines = []
        for s, meta in enumerate(self._series):
            v = b["vals"][s] if s < len(b["vals"]) else None
            if not meta["visible"] or v is None:
                continue
            color = resolve_color(meta["color"])
            y = rect.bottom() - rect.height() * min(100.0, max(0.0, v)) / 100
            p.setPen(QPen(resolve_color("CARD"), 2))
            p.setBrush(color)
            p.drawEllipse(QPointF(x, y), 4, 4)
            lines.append((meta["label"], f"{v:.1f}%", color))
        if not lines:
            return
        fmt = "%H:%M:%S" if self._span()[1] - self._span()[0] < 86400 else "%m-%d %H:%M"
        head = datetime.fromtimestamp(b["t"]).strftime(fmt)
        if b["n"] > 1:
            head += f"  ·  {b['n']} 个采样峰值"
        hf, lf, vf = ui_font(12, QFont.Weight.DemiBold), ui_font(12), num_font(12, QFont.Weight.DemiBold)
        fh, fl, fv = QFontMetricsF(hf), QFontMetricsF(lf), QFontMetricsF(vf)
        label_w = max(fl.horizontalAdvance(t) for t, _, _ in lines)
        val_w = max(fv.horizontalAdvance(v) for _, v, _ in lines)
        w = max(fh.horizontalAdvance(head), 14 + label_w + 24 + val_w) + 24
        row_h = 20
        h = 12 + fh.height() + 6 + row_h * len(lines) + 8
        bx = x + 14 if x + 14 + w <= self.width() - 4 else x - 14 - w
        by = rect.top() + 4
        box = QRectF(bx, by, w, h)
        dark = isDarkTheme()
        p.setPen(QPen(resolve_color("BORDER_STRONG"), 1))
        p.setBrush(resolve_color("CARD_ALT" if dark else "CARD", 245))
        p.drawRoundedRect(box, 8, 8)
        p.setFont(hf)
        p.setPen(resolve_color("TEXT"))
        p.drawText(QRectF(bx + 12, by + 10, w - 24, fh.height()), Qt.AlignLeft | Qt.AlignVCenter, head)
        y = by + 10 + fh.height() + 6
        for label, value, color in lines:
            p.setPen(Qt.NoPen)
            p.setBrush(color)
            p.drawEllipse(QPointF(bx + 16, y + row_h / 2), 3.5, 3.5)
            p.setFont(lf)
            p.setPen(resolve_color("TEXT_SUB"))
            p.drawText(QRectF(bx + 26, y, label_w + 4, row_h), Qt.AlignLeft | Qt.AlignVCenter, label)
            p.setFont(vf)
            p.setPen(resolve_color("TEXT"))
            p.drawText(QRectF(bx + 12, y, w - 24, row_h), Qt.AlignRight | Qt.AlignVCenter, value)
            y += row_h

    # ---------------------------------------------------------- 悬停
    def set_hover_at(self, x: float) -> None:
        if not self.has_data():
            return
        rect = self._plot()
        bins = self._binned(rect)
        if not bins or x < rect.left() - 6 or x > rect.right() + 6:
            idx = None
        else:
            t0, t1 = self._span()
            target = t0 + (x - rect.left()) * (t1 - t0) / rect.width()
            idx = min(len(bins)-1, bisect_left(bins, target, key=lambda b: b["t"]))
            if idx and target - bins[idx-1]["t"] < bins[idx]["t"] - target:
                idx -= 1
        if idx != self._hover:
            self._hover = idx
            self.update()

    def keyPressEvent(self, e):
        if self.has_data() and e.key() in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Home, Qt.Key_End):
            last = len(self._binned(self._plot())) - 1
            if e.key() == Qt.Key_Home:
                self._hover = 0
            elif e.key() == Qt.Key_End:
                self._hover = last
            elif self._hover is None:
                self._hover = last if e.key() == Qt.Key_Left else 0
            else:
                self._hover = max(0, min(last, self._hover + (1 if e.key() == Qt.Key_Right else -1)))
            self.update()
            e.accept()
            return
        super().keyPressEvent(e)

    def mouseMoveEvent(self, e) -> None:
        self.set_hover_at(e.position().x())
        super().mouseMoveEvent(e)

    def leaveEvent(self, e) -> None:
        if self._hover is not None:
            self._hover = None
            self.update()
        super().leaveEvent(e)


class LegendItem(QWidget):
    """可点击的图例：色块 + 名称；点击切换对应曲线的显示。"""

    toggled = Signal(bool)

    def __init__(self, label: str, color: str, parent=None):
        super().__init__(parent)
        self._label, self._color = label, color
        self._on = True
        self._available = True
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("切换" + label + "曲线")
        self.setCursor(Qt.PointingHandCursor)
        f = ui_font(12)
        self._font = f
        self.setFixedSize(int(QFontMetricsF(f).horizontalAdvance(label)) + 24, 22)
        qconfig.themeChanged.connect(self.update)

    def set_available(self, ok: bool) -> None:
        self._available = ok
        self.setToolTip("" if ok else f"所选时段没有 {self._label} 数据")
        self.update()

    def is_on(self) -> bool:
        return self._on

    def keyPressEvent(self, e):
        if self._available and e.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter):
            self._on = not self._on
            self.toggled.emit(self._on)
            self.update()
            return
        super().keyPressEvent(e)

    def mouseReleaseEvent(self, e) -> None:
        if e.button() == Qt.LeftButton and self._available:
            self._on = not self._on
            self.toggled.emit(self._on)
            self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        active = self._on and self._available
        c = resolve_color(self._color) if active else resolve_color("TEXT_FAINT", 140)
        p.setPen(Qt.NoPen)
        p.setBrush(c)
        p.drawRoundedRect(QRectF(2, 8, 12, 6), 3, 3)
        p.setFont(self._font)
        p.setPen(resolve_color("TEXT_SUB") if active else resolve_color("TEXT_FAINT"))
        p.drawText(QRectF(20, 0, self.width() - 20, self.height()), Qt.AlignLeft | Qt.AlignVCenter, self._label)
        p.end()
