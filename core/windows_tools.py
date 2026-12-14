"""Windows utilities. No force unlocks, process termination, or automatic registry changes."""
import ctypes
from ctypes import wintypes as w
import json
import os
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
$selector = '(System.Devices.Aep.ProtocolId:="{e0cbf06c-cd8b-4647-bb8a-263b43f0f974}" OR System.Devices.Aep.ProtocolId:="{bb7bb05e-5972-42b5-94fc-76eaa7084d49}") AND System.Devices.Aep.IsConnected:=System.StructuredQueryType.Boolean#True'
$props = [string[]]@('System.Devices.Aep.IsConnected','System.Devices.Aep.IsPaired','System.Devices.Aep.DeviceAddress','System.Devices.Aep.ContainerId','System.Devices.Aep.Manufacturer','System.Devices.Aep.ModelName','System.Devices.Aep.Bluetooth.Cod.Major','System.Devices.Aep.Bluetooth.Cod.Minor','System.Devices.Aep.Bluetooth.Le.Appearance')
$op = [Windows.Devices.Enumeration.DeviceInformation]::FindAllAsync($selector,$props,[Windows.Devices.Enumeration.DeviceInformationKind]::AssociationEndpoint)
$task = $asTask.MakeGenericMethod([Windows.Devices.Enumeration.DeviceInformationCollection,Windows.Devices.Enumeration,ContentType=WindowsRuntime]).Invoke($null,@($op))
if (-not $task.Wait(40000)) { throw '蓝牙设备查询超时，请检查蓝牙开关后重试' }
# PowerShell 会把 WinRT 属性字典展开成键值对，不能直接按键索引，先转成哈希表
$rows = @($task.Result | ForEach-Object {
    $p = @{}
    foreach ($kv in $_.Properties) { $p[$kv.Key] = $kv.Value }
    [PSCustomObject]@{
        name = $_.Name; device_id = $_.Id; le = [bool]($_.Id -like 'BluetoothLE#*')
        address = [string]$p['System.Devices.Aep.DeviceAddress']
        container = ([string]$p['System.Devices.Aep.ContainerId']).Trim('{}').ToLower()
        paired = [bool]$p['System.Devices.Aep.IsPaired']
        manufacturer = [string]$p['System.Devices.Aep.Manufacturer']
        model = [string]$p['System.Devices.Aep.ModelName']
        cod_major = $p['System.Devices.Aep.Bluetooth.Cod.Major']
        cod_minor = $p['System.Devices.Aep.Bluetooth.Cod.Minor']
        appearance = $p['System.Devices.Aep.Bluetooth.Le.Appearance']
        battery = $null; hints = @()
    }
})
$wanted = @{}
foreach ($r in $rows) { if ($r.container) { $wanted[$r.container] = $true } }
if ($wanted.Count) {
    # 一次批量读取：容器 ID 用于把电量与设备类别（键盘 / 鼠标 / 音频端点）归到同一台设备
    $devs = @(Get-PnpDevice -PresentOnly -ErrorAction SilentlyContinue | Where-Object { $_.InstanceId -match '^(BTH|HID\\)' -or $_.Class -in @('Keyboard','Mouse','AudioEndpoint','MEDIA') })
    if ($devs.Count) {
        $byId = @{}; foreach ($d in $devs) { $byId[$d.InstanceId] = $d }
        $cont = @{}; $bat = @{}
        Get-PnpDeviceProperty -InstanceId @($devs.InstanceId) -KeyName @('DEVPKEY_Device_ContainerId','{104EA319-6EE2-4701-BD47-8DDBF425BBE5} 2') -ErrorAction SilentlyContinue | ForEach-Object {
            if ($null -eq $_.Data) { return }
            if ($_.KeyName -eq 'DEVPKEY_Device_ContainerId') { $cont[$_.InstanceId] = ([string]$_.Data).Trim('{}').ToLower() }
            else { $bat[$_.InstanceId] = [int]$_.Data }
        }
        $levels = @{}; $hints = @{}
        foreach ($id in $cont.Keys) {
            $c = $cont[$id]
            if (-not $wanted.ContainsKey($c)) { continue }
            if ($bat.ContainsKey($id) -and $bat[$id] -ge 0 -and $bat[$id] -le 100) { $levels[$c] = $bat[$id] }
            if (-not $hints.ContainsKey($c)) { $hints[$c] = @() }
            $hints[$c] += ([string]$byId[$id].Class + '|' + [string]$byId[$id].FriendlyName)
        }
        foreach ($r in $rows) {
            if ($levels.ContainsKey($r.container)) { $r.battery = $levels[$r.container] }
            if ($hints.ContainsKey($r.container)) { $r.hints = @($hints[$r.container]) }
        }
    }
}
ConvertTo-Json -InputObject $rows -Compress -Depth 4
'''

# 名称关键字 → 设备类别（按顺序匹配，越具体越靠前）
_BT_NAME_HINTS = (
    ("gamepad", ("controller", "gamepad", "joystick", "joy-con", "dualsense", "dualshock", "xbox", "手柄", "8bitdo")),
    ("keyboard", ("keyboard", "键盘", "mx keys", "k380", "k780")),
    ("mouse", ("mouse", "鼠标", "mx master", "mx anywhere", "trackpad", "trackball")),
    ("speaker", ("speaker", "soundbar", "音箱", "音响", "boombox", "soundlink", "jbl flip", "jbl charge", "jbl go")),
    ("headset", ("buds", "airpods", "earbud", "headphone", "headset", "耳机", "耳麦", "freebuds", "wh-", "wf-",
                 "beats", "pods", "soundcore life", "jabra")),
    ("phone", ("phone", "iphone", "galaxy", "pixel", "手机", "redmi", "xiaomi", "huawei", "honor", "oppo", "vivo", "oneplus")),
)


def _bt_category(row):
    """推断设备类别：headset / speaker / keyboard / mouse / gamepad / phone / other。"""
    name = (row.get("name") or "").casefold()
    for kind in ("gamepad",):
        if any(k in name for k in dict(_BT_NAME_HINTS)[kind]):
            return kind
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
    if appearance in (961,):
        return "keyboard"
    if appearance in (962, 963) or cat == 0x0F and appearance & 0x3F == 2:
        return "mouse"
    if appearance in (964, 965):
        return "gamepad"
    if cat == 0x01:
        return "phone"
    if cat == 0x21:
        return "speaker"
    if cat in (0x25, 0x0D):
        return "headset"
    classes = [h.split("|", 1) for h in row.get("hints") or []]
    kinds = {c.casefold() for c, *_ in classes}
    if "keyboard" in kinds and "mouse" not in kinds:
        return "keyboard"
    if "mouse" in kinds and "keyboard" not in kinds:
        return "mouse"
    audio = " ".join(n for c, *n in classes if c.casefold() == "audioendpoint" for n in n).casefold()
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
    """通过 PnP 读取当前存在的设备，作为 WinRT 查询失败时的回退。"""
    script = r'''
$ErrorActionPreference = 'Continue'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$batKey = '{104EA319-6EE2-4701-BD47-8DDBF425BBE5} 2'
$devs = @(Get-PnpDevice -PresentOnly -ErrorAction SilentlyContinue |
    Where-Object { $_.InstanceId -match '^BTH(ENUM|LE)\\Dev_[0-9A-Fa-f]{12}' -and $_.Status -eq 'OK' })
$battery = @{}
if ($devs.Count -gt 0) {
    $ids = [string[]]($devs | ForEach-Object { $_.InstanceId })
    foreach ($p in (Get-PnpDeviceProperty -InstanceId $ids -KeyName $batKey -ErrorAction SilentlyContinue)) {
        try {
            if ($null -ne $p.Data -and [int]$p.Data -ge 0 -and [int]$p.Data -le 100) {
                $battery[$p.InstanceId.ToLower()] = [int]$p.Data
            }
        } catch { }
    }
    # 批量查询偶尔会漏掉个别设备，对缺失项再补一次
    $missing = @($devs | Where-Object { -not $battery.ContainsKey($_.InstanceId.ToLower()) } |
        ForEach-Object { $_.InstanceId })
    if ($missing.Count -gt 0 -and $missing.Count -lt $ids.Count) {
        foreach ($p in (Get-PnpDeviceProperty -InstanceId ([string[]]$missing) -KeyName $batKey -ErrorAction SilentlyContinue)) {
            try {
                if ($null -ne $p.Data -and [int]$p.Data -ge 0 -and [int]$p.Data -le 100) {
                    $battery[$p.InstanceId.ToLower()] = [int]$p.Data
                }
            } catch { }
        }
    }
}
# 设备类别：同一容器下的键盘/鼠标/音频节点能反映这台蓝牙设备到底是什么
$kindByContainer = @{}
$interest = @('Keyboard','Mouse','AudioEndpoint','Media','Image','Camera','PortableDevice')
$typed = @(Get-PnpDevice -PresentOnly -ErrorAction SilentlyContinue |
    Where-Object { $interest -contains $_.Class })
if ($typed.Count -gt 0) {
    $clsByInst = @{}
    foreach ($t in $typed) { $clsByInst[$t.InstanceId] = $t.Class }
    # 复合设备会同时出现键盘/鼠标节点，按优先级取更能代表设备的那一个
    $rank = @{ 'keyboard' = 5; 'mouse' = 4; 'audioendpoint' = 3; 'media' = 2;
               'image' = 1; 'camera' = 1; 'portabledevice' = 1 }
    foreach ($p in (Get-PnpDeviceProperty -InstanceId ([string[]]($typed | ForEach-Object { $_.InstanceId })) `
            -KeyName 'DEVPKEY_Device_ContainerId' -ErrorAction SilentlyContinue)) {
        if (-not $p.Data -or -not $clsByInst.ContainsKey($p.InstanceId)) { continue }
        $cid = $p.Data.ToString().ToLower()
        $cls = $clsByInst[$p.InstanceId]
        $cur = $kindByContainer[$cid]
        if (-not $cur -or $rank[$cls.ToLower()] -gt $rank[$cur.ToLower()]) {
            $kindByContainer[$cid] = $cls
        }
    }
}
$containerOf = @{}
if ($devs.Count -gt 0) {
    foreach ($p in (Get-PnpDeviceProperty -InstanceId ([string[]]($devs | ForEach-Object { $_.InstanceId })) `
            -KeyName 'DEVPKEY_Device_ContainerId' -ErrorAction SilentlyContinue)) {
        if ($p.Data) { $containerOf[$p.InstanceId.ToLower()] = $p.Data.ToString().ToLower() }
    }
}
$rows = @($devs | ForEach-Object {
    $id = $_.InstanceId
    $addr = $null
    if ($id -match 'Dev_([0-9A-Fa-f]{12})') {
        $hex = $matches[1].ToUpper()
        $addr = (($hex -split '(.{2})' | Where-Object { $_ }) -join ':')
    }
    $transport = if ($id -like 'BTHLE*') { '蓝牙 LE' } else { '经典蓝牙' }
    $cid = $containerOf[$id.ToLower()]
    $class = ''
    if ($cid -and $kindByContainer.ContainsKey($cid)) { $class = $kindByContainer[$cid] }
    [PSCustomObject]@{name=[string]$_.FriendlyName;transport=$transport;address=$addr;
                      battery=$battery[$id.ToLower()];class=$class;connected=$null}
})
ConvertTo-Json -InputObject $rows -Compress -Depth 4
'''
    raw = powershell(script, timeout=20, cancel=cancel)
    rows = json.loads(raw or "[]")
    if isinstance(rows, dict):
        rows = [rows]
    seen, result = set(), []
    for row in rows:
        key = (row.get("address") or row.get("name") or "").lower()
        if not key or key in seen:
            continue
        seen.add(key)
        result.append(row)
    return result


def bluetooth_devices(*, cancel=None):
    """枚举当前已连接的蓝牙设备（经典 + LE）。

    返回按名称排序的字典列表：name, device_id, transport（经典蓝牙 / 低功耗 LE）,
    transports, le, address（大写）, battery（0–100 或 None）, connected, paired,
    manufacturer, model, category（headset / speaker / keyboard / mouse / gamepad /
    phone / other）。同一地址的多个端点会合并为一台设备。
    """
    try:
        rows = json.loads(powershell(_BT_SCRIPT, timeout=56, cancel=cancel) or "[]")
    except (RuntimeError, subprocess.TimeoutExpired, ValueError):
        rows = _bluetooth_pnp_devices(cancel=cancel)
        for row in rows:
            row["le"] = row.get("transport") == "蓝牙 LE"
            row["hints"] = [row["class"]] if row.get("class") else []
            row["connected"] = None
    if isinstance(rows, dict):
        rows = [rows]
    devices = {}
    for row in rows:
        row["address"] = (row.get("address") or "").upper()
        row["transports"] = ["低功耗 LE" if row.get("le") else "经典蓝牙"]
        key = row["address"] or row.get("container") or row.get("device_id") or row.get("name")
        previous = devices.setdefault(key, row)
        if previous is row:
            continue
        for field in ("battery", "manufacturer", "model", "name", "cod_major", "cod_minor", "appearance"):
            if previous.get(field) in (None, "", 0) and row.get(field) not in (None, "", 0):
                previous[field] = row[field]
        previous["hints"] = list(previous.get("hints") or []) + list(row.get("hints") or [])
        for t in row["transports"]:
            if t not in previous["transports"]:
                previous["transports"].append(t)
    result = []
    for row in devices.values():
        row.setdefault("connected", True)
        row["transport"] = row["transports"][0] if len(row["transports"]) == 1 else "经典 + LE"
        row["category"] = _bt_category(row)
        result.append(row)
    return sorted(result, key=lambda r: (r.get("name") or "").casefold())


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
