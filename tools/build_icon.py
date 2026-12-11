"""生成应用图标：现代星云/监控标记，导出多尺寸 ICO 与 PNG。

运行：python tools/build_icon.py
产物：assets/app.ico、assets/app.png
"""
from __future__ import annotations

import math
import os

from PySide6.QtCore import Qt, QPointF, QRectF, QBuffer
from PySide6.QtGui import (
    QPixmap, QPainter, QColor, QBrush, QPen, QLinearGradient, QRadialGradient,
    QPainterPath,
)
from PySide6.QtGui import QImage


def render(size: int) -> QImage:
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing, True)

    s = size
    # 圆角方形底（渐变蓝紫）
    radius = s * 0.22
    grad = QLinearGradient(0, 0, s, s)
    grad.setColorAt(0, QColor("#3B82F6"))
    grad.setColorAt(1, QColor("#6D5EF6"))
    p.setBrush(QBrush(grad))
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(QRectF(s * 0.04, s * 0.04, s * 0.92, s * 0.92), radius, radius)

    # 轨道环（白色半透明）
    cx = cy = s / 2
    ring_pen = QPen(QColor(255, 255, 255, 200))
    ring_pen.setWidthF(s * 0.055)
    ring_pen.setCapStyle(Qt.RoundCap)
    p.setPen(ring_pen)
    # 约 270 度的弧
    rect = QRectF(s * 0.22, s * 0.22, s * 0.56, s * 0.56)
    p.drawArc(rect, 210 * 16, 300 * 16)

    # 中心实心点
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(QColor("white")))
    d = s * 0.20
    p.drawEllipse(QPointF(cx, cy), d / 2, d / 2)

    # 轨道末端小圆点
    angle = math.radians(210 + 300)
    r = s * 0.28
    ex = cx + r * math.cos(angle)
    ey = cy - r * math.sin(angle)
    p.setBrush(QBrush(QColor("#DBEAFE")))
    ed = s * 0.13
    p.drawEllipse(QPointF(ex, ey), ed / 2, ed / 2)

    p.end()
    return img


def main() -> None:
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    assets = os.path.join(root, "assets")
    os.makedirs(assets, exist_ok=True)

    sizes = [16, 24, 32, 48, 64, 128, 256]
    images = []
    for sz in sizes:
        images.append(render(sz))

    # 保存 256 PNG
    images[-1].save(os.path.join(assets, "app.png"))

    # ICO（多尺寸）
    ico_path = os.path.join(assets, "app.ico")
    try:
        from io import BytesIO
        from PIL import Image

        pil_images = []
        for img in images:
            buf = QBuffer()
            buf.open(QBuffer.ReadWrite)
            img.save(buf, "PNG")
            pil_images.append(Image.open(BytesIO(bytes(buf.data()))).convert("RGBA"))
        target_sizes = [(im.width, im.height) for im in pil_images]
        pil_images[-1].save(ico_path, format="ICO", sizes=target_sizes)
        print("multi-size ico via PIL")
    except ImportError:
        images[-1].save(ico_path, format="ICO")
        print("PIL not available, single-size ICO")

    print("saved:", ico_path)


if __name__ == "__main__":
    main()
