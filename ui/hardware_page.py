"""硬件信息按需读取。Windows 未提供的数据保持空缺，刷新时保留上次结果。"""
from datetime import datetime
from functools import partial
from threading import Event

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication
from qfluentwidgets import CaptionLabel, FluentIcon as FIF, PushButton

from core.hardware import HardwareInfo, read_hardware
from ui.common import Card, StatusPill, hline
from ui.feature_base import FeaturePage
from ui.storage_page import ResponsiveGrid
from ui.widgets import ElidedBodyLabel, ElidedCaptionLabel, ElidedStrongLabel


_ICONS = {"主板": FIF.IOT, "处理器": FIF.SPEED_HIGH, "显卡": FIF.GAME,
          "内存条": FIF.TILES, "硬盘": FIF.FOLDER, "显示器": FIF.PROJECTOR}


class HardwarePage(FeaturePage):
    def __init__(self, parent=None):
        super().__init__("hardware", "硬件信息", "查看本机主要部件及驱动信息", parent)
        self.cancel = Event()
        self.info = None
        self.refresh_btn = PushButton(FIF.SYNC, "刷新")
        self.refresh_btn.clicked.connect(self.refresh)
        self.actions.addWidget(self.refresh_btn)

        self.summary_card = Card("电脑型号", icon=FIF.APPLICATION)
        self.model = ElidedStrongLabel("正在读取…")
        self.model.setTextFormat(Qt.PlainText)
        self.summary_card.body.addWidget(self.model)
        self.copy_btn = PushButton(FIF.COPY, "复制配置")
        self.copy_btn.setEnabled(False)
        self.copy_btn.clicked.connect(self._copy)
        self.summary_card.head_right.addWidget(self.copy_btn)
        self.vbox.addWidget(self.summary_card)
        self.grid = ResponsiveGrid(min_col_width=370, max_cols=2)
        self.vbox.addWidget(self.grid)

    def showEvent(self, event):
        super().showEvent(event)
        if self.info is None:
            self.refresh()

    def refresh(self):
        if self._tasks or self.cancel.is_set():
            return
        self.status.setText("正在读取硬件信息…")
        self.run(partial(read_hardware, cancel=self.cancel), self._render,
                 self.refresh_btn, on_error=self._failed)

    def _failed(self, _message):
        if self.cancel.is_set():
            return
        if self.info is None:
            self.model.setText("尚未获取型号")
        self.status.setText("硬件查询失败，请检查 Windows 管理服务后重试。" +
                            (" 下方保留上次结果。" if self.info is not None else ""))

    def _render(self, info: HardwareInfo):
        if self.cancel.is_set():
            return
        if not info.summary() and self.info is not None:
            self._failed("")
            return
        self.info = info
        self.model.setText(info.model or "系统未上报电脑型号")
        self.copy_btn.setEnabled(bool(info.summary()))
        cards = []
        for category, devices in info.groups.items():
            card = Card(category, icon=_ICONS.get(category), parent=self.grid)
            cards.append(card)
            if not devices:
                card.body.addWidget(CaptionLabel("系统未上报此类硬件"))
            else:
                card.head_right.addWidget(StatusPill(str(len(devices)), "blue"))
            for index, (title, specs) in enumerate(devices):
                if index:
                    card.body.addWidget(hline())
                name = ElidedBodyLabel()
                name.setTextFormat(Qt.PlainText)
                name.setText(title)
                card.body.addWidget(name)
                if specs:
                    detail = ElidedCaptionLabel()
                    detail.setTextFormat(Qt.PlainText)
                    detail.setTextColor(QColor("#5B6779"), QColor("#AAB4C3"))
                    detail.setText(specs)
                    card.body.addWidget(detail)
            card.body.addStretch(1)
        old = self.grid.widgets()
        self.grid.set_widgets(cards)
        for card in old:
            card.hide()
            card.deleteLater()
        if info.summary():
            self.status.setText(f"更新于 {datetime.now():%H:%M:%S}  ·  配置摘要不含序列号和账户信息")
        else:
            self.status.setText("未能读取硬件信息，请检查 Windows 管理服务后重试。")

    def _copy(self):
        if self.info is not None and self.info.summary():
            QApplication.clipboard().setText(self.info.summary())
            self.status.setText("已复制硬件配置，不含设备序列号和账户信息。")

    def shutdown(self):
        self.cancel.set()
