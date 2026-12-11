"""通用组件：颜色解析、数值字体、卡片/信息行兼容接口、迷你进度条、KPI 块、省略标签。

设计约定
--------
- 所有自绘控件只保存「颜色描述」，在 ``paintEvent`` 中用 ``resolve_color``
  解析成当前主题下的实际颜色，切换深浅色后 ``update()`` 即可换色。
  颜色描述可以是：主题令牌名（``"CHART_CPU"``、``"GREEN"``…）、``"PRIMARY"``
  （跟随强调色），或十六进制色值。旧代码传入的 ``theme.CHART_MEM`` 等十六进制值
  会自动映射回令牌，因此在深色主题下同样会换成深色版本。
- 自绘进度条避免了每次刷新 setStyleSheet 带来的样式重解析，是流畅度的关键。
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QRectF, QSize
from PySide6.QtGui import QPainter, QColor, QFont, QFontMetricsF
from PySide6.QtWidgets import (
    QFrame, QLabel, QVBoxLayout, QHBoxLayout, QWidget, QSizePolicy,
)
from qfluentwidgets import (
    SimpleCardWidget, StrongBodyLabel, CaptionLabel, BodyLabel, qconfig,
)

from ui import theme

# ---------------------------------------------------------------- 颜色
_HEX_TO_TOKEN: dict[str, str] = {}
for _pal in (theme._LIGHT, theme._DARK):  # noqa: SLF001
    for _k, _v in _pal.items():
        _HEX_TO_TOKEN.setdefault(_v.upper(), _k)


def color_spec(value) -> str:
    """把传入的颜色规范化为「描述」：令牌名 / PRIMARY / 十六进制。"""
    if value is None:
        return "PRIMARY"
    if isinstance(value, QColor):
        value = value.name()
    s = str(value)
    if not s.startswith("#"):
        return s
    up = s.upper()
    if up in _HEX_TO_TOKEN:
        return _HEX_TO_TOKEN[up]
    try:
        if up == theme.accent().upper():
            return "PRIMARY"
    except Exception:  # noqa: BLE001
        pass
    return s


def resolve_color(spec: str, alpha: int | None = None) -> QColor:
    """在绘制时把颜色描述解析为当前主题下的 QColor。"""
    if not spec:
        c = QColor(theme.accent())
    elif spec.startswith("#"):
        c = QColor(spec)
    elif spec in ("PRIMARY", "ACCENT", "accent"):
        c = QColor(theme.accent())
    else:
        try:
            c = QColor(theme.color(spec))
        except KeyError:
            c = QColor(spec)
    if alpha is not None:
        c.setAlpha(alpha)
    return c


def status_spec(percent: float) -> str:
    """按占用返回状态色令牌：GREEN / AMBER / RED。"""
    if percent >= 85:
        return "RED"
    if percent >= 65:
        return "AMBER"
    return "GREEN"


# ---------------------------------------------------------------- 字体
NUM_FAMILIES = ["Segoe UI", "Microsoft YaHei UI"]


def num_font(px: float, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    """数字字体：Segoe UI 的数字默认等宽（tabular），刷新时不抖动。"""
    f = QFont()
    f.setFamilies(NUM_FAMILIES)
    f.setPixelSize(max(1, round(px)))
    f.setWeight(weight)
    try:
        f.setFeature(QFont.Tag("tnum"), 1)
    except Exception:  # noqa: BLE001  (旧版 Qt 无 setFeature)
        pass
    f.setHintingPreference(QFont.PreferNoHinting)
    return f


def ui_font(px: float, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    f = QFont()
    f.setFamilies(["Segoe UI", theme.FONT_FAMILY])
    f.setPixelSize(max(1, round(px)))
    f.setWeight(weight)
    return f


def draw_value_unit(p: QPainter, rect: QRectF, value: str, unit: str,
                    value_font: QFont, unit_font: QFont, value_color: QColor,
                    unit_color: QColor, align=Qt.AlignLeft, gap: float = 2.0) -> None:
    """绘制「大数值 + 小单位」，两者基线对齐，整体在 rect 内垂直居中。"""
    fm_v = QFontMetricsF(value_font)
    fm_u = QFontMetricsF(unit_font)
    wv = fm_v.horizontalAdvance(value)
    wu = fm_u.horizontalAdvance(unit) if unit else 0.0
    total = wv + (gap + wu if unit else 0.0)
    if align & Qt.AlignRight:
        x = rect.right() - total
    elif align & Qt.AlignHCenter:
        x = rect.center().x() - total / 2
    else:
        x = rect.left()
    # 以数值的大写高度居中，看起来更「正」
    cap = fm_v.capHeight()
    baseline = rect.center().y() + cap / 2
    p.setFont(value_font)
    p.setPen(value_color)
    p.drawText(QRectF(x, baseline - fm_v.ascent(), wv + 2, fm_v.height()),
               Qt.AlignLeft | Qt.AlignTop, value)
    if unit:
        p.setFont(unit_font)
        p.setPen(unit_color)
        p.drawText(QRectF(x + wv + gap, baseline - fm_u.ascent(), wu + 2, fm_u.height()),
                   Qt.AlignLeft | Qt.AlignTop, unit)


class ValueLabel(QWidget):
    """「45 %」式数值标签：大号数值 + 小号单位，基线对齐、等宽数字、随主题换色。"""

    def __init__(self, value: str = "—", unit: str = "", size: int = 26,
                 color: str = "TEXT", align=Qt.AlignLeft, parent=None):
        super().__init__(parent)
        self._value = value
        self._unit = unit
        self._size = size
        self._color = color_spec(color)
        self._align = align
        self._vfont = num_font(size, QFont.Weight.DemiBold)
        self._ufont = num_font(max(11, size * 0.5), QFont.Weight.Normal)
        fm = QFontMetricsF(self._vfont)
        self.setFixedHeight(int(fm.height()) + 2)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def sizeHint(self) -> QSize:
        fm_v = QFontMetricsF(self._vfont)
        fm_u = QFontMetricsF(self._ufont)
        w = fm_v.horizontalAdvance(self._value) + fm_u.horizontalAdvance(self._unit) + 6
        return QSize(int(w), self.height())

    def minimumSizeHint(self) -> QSize:
        return QSize(40, self.height())

    def set_value(self, value: str, unit: str | None = None) -> None:
        if unit is None:
            unit = self._unit
        if value == self._value and unit == self._unit:
            return
        self._value, self._unit = value, unit
        self.update()

    def set_color(self, color) -> None:
        spec = color_spec(color)
        if spec != self._color:
            self._color = spec
            self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        draw_value_unit(p, QRectF(self.rect()), self._value, self._unit,
                        self._vfont, self._ufont, resolve_color(self._color),
                        resolve_color("TEXT_SUB"), self._align)
        p.end()


class ElidedMixin:
    """给 qfluentwidgets 标签加「过长省略 + 悬停提示」。"""

    def _init_elide(self, text: str, mode=Qt.ElideRight) -> None:
        self._full = text
        self._mode = mode
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setMinimumWidth(10)
        self._apply_elide()

    def setText(self, text: str) -> None:  # noqa: N802
        if getattr(self, "_full", None) == text and hasattr(self, "_mode"):
            return
        self._full = text
        if hasattr(self, "_mode"):
            self._apply_elide()
        else:
            super().setText(text)  # type: ignore[misc]

    def fullText(self) -> str:  # noqa: N802
        return self._full

    def _apply_elide(self) -> None:
        w = max(10, self.width())
        shown = self.fontMetrics().elidedText(self._full, self._mode, w)
        QLabel.setText(self, shown)  # type: ignore[arg-type]
        self.setToolTip(self._full if shown != self._full else "")

    def resizeEvent(self, e) -> None:  # noqa: N802
        super().resizeEvent(e)  # type: ignore[misc]
        if hasattr(self, "_mode"):
            self._apply_elide()


class ElidedBodyLabel(ElidedMixin, BodyLabel):
    def __init__(self, text: str = "", parent=None, mode=Qt.ElideRight):
        super().__init__(parent)
        self._init_elide(text, mode)


class ElidedCaptionLabel(ElidedMixin, CaptionLabel):
    def __init__(self, text: str = "", parent=None, mode=Qt.ElideRight):
        super().__init__(parent)
        self._init_elide(text, mode)


class ElidedStrongLabel(ElidedMixin, StrongBodyLabel):
    def __init__(self, text: str = "", parent=None, mode=Qt.ElideRight):
        super().__init__(parent)
        self._init_elide(text, mode)


class Dot(QWidget):
    """小圆点（图例 / 状态），颜色在绘制时解析。"""

    def __init__(self, color: str = "PRIMARY", size: int = 8, parent=None):
        super().__init__(parent)
        self._color = color_spec(color)
        self.setFixedSize(size, size)

    def set_color(self, color) -> None:
        self._color = color_spec(color)
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(Qt.NoPen)
        p.setBrush(resolve_color(self._color))
        p.drawEllipse(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5))
        p.end()


# ---------------------------------------------------------------- 兼容旧接口
def make_card(padding: int = 18, spacing: int = 10) -> tuple[QFrame, QVBoxLayout]:
    """旧接口：返回 (卡片, 内容布局)。现为 Fluent SimpleCardWidget，随主题换色。"""
    frame = SimpleCardWidget()
    frame.setObjectName("Card")
    lay = QVBoxLayout(frame)
    lay.setContentsMargins(padding, padding, padding, padding)
    lay.setSpacing(spacing)
    return frame, lay


def card_header(title: str, hint: str = "", right: QWidget | None = None) -> QWidget:
    box = QWidget()
    lay = QHBoxLayout(box)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(8)
    t = StrongBodyLabel(title)
    lay.addWidget(t)
    if hint:
        h = CaptionLabel(hint)
        h.setTextColor(QColor("#8F9BAD"), QColor("#7D8797"))
        lay.addWidget(h)
    lay.addStretch(1)
    if right is not None:
        lay.addWidget(right)
    box.title_label = t  # type: ignore[attr-defined]
    return box


def info_row(label: str, value: str = "—", strong: bool = False) -> QWidget:
    box = QWidget()
    lay = QHBoxLayout(box)
    lay.setContentsMargins(0, 1, 0, 1)
    lay.setSpacing(12)

    lab = CaptionLabel(label)
    lab.setTextColor(QColor("#6B7280"), QColor("#9AA3B2"))
    lab.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)

    v = ElidedBodyLabel(value, mode=Qt.ElideMiddle)
    v.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
    f = v.font()
    f.setWeight(QFont.Weight.DemiBold if strong else QFont.Weight.Medium)
    v.setFont(f)

    lay.addWidget(lab, 0)
    lay.addWidget(v, 1)
    box.value_label = v  # type: ignore[attr-defined]
    box.label_widget = lab  # type: ignore[attr-defined]
    return box


def badge(text: str, color: str, soft: str) -> QLabel:
    """旧接口：彩色胶囊标签（样式表实现，调用方可自行 setStyleSheet 换色）。"""
    b = QLabel(text)
    b.setStyleSheet(
        f"background:{soft}; color:{color}; border-radius:9px; "
        f"padding:3px 9px; font-weight:600; font-size:11px;"
    )
    return b


def divider() -> QFrame:
    return _Divider()


class _Divider(QFrame):
    def __init__(self):
        super().__init__()
        self.setFixedHeight(1)
        qconfig.themeChanged.connect(self.update)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), resolve_color("BORDER"))
        p.end()


# ---------------------------------------------------------------- 迷你进度条
class MiniBar(QWidget):
    """自绘水平进度条，带可选右侧数值。颜色可传令牌或色值，绘制时按主题解析。"""

    def __init__(self, color: str = "PRIMARY", show_text: bool = False,
                 height: int = 7, parent=None):
        super().__init__(parent)
        self._value = 0.0
        self._color = color_spec(color)
        self._text = show_text
        self._h = height
        self.setMinimumHeight(height + 8)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        if show_text:
            self.setMinimumWidth(110)

    def sizeHint(self) -> QSize:
        return QSize(160, self._h + 8)

    def value(self) -> float:
        return self._value

    def set_value(self, value: float, color: str | None = None) -> None:
        value = max(0.0, min(100.0, float(value)))
        spec = color_spec(color) if color else self._color
        if abs(value - self._value) < 0.2 and spec == self._color:
            return
        self._value = value
        self._color = spec
        self.update()

    def set_color(self, color: str) -> None:
        spec = color_spec(color)
        if spec != self._color:
            self._color = spec
            self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        w, h = self.width(), self.height()
        th = self._h
        y = (h - th) / 2

        text_w = 42 if self._text else 0
        track_w = max(1.0, w - text_w)
        r = th / 2

        p.setPen(Qt.NoPen)
        p.setBrush(resolve_color("TRACK"))
        p.drawRoundedRect(QRectF(0, y, track_w, th), r, r)

        fill_w = track_w * self._value / 100.0
        if fill_w > 0.5:
            p.setBrush(resolve_color(self._color))
            p.drawRoundedRect(QRectF(0, y, max(fill_w, th), th), r, r)

        if self._text:
            p.setPen(resolve_color("TEXT_SUB"))
            p.setFont(num_font(12))
            p.drawText(QRectF(track_w + 4, 0, text_w - 4, h),
                       Qt.AlignRight | Qt.AlignVCenter, f"{self._value:.0f}%")
        p.end()


class KpiTile(QWidget):
    """指标块：圆点 + 小标签 + 大数值 + 说明（Fluent 标签，随主题换色）。"""

    def __init__(self, label: str, accent: str, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)

        head = QHBoxLayout()
        head.setSpacing(6)
        self.dot = Dot(accent, 8)
        lab = CaptionLabel(label)
        lab.setTextColor(QColor("#5B6779"), QColor("#AAB4C3"))
        head.addWidget(self.dot, 0, Qt.AlignVCenter)
        head.addWidget(lab)
        head.addStretch(1)
        lay.addLayout(head)

        self.value = ElidedStrongLabel("—")
        f = num_font(22, QFont.Weight.DemiBold)
        self.value.setFont(f)
        lay.addWidget(self.value)

        self.sub = ElidedCaptionLabel("")
        self.sub.setTextColor(QColor("#8F9BAD"), QColor("#7D8797"))
        lay.addWidget(self.sub)
