"""网络页：实时流量（统计卡 + 吞吐曲线 + 网卡列表）、网络连接、网络工具。

性能约定：流量采样由主窗口的轮询驱动（``update_data`` 只在本页可见时调用），
并且只在「实时流量」分页可见时采样；连接列表只在「网络连接」分页可见时每 10 秒刷新，
页面隐藏后释放连接数据。会话累计流量保存在 ``core.network.shared_sampler()`` 中，
页面被主窗口回收重建后依然保留。
"""
from __future__ import annotations

import time
from collections import deque

from PySide6.QtCore import Qt, QTimer, QUrl, QRectF, QPointF
from PySide6.QtGui import QDesktopServices, QPainter, QPainterPath, QPen, QColor, QFont, QFontMetricsF
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QHBoxLayout, QVBoxLayout, QGridLayout, QWidget,
    QTableWidgetItem, QHeaderView,
)
from qfluentwidgets import (
    ComboBox, SearchLineEdit, CaptionLabel, StrongBodyLabel, BodyLabel, SegmentedWidget,
    SimpleCardWidget, PushButton, PrimaryPushButton, SwitchButton, ProgressBar,
    FluentIcon as FIF, MessageBoxBase, SubtitleLabel, qconfig, isDarkTheme,
)
from qfluentwidgets.components.widgets.table_view import TableItemDelegate

from core.network import shared_sampler, connections
from core import network_tools
from ui.feature_base import FeaturePage, table
from ui.common import Card, StatusPill, notify
from ui.diagnose_dialog import DiagnoseDialog
from ui.widgets.sparkline import HistoryChart, _nice_ceil
from ui.widgets.components import (
    ValueLabel, MiniBar, Dot, ElidedBodyLabel, ElidedCaptionLabel, ElidedStrongLabel,
    resolve_color, color_spec, num_font, ui_font,
)

DOWN, UP = "CHART_NET_DOWN", "CHART_NET_UP"
SUB_TEXT = (QColor("#5B6779"), QColor("#AAB4C3"))
FAINT_TEXT = (QColor("#8F9BAD"), QColor("#7D8797"))
ERROR_TEXT = (QColor("#DC2626"), QColor("#F05252"))
_UNITS = ("B", "KB", "MB", "GB", "TB")


# ---------------------------------------------------------------- 格式化
def split_bytes(num: float) -> tuple[str, str]:
    """字节数 → (数值, 单位)。超过 1000 就进位，避免出现「1013 KB」这种四位数。"""
    value, i = float(max(num or 0, 0)), 0
    while value >= 1000 and i < len(_UNITS) - 1:
        value /= 1024
        i += 1
    if i == 0:
        return f"{value:.0f}", "B"
    text = f"{value:.2f}" if value < 1 else f"{value:.1f}" if value < 100 else f"{value:.0f}"
    return text, _UNITS[i]


def fmt_size(num: float) -> str:
    return " ".join(split_bytes(num))


def fmt_rate(bps: float) -> str:
    v, u = split_bytes(bps)
    return f"{v} {u}/s"


def _axis_rate(bps: float) -> str:
    """坐标轴刻度：最多三位有效数字并去掉多余的 0（200 KB/s、2.5 MB/s）。"""
    value, i = float(bps), 0
    while value >= 1000 and i < len(_UNITS) - 1:
        value /= 1024
        i += 1
    text = f"{value:.2f}".rstrip("0").rstrip(".") if value < 10 else f"{value:.0f}"
    return f"{text} {_UNITS[i]}/s"


def fmt_link_speed(mbps: int) -> str:
    if not mbps:
        return ""
    if mbps >= 1000:
        return f"{mbps / 1000:.3g} Gbps"
    return f"{mbps} Mbps"


def fmt_duration(seconds: float) -> str:
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds} 秒"
    if seconds < 3600:
        return f"{seconds // 60} 分钟"
    return f"{seconds // 3600} 小时 {seconds % 3600 // 60} 分"


def _strip_error(message: str) -> str:
    """TaskWorker 的错误文本形如「RuntimeError: …」，界面上只显示后半句。"""
    head, sep, tail = message.partition(": ")
    return tail if sep and head.endswith(("Error", "Exception", "Expired")) else message


# ---------------------------------------------------------------- 小部件
_ICON_CACHE: dict[tuple, object] = {}


class GlyphBadge(QWidget):
    """浅色底圆角方块 + 线性图标；颜色在 paintEvent 里按主题解析。

    ``glyph`` 可以是 "down" / "up" / "inbox" / "outbox" 或 FluentIcon。
    """

    def __init__(self, glyph, color: str = "PRIMARY", size: int = 32, parent=None):
        super().__init__(parent)
        self._glyph = glyph
        self._color = color_spec(color)
        self.setFixedSize(size, size)
        qconfig.themeChanged.connect(self.update)

    def set_glyph(self, glyph, color=None) -> None:
        spec = color_spec(color) if color else self._color
        if glyph is self._glyph and spec == self._color:
            return
        self._glyph, self._color = glyph, spec
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        r = QRectF(self.rect())
        p.setPen(Qt.NoPen)
        p.setBrush(resolve_color(self._color, 46 if isDarkTheme() else 26))
        p.drawRoundedRect(r, r.width() * .26, r.width() * .26)
        color = resolve_color(self._color)
        if isinstance(self._glyph, str):
            s = r.width() / 24
            p.translate(r.width() * .5 - 12 * s * .72, r.height() * .5 - 12 * s * .72)
            p.scale(s * .72, s * .72)
            pen = QPen(color, 2.1)
            pen.setCapStyle(Qt.RoundCap)
            pen.setJoinStyle(Qt.RoundJoin)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            path = QPainterPath()
            g = self._glyph
            if g in ("down", "up"):
                a, b = (4, 19) if g == "down" else (20, 5)
                path.moveTo(12, a)
                path.lineTo(12, b)
                tip = b
                back = tip - 6 if g == "down" else tip + 6
                path.moveTo(6, back)
                path.lineTo(12, tip)
                path.lineTo(18, back)
            else:
                path.moveTo(4, 14)
                path.lineTo(4, 20)
                path.lineTo(20, 20)
                path.lineTo(20, 14)
                if g == "inbox":
                    path.moveTo(12, 3.5)
                    path.lineTo(12, 14.5)
                    path.moveTo(8, 10.5)
                    path.lineTo(12, 14.5)
                    path.lineTo(16, 10.5)
                else:
                    path.moveTo(12, 15)
                    path.lineTo(12, 3.5)
                    path.moveTo(8, 7.5)
                    path.lineTo(12, 3.5)
                    path.lineTo(16, 7.5)
            p.drawPath(path)
        else:
            key = (self._glyph, color.name())
            icon = _ICON_CACHE.get(key)
            if icon is None:
                icon = _ICON_CACHE[key] = self._glyph.icon(color=color)
            side = round(r.width() * .5)
            off = round((r.width() - side) / 2)
            icon.paint(p, off, off, side, side)
        p.end()


class RateChart(HistoryChart):
    """吞吐曲线：量程按 KB/MB 取整（200 KB/s、2.5 MB/s），刻度更好读。

    没有数据时照常画出网格与刻度，只在中间放一枚小提示胶囊，避免整块空白。
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._hint, self._placeholder = self._placeholder, ""

    def set_placeholder(self, text: str) -> None:
        self._hint = text
        self.update()

    def paintEvent(self, e) -> None:
        super().paintEvent(e)
        if not self._hint or any(len(s.data) >= 2 for s in self._series):
            return
        rect = self._plot_rect()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        font = ui_font(12)
        p.setFont(font)
        w = QFontMetricsF(font).horizontalAdvance(self._hint) + 28
        pill = QRectF(rect.center().x() - w / 2, rect.center().y() - 14, w, 28)
        p.setPen(QPen(resolve_color("BORDER"), 1))
        p.setBrush(resolve_color("CARD"))
        p.drawRoundedRect(pill, 14, 14)
        p.setPen(resolve_color("TEXT_SUB"))
        p.drawText(pill, Qt.AlignCenter, self._hint)
        p.end()

    def _scale_max(self) -> float:
        peak = max((max(s.data) for s in self._series if s.data), default=0.0)
        target = max(peak * 1.12, self._min_auto)
        unit = 1.0
        while target / unit >= 1000 and unit < 1024 ** 3:
            unit *= 1024
        top = _nice_ceil(target / unit)
        if top >= 1000:
            unit, top = unit * 1024, 1.0
        return top * unit


class StatTile(SimpleCardWidget):
    """统计卡：图标 + 标题 + 右侧注释；大号数值 + 单位；底部迷你趋势或占比条。"""

    def __init__(self, title: str, glyph: str, color: str, trend: bool, parent=None):
        super().__init__(parent)
        self.setFixedHeight(132)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 12)
        lay.setSpacing(6)
        head = QHBoxLayout()
        head.setSpacing(8)
        head.addWidget(GlyphBadge(glyph, color, 26))
        label = CaptionLabel(title)
        label.setTextColor(*SUB_TEXT)
        head.addWidget(label)
        self.note = ElidedCaptionLabel("")
        self.note.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.note.setTextColor(*FAINT_TEXT)
        head.addWidget(self.note, 1)
        lay.addLayout(head)
        self.value = ValueLabel("—", "", 26)
        lay.addWidget(self.value)
        lay.addStretch(1)
        self.trend = self.bar = None
        if trend:
            self.trend = HistoryChart(capacity=40, y_max=None, grid=False, min_auto=2048)
            self.trend.add_series("", color)
            self.trend.set_line_width(1.6)
            self.trend.set_fill_alpha(46)
            self.trend.setFixedHeight(30)
            self.trend.setAttribute(Qt.WA_TransparentForMouseEvents)
            lay.addWidget(self.trend)
        else:
            self.bar = MiniBar(color, height=5)
            self.bar.setFixedHeight(14)
            policy = self.bar.sizePolicy()
            policy.setRetainSizeWhenHidden(True)   # 尚无流量时隐藏占比条，但不让文字跳动
            self.bar.setSizePolicy(policy)
            self.bar.hide()
            lay.addWidget(self.bar)
            self.sub = ElidedCaptionLabel("")
            self.sub.setTextColor(*FAINT_TEXT)
            lay.addWidget(self.sub)

        self.set_pending(trend)

    def set_value(self, num: float, rate: bool, muted: bool = False) -> None:
        v, u = split_bytes(num)
        self.value.set_value(v, f"{u}/s" if rate else u)
        self.value.set_color("TEXT_FAINT" if muted else "TEXT")

    def set_pending(self, rate: bool) -> None:
        """首轮采样前：淡色「0 B/s」占位，而不是孤零零的破折号。"""
        self.set_value(0, rate, muted=True)
        if rate:
            self.note.setText("正在采样…")


class LegendItem(QWidget):
    """图例：色点 + 名称 + 当前值（等宽数字，固定宽度不抖动）。"""

    def __init__(self, name: str, color: str, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addWidget(Dot(color, 8), 0, Qt.AlignVCenter)
        label = CaptionLabel(name)
        label.setTextColor(*SUB_TEXT)
        lay.addWidget(label)
        self.value = BodyLabel("—")
        self.value.setFont(num_font(13, QFont.Weight.DemiBold))
        self.value.setMinimumWidth(78)
        lay.addWidget(self.value)

    def set_text(self, text: str) -> None:
        if self.value.text() != text:
            self.value.setText(text)


# ---------------------------------------------------------------- 网卡列表
KIND_ICONS = {
    "WLAN": FIF.WIFI, "以太网": FIF.CONNECT, "蓝牙": FIF.BLUETOOTH, "蜂窝": FIF.PHONE,
    "虚拟": FIF.VPN, "回环": FIF.SYNC, "其他": FIF.GLOBE,
}


class AdapterList(QWidget):
    """网卡表：网格对齐的列，行之间画细分隔线。网卡集合不变时只更新文字，不重建部件。"""

    HEADERS = ("网卡", "状态", "IP 地址", "MAC 地址", "下载", "上传")
    RATE_W = 112

    def __init__(self, parent=None):
        super().__init__(parent)
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(18)
        self.grid.setVerticalSpacing(14)
        self._names: list[str] = []
        self._rows: dict[str, dict] = {}
        self._header = []
        for col, text in enumerate(self.HEADERS):
            label = CaptionLabel(text)
            label.setTextColor(*FAINT_TEXT)
            if col >= 4:
                label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.grid.addWidget(label, 0, col + 1 if col else 0, 1, 2 if col == 0 else 1)
            self._header.append(label)
        self.grid.setColumnMinimumWidth(0, 32)
        self.grid.setColumnStretch(1, 4)
        self.grid.setColumnStretch(3, 4)
        self.grid.setColumnStretch(4, 3)
        self.grid.setColumnMinimumWidth(5, self.RATE_W)
        self.grid.setColumnMinimumWidth(6, self.RATE_W)
        qconfig.themeChanged.connect(self.update)

    def _rate_cell(self, color: str):
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(3)
        text = BodyLabel("—")
        text.setFont(num_font(13, QFont.Weight.DemiBold))
        text.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        bar = MiniBar(color, height=4)
        bar.setFixedHeight(6)
        policy = bar.sizePolicy()
        policy.setRetainSizeWhenHidden(True)  # 未连接时隐藏进度条，但保持行高与对齐
        bar.setSizePolicy(policy)
        lay.addWidget(text)
        lay.addWidget(bar)
        box.setFixedWidth(self.RATE_W)
        return box, text, bar

    def _build(self, rows: list[dict]) -> None:
        for row in self._rows.values():
            for w in row["widgets"]:
                self.grid.removeWidget(w)
                w.hide()
                w.deleteLater()
        self._rows.clear()
        for i, r in enumerate(rows, start=1):
            badge = GlyphBadge(KIND_ICONS.get(r["kind"], FIF.GLOBE), DOWN, 32)
            name_box = QWidget()
            nl = QVBoxLayout(name_box)
            nl.setContentsMargins(0, 0, 0, 0)
            nl.setSpacing(1)
            name = ElidedStrongLabel(r["name"])
            sub = ElidedCaptionLabel("")
            sub.setTextColor(*SUB_TEXT)
            nl.addWidget(name)
            nl.addWidget(sub)
            pill = StatusPill("未连接", "gray")
            addr_box = QWidget()
            al = QVBoxLayout(addr_box)
            al.setContentsMargins(0, 0, 0, 0)
            al.setSpacing(1)
            ipv4 = ElidedBodyLabel("—")
            ipv4.setFont(num_font(13, QFont.Weight.DemiBold))
            ipv6 = ElidedCaptionLabel("", mode=Qt.ElideMiddle)
            ipv6.setTextColor(*FAINT_TEXT)
            al.addWidget(ipv4)
            al.addWidget(ipv6)
            mac = ElidedCaptionLabel("—")
            mac.setFont(num_font(12))
            mac.setTextColor(*SUB_TEXT)
            down_box, down, down_bar = self._rate_cell(DOWN)
            up_box, up, up_bar = self._rate_cell(UP)
            for col, w in enumerate((badge, name_box, pill, addr_box, mac, down_box, up_box)):
                if col in (1, 3, 4):  # 弹性列：占满列宽，长文本由省略标签处理
                    self.grid.addWidget(w, i, col)
                else:
                    align = Qt.AlignVCenter | (Qt.AlignRight if col >= 5 else Qt.AlignLeft)
                    self.grid.addWidget(w, i, col, align)
            self._rows[r["name"]] = dict(
                widgets=(badge, name_box, pill, addr_box, mac, down_box, up_box), badge=badge, sub=sub,
                pill=pill, ipv4=ipv4, ipv6=ipv6, mac=mac, down=down, up=up, down_bar=down_bar,
                up_bar=up_bar, addr_box=addr_box)
        self._names = [r["name"] for r in rows]

    def set_rows(self, rows: list[dict], scale: float) -> None:
        names = [r["name"] for r in rows]
        if names != self._names:
            self._build(rows)
        scale = max(scale, 1.0)
        for r in rows:
            w = self._rows[r["name"]]
            w["badge"].set_glyph(KIND_ICONS.get(r["kind"], FIF.GLOBE), DOWN if r["active"] else "TEXT_FAINT")
            speed = fmt_link_speed(r["speed"]) if r["active"] and r["kind"] != "回环" else ""
            sub = " · ".join(x for x in (r["kind"], speed) if x)
            w["sub"].setText(sub)
            w["pill"].set_state("已连接", "green") if r["active"] else w["pill"].set_state("未连接", "gray")
            ipv4 = r["ipv4"][0] if r["ipv4"] else "—"
            if ipv4.startswith("169.254.") and not r["active"]:
                ipv4 = "未分配"
            w["ipv4"].setText(ipv4)
            w["ipv6"].setText(r["ipv6"][0] if r["ipv6"] else "无 IPv6 地址")
            tip = "\n".join(["IPv4：" + a for a in r["ipv4"]] + ["IPv6：" + a for a in r["ipv6"]])
            if w["addr_box"].toolTip() != tip:
                w["addr_box"].setToolTip(tip)
            w["mac"].setText(r["mac"] or "—")
            for key, bar in (("down", "down_bar"), ("up", "up_bar")):
                text = fmt_rate(r[key]) if r["active"] else "—"
                if w[key].text() != text:
                    w[key].setText(text)
                w[bar].set_value(min(100.0, r[key] / scale * 100) if r[key] > 0 else 0)
                w[bar].setVisible(r["active"])

    def paintEvent(self, _e) -> None:
        # 表头下方与各行之间的细分隔线
        if not self._names:
            return
        p = QPainter(self)
        p.setPen(QPen(resolve_color("BORDER"), 1))
        half = self.grid.verticalSpacing() / 2
        for row in range(1, len(self._names) + 1):
            rect = self.grid.cellRect(row, 1)
            if rect.isValid():
                y = round(rect.top() - half) + .5
                p.drawLine(QPointF(0, y), QPointF(self.width(), y))
        p.end()


# ---------------------------------------------------------------- 表格委托
CONN_STATES = {
    "ESTABLISHED": ("已建立", "green"), "LISTEN": ("监听", "blue"),
    "TIME_WAIT": ("等待超时", "amber"), "CLOSE_WAIT": ("等待关闭", "amber"),
    "SYN_SENT": ("正在连接", "blue"), "SYN_RECV": ("正在握手", "blue"),
    "FIN_WAIT1": ("正在关闭", "gray"), "FIN_WAIT2": ("正在关闭", "gray"),
    "LAST_ACK": ("正在关闭", "gray"), "CLOSING": ("正在关闭", "gray"),
    "CLOSE": ("已关闭", "gray"), "DELETE_TCB": ("已关闭", "gray"), "NONE": ("无状态", "gray"),
}
STATE_FILTERS = (
    ("全部状态", None), ("已建立", {"ESTABLISHED"}), ("监听", {"LISTEN"}),
    ("等待 / 关闭中", {"TIME_WAIT", "CLOSE_WAIT", "FIN_WAIT1", "FIN_WAIT2", "LAST_ACK", "CLOSING",
                   "CLOSE", "DELETE_TCB", "SYN_SENT", "SYN_RECV"}),
    ("无状态（UDP）", {"NONE"}),
)
STATE_RANK = {"ESTABLISHED": 0, "LISTEN": 1, "NONE": 3}
_PILL_KEYS = {
    "green": ("GREEN", "GREEN_SOFT"), "amber": ("AMBER", "AMBER_SOFT"), "red": ("RED", "RED_SOFT"),
    "blue": ("CHART_CPU", "PRIMARY_SOFT"), "gray": ("TEXT_SUB", "TRACK"),
}
PAINT_ROLE = Qt.UserRole + 7


def draw_pill(p: QPainter, rect: QRectF, text: str, kind: str) -> None:
    fg, bg = _PILL_KEYS.get(kind, _PILL_KEYS["gray"])
    font = ui_font(11, QFont.Weight.DemiBold)
    w = QFontMetricsF(font).horizontalAdvance(text) + 18
    pill = QRectF(rect.left() + 8, rect.center().y() - 10, w, 20)
    p.setPen(Qt.NoPen)
    p.setBrush(resolve_color(bg))
    p.drawRoundedRect(pill, 10, 10)
    p.setPen(resolve_color(fg))
    p.setFont(font)
    p.drawText(pill, Qt.AlignCenter, text)


class PaintDelegate(TableItemDelegate):
    """保留 Fluent 表格的悬停 / 选中背景，再为指定列自绘内容（数据放在 PAINT_ROLE）。"""

    def __init__(self, view, painters: dict):
        super().__init__(view)
        self.painters = painters

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        fn = self.painters.get(index.column())
        value = index.data(PAINT_ROLE)
        if fn is None or value is None:
            return
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        fn(painter, QRectF(option.rect).adjusted(0, self.margin, 0, -self.margin), value)
        painter.restore()


def set_cell(t, row: int, col: int, text: str, align=None, paint=None, tip=None, font=None) -> None:
    """复用已有单元格，只在内容变化时写入，避免每次刷新都新建 item。"""
    item = t.item(row, col)
    if item is None:
        item = QTableWidgetItem()
        if align is not None:
            item.setTextAlignment(align)
        if font is not None:
            item.setFont(font)
        t.setItem(row, col, item)
    if item.text() != text:
        item.setText(text)
    if paint is not None and item.data(PAINT_ROLE) != paint:
        item.setData(PAINT_ROLE, paint)
    tip = text if tip is None else tip
    if item.toolTip() != tip:
        item.setToolTip(tip)


def _paint_state(p, rect, state):
    label, kind = CONN_STATES.get(state, (state.title() if state else "—", "gray"))
    draw_pill(p, rect, label, kind)


# ---------------------------------------------------------------- 工具卡片部件
class Metric(QWidget):
    """测速结果：色点 + 名称；大号数值 + 单位；下方注释。"""

    def __init__(self, title: str, color: str, unit: str, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        head = QHBoxLayout()
        head.setSpacing(6)
        head.addWidget(Dot(color, 8), 0, Qt.AlignVCenter)
        label = CaptionLabel(title)
        label.setTextColor(*SUB_TEXT)
        head.addWidget(label)
        head.addStretch(1)
        lay.addLayout(head)
        self.unit = unit
        self.value = ValueLabel("—", "", 32)
        lay.addWidget(self.value)
        self.sub = ElidedCaptionLabel("")
        self.sub.setTextColor(*FAINT_TEXT)
        lay.addWidget(self.sub)

    def set(self, value: str, sub: str = "") -> None:
        self.value.set_value(value, self.unit if value != "—" else "")
        self.value.set_color("TEXT_FAINT" if value == "—" else "TEXT")
        self.sub.setText(sub)


class ActionTile(QWidget):
    """诊断 / 修复动作块：浅底圆角，图标 + 标题 + 说明 + 按钮。"""

    def __init__(self, icon, color: str, title: str, text: str, button: PushButton, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)
        head = QHBoxLayout()
        head.setSpacing(10)
        head.addWidget(GlyphBadge(icon, color, 30))
        head.addWidget(StrongBodyLabel(title))
        head.addStretch(1)
        lay.addLayout(head)
        desc = CaptionLabel(text)
        desc.setWordWrap(True)
        desc.setTextColor(*SUB_TEXT)
        lay.addWidget(desc)
        lay.addStretch(1)
        lay.addWidget(button, 0, Qt.AlignLeft)
        qconfig.themeChanged.connect(self.update)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(QPen(resolve_color("BORDER"), 1))
        p.setBrush(resolve_color("CARD_ALT"))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 8, 8)
        p.end()


class ResultMark(QWidget):
    """诊断结果的圆形对勾 / 叉号。"""

    def __init__(self, ok: bool | None, parent=None):
        super().__init__(parent)
        self.ok = ok
        self.setFixedSize(18, 18)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        key = "GREEN" if self.ok else "RED" if self.ok is False else "AMBER"
        p.setPen(Qt.NoPen)
        p.setBrush(resolve_color(key))
        p.drawEllipse(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5))
        pen = QPen(QColor("#FFFFFF"), 1.8)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        if self.ok:
            p.drawPolyline([QPointF(5, 9.3), QPointF(7.8, 12), QPointF(13, 6.3)])
        elif self.ok is False:
            p.drawLine(QPointF(6, 6), QPointF(12, 12))
            p.drawLine(QPointF(12, 6), QPointF(6, 12))
        else:
            p.drawLine(QPointF(9, 5), QPointF(9, 10))
            p.drawPoint(QPointF(9, 13))
        p.end()


# ---------------------------------------------------------------- 页面
class NetworkPage(FeaturePage):
    HISTORY = 60

    def __init__(self, parent=None):
        super().__init__('network', '网络', '查看实时流量与连接，并诊断和测试当前网络', parent)
        self.sampler = shared_sampler()
        self.rows, self.links, self.filtered = [], [], []
        self._search_index = []
        self._adapter_names = ()
        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(110)
        self._filter_timer.timeout.connect(self._filter)
        self.active_section = "monitor"
        self._down_hist: deque[float] = deque(maxlen=self.HISTORY)
        self._up_hist: deque[float] = deque(maxlen=self.HISTORY)
        self.status.hide()
        self.traffic_btn = self.button("进程网速", self._open_traffic)
        self.tabs = SegmentedWidget()
        for key, label in (("monitor", "实时流量"), ("links", "网络连接"), ("tools", "网络工具")):
            self.tabs.addItem(key, label)
        self.tabs.setFixedWidth(380)
        self.vbox.addWidget(self.tabs, 0, Qt.AlignLeft)
        self.sections: dict[str, QWidget] = {}
        self._build_monitor()
        self.connection_timer = QTimer(self)
        self.connection_timer.setInterval(10000)
        self.connection_timer.timeout.connect(self.refresh_connections)
        self.tabs.currentItemChanged.connect(self.show_section)
        self.tabs.setCurrentItem("monitor")
        self.show_section("monitor")

    def _open_traffic(self):
        host = self.window()
        host.goto("process")
        host.page("process").show_traffic()

    def _section(self, key: str) -> QVBoxLayout:
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(16)
        self.vbox.addWidget(box)
        self.sections[key] = box
        return lay

    # ============================================================ 实时流量
    def _build_monitor(self) -> None:
        lay = self._section("monitor")
        strip = QHBoxLayout()
        strip.setSpacing(12)
        self.tile_down = StatTile("下载", "down", DOWN, True)
        self.tile_up = StatTile("上传", "up", UP, True)
        self.tile_recv = StatTile("累计接收", "inbox", DOWN, False)
        self.tile_sent = StatTile("累计发送", "outbox", UP, False)
        for tile in (self.tile_down, self.tile_up, self.tile_recv, self.tile_sent):
            strip.addWidget(tile, 1)
        lay.addLayout(strip)

        c = Card("实时吞吐")
        self.chart_card = c
        self.legend_down = LegendItem("下载", DOWN)
        self.legend_up = LegendItem("上传", UP)
        c.head_right.addWidget(self.legend_down)
        c.head_right.addSpacing(10)
        c.head_right.addWidget(self.legend_up)
        c.head_right.addSpacing(12)
        self.select = ComboBox()
        self.select.addItem('全部网卡')
        self.select.setMinimumWidth(150)
        self.select.setToolTip("「全部网卡」合计物理网卡流量，不含虚拟网卡与回环")
        self.select.currentIndexChanged.connect(self._adapter_changed)
        c.head_right.addWidget(self.select)
        self.chart = RateChart(capacity=self.HISTORY, y_max=None, axis_labels=True,
                               formatter=_axis_rate, min_auto=10 * 1024,
                               placeholder="正在建立采样基线，约 2 秒后显示曲线")
        self.chart.setMinimumHeight(220)
        self.chart.add_series('下载', DOWN)
        self.chart.add_series('上传', UP)
        c.body.addWidget(self.chart)
        axis = QHBoxLayout()
        axis.setContentsMargins(0, 0, 0, 0)
        self.axis_left = CaptionLabel("")
        self.axis_right = CaptionLabel("现在")
        for label in (self.axis_left, self.axis_right):
            label.setTextColor(*FAINT_TEXT)
        self.axis_left.setContentsMargins(60, 0, 0, 0)
        axis.addWidget(self.axis_left)
        axis.addStretch(1)
        axis.addWidget(self.axis_right)
        c.body.addLayout(axis)
        c.body.setSpacing(4)
        lay.addWidget(c)

        c = Card("网络适配器")
        self.adapter_card = c
        show_all = CaptionLabel("显示未连接与虚拟网卡")
        show_all.setTextColor(*SUB_TEXT)
        self.show_all = SwitchButton()
        self.show_all.setOnText("")
        self.show_all.setOffText("")
        self.show_all.checkedChanged.connect(lambda _=None: self._render_adapters())
        self.copy_adapter = PushButton(FIF.COPY, "复制地址")
        self.copy_adapter.setToolTip("复制所选网卡的 IPv4 和 IPv6 地址，不含 MAC 地址")
        self.copy_adapter.setEnabled(False)
        self.copy_adapter.clicked.connect(self._copy_addresses)
        c.head_right.addWidget(self.copy_adapter)
        c.head_right.addWidget(show_all)
        c.head_right.addWidget(self.show_all)
        self.adapters = AdapterList()
        self.adapters.hide()              # 首轮数据到达前只显示「正在读取」提示
        c.body.addWidget(self.adapters)
        self.adapter_empty = CaptionLabel("正在读取网卡信息…")
        self.adapter_empty.setTextColor(*FAINT_TEXT)
        self.adapter_empty.setAlignment(Qt.AlignCenter)
        self.adapter_empty.setMinimumHeight(60)
        c.body.addWidget(self.adapter_empty)
        lay.addWidget(c)

    # ============================================================ 网络连接
    def _build_links(self) -> None:
        lay = self._section("links")
        c = Card('网络连接', '双击定位进程')
        self.links_card = c
        self.links_count = CaptionLabel("")
        self.links_count.setTextColor(*SUB_TEXT)
        c.head_right.addWidget(self.links_count)
        self.refresh_btn = PushButton(FIF.SYNC, '刷新')
        self.refresh_btn.clicked.connect(self.refresh_connections)
        c.head_right.addWidget(self.refresh_btn)
        bar = QHBoxLayout()
        bar.setSpacing(10)
        self.search = SearchLineEdit()
        self.search.setPlaceholderText("程序、PID、IP 或端口  Ctrl+F")
        self.search.setAccessibleName("筛选网络连接")
        self.search.textChanged.connect(self._queue_filter)
        self.search.returnPressed.connect(self._filter)
        self.search.searchSignal.connect(self._filter)
        QShortcut(QKeySequence.Find, c, self._focus_search)
        QShortcut(QKeySequence(Qt.Key_Escape), c, self._clear_filters)
        bar.addWidget(self.search, 1)
        self.proto = ComboBox()
        self.proto.addItems(["全部协议", "TCP", "UDP"])
        self.proto.setMinimumWidth(116)
        self.proto.currentIndexChanged.connect(self._filter)
        bar.addWidget(self.proto)
        self.state_filter = ComboBox()
        self.state_filter.addItems([name for name, _ in STATE_FILTERS])
        self.state_filter.setMinimumWidth(150)
        self.state_filter.currentIndexChanged.connect(self._filter)
        bar.addWidget(self.state_filter)
        self.copy_link = PushButton(FIF.COPY, "复制连接")
        self.copy_link.setToolTip("复制选中行（Ctrl+C）")
        self.copy_link.setEnabled(False)
        self.copy_link.clicked.connect(self._copy_link)
        bar.addWidget(self.copy_link)
        c.body.addLayout(bar)
        self.connections = table(['进程', 'PID', '协议', '本地地址', '远端地址', '状态'], 460)
        self.connections.setItemDelegate(PaintDelegate(self.connections, {5: _paint_state}))
        self.connections.setWordWrap(False)
        self.connections.setTextElideMode(Qt.ElideMiddle)
        head = self.connections.horizontalHeader()
        head.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        for col, (mode, width) in enumerate(((QHeaderView.Stretch, 0), (QHeaderView.Fixed, 84),
                                             (QHeaderView.Fixed, 72), (QHeaderView.Stretch, 0),
                                             (QHeaderView.Stretch, 0), (QHeaderView.Fixed, 112))):
            head.setSectionResizeMode(col, mode)
            if width:
                self.connections.setColumnWidth(col, width)
        pid_head = self.connections.horizontalHeaderItem(1)
        if pid_head is not None:  # 数值列：表头与数值同为右对齐
            pid_head.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.connections.cellActivated.connect(self._goto_process)
        self.connections.itemSelectionChanged.connect(self._link_selection_changed)
        QShortcut(QKeySequence.Copy, self.connections, self._copy_link,
                  context=Qt.WidgetWithChildrenShortcut)
        c.body.addWidget(self.connections)
        self.links_empty = CaptionLabel("正在读取网络连接…")
        self.links_empty.setTextColor(*FAINT_TEXT)
        self.links_empty.setAlignment(Qt.AlignCenter)
        self.links_empty.setMinimumHeight(120)
        c.body.addWidget(self.links_empty)
        self.clear_filters = PushButton("清空筛选")
        self.clear_filters.clicked.connect(self._clear_filters)
        self.clear_filters.hide()
        c.body.addWidget(self.clear_filters, 0, Qt.AlignHCenter)
        self.connections.hide()
        lay.addWidget(c)

    # ============================================================ 网络工具
    def build_tools(self) -> None:
        lay = self._section("tools")

        speed = Card("网络测速")
        speed.set_hint("通过 Cloudflare 测量，单次约消耗 12 MB 流量")
        self.speed_pill = StatusPill("", "gray")
        self.speed_pill.hide()
        speed.head_right.addWidget(self.speed_pill)
        self.speed_btn = PrimaryPushButton(FIF.SPEED_HIGH, "开始测速")
        self.speed_btn.clicked.connect(self.run_speed_test)
        speed.head_right.addWidget(self.speed_btn)
        metrics = QHBoxLayout()
        metrics.setSpacing(24)
        self.m_latency = Metric("HTTPS 往返", "CHART_CPU", "ms")
        self.m_down = Metric("下载", DOWN, "Mbps")
        self.m_up = Metric("上传", UP, "Mbps")
        for m in (self.m_latency, self.m_down, self.m_up):
            m.set("—", "尚未测速")
            metrics.addWidget(m, 1)
        speed.body.addLayout(metrics)
        self.speed_progress = ProgressBar()
        self.speed_progress.setRange(0, 1000)
        self.speed_progress.setValue(0)
        self.speed_progress.hide()
        speed.body.addWidget(self.speed_progress)
        self.speed_status = CaptionLabel("点击「开始测速」测量延迟与上下行带宽，测速期间请暂停大流量下载。")
        self.speed_status.setWordWrap(True)
        self.speed_status.setTextColor(*SUB_TEXT)
        speed.body.addWidget(self.speed_status)
        lay.addWidget(speed)

        repair = Card("诊断与修复")
        repair.set_hint("网页打不开、断网或 DNS 异常时可以依次尝试")
        tiles = QHBoxLayout()
        tiles.setSpacing(12)
        self.diagnose_btn = PushButton("开始诊断")
        self.diagnose_btn.clicked.connect(self.run_diagnostics)
        self.flush_btn = PushButton("刷新缓存")
        self.flush_btn.clicked.connect(self.flush_dns)
        self.dhcp_btn = PushButton("选择网卡…")
        self.dhcp_btn.clicked.connect(self.pick_dhcp_adapter)
        tiles.addWidget(ActionTile(FIF.SEARCH, "CHART_CPU", "网络诊断",
                                   "依次检测默认网关、网关连通性、系统 DNS 与互联网访问。", self.diagnose_btn), 1)
        tiles.addWidget(ActionTile(FIF.BROOM, "CHART_GPU", "刷新 DNS 缓存",
                                   "清除本机缓存的域名解析结果，可解决网站换地址后打不开的问题。", self.flush_btn), 1)
        tiles.addWidget(ActionTile(FIF.ROTATE, "CHART_MEM", "续租 IPv4 地址",
                                   "向路由器重新申请 IP 地址；续租时所选网卡可能短暂断开。", self.dhcp_btn), 1)
        repair.body.addLayout(tiles)
        self.repair_status = CaptionLabel("")
        self.repair_status.setWordWrap(True)
        self.repair_status.setTextColor(*SUB_TEXT)
        self.repair_status.hide()
        repair.body.addWidget(self.repair_status)
        lay.addWidget(repair)

        dns = Card("DNS 优选")
        dns.set_hint(f"向每个公共 DNS 查询 {len(network_tools.DNS_DOMAINS)} 个域名，按成功次数和中位延迟排序")
        self.dns_btn = PushButton(FIF.SPEED_MEDIUM, "测试 DNS")
        self.dns_btn.clicked.connect(self.run_dns_test)
        dns.head_right.addWidget(self.dns_btn)
        self.dns_best = StrongBodyLabel("")
        self.dns_best.hide()
        dns.body.addWidget(self.dns_best)
        self.dns_table = table(["提供商", "首选地址", "备用地址", "成功", "中位延迟"], 0)
        self.dns_table.setItemDelegate(PaintDelegate(self.dns_table, {4: self._paint_latency}))
        self.dns_table.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        head = self.dns_table.horizontalHeader()
        head.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        for col, (mode, width) in enumerate(((QHeaderView.Stretch, 0), (QHeaderView.Fixed, 140),
                                             (QHeaderView.Fixed, 150), (QHeaderView.Fixed, 72),
                                             (QHeaderView.Stretch, 0))):
            head.setSectionResizeMode(col, mode)
            if width:
                self.dns_table.setColumnWidth(col, width)
        ok_head = self.dns_table.horizontalHeaderItem(3)
        if ok_head is not None:
            ok_head.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.dns_table.hide()
        dns.body.addWidget(self.dns_table)
        self.dns_status = CaptionLabel(f"点击「测试 DNS」比较 {len(network_tools.RESOLVERS)} 个常用公共 DNS 的响应速度。")
        self.dns_status.setTextColor(*SUB_TEXT)
        self.dns_status.setWordWrap(True)
        dns.body.addWidget(self.dns_status)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.copy_dns_btn = PushButton(FIF.COPY, "复制选中地址")
        self.copy_dns_btn.clicked.connect(self.copy_dns)
        self.copy_dns_btn.setEnabled(False)
        row.addWidget(self.copy_dns_btn)
        settings = PushButton(FIF.SETTING, "打开 Windows 网络设置")
        settings.clicked.connect(lambda: QDesktopServices.openUrl(QUrl("ms-settings:network-status")))
        row.addWidget(settings)
        row.addStretch()
        dns.body.addLayout(row)
        self.dns_results = []
        self._dns_max = 1.0
        lay.addWidget(dns)

    # ============================================================ 分页切换 / 生命周期
    def show_section(self, key):
        if key not in self.sections:
            if key == "links":
                self._build_links()
            elif key == "tools":
                self.build_tools()
            else:
                return
        if self._filter_timer.isActive():
            self._filter()
        self.active_section = key
        for name, box in self.sections.items():
            box.setVisible(name == key)
        self.verticalScrollBar().setValue(0)
        if key == "links" and self.isVisible():
            self.refresh_connections()
            self.connection_timer.start()
        else:
            self.connection_timer.stop()
        if key == "monitor" and self.isVisible():
            self.refresh()

    def showEvent(self, e):
        super().showEvent(e)
        if self.active_section == "monitor":
            self.refresh()
        elif self.active_section == "links":
            self.refresh_connections()
            self.connection_timer.start()

    def hideEvent(self, e):
        self.connection_timer.stop()
        self._filter_timer.stop()
        # 连接列表随时可以重新读取：隐藏时释放，减少常驻内存
        if "links" in self.sections:
            self.links, self.filtered = [], []
            self._search_index.clear()
            self.clear_filters.hide()
            self.links_count.clear()
            self.copy_link.setEnabled(False)
            self.connections.setRowCount(0)
            self.connections.hide()
            self.links_empty.setText("正在读取网络连接…")
            self.links_empty.show()
        super().hideEvent(e)

    def shutdown(self):
        self.connection_timer.stop()
        self._filter_timer.stop()

    def update_data(self, _data):
        """主窗口每次轮询调用（仅本页可见时）：借此节拍采样网卡流量。"""
        if self.isVisible() and self.active_section == "monitor":
            self.refresh()

    # ============================================================ 流量采样
    def refresh(self):
        if self.active_section == "links":
            self.refresh_connections()
            return
        if self.active_section != "monitor":
            return
        if any(getattr(w, '_network_sample', False) for w in self._tasks):
            return
        w = self.run(self.sampler.sample, self._show_adapters, on_error=self._sample_failed)
        w._network_sample = True

    def _sample_failed(self, message):
        if not self.isVisible() or self.active_section != "monitor":
            return
        self._reset_rates()
        self.adapter_empty.setText("无法读取网卡信息：" + _strip_error(message))
        self.adapter_empty.show()

    def _show_adapters(self, rows):
        if not self.isVisible() or self.active_section != "monitor":
            return
        self.rows = rows
        names = ['全部网卡'] + [r['name'] for r in rows if r['active'] or not r['virtual']]
        if self.select.currentText() not in names and self.select.currentIndex() > 0:
            names.append(self.select.currentText())
        if tuple(names) != self._adapter_names:
            self._adapter_names = tuple(names)
            current = self.select.currentText()
            self.select.blockSignals(True)
            self.select.clear()
            self.select.addItems(names)
            self.select.setCurrentIndex(max(0, self.select.findText(current)))
            self.select.blockSignals(False)

        selected = self._selected()
        down = sum(r['down'] for r in selected)
        up = sum(r['up'] for r in selected)
        received = sum(r['received'] for r in selected)
        sent = sum(r['sent'] for r in selected)

        if self.sampler.gap or not selected:
            # 刚打开或长时间隐藏后，清除断档前的速率和峰值。
            self._reset_rates()
            if not selected:
                self.chart.set_placeholder("所选网卡不可用，请检查设备或切换到其他网卡")
        else:
            self._down_hist.append(down)
            self._up_hist.append(up)
            self.chart.push_values(down, up)
            self.tile_down.trend.push_values(down)
            self.tile_up.trend.push_values(up)
            self.tile_down.set_value(down, True)
            self.tile_up.set_value(up, True)
            self.legend_down.set_text(fmt_rate(down))
            self.legend_up.set_text(fmt_rate(up))
            self.tile_down.note.setText(f"峰值 {fmt_rate(max(self._down_hist))}")
            self.tile_up.note.setText(f"峰值 {fmt_rate(max(self._up_hist))}")
            interval = self.sampler.interval or 1.5
            span = round(interval * (self.HISTORY - 1))
            self.axis_left.setText(f"{span} 秒前")
        self._show_totals(received, sent)
        self.copy_adapter.setEnabled(bool(self._addresses()))
        self._render_adapters()

    def _show_totals(self, received: float, sent: float) -> None:
        total = received + sent
        started = self.sampler.started or time.time()
        elapsed = time.time() - started
        since = time.strftime("%H:%M", time.localtime(started))
        for tile, part in ((self.tile_recv, received), (self.tile_sent, sent)):
            tile.set_value(part, False, muted=not part)
            tile.bar.setVisible(total > 0)
            if total:
                share = part / total * 100
                tile.bar.set_value(share)
                text = f"占比 {share:.0f}% · {fmt_duration(elapsed)}"
            else:
                text = f"自 {since} 起统计 · 暂无流量"
            if tile.sub.fullText() != text:
                tile.sub.setText(text)

    def _render_adapters(self):
        rows = self.rows if self.show_all.isChecked() else [
            r for r in self.rows if r['active'] and not r['virtual']]
        hidden = len(self.rows) - len(rows)
        connected = sum(1 for r in self.rows if r['active'] and not r['virtual'])
        hint = f"{connected} 张已连接"
        if hidden:
            hint += f" · 已隐藏 {hidden} 张未连接或虚拟网卡"
        self.adapter_card.set_hint(hint)
        scale = self.chart._scale_max() if self.rows else 1.0
        self.adapters.set_rows(rows, scale)
        self.adapters.setVisible(bool(rows))
        self.adapter_empty.setVisible(not rows)
        if not rows:
            self.adapter_empty.setText("没有已连接的物理网卡，打开右上角开关可查看全部网卡"
                                       if self.rows else "未发现可用网卡，请检查网络设备后按 F5 刷新")

    def _selected(self):
        if self.select.currentIndex() <= 0:
            physical = [r for r in self.rows if not r['virtual']]
            return physical or [r for r in self.rows if r['kind'] != '回环']
        return [r for r in self.rows if r['name'] == self.select.currentText()]

    def _addresses(self):
        lines = []
        for row in self._selected():
            addresses = [*row["ipv4"], *row["ipv6"]]
            if addresses:
                lines.append(row["name"] + "  " + "  ".join(addresses))
        return lines

    def _copy_addresses(self):
        lines = self._addresses()
        if lines:
            QApplication.clipboard().setText("\n".join(lines))
            notify(self, "success", "已复制网卡地址", duration=1400)

    def _clear_history(self):
        self._down_hist.clear()
        self._up_hist.clear()
        self.chart.clear()
        self.tile_down.trend.clear()
        self.tile_up.trend.clear()

    def _reset_rates(self):
        self._clear_history()
        self.chart.set_placeholder("正在采样所选网卡…")
        self.axis_left.clear()
        for tile in (self.tile_down, self.tile_up):
            tile.set_pending(True)
        self.legend_down.set_text("—")
        self.legend_up.set_text("—")

    def _adapter_changed(self):
        self._reset_rates()
        self.copy_adapter.setEnabled(bool(self._addresses()))
        if self.rows:
            # 立即用上一帧刷新累计值与列表，速率等下一次采样
            selected = self._selected()
            self._show_totals(sum(r['received'] for r in selected), sum(r['sent'] for r in selected))

    # ============================================================ 网络连接
    def _clear_filters(self):
        self.search.clear()
        self.proto.setCurrentIndex(0)
        self.state_filter.setCurrentIndex(0)
        self._focus_search()

    def _queue_filter(self, text):
        if text and len(self.links) > 150:
            self._filter_timer.start()
        else:
            self._filter()

    def _focus_search(self):
        self.search.setFocus()
        self.search.selectAll()
        self.ensureWidgetVisible(self.search)

    def _selected_link(self):
        selected = self.connections.selectionModel().selectedRows()
        if selected and 0 <= selected[0].row() < len(self.filtered):
            return self.filtered[selected[0].row()]
        return None

    def _link_selection_changed(self):
        self.copy_link.setEnabled(self._selected_link() is not None)

    def _copy_link(self):
        row = self._selected_link()
        if row:
            QApplication.clipboard().setText("\t".join(row))
            notify(self, "success", "已复制网络连接", duration=1400)

    def refresh_connections(self):
        if not self.refresh_btn.isEnabled():
            return
        if not self.links:
            self.links_empty.setText("正在读取网络连接…")
        self.run(connections, self._show_connections, self.refresh_btn, on_error=self._links_failed)

    def _links_failed(self, message):
        if not self.isVisible() or self.active_section != "links":
            return
        text = _strip_error(message)
        self.links_count.setText("")
        if not self.links:
            self.connections.hide()
            self.links_empty.setText("读取失败：" + text)
            self.links_empty.show()
        notify(self, "error", "无法读取网络连接", text)

    def _show_connections(self, rows):
        if not self.isVisible() or self.active_section != "links":
            return
        # 活跃连接排在前面，其次是监听端口，UDP 无状态端点最后
        rows.sort(key=lambda r: (STATE_RANK.get(r[5], 2), r[0].casefold(), r[3]))
        if rows != self.links:
            self.links = rows
            self._search_index = [
                " ".join((*row, CONN_STATES.get(row[5], ("",))[0])).casefold() for row in rows
            ]
        counts = {}
        for r in rows:
            for i, (_name, states) in enumerate(STATE_FILTERS):
                if states is None or r[5] in states:
                    counts[i] = counts.get(i, 0) + 1
        for i, (name, _states) in enumerate(STATE_FILTERS):
            text = f"{name}（{counts.get(i, 0)}）"
            if self.state_filter.itemText(i) != text:
                self.state_filter.setItemText(i, text)
        self._filter()

    def _filter(self, *_):
        self._filter_timer.stop()
        words = self.search.text().casefold().split()
        proto = self.proto.currentText()
        states = STATE_FILTERS[max(0, self.state_filter.currentIndex())][1]
        out = []
        for index, r in enumerate(self.links):
            if proto != "全部协议" and r[2] != proto:
                continue
            if states is not None and r[5] not in states:
                continue
            if words and not all(word in self._search_index[index] for word in words):
                continue
            out.append(r)
        self.clear_filters.setVisible(bool(self.links) and not out)
        if out != self.filtered:
            self._update_table(out)
        total = len(self.links)
        self.links_count.setText(f"显示 {len(out)} / {total} 条" if len(out) != total else f"共 {total} 条")
        self.connections.setVisible(bool(out))
        self.links_empty.setVisible(not out)
        if not out:
            self.links_empty.setText("没有符合筛选条件的连接" if self.links else "当前没有网络连接")

    def _update_table(self, out):
        selected = self._selected_link()
        previous, self.filtered = self.filtered, out
        t = self.connections
        scroll = t.verticalScrollBar().value()
        t.setUpdatesEnabled(False)
        try:
            t.clearSelection()
            t.setRowCount(len(out))
            right = Qt.AlignRight | Qt.AlignVCenter
            mono = num_font(13)
            for i, r in enumerate(out):
                if i < len(previous) and previous[i] == r:
                    continue
                set_cell(t, i, 0, r[0])
                set_cell(t, i, 1, r[1], align=right, font=mono)
                set_cell(t, i, 2, r[2])
                set_cell(t, i, 3, r[3], font=mono)
                set_cell(t, i, 4, r[4], font=mono)
                label = CONN_STATES.get(r[5], (r[5],))[0]
                set_cell(t, i, 5, "", paint=r[5], tip=f"{label}（{r[5]}）")
            if selected in out:
                t.selectRow(out.index(selected))
                t.verticalScrollBar().setValue(scroll)
            elif selected is not None:
                t.setCurrentCell(-1, -1)
        finally:
            t.setUpdatesEnabled(True)
        self._link_selection_changed()

    def _goto_process(self, row, column):
        if not 0 <= row < len(self.filtered):
            return
        pid = self.filtered[row][1]  # 切页的 hideEvent 会清空连接表。
        if not pid.isdecimal():
            notify(self, "info", "无法定位进程", "Windows 未提供该连接的 PID。")
            return
        host = self.window()
        host.goto('process')
        p = host.page('process')
        if p:
            p.show_pid(pid)

    # ============================================================ 工具：通用
    def _busy(self, button, text, fn, done, *, progress=None, on_error=None):
        original = button.text()
        button.setText(text)
        worker = self.run(fn, done, button, progress=progress, on_error=on_error)
        worker.finished.connect(lambda: button.setText(original))
        return worker

    def _set_repair_status(self, text, error=False):
        self.repair_status.setTextColor(*(ERROR_TEXT if error else SUB_TEXT))
        self.repair_status.setText(text)
        self.repair_status.setVisible(bool(text))

    # ============================================================ 诊断与修复
    def run_diagnostics(self):
        dialog = DiagnoseDialog(self.window())
        dialog.exec()
        rows = dialog.results()
        bad = [r['name'] for r in rows if r.get('ok') is False]
        if bad:
            self._set_repair_status("发现问题：" + "、".join(bad) + "。可尝试刷新 DNS 缓存或续租 IP 地址。", True)
        elif rows:
            self._set_repair_status(f"诊断完成于 {time.strftime('%H:%M')}，未发现异常。")

    def _repair_failed(self, title, message):
        text = _strip_error(message)
        self._set_repair_status(f"{title}：{text}", True)
        notify(self, "error", title, text)

    def flush_dns(self):
        def done(_):
            self._set_repair_status(f"DNS 缓存已于 {time.strftime('%H:%M')} 刷新。")
            notify(self, "success", "DNS 缓存已刷新")

        self._busy(self.flush_btn, "刷新中…", lambda: network_tools.run_ipconfig("/flushdns"), done,
                   on_error=lambda m: self._repair_failed("刷新 DNS 缓存失败", m))

    def pick_dhcp_adapter(self):
        self._busy(self.dhcp_btn, "查找网卡…", network_tools.dhcp_adapters, self.confirm_renew,
                   on_error=lambda m: self._repair_failed("无法列出 DHCP 网卡", m))

    def confirm_renew(self, adapters):
        if not adapters:
            self._set_repair_status("未找到已连接且使用 DHCP 的 IPv4 网卡。", True)
            return
        dialog = MessageBoxBase(self.window())
        dialog.viewLayout.addWidget(SubtitleLabel("续租 IPv4 地址"))
        label = CaptionLabel("续租时所选网卡可能会短暂断开，正在进行的下载或通话可能中断。")
        label.setWordWrap(True)
        dialog.viewLayout.addWidget(label)
        picker = ComboBox()
        picker.addItems(adapters)
        dialog.viewLayout.addWidget(picker)
        dialog.widget.setMinimumWidth(380)
        dialog.yesButton.setText("续租")
        dialog.cancelButton.setText("取消")
        if dialog.exec():
            adapter = picker.currentText()
            self._set_repair_status(f"正在为 {adapter} 续租 IPv4 地址…")

            def done(_):
                self._set_repair_status(f"{adapter} 的 IPv4 地址已续租。")
                notify(self, "success", "续租完成", f"{adapter} 已重新获取 IPv4 地址")

            self._busy(self.dhcp_btn, "续租中…", lambda: network_tools.renew_dhcp(adapter), done,
                       on_error=lambda m: self._repair_failed("续租失败", m))

    # ============================================================ 测速
    def run_speed_test(self):
        self.speed_progress.show()
        self.speed_progress.setValue(0)
        self.speed_pill.hide()
        self.m_latency.set("—", "测量往返")
        self.m_down.set("—", "等待采样")
        self.m_up.set("—", "等待采样")
        self.speed_status.setTextColor(*SUB_TEXT)
        self.speed_status.setText("正在连接 Cloudflare…")
        w = self._busy(self.speed_btn, "测速中…", network_tools.speed_test, self._show_speed,
                       progress=self._on_speed_progress, on_error=self._speed_failed)
        w.finished.connect(self._speed_finished)

    def _on_speed_progress(self, message: str):
        if not message.startswith(network_tools.RATE_PREFIX):
            self.speed_status.setText(message)
            return
        parts = message.split("\t")
        if len(parts) < 4:
            return
        phase, raw_mbps, raw_pct = parts[1], parts[2], parts[3]
        try:
            mbps = float(raw_mbps or 0)
            pct = float(raw_pct) if raw_pct else None
        except ValueError:
            return
        if phase == "down":
            self.m_down.set(f"{mbps:.1f}" if mbps < 100 else f"{mbps:.0f}",
                            f"约 {fmt_rate(mbps * 125000)}")
            if pct is not None:
                self.speed_progress.setValue(100 + int(min(1.0, pct / 100) * 550))
        elif phase == "up":
            self.m_up.set(f"{mbps:.1f}" if mbps < 100 else f"{mbps:.0f}",
                          f"约 {fmt_rate(mbps * 125000)}")
            if pct is not None:
                self.speed_progress.setValue(700 + int(min(1.0, pct / 100) * 280))
        elif phase == "done":
            self.speed_progress.setValue(1000)

    def _speed_finished(self):
        self.speed_progress.setValue(1000)
        QTimer.singleShot(400, self.speed_progress.hide)

    def _speed_failed(self, message):
        text = _strip_error(message)
        self.speed_status.setTextColor(*ERROR_TEXT)
        self.speed_status.setText("测速失败：" + text)
        notify(self, "error", "测速失败", text)

    def _show_speed(self, result):
        latency, down, up = result
        self.m_latency.set(f"{latency:.0f}", "低延迟，适合游戏与通话" if latency < 60
                           else "延迟一般" if latency < 150 else "延迟较高")
        self.m_down.set(f"{down:.1f}" if down < 100 else f"{down:.0f}", f"约 {fmt_rate(down * 125000)}")
        self.m_up.set(f"{up:.1f}" if up < 100 else f"{up:.0f}", f"约 {fmt_rate(up * 125000)}")
        for threshold, text, kind in ((300, "极快", "green"), (100, "很快", "green"), (30, "良好", "blue"),
                                      (10, "一般", "amber"), (0, "较慢", "red")):
            if down >= threshold:
                self.speed_pill.set_state(text, kind)
                break
        self.speed_pill.show()
        self.speed_status.setTextColor(*SUB_TEXT)
        self.speed_status.setText(f"测速完成于 {time.strftime('%H:%M')} · 服务器 Cloudflare · 结果受当前其他流量影响")

    # ============================================================ DNS
    def run_dns_test(self):
        self.dns_status.setTextColor(*SUB_TEXT)
        self.dns_status.setText("正在比较公共 DNS，最多需要约 6 秒…")
        self._busy(self.dns_btn, "测试中…", network_tools.rank_dns, self.show_dns_results,
                   progress=self.dns_status.setText, on_error=self._dns_failed)

    def _dns_failed(self, message):
        text = _strip_error(message)
        self.dns_status.setTextColor(*ERROR_TEXT)
        self.dns_status.setText("DNS 测试失败：" + text)
        notify(self, "error", "DNS 测试失败", text)

    def _paint_latency(self, p: QPainter, rect: QRectF, value):
        latency, rank = value
        font = num_font(13, QFont.Weight.DemiBold)
        text = f"{latency:.1f} ms" if latency is not None else "未响应"
        tw = 78
        bar = QRectF(rect.left() + 8, rect.center().y() - 3, max(10.0, rect.width() - tw - 24), 6)
        p.setPen(Qt.NoPen)
        p.setBrush(resolve_color("TRACK"))
        p.drawRoundedRect(bar, 3, 3)
        if latency is not None:
            frac = max(.04, min(1.0, latency / self._dns_max))
            p.setBrush(resolve_color("GREEN" if rank == 0 else "CHART_CPU"))
            p.drawRoundedRect(QRectF(bar.left(), bar.top(), bar.width() * frac, bar.height()), 3, 3)
        p.setFont(font)
        p.setPen(resolve_color("TEXT" if latency is not None else "RED"))
        p.drawText(QRectF(bar.right() + 8, rect.top(), tw, rect.height()), Qt.AlignRight | Qt.AlignVCenter, text)

    def show_dns_results(self, rows):
        self.dns_results = rows
        total = len(network_tools.DNS_DOMAINS)
        known = [r[4] for r in rows if r[4] is not None]
        self._dns_max = max(known) if known else 1.0
        t = self.dns_table
        t.setRowCount(len(rows))
        mono = num_font(13)
        for i, (name, primary, secondary, count, latency) in enumerate(rows):
            set_cell(t, i, 0, name)
            set_cell(t, i, 1, primary, font=mono)
            set_cell(t, i, 2, secondary, font=mono)
            set_cell(t, i, 3, f"{count}/{total}", align=Qt.AlignRight | Qt.AlignVCenter, font=mono)
            set_cell(t, i, 4, "", paint=(latency, i),
                     tip=f"中位延迟 {latency:.1f} ms" if latency is not None else "全部查询均超时")
        header = t.horizontalHeader().height() or 38
        t.setFixedHeight(header + t.verticalHeader().defaultSectionSize() * len(rows) + 6)
        t.setVisible(bool(rows))
        t.viewport().update()
        self.copy_dns_btn.setEnabled(bool(rows))
        self.dns_status.setTextColor(*SUB_TEXT)
        if rows and rows[0][3]:
            t.selectRow(0)
            name, primary, secondary, _count, latency = rows[0]
            self.dns_best.setText(f"推荐：{name}（{primary} / {secondary}），中位延迟 {latency:.1f} ms")
            self.dns_best.show()
            self.dns_status.setText(f"测试完成于 {time.strftime('%H:%M')} · 选中一行后可复制地址，"
                                    "在 Windows 网络设置中手动修改 DNS")
        else:
            self.dns_best.hide()
            self.dns_status.setTextColor(*ERROR_TEXT)
            self.dns_status.setText("所有候选 DNS 均未响应，网络可能屏蔽了外部 DNS 查询")

    def copy_dns(self):
        index = self.dns_table.currentRow()
        if 0 <= index < len(self.dns_results):
            name, primary, secondary, _, _ = self.dns_results[index]
            QApplication.clipboard().setText(f"{primary}\n{secondary}")
            notify(self, "success", "已复制", f"{name}：{primary} / {secondary}")
