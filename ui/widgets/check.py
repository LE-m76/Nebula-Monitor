"""自绘复选框：方形圆角 + 白色对勾，列表里比系统控件更清晰。"""
from __future__ import annotations

from PySide6.QtCore import Qt, QRectF, QPointF
from PySide6.QtGui import QPainter, QColor, QPen, QFont
from PySide6.QtWidgets import QAbstractButton

from ui import theme


class CheckMark(QAbstractButton):
    def __init__(self, text: str = "", parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setText(text)
        self.setMinimumHeight(26)
        self._box = 17
        self._danger = False

    def set_danger(self, danger: bool) -> None:
        self._danger = danger
        self.update()

    def sizeHint(self):
        from PySide6.QtCore import QSize
        fm = self.fontMetrics()
        return QSize(fm.horizontalAdvance(self.text()) + self._box + 12, 26)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        b = self._box
        y = (self.height() - b) / 2

        accent = QColor(theme.RED if self._danger else theme.PRIMARY)
        if self.isChecked():
            p.setPen(Qt.NoPen)
            p.setBrush(accent)
            p.drawRoundedRect(QRectF(0, y, b, b), 5, 5)
            pen = QPen(QColor("#FFFFFF"), 2.0)
            pen.setCapStyle(Qt.RoundCap)
            pen.setJoinStyle(Qt.RoundJoin)
            p.setPen(pen)
            p.drawPolyline([
                QPointF(b * 0.26, y + b * 0.52),
                QPointF(b * 0.44, y + b * 0.70),
                QPointF(b * 0.75, y + b * 0.32),
            ])
        else:
            p.setPen(QPen(QColor(theme.BORDER_STRONG), 1.4))
            p.setBrush(QColor(theme.CARD))
            p.drawRoundedRect(QRectF(0.7, y + 0.7, b - 1.4, b - 1.4), 5, 5)

        if not self.isEnabled():
            p.setPen(QColor(theme.TEXT_FAINT))
        elif self._danger:
            p.setPen(QColor(theme.RED))
        else:
            p.setPen(QColor(theme.TEXT))

        f = QFont(self.font())
        f.setPointSizeF(9.3)
        p.setFont(f)
        p.drawText(
            QRectF(b + 9, 0, self.width() - b - 9, self.height()),
            Qt.AlignLeft | Qt.AlignVCenter,
            self.text(),
        )
        p.end()
