"""Small desktop windows with explicit lifetime and reversible OS integration."""
import ctypes
import time
from PySide6.QtCore import Qt, QTimer, QPoint, Signal, QRect
from PySide6.QtGui import QColor, QPainter, QPen, QCursor, QKeySequence, QShortcut
from PySide6.QtWidgets import QWidget, QApplication, QHBoxLayout, QMenu
from qfluentwidgets import BodyLabel, PushButton, isDarkTheme
from core.sys_stats import fmt_rate


class FloatingMonitor(QWidget):
    navigate = Signal(str)

    def __init__(self):
        super().__init__(None,Qt.Tool|Qt.FramelessWindowHint|Qt.WindowStaysOnTopHint)
        self.setObjectName('floatingMonitor')
        self.setWindowTitle('Nebula Monitor 悬浮窗')
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowOpacity(.94)
        self.resize(290,64)
        self.text = BodyLabel('等待监控数据…',self)
        self.text.setGeometry(14,10,262,44)
        self.text.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._drag = None

    def update_data(self,data):
        io = data.get('io')
        self.text.setText(f'CPU {data["cpu"].percent:.0f}%　内存 {data["mem"].percent:.0f}%\n'
                          f'↓ {fmt_rate(getattr(io,"net_down_bps",0))}　↑ {fmt_rate(getattr(io,"net_up_bps",0))}')
        self.update()

    def paintEvent(self,e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor('#48566A' if isDarkTheme() else '#CBD5E1'),1))
        p.setBrush(QColor('#202832' if isDarkTheme() else '#F8FAFC'))
        p.drawRoundedRect(self.rect().adjusted(1,1,-1,-1),12,12)

    def mousePressEvent(self,e):
        if e.button()==Qt.LeftButton:
            self._drag = e.globalPosition().toPoint()-self.pos()

    def mouseMoveEvent(self,e):
        if self._drag is not None and e.buttons() & Qt.LeftButton:
            self.move(e.globalPosition().toPoint()-self._drag)

    def mouseReleaseEvent(self,e):
        self._drag = None

    def mouseDoubleClickEvent(self,e):
        self.navigate.emit('network')

    def contextMenuEvent(self,e):
        menu = QMenu(self)
        menu.addAction('查看网络',lambda:self.navigate.emit('network'))
        for value in (60,80,100):
            menu.addAction(f'不透明度 {value}%',lambda v=value:self.setWindowOpacity(v/100))
        menu.addAction('关闭悬浮窗',self.close)
        menu.exec(e.globalPos())


class ColorPicker(QWidget):
    picked = Signal(str,str)

    def __init__(self):
        super().__init__(None,Qt.Tool|Qt.FramelessWindowHint|Qt.WindowStaysOnTopHint)
        self.screen = QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
        self.capture = self.screen.grabWindow(0)
        self.setGeometry(self.screen.geometry())
        self.setCursor(Qt.CrossCursor)
        self.setMouseTracking(True)
        self.point = QPoint(0,0)
        QShortcut(QKeySequence('Escape'),self,activated=self.close)

    def paintEvent(self,e):
        p = QPainter(self)
        p.drawPixmap(self.rect(),self.capture)
        p.setPen(QPen(QColor('white'),1))
        p.drawEllipse(self.point,9,9)
        p.fillRect(QRect(12,12,320,34),QColor('#202832'))
        p.setPen(QColor('white'))
        p.drawText(QRect(24,12,300,34),Qt.AlignVCenter,'点击取色 · Esc 取消 · 当前屏幕')

    def mouseMoveEvent(self,e):
        self.point = e.position().toPoint()
        self.update()

    def mousePressEvent(self,e):
        if e.button()!=Qt.LeftButton:
            self.close()
            return
        image = self.capture.toImage()
        x = min(image.width()-1,int(e.position().x()*image.width()/self.width()))
        y = min(image.height()-1,int(e.position().y()*image.height()/self.height()))
        color = image.pixelColor(x,y)
        self.picked.emit(color.name().upper(),f'{color.red()}, {color.green()}, {color.blue()}')
        self.close()


class TopmostHotkey(QWidget):
    changed = Signal(str)

    def __init__(self):
        super().__init__()
        self.enabled = False
        self.targets = set()
        self.hotkey_id = 0x4E42
        self.user = ctypes.windll.user32
        self.user.RegisterHotKey.argtypes = [ctypes.c_void_p,ctypes.c_int,ctypes.c_uint,ctypes.c_uint]
        self.user.UnregisterHotKey.argtypes = [ctypes.c_void_p,ctypes.c_int]
        self.user.GetForegroundWindow.restype = ctypes.c_void_p
        self.user.GetWindowLongW.argtypes = [ctypes.c_void_p,ctypes.c_int]
        self.user.SetWindowPos.argtypes = [ctypes.c_void_p,ctypes.c_void_p,ctypes.c_int,ctypes.c_int,ctypes.c_int,ctypes.c_int,ctypes.c_uint]
        self.user.IsWindow.argtypes = [ctypes.c_void_p]

    def enable(self,on):
        if on and not self.enabled:
            if not self.user.RegisterHotKey(int(self.winId()),self.hotkey_id,0x4003,0x54):
                raise RuntimeError('Ctrl+Alt+T 已被其他程序占用')
            self.enabled = True
        elif not on and self.enabled:
            self.user.UnregisterHotKey(int(self.winId()),self.hotkey_id)
            self.enabled = False

    def nativeEvent(self,event_type,message):
        from ctypes import wintypes
        msg = wintypes.MSG.from_address(int(message))
        if msg.message==0x0312 and msg.wParam==self.hotkey_id:
            hwnd = self.user.GetForegroundWindow()
            if hwnd:
                on = bool(self.user.GetWindowLongW(hwnd,-20)&8)
                self.user.SetWindowPos(hwnd,ctypes.c_void_p(-2 if on else -1),0,0,0,0,0x13)
                if on:
                    self.targets.discard(hwnd)
                else:
                    self.targets.add(hwnd)
                self.changed.emit('已取消窗口置顶' if on else '已置顶当前窗口')
            return True,0
        return super().nativeEvent(event_type,message)

    def shutdown(self):
        self.enable(False)
        for hwnd in self.targets:
            if self.user.IsWindow(ctypes.c_void_p(hwnd)):
                self.user.SetWindowPos(hwnd,ctypes.c_void_p(-2),0,0,0,0,0x13)
        self.targets.clear()
