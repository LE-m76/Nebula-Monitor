"""设备页与后台电量提醒共用一次 Windows 查询，结果只保存在本次会话。"""
from datetime import datetime
from threading import Event
import time

from PySide6.QtCore import QObject, QTimer, Signal

from ui.common import TaskWorker


def device_key(row):
    return row.get("container") or row.get("address") or row.get("device_id") or row.get("name") or ""


def known_level(row):
    value = row.get("battery")
    if row.get("connected") is True and type(value) in (int, float) and 0 <= value <= 100:
        return int(value)
    return None


class BluetoothMonitor(QObject):
    started = Signal()
    updated = Signal(list)
    failed = Signal(str)
    alert = Signal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.timer = QTimer(self)
        self.timer.setInterval(300_000)
        self.timer.timeout.connect(self.refresh_if_stale)
        self.rows = None
        self.timestamp = 0.0
        self.seen_at = ""
        self.threshold = 20
        self._warned = set()
        self._worker = None
        self._stop = Event()

    @property
    def busy(self):
        return self._worker is not None

    def configure(self, enabled, threshold):
        changed = threshold != self.threshold
        self.threshold = threshold
        if not enabled:
            self.timer.stop()
            self._warned.clear()
        elif not self.timer.isActive() or changed:
            self.timer.start()
            if self.rows is None or time.monotonic() - self.timestamp >= 30:
                self.refresh()
            else:
                self._check_levels()

    def refresh_if_stale(self):
        # 设备页与托盘定时器可能在几秒内先后触发；手动刷新始终立即执行。
        if self.rows is None or time.monotonic() - self.timestamp >= 20:
            self.refresh()

    def refresh(self):
        if self.busy or self._stop.is_set():
            return
        from core.windows_tools import bluetooth_devices
        worker = TaskWorker(bluetooth_devices, parent=self, cancel=self._stop)
        self._worker = worker
        self.started.emit()
        worker.done.connect(self._loaded)
        worker.failed.connect(self._failed)
        worker.finished.connect(self._finished)
        worker.start()

    def _finished(self):
        self._worker.deleteLater()
        self._worker = None

    def _failed(self, message):
        if not self._stop.is_set():
            self.failed.emit(message)

    def _loaded(self, rows):
        if self._stop.is_set():
            return
        self.rows = list(rows or [])
        self.timestamp = time.monotonic()
        self.seen_at = datetime.now().strftime("%H:%M:%S")
        self.updated.emit(self.rows)
        if self.timer.isActive():
            self._check_levels()

    def _check_levels(self):
        low = []
        self._warned.intersection_update(device_key(row) for row in self.rows)
        for row in self.rows:
            key = device_key(row)
            level = known_level(row)
            if not key or level is None:
                continue
            if level >= self.threshold + 5:
                self._warned.discard(key)
            if level <= self.threshold and key not in self._warned:
                self._warned.add(key)
                low.append(f"{row.get('name') or '蓝牙设备'} 剩余 {level}%")
        if low:
            self.alert.emit("，".join(low))

    def shutdown(self):
        self.timer.stop()
        self._stop.set()
