"""Small desktop windows with explicit lifetime and reversible OS integration."""
import ctypes
from collections import deque

from PySide6.QtCore import Qt, QTimer, QPoint, QPointF, QRect, QRectF, QEvent, Signal
from PySide6.QtGui import (
    QColor, QPainter, QPen, QCursor, QKeySequence, QShortcut, QPainterPath,
    QLinearGradient, QFontMetricsF, QPixmap, QGuiApplication, QFont,
)
from PySide6.QtWidgets import QWidget, QApplication, QToolTip
from qfluentwidgets import (
    CheckableMenu, MenuIndicatorType, Action, FluentIcon as FIF, isDarkTheme, qconfig,
)

from core.sys_stats import fmt_rate, fmt_bytes
from core.config import FLOAT_METRICS, valid_metrics
from ui import theme
from ui.widgets.components import num_font, ui_font


# ====================================================================== 性能浮窗
_HISTORY = 60                     # 迷你图保留的采样点数
_SHADOW = 8                       # 阴影留白（面板四周透明边距）
_RADIUS = 10
_SNAP = 16                        # 距屏幕边缘多少像素内吸附
_OPACITY_PRESETS = (100, 90, 80, 70, 60)
_LAYOUTS = (("compact", "紧凑（横条）"), ("detail", "详细（迷你曲线）"))

# 会话内记忆（浮窗关闭再打开、或被重新创建时沿用）
_SESSION: dict = {}


def _cfg():
    try:
        from core.config import get_settings
        return get_settings()
    except Exception:  # noqa: BLE001
        return None


def _split_rate(bps: float) -> tuple[str, str]:
    """字节/秒 → (数值, 单位)，数值最多 4 位，便于固定宽度显示。"""
    v = max(0.0, float(bps or 0))
    unit = "B/s"
    for u in ("KB/s", "MB/s", "GB/s"):
        if v < 1000:
            break
        v /= 1024
        unit = u
    if unit == "B/s":
        return f"{int(v)}", unit
    return (f"{v:.0f}" if v >= 99.95 else f"{v:.1f}"), unit


def _load_color(percent: float) -> QColor:
    return QColor(theme.status_color(percent))


class FloatingMonitor(QWidget):
    """桌面性能浮窗：圆角半透明面板，所有内容在一个 paintEvent 中自绘。

    公共接口（main_window 使用）：``navigate(str)`` / ``closed`` 信号、``update_data(dict)``。
    额外接口：``set_layout('compact'|'detail')``、``set_panel_opacity(int)``、
    ``set_locked(bool)``、``set_click_through(bool)`` / ``click_through``，以及
    ``clickThroughChanged(bool)`` 信号，便于托盘菜单提供「取消鼠标穿透」。
    """

    navigate = Signal(str)
    customize = Signal()
    closed = Signal()
    clickThroughChanged = Signal(bool)

    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.WindowDoesNotAcceptFocus)
        self.setObjectName("floatingMonitor")
        self.setWindowTitle("Nebula Monitor 悬浮窗")
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_AlwaysShowToolTips)
        self.setFocusPolicy(Qt.NoFocus)

        cfg = _cfg()
        self._metric_order = valid_metrics(getattr(cfg, "floating_metrics", None))
        self._layout = _SESSION.get("layout", getattr(cfg, "floating_layout", "compact"))
        if self._layout not in ("compact", "detail"):
            self._layout = "compact"
        try:
            op = int(_SESSION.get("opacity", getattr(cfg, "floating_opacity", 90)))
        except (TypeError, ValueError):
            op = 90
        self._opacity = max(40, min(100, op))
        self._locked = bool(_SESSION.get("locked", getattr(cfg, "floating_locked", False)))
        pos = _SESSION.get("pos", getattr(cfg, "floating_pos", None))
        self._restore_pos = QPoint(int(pos[0]), int(pos[1])) if (
            isinstance(pos, (list, tuple)) and len(pos) == 2) else None
        self._click_through = False      # 不持久化：每次打开都能直接操作
        self._peek = False               # 穿透时按住 Ctrl 临时恢复可操作

        # 数据
        self._cpu = deque(maxlen=_HISTORY)
        self._mem = deque(maxlen=_HISTORY)
        self._gpu = deque(maxlen=_HISTORY)
        self._down = deque(maxlen=_HISTORY)
        self._up = deque(maxlen=_HISTORY)
        self._read = deque(maxlen=_HISTORY)
        self._write = deque(maxlen=_HISTORY)
        self._history = {"cpu": self._cpu, "mem": self._mem, "gpu": self._gpu,
                         "down": self._down, "up": self._up, "read": self._read, "write": self._write}
        self._has_data = False
        self._gpu_on = False
        self._tip = ""
        self._key = None

        # 字体（固定，不随数据变化）
        self._f_label = ui_font(11, QFont.Weight.Medium)
        self._f_unit = ui_font(10)
        self._f_val_c = num_font(13, QFont.Weight.DemiBold)
        self._f_val_d = num_font(15, QFont.Weight.DemiBold)
        self._f_net_d = num_font(12, QFont.Weight.DemiBold)

        self._bg: QPixmap | None = None
        self._bg_key = None
        self._drag: QPoint | None = None
        self._moved = False
        self._items: list = []

        self._peek_timer = QTimer(self)
        self._peek_timer.setInterval(250)
        self._peek_timer.timeout.connect(self._poll_peek)

        qconfig.themeChanged.connect(self._on_theme)
        app = QGuiApplication.instance()
        if app is not None:
            app.screenAdded.connect(self._watch_screen)
            app.screenRemoved.connect(lambda *_: QTimer.singleShot(0, self.ensure_on_screen))
            for s in app.screens():
                self._watch_screen(s)
        self._relayout()

    # ------------------------------------------------------------ 公共接口
    @property
    def click_through(self) -> bool:
        return self._click_through

    def set_layout(self, name: str) -> None:
        if name not in ("compact", "detail") or name == self._layout:
            return
        self._remember("layout", name, "floating_layout")
        self.apply_layout(name, self._metric_order)

    def apply_layout(self, layout, metrics):
        metrics = valid_metrics(metrics)
        if self._layout == layout and metrics == self._metric_order:
            return
        self._metric_order = metrics
        self._layout = _SESSION["layout"] = layout
        self._relayout(anchor=True)
        self._key = None
        self.update()

    def set_panel_opacity(self, percent: int) -> None:
        self._opacity = max(40, min(100, int(percent)))
        self._remember("opacity", self._opacity, "floating_opacity")
        self._bg = None
        self.update()

    def set_locked(self, on: bool) -> None:
        self._locked = bool(on)
        self._remember("locked", self._locked, "floating_locked")

    def set_click_through(self, on: bool) -> None:
        on = bool(on)
        if on == self._click_through:
            return
        self._click_through = on
        self._peek = False
        self._apply_input_transparent(on)
        if on and self.isVisible():
            self._peek_timer.start()
        else:
            self._peek_timer.stop()
        self.update()
        self.clickThroughChanged.emit(on)

    def update_data(self, data: dict) -> None:
        cpu = data.get("cpu")
        mem = data.get("mem")
        io = data.get("io")
        gpu = data.get("gpu")
        cpu_p = float(getattr(cpu, "percent", 0) or 0)
        mem_p = float(getattr(mem, "percent", 0) or 0)
        down = float(getattr(io, "net_down_bps", 0) or 0)
        up = float(getattr(io, "net_up_bps", 0) or 0)
        gpu_u = getattr(gpu, "utilization", None)
        gpu_on = bool(getattr(gpu, "available", False)) and gpu_u is not None
        gpu_p = float(gpu_u or 0)

        self._cpu.append(cpu_p)
        self._mem.append(mem_p)
        self._down.append(down)
        self._up.append(up)
        self._read.append(float(getattr(io, "disk_read_bps", 0) or 0))
        self._write.append(float(getattr(io, "disk_write_bps", 0) or 0))
        if gpu_on:
            self._gpu.append(gpu_p)
        else:
            self._gpu.clear()
        self._has_data = True

        # 悬停详情
        lines = [f"CPU　{cpu_p:.1f}%"]
        if mem is not None:
            lines.append(f"内存　{fmt_bytes(getattr(mem, 'used_bytes', 0))} / "
                         f"{fmt_bytes(getattr(mem, 'total_bytes', 0))}（{mem_p:.0f}%）")
        if gpu_on:
            name = getattr(gpu, "name", "") or "GPU"
            lines.append(f"GPU　{gpu_p:.0f}%　{name}")
        lines.append(f"网络　↓ {fmt_rate(down)}　↑ {fmt_rate(up)}")
        if io is not None:
            lines.append(f"磁盘　读 {fmt_rate(getattr(io, 'disk_read_bps', 0) or 0)}　"
                         f"写 {fmt_rate(getattr(io, 'disk_write_bps', 0) or 0)}")
        lines.append("双击指标打开详情 · 右键更多选项")
        self._tip = "\n".join(lines)

        if gpu_on != self._gpu_on:
            self._gpu_on = gpu_on
            self._relayout(anchor=True)
            self._key = None

        if not self.isVisible():
            return
        # 紧凑模式只有数字和占用条：取值没有可见变化就不重绘
        if self._layout == "compact":
            key = tuple(round(self._value(k)) if kind == "pct" else _split_rate(self._value(k))
                        for kind, _, k, *_ in self._items)
            if key == self._key:
                return
            self._key = key
        self.update()

    # ------------------------------------------------------------ 布局
    def _rate_width(self, font) -> float:
        fm = QFontMetricsF(font)
        return max(fm.horizontalAdvance(s) for s in ("88.8", "888", "1023"))

    def _relayout(self, anchor: bool = False) -> None:
        old = self.geometry()
        if self._layout == "compact":
            w, h = self._layout_compact()
        else:
            w, h = self._layout_detail()
        w += 2 * _SHADOW
        h += 2 * _SHADOW
        if (w, h) == (self.width(), self.height()):
            return
        self.setFixedSize(w, h)
        self._bg = None
        if anchor and self.isVisible():
            # 贴近右 / 下边缘时，保持该边不动，切换布局不会“跳出”屏幕
            avail = self._avail(old)
            x, y = old.x(), old.y()
            if old.center().x() > avail.center().x():
                x = old.right() - w + 1
            if old.center().y() > avail.center().y():
                y = old.bottom() - h + 1
            self.move(x, y)
            self.ensure_on_screen()

    def _metrics(self):
        labels = {**FLOAT_METRICS, "net": "网络", "disk": "磁盘"}
        return [(labels[k], k) for k in self._metric_order
                if k != "gpu" or self._gpu_on or len(self._metric_order) == 1]

    def _layout_compact(self):
        fl = QFontMetricsF(self._f_label)
        fv = QFontMetricsF(self._f_val_c)
        fu = QFontMetricsF(self._f_unit)
        val_w = fv.horizontalAdvance("100")
        pct_w = fu.horizontalAdvance("%")
        unit_w = max(fu.horizontalAdvance(u) for u in ("B/s", "KB/s", "MB/s", "GB/s"))
        rate_w = self._rate_width(self._f_val_c)
        pad, gap = 12.0, 12.0
        x = pad
        items = []
        for label, key in self._metrics():
            if key in ("net", "disk"):
                rates = (("↓", "down"), ("↑", "up")) if key == "net" else (("读", "read"), ("写", "write"))
                for symbol, rate in rates:
                    aw = 8.0 if key == "net" else fl.horizontalAdvance(symbol)
                    wid = aw + 3 + rate_w + 2 + unit_w
                    items.append(("rate", symbol, rate, x, wid, aw))
                    x += wid + gap - 4
                x += 4
                continue
            lw = fl.horizontalAdvance(label)
            wid = lw + 4 + val_w + 1 + pct_w
            items.append(("pct", label, key, x, wid, lw))
            x += wid + gap
        x -= gap
        self._items = items
        self._c_val_w, self._c_rate_w = val_w, rate_w
        return int(round(x + pad)), 34

    def _layout_detail(self):
        n = len(self._metrics())
        self._row_h, self._row_gap, self._pad = 38, 6, 12
        h = self._pad * 2 + n * self._row_h + (n - 1) * self._row_gap - 2
        return 230, h

    # ------------------------------------------------------------ 绘制
    def _panel(self) -> QRectF:
        return QRectF(self.rect()).adjusted(_SHADOW, _SHADOW, -_SHADOW, -_SHADOW)

    def _background(self) -> QPixmap:
        dark = isDarkTheme()
        dpr = self.devicePixelRatioF()
        key = (self.width(), self.height(), dark, self._opacity, dpr)
        if self._bg is not None and self._bg_key == key:
            return self._bg
        pm = QPixmap(int(self.width() * dpr), int(self.height() * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        panel = self._panel()
        a = self._opacity / 100
        # 柔和阴影：多层逐渐扩散的圆角矩形
        p.setPen(Qt.NoPen)
        base = 34 if dark else 20
        for i in range(_SHADOW, 0, -1):
            alpha = int(base * a * (1 - i / (_SHADOW + 1)) ** 2)
            p.setBrush(QColor(0, 0, 0, alpha))
            r = panel.adjusted(-i, -i + 2, i, i + 2)
            p.drawRoundedRect(r, _RADIUS + i, _RADIUS + i)
        # 面板
        fill = QColor("#20242C" if dark else "#FFFFFF")
        top = QColor("#272C35" if dark else "#FFFFFF")
        fill.setAlpha(int(255 * a))
        top.setAlpha(int(255 * a))
        g = QLinearGradient(panel.topLeft(), panel.bottomLeft())
        g.setColorAt(0, top)
        g.setColorAt(1, fill)
        p.setBrush(g)
        border = QColor(255, 255, 255, 30) if dark else QColor(15, 23, 42, 30)
        p.setPen(QPen(border, 1))
        p.drawRoundedRect(panel.adjusted(.5, .5, -.5, -.5), _RADIUS, _RADIUS)
        p.end()
        self._bg, self._bg_key = pm, key
        return pm

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        p.drawPixmap(0, 0, self._background())
        if self._layout == "compact":
            self._paint_compact(p)
        else:
            self._paint_detail(p)
        if self._click_through and not self._peek:
            # 小角标：提示当前处于鼠标穿透
            panel = self._panel()
            c = QColor(theme.TEXT_FAINT)
            c.setAlpha(150)
            p.setPen(Qt.NoPen)
            p.setBrush(c)
            p.drawEllipse(QPointF(panel.right() - 5, panel.top() + 5), 1.6, 1.6)

    def _value(self, key: str) -> float:
        d = self._history[key]
        return d[-1] if d else 0.0

    @staticmethod
    def _text(p, font, color, x, baseline, s):
        p.setFont(font)
        p.setPen(color)
        p.drawText(QPointF(x, baseline), s)

    @staticmethod
    def _arrow(p, cx: float, base: float, up: bool, color: QColor) -> None:
        """自绘上下箭头（字体里的 ↑↓ 在小字号下太细）。"""
        top, bot = base - 9.5, base - 0.5
        p.setPen(QPen(color, 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)
        p.drawLine(QPointF(cx, top), QPointF(cx, bot))
        tip, d = (top, 3.2) if up else (bot, -3.2)
        path = QPainterPath(QPointF(cx - 3.2, tip + d))
        path.lineTo(cx, tip)
        path.lineTo(cx + 3.2, tip + d)
        p.drawPath(path)

    def _value_color(self, pct: float) -> QColor:
        return _load_color(pct) if pct >= 65 else QColor(theme.TEXT)

    def _paint_compact(self, p: QPainter) -> None:
        panel = self._panel()
        fv = QFontMetricsF(self._f_val_c)
        base = panel.top() + 18
        bar_y = panel.bottom() - 7
        sub, faint, track = QColor(theme.TEXT_SUB), QColor(theme.TEXT_FAINT), QColor(theme.TRACK)
        sep = QColor(theme.BORDER_STRONG)
        for idx, (kind, label, key, x, wid, lw) in enumerate(self._items):
            x += panel.left()
            if idx and key not in ("up", "write"):
                sx = round(x - 6) + .5
                p.setPen(QPen(sep, 1))
                p.drawLine(QPointF(sx, panel.top() + 9), QPointF(sx, panel.bottom() - 9))
            if kind == "pct":
                v = self._value(key)
                self._text(p, self._f_label, sub, x, base, label)
                s = f"{v:.0f}" if self._history[key] else "--"
                vx = x + lw + 4 + self._c_val_w - fv.horizontalAdvance(s)
                self._text(p, self._f_val_c, self._value_color(v), vx, base, s)
                self._text(p, self._f_unit, faint, x + lw + 4 + self._c_val_w + 1, base, "%")
                # 占用条
                r = QRectF(x, bar_y, wid, 2.5)
                p.setPen(Qt.NoPen)
                p.setBrush(track)
                p.drawRoundedRect(r, 1.25, 1.25)
                if v > 0:
                    p.setBrush(_load_color(v))
                    p.drawRoundedRect(QRectF(x, bar_y, max(2.5, wid * min(v, 100) / 100), 2.5),
                                      1.25, 1.25)
            else:
                if key in ("read", "write"):
                    col = QColor(theme.CHART_DISK if key == "read" else theme.CHART_MEM)
                    self._text(p, self._f_label, col, x, base, label)
                    pair = (self._read, self._write)
                else:
                    col = QColor(theme.CHART_NET_DOWN if key == "down" else theme.CHART_NET_UP)
                    self._arrow(p, x + 4, base, key == "up", col)
                    pair = (self._down, self._up)
                val, unit = _split_rate(self._value(key)) if self._has_data else ("--", "B/s")
                vx = x + lw + 3 + self._c_rate_w - fv.horizontalAdvance(val)
                self._text(p, self._f_val_c, QColor(theme.TEXT), vx, base, val)
                self._text(p, self._f_unit, faint, x + lw + 3 + self._c_rate_w + 2, base, unit)
                # 网速没有上限，用一条以近 60 次峰值为满格的细条
                hist = self._history[key]
                peak = max(max(pair[0], default=0), max(pair[1], default=0), 64 * 1024)
                frac = min(1.0, (hist[-1] if hist else 0) / peak)
                r = QRectF(x, bar_y, wid, 2.5)
                p.setPen(Qt.NoPen)
                p.setBrush(track)
                p.drawRoundedRect(r, 1.25, 1.25)
                if frac > 0:
                    p.setBrush(col)
                    p.drawRoundedRect(QRectF(x, bar_y, max(2.5, wid * frac), 2.5), 1.25, 1.25)

    def _spark(self, p, rect: QRectF, data, vmax: float, color: QColor, fill: bool) -> None:
        n = len(data)
        if n < 2:
            return
        step = rect.width() / (_HISTORY - 1)
        x0 = rect.right() - (n - 1) * step
        path = QPainterPath()
        for i, v in enumerate(data):
            y = rect.bottom() - rect.height() * min(1.0, max(0.0, v / vmax))
            pt = QPointF(x0 + i * step, y)
            if i:
                path.lineTo(pt)
            else:
                path.moveTo(pt)
        if fill:
            area = QPainterPath(path)
            area.lineTo(rect.right(), rect.bottom())
            area.lineTo(x0, rect.bottom())
            area.closeSubpath()
            g = QLinearGradient(rect.topLeft(), rect.bottomLeft())
            c1, c2 = QColor(color), QColor(color)
            c1.setAlpha(80)
            c2.setAlpha(6)
            g.setColorAt(0, c1)
            g.setColorAt(1, c2)
            p.setPen(Qt.NoPen)
            p.setBrush(g)
            p.drawPath(area)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(color, 1.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPath(path)

    def _paint_detail(self, p: QPainter) -> None:
        panel = self._panel()
        pad, rh, gap = self._pad, self._row_h, self._row_gap
        left, right = panel.left() + pad, panel.right() - pad
        fv = QFontMetricsF(self._f_val_d)
        fu = QFontMetricsF(self._f_unit)
        fn = QFontMetricsF(self._f_net_d)
        sub, faint, grid = QColor(theme.TEXT_SUB), QColor(theme.TEXT_FAINT), QColor(theme.GRID)
        y = panel.top() + pad - 1
        colors = {"cpu": theme.CHART_CPU, "mem": theme.CHART_MEM, "gpu": theme.CHART_GPU}
        for label, key in self._metrics():
            base = y + 12
            spark = QRectF(left, y + 18, right - left, rh - 20)
            # 基线
            p.setPen(QPen(grid, 1))
            p.drawLine(QPointF(left, spark.bottom() + .5), QPointF(right, spark.bottom() + .5))
            if key not in ("net", "disk"):
                v = self._value(key)
                dot = _load_color(v) if self._history[key] else faint
                p.setPen(Qt.NoPen)
                p.setBrush(dot)
                p.drawEllipse(QPointF(left + 3, base - 4), 3, 3)
                self._text(p, self._f_label, sub, left + 10, base, label)
                s = f"{v:.0f}" if self._history[key] else "--"
                ux = right - fu.horizontalAdvance("%")
                self._text(p, self._f_unit, faint, ux, base, "%")
                self._text(p, self._f_val_d, self._value_color(v),
                           ux - 1 - fv.horizontalAdvance(s), base, s)
                hist = self._history[key]
                self._spark(p, spark, hist, 100.0, QColor(colors[key]), True)
            else:
                self._text(p, self._f_label, sub, left + 10, base, label)
                if key == "disk":
                    first, second = "read", "write"
                    c_down, c_up = QColor(theme.CHART_DISK), QColor(theme.CHART_MEM)
                else:
                    first, second = "down", "up"
                    c_down, c_up = QColor(theme.CHART_NET_DOWN), QColor(theme.CHART_NET_UP)
                p.setPen(Qt.NoPen)
                p.setBrush(c_down)
                p.drawEllipse(QPointF(left + 3, base - 4), 3, 3)
                unit_w = max(fu.horizontalAdvance(u) for u in ("KB/s", "MB/s", "GB/s"))
                rate_w = self._rate_width(self._f_net_d)
                x = right
                for k, col in ((second, c_up), (first, c_down)):
                    val, unit = _split_rate(self._value(k)) if self._has_data else ("--", "B/s")
                    x -= unit_w
                    self._text(p, self._f_unit, faint, x, base, unit)
                    x -= 2
                    self._text(p, self._f_net_d, QColor(theme.TEXT),
                               x - fn.horizontalAdvance(val), base, val)
                    x -= rate_w + 2
                    if key == "disk":
                        self._text(p, self._f_label, col, x - 12, base, "读" if k == "read" else "写")
                    else:
                        self._arrow(p, x - 4, base, k == "up", col)
                    x -= 19
                a, b = self._history[first], self._history[second]
                vmax = max(max(a, default=0), max(b, default=0), 64 * 1024) * 1.15
                self._spark(p, spark, a, vmax, c_down, True)
                self._spark(p, spark, b, vmax, c_up, False)
            y += rh + gap

    # ------------------------------------------------------------ 屏幕与位置
    def _avail(self, geo: QRect | None = None) -> QRect:
        geo = geo or self.geometry()
        screen = QGuiApplication.screenAt(geo.center()) or self.screen() \
            or QGuiApplication.primaryScreen()
        return screen.availableGeometry() if screen else QRect(0, 0, 1920, 1080)

    def _watch_screen(self, screen) -> None:
        try:
            screen.availableGeometryChanged.connect(
                lambda *_: QTimer.singleShot(0, self.ensure_on_screen))
        except Exception:  # noqa: BLE001
            pass
        QTimer.singleShot(0, self.ensure_on_screen)

    def ensure_on_screen(self, snap: bool = False) -> None:
        """让面板（不含阴影）完整落在某块屏幕的可用区域内；snap 时吸附近处边缘。"""
        if not self.isVisible():
            return
        geo = self.geometry()
        avail = self._avail(geo)
        m = _SHADOW
        x, y = geo.x() + m, geo.y() + m              # 面板左上角
        w, h = geo.width() - 2 * m, geo.height() - 2 * m
        if snap:
            if abs(x - avail.left()) <= _SNAP:
                x = avail.left()
            elif abs(avail.right() + 1 - (x + w)) <= _SNAP:
                x = avail.right() + 1 - w
            if abs(y - avail.top()) <= _SNAP:
                y = avail.top()
            elif abs(avail.bottom() + 1 - (y + h)) <= _SNAP:
                y = avail.bottom() + 1 - h
        x = max(avail.left(), min(x, avail.right() + 1 - w))
        y = max(avail.top(), min(y, avail.bottom() + 1 - h))
        if (x - m, y - m) != (geo.x(), geo.y()):
            self.move(x - m, y - m)

    def _remember(self, key: str, value, cfg_field: str) -> None:
        _SESSION[key] = value
        cfg = _cfg()
        if cfg is not None and hasattr(cfg, cfg_field):
            try:
                setattr(cfg, cfg_field, value)
                cfg.save()
            except Exception:  # noqa: BLE001
                pass

    def _remember_pos(self) -> None:
        self._remember("pos", [self.x() + _SHADOW, self.y() + _SHADOW], "floating_pos")

    # ------------------------------------------------------------ 鼠标穿透
    def _apply_input_transparent(self, on: bool) -> None:
        handle = self.windowHandle()
        if handle is not None:
            # QWindow 级别切换：Windows 上就地修改扩展样式，不会隐藏/重建窗口
            handle.setFlag(Qt.WindowTransparentForInput, on)
        else:
            self.setWindowFlag(Qt.WindowTransparentForInput, on)

    def _poll_peek(self) -> None:
        """穿透状态下：鼠标在浮窗上并按住 Ctrl，临时恢复可点击（可右键取消穿透）。"""
        if not self._click_through or not self.isVisible():
            self._peek_timer.stop()
            return
        inside = self.geometry().contains(QCursor.pos())
        ctrl = bool(QGuiApplication.queryKeyboardModifiers() & Qt.ControlModifier)
        if inside and ctrl and not self._peek:
            self._peek = True
            self._apply_input_transparent(False)
            self.update()
        elif self._peek and not inside:
            self._peek = False
            self._apply_input_transparent(True)
            self.update()

    # ------------------------------------------------------------ 事件
    def _on_theme(self, *_):
        self._bg = None
        self.update()

    def showEvent(self, e):
        super().showEvent(e)
        if self._restore_pos is not None:
            self.move(self._restore_pos - QPoint(_SHADOW, _SHADOW))
            self._restore_pos = None
        self.ensure_on_screen()
        if self._click_through:
            self._peek_timer.start()

    def hideEvent(self, e):
        super().hideEvent(e)
        self._peek_timer.stop()
        # 隐藏即退出穿透：从主窗口 / 托盘重新显示浮窗后一定能再操作
        if self._click_through:
            self.set_click_through(False)

    def closeEvent(self, event):
        super().closeEvent(event)
        self.closed.emit()

    def event(self, e):
        if e.type() == QEvent.ToolTip:
            if self._tip and self._drag is None:
                QToolTip.showText(e.globalPos(), self._tip, self)
            else:
                QToolTip.hideText()
            return True
        return super().event(e)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and not self._locked:
            self._drag = e.globalPosition().toPoint() - self.pos()
            self._moved = False
            QToolTip.hideText()

    def mouseMoveEvent(self, e):
        if self._drag is not None and e.buttons() & Qt.LeftButton:
            self.move(e.globalPosition().toPoint() - self._drag)
            self._moved = True

    def mouseReleaseEvent(self, e):
        if self._drag is not None and self._moved:
            self.ensure_on_screen(snap=True)
            self._remember_pos()
        self._drag = None

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.LeftButton:
            point = e.position() - self._panel().topLeft()
            metric = None
            if self._layout == "compact":
                for _, _, key, left, width, _ in self._items:
                    if left <= point.x() <= left + width:
                        metric = key
                        break
            else:
                index = int((point.y() - self._pad + 1) // (self._row_h + self._row_gap))
                metrics = self._metrics()
                if 0 <= index < len(metrics):
                    metric = metrics[index][1]
            self._drag = None
            self.navigate.emit({"cpu": "process", "gpu": "history", "mem": "clean",
                                "read": "storage", "write": "storage", "disk": "storage",
                                "down": "network", "up": "network", "net": "network"}.get(metric, "overview"))

    def contextMenuEvent(self, e):
        menu = CheckableMenu(parent=self, indicatorType=MenuIndicatorType.CHECK)

        lay = CheckableMenu("布局", self, MenuIndicatorType.RADIO)
        lay.setIcon(FIF.LAYOUT)
        for key, text in _LAYOUTS:
            a = Action(text, checkable=True)
            a.setChecked(key == self._layout)
            a.triggered.connect(lambda _=False, k=key: self.set_layout(k))
            lay.addAction(a)
        menu.addMenu(lay)
        menu.addAction(Action(FIF.EDIT, "自定义指标与顺序…",
                              triggered=lambda: QTimer.singleShot(0, self.customize.emit)))

        op = CheckableMenu("不透明度", self, MenuIndicatorType.RADIO)
        op.setIcon(FIF.BRIGHTNESS)
        for v in _OPACITY_PRESETS:
            a = Action(f"{v}%", checkable=True)
            a.setChecked(v == self._opacity)
            a.triggered.connect(lambda _=False, val=v: self.set_panel_opacity(val))
            op.addAction(a)
        menu.addMenu(op)
        menu.addSeparator()

        lock = Action(FIF.PIN, "锁定位置", checkable=True)
        lock.setChecked(self._locked)
        lock.triggered.connect(lambda on: self.set_locked(on))
        menu.addAction(lock)
        ct = Action(FIF.CANCEL_MEDIUM if hasattr(FIF, "CANCEL_MEDIUM") else FIF.CANCEL,
                    "鼠标穿透（按住 Ctrl 悬停可恢复）", checkable=True)
        ct.setChecked(self._click_through)
        ct.triggered.connect(lambda on: self.set_click_through(on))
        menu.addAction(ct)
        menu.addSeparator()

        menu.addAction(Action(FIF.HOME, "打开主窗口", triggered=lambda: self.navigate.emit("overview")))
        menu.addAction(Action(FIF.WIFI, "查看网络", triggered=lambda: self.navigate.emit("network")))
        menu.addAction(Action(FIF.CLOSE, "关闭浮窗", triggered=self.close))
        QToolTip.hideText()
        menu.exec(e.globalPos())


class ColorPicker(QWidget):
    picked = Signal(str,str)

    def __init__(self):
        super().__init__(None,Qt.Tool|Qt.FramelessWindowHint|Qt.WindowStaysOnTopHint)
        self.screen = QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
        self.capture = self.screen.grabWindow(0)
        self.setGeometry(self.screen.geometry())
        self.setCursor(Qt.CrossCursor)
        self.setMouseTracking(True)
        self.point = QPoint(0,0)
        QShortcut(QKeySequence('Escape'),self,activated=self.close)

    def paintEvent(self,e):
        p = QPainter(self)
        p.drawPixmap(self.rect(),self.capture)
        p.setPen(QPen(QColor('white'),1))
        p.drawEllipse(self.point,9,9)
        p.fillRect(QRect(12,12,320,34),QColor('#202832'))
        p.setPen(QColor('white'))
        p.drawText(QRect(24,12,300,34),Qt.AlignVCenter,'点击取色 · Esc 取消 · 当前屏幕')

    def mouseMoveEvent(self,e):
        self.point = e.position().toPoint()
        self.update()

    def mousePressEvent(self,e):
        if e.button()!=Qt.LeftButton:
            self.close()
            return
        image = self.capture.toImage()
        x = min(image.width()-1,int(e.position().x()*image.width()/self.width()))
        y = min(image.height()-1,int(e.position().y()*image.height()/self.height()))
        color = image.pixelColor(x,y)
        self.picked.emit(color.name().upper(),f'{color.red()}, {color.green()}, {color.blue()}')
        self.close()


class TopmostHotkey(QWidget):
    changed = Signal(str)

    def __init__(self):
        super().__init__()
        self.enabled = False
        self.targets = set()
        self.hotkey_id = 0x4E42
        self.user = ctypes.windll.user32
        self.user.RegisterHotKey.argtypes = [ctypes.c_void_p,ctypes.c_int,ctypes.c_uint,ctypes.c_uint]
        self.user.UnregisterHotKey.argtypes = [ctypes.c_void_p,ctypes.c_int]
        self.user.GetForegroundWindow.restype = ctypes.c_void_p
        self.user.GetWindowLongW.argtypes = [ctypes.c_void_p,ctypes.c_int]
        self.user.SetWindowPos.argtypes = [ctypes.c_void_p,ctypes.c_void_p,ctypes.c_int,ctypes.c_int,ctypes.c_int,ctypes.c_int,ctypes.c_uint]
        self.user.IsWindow.argtypes = [ctypes.c_void_p]

    def enable(self,on):
        if on and not self.enabled:
            if not self.user.RegisterHotKey(int(self.winId()),self.hotkey_id,0x4003,0x54):
                raise RuntimeError('Ctrl+Alt+T 已被其他程序占用')
            self.enabled = True
        elif not on and self.enabled:
            self.user.UnregisterHotKey(int(self.winId()),self.hotkey_id)
            self.enabled = False

    def nativeEvent(self,event_type,message):
        from ctypes import wintypes
        msg = wintypes.MSG.from_address(int(message))
        if msg.message==0x0312 and msg.wParam==self.hotkey_id:
            hwnd = self.user.GetForegroundWindow()
            if hwnd:
                on = bool(self.user.GetWindowLongW(hwnd,-20)&8)
                self.user.SetWindowPos(hwnd,ctypes.c_void_p(-2 if on else -1),0,0,0,0,0x13)
                if on:
                    self.targets.discard(hwnd)
                else:
                    self.targets.add(hwnd)
                self.changed.emit('已取消窗口置顶' if on else '已置顶当前窗口')
            return True,0
        return super().nativeEvent(event_type,message)

    def shutdown(self):
        self.enable(False)
        for hwnd in self.targets:
            if self.user.IsWindow(ctypes.c_void_p(hwnd)):
                self.user.SetWindowPos(hwnd,ctypes.c_void_p(-2),0,0,0,0,0x13)
        self.targets.clear()
