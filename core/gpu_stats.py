"""GPU 采集层：NVML（NVIDIA）。句柄与函数引用缓存，避免每轮重复查找。"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class GpuStats:
    available: bool = False
    name: str = "未检测到独立显卡"
    utilization: float | None = None
    mem_total_bytes: int | None = None
    mem_used_bytes: int | None = None
    mem_percent: float | None = None
    temp_c: float | None = None
    driver_version: str | None = None
    note: str = "当前仅支持 NVIDIA 显卡的占用率/显存读取"


_state = {"ready": False, "lib": None, "handle": None, "name": "", "driver": None}
_FIRST_FAIL = "NVML 不可用：未安装 NVIDIA 驱动或非 N 卡"


def _close_library() -> None:
    lib = _state["lib"]
    _state.update(lib=None, handle=None, name="", driver=None)
    if lib is not None:
        try:
            lib.nvmlShutdown()
        except Exception:
            pass


def shutdown() -> None:
    """采集线程结束时归还 NVML 初始化引用，下次启动再探测设备。"""
    _close_library()
    _state["ready"] = False


def _init() -> bool:
    """首次调用完成 NVML 初始化并缓存设备句柄。"""
    if _state["ready"]:
        return _state["handle"] is not None
    _state["ready"] = True
    try:
        import warnings

        with warnings.catch_warnings():
            warnings.simplefilter("ignore", FutureWarning)
            import pynvml as lib  # type: ignore

        lib.nvmlInit()
        _state["lib"] = lib
        if lib.nvmlDeviceGetCount() == 0:
            _close_library()
            return False
        _state["handle"] = lib.nvmlDeviceGetHandleByIndex(0)
        try:
            raw = lib.nvmlDeviceGetName(_state["handle"])
            if isinstance(raw, bytes):
                raw = raw.decode("utf-8", errors="replace")
            _state["name"] = str(raw).strip() or "NVIDIA GPU"
        except Exception:
            _state["name"] = "NVIDIA GPU"
        try:
            ver = lib.nvmlSystemGetDriverVersion()
            _state["driver"] = ver.decode() if isinstance(ver, bytes) else str(ver)
        except Exception:
            _state["driver"] = None
        return True
    except Exception:
        _close_library()
        return False


def collect_gpu() -> GpuStats:
    stats = GpuStats()
    if not _init():
        stats.note = _FIRST_FAIL
        return stats

    lib = _state["lib"]
    handle = _state["handle"]
    try:
        stats.name = _state["name"] or "NVIDIA GPU"

        stats.utilization = float(lib.nvmlDeviceGetUtilizationRates(handle).gpu)

        mem = lib.nvmlDeviceGetMemoryInfo(handle)
        stats.mem_total_bytes = int(mem.total)
        stats.mem_used_bytes = int(mem.used)
        if mem.total > 0:
            stats.mem_percent = round(mem.used / mem.total * 100, 1)

        try:
            stats.temp_c = float(
                lib.nvmlDeviceGetTemperature(handle, lib.NVML_TEMPERATURE_GPU)
            )
        except Exception:
            stats.temp_c = None

        stats.driver_version = _state["driver"]
        stats.available = True
        stats.note = ""
        return stats
    except Exception as exc:  # noqa: BLE001
        stats.note = f"GPU 读取失败：{exc.__class__.__name__}"
        return stats
