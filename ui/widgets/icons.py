"""矢量线性图标：QPainter 自绘，无外部依赖，按需着色。"""
from __future__ import annotations

from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import QIcon, QPixmap, QPainter, QColor, QPen, QPainterPath


def _pixmap(name: str, color: str, size: int) -> QPixmap:
    scale = 2
    pm = QPixmap(size * scale, size * scale)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.scale(scale, scale)

    pen = QPen(QColor(color))
    pen.setWidthF(1.7)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)

    s = size / 24.0
    p.scale(s, s)

    if name == "overview":
        for x, y in ((4, 4), (13, 4), (4, 13), (13, 13)):
            p.drawRoundedRect(QRectF(x, y, 7, 7), 2, 2)
    elif name == "process":
        for y in (6, 12, 18):
            p.drawLine(QPointF(4, y), QPointF(20, y))
            p.drawEllipse(QPointF(7, y), 1.4, 1.4)
    elif name == "clean":
        # 扫帚
        p.drawLine(QPointF(15.5, 4.5), QPointF(10, 11))
        path = QPainterPath()
        path.moveTo(10.5, 10.5)
        path.lineTo(15, 15)
        path.lineTo(9.5, 20)
        path.lineTo(4, 14.5)
        path.closeSubpath()
        p.drawPath(path)
    elif name == "optimize":
        path = QPainterPath()
        path.moveTo(13.5, 3.5)
        path.lineTo(6.5, 13)
        path.lineTo(11.5, 13)
        path.lineTo(10.5, 20.5)
        path.lineTo(17.5, 11)
        path.lineTo(12.5, 11)
        path.closeSubpath()
        p.drawPath(path)
    elif name == "tools":
        p.drawLine(QPointF(6, 18), QPointF(15, 9))
        p.drawEllipse(QPointF(16.5, 7.5), 3.2, 3.2)
        p.drawLine(QPointF(4, 16), QPointF(8, 20))
    elif name == "settings":
        for y in (8, 16):
            p.drawLine(QPointF(4, y), QPointF(20, y))
        p.setBrush(QColor("#00000000"))
        p.drawEllipse(QPointF(9, 8), 2.4, 2.4)
        p.drawEllipse(QPointF(15, 16), 2.4, 2.4)
    elif name == "pause":
        p.drawLine(QPointF(9, 6), QPointF(9, 18))
        p.drawLine(QPointF(15, 6), QPointF(15, 18))
    elif name == "play":
        path = QPainterPath()
        path.moveTo(8, 5)
        path.lineTo(19, 12)
        path.lineTo(8, 19)
        path.closeSubpath()
        p.setBrush(QColor(color))
        p.drawPath(path)
    elif name == "bolt":
        path = QPainterPath()
        path.moveTo(13.5, 3.5)
        path.lineTo(6.5, 13)
        path.lineTo(11.5, 13)
        path.lineTo(10.5, 20.5)
        path.lineTo(17.5, 11)
        path.lineTo(12.5, 11)
        path.closeSubpath()
        p.drawPath(path)

    p.end()
    return pm


def make_icon(name: str, color: str = "#93A0B5", size: int = 24) -> QIcon:
    return QIcon(_pixmap(name, color, size))
