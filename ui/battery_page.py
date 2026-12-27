"""电池管理。页面显示时更新电源状态，隐藏后停止定时采集。"""
import time
from collections import deque
from datetime import datetime
from functools import partial
from threading import Event

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QFont, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QApplication, QGridLayout, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel, CaptionLabel, FluentIcon as FIF, IconWidget, PrimaryPushButton, PushButton,
    SimpleCardWidget, SubtitleLabel, TransparentToolButton, qconfig,
)

from core.battery import BatteryInfo, read_battery
from ui.common import Card, KeyValueGrid, StatusPill, hline, notify
from ui.feature_base import FeaturePage
from ui.hardware_page import Pulse, SkeletonCard
from ui.storage_page import ResponsiveGrid
from ui.widgets import MiniBar, RadialGauge, ValueLabel, num_font, resolve_color, ui_font

_MUTED = (QColor("#5B6779"), QColor("#AAB4C3"))
_FAINT = (QColor("#8F9BAD"), QColor("#7D8797"))
_HERO_H = 292


def _duration(seconds):
    if seconds is None:
        return "—"
    if seconds < 60:
        return "不到 1 分钟"
    hours, minutes = divmod(seconds // 60, 60)
    return f"{hours} 小时 {minutes} 分" if hours else f"{minutes} 分钟"


def _level_spec(percent):
    if percent is None:
        return "TEXT_FAINT"
    if percent < 10:
        return "RED"
    if percent < 20:
        return "AMBER"
    return "GREEN"


def _bolt(cx, cy, s) -> QPainterPath:
    path = QPainterPath()
    for i, (x, y) in enumerate(((.12, -.5), (-.32, .06), (-.02, .06), (-.12, .5), (.32, -.06), (.02, -.06))):
        (path.moveTo if i == 0 else path.lineTo)(QPointF(cx + x * s, cy + y * s))
    path.closeSubpath()
    return path


# ---------------------------------------------------------------- 自绘部件
class BatteryGlyph(QWidget):
    """横向大电池：按电量着色填充；充电时叠加闪电，接通电源未充电时为闪电轮廓。

    ``missing=True`` 时绘制虚线外框 + 斜线，用于无电池的空状态。
    """

    def __init__(self, width=96, height=48, missing=False, parent=None):
        super().__init__(parent)
        self._level, self._mode, self._missing = None, "", missing
        self.setFixedSize(width, height)
        qconfig.themeChanged.connect(self.update)

    def set_state(self, level, mode: str) -> None:
        if (level, mode) != (self._level, self._mode):
            self._level, self._mode = level, mode
            self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = float(self.width()), float(self.height())
        stroke = max(2.0, h / 20)
        body = QRectF(stroke, stroke, w - 2 * stroke - h * .12, h - 2 * stroke)
        outline = resolve_color("TEXT_FAINT" if self._missing else "TEXT_SUB")
        pen = QPen(outline, stroke)
        if self._missing:
            pen.setStyle(Qt.DashLine)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(body, h * .16, h * .16)
        p.setPen(Qt.NoPen)
        p.setBrush(outline)
        p.drawRoundedRect(QRectF(body.right() + stroke * 1.2, h * .34, h * .1, h * .32), 2, 2)
        if self._missing:
            p.setPen(QPen(outline, stroke, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(body.left() + h * .2, body.bottom() - h * .1),
                       QPointF(body.right() - h * .2, body.top() + h * .1))
            p.end()
            return
        inner = body.adjusted(stroke * 1.8, stroke * 1.8, -stroke * 1.8, -stroke * 1.8)
        p.setBrush(resolve_color("TRACK"))
        p.drawRoundedRect(inner, h * .09, h * .09)
        if self._level is not None:
            fw = max(inner.height() * .3, inner.width() * self._level / 100) if self._level > 0 else 0
            if fw:
                p.setBrush(resolve_color(_level_spec(self._level)))
                p.drawRoundedRect(QRectF(inner.left(), inner.top(), fw, inner.height()), h * .09, h * .09)
        if self._mode in ("charging", "plugged"):
            bolt = _bolt(body.center().x(), body.center().y(), body.height() * .78)
            p.setPen(QPen(resolve_color("CARD"), stroke * 1.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.setBrush(resolve_color("TEXT") if self._mode == "charging" else resolve_color("CARD"))
            p.drawPath(bolt)
            if self._mode == "plugged":
                p.setPen(QPen(resolve_color("TEXT"), stroke * .8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                p.setBrush(Qt.NoBrush)
                p.drawPath(bolt)
        p.end()


class ChargeTrend(QWidget):
    """页面打开期间的电量曲线（有界队列，只在页面可见时采样）。"""

    def __init__(self, capacity=360, parent=None):
        super().__init__(parent)
        self.points = deque(maxlen=capacity)
        self._spec = "GREEN"
        self._hover = None
        self.setMouseTracking(True)
        self.setFixedHeight(46)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        qconfig.themeChanged.connect(self.update)

    def push(self, percent, spec) -> None:
        if percent is None:
            return
        self.points.append((time.monotonic(), float(percent)))
        self._spec = spec
        self.update()

    def clear(self) -> None:
        self.points.clear()
        self._hover = None
        self.update()

    def mouseMoveEvent(self, event):
        if len(self.points) >= 2:
            t0, t1 = self.points[0][0], self.points[-1][0]
            x = max(0, min(1, (event.position().x() - 1) / max(1, self.width() - 2)))
            target = t0 + x * (t1 - t0)
            nearest = min(self.points, key=lambda pair: abs(pair[0] - target))
            if nearest != self._hover:
                self._hover = nearest
                self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self._hover = None
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = float(self.width()), float(self.height())
        area = QRectF(1, 4, w - 2, h - 8)
        if len(self.points) < 2:
            p.setFont(ui_font(11.5))
            label = "页面打开期间记录电量变化"
            tw = p.fontMetrics().horizontalAdvance(label) + 20
            box = QRectF(area.center().x() - tw / 2, area.center().y() - 10, tw, 20)
            p.setPen(QPen(resolve_color("BORDER_STRONG"), 1.2, Qt.DashLine))
            y = area.center().y()
            p.drawLine(QPointF(area.left(), y), QPointF(max(area.left(), box.left()), y))
            p.drawLine(QPointF(min(area.right(), box.right()), y), QPointF(area.right(), y))
            p.setPen(resolve_color("TEXT_FAINT"))
            p.drawText(box, Qt.AlignCenter, label)
            p.end()
            return
        t0, t1 = self.points[0][0], self.points[-1][0]
        values = [v for _t, v in self.points]
        lo, hi = min(values), max(values)
        if hi - lo < 4:
            mid = (hi + lo) / 2
            lo, hi = mid - 2, mid + 2
        span_t = max(1e-6, t1 - t0)
        pts = [QPointF(area.left() + (t - t0) / span_t * area.width(),
                       area.bottom() - (v - lo) / (hi - lo) * area.height()) for t, v in self.points]
        line = QPainterPath(pts[0])
        for pt in pts[1:]:
            line.lineTo(pt)
        fill = QPainterPath(line)
        fill.lineTo(QPointF(pts[-1].x(), area.bottom()))
        fill.lineTo(QPointF(pts[0].x(), area.bottom()))
        fill.closeSubpath()
        color = resolve_color(self._spec)
        grad = QLinearGradient(0, area.top(), 0, area.bottom())
        top = QColor(color)
        top.setAlpha(70)
        bottom = QColor(color)
        bottom.setAlpha(0)
        grad.setColorAt(0, top)
        grad.setColorAt(1, bottom)
        p.setPen(Qt.NoPen)
        p.setBrush(grad)
        p.drawPath(fill)
        p.setPen(QPen(color, 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)
        p.drawPath(line)
        p.setPen(Qt.NoPen)
        p.setBrush(color)
        p.drawEllipse(pts[-1], 3, 3)
        if self._hover in self.points:
            pt = pts[self.points.index(self._hover)]
            p.drawEllipse(pt, 4, 4)
            p.setFont(num_font(12))
            elapsed = round(self._hover[0] - t0)
            label = f"{elapsed // 60:02d}:{elapsed % 60:02d}  {self._hover[1]:.1f}%"
            width = p.fontMetrics().horizontalAdvance(label) + 16
            x = pt.x() + 8 if pt.x() + width + 8 < w else pt.x() - width - 8
            box = QRectF(max(0, x), (h - 24) / 2, width, 24)
            p.setBrush(resolve_color("TEXT"))
            p.drawRoundedRect(box, 6, 6)
            p.setPen(resolve_color("CARD"))
            p.drawText(box, Qt.AlignCenter, label)
        p.end()


class StatTile(QWidget):
    def __init__(self, label: str, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        self.label = CaptionLabel(label)
        self.label.setTextColor(*_MUTED)
        lay.addWidget(self.label)
        self.value = ValueLabel("—", "", 18)
        lay.addWidget(self.value)

    def set(self, label: str, value: str, unit: str = "") -> None:
        self.label.setText(label)
        self.value.set_value(value, unit)


# ---------------------------------------------------------------- 页面
class BatteryPage(FeaturePage):
    def __init__(self, parent=None):
        super().__init__("battery", "电池管理", "查看电量、充放电功率与电池健康度", parent)
        self.cancel = Event()
        self.info = None
        self.timer = QTimer(self)
        self.timer.setInterval(10000)
        self.timer.timeout.connect(self._sample)
        self.copy_btn = PushButton(FIF.COPY, "复制电池信息")
        self.copy_btn.clicked.connect(self._copy)
        self.actions.addWidget(self.copy_btn)
        self.refresh_btn = PushButton(FIF.SYNC, "刷新")
        self.refresh_btn.clicked.connect(self.refresh)
        self.actions.addWidget(self.refresh_btn)

        self.grid = ResponsiveGrid(min_col_width=370, max_cols=2)
        self.grid.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.vbox.addWidget(self.grid)
        live = self._build_hero()
        health = self._build_health()
        self.grid.set_widgets([live, health])
        self.grid.hide()
        self.capacity = self._build_capacity()
        self.vbox.addWidget(self.capacity)
        self.capacity.hide()
        self.footnote = self._build_footnote()
        self.vbox.addWidget(self.footnote)
        self.footnote.hide()
        self.empty = self._build_empty()
        self.vbox.addWidget(self.empty)
        self.empty.hide()

        # 加载骨架：与电量卡、健康度卡、容量对比卡同形状
        hero_sk = SkeletonCard(_HERO_H, [(18, 18, 16, 16, 4), (42, 19, 64, 14, 6), (-78, 16, 60, 22, 11),
                                         (18, 64, 96, 48, 10), (134, 60, 110, 34, 8), (134, 102, 180, 14, 7),
                                         (18, 152, 60, 10, 5), (18, 168, 80, 18, 6),
                                         (150, 152, 60, 10, 5), (150, 168, 70, 18, 6),
                                         (282, 152, 60, 10, 5), (282, 168, 90, 18, 6),
                                         (18, 214, 90, 10, 5), (18, 232, -18, 40, 8)])
        health_sk = SkeletonCard(_HERO_H, [(18, 18, 16, 16, 4), (42, 19, 76, 14, 6),
                                           (18, 70, 132, 132, 66), (172, 92, 60, 10, 5), (-88, 92, 70, 12, 6),
                                           (172, 120, 60, 10, 5), (-88, 120, 70, 12, 6),
                                           (172, 148, 60, 10, 5), (-88, 148, 50, 12, 6),
                                           (172, 176, 60, 10, 5), (-88, 176, 40, 12, 6),
                                           (18, 238, 220, 10, 5)])
        cap_sk = SkeletonCard(164, [(18, 18, 16, 16, 4), (42, 19, 64, 14, 6)] + [
            b for y in (62, 96, 130) for b in ((18, y, 56, 12, 6), (90, y + 2, -170, 8, 4),
                                               (-150, y, 76, 12, 6), (-56, y, 38, 10, 5))])
        self.skeleton = ResponsiveGrid(min_col_width=370, max_cols=2)
        self.skeleton.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.skeleton.set_widgets([hero_sk, health_sk])
        self.cap_skeleton = cap_sk
        self.vbox.addWidget(self.skeleton)
        self.vbox.addWidget(cap_sk)
        self._pulse = Pulse(self, [hero_sk, health_sk, cap_sk])
        self._show("none")

    # ------------------------------------------------------------ 构建
    def _build_hero(self):
        card = Card("当前电量", icon=FIF.LEAF)
        card.setMinimumHeight(_HERO_H)
        self.hero = card
        self.badge = StatusPill("读取中", "gray")
        card.head_right.addWidget(self.badge)
        top = QHBoxLayout()
        top.setSpacing(20)
        self.glyph = BatteryGlyph(96, 48)
        top.addWidget(self.glyph, 0, Qt.AlignVCenter)
        col = QVBoxLayout()
        col.setSpacing(2)
        self.percent = ValueLabel("—", "%", 40)
        col.addWidget(self.percent)
        self.headline = BodyLabel("—")
        f = self.headline.font()
        f.setPixelSize(15)
        f.setWeight(QFont.Weight.DemiBold)
        self.headline.setFont(f)
        col.addWidget(self.headline)
        top.addLayout(col, 1)
        card.body.addLayout(top)
        card.body.addWidget(hline())
        stats = QHBoxLayout()
        stats.setSpacing(12)
        self.power = StatTile("充放电功率")
        self.source = StatTile("供电方式")
        self.remain = StatTile("预计续航")
        for tile in (self.power, self.source, self.remain):
            stats.addWidget(tile, 1)
        card.body.addLayout(stats)
        trend_head = QHBoxLayout()
        cap = CaptionLabel("电量变化 · 本次查看")
        cap.setTextColor(*_FAINT)
        trend_head.addWidget(cap)
        trend_head.addStretch(1)
        self.trend_delta = CaptionLabel("")
        self.trend_delta.setTextColor(*_MUTED)
        self.trend_delta.setFont(num_font(12))
        trend_head.addWidget(self.trend_delta)
        self.reset_trend = TransparentToolButton(FIF.SYNC)
        self.reset_trend.setFixedSize(28, 28)
        self.reset_trend.setAccessibleName("重新记录电量曲线")
        self.reset_trend.setToolTip("从当前电量重新记录，悬停曲线查看读数")
        self.reset_trend.clicked.connect(self._restart_trend)
        trend_head.addWidget(self.reset_trend)
        card.body.addLayout(trend_head)
        self.trend = ChargeTrend()
        card.body.addWidget(self.trend)
        card.body.addStretch(1)
        return card

    def _build_health(self):
        card = Card("电池健康度", icon=FIF.HEART)
        card.setMinimumHeight(_HERO_H)
        self.health_pill = StatusPill("—", "gray")
        card.head_right.addWidget(self.health_pill)
        card.body.addStretch(1)
        row = QHBoxLayout()
        row.setSpacing(28)
        row.addStretch(1)
        self.health = RadialGauge(color="PRIMARY", size=132)
        row.addWidget(self.health)
        self.details = KeyValueGrid(["设计容量", "充满容量", "容量损耗", "循环次数"])
        self.details.setMinimumWidth(170)
        self.details.setMaximumWidth(320)
        row.addWidget(self.details, 4, Qt.AlignVCenter)
        row.addStretch(1)
        card.body.addLayout(row)
        card.body.addStretch(1)
        note = CaptionLabel("健康度 = 充满容量 ÷ 设计容量")
        note.setTextColor(*_FAINT)
        card.body.addWidget(note)
        return card

    def _build_capacity(self):
        card = Card("容量对比", icon=FIF.PIE_SINGLE)
        chart = QGridLayout()
        chart.setHorizontalSpacing(16)
        chart.setVerticalSpacing(12)
        chart.setColumnStretch(1, 1)
        self.bars = []
        for i, (label, color) in enumerate((("设计容量", "CHART_MEM"),
                                           ("充满容量", "PRIMARY"), ("剩余容量", "GREEN"))):
            name = BodyLabel(label)
            name.setFixedWidth(64)
            chart.addWidget(name, i, 0, Qt.AlignVCenter)
            bar = MiniBar(color, height=8)
            chart.addWidget(bar, i, 1, Qt.AlignVCenter)
            value = ValueLabel("—", "Wh", 15, align=Qt.AlignRight | Qt.AlignVCenter)
            value.setFixedWidth(96)
            chart.addWidget(value, i, 2, Qt.AlignVCenter)
            share = CaptionLabel("")
            share.setFont(num_font(12))
            share.setTextColor(*_MUTED)
            share.setFixedWidth(46)
            share.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            chart.addWidget(share, i, 3, Qt.AlignVCenter)
            self.bars.append((bar, value, share))
        card.body.addLayout(chart)
        return card

    def _build_footnote(self):
        card = SimpleCardWidget()
        row = QHBoxLayout(card)
        row.setContentsMargins(18, 12, 14, 12)
        row.setSpacing(12)
        icon = IconWidget(FIF.INFO)
        icon.setFixedSize(16, 16)
        row.addWidget(icon, 0, Qt.AlignVCenter)
        self.note = CaptionLabel("续航优先采用系统估算，充满时间按当前功率推算，会随负载和充电速度变化；"
                                 "“—”表示当前不适用或驱动未上报。")
        self.note.setWordWrap(True)
        self.note.setTextColor(*_MUTED)
        row.addWidget(self.note, 1)
        settings = PushButton(FIF.SETTING, "电源设置")
        settings.clicked.connect(self._open_settings)
        row.addWidget(settings, 0, Qt.AlignVCenter)
        return card

    def _build_empty(self):
        card = Card(padding=32, spacing=10)
        self.empty_glyph = BatteryGlyph(84, 42, missing=True)
        card.body.addWidget(self.empty_glyph, 0, Qt.AlignHCenter)
        card.body.addSpacing(6)
        self.empty_title = SubtitleLabel("此设备没有电池")
        self.empty_title.setAlignment(Qt.AlignCenter)
        card.body.addWidget(self.empty_title)
        self.empty_text = BodyLabel("")
        self.empty_text.setWordWrap(True)
        self.empty_text.setAlignment(Qt.AlignCenter)
        self.empty_text.setTextColor(*_MUTED)
        self.empty_text.setMaximumWidth(480)
        text_row = QHBoxLayout()
        text_row.addStretch(1)
        text_row.addWidget(self.empty_text, 10)
        text_row.addStretch(1)
        card.body.addLayout(text_row)
        card.body.addSpacing(8)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addStretch(1)
        settings = PrimaryPushButton(FIF.SETTING, "电源设置")
        settings.clicked.connect(self._open_settings)
        again = PushButton(FIF.SYNC, "重新检测")
        again.clicked.connect(self.refresh)
        row.addWidget(settings)
        row.addWidget(again)
        row.addStretch(1)
        card.body.addLayout(row)
        return card

    # ------------------------------------------------------------ 状态
    def _show(self, mode: str) -> None:
        """mode: loading / data / empty / none（尚未读取）。"""
        if mode == "loading":
            hero_h = max(_HERO_H, self.hero.sizeHint().height())
            for card in self.skeleton.widgets():
                card.setFixedHeight(hero_h)
            self.cap_skeleton.setFixedHeight(self.capacity.sizeHint().height())
        self.skeleton.setVisible(mode == "loading")
        self.cap_skeleton.setVisible(mode == "loading")
        self.grid.setVisible(mode == "data")
        self.copy_btn.setVisible(mode == "data")
        self.footnote.setVisible(mode == "data")
        self.empty.setVisible(mode == "empty")
        if mode != "data":
            self.capacity.hide()
        self._pulse.sync(mode == "loading" and self.isVisible())

    def showEvent(self, event):
        super().showEvent(event)
        self._sample()
        self._pulse.sync(self.skeleton.isVisible())

    def hideEvent(self, event):
        self.timer.stop()
        self.trend.clear()
        self.trend_delta.clear()
        self._pulse.sync(False)
        super().hideEvent(event)

    def set_animated(self, on):
        self.health.set_animated(on)

    def _sample(self):
        if self.isVisible():
            self._read(self.info)

    def refresh(self):
        self._read(None)

    def _read(self, previous):
        if self.cancel.is_set() or self._tasks:
            return
        if previous is None:
            self.status.setText("正在读取电池信息…")
            if self.info is None:
                self._show("loading")
        query = partial(read_battery, previous=previous, cancel=self.cancel)
        self.run(query, self._render, self.refresh_btn, on_error=self._failed)

    def _restart_trend(self):
        self.trend.clear()
        self.trend_delta.clear()
        if self.info is not None:
            self.trend.push(self.info.percent, _level_spec(self.info.percent))
        self.reset_trend.setEnabled(False)

    def _failed(self, _message):
        if self.cancel.is_set():
            return
        if self.info and self.info.present and self.isVisible():
            self.status.setText("读取失败，保留上次数据，10 秒后重试。")
            self.timer.start()
            return
        self.status.setText("电池读取失败，请稍后刷新。")
        if self.info is None:
            self._empty("无法读取电池状态", "Windows 电源接口没有返回数据。可以在 Windows 电源设置中查看当前的供电状态，"
                        "或稍后点击“重新检测”。")

    def _empty(self, title, text):
        self.empty_title.setText(title)
        self.empty_text.setText(text)
        self._show("empty")

    def _render(self, data: BatteryInfo):
        if self.cancel.is_set():
            return
        if self.info and data.tag != self.info.tag:
            self.trend.clear()
        self.info = data
        if not data.present:
            self.timer.stop()
            self.trend.clear()
            if data.present is False:
                self.status.setText("未检测到系统电池")
                self._empty("此设备没有电池", "这台电脑由外接电源直接供电（例如台式机），没有可显示的电量与健康度。"
                            "如果确实装有电池，请检查电池驱动后点击“重新检测”。")
            else:
                self.status.setText("无法读取电池状态")
                self._empty("无法读取电池状态", "系统没有上报电池信息。请检查电池驱动（ACPI 兼容控制方法电池）"
                            "是否正常，然后点击“重新检测”。")
            return

        self._show("data")
        levels = (data.design_mwh, data.full_mwh, data.remaining_mwh)
        self.capacity.setVisible(any(levels))
        if self.isVisible() and not self.timer.isActive():
            self.timer.start()
        self.status.setText("页面打开时每 10 秒更新电量和功率")
        self.hero.set_hint(f"更新于 {datetime.now():%H:%M:%S}")

        charging = data.status == "Charging"
        discharging = data.status == "Discharging"
        full = not charging and not discharging and data.online and (data.percent or 0) >= 99.5
        if charging:
            self.badge.set_state("充电中", "green")
            mode = "charging"
            headline = (f"约 {_duration(data.estimate)}后充满" if data.estimate is not None
                        else "正在充电")
        elif discharging:
            self.badge.set_state("放电中", "blue")
            mode = ""
            headline = (f"预计还可使用 {_duration(data.estimate)}" if data.estimate is not None
                        else "正在使用电池供电")
        elif full:
            self.badge.set_state("已充满", "green")
            mode = "plugged"
            headline = "电池已充满，正在使用外接电源"
        elif data.online:
            self.badge.set_state("接通电源", "blue")
            mode = "plugged"
            headline = "已接通电源，当前未在充电"
        else:
            self.badge.set_state("未上报状态", "gray")
            mode = ""
            headline = "系统未上报充放电状态"
        spec = _level_spec(data.percent)
        self.glyph.set_state(data.percent, mode)
        self.percent.set_value("—" if data.percent is None else f"{data.percent:.0f}", "%")
        self.percent.set_color("TEXT" if data.percent is None or data.percent >= 20 else spec)
        self.headline.setText(headline)

        if data.rate_mw is not None:
            power = "充电功率" if data.rate_mw > 0 else "放电功率" if data.rate_mw < 0 else "充放电功率"
            self.power.set(power, f"{abs(data.rate_mw) / 1000:.1f}", "W")
        else:
            self.power.set("充放电功率", "—")
        self.source.set("供电方式", "外接电源" if data.online else "电池" if data.online is False else "—")
        if charging:
            self.remain.set("预计充满", _duration(data.estimate))
        elif discharging:
            self.remain.set("预计续航", _duration(data.estimate))
        else:
            self.remain.set("预计续航", "—")
        if self.isVisible():
            self.trend.push(data.percent, spec)
        pts = self.trend.points
        self.reset_trend.setEnabled(len(pts) >= 2)
        if len(pts) >= 2:
            delta = pts[-1][1] - pts[0][1]
            elapsed = round(pts[-1][0] - pts[0][0])
            duration = f"{elapsed} 秒" if elapsed < 60 else f"{elapsed // 60} 分钟"
            self.trend_delta.setText(f"{delta:+.0f}% · {duration}")
        else:
            self.trend_delta.setText("")

        health = data.health
        self.health.set_dim(health is None)
        self.health.set_value(health or 0, "—" if health is None else f"{health:.1f}%")
        if health is None:
            self.health_pill.set_state("未上报", "gray")
        elif health >= 80:
            self.health_pill.set_state("良好", "green")
        elif health >= 60:
            self.health_pill.set_state("一般", "amber")
        else:
            self.health_pill.set_state("建议更换", "red")
        self.health.set_color("AMBER" if health is not None and 60 <= health < 80
                              else "RED" if health is not None and health < 60 else "PRIMARY")
        self.details.set("设计容量", f"{data.design_mwh / 1000:.2f} Wh" if data.design_mwh else "—")
        self.details.set("充满容量", f"{data.full_mwh / 1000:.2f} Wh" if data.full_mwh else "—")
        self.details.set("容量损耗", f"{max(0, 100 - health):.1f}%" if health is not None else "—")
        self.details.set("循环次数", f"{data.cycles} 次" if data.cycles is not None else "—")

        maximum = max(value or 0 for value in levels) or 1
        for (bar, value_label, share), value in zip(self.bars, levels):
            bar.set_value((value or 0) / maximum * 100)
            if value is None:
                value_label.set_value("未上报", "")
                share.setText("")
            else:
                value_label.set_value(f"{value / 1000:.2f}", "Wh")
                share.setText(f"{value / maximum * 100:.0f}%")

    def _copy(self):
        data = self.info
        if not data or not data.present:
            return
        lines = [self.hero.hint_label.text(), self.headline.text()]
        if data.percent is not None:
            lines.append(f"当前电量 {data.percent:.0f}%")
        if data.rate_mw is not None:
            label = "充电功率" if data.rate_mw > 0 else "放电功率" if data.rate_mw < 0 else "充放电功率"
            lines.append(f"{label} {abs(data.rate_mw) / 1000:.1f} W")
        if data.health is not None:
            lines.append(f"电池健康度 {data.health:.1f}%")
        for label, capacity in (("设计容量", data.design_mwh), ("充满容量", data.full_mwh),
                                ("剩余容量", data.remaining_mwh)):
            if capacity is not None:
                lines.append(f"{label} {capacity / 1000:.2f} Wh")
        if self.trend_delta.text():
            lines.append(f"电量变化 {self.trend_delta.text()}")
        if data.cycles is not None:
            lines.append(f"循环次数 {data.cycles} 次")
        QApplication.clipboard().setText("\n".join(lines))
        notify(self, "success", "已复制电池信息", duration=1400)

    def _open_settings(self):
        if not QDesktopServices.openUrl(QUrl("ms-settings:powersleep")):
            self.status.setText("无法打开 Windows 电源设置，请在系统设置中搜索“电源”。")

    def can_release(self) -> bool:
        return not self._tasks

    def shutdown(self):
        self.cancel.set()
        self.timer.stop()
        self._pulse.sync(False)
