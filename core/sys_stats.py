"""系统采集层：CPU / 内存 / 磁盘 / 基础信息。

所有采集均为只读，不修改系统状态。
"""
from __future__ import annotations

import os
import platform
import time
from dataclasses import dataclass, field
from functools import lru_cache

import psutil

from core.network import capture_counters, traffic_delta


@dataclass
class CpuStats:
    percent: float = 0.0
    cores: int = 0
    logical: int = 0
    per_core: list[float] = field(default_factory=list)
    freq_mhz: float | None = None
    temp_c: float | None = None
    model: str = ""


@dataclass
class MemStats:
    total_bytes: int = 0
    used_bytes: int = 0
    available_bytes: int = 0
    percent: float = 0.0
    # 提交内存（虚拟内存）
    commit_total_bytes: int = 0
    commit_used_bytes: int = 0


@dataclass
class DiskStats:
    device: str
    mount: str
    total_bytes: int
    used_bytes: int
    free_bytes: int
    percent: float


@dataclass
class SystemInfo:
    os_name: str
    os_version: str
    hostname: str
    uptime_seconds: int
    cpu_model: str


def _read_cpu_model() -> str:
    """读取 CPU 型号（结果缓存，避免每次刷新都读注册表）。"""
    return _cpu_model_cached()


@lru_cache(maxsize=1)
def _cpu_model_cached() -> str:
    """读取 CPU 型号，失败时回退到平台信息。"""
    try:
        if platform.system() == "Windows":
            # psutil 不直接给型号，用 WMI 只读查询
            import winreg  # noqa: F401

            key = r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as k:
                name, _ = winreg.QueryValueEx(k, "ProcessorNameString")
                return name.strip()
    except Exception:
        pass
    return platform.processor() or "Unknown CPU"


_cpu_static: dict = {}


def collect_cpu(*, detailed=True) -> CpuStats:
    """采集 CPU；核心数等静态信息只读一次，频率每 5 秒刷新一次。"""
    stats = CpuStats()
    stats.percent = psutil.cpu_percent(interval=0.0)
    if not detailed:
        return stats
    if "logical" not in _cpu_static:
        logical = psutil.cpu_count(logical=True) or 0
        _cpu_static["logical"] = logical
        _cpu_static["cores"] = psutil.cpu_count(logical=False) or logical
    stats.logical = _cpu_static["logical"]
    stats.cores = _cpu_static["cores"]
    stats.per_core = psutil.cpu_percent(interval=0.0, percpu=True) or []
    now = time.monotonic()
    if now - _cpu_static.get("freq_at", -1e9) >= 5:
        try:
            freq = psutil.cpu_freq()
            _cpu_static["freq"] = round(freq.current, 1) if freq is not None else None
        except Exception:
            _cpu_static["freq"] = None
        _cpu_static["freq_at"] = now
    stats.freq_mhz = _cpu_static.get("freq")
    stats.temp_c = _read_cpu_temp()
    stats.model = _read_cpu_model()
    return stats


def _read_cpu_temp() -> float | None:
    """尽力读取 CPU 温度；多数桌面平台读不到，返回 None。"""
    if not hasattr(psutil, "sensors_temperatures"):  # Windows 版 psutil 不提供
        return None
    try:
        temps = psutil.sensors_temperatures()
        if not temps:
            return None
        for entries in temps.values():
            for entry in entries:
                if entry.current:
                    return round(entry.current, 1)
    except Exception:
        return None
    return None


if os.name == "nt":
    import ctypes as _ct
    from ctypes import wintypes as _wt

    class _MEMORYSTATUSEX(_ct.Structure):
        _fields_ = [
            ("dwLength", _wt.DWORD),
            ("dwMemoryLoad", _wt.DWORD),
            ("ullTotalPhys", _ct.c_ulonglong),
            ("ullAvailPhys", _ct.c_ulonglong),
            ("ullTotalPageFile", _ct.c_ulonglong),
            ("ullAvailPageFile", _ct.c_ulonglong),
            ("ullTotalVirtual", _ct.c_ulonglong),
            ("ullAvailVirtual", _ct.c_ulonglong),
            ("ullAvailExtendedVirtual", _ct.c_ulonglong),
        ]

    _memstat = _MEMORYSTATUSEX()
    _memstat.dwLength = _ct.sizeof(_MEMORYSTATUSEX)
    _GlobalMemoryStatusEx = _ct.windll.kernel32.GlobalMemoryStatusEx
else:
    _GlobalMemoryStatusEx = None


def collect_memory() -> MemStats:
    """物理内存与提交内存。

    Windows 上一次 GlobalMemoryStatusEx 拿到全部数据（与 psutil 的计算方式相同）：
    不用 psutil.swap_memory()，它首次调用要初始化性能计数器，会卡 0.3 秒左右。
    提交内存：页面文件总量 = 提交上限，已提交 = 上限 - 可用，与任务管理器一致。
    """
    if _GlobalMemoryStatusEx is not None and _GlobalMemoryStatusEx(_ct.byref(_memstat)):
        st = _memstat
        total, avail = st.ullTotalPhys, st.ullAvailPhys
        used = total - avail
        return MemStats(
            total_bytes=total,
            used_bytes=used,
            available_bytes=avail,
            percent=round(used / total * 100, 1) if total else 0.0,
            commit_total_bytes=st.ullTotalPageFile,
            commit_used_bytes=st.ullTotalPageFile - st.ullAvailPageFile,
        )
    vm = psutil.virtual_memory()
    stats = MemStats(
        total_bytes=vm.total,
        used_bytes=vm.used,
        available_bytes=vm.available,
        percent=vm.percent,
    )
    try:
        swap = psutil.swap_memory()
        stats.commit_total_bytes = swap.total
        stats.commit_used_bytes = swap.used
    except Exception:
        pass
    return stats


_partition_cache = None


def _partitions():
    """只缓存昂贵的分区枚举。盘符改变时立即重读，定期兜底检查同盘符换盘。"""
    global _partition_cache
    mask = _ct.windll.kernel32.GetLogicalDrives() if os.name == "nt" else 0
    now = time.monotonic()
    cached = _partition_cache
    if mask and cached and cached[0] == mask and 0 <= now - cached[1] < 30:
        return cached[2]
    parts = psutil.disk_partitions(all=False)
    _partition_cache = mask, now, parts
    return parts


def collect_disks() -> list[DiskStats]:
    disks: list[DiskStats] = []
    seen: set[str] = set()
    for part in _partitions():
        # 跳过光驱、虚拟盘等不可用设备
        if part.fstype in ("", "iso9660", "udf", "cdrom"):
            continue
        key = part.mountpoint
        if key in seen:
            continue
        seen.add(key)
        try:
            usage = psutil.disk_usage(key)
        except OSError:
            continue
        disks.append(
            DiskStats(
                device=part.device,
                mount=part.mountpoint,
                total_bytes=usage.total,
                used_bytes=usage.used,
                free_bytes=usage.free,
                percent=usage.percent,
            )
        )
    return disks


@dataclass
class IoStats:
    """网络与磁盘吞吐（字节/秒），由两次采样差值得出。"""
    net_up_bps: float = 0.0
    net_down_bps: float = 0.0
    disk_read_bps: float = 0.0
    disk_write_bps: float = 0.0
    net_sent_total: int = 0
    net_recv_total: int = 0


_io_last: dict = {}


def prime_counters() -> None:
    """启动、恢复采集时重建差分基线，避免把暂停时段的平均值当成当前速率。"""
    _io_last.clear()
    psutil.cpu_percent(interval=None)
    psutil.cpu_percent(interval=None, percpu=True)


def collect_io() -> IoStats:
    """采集网络 / 磁盘吞吐速率；首次调用只建立基线，速率为 0。"""
    now = time.monotonic()
    stats = IoStats()
    try:
        net = capture_counters()
    except Exception:
        net = None
    try:
        disk = psutil.disk_io_counters()
    except Exception:
        disk = None

    prev = _io_last.get("t")
    if prev is not None:
        dt = max(now - prev, 1e-3)
        if net and _io_last.get("net"):
            # 先逐网卡差分再汇总，插拔网卡时不会把历史累计流量算成瞬时流量。
            previous = _io_last["net"]
            for name, counter in net.items():
                sent, received = traffic_delta(counter, previous.get(name))
                stats.net_up_bps += sent / dt
                stats.net_down_bps += received / dt
        if disk is not None and _io_last.get("disk") is not None:
            p = _io_last["disk"]
            stats.disk_read_bps = max(disk.read_bytes - p.read_bytes, 0) / dt
            stats.disk_write_bps = max(disk.write_bytes - p.write_bytes, 0) / dt
    if net:
        stats.net_sent_total = sum(c.bytes_sent for c in net.values())
        stats.net_recv_total = sum(c.bytes_recv for c in net.values())
    _io_last.update({"t": now, "net": net, "disk": disk})
    return stats


def fmt_rate(bps: float) -> str:
    """字节/秒 → 可读速率。"""
    return f"{fmt_bytes(int(bps))}/s"


def collect_system_info() -> SystemInfo:
    uname = platform.uname()
    uptime = int(time.time() - psutil.boot_time())
    return SystemInfo(
        os_name=f"{uname.system} {uname.release}",
        os_version=platform.version(),
        hostname=uname.node,
        uptime_seconds=max(uptime, 0),
        cpu_model=_read_cpu_model(),
    )


def fmt_bytes(num: int) -> str:
    """把字节数格式化为可读字符串。"""
    if num is None:
        return "-"
    value = float(num)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            break
        value /= 1024
    if unit == "B":
        return f"{int(value)} {unit}"
    return f"{value:.1f} {unit}"


def fmt_uptime(seconds: int) -> str:
    """把秒数格式化为 天/时/分。"""
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, _ = divmod(rem, 60)
    parts = []
    if days:
        parts.append(f"{days} 天")
    if hours:
        parts.append(f"{hours} 时")
    if minutes or not parts:
        parts.append(f"{minutes} 分")
    return "".join(parts)
