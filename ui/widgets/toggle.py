"""自绘开关：带滑块与过渡动画，替代缺少指示器的 QSS 复选框。"""
from __future__ import annotations

from PySide6.QtCore import Qt, QRectF, QPropertyAnimation, Property, QEasingCurve
from PySide6.QtGui import QPainter, QColor, QPen
from PySide6.QtWidgets import QAbstractButton

from ui import theme
from .components import color_spec, resolve_color


class ToggleSwitch(QAbstractButton):
    def __init__(self, parent=None, accent: str | None = None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(40, 22)
        self._accent = color_spec(accent) if accent else "PRIMARY"
        self._pos = 0.0
        self._anim = QPropertyAnimation(self, b"knob", self)
        self._anim.setDuration(130)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self.toggled.connect(self._animate)

    def set_accent(self, hex_color: str) -> None:
        self._accent = color_spec(hex_color)
        self.update()

    def get_knob(self) -> float:
        return self._pos

    def set_knob(self, value: float) -> None:
        self._pos = value
        self.update()

    knob = Property(float, get_knob, set_knob)

    def _animate(self, checked: bool) -> None:
        self._anim.stop()
        self._anim.setStartValue(self._pos)
        self._anim.setEndValue(1.0 if checked else 0.0)
        self._anim.start()

    def setChecked(self, checked: bool) -> None:  # noqa: N802
        super().setChecked(checked)
        if not self._anim.state():
            self._pos = 1.0 if checked else 0.0
            self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        w, h = self.width(), self.height()
        r = h / 2

        off = resolve_color("BORDER_STRONG")
        on = resolve_color(self._accent)
        track = QColor(
            int(off.red() + (on.red() - off.red()) * self._pos),
            int(off.green() + (on.green() - off.green()) * self._pos),
            int(off.blue() + (on.blue() - off.blue()) * self._pos),
        )
        p.setPen(Qt.NoPen)
        p.setBrush(track)
        p.drawRoundedRect(QRectF(0, 0, w, h), r, r)

        knob_d = h - 6
        x = 3 + (w - knob_d - 6) * self._pos
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(QRectF(x, 3, knob_d, knob_d))

        if self.isEnabled() is False:
            p.setBrush(resolve_color("CARD", 130))
            p.drawRoundedRect(QRectF(0, 0, w, h), r, r)
        p.end()
