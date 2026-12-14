"""只读系统电池数据。首次读取 WinRT 设计容量，实时采样只调用本地电源 API。"""
from __future__ import annotations

import ctypes
import json
import subprocess
from concurrent.futures import CancelledError
from dataclasses import dataclass

import psutil

from core.windows_tools import powershell


_DETAILS = r"""
$info = [ordered]@{}
try {
    $null = [Windows.Devices.Power.Battery,Windows.Devices.Power,ContentType=WindowsRuntime]
    $b = [Windows.Devices.Power.Battery]::AggregateBattery.GetReport()
    $info.status = $b.Status.ToString()
    $info.design = $b.DesignCapacityInMilliwattHours
    $info.full = $b.FullChargeCapacityInMilliwattHours
    $info.remaining = $b.RemainingCapacityInMilliwattHours
    $info.rate = $b.ChargeRateInMilliwatts
} catch {}
try {
    $cycles = @(Get-CimInstance -Namespace root/wmi -ClassName BatteryCycleCount -Property CycleCount -ErrorAction Stop)
    if ($cycles.Count -eq 1) { $info.cycles = $cycles[0].CycleCount }
} catch {}
ConvertTo-Json -InputObject $info -Compress
"""


class _State(ctypes.Structure):
    # SYSTEM_BATTERY_STATE 的 Rate 虽声明为 DWORD，实际为有符号 LONG。
    _fields_ = [
        ("online", ctypes.c_ubyte), ("present", ctypes.c_ubyte),
        ("charging", ctypes.c_ubyte), ("discharging", ctypes.c_ubyte),
        ("reserved", ctypes.c_ubyte * 3), ("tag", ctypes.c_ubyte),
        ("maximum", ctypes.c_uint32), ("remaining", ctypes.c_uint32),
        ("rate", ctypes.c_int32), ("seconds", ctypes.c_uint32),
        ("alert1", ctypes.c_uint32), ("alert2", ctypes.c_uint32),
    ]


def _native() -> _State | None:
    state = _State()
    try:
        rc = ctypes.windll.powrprof.CallNtPowerInformation(5, None, 0, ctypes.byref(state), ctypes.sizeof(state))
        return state if rc == 0 else None
    except (AttributeError, OSError):
        return None


@dataclass(frozen=True)
class BatteryInfo:
    present: bool | None
    online: bool | None = None
    status: str = ""
    percent: float | None = None
    design_mwh: int | None = None
    full_mwh: int | None = None
    remaining_mwh: int | None = None
    rate_mw: int | None = None  # 正数充电，负数放电
    cycles: int | None = None
    seconds: int | None = None  # Windows 给出的预计剩余秒数
    tag: int | None = None

    @property
    def health(self) -> float | None:
        if self.full_mwh and self.design_mwh:
            return self.full_mwh / self.design_mwh * 100
        return None

    @property
    def estimate(self) -> int | None:
        """充电时估计到满电的秒数，放电时优先返回系统的剩余时间估算。"""
        if self.status == "Discharging" and self.seconds is not None:
            return self.seconds
        if not self.rate_mw or self.remaining_mwh is None:
            return None
        if self.status == "Discharging" and self.rate_mw < 0:
            return round(3600 * self.remaining_mwh / -self.rate_mw)
        if self.status == "Charging" and self.rate_mw > 0 and self.full_mwh:
            return round(3600 * max(0, self.full_mwh - self.remaining_mwh) / self.rate_mw)
        return None


def _value(n, *, minimum=1):
    """过滤 Windows 用于表示未知值的 0xFFFFFFFF / 0x80000000。"""
    return n if isinstance(n, int) and minimum <= n < 0x7fffffff else None


def read_battery(*, previous: BatteryInfo | None = None, cancel=None) -> BatteryInfo:
    """传入上一帧时仅重读实时值。电池更换、手动刷新时重新查询健康信息。"""
    if cancel is not None and cancel.is_set():
        raise CancelledError()
    state = _native()
    if state is not None and not state.present:
        return BatteryInfo(False, online=bool(state.online))
    try:
        basic = psutil.sensors_battery()
    except (OSError, psutil.Error, AttributeError):
        basic = None
    tag = state.tag if state is not None else None
    report = {}
    if previous is not None and previous.present and previous.tag == tag:
        design, full, cycles = previous.design_mwh, previous.full_mwh, previous.cycles
    else:
        try:
            result = json.loads(powershell(_DETAILS, timeout=12, cancel=cancel))
            if isinstance(result, dict):
                report = result
        except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired):
            pass
        design = _value(report.get("design"))
        full = _value(report.get("full"))
        cycles = _value(report.get("cycles"))
    if state is None and basic is None:
        if report.get("status") == "NotPresent":
            return BatteryInfo(False)
        if not report.get("status"):
            return BatteryInfo(None)

    online = basic.power_plugged if basic else None
    remaining = _value(report.get("remaining"), minimum=0)
    rate = _value(report.get("rate"), minimum=-0x7fffffff)
    seconds = _value(basic.secsleft) if basic else None
    status = report.get("status") or ""
    if state is not None:
        online = bool(state.online)
        status = "Charging" if state.charging else "Discharging" if state.discharging else "Idle"
        seconds = _value(state.seconds) or seconds
        # WinRT 未提供绝对容量时，不把驱动上报的相对百分比当成 mWh。
        if full or _value(state.maximum, minimum=101):
            full = full or _value(state.maximum)
            if remaining is None:
                remaining = _value(state.remaining, minimum=0)
            if rate is None:
                rate = _value(state.rate, minimum=-0x7fffffff)
    elif not status and online is False:
        status = "Discharging"
    if status == "Idle" or not rate or (status == "Charging" and rate < 0) or (
            status == "Discharging" and rate > 0):
        rate = None
    percent = basic.percent if basic and 0 <= basic.percent <= 100 else None
    if percent is None and full and remaining is not None:
        percent = min(100, 100 * remaining / full)
    return BatteryInfo(present=True, online=online, status=status, percent=percent,
                       design_mwh=design, full_mwh=full, remaining_mwh=remaining, rate_mw=rate,
                       cycles=cycles, seconds=seconds, tag=tag)
