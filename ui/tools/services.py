"""有状态的后台小服务：保持唤醒、倒计时提醒。

它们属于实用工具页（而不是某个详情视图），因此离开详情视图后仍然生效，
磁贴上的状态胶囊也能实时显示。计时器只在计时进行中运行。
"""
from __future__ import annotations

import ctypes
import time
from datetime import datetime, timedelta

from PySide6.QtCore import QObject, QTimer, Signal

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002


def fmt_clock(seconds: float) -> str:
    s = max(0, int(round(seconds)))
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def fmt_left_short(seconds: float) -> str:
    """磁贴胶囊用的简短剩余时间：「剩 23 分」「剩 1 小时 5 分」「剩 40 秒」。"""
    s = max(0, int(seconds))
    if s < 60:
        return f"剩 {s} 秒"
    m = (s + 59) // 60
    if m < 60:
        return f"剩 {m} 分"
    h, m = divmod(m, 60)
    return f"剩 {h} 小时 {m} 分" if m else f"剩 {h} 小时"


class AwakeService(QObject):
    """调用 SetThreadExecutionState 阻止系统休眠；到期、停止或退出时恢复。"""

    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.until = 0.0          # monotonic 截止；inf 表示直到手动停止
        self.total = 0.0
        self.display = False
        self.ends_at: datetime | None = None
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)

    @property
    def active(self) -> bool:
        return self.until > 0

    def remaining(self) -> float:
        if not self.active:
            return 0.0
        return float("inf") if self.until == float("inf") else max(0.0, self.until - time.monotonic())

    def _apply(self, flags: int) -> bool:  # 测试时可替换
        return bool(ctypes.windll.kernel32.SetThreadExecutionState(flags))

    def start(self, seconds: float, display: bool) -> None:
        """seconds <= 0 表示直到手动停止。"""
        flags = ES_CONTINUOUS | ES_SYSTEM_REQUIRED | (ES_DISPLAY_REQUIRED if display else 0)
        if not self._apply(flags):
            raise RuntimeError("无法设置保持唤醒")
        self.display = display
        if seconds > 0:
            self.total = float(seconds)
            self.until = time.monotonic() + seconds
            self.ends_at = datetime.now() + timedelta(seconds=seconds)
            self._timer.start()
        else:
            self.total = 0.0
            self.until = float("inf")
            self.ends_at = None
            self._timer.stop()
        self.changed.emit()

    def stop(self) -> None:
        was = self.active
        self._timer.stop()
        self.until = 0.0
        self.ends_at = None
        if was:
            self._apply(ES_CONTINUOUS)
            self.changed.emit()

    def _tick(self) -> None:
        if self.active and self.remaining() <= 0:
            self.stop()
        else:
            self.changed.emit()


class ReminderService(QObject):
    """倒计时 / 重复提醒。到点发出 ``fired(text)``；程序退出后不再计时。"""

    changed = Signal()
    fired = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.until = 0.0
        self.total = 0.0
        self.repeat = False
        self.text = ""
        self.count = 0
        self.paused_left = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)

    @property
    def active(self) -> bool:
        return self.until > 0 or self.paused_left > 0

    @property
    def paused(self) -> bool:
        return self.paused_left > 0

    def remaining(self) -> float:
        if self.paused_left:
            return self.paused_left
        return max(0.0, self.until - time.monotonic()) if self.until else 0.0

    def start(self, seconds: float, text: str, repeat: bool) -> None:
        self.total = float(seconds)
        self.until = time.monotonic() + seconds
        self.text = text
        self.repeat = repeat
        self.count = 0
        self.paused_left = 0.0
        self._timer.start()
        self.changed.emit()

    def pause(self) -> None:
        if self.until:
            self.paused_left = max(1.0, self.until - time.monotonic())
            self.until = 0.0
            self._timer.stop()
            self.changed.emit()

    def resume(self) -> None:
        if self.paused_left:
            self.until = time.monotonic() + self.paused_left
            self.paused_left = 0.0
            self._timer.start()
            self.changed.emit()

    def stop(self) -> None:
        self._timer.stop()
        self.until = 0.0
        self.paused_left = 0.0
        self.changed.emit()

    def _tick(self) -> None:
        if self.until and time.monotonic() >= self.until:
            self.count += 1
            self.fired.emit(self.text or "倒计时结束")
            if self.repeat:
                self.until = time.monotonic() + self.total
            else:
                self.until = 0.0
                self._timer.stop()
        self.changed.emit()
