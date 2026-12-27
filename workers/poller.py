"""后台采集线程：分级采样降低开销。

CPU/内存每轮采集；GPU 每 2 轮；磁盘每 3 轮；系统信息每 10 轮。
未采集项沿用上一轮结果，保证每次发射的数据结构完整。

后台模式（窗口与浮窗都不可见时）：间隔拉长到至少 5 秒，跳过 GPU 与系统信息，
磁盘每 6 轮一次——只保留托盘提示、告警、自动清理和历史记录所需的数据。
"""
from __future__ import annotations
import logging
import time
from threading import Event

from PySide6.QtCore import QThread, Signal

from core import sys_stats, gpu_stats

_log = logging.getLogger(__name__)


class StatsPoller(QThread):
    stats_ready = Signal(object)

    def __init__(self, interval_ms: int = 1500, parent=None):
        super().__init__(parent)
        self._interval = max(500, int(interval_ms))
        self._running = True
        self._last: dict = {}
        self._background = False
        self.pause_hidden_pages = True
        self._paused = False
        self._wake = Event()
        self._refresh = Event()

    def set_background(self, on: bool) -> None:
        if self._background != bool(on):
            self._background = bool(on)
            self._wake.set()

    def set_paused(self, paused: bool) -> None:
        """手动暂停时停止采集和写入历史。托盘后台模式仍按低频采集。"""
        if self._paused != bool(paused):
            self._paused = bool(paused)
            self._wake.set()

    def set_interval(self, ms: int) -> None:
        interval = max(500, int(ms))
        if self._interval != interval:
            self._interval = interval
            self._wake.set()

    def refresh(self) -> None:
        if self._running and not self._paused:
            self._refresh.set()
            self._wake.set()

    def stop(self) -> None:
        self._running = False
        self.requestInterruption()
        self._wake.set()

    def _collect(self, tick: int, bg: bool) -> dict:
        data = self._last.copy()
        lightweight = bg and self.pause_hidden_pages
        data["lightweight"] = lightweight
        if lightweight:
            # 托盘不显示 GPU，历史也不能误用最后一次前台读数。
            data["gpu"] = None
        elif tick % 2 == 0 or "gpu" not in data:
            try:
                data["gpu"] = gpu_stats.collect_gpu()
            except Exception:
                data["gpu"] = None
                _log.debug("读取显卡失败", exc_info=True)
        if tick % (6 if bg else 3) == 0 or "disks" not in data:
            try:
                data["disks"] = sys_stats.collect_disks()
            except Exception:
                # 设备枚举失败不应中断其余监控项。
                data.setdefault("disks", [])
                _log.debug("读取磁盘失败", exc_info=True)
        if not lightweight and (tick % 10 == 0 or "sys" not in data):
            try:
                data["sys"] = sys_stats.collect_system_info()
            except Exception:
                data.setdefault("sys", None)
                _log.debug("读取系统信息失败", exc_info=True)
        # 差分计数器放在慢查询之后，网络页可直接复用刚取得的快照。
        data["cpu"] = sys_stats.collect_cpu(detailed=not lightweight)
        data["mem"] = sys_stats.collect_memory()
        data["io"] = sys_stats.collect_io()
        return data

    def run(self) -> None:
        try:
            self._poll()
        finally:
            gpu_stats.shutdown()

    def _poll(self) -> None:
        tick = 0
        last_record = float("-inf")
        was_background = False
        prime = True
        while True:
            # 先清事件再读取状态，避免漏掉刚刚到达的停止或设置变更。
            self._wake.clear()
            if not self._running or self.isInterruptionRequested():
                return
            if self._paused:
                self._wake.wait()
                prime = True
                continue
            bg = self._background
            interval = self._interval
            if bg:
                interval = max(interval * 3, 5000)
            if prime or (was_background and not bg) or self._refresh.is_set():
                self._refresh.clear()
                tick = 0
            was_background = bg
            started = time.monotonic()
            try:
                if prime:
                    sys_stats.prime_counters()
                    prime = False
                data = self._collect(tick, bg)
                if not self._running or self._paused:
                    continue
                self._last = data
                self.stats_ready.emit(data)
                if time.monotonic() - last_record >= 15:
                    from core.records import record_sample
                    last_record = time.monotonic()
                    record_sample(data)
            except Exception:
                _log.debug("采集或写入历史失败", exc_info=True)
            tick += 1
            # 每轮只等待一次，设置变化或退出立即唤醒。慢采样后留出喘息时间。
            elapsed = time.monotonic() - started
            self._wake.wait(max(.1, interval / 1000 - elapsed))
