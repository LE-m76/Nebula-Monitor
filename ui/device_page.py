"""设备页：以卡片网格展示当前已连接的蓝牙设备。

卡片包含设备类型图标、名称、连接类型、电量条与连接状态；
电量取决于设备与 Windows 驱动是否上报，未上报时显示「未知」。
"""
from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QVBoxLayout, QWidget
from qfluentwidgets import CaptionLabel

from core.windows_tools import bluetooth_devices
from ui.feature_base import FeaturePage
from ui.widgets.device_card import DeviceGrid

REFRESH_MS = 30000


class DevicePage(FeaturePage):
    def __init__(self, parent=None):
        super().__init__('devices', '设备',
                         '当前已连接的蓝牙设备；电量取决于设备和 Windows 驱动提供的数据', parent)

        self.refresh_btn = self.button('刷新设备', self.refresh)
        self.button('蓝牙设置', lambda: QDesktopServices.openUrl(QUrl('ms-settings:bluetooth')))

        card = self.card('已连接设备', f'每 {REFRESH_MS // 1000} 秒自动刷新')

        self.grid = DeviceGrid()
        card.body.addWidget(self.grid)

        self.empty = QWidget()
        empty_lay = QVBoxLayout(self.empty)
        empty_lay.setContentsMargins(0, 26, 0, 26)
        empty_lay.setSpacing(6)
        tip = CaptionLabel('没有检测到已连接的蓝牙设备')
        tip.setAlignment(Qt.AlignCenter)
        sub = CaptionLabel('请在 Windows 蓝牙设置中连接键盘、耳机等设备后再刷新')
        sub.setTextColor("#9AA3B2")
        sub.setAlignment(Qt.AlignCenter)
        empty_lay.addWidget(tip)
        empty_lay.addWidget(sub)
        card.body.addWidget(self.empty)
        self.empty.hide()

        self.timer = QTimer(self)
        self.timer.setInterval(REFRESH_MS)
        self.timer.timeout.connect(self.refresh)

    # ------------------------------------------------------------ 生命周期
    def showEvent(self, e):
        super().showEvent(e)
        self.refresh()
        self.timer.start()

    def hideEvent(self, e):
        self.timer.stop()
        super().hideEvent(e)

    # ------------------------------------------------------------ 数据
    def refresh(self):
        if self.refresh_btn.isEnabled():
            self.status.setText('正在查询已连接设备…')
            self.run(bluetooth_devices, self._loaded, self.refresh_btn)

    def _loaded(self, rows):
        rows = rows or []
        self.grid.set_devices(rows)
        self.grid.setVisible(bool(rows))
        self.empty.setVisible(not rows)
        stamp = datetime.now().strftime('%H:%M:%S')
        if rows:
            self.status.setText(f'已连接 {len(rows)} 个设备　更新于 {stamp}')
        else:
            self.status.setText(f'未检测到已连接的蓝牙设备，请先在 Windows 蓝牙设置中连接设备　更新于 {stamp}')