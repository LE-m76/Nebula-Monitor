from datetime import datetime
from PySide6.QtCore import QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from core.windows_tools import bluetooth_devices
from ui.feature_base import FeaturePage, table, fill


class DevicePage(FeaturePage):
    def __init__(self,parent=None):
        super().__init__('devices','设备','当前已连接的蓝牙设备；电量取决于设备和 Windows 驱动提供的数据',parent)
        self.refresh_btn = self.button('刷新设备',self.refresh)
        self.button('蓝牙设置',lambda:QDesktopServices.openUrl(QUrl('ms-settings:bluetooth')))
        c = self.card('蓝牙设备','每 30 秒自动刷新')
        self.devices = table(['设备名称','类型','连接状态','电量','蓝牙地址'],360)
        c.body.addWidget(self.devices)
        self.timer = QTimer(self)
        self.timer.setInterval(30000)
        self.timer.timeout.connect(self.refresh)

    def showEvent(self,e):
        super().showEvent(e)
        self.refresh()
        self.timer.start()

    def hideEvent(self,e):
        self.timer.stop()
        super().hideEvent(e)

    def refresh(self):
        if self.refresh_btn.isEnabled():
            self.status.setText('正在查询已连接设备…')
            self.run(bluetooth_devices,self._loaded,self.refresh_btn)

    def _loaded(self,rows):
        fill(self.devices,[[r['name'] or '未命名设备',r.get('transport','蓝牙设备'),'已连接',
                           f'{r["battery"]}%' if r['battery'] is not None else '电量未知',
                           r['address'] or '—'] for r in rows])
        self.status.setText((f'已连接 {len(rows)} 个设备' if rows else '未检测到已连接的蓝牙设备，请先在 Windows 蓝牙设置中连接设备')
                            +'　更新于 '+datetime.now().strftime('%H:%M:%S'))
