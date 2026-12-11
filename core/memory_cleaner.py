"""内存清理：工作集裁剪 + Windows 原生内存列表清理（参考 Mem Reduct 机制）。

两类手段，均不结束任何进程：
1. EmptyWorkingSet：把进程工作集换出，安全 L1。
2. NtSetSystemInformation(SystemMemoryListInformation)：清理待机列表、
   修改页列表、合并内存列表、系统文件缓存等。该 API 未公开，
   无管理员权限或调用失败时自动降级，不影响其它清理项。
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes

import psutil

from core import config

_PROTECTED = {
    "system", "system idle process", "csrss.exe", "wininit.exe",
    "winlogon.exe", "services.exe", "lsass.exe", "smss.exe",
    "dwm.exe", "svchost.exe", "wininit", "registry",
}

# NtSetSystemInformation 内存命令
_SYSTEM_MEMORY_LIST_INFORMATION = 80
_MEMORY_EMPTY_WORKING_SETS = 1
_MEMORY_FLUSH_MODIFIED_PAGE_LIST = 2
_MEMORY_PURGE_STANDBY_LIST = 3
_MEMORY_PURGE_LOW_PRIORITY_STANDBY_LIST = 4
_MEMORY_COMBINE_MEMORY_LIST = 5


class _PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
        ("PrivateUsage", ctypes.c_size_t),
    ]


def _ntdll():
    try:
        ntdll = ctypes.WinDLL("ntdll.dll")
        ntdll.NtSetSystemInformation.restype = ctypes.c_long
        ntdll.NtSetSystemInformation.argtypes = [
            ctypes.c_long, ctypes.c_void_p, ctypes.c_ulong
        ]
        return ntdll
    except Exception:
        return None


def _native_command(command: int) -> bool:
    """执行一条原生内存列表命令；成功返回 True。"""
    ntdll = _ntdll()
    if ntdll is None:
        return False
    try:
        value = ctypes.c_ulong(command)
        status = ntdll.NtSetSystemInformation(
            _SYSTEM_MEMORY_LIST_INFORMATION,
            ctypes.byref(value),
            ctypes.sizeof(value),
        )
        # 0x00000000 = STATUS_SUCCESS
        return status == 0
    except Exception:
        return False


def _trim_working_sets() -> tuple[int, int]:
    """裁剪所有可访问进程的工作集，返回 (处理数, 跳过数)。"""
    kernel32 = ctypes.windll.kernel32
    psapi = ctypes.windll.psapi
    PROCESS_QUERY_INFORMATION = 0x0400
    PROCESS_SET_QUOTA = 0x0100

    processed = 0
    skipped = 0
    for proc in psutil.process_iter(["pid", "name"]):
        handle = None
        try:
            name = (proc.info.get("name") or "").lower()
            pid = proc.info["pid"]
            if name in _PROTECTED or pid in (0, 4):
                skipped += 1
                continue
            handle = kernel32.OpenProcess(
                PROCESS_QUERY_INFORMATION | PROCESS_SET_QUOTA, False, pid
            )
            if not handle:
                skipped += 1
                continue
            if psapi.EmptyWorkingSet(handle):
                processed += 1
            else:
                skipped += 1
        except Exception:
            skipped += 1
        finally:
            if handle:
                kernel32.CloseHandle(handle)
    return processed, skipped


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def clean_memory(cfg: "config.Settings | None" = None) -> dict:
    """按设置执行内存清理，返回详细报告。"""
    cfg = cfg or config.get_settings()
    before = psutil.virtual_memory().used

    areas: dict[str, bool] = {}
    processed = 0
    skipped = 0

    if cfg.clean_working_set:
        processed, skipped = _trim_working_sets()
        areas["工作集"] = True

    # 原生列表清理（部分命令需要管理员权限）
    if cfg.clean_standby_list:
        ok = _native_command(_MEMORY_PURGE_STANDBY_LIST)
        # 再清低优先级待机列表
        _native_command(_MEMORY_PURGE_LOW_PRIORITY_STANDBY_LIST)
        areas["待机列表"] = ok
    if cfg.clean_modified_page:
        areas["修改页列表"] = _native_command(_MEMORY_FLUSH_MODIFIED_PAGE_LIST)
    if cfg.clean_combined_list:
        areas["合并内存列表"] = _native_command(_MEMORY_COMBINE_MEMORY_LIST)
    if cfg.clean_system_cache:
        # 系统文件缓存：待机列表清理已覆盖大部分，这里再做一次低优先级
        areas["系统缓存"] = _native_command(
            _MEMORY_PURGE_LOW_PRIORITY_STANDBY_LIST
        )

    after = psutil.virtual_memory().used
    return {
        "freed_bytes": max(before - after, 0),
        "processed": processed,
        "skipped": skipped,
        "before_used_bytes": before,
        "after_used_bytes": after,
        "areas": areas,
        "is_admin": is_admin(),
    }
