"""设计令牌：基于 PySide6-Fluent-Widgets 的浅色 / 深色双主题。

用法
----
- 中性色（文字、轨道、边框、卡片底色）随主题变化，直接写 ``theme.TEXT``、
  ``theme.TRACK`` 等即可：它们由模块级 ``__getattr__`` 在**读取时**按当前主题
  返回，因此自绘控件只要在 ``paintEvent`` 里读取，切换主题后 ``update()``
  就会自动换色。
- 状态色 / 图表色在两种主题下保持一致（深色下略提亮），同样按需读取。
- 不要把中性色写进 ``setStyleSheet``：那样切主题不会刷新。文字请优先用
  qfluentwidgets 的 ``BodyLabel`` / ``CaptionLabel`` / ``StrongBodyLabel`` 等。
"""
from __future__ import annotations

from PySide6.QtGui import QColor

try:  # 主题判断依赖 qfluentwidgets；导入失败时退回浅色
    from qfluentwidgets import isDarkTheme, themeColor
except Exception:  # pragma: no cover
    def isDarkTheme() -> bool:  # type: ignore[misc]
        return False

    def themeColor() -> QColor:  # type: ignore[misc]
        return QColor("#2563EB")


_LIGHT = {
    "BG": "#F3F5F8",
    "CARD": "#FFFFFF",
    "CARD_ALT": "#F7F9FB",
    "BORDER": "#E5E8EE",
    "BORDER_STRONG": "#D3D9E2",
    "TEXT": "#0F172A",
    "TEXT_SUB": "#5B6779",
    "TEXT_FAINT": "#8F9BAD",
    "TRACK": "#E9EDF3",
    "GRID": "#EEF1F5",
    # 状态色
    "GREEN": "#16A34A",
    "AMBER": "#D97706",
    "RED": "#DC2626",
    "GREEN_SOFT": "#E7F8EE",
    "AMBER_SOFT": "#FEF4E6",
    "RED_SOFT": "#FDECEC",
    "PRIMARY_SOFT": "#EAF1FF",
    # 图表
    "CHART_CPU": "#2563EB",
    "CHART_MEM": "#7C3AED",
    "CHART_GPU": "#0EA5A4",
    "CHART_DISK": "#D97706",
    "CHART_NET_UP": "#E11D48",
    "CHART_NET_DOWN": "#0891B2",
}

_DARK = {
    "BG": "#1C1F26",
    "CARD": "#262A33",
    "CARD_ALT": "#2C313B",
    "BORDER": "#363C48",
    "BORDER_STRONG": "#454C5A",
    "TEXT": "#F1F4F9",
    "TEXT_SUB": "#AAB4C3",
    "TEXT_FAINT": "#7D8797",
    "TRACK": "#373D49",
    "GRID": "#2F343E",
    "GREEN": "#22C55E",
    "AMBER": "#F59E0B",
    "RED": "#F05252",
    "GREEN_SOFT": "#183A27",
    "AMBER_SOFT": "#3F2F14",
    "RED_SOFT": "#4A1F22",
    "PRIMARY_SOFT": "#1E2D4D",
    "CHART_CPU": "#60A5FA",
    "CHART_MEM": "#A78BFA",
    "CHART_GPU": "#2DD4BF",
    "CHART_DISK": "#FBBF24",
    "CHART_NET_UP": "#FB7185",
    "CHART_NET_DOWN": "#22D3EE",
}

DEFAULT_ACCENT = "#2563EB"
ACCENT_PRESETS = [
    ("#2563EB", "星云蓝"),
    ("#7C3AED", "紫罗兰"),
    ("#0EA5A4", "青碧"),
    ("#16A34A", "森林绿"),
    ("#EA580C", "落日橙"),
    ("#E11D48", "玫瑰红"),
]

FONT_FAMILY = "Microsoft YaHei UI"
RADIUS_CARD = 10


def palette() -> dict[str, str]:
    """当前主题的完整调色板。"""
    return _DARK if isDarkTheme() else _LIGHT


def color(name: str) -> str:
    return palette()[name]


def accent() -> str:
    """当前强调色（来自 qfluentwidgets 主题色）。"""
    return themeColor().name()


def __getattr__(name: str):  # 兼容旧写法：theme.TEXT / theme.PRIMARY ...
    if name == "PRIMARY":
        return accent()
    pal = palette()
    if name in pal:
        return pal[name]
    raise AttributeError(name)


def status_color(percent: float) -> str:
    pal = palette()
    if percent >= 85:
        return pal["RED"]
    if percent >= 65:
        return pal["AMBER"]
    return pal["GREEN"]


def status_level(percent: float) -> tuple[str, str, str]:
    """返回 (文案, 前景色, 浅底色)：正常 / 偏高 / 过高。"""
    pal = palette()
    if percent >= 85:
        return "过高", pal["RED"], pal["RED_SOFT"]
    if percent >= 65:
        return "偏高", pal["AMBER"], pal["AMBER_SOFT"]
    return "正常", pal["GREEN"], pal["GREEN_SOFT"]


def with_alpha(hex_color: str, alpha: int) -> QColor:
    c = QColor(hex_color)
    c.setAlpha(alpha)
    return c
