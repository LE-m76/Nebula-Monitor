"""一次只读 CIM 查询获取硬件概览。仅输出白名单字段，不包含设备序列号、账户或主机名。"""
from __future__ import annotations

import json
from dataclasses import dataclass

from core.windows_tools import powershell


_SCRIPT = r"""
function Read-Components([string]$Class, [string[]]$Fields, [string]$Space='root/cimv2') {
    try {
        Get-CimInstance -ClassName $Class -Namespace $Space -Property $Fields -ErrorAction Stop |
            Select-Object -Property $Fields
    } catch {}
}
$disks = @(Read-Components MSFT_PhysicalDisk @('FriendlyName','MediaType','Size','BusType','HealthStatus') 'root/Microsoft/Windows/Storage')
if (!$disks.Count) {
    $disks = @(Read-Components Win32_DiskDrive @('Model','InterfaceType','Size'))
}
$info = [ordered]@{
    system = @(Read-Components Win32_ComputerSystem @('Manufacturer','Model'))
    boards = @(Read-Components Win32_BaseBoard @('Manufacturer','Product','Version'))
    bios = @(Read-Components Win32_BIOS @('SMBIOSBIOSVersion','ReleaseDate') |
        Select-Object SMBIOSBIOSVersion,@{Name='Date';Expression={if ($_.ReleaseDate) {$_.ReleaseDate.ToString('yyyy-MM-dd')}}})
    cpus = @(Read-Components Win32_Processor @('Name','NumberOfCores','NumberOfLogicalProcessors','MaxClockSpeed','L3CacheSize'))
    graphics = @(Read-Components Win32_VideoController @('Name','DriverVersion','CurrentHorizontalResolution','CurrentVerticalResolution','CurrentRefreshRate'))
    memory = @(Read-Components Win32_PhysicalMemory @('Manufacturer','PartNumber','Capacity','DeviceLocator','ConfiguredClockSpeed','Speed','SMBIOSMemoryType'))
    disks = $disks
    monitors = @(Read-Components WmiMonitorID @('Active','UserFriendlyName','ManufacturerName','ProductCodeID','YearOfManufacture') 'root/wmi' |
        Where-Object { $_.Active })
}
ConvertTo-Json -InputObject $info -Depth 5 -Compress
"""

_TYPES = {3: "HDD", 4: "SSD", 5: "SCM"}
_BUSES = {1: "SCSI", 3: "ATA", 7: "USB", 8: "RAID", 10: "SAS", 11: "SATA",
          12: "SD", 13: "MMC", 17: "NVMe"}
_HEALTH = {0: "健康", 1: "警告", 2: "异常"}
_MEMORY = {20: "DDR", 21: "DDR2", 24: "DDR3", 26: "DDR4", 27: "LPDDR",
           28: "LPDDR2", 29: "LPDDR3", 30: "LPDDR4", 34: "DDR5", 35: "LPDDR5"}


@dataclass
class HardwareInfo:
    model: str
    # 每个设备由名称和规格两行组成，界面和剪贴板使用完全相同的安全字段。
    groups: dict[str, list[tuple[str, str]]]

    def summary(self) -> str:
        lines = [self.model] if self.model else []
        for category, items in self.groups.items():
            for name, detail in items:
                lines.append(f"{category}  {_join(name, detail)}")
        return "\n".join(lines)


def _text(value) -> str:
    s = " ".join(str(value or "").split())
    if s.casefold().strip(".") in {"to be filled by o.e.m", "default string", "unknown",
                                  "not specified", "none", "system product name"}:
        return ""
    return s


def _join(*values) -> str:
    return " · ".join(s for s in map(_text, values) if s)


def _number(value) -> int:
    try:
        n = int(value)
        return n if n > 0 else 0
    except (ValueError, TypeError, OverflowError):
        return 0


def _edid(values) -> str:
    """WmiMonitorID 的字符字段为 NUL 结尾的整数数组。"""
    return _text("".join(chr(n) for n in values or [] if isinstance(n, int) and 32 <= n < 127))


def _parse(raw: dict) -> HardwareInfo:
    def rows(key):
        return [r for r in raw.get(key) or [] if isinstance(r, dict)]

    def add(category, name, detail):
        if name or detail:
            groups[category].append((name or category, detail))

    groups = {key: [] for key in ("主板", "处理器", "显卡", "内存条", "硬盘", "显示器")}
    system = next(iter(rows("system")), {})
    vendor, model = _text(system.get("Manufacturer")), _text(system.get("Model"))
    if vendor and not model.casefold().startswith(vendor.casefold()):
        model = f"{vendor} {model}".strip()
    bios = next(iter(rows("bios")), {})
    version = _join(bios.get("SMBIOSBIOSVersion"), bios.get("Date"))
    for b in rows("boards") or [{}]:
        rev = _text(b.get("Version"))
        add("主板", _join(b.get("Manufacturer"), b.get("Product")),
            _join(f"版本 {rev}" if rev else "", f"BIOS {version}" if version else ""))
    for c in rows("cpus"):
        cores, threads = _number(c.get("NumberOfCores")), _number(c.get("NumberOfLogicalProcessors"))
        mhz, l3 = _number(c.get("MaxClockSpeed")), _number(c.get("L3CacheSize"))
        add("处理器", _text(c.get("Name")), _join(
            f"{cores} 核" if cores else "", f"{threads} 线程" if threads else "",
            f"{mhz / 1000:.2f} GHz" if mhz else "", f"L3 {l3 / 1024:g} MB" if l3 else ""))
    for g in rows("graphics"):
        w, h = _number(g.get("CurrentHorizontalResolution")), _number(g.get("CurrentVerticalResolution"))
        hz, driver = _number(g.get("CurrentRefreshRate")), _text(g.get("DriverVersion"))
        add("显卡", _text(g.get("Name")), _join(
            f"{w} × {h}" if w and h else "", f"{hz} Hz" if hz > 1 else "",
            f"驱动 {driver}" if driver else ""))
    for m in rows("memory"):
        size = _number(m.get("Capacity"))
        speed = _number(m.get("ConfiguredClockSpeed")) or _number(m.get("Speed"))
        add("内存条", _join(m.get("Manufacturer"), m.get("PartNumber")), _join(
            f"{size / 2**30:g} GB" if size else "", _MEMORY.get(m.get("SMBIOSMemoryType")),
            f"{speed} MT/s" if speed else "", m.get("DeviceLocator")))
    for d in rows("disks"):
        size = _number(d.get("Size"))
        add("硬盘", _text(d.get("FriendlyName") or d.get("Model")), _join(
            f"{size / 1e9:.1f} GB" if size else "", _TYPES.get(d.get("MediaType")),
            _BUSES.get(d.get("BusType")) or d.get("InterfaceType"), _HEALTH.get(d.get("HealthStatus"))))
    for m in rows("monitors"):
        manufacturer, code = _edid(m.get("ManufacturerName")), _edid(m.get("ProductCodeID"))
        name = _edid(m.get("UserFriendlyName"))
        year = _number(m.get("YearOfManufacture"))
        add("显示器", name or _join(manufacturer, code), _join(
            manufacturer if name else "", code if name else "", f"{year} 年制造" if year else ""))
    return HardwareInfo(model, groups)


def read_hardware(*, cancel=None) -> HardwareInfo:
    raw = json.loads(powershell(_SCRIPT, timeout=24, cancel=cancel))
    if not isinstance(raw, dict):
        raise ValueError("Windows 未返回硬件信息")
    return _parse(raw)
