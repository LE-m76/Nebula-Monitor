"""Windows utilities. No force unlocks, process termination, or automatic registry changes."""
import ctypes
from ctypes import wintypes as w
import json
import os
import subprocess
import winreg


def powershell(script, timeout=35):
    import base64
    wrapper = "[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false); $ProgressPreference='SilentlyContinue'; try { & {\n"+script+"\n} } catch { [Console]::Error.WriteLine($_.Exception.Message); exit 1 }"
    encoded = base64.b64encode(wrapper.encode("utf-16le")).decode("ascii")
    result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Mta", "-OutputFormat", "Text", "-EncodedCommand", encoded],
                            capture_output=True, timeout=timeout, creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise RuntimeError(result.stderr.decode("utf-8", errors="replace").strip() or "Windows 查询失败")
    return result.stdout.decode("utf-8-sig", errors="replace").strip()


def bluetooth_devices():
    """列出当前已连接的蓝牙设备。

    走 PnP（Get-PnpDevice + 设备属性），不再用 WinRT 的 AEP 枚举：
    后者在本机实测单次调用超过 30 秒，很容易把整次查询拖到超时。
    """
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
                      battery=$battery[$id.ToLower()];class=$class;connected=$true}
})
ConvertTo-Json -InputObject $rows -Compress -Depth 4
'''
    raw = powershell(script, timeout=40)
    try:
        rows = json.loads(raw or "[]")
    except json.JSONDecodeError:
        return []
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
                return [[str(i.process.pid),i.name,i.service or '—'] for i in items[:count.value]]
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
