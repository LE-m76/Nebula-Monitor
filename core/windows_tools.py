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
    # AEP enumerates both classic and LE devices and reports actual connection state.
    script = r'''
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Devices.Enumeration.DeviceInformation,Windows.Devices.Enumeration,ContentType=WindowsRuntime]
$null = [Windows.Devices.Enumeration.DeviceInformationKind,Windows.Devices.Enumeration,ContentType=WindowsRuntime]
$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' } | Select-Object -First 1
$selector = '(System.Devices.Aep.ProtocolId:="{e0cbf06c-cd8b-4647-bb8a-263b43f0f974}" OR System.Devices.Aep.ProtocolId:="{bb7bb05e-5972-42b5-94fc-76eaa7084d49}") AND System.Devices.Aep.IsConnected:=System.StructuredQueryType.Boolean#True'
$props = [string[]]@('System.Devices.Aep.IsConnected','System.Devices.Aep.DeviceAddress','System.Devices.Aep.ContainerId')
$op = [Windows.Devices.Enumeration.DeviceInformation]::FindAllAsync($selector,$props,[Windows.Devices.Enumeration.DeviceInformationKind]::AssociationEndpoint)
$task = $asTask.MakeGenericMethod([Windows.Devices.Enumeration.DeviceInformationCollection,Windows.Devices.Enumeration,ContentType=WindowsRuntime]).Invoke($null,@($op))
if (-not $task.Wait(40000)) { throw '蓝牙设备查询超时，请检查蓝牙开关后重试' }
$battery = @{}
Get-PnpDevice -PresentOnly -ErrorAction SilentlyContinue | Where-Object { $_.InstanceId -match '^BTH' } | ForEach-Object {
    $p = Get-PnpDeviceProperty -InstanceId $_.InstanceId -KeyName '{104EA319-6EE2-4701-BD47-8DDBF425BBE5} 2' -ErrorAction SilentlyContinue
    if ($null -ne $p.Data -and [int]$p.Data -ge 0 -and [int]$p.Data -le 100) {
        $cid = (Get-PnpDeviceProperty -InstanceId $_.InstanceId -KeyName 'DEVPKEY_Device_ContainerId' -ErrorAction SilentlyContinue).Data
        if ($cid) { $battery[$cid.ToString().ToLower()] = [int]$p.Data }
    }
}
$rows = @($task.Result | ForEach-Object {
    $cid = [string]$_.Properties['System.Devices.Aep.ContainerId']
    $level = $null
    if ($battery.ContainsKey($cid.ToLower())) { $level = $battery[$cid.ToLower()] }
    $transport = if ($_.Id -like 'BluetoothLE#*') { '蓝牙 LE' } else { '经典蓝牙' }
    [PSCustomObject]@{name=$_.Name;transport=$transport;address=[string]$_.Properties['System.Devices.Aep.DeviceAddress'];battery=$level;connected=$true}
})
ConvertTo-Json -InputObject $rows -Compress
'''
    raw = powershell(script, timeout=75)
    rows = json.loads(raw or "[]")
    seen, result = set(), []
    for row in rows:
        key = row["address"] or row["name"]
        if key not in seen:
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
