"""进程列表：按 CPU / 内存排序的 Top 进程。"""
from __future__ import annotations

from dataclasses import dataclass

import psutil


@dataclass(slots=True)
class ProcessRow:
    pid: int
    name: str
    cpu_percent: float
    memory_bytes: int
    memory_str: str
    path: str = ""
    started: float | None = None


def list_processes(sort_by: str = "memory", limit: int | None = 20, *,
                   include_path: bool = False, include_start: bool = False) -> list[ProcessRow]:
    """按占用降序返回进程。limit=None 取全部，路径随同一轮快照按需采集。"""
    rows: list[ProcessRow] = []
    # 注意：不要在这里调用 psutil.cpu_percent()——它会重置采集线程共用的
    # 整机 / 每核 CPU 基线。进程级 cpu_percent 由 process_iter 缓存的对象各自计算。
    cores = psutil.cpu_count(logical=True) or 1

    attrs = ["pid", "name", "cpu_percent", "memory_info"]
    if include_path:
        # 复用 process_iter 的 Process 实例及 exe 缓存，避免逐个 PID 再次打开进程。
        attrs.append("exe")
    if include_start:
        attrs.append("create_time")
    for proc in psutil.process_iter(attrs):
        try:
            info = proc.info
            mem = info.get("memory_info")
            # psutil 的进程 CPU 以单核为 100%，换算成整机占比更符合任务管理器的读数
            raw = float(info.get("cpu_percent") or 0.0)
            rows.append(
                ProcessRow(
                    pid=info["pid"],
                    name=info.get("name") or "unknown",
                    cpu_percent=min(100.0, raw / cores),
                    memory_bytes=mem.rss if mem else 0,
                    memory_str="",
                    path=(info.get("exe") or "") if include_path and info["pid"] > 4 else "",
                    started=info.get("create_time"),
                )
            )
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    if sort_by == "cpu":
        rows.sort(key=lambda r: r.cpu_percent, reverse=True)
    else:
        rows.sort(key=lambda r: r.memory_bytes, reverse=True)

    from .sys_stats import fmt_bytes

    if limit is not None:
        rows = rows[:limit]
    for r in rows:
        r.memory_str = fmt_bytes(r.memory_bytes)
    return rows
