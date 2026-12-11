"""设备卡片：类型图标 + 名称 + 电量条 + 连接状态，供设备页以网格排列。

图标全部为自绘矢量（24×24 逻辑坐标），不依赖图片资源，切换深浅色时随主题换色。
"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QGridLayout, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget,
)
from qfluentwidgets import (
    CaptionLabel, SimpleCardWidget, StrongBodyLabel, qconfig,
)

from ui import theme
from ui.widgets.components import (
    Dot, ElidedCaptionLabel, ElidedStrongLabel, MiniBar, resolve_color, ui_font,
)

# ---------------------------------------------------------------- 类型识别
_NAME_HINTS: list[tuple[str, tuple[str, ...]]] = [
    ("keyboard", ("键盘", "keyboard", "kbd", "keychron", "v98", "vgn", "kzzi", "akko")),
    ("mouse", ("鼠标", "mouse", "mice", "mx master", "g pro", "viper", "razer")),
    ("headphone", ("耳机", "耳麦", "headphone", "headset", "earbud", "buds", "airpods",
                   "wh-", "wf-", "qcy", "soundcore", "bose", "jbl", "edifier", "漫步者")),
    ("speaker", ("音箱", "音响", "speaker", "soundbar", "homepod")),
    ("watch", ("手表", "手环", "watch", "band", "mi band")),
    ("phone", ("iphone", "phone", "手机", "pixel", "galaxy", "redmi", "honor", "华为",
               "小米", "oppo", "vivo", "ipad", "tablet", "平板")),
    ("gamepad", ("手柄", "controller", "xbox", "dualsense", "dualshock", "joy-con")),
]

_CLASS_TO_KIND = {
    "keyboard": "keyboard",
    "mouse": "mouse",
    "audioendpoint": "headphone",
    "media": "speaker",
    "image": "phone",
    "camera": "phone",
    "portabledevice": "phone",
    "wpd": "phone",
}

_KIND_LABEL = {
    "keyboard": "键盘",
    "mouse": "鼠标",
    "headphone": "耳机",
    "speaker": "音箱",
    "watch": "手表",
    "phone": "手机 / 平板",
    "gamepad": "游戏手柄",
    "generic": "蓝牙设备",
}


def device_kind(row: dict) -> str:
    """优先用 Windows 给出的设备类别，缺失时按名称关键词猜。"""
    kind = _CLASS_TO_KIND.get(str(row.get("class") or "").strip().lower(), "")
    name = str(row.get("name") or "").lower()
    for hint_kind, words in _NAME_HINTS:
        if any(w in name for w in words):
            # 名称更具体：AudioEndpoint 里能区分耳机与音箱
            return hint_kind
    return kind or "generic"


def kind_label(kind: str) -> str:
    return _KIND_LABEL.get(kind, "蓝牙设备")


# ---------------------------------------------------------------- 矢量图标
def _stroke(p: QPainter, color: QColor, width: float = 1.7) -> QPen:
    pen = QPen(color)
    pen.setWidthF(width)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    return pen


def _draw_glyph(p: QPainter, kind: str, color: QColor) -> None:
    """在 24×24 的逻辑坐标里画设备轮廓。"""
    _stroke(p, color)

    if kind == "keyboard":
        p.drawRoundedRect(QRectF(2.5, 7.5, 19, 9), 2.0, 2.0)
        p.setBrush(color)
        for row_y in (10.4, 13.6):
            for i in range(4):
                p.drawEllipse(QPointF(6.4 + i * 3.0, row_y), 0.85, 0.85)
        p.setBrush(Qt.NoBrush)
        p.drawLine(QPointF(8.2, 15.0), QPointF(15.8, 15.0))

    elif kind == "mouse":
        p.drawRoundedRect(QRectF(8.2, 2.8, 7.6, 18.4), 3.6, 3.6)
        p.drawLine(QPointF(12.0, 2.9), QPointF(12.0, 9.6))
        p.drawLine(QPointF(12.0, 6.2), QPointF(12.0, 8.2))

    elif kind == "headphone":
        path = QPainterPath()
        path.moveTo(3.6, 14.5)
        path.arcTo(QRectF(3.6, 3.4, 16.8, 16.8), 180, -180)
        p.drawPath(path)
        p.drawRoundedRect(QRectF(2.6, 12.6, 4.4, 7.4), 2.0, 2.0)
        p.drawRoundedRect(QRectF(17.0, 12.6, 4.4, 7.4), 2.0, 2.0)

    elif kind == "phone":
        p.drawRoundedRect(QRectF(7.0, 2.4, 10.0, 19.2), 2.4, 2.4)
        p.drawLine(QPointF(10.4, 5.0), QPointF(13.6, 5.0))
        p.drawLine(QPointF(10.6, 18.9), QPointF(13.4, 18.9))

    elif kind == "watch":
        p.drawRoundedRect(QRectF(7.8, 7.0, 8.4, 10.0), 2.6, 2.6)
        p.drawRoundedRect(QRectF(9.6, 3.0, 4.8, 4.0), 1.2, 1.2)
        p.drawRoundedRect(QRectF(9.6, 17.0, 4.8, 4.0), 1.2, 1.2)

    elif kind == "gamepad":
        p.drawRoundedRect(QRectF(2.4, 8.0, 19.2, 9.0), 4.4, 4.4)
        p.drawLine(QPointF(7.4, 12.5), QPointF(7.4, 10.4))
        p.drawLine(QPointF(6.4, 11.5), QPointF(8.4, 11.5))
        p.setBrush(color)
        p.drawEllipse(QPointF(15.6, 10.8), 1.0, 1.0)
        p.drawEllipse(QPointF(17.6, 13.0), 1.0, 1.0)
        p.setBrush(Qt.NoBrush)

    elif kind == "speaker":
        p.drawRoundedRect(QRectF(6.8, 2.6, 10.4, 18.8), 2.4, 2.4)
        p.drawEllipse(QPointF(12.0, 15.4), 3.0, 3.0)
        p.drawEllipse(QPointF(12.0, 7.4), 1.5, 1.5)

    else:  # generic：蓝牙符文
        p.drawLine(QPointF(12.0, 3.2), QPointF(12.0, 20.8))
        path = QPainterPath()
        path.moveTo(12.0, 3.2)
        path.lineTo(17.4, 8.0)
        path.lineTo(7.0, 16.2)
        path.moveTo(12.0, 20.8)
        path.lineTo(17.4, 16.0)
        path.lineTo(7.0, 7.8)
        p.drawPath(path)


class DeviceBadge(QWidget):
    """圆角浅色底 + 矢量设备图标。"""

    def __init__(self, kind: str = "generic", size: int = 48, parent=None):
        super().__init__(parent)
        self._kind = kind
        self._size = size
        self.setFixedSize(size, size)
        qconfig.themeChanged.connect(self.update)

    def set_kind(self, kind: str) -> None:
        if kind != self._kind:
            self._kind = kind
            self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(Qt.NoPen)
        p.setBrush(resolve_color("PRIMARY_SOFT"))
        p.drawRoundedRect(r, 12, 12)

        p.save()
        inner = float(self._size) - 16.0
        p.translate(8.0, 8.0)
        p.scale(inner / 24.0, inner / 24.0)
        _draw_glyph(p, self._kind, resolve_color("PRIMARY"))
        p.restore()
        p.end()


# ---------------------------------------------------------------- 单张卡片
class DeviceCard(SimpleCardWidget):
    """一台已连接设备。``set_device(row)`` 更新内容，不重建控件。"""

    def __init__(self, row: dict, parent=None):
        super().__init__(parent)
        self.setMinimumWidth(240)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        outer = QHBoxLayout(self)
        outer.setContentsMargins(16, 14, 16, 14)
        outer.setSpacing(14)

        self.badge = DeviceBadge(parent=self)
        outer.addWidget(self.badge, 0, Qt.AlignTop)

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(4)

        self.name_label = ElidedStrongLabel("")
        name_font = QFont(self.name_label.font())
        name_font.setPixelSize(14)
        name_font.setWeight(QFont.Weight.DemiBold)
        self.name_label.setFont(name_font)
        col.addWidget(self.name_label)

        self.meta_label = ElidedCaptionLabel("")
        self.meta_label.setTextColor(QColor("#8F9BAD"), QColor("#7D8797"))
        col.addWidget(self.meta_label)

        col.addSpacing(2)

        battery_row = QHBoxLayout()
        battery_row.setSpacing(8)
        self.battery_caption = CaptionLabel("电量")
        self.battery_caption.setTextColor(QColor("#6B7280"), QColor("#9AA3B2"))
        battery_row.addWidget(self.battery_caption, 0)
        self.bar = MiniBar(color="GREEN", show_text=False, height=6)
        battery_row.addWidget(self.bar, 1)
        self.battery_value = CaptionLabel("—")
        self.battery_value.setMinimumWidth(38)
        self.battery_value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        battery_row.addWidget(self.battery_value, 0)
        col.addLayout(battery_row)

        foot = QHBoxLayout()
        foot.setSpacing(6)
        self.dot = Dot("GREEN", 7)
        foot.addWidget(self.dot, 0, Qt.AlignVCenter)
        self.state_label = CaptionLabel("已连接")
        self.state_label.setTextColor(QColor("#16A34A"), QColor("#22C55E"))
        foot.addWidget(self.state_label)
        foot.addStretch(1)
        self.addr_label = ElidedCaptionLabel("", mode=Qt.ElideMiddle)
        self.addr_label.setTextColor(QColor("#9AA3B2"), QColor("#6B7280"))
        foot.addWidget(self.addr_label)
        col.addLayout(foot)

        outer.addLayout(col, 1)
        self.set_device(row)

    def set_device(self, row: dict) -> None:
        kind = device_kind(row)
        name = str(row.get("name") or "未命名设备")
        transport = str(row.get("transport") or "蓝牙")
        battery = row.get("battery")

        self.badge.set_kind(kind)
        self.name_label.setText(name)
        self.name_label.setToolTip(name)
        self.meta_label.setText(f"{kind_label(kind)} · {transport}")
        self.meta_label.setToolTip(f"{kind_label(kind)} · {transport}")

        if battery is None:
            self.bar.set_value(0, "TRACK")
            self.battery_value.setText("未知")
        else:
            level = int(battery)
            spec = "GREEN" if level >= 50 else ("AMBER" if level >= 20 else "RED")
            self.bar.set_value(level, spec)
            self.battery_value.setText(f"{level}%")

        addr = str(row.get("address") or "")
        self.addr_label.setText(addr or "—")
        self.addr_label.setToolTip(addr)


# ---------------------------------------------------------------- 网格容器
class DeviceGrid(QWidget):
    """按宽度自动排版的卡片网格；卡片复用，刷新只更新内容。"""

    MIN_CARD_WIDTH = 300

    def __init__(self, parent=None):
        super().__init__(parent)
        self._cards: dict[str, DeviceCard] = {}
        self._order: list[str] = []
        self._cols = 0
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(12)
        self._grid.setVerticalSpacing(12)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)

    def set_devices(self, rows: list[dict]) -> None:
        seen: list[str] = []
        for row in rows:
            key = (row.get("address") or row.get("name") or "").lower()
            if not key or key in seen:
                continue
            seen.append(key)
            card = self._cards.get(key)
            if card is None:
                card = DeviceCard(row, self)
                self._cards[key] = card
            else:
                card.set_device(row)

        for key in list(self._cards):
            if key not in seen:
                card = self._cards.pop(key)
                self._grid.removeWidget(card)
                card.setParent(None)
                card.deleteLater()

        self._order = seen
        self._relayout(force=True)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        cols = max(1, self.width() // self.MIN_CARD_WIDTH)
        if cols != self._cols:
            self._relayout(force=True)

    def _relayout(self, force: bool = False) -> None:
        cols = max(1, self.width() // self.MIN_CARD_WIDTH)
        if not force and cols == self._cols:
            return
        self._cols = cols
        for card in self._cards.values():
            self._grid.removeWidget(card)
        for i, key in enumerate(self._order):
            card = self._cards.get(key)
            if card is not None:
                self._grid.addWidget(card, i // cols, i % cols)
        for c in range(self._grid.columnCount()):
            self._grid.setColumnStretch(c, 1 if c < cols else 0)