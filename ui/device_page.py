"""设备页：已连接的蓝牙设备（类别图标、连接方式、电量）与详情。

- 首次枚举可能需要 30 秒左右：显示骨架占位，完成后渲染设备卡片网格。
- 页面可见时每 30 秒自动刷新；刷新时原地更新卡片，不重建控件。
- 与低电量提醒共用会话缓存，页面回收后无需重复查询。
"""
from __future__ import annotations

import time
from functools import partial
from threading import Event

from PySide6.QtCore import Qt, QTimer, QUrl, QRectF, QPointF, QSize
from PySide6.QtGui import QDesktopServices, QPainter, QColor, QFont, QPen, QPainterPath
from PySide6.QtWidgets import QApplication, QHBoxLayout, QVBoxLayout, QWidget, QSizePolicy
from qfluentwidgets import (
    BodyLabel, CaptionLabel, CardWidget, FluentIcon as FIF, IndeterminateProgressRing,
    MessageBoxBase, PrimaryPushButton, PushButton, SimpleCardWidget, SubtitleLabel,
    isDarkTheme, qconfig, SwitchButton,
)

from core.windows_tools import bluetooth_radio_state
from core.config import get_settings
from ui.bluetooth_monitor import BluetoothMonitor, device_key, known_level
from ui.common import Card, KeyValueGrid, StatusPill, notify
from ui.feature_base import FeaturePage
from ui.storage_page import ResponsiveGrid
from ui.widgets import ElidedCaptionLabel, ElidedStrongLabel, num_font, resolve_color, ui_font

REFRESH_MS = 30000

CATEGORIES = {
    "headset": ("耳机", "CHART_MEM"),
    "speaker": ("音箱", "CHART_DISK"),
    "keyboard": ("键盘", "CHART_CPU"),
    "mouse": ("鼠标", "CHART_GPU"),
    "gamepad": ("游戏手柄", "CHART_NET_UP"),
    "phone": ("手机", "CHART_NET_DOWN"),
    "other": ("蓝牙设备", "PRIMARY"),
}


def is_le(row: dict) -> bool:
    if "le" in row:
        return bool(row["le"])
    return "LE" in (row.get("transport") or "")


def transport_text(row: dict) -> str:
    t = row.get("transport") or ""
    if "+" in t:
        return "经典 + LE"
    return "低功耗 LE" if is_le(row) else "经典蓝牙"


def battery_spec(level) -> str:
    if level is None:
        return "TEXT_FAINT"
    if level >= 50:
        return "GREEN"
    if level >= 20:
        return "AMBER"
    return "RED"


# ---------------------------------------------------------------- 自绘部件
class DeviceGlyph(QWidget):
    """类别图标：圆角浅色底 + 线性图标，按类别着色，随主题换色。"""

    def __init__(self, category: str = "other", size: int = 44, parent=None):
        super().__init__(parent)
        self._cat = category
        self.setFixedSize(size, size)
        qconfig.themeChanged.connect(self.update)

    def set_category(self, category: str) -> None:
        if category != self._cat:
            self._cat = category
            self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        s = float(self.width())
        spec = CATEGORIES.get(self._cat, CATEGORIES["other"])[1]
        c = resolve_color(spec)
        p.setPen(Qt.NoPen)
        p.setBrush(resolve_color(spec, 48 if isDarkTheme() else 30))
        p.drawRoundedRect(QRectF(0, 0, s, s), s * .24, s * .24)
        pen = QPen(c, max(1.6, s / 26))
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        u = s / 24.0  # 以 24×24 网格绘制
        p.scale(u, u)
        pen.setWidthF(pen.widthF() / u)
        p.setPen(pen)
        getattr(self, "_draw_" + self._cat, self._draw_other)(p, c)
        p.end()

    @staticmethod
    def _draw_headset(p, c):
        path = QPainterPath()
        path.moveTo(6.5, 14)
        path.cubicTo(6.5, 6.5, 17.5, 6.5, 17.5, 14)
        p.drawPath(path)
        p.drawRoundedRect(QRectF(5.2, 12.8, 3.2, 5.4), 1.3, 1.3)
        p.drawRoundedRect(QRectF(15.6, 12.8, 3.2, 5.4), 1.3, 1.3)

    @staticmethod
    def _draw_speaker(p, c):
        p.drawRoundedRect(QRectF(7.5, 5.5, 9, 13), 2, 2)
        p.drawEllipse(QPointF(12, 14), 2.4, 2.4)
        p.drawEllipse(QPointF(12, 8.6), .7, .7)

    @staticmethod
    def _draw_keyboard(p, c):
        p.drawRoundedRect(QRectF(5, 8, 14, 9), 1.8, 1.8)
        for y in (10.6, 12.8):
            for x in (7.6, 10.0, 12.4, 14.8):
                p.drawPoint(QPointF(x + .4, y))
            p.drawPoint(QPointF(17.0, y))
        p.drawLine(QPointF(9.5, 15), QPointF(14.5, 15))

    @staticmethod
    def _draw_mouse(p, c):
        p.drawRoundedRect(QRectF(8, 5.5, 8, 13), 4, 4)
        p.drawLine(QPointF(12, 5.8), QPointF(12, 9.8))

    @staticmethod
    def _draw_gamepad(p, c):
        path = QPainterPath()
        path.moveTo(8, 8.5)
        path.lineTo(16, 8.5)
        path.cubicTo(18.6, 8.5, 19.6, 11, 19.8, 14)
        path.cubicTo(20, 16.6, 18, 17.4, 16.6, 15.6)
        path.lineTo(15.4, 14.2)
        path.lineTo(8.6, 14.2)
        path.lineTo(7.4, 15.6)
        path.cubicTo(6, 17.4, 4, 16.6, 4.2, 14)
        path.cubicTo(4.4, 11, 5.4, 8.5, 8, 8.5)
        p.drawPath(path)
        p.drawLine(QPointF(7, 11.4), QPointF(10, 11.4))
        p.drawLine(QPointF(8.5, 9.9), QPointF(8.5, 12.9))
        p.drawPoint(QPointF(15, 10.8))
        p.drawPoint(QPointF(16.6, 12.2))

    @staticmethod
    def _draw_phone(p, c):
        p.drawRoundedRect(QRectF(8, 4.5, 8, 15), 2, 2)
        p.drawLine(QPointF(11, 17), QPointF(13, 17))

    @staticmethod
    def _draw_other(p, c):
        path = QPainterPath()
        path.moveTo(8, 9)
        path.lineTo(15.5, 15.2)
        path.lineTo(12, 18.5)
        path.lineTo(12, 5.5)
        path.lineTo(15.5, 8.8)
        path.lineTo(8, 15)
        p.drawPath(path)


class BatteryGauge(QWidget):
    """横向电池图标（按电量着色填充）+「72 %」；无数据时为虚线外框 +「电量未知」。"""

    def __init__(self, compact: bool = False, parent=None):
        super().__init__(parent)
        self._level = None
        self._compact = compact
        self.setFixedHeight(26)
        self.setMinimumWidth(110)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        qconfig.themeChanged.connect(self.update)

    def sizeHint(self) -> QSize:
        return QSize(120, 26)

    def set_level(self, level) -> None:
        level = None if level is None else max(0, min(100, int(level)))
        if level != self._level:
            self._level = level
            self.setToolTip("" if level is not None else "该设备或驱动没有向 Windows 报告电量")
            self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        h = self.height()
        bw, bh = 28.0, 14.0
        y = (h - bh) / 2
        body = QRectF(1, y, bw, bh)
        level = self._level
        spec = battery_spec(level)
        color = resolve_color(spec)
        outline = resolve_color("TEXT_FAINT" if level is None else "TEXT_SUB")
        pen = QPen(outline, 1.3)
        if level is None:
            pen.setStyle(Qt.DashLine)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(body, 3.5, 3.5)
        p.setPen(Qt.NoPen)
        p.setBrush(outline)
        p.drawRoundedRect(QRectF(body.right() + 1.5, h / 2 - 3, 2.2, 6), 1, 1)
        if level is not None:
            inner = body.adjusted(2.4, 2.4, -2.4, -2.4)
            fw = max(2.0, inner.width() * level / 100)
            p.setBrush(color)
            p.drawRoundedRect(QRectF(inner.left(), inner.top(), fw, inner.height()), 1.6, 1.6)
        x = body.right() + 10
        if level is None:
            p.setFont(ui_font(12.5))
            p.setPen(resolve_color("TEXT_FAINT"))
            p.drawText(QRectF(x, 0, self.width() - x, h), Qt.AlignLeft | Qt.AlignVCenter, "电量未知")
        else:
            vf = num_font(18, QFont.Weight.DemiBold)
            uf = num_font(11.5)
            txt = str(level)
            from PySide6.QtGui import QFontMetricsF
            fmv = QFontMetricsF(vf)
            p.setFont(vf)
            p.setPen(resolve_color("TEXT") if level >= 20 else color)
            base = h / 2 + fmv.capHeight() / 2
            p.drawText(QPointF(x, base), txt)
            p.setFont(uf)
            p.setPen(resolve_color("TEXT_SUB"))
            p.drawText(QPointF(x + fmv.horizontalAdvance(txt) + 2, base), "%")
        p.end()


class SkeletonCard(SimpleCardWidget):
    """加载占位：与设备卡同尺寸的灰色块，透明度随页面的脉冲相位变化。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.phase = 0.0
        self.setFixedHeight(136)

    def paintEvent(self, e) -> None:
        super().paintEvent(e)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        c = resolve_color("TRACK")
        c.setAlphaF(0.55 + 0.45 * self.phase)
        p.setBrush(c)
        w = self.width()
        p.drawRoundedRect(QRectF(18, 18, 44, 44), 10, 10)
        p.drawRoundedRect(QRectF(76, 24, min(160, w - 110), 12), 6, 6)
        p.drawRoundedRect(QRectF(76, 44, min(96, w - 110), 10), 5, 5)
        p.drawRoundedRect(QRectF(18, 92, 90, 18), 6, 6)
        p.drawRoundedRect(QRectF(w - 128, 94, 52, 18), 9, 9)
        p.drawRoundedRect(QRectF(w - 70, 94, 52, 18), 9, 9)
        p.end()


class _Chevron(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(16, 16)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        pen = QPen(resolve_color("TEXT_FAINT"), 1.5)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.drawPolyline([QPointF(6, 4), QPointF(10, 8), QPointF(6, 12)])
        p.end()


def connection_badge(row):
    state = row.get("connected", True)
    if state is None:
        return "连接未确认", "gray"
    return ("已连接", "green") if state else ("未连接", "gray")


class DeviceCard(CardWidget):
    """单台设备卡：类别图标、名称、类别/方式、电量、连接状态。点击查看详情。"""

    def __init__(self, row: dict, parent=None):
        super().__init__(parent)
        self.row = row
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setFixedHeight(136)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 18, 16, 16)
        lay.setSpacing(0)
        top = QHBoxLayout()
        top.setSpacing(14)
        self.glyph = DeviceGlyph("other", 44)
        top.addWidget(self.glyph, 0, Qt.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(2)
        self.name = ElidedStrongLabel("")
        self.name.setTextFormat(Qt.PlainText)
        f = self.name.font()
        f.setPixelSize(15)
        self.name.setFont(f)
        col.addWidget(self.name)
        self.kind = ElidedCaptionLabel("")
        self.kind.setTextFormat(Qt.PlainText)
        self.kind.setTextColor(QColor("#5B6779"), QColor("#AAB4C3"))
        col.addWidget(self.kind)
        col.addStretch(1)
        top.addLayout(col, 1)
        top.addWidget(_Chevron(), 0, Qt.AlignTop)
        lay.addLayout(top)
        lay.addStretch(1)
        bottom = QHBoxLayout()
        bottom.setSpacing(6)
        self.battery = BatteryGauge()
        bottom.addWidget(self.battery, 0, Qt.AlignVCenter)
        bottom.addStretch(1)
        self.transport = StatusPill("", "gray")
        self.state = StatusPill("已连接", "green")
        bottom.addWidget(self.transport, 0, Qt.AlignVCenter)
        bottom.addWidget(self.state, 0, Qt.AlignVCenter)
        lay.addLayout(bottom)
        self.set_row(row)

    def set_row(self, row: dict) -> None:
        self.row = row
        name = row.get("name") or "未命名设备"
        self.name.setText(name)
        cat = row.get("category") or "other"
        self.glyph.set_category(cat)
        label = CATEGORIES.get(cat, CATEGORIES["other"])[0]
        extra = row.get("manufacturer") or row.get("model") or ""
        self.kind.setText(f"{label} · {extra}" if extra else label)
        self.battery.set_level(row.get("battery"))
        self.transport.set_state(transport_text(row), "blue" if is_le(row) else "gray")
        self.state.set_state(*connection_badge(row))
        battery = row.get("battery")
        level = f"电量 {battery}%" if battery is not None else "电量未知"
        self.setAccessibleName(f"{name}，{connection_badge(row)[0]}，{level}，查看详情")
        self.setToolTip(f"{name}\n点击查看详情")

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            event.accept()
            if not event.isAutoRepeat():
                self.clicked.emit()
            return
        super().keyPressEvent(event)


class StatePanel(Card):
    """空状态 / 错误状态：大图标 + 标题 + 说明 + 操作按钮。"""

    def __init__(self, parent=None):
        super().__init__(padding=28, spacing=10, parent=parent)
        self.glyph = DeviceGlyph("other", 64)
        self.body.addWidget(self.glyph, 0, Qt.AlignHCenter)
        self.body.addSpacing(4)
        self.title = SubtitleLabel("")
        self.title.setAlignment(Qt.AlignCenter)
        self.body.addWidget(self.title)
        self.text = BodyLabel("")
        self.text.setWordWrap(True)
        self.text.setAlignment(Qt.AlignCenter)
        self.text.setTextColor(QColor("#5B6779"), QColor("#AAB4C3"))
        self.body.addWidget(self.text)
        self.body.addSpacing(6)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addStretch(1)
        self.primary = PrimaryPushButton("")
        self.secondary = PushButton("")
        row.addWidget(self.primary)
        row.addWidget(self.secondary)
        row.addStretch(1)
        self.body.addLayout(row)
        self._actions = (None, None)
        self.primary.clicked.connect(lambda: self._actions[0] and self._actions[0]())
        self.secondary.clicked.connect(lambda: self._actions[1] and self._actions[1]())

    def set_state(self, title: str, text: str, primary: tuple, secondary: tuple) -> None:
        self.title.setText(title)
        self.text.setText(text)
        (pt, pf), (st, sf) = primary, secondary
        self.primary.setText(pt)
        self.secondary.setText(st)
        self._actions = (pf, sf)


# ---------------------------------------------------------------- 页面
def open_bt_settings() -> None:
    QDesktopServices.openUrl(QUrl("ms-settings:bluetooth"))


class DevicePage(FeaturePage):
    def __init__(self, parent=None):
        super().__init__("devices", "设备",
                         "当前已连接的蓝牙设备；电量取决于设备和 Windows 驱动是否提供", parent)
        self.status.hide()
        self.rows: list[dict] = []
        self._cards: dict[str, DeviceCard] = {}
        self._loading = False
        self._radio = None
        self._stop_query = Event()
        self.monitor = getattr(self.window(), "bluetooth", None) or BluetoothMonitor(self)
        self.monitor.started.connect(self._started)
        self.monitor.updated.connect(self._loaded)
        self.monitor.failed.connect(self._failed)
        self.alert_switch = SwitchButton()
        self.alert_switch.checkedChanged.connect(self._toggle_alerts)
        self.actions.insertWidget(0, self.alert_switch)
        self.sync_alerts()

        self._build_header()
        self.skeleton = ResponsiveGrid(300, 4, 12)
        self._skeletons = [SkeletonCard() for _ in range(3)]
        self.skeleton.set_widgets(self._skeletons)
        self.vbox.addWidget(self.skeleton)
        self.grid = ResponsiveGrid(300, 4, 12)
        self.devices = self.grid.grid  # 兼容：devices.itemAt(i).widget() 为设备卡
        self.vbox.addWidget(self.grid)
        self.panel = StatePanel()
        self.vbox.addWidget(self.panel)

        self.timer = QTimer(self)
        self.timer.setInterval(REFRESH_MS)
        self.timer.timeout.connect(self.refresh)
        self._pulse = QTimer(self)
        self._pulse.setInterval(60)
        self._pulse.timeout.connect(self._tick_pulse)
        self._pulse_t = 0.0

        if self.monitor.rows is not None:
            self._apply(self.monitor.rows, self.monitor.seen_at)
        else:
            self._show("loading")
        if self.monitor.busy:
            self._started()

    def _toggle_alerts(self, enabled):
        settings = get_settings()
        settings.bluetooth_alerts = enabled
        settings.save()
        self.monitor.configure(enabled, settings.bluetooth_threshold)
        page = getattr(self.window(), "page", lambda _: None)("settings")
        if page is not None:
            page.load_values()

    def sync_alerts(self):
        cfg = get_settings()
        self.alert_switch.blockSignals(True)
        self.alert_switch.setOnText(f"低电量提醒 ≤ {cfg.bluetooth_threshold}%")
        self.alert_switch.setOffText("低电量提醒")
        self.alert_switch.setChecked(cfg.bluetooth_alerts)
        self.alert_switch.setToolTip("开启后每 5 分钟检查一次，阈值可在设置中调整")
        self.alert_switch.blockSignals(False)

    def _build_header(self) -> None:
        head = Card(padding=18, spacing=0)
        row = QHBoxLayout()
        row.setSpacing(14)
        self.head_glyph = DeviceGlyph("other", 48)
        row.addWidget(self.head_glyph, 0, Qt.AlignVCenter)
        col = QVBoxLayout()
        col.setSpacing(2)
        self.summary = SubtitleLabel("正在查询蓝牙设备…")
        col.addWidget(self.summary)
        self.sub = CaptionLabel("首次查询可能需要 30 秒左右")
        self.sub.setWordWrap(True)
        self.summary.setWordWrap(True)
        self.sub.setTextColor(QColor("#5B6779"), QColor("#AAB4C3"))
        col.addWidget(self.sub)
        row.addLayout(col, 1)
        self.low_pill = StatusPill("", "amber")
        self.low_pill.hide()
        row.addWidget(self.low_pill, 0, Qt.AlignVCenter)
        row.addSpacing(6)
        self.ring = IndeterminateProgressRing(start=False)
        self.ring.setFixedSize(18, 18)
        self.ring.setStrokeWidth(2)
        self.ring.hide()
        row.addWidget(self.ring, 0, Qt.AlignVCenter)
        self.refresh_btn = PushButton(FIF.SYNC, "刷新")
        self.refresh_btn.clicked.connect(self.refresh)
        row.addWidget(self.refresh_btn, 0, Qt.AlignVCenter)
        self.settings_btn = PushButton(FIF.SETTING, "蓝牙设置")
        self.settings_btn.clicked.connect(open_bt_settings)
        row.addWidget(self.settings_btn, 0, Qt.AlignVCenter)
        head.body.addLayout(row)
        self.vbox.addWidget(head)

    # ------------------------------------------------------------ 状态
    def _show(self, mode: str) -> None:
        self.skeleton.setVisible(mode == "loading")
        self.grid.setVisible(mode == "list")
        self.panel.setVisible(mode in ("empty", "error"))
        self._mode = mode
        self._update_pulse()

    def _update_pulse(self) -> None:
        if self.skeleton.isVisible() and self.isVisible():
            self._pulse.start()
        else:
            self._pulse.stop()

    def _tick_pulse(self) -> None:
        import math
        self._pulse_t += 0.06
        phase = (math.sin(self._pulse_t * 4.2) + 1) / 2
        for s in self._skeletons:
            s.phase = phase
            s.update()

    def _set_busy(self, busy: bool) -> None:
        self._loading = busy
        self.refresh_btn.setEnabled(not busy)
        self.refresh_btn.setText("正在刷新…" if busy else "刷新")
        self.ring.setVisible(busy)
        if busy and self.isVisible():
            self.ring.start()
        else:
            self.ring.stop()

    # ------------------------------------------------------------ 刷新
    def refresh(self) -> None:
        if self._loading or self._stop_query.is_set():
            return
        self.monitor.refresh()

    def _started(self):
        self._set_busy(True)
        if self.rows:
            self.sub.setText("正在刷新…")

    def _loaded(self, rows) -> None:
        if self._stop_query.is_set():
            return
        self._set_busy(False)
        self._apply(rows, self.monitor.seen_at)
        if not rows and self.isVisible():
            self.run(partial(bluetooth_radio_state, cancel=self._stop_query),
                     self._radio_loaded, on_error=lambda _m: None)

    def _failed(self, msg: str) -> None:
        if self._stop_query.is_set():
            return
        self._set_busy(False)
        if self.rows:
            self.sub.setText(f"刷新失败，显示的是 {self.monitor.seen_at} 的结果")
            if self.isVisible():
                notify(self, "warning", "刷新蓝牙设备失败", msg)
            return
        self.summary.setText("无法读取蓝牙设备")
        self.sub.setText("Windows 设备查询失败")
        self.panel.glyph.set_category("other")
        self.panel.set_state("查询蓝牙设备失败", msg or "未知错误",
                             ("重试", self.refresh), ("蓝牙设置", open_bt_settings))
        self._show("error")

    def _radio_loaded(self, state: str) -> None:
        self._radio = state
        if self.rows:
            return
        self._render_empty()

    def _render_empty(self) -> None:
        state = self._radio
        if state in ("off", "disabled"):
            title, text = "蓝牙已关闭", "在 Windows 设置中打开蓝牙后，已配对的设备连接时会显示在这里。"
            self.summary.setText("蓝牙已关闭")
        elif state == "none":
            title, text = "未找到蓝牙适配器", "这台电脑没有可用的蓝牙适配器，或其驱动已被禁用。"
            self.summary.setText("没有蓝牙适配器")
        else:
            title = "没有已连接的蓝牙设备"
            text = "请先在 Windows 设置中配对并连接耳机、键盘、鼠标等设备；连接后会自动显示在这里。"
            self.summary.setText("已连接 0 台设备")
        self.panel.set_state(title, text, ("打开蓝牙设置", open_bt_settings), ("重新检测", self.refresh))

    def _apply(self, rows: list[dict], seen_at: str) -> None:
        self.rows = [{**row, "seen_at": seen_at} for row in rows]
        self.sub.setText(f"上次刷新 {seen_at} · 页面打开时每 30 秒自动刷新")
        if not self.rows:
            self.grid.set_widgets([])
            for stale in self._cards.values():
                stale.hide()
                stale.deleteLater()
            self._cards.clear()
            self.low_pill.hide()
            self.panel.glyph.set_category("other")
            self._render_empty()
            self._show("empty")
            return
        n = len(self.rows)
        pending = sum(row.get("connected", True) is None for row in self.rows)
        self.summary.setText(f"检测到 {n} 台设备 · {pending} 台连接未确认" if pending else f"已连接 {n} 台设备")
        low = [r for r in self.rows if (level := known_level(r)) is not None
               and level <= self.monitor.threshold]
        self.low_pill.set_state(f"{len(low)} 台电量低", "amber")
        self.low_pill.setVisible(bool(low))

        cards, fresh = [], {}
        for row in self.rows:
            key = device_key(row)
            card = self._cards.pop(key, None)
            if card is None:
                card = DeviceCard(row)
                card.clicked.connect(lambda c=card: self.show_details(c.row))
            else:
                card.set_row(row)
            fresh[key] = card
            cards.append(card)
        for stale in self._cards.values():
            stale.hide()
            stale.deleteLater()
        self._cards = fresh
        old = self.grid.widgets()
        if old != cards:
            self.grid.set_widgets(cards)
        self._show("list")

    # ------------------------------------------------------------ 生命周期
    def showEvent(self, e) -> None:
        super().showEvent(e)
        self.sync_alerts()
        stale = self.monitor.rows is None or time.monotonic() - self.monitor.timestamp > REFRESH_MS / 1000 - 1
        if stale:
            self.refresh()
        elif self.monitor.rows:
            self._apply(self.monitor.rows, self.monitor.seen_at)
        self.timer.start()
        self._update_pulse()
        if self._loading:
            self.ring.start()

    def hideEvent(self, e) -> None:
        self.timer.stop()
        self._pulse.stop()
        self.ring.stop()
        super().hideEvent(e)

    def shutdown(self) -> None:
        self._stop_query.set()
        if self.monitor.parent() is self:
            self.monitor.shutdown()
        self.timer.stop()
        self._pulse.stop()

    # ------------------------------------------------------------ 详情
    @staticmethod
    def battery_text(value):
        return f"{value}%" if value is not None else "电量未知"

    def show_details(self, row):
        dialog = MessageBoxBase(self.window())
        head = QHBoxLayout()
        head.setSpacing(14)
        head.addWidget(DeviceGlyph(row.get("category") or "other", 52), 0, Qt.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(2)
        title = SubtitleLabel(row.get("name") or "未命名设备")
        title.setTextFormat(Qt.PlainText)
        title.setWordWrap(True)
        col.addWidget(title)
        cat = CATEGORIES.get(row.get("category") or "other", CATEGORIES["other"])[0]
        cap = CaptionLabel(f"{cat} · {transport_text(row)}")
        cap.setTextColor(QColor("#5B6779"), QColor("#AAB4C3"))
        col.addWidget(cap)
        gauge = BatteryGauge()
        gauge.set_level(row.get("battery"))
        col.addSpacing(4)
        col.addWidget(gauge)
        head.addLayout(col, 1)
        dialog.viewLayout.addLayout(head)
        dialog.viewLayout.addSpacing(6)
        fields = {
            "连接状态": connection_badge(row)[0],
            "连接方式": transport_text(row),
            "设备类别": cat,
            "蓝牙地址": row.get("address") or "—",
            "电量": self.battery_text(row.get("battery")),
        }
        for key, label in (("manufacturer", "制造商"), ("model", "型号")):
            if row.get(key):
                fields[label] = row[key]
        if "paired" in row:
            fields["已配对"] = "是" if row.get("paired") else "否"
        fields["最近读取"] = row.get("seen_at") or "—"
        details = KeyValueGrid(list(fields))
        for key, value in fields.items():
            details.set(key, str(value))
        dialog.viewLayout.addWidget(details)
        dialog.widget.setMinimumWidth(420)
        dialog.cancelButton.setText("关闭")
        dialog.yesButton.setText("复制蓝牙地址")
        dialog.yesButton.setEnabled(bool(row.get("address")))
        if dialog.exec() and row.get("address"):
            QApplication.clipboard().setText(row["address"])
            notify(self, "success", "已复制蓝牙地址", row["address"], 1800)
