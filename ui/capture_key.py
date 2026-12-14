"""用独立、隐藏的窗口接收已获授权的 Windows 全局快捷键。"""
import ctypes
from ctypes import wintypes

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget


class CaptureKey(QWidget):
    activated = Signal()
    KEY_ID = 0x4E51

    def __init__(self):
        super().__init__()
        self._handle = None
        self._user = ctypes.WinDLL("user32", use_last_error=True)
        self._user.RegisterHotKey.argtypes = [
            wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
        self._user.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]

    def register(self):
        if not self._handle:
            handle = int(self.winId())
            # MOD_NOREPEAT | MOD_CONTROL | MOD_ALT
            if not self._user.RegisterHotKey(handle, self.KEY_ID, 0x4003, ord("Q")):
                return False
            self._handle = handle
        return True

    def release(self):
        if self._handle:
            self._user.UnregisterHotKey(self._handle, self.KEY_ID)
            self._handle = None

    def nativeEvent(self, event_type, message):
        msg = wintypes.MSG.from_address(int(message))
        if msg.message == 0x0312 and msg.wParam == self.KEY_ID and self._handle:
            self.activated.emit()
            return True, 0
        return super().nativeEvent(event_type, message)
