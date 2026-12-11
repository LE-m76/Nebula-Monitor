"""Draw Nebula N/pulse mark as vector geometry and export multi-size ICO."""
import os
from io import BytesIO
from PySide6.QtCore import Qt, QRectF, QPointF, QBuffer, QIODevice
from PySide6.QtGui import QImage, QPainter, QPainterPath, QColor, QPen, QLinearGradient


def render(size):
    image = QImage(size,size,QImage.Format_ARGB32)
    image.fill(Qt.transparent)
    p = QPainter(image)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(size/256,size/256)
    p.setPen(Qt.NoPen)
    gradient = QLinearGradient(24,20,222,242)
    gradient.setColorAt(0,QColor('#2563EB'))
    gradient.setColorAt(1,QColor('#123B9C'))
    p.setBrush(gradient)
    p.drawRoundedRect(QRectF(8,8,240,240),56,56)
    p.setPen(QPen(QColor('#FFFFFF'),24,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
    path = QPainterPath(QPointF(67,181))
    path.lineTo(67,82)
    path.cubicTo(67,72,72,70,79,80)
    path.lineTo(166,174)
    path.cubicTo(174,184,180,182,180,170)
    path.lineTo(180,95)
    p.drawPath(path)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor('#67E8F9'))
    p.drawEllipse(QPointF(180,69),13,13)
    p.end()
    return image


def main():
    from PIL import Image
    assets = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),'assets')
    os.makedirs(assets,exist_ok=True)
    render(512).save(os.path.join(assets,'app.png'))
    buf = QBuffer()
    buf.open(QIODevice.ReadWrite)
    render(1024).save(buf,'PNG')
    with Image.open(BytesIO(bytes(buf.data()))) as image:
        image.save(os.path.join(assets,'app.ico'),sizes=[(s,s) for s in (16,20,24,32,40,48,64,128,256)])
    print('Saved app.png and multi-size app.ico')


if __name__=='__main__':
    main()
