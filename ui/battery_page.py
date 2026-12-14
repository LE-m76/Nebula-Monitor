"""电池管理。页面显示时更新电源状态，隐藏后停止定时采集。"""
from datetime import datetime
from functools import partial
from threading import Event

from PySide6.QtCore import QTimer, QUrl, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QGridLayout, QHBoxLayout
from qfluentwidgets import BodyLabel, CaptionLabel, FluentIcon as FIF, PushButton

from core.battery import BatteryInfo, read_battery
from ui.common import Card, KeyValueGrid, StatusPill
from ui.feature_base import FeaturePage
from ui.storage_page import ResponsiveGrid
from ui.widgets import MiniBar, RadialGauge


def _duration(seconds):
    if seconds is None:
        return "—"
    if seconds < 60:
        return "不到 1 分钟"
    hours, minutes = divmod(seconds // 60, 60)
    return f"{hours} 小时 {minutes} 分" if hours else f"{minutes} 分钟"


def _gauge_card(title, icon, color, keys):
    card = Card(title, icon=icon)
    row = QHBoxLayout()
    row.setSpacing(16)
    gauge = RadialGauge(color=color, size=116)
    row.addWidget(gauge)
    fields = KeyValueGrid(keys)
    row.addWidget(fields, 1)
    card.body.addLayout(row)
    return card, gauge, fields


class BatteryPage(FeaturePage):
    def __init__(self, parent=None):
        super().__init__("battery", "电池管理", "查看电量、充放电功率与电池健康度", parent)
        self.cancel = Event()
        self.info = None
        self.timer = QTimer(self)
        self.timer.setInterval(10000)
        self.timer.timeout.connect(self._sample)
        self.refresh_btn = PushButton(FIF.SYNC, "刷新")
        self.refresh_btn.clicked.connect(self.refresh)
        self.actions.addWidget(self.refresh_btn)

        self.grid = ResponsiveGrid(min_col_width=370, max_cols=2)
        self.vbox.addWidget(self.grid)
        live, self.charge, self.current = _gauge_card(
            "当前电量", FIF.LEAF, "GREEN", ["供电方式", "充放电功率", "预计续航", "预计充满"])
        self.badge = StatusPill("读取中", "gray")
        live.head_right.addWidget(self.badge)
        health, self.health, self.details = _gauge_card(
            "电池健康度", FIF.HEART, "PRIMARY", ["设计容量", "充满容量", "容量损耗", "循环次数"])
        self.grid.set_widgets([live, health])
        self.grid.hide()

        self.capacity = Card("容量对比", icon=FIF.PIE_SINGLE)
        self.vbox.addWidget(self.capacity)
        self.capacity.hide()
        chart = QGridLayout()
        chart.setHorizontalSpacing(18)
        chart.setVerticalSpacing(14)
        chart.setColumnStretch(1, 1)
        self.bars = []
        for i, (label, color) in enumerate((("设计容量", "CHART_MEM"),
                                           ("充满容量", "PRIMARY"), ("剩余容量", "GREEN"))):
            chart.addWidget(BodyLabel(label), i, 0)
            bar = MiniBar(color, height=9)
            chart.addWidget(bar, i, 1)
            text = BodyLabel("—")
            chart.addWidget(text, i, 2, Qt.AlignRight)
            self.bars.append((bar, text))
        self.capacity.body.addLayout(chart)

        self.explanation = Card("电源与电池", icon=FIF.POWER_BUTTON)
        self.vbox.addWidget(self.explanation)
        self.note = CaptionLabel("正在读取电池信息…")
        self.note.setWordWrap(True)
        self.explanation.body.addWidget(self.note)
        settings = PushButton(FIF.SETTING, "电源设置")
        settings.clicked.connect(self._open_settings)
        self.explanation.head_right.addWidget(settings)

    def showEvent(self, event):
        super().showEvent(event)
        self._sample()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def set_animated(self, on):
        self.charge.set_animated(on)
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
        query = partial(read_battery, previous=previous, cancel=self.cancel)
        self.run(query, self._render, self.refresh_btn, on_error=self._failed)

    def _failed(self, _message):
        if not self.cancel.is_set():
            self.status.setText("电池读取失败，请稍后刷新。")
            if self.info is None:
                self.note.setText("可以在 Windows 电源设置中查看当前的供电状态。")

    def _render(self, data: BatteryInfo):
        if self.cancel.is_set():
            return
        self.info = data
        self.grid.setVisible(bool(data.present))
        levels = (data.design_mwh, data.full_mwh, data.remaining_mwh)
        self.capacity.setVisible(bool(data.present and any(levels)))
        if not data.present:
            self.timer.stop()
            self.status.setText("未检测到系统电池" if data.present is False else "无法读取电池状态")
            self.note.setText("台式机或没有系统电池的设备无法提供电量与健康度。"
                              "如果已安装电池，请检查系统电池驱动后点击刷新。")
            return

        if self.isVisible() and not self.timer.isActive():
            self.timer.start()
        self.status.setText(f"更新于 {datetime.now():%H:%M:%S}  ·  每 10 秒更新电量和功率")
        charging = data.status == "Charging"
        discharging = data.status == "Discharging"
        if charging:
            self.badge.set_state("充电中", "green")
        elif discharging:
            self.badge.set_state("放电中", "blue")
        elif data.online and data.percent == 100:
            self.badge.set_state("已充满", "green")
        elif data.online:
            self.badge.set_state("已接电", "blue")
        else:
            self.badge.set_state("未上报状态", "gray")
        self.charge.set_color("AMBER" if data.percent is not None and data.percent < 20 else "GREEN")
        for gauge, value, fmt in ((self.charge, data.percent, ".0f"), (self.health, data.health, ".1f")):
            gauge.set_dim(value is None)
            gauge.set_value(value or 0, "—" if value is None else f"{value:{fmt}}%")
        self.current.set("供电方式", "外接电源" if data.online else "电池" if data.online is False else "—")
        self.current.set("充放电功率", f"{abs(data.rate_mw) / 1000:.2f} W" if data.rate_mw else "未上报")
        self.current.set("预计续航", _duration(data.estimate) if discharging else "—")
        self.current.set("预计充满", _duration(data.estimate) if charging else "—")
        self.details.set("设计容量", f"{data.design_mwh / 1000:.2f} Wh" if data.design_mwh else "—")
        self.details.set("充满容量", f"{data.full_mwh / 1000:.2f} Wh" if data.full_mwh else "—")
        self.details.set("容量损耗", f"{max(0, 100 - data.health):.1f}%" if data.health is not None else "—")
        self.details.set("循环次数", f"{data.cycles} 次" if data.cycles is not None else "—")
        maximum = max(value or 0 for value in levels) or 1
        for (bar, text), value in zip(self.bars, levels):
            bar.setVisible(value is not None)
            bar.set_value((value or 0) / maximum * 100)
            text.setText(f"{value:,} mWh" if value is not None else "未上报")
        self.note.setText("健康度按充满容量与设计容量之比计算。续航优先采用系统估算，"
                          "充满时间按当前功率估算，会随负载和充电速度变化。"
                          "“—”表示当前不适用或驱动未上报。")

    def _open_settings(self):
        if not QDesktopServices.openUrl(QUrl("ms-settings:powersleep")):
            self.status.setText("无法打开 Windows 电源设置，请在系统设置中搜索“电源”。")

    def shutdown(self):
        self.cancel.set()
        self.timer.stop()
