"""后台采集线程：分级采样降低开销。

CPU/内存每轮采集；GPU 每 2 轮；磁盘每 3 轮；系统信息每 10 轮。
未采集项沿用上一轮结果，保证每次发射的数据结构完整。

后台模式（窗口与浮窗都不可见时）：间隔拉长到至少 5 秒，跳过 GPU 与系统信息，
磁盘每 6 轮一次——只保留托盘提示、告警、自动清理和历史记录所需的数据。
"""
from __future__ import annotations
import time

from PySide6.QtCore import QThread, Signal

from core import sys_stats, gpu_stats


class StatsPoller(QThread):
    stats_ready = Signal(object)

    def __init__(self, interval_ms: int = 1500, parent=None):
        super().__init__(parent)
        self._interval = max(500, int(interval_ms))
        self._running = True
        self._last: dict = {}
        self._background = False

    def set_background(self, on: bool) -> None:
        self._background = bool(on)

    def set_interval(self, ms: int) -> None:
        self._interval = max(500, int(ms))

    def stop(self) -> None:
        self._running = False
        self.requestInterruption()

    def run(self) -> None:
        tick = 0
        last_record = 0.0
        # 首次预热：建立 CPU 采样基线
        try:
            sys_stats.collect_cpu()
        except Exception:
            pass

        while self._running and not self.isInterruptionRequested():
            try:
                data = dict(self._last)
                data["cpu"] = sys_stats.collect_cpu()
                data["mem"] = sys_stats.collect_memory()
                data["io"] = sys_stats.collect_io()

                bg = self._background
                if (not bg and tick % 2 == 0) or "gpu" not in data:
                    data["gpu"] = gpu_stats.collect_gpu()
                if tick % (6 if bg else 3) == 0 or "disks" not in data:
                    data["disks"] = sys_stats.collect_disks()
                if (not bg and tick % 10 == 0) or "sys" not in data:
                    data["sys"] = sys_stats.collect_system_info()

                self._last = data
                self.stats_ready.emit(data)
                if time.monotonic()-last_record >= 15:
                    from core.records import record_sample
                    try:
                        record_sample(data)
                        last_record = time.monotonic()
                    except (OSError, __import__('sqlite3').Error):
                        pass
            except Exception:
                pass

            tick += 1
            slept = 0
            bg = self._background
            interval = max(self._interval * 3, 5000) if bg else self._interval
            # 模式切换（如从托盘唤出窗口）时立即结束等待，界面马上拿到新数据
            while slept < interval and self._running and self._background == bg:
                self.msleep(100)
                slept += 100
