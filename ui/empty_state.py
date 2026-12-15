"""内嵌在卡片里的空状态：淡色图标 + 标题 + 说明，颜色在绘制时按主题解析。"""
from __future__ import annotations

from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QFont, QPainter, QFontMetricsF
from PySide6.QtWidgets import QWidget, QSizePolicy
from qfluentwidgets import FluentIcon as FIF, isDarkTheme, qconfig

from ui.widgets import resolve_color, ui_font


class EmptyState(QWidget):
    """``set_state(title, text, icon)`` 更新内容；高度固定，宽度随父布局。"""

    def __init__(self, title: str = "", text: str = "", icon=FIF.INFO,
                 height: int = 150, parent=None):
        super().__init__(parent)
        self._title, self._text, self._icon = title, text, icon
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        qconfig.themeChanged.connect(self.update)

    def set_state(self, title: str, text: str = "", icon=None) -> None:
        self._title, self._text = title, text
        if icon is not None:
            self._icon = icon
        self.update()

    def title(self) -> str:
        return self._title

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        w, h = self.width(), self.height()
        tf, sf = ui_font(14, QFont.Weight.DemiBold), ui_font(12)
        th = QFontMetricsF(tf).height()
        sh = QFontMetricsF(sf).height() if self._text else 0
        badge = 44
        total = badge + 12 + th + (6 + sh if self._text else 0)
        y = (h - total) / 2
        r = QRectF((w - badge) / 2, y, badge, badge)
        p.setPen(Qt.NoPen)
        p.setBrush(resolve_color("TEXT", 14 if isDarkTheme() else 9))
        p.drawEllipse(r)
        icon_r = r.adjusted(12, 12, -12, -12)
        self._icon.render(p, icon_r, fill=resolve_color("TEXT_FAINT").name())
        y += badge + 12
        p.setFont(tf)
        p.setPen(resolve_color("TEXT_SUB"))
        p.drawText(QRectF(12, y, w - 24, th), Qt.AlignCenter, self._title)
        if self._text:
            y += th + 6
            p.setFont(sf)
            p.setPen(resolve_color("TEXT_FAINT"))
            fm = QFontMetricsF(sf)
            p.drawText(QRectF(12, y, w - 24, sh), Qt.AlignCenter,
                       fm.elidedText(self._text, Qt.ElideRight, w - 24))
        p.end()
