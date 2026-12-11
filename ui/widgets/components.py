"""通用组件：卡片、卡片头、信息行、徽标、自绘迷你进度条、KPI 指标块。

自绘进度条避免了每次刷新 setStyleSheet 带来的样式重解析，是流畅度的关键。
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QPainter, QColor, QPen
from PySide6.QtWidgets import (
    QFrame, QLabel, QVBoxLayout, QHBoxLayout, QWidget, QSizePolicy,
)

from ui import theme


def make_card(padding: int = 18, spacing: int = 10) -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame()
    frame.setObjectName("Card")
    lay = QVBoxLayout(frame)
    lay.setContentsMargins(padding, padding, padding, padding)
    lay.setSpacing(spacing)
    return frame, lay


def card_header(title: str, hint: str = "", right: QWidget | None = None) -> QWidget:
    box = QWidget()
    box.setStyleSheet("background: transparent;")
    lay = QHBoxLayout(box)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(8)

    t = QLabel(title)
    t.setObjectName("CardTitle")
    lay.addWidget(t)
    if hint:
        h = QLabel(hint)
        h.setObjectName("CardHint")
        lay.addWidget(h)
    lay.addStretch(1)
    if right is not None:
        lay.addWidget(right)
    return box


def info_row(label: str, value: str = "—", strong: bool = False) -> QWidget:
    box = QWidget()
    box.setStyleSheet("background: transparent;")
    lay = QHBoxLayout(box)
    lay.setContentsMargins(0, 1, 0, 1)
    lay.setSpacing(6)

    l = QLabel(label)
    l.setObjectName("Muted")
    l.setStyleSheet("background: transparent; font-size: 12px;")
    l.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)

    v = QLabel(value)
    v.setStyleSheet(
        "background: transparent; font-size: 12px; "
        + ("font-weight: 700;" if strong else "font-weight: 600;")
    )
    v.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
    v.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
    v.setMinimumWidth(0)

    lay.addWidget(l, 0)
    lay.addWidget(v, 1)
    box.value_label = v  # type: ignore[attr-defined]
    box.label_widget = l  # type: ignore[attr-defined]
    return box


def badge(text: str, color: str, soft: str) -> QLabel:
    b = QLabel(text)
    b.setStyleSheet(
        f"background:{soft}; color:{color}; border-radius:9px; "
        f"padding:3px 9px; font-weight:700; font-size:11px;"
    )
    return b


class MiniBar(QWidget):
    """自绘水平进度条，带可选右侧数值。"""

    def __init__(self, color: str = theme.PRIMARY, show_text: bool = False,
                 height: int = 7, parent=None):
        super().__init__(parent)
        self._value = 0.0
        self._color = color
        self._text = show_text
        self._h = height
        self.setMinimumHeight(height + 8)
        if show_text:
            self.setMinimumWidth(110)

    def set_value(self, value: float, color: str | None = None) -> None:
        value = max(0.0, min(100.0, float(value)))
        if abs(value - self._value) < 0.2 and color is None:
            return
        self._value = value
        if color:
            self._color = color
        self.update()

    def set_color(self, color: str) -> None:
        self._color = color

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        w, h = self.width(), self.height()
        th = self._h
        y = (h - th) / 2

        text_w = 40 if self._text else 0
        track_w = max(1.0, w - text_w)

        p.setPen(Qt.NoPen)
        p.setBrush(QColor(theme.TRACK))
        p.drawRoundedRect(QRectF(0, y, track_w, th), th / 2, th / 2)

        fill_w = track_w * self._value / 100.0
        if fill_w > 0.5:
            p.setBrush(QColor(self._color))
            p.drawRoundedRect(QRectF(0, y, max(fill_w, th), th), th / 2, th / 2)

        if self._text:
            p.setPen(QPen(QColor(theme.TEXT_SUB)))
            f = p.font()
            f.setPointSizeF(8.6)
            p.setFont(f)
            p.drawText(
                QRectF(track_w + 6, 0, text_w - 6, h),
                Qt.AlignRight | Qt.AlignVCenter,
                f"{self._value:.0f}%",
            )
        p.end()


class KpiTile(QWidget):
    """顶部指标块：小标签 + 大数值 + 说明。"""

    def __init__(self, label: str, accent: str, parent=None):
        super().__init__(parent)
        self._accent = accent
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(3)

        head = QHBoxLayout()
        head.setSpacing(6)
        dot = QLabel("●")
        dot.setStyleSheet(
            f"color:{accent}; font-size:9px; background:transparent;"
        )
        lab = QLabel(label)
        lab.setObjectName("KpiLabel")
        lab.setStyleSheet("background: transparent;")
        head.addWidget(dot)
        head.addWidget(lab)
        head.addStretch(1)
        lay.addLayout(head)

        self.value = QLabel("—")
        self.value.setObjectName("KpiValue")
        self.value.setStyleSheet("background: transparent;")
        lay.addWidget(self.value)

        self.sub = QLabel("")
        self.sub.setObjectName("Faint")
        self.sub.setStyleSheet("background: transparent;")
        lay.addWidget(self.sub)


def divider() -> QFrame:
    line = QFrame()
    line.setObjectName("HLine")
    line.setFixedHeight(1)
    return line
