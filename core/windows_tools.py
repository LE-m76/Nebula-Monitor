"""Windows utilities. No force unlocks, process termination, or automatic registry changes."""
import ctypes
from ctypes import wintypes as w
import json
import os
import re
import subprocess
import time
import winreg
from concurrent.futures import CancelledError


def powershell(script, timeout=35, *, cancel=None):
    import base64
    wrapper = "[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false); $ProgressPreference='SilentlyContinue'; try { & {\n"+script+"\n} } catch { [Console]::Error.WriteLine($_.Exception.Message); exit 1 }"
    encoded = base64.b64encode(wrapper.encode("utf-16le")).decode("ascii")
    args = ["powershell.exe", "-NoProfile", "-NonInteractive", "-Mta",
            "-OutputFormat", "Text", "-EncodedCommand", encoded]
    if cancel is not None and cancel.is_set():
        raise CancelledError()
    # 退出时只中止本次只读查询的子进程，不必等待 WinRT 的完整超时。
    with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          creationflags=subprocess.CREATE_NO_WINDOW) as proc:
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            cancelled = cancel is not None and cancel.is_set()
            if cancelled or remaining <= 0:
                proc.kill()
                proc.communicate()
                if cancelled:
                    raise CancelledError()
                raise subprocess.TimeoutExpired(args, timeout)
            try:
                stdout, stderr = proc.communicate(timeout=min(.25, remaining) if cancel is not None else remaining)
                break
            except subprocess.TimeoutExpired:
                continue
        if proc.returncode:
            raise RuntimeError(stderr.decode("utf-8", errors="replace").strip() or "Windows 查询失败")
        return stdout.decode("utf-8-sig", errors="replace").strip()


_BT_SCRIPT = r'''
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Devices.Enumeration.DeviceInformation,Windows.Devices.Enumeration,ContentType=WindowsRuntime]
$null = [Windows.Devices.Enumeration.DeviceInformationKind,Windows.Devices.Enumeration,ContentType=WindowsRuntime]
$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' } | Select-Object -First 1
$null = [Windows.Devices.Bluetooth.BluetoothDevice,Windows.Devices.Bluetooth,ContentType=WindowsRuntime]
$null = [Windows.Devices.Bluetooth.BluetoothLEDevice,Windows.Devices.Bluetooth,ContentType=WindowsRuntime]
$find = $asTask.MakeGenericMethod([Windows.Devices.Enumeration.DeviceInformationCollection,Windows.Devices.Enumeration,ContentType=WindowsRuntime])
$selectors = @(
    [Windows.Devices.Bluetooth.BluetoothDevice]::GetDeviceSelectorFromConnectionStatus('Connected')
    [Windows.Devices.Bluetooth.BluetoothLEDevice]::GetDeviceSelectorFromConnectionStatus('Connected')
)
$props = [string[]]@('System.Devices.Aep.IsConnected','System.Devices.Aep.IsPaired','System.Devices.Aep.DeviceAddress','System.Devices.Aep.ContainerId','System.Devices.Aep.Manufacturer','System.Devices.Aep.ModelName','System.Devices.Aep.Bluetooth.Cod.Major','System.Devices.Aep.Bluetooth.Cod.Minor','System.Devices.Aep.Bluetooth.Le.Appearance')
$tasks = @()
foreach ($selector in $selectors) {
    $op = [Windows.Devices.Enumeration.DeviceInformation]::FindAllAsync($selector,$props,[Windows.Devices.Enumeration.DeviceInformationKind]::AssociationEndpoint)
    $tasks += $find.Invoke($null,@($op))
}
$failures = 0
$rows = @(foreach ($task in $tasks) {
    try {
        if (-not $task.Wait(5000)) { $failures++; continue }
    } catch { $failures++; continue }
    foreach ($endpoint in $task.Result) {
        $p = @{}
        foreach ($kv in $endpoint.Properties) { $p[$kv.Key] = $kv.Value }
        if ($p['System.Devices.Aep.IsConnected'] -eq $false) { continue }
        [PSCustomObject]@{
            name = $endpoint.Name; device_id = $endpoint.Id; le = [bool]($endpoint.Id -like 'BluetoothLE#*')
            address = [string]$p['System.Devices.Aep.DeviceAddress']
            container = ([string]$p['System.Devices.Aep.ContainerId']).Trim('{}').ToLower()
            paired = $p['System.Devices.Aep.IsPaired']
            manufacturer = [string]$p['System.Devices.Aep.Manufacturer']
            model = [string]$p['System.Devices.Aep.ModelName']
            cod_major = $p['System.Devices.Aep.Bluetooth.Cod.Major']
            cod_minor = $p['System.Devices.Aep.Bluetooth.Cod.Minor']
            appearance = $p['System.Devices.Aep.Bluetooth.Le.Appearance']
            battery = $null; hints = @()
        }
    }
})
if ($failures -and -not $rows.Count) { throw '蓝牙设备查询未完成' }
if ($rows.Count) {
    # 查询已注册的本机节点，避免每轮导入 PnpDevice、读取所有设备的完整对象。
    # 驱动可把电量放在 HID 或免提服务节点，而非主节点。读取失败不影响连接状态。
    try {
        $batKey = '{104EA319-6EE2-4701-BD47-8DDBF425BBE5} 2'
        $clsKey = '{A45C254E-DF1C-4EFD-8020-67D146A850E0} 9'
        $op = [Windows.Devices.Enumeration.DeviceInformation]::FindAllAsync('',[string[]]@('System.Devices.ContainerId',$batKey,$clsKey),[Windows.Devices.Enumeration.DeviceInformationKind]::Device)
        $task = $find.Invoke($null,@($op))
        if ($task.Wait(3500)) {
            $levels = @{}; $hints = @{}; $containers = @{}
            foreach ($d in $task.Result) {
                if ($d.Id -notmatch '^(BTH|HID\\|SWD\\MMDEVAPI\\)') { continue }
                $p = @{}
                foreach ($kv in $d.Properties) { $p[$kv.Key] = $kv.Value }
                $cid = ([string]$p['System.Devices.ContainerId']).Trim('{}').ToLower()
                if (-not $cid -or $cid -in @('00000000-0000-0000-0000-000000000000','00000000-0000-0000-ffff-ffffffffffff')) { continue }
                if ($d.Id -match '^BTH(ENUM|LE)\\Dev_([0-9A-Fa-f]{12})') {
                    $containers[$matches[2]] = $cid
                }
                $level = $p[$batKey]
                if ($null -ne $level -and $level -ge 0 -and $level -le 100) {
                    if (-not $levels.ContainsKey($cid) -or $level -lt $levels[$cid]) { $levels[$cid] = [int]$level }
                }
                if ($p[$clsKey]) { $hints[$cid] += @([string]$p[$clsKey] + '|' + [string]$d.Name) }
            }
            foreach ($r in $rows) {
                $cid = $r.container
                $mac = $r.address -replace '[:-]', ''
                if ($containers.ContainsKey($mac)) {
                    $cid = $containers[$mac]
                    if (-not $r.container) { $r.container = $cid }
                }
                if ($levels.ContainsKey($cid)) { $r.battery = $levels[$cid] }
                if ($hints.ContainsKey($cid)) { $r.hints = @($hints[$cid]) }
            }
        }
    } catch { }
}
ConvertTo-Json -InputObject $rows -Compress -Depth 4
'''

# 名称关键字 → 设备类别（按顺序匹配，越具体越靠前）
_GAMEPAD_NAMES = ("controller", "gamepad", "joystick", "joy-con", "dualsense", "dualshock", "xbox", "手柄", "8bitdo")
_BT_NAME_HINTS = (
    ("keyboard", ("keyboard", "键盘", "mx keys", "k380", "k780")),
    ("mouse", ("mouse", "鼠标", "mx master", "mx anywhere", "trackpad", "trackball")),
    ("speaker", ("speaker", "soundbar", "音箱", "音响", "boombox", "soundlink", "jbl flip", "jbl charge", "jbl go")),
    ("headset", ("buds", "airpods", "earbud", "headphone", "headset", "耳机", "耳麦", "freebuds", "wh-", "wf-",
                 "beats", "pods", "soundcore life", "jabra")),
    ("watch", ("watch", "手表", "手环", "mi band")),
    ("phone", ("phone", "iphone", "galaxy", "pixel", "手机", "redmi", "xiaomi", "huawei", "honor", "oppo", "vivo", "oneplus")),
)


def _bt_category(row):
    """结合蓝牙类别、LE 外观、设备节点和型号推断设备类别。"""
    name = " ".join([row.get("name") or "", row.get("model") or "", *row.get("aliases", [])]).casefold()
    if any(k in name for k in _GAMEPAD_NAMES):
        return "gamepad"
    try:
        major, minor = int(row.get("cod_major") or 0), int(row.get("cod_minor") or 0)
    except (TypeError, ValueError):
        major = minor = 0
    if major == 2:
        return "phone"
    if major == 4:
        return "speaker" if minor in (5, 7, 8, 10) else "headset"
    if major == 5:
        if minor & 0x0F in (1, 2):
            return "gamepad"
        if minor & 0x30 == 0x20:
            return "mouse"
        if minor & 0x30:
            return "keyboard"
    try:
        appearance = int(row.get("appearance") or 0)
    except (TypeError, ValueError):
        appearance = 0
    cat = appearance >> 6
    if appearance == 961:
        return "keyboard"
    if appearance == 962:
        return "mouse"
    if appearance in (963, 964):
        return "gamepad"
    if cat == 0x01:
        return "phone"
    if cat == 0x03:
        return "watch"
    if cat == 0x21:
        return "speaker"
    if cat == 0x25:
        return "headset"
    classes = [h.split("|", 1) for h in row.get("hints") or []]
    kinds = {c.casefold() for c, *_ in classes}
    if re.search(r"\bvgn[ -]*(?:v(?:75|87|98|108)|n75|a75|s99|s87|vxe75|霓虹|neon)", name) or "keychron" in name:
        return "keyboard"
    if re.search(r"\bvgn[ -]*(?:dragonfly|蜻蜓|飞龙|f1|f2|y2)", name):
        return "mouse"
    if re.search(r"\bvgn[ -]*(?:海妖|周听)", name):
        return "headset"
    if re.search(r"\b(?:logi(?:tech)?|罗技)[ -]*(?:m350|m650|m720|lift)", name):
        return "mouse"
    if "keyboard" in kinds and "mouse" not in kinds:
        return "keyboard"
    if "mouse" in kinds and "keyboard" not in kinds:
        return "mouse"
    audio = " ".join(n for c, *parts in classes if c.casefold() == "audioendpoint" for n in parts).casefold()
    if any(k in audio for k in ("耳机", "headphone", "headset", "耳麦", "hands-free")):
        return "headset"
    if any(k in audio for k in ("扬声器", "speaker")):
        return "speaker"
    for kind, words in _BT_NAME_HINTS:
        if any(k in name for k in words):
            return kind
    if audio:
        return "headset"
    if "keyboard" in kinds:
        return "keyboard"
    return "other"


def _bluetooth_pnp_devices(*, cancel=None):
    """旧系统回退。设备节点存在只能证明已注册，无法证明当前连接。"""
    script = r'''
$ErrorActionPreference = 'Stop'
$nodes = @(Get-PnpDevice -PresentOnly | Where-Object {
    $_.InstanceId -match '^(BTH|HID\\|SWD\\MMDEVAPI\\)'
})
$devs = @($nodes | Where-Object {
    $_.InstanceId -match '^BTH(ENUM|LE)\\Dev_[0-9A-Fa-f]{12}' -and $_.Status -eq 'OK'
})
$battery = @{}; $containers = @{}; $hints = @{}; $levels = @{}
if ($devs.Count) {
    Get-PnpDeviceProperty -InstanceId ([string[]]$nodes.InstanceId) -KeyName @('DEVPKEY_Device_ContainerId','{104EA319-6EE2-4701-BD47-8DDBF425BBE5} 2') -ErrorAction SilentlyContinue | ForEach-Object {
        if ($null -ne $_.Data) {
            if ($_.KeyName -eq 'DEVPKEY_Device_ContainerId') { $containers[$_.InstanceId] = [string]$_.Data }
            else { $battery[$_.InstanceId] = [int]$_.Data }
        }
    }
    foreach ($node in $nodes) {
        $cid = $containers[$node.InstanceId]
        if (-not $cid -or $cid.Trim('{}') -in @('00000000-0000-0000-0000-000000000000','00000000-0000-0000-ffff-ffffffffffff')) { continue }
        $hints[$cid] += @([string]$node.Class + '|' + [string]$node.FriendlyName)
        $level = $battery[$node.InstanceId]
        if ($null -ne $level -and $level -ge 0 -and $level -le 100) {
            if (-not $levels.ContainsKey($cid) -or $level -lt $levels[$cid]) { $levels[$cid] = $level }
        }
    }
}
$rows = @($devs | ForEach-Object {
    $id = $_.InstanceId
    $cid = [string]$containers[$id]
    $level = if ($levels.ContainsKey($cid)) { $levels[$cid] } else { $battery[$id] }
    [PSCustomObject]@{
        name = $_.FriendlyName; device_id = $id; container = $cid
        battery = $level; le = [bool]($id -like 'BTHLE*'); hints = @($hints[$cid])
    }
})
ConvertTo-Json -InputObject $rows -Compress
'''
    rows = json.loads(powershell(script, timeout=12, cancel=cancel) or "[]")
    return [rows] if isinstance(rows, dict) else rows


def _bt_address(row):
    mac = str(row.get("address") or "").strip().replace(":", "").replace("-", "")
    if not re.fullmatch("[0-9A-Fa-f]{12}", mac):
        # 经典 / LE 端点 ID 尾部为远端地址；PnP 的 Dev_ 前缀后也带有地址。
        match = re.search(r"(?:Dev_([0-9A-F]{12})|-([0-9A-F]{2}(?::[0-9A-F]{2}){5})$)",
                          row.get("device_id") or "", re.I | re.ASCII)
        if not match:
            return ""
        mac = (match[1] or match[2]).replace(":", "")
    if mac.upper() in ("000000000000", "FFFFFFFFFFFF"):
        return ""
    return ":".join(mac[i:i + 2].upper() for i in range(0, 12, 2))


def _merge_bt_rows(rows, *, fallback=False):
    """按物理容器、远端地址和端点 ID 合并。即使名称相同，也不能作为合并依据。"""
    groups = []
    for source in rows:
        if not isinstance(source, dict) or source.get("connected", True) is False:
            continue
        row = dict(source)
        row["address"] = _bt_address(row)
        cid = str(row.get("container") or "").strip("{}").casefold()
        if cid in ("00000000-0000-0000-0000-000000000000", "00000000-0000-0000-ffff-ffffffffffff"):
            cid = ""
        row["container"] = cid
        row["le"] = bool(row.get("le") or "LE" in (row.get("transport") or ""))
        ids = {(k, str(row[k]).casefold()) for k in ("address", "container", "device_id") if row.get(k)}
        if not ids and not (row.get("name") or row.get("model")):
            continue
        matching = [(keys, members) for keys, members in groups if ids & keys]
        if not matching:
            groups.append((ids, [row]))
            continue
        keys, members = matching[0]
        keys.update(ids)
        members.append(row)
        for other_keys, others in matching[1:]:
            keys.update(other_keys)
            members.extend(others)
            groups.remove((other_keys, others))

    result = []
    for _, members in groups:
        # 经典端点通常有可读的产品名，LE/HID 端点则可能是唯一的电量来源。
        members.sort(key=lambda m: (not m.get("name"), m["le"]))
        row = dict(members[0])
        for field in ("address", "manufacturer", "model", "container", "cod_major", "cod_minor", "appearance"):
            if not row.get(field):
                row[field] = next((m[field] for m in members if m.get(field)), "")
        row["name"] = row.get("name") or row["model"] or "未命名设备"
        row["aliases"] = list(dict.fromkeys(m["name"] for m in members if m.get("name") and m["name"] != row["name"]))
        confirmed = any(m.get("connected", True) is True for m in members)
        row["connected"] = True if confirmed and not fallback else None
        paired = [m["paired"] for m in members if type(m.get("paired")) is bool]
        row["paired"] = any(paired) if paired else None
        row["battery"] = min((m["battery"] for m in members if type(m.get("battery")) is int
                              and 0 <= m["battery"] <= 100), default=None)
        row["hints"] = list(dict.fromkeys(h for m in members for h in
                             (m.get("hints") or [m.get("class")]) if isinstance(h, str)))
        row["transports"] = list(dict.fromkeys("低功耗 LE" if m["le"] else "经典蓝牙" for m in members))
        row["transport"] = row["transports"][0] if len(row["transports"]) == 1 else "经典 + LE"
        row["le"] = any(m["le"] for m in members)
        row["category"] = _bt_category(row)
        result.append(row)
    return sorted(result, key=lambda r: r["name"].casefold())


def bluetooth_devices(*, cancel=None):
    """Windows 连接状态选择器分别查询经典和 LE 端点，不主动搜索附近设备。"""
    try:
        rows = json.loads(powershell(_BT_SCRIPT, timeout=17, cancel=cancel) or "[]")
    except (RuntimeError, subprocess.TimeoutExpired, ValueError):
        return _merge_bt_rows(_bluetooth_pnp_devices(cancel=cancel), fallback=True)
    return _merge_bt_rows([rows] if isinstance(rows, dict) else rows)


def bluetooth_radio_state(*, cancel=None):
    """蓝牙无线电状态：on / off / disabled / none（无蓝牙适配器）/ unknown。"""
    script = r'''
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Devices.Radios.Radio,Windows.System.Devices,ContentType=WindowsRuntime]
$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' } | Select-Object -First 1
$task = $asTask.MakeGenericMethod([System.Collections.Generic.IReadOnlyList[Windows.Devices.Radios.Radio]]).Invoke($null,@([Windows.Devices.Radios.Radio]::GetRadiosAsync()))
if (-not $task.Wait(10000)) { 'unknown'; return }
$bt = @($task.Result | Where-Object { [string]$_.Kind -eq 'Bluetooth' })
if (-not $bt.Count) { 'none' } elseif (@($bt | Where-Object { [string]$_.State -eq 'On' }).Count) { 'on' } else { ([string]$bt[0].State).ToLower() }
'''
    try:
        state = powershell(script, timeout=20, cancel=cancel).strip().lower()
    except Exception:  # noqa: BLE001
        return "unknown"
    return state if state in ("on", "off", "disabled", "none") else "unknown"


def startup_entries():
    rows = []
    for hive, label in ((winreg.HKEY_CURRENT_USER, "当前用户"), (winreg.HKEY_LOCAL_MACHINE, "所有用户")):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            for disabled in (False, True):
                path = r"Software\Microsoft\Windows\CurrentVersion\Run" + (r"\NebulaDisabled" if disabled else "")
                try:
                    with winreg.OpenKey(hive, path, 0, winreg.KEY_READ | view) as key:
                        i = 0
                        while True:
                            try:
                                name, command, kind = winreg.EnumValue(key, i)
                            except OSError:
                                break
                            rows.append(dict(name=name, command=str(command), kind=kind, disabled=disabled,
                                             hive=hive, scope=label, path=path, view=view))
                            i += 1
                except OSError:
                    continue
    unique = {}
    for row in rows:
        unique.setdefault((row['hive'],row['name'],row['command'],row['disabled']), row)
    return list(unique.values())


def toggle_startup(row):
    source = row['path']
    dest = source.removesuffix(r"\NebulaDisabled") if row['disabled'] else source+r"\NebulaDisabled"
    access = winreg.KEY_READ | winreg.KEY_WRITE | row['view']
    with winreg.OpenKey(row['hive'], source, 0, access) as src:
        value, kind = winreg.QueryValueEx(src, row['name'])
        if value != row['command']:
            raise RuntimeError("启动项已被其他程序修改，请刷新后重试")
        with winreg.CreateKeyEx(row['hive'], dest, 0, access) as dst:
            try:
                winreg.QueryValueEx(dst, row['name'])
            except FileNotFoundError:
                pass
            else:
                raise FileExistsError("目标位置已有同名启动项，未覆盖")
            winreg.SetValueEx(dst, row['name'], 0, kind, value)
            try:
                winreg.DeleteValue(src, row['name'])
            except OSError:
                winreg.DeleteValue(dst, row['name'])
                raise


def file_owners(path):
    class Unique(ctypes.Structure):
        _fields_ = [('pid',w.DWORD),('started',w.FILETIME)]
    class Info(ctypes.Structure):
        _fields_ = [('process',Unique),('name',w.WCHAR*256),('service',w.WCHAR*64),
                    ('type',ctypes.c_int),('status',w.ULONG),('session',w.DWORD),('restartable',w.BOOL)]
    dll = ctypes.WinDLL('Rstrtmgr', use_last_error=True)
    handle, key = w.DWORD(), ctypes.create_unicode_buffer(33)
    rc = dll.RmStartSession(ctypes.byref(handle),0,key)
    if rc:
        raise ctypes.WinError(rc)
    try:
        paths = (w.LPCWSTR*1)(os.path.abspath(path))
        rc = dll.RmRegisterResources(handle,1,paths,0,None,0,None)
        if rc:
            raise ctypes.WinError(rc)
        for _ in range(4):
            needed, count, reason = w.UINT(), w.UINT(), w.DWORD()
            rc = dll.RmGetList(handle,ctypes.byref(needed),ctypes.byref(count),None,ctypes.byref(reason))
            if rc == 0:
                return []
            if rc != 234:
                raise ctypes.WinError(rc)
            items = (Info*needed.value)()
            count.value = needed.value
            rc = dll.RmGetList(handle,ctypes.byref(needed),ctypes.byref(count),items,ctypes.byref(reason))
            if rc == 0:
                kinds = {1:'窗口程序',2:'后台程序',3:'系统服务',4:'资源管理器',5:'控制台程序',1000:'关键系统进程'}
                return [[str(i.process.pid),i.name,i.service or '—',kinds.get(i.type,'其他')] for i in items[:count.value]]
            if rc != 234:
                raise ctypes.WinError(rc)
        raise RuntimeError("占用进程变化过快，请重试")
    finally:
        dll.RmEndSession(handle)


def audio_devices():
    import comtypes
    comtypes.CoInitialize()
    try:
        from pycaw.pycaw import AudioUtilities
        current = AudioUtilities.GetSpeakers()
        return [dict(id=d.id,name=d.FriendlyName,default=bool(current and d.id==current.id))
                for d in AudioUtilities.GetAllDevices(data_flow=0,device_state=1)]
    finally:
        comtypes.CoUninitialize()


def set_audio(device_id):
    import comtypes
    comtypes.CoInitialize()
    try:
        from pycaw.pycaw import AudioUtilities
        from pycaw.constants import ERole
        AudioUtilities.SetDefaultDevice(device_id, roles=[ERole.eConsole, ERole.eMultimedia, ERole.eCommunications])
    finally:
        comtypes.CoUninitialize()
