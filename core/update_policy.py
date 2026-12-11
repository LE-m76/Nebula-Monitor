"""Windows 自动更新策略：读取、禁用与恢复（系统级，需管理员权限）。

只操作本机组策略值 ``HKLM\\SOFTWARE\\Policies\\Microsoft\\Windows\\WindowsUpdate\\AU``
下的 ``NoAutoUpdate``。禁用前会把原值备份到 ``NebulaMonitorPreviousNoAutoUpdate``
（``"absent"`` 表示原来没有该值，``"0"`` 表示原值为 0），恢复时据此还原并删除备份。
只有由本程序写入（存在备份）的策略才允许恢复；其它来源设置的策略一律不动。

所有函数都会读写注册表，界面层应在后台线程调用。
"""
import winreg

POLICY_KEY = r"SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU"
POLICY_VALUE = "NoAutoUpdate"
BACKUP_VALUE = "NebulaMonitorPreviousNoAutoUpdate"
POLICY_PATH = "HKLM\\" + POLICY_KEY + "\\" + POLICY_VALUE

_OWN_BACKUPS = (("absent", winreg.REG_SZ), ("0", winreg.REG_SZ))


def _read(key, name):
    try:
        return winreg.QueryValueEx(key, name)
    except FileNotFoundError:
        return None


def _state(key):
    """返回 (blocked, ours)：策略是否禁用自动更新；是否由本程序设置（可恢复）。"""
    policy = _read(key, POLICY_VALUE)
    previous = _read(key, BACKUP_VALUE)
    blocked = policy == (1, winreg.REG_DWORD)
    return blocked, blocked and previous in _OWN_BACKUPS


def update_policy_state():
    """返回 (blocked, ours)。策略键不存在时视为未禁用。"""
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, POLICY_KEY, 0,
                            winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            return _state(key)
    except FileNotFoundError:
        return False, False


def set_automatic_updates_blocked(blocked):
    """禁用（True）或恢复（False）自动更新，返回新的 (blocked, ours)。

    禁用：仅当当前没有其它策略值（或为 0）时写入，并备份原值；
    恢复：仅当策略由本程序写入时，按备份还原。失败时回滚，不留下半截状态。
    """
    access = winreg.KEY_READ | winreg.KEY_WRITE | winreg.KEY_WOW64_64KEY
    open_key = winreg.CreateKeyEx if blocked else winreg.OpenKey
    with open_key(winreg.HKEY_LOCAL_MACHINE, POLICY_KEY, 0, access) as key:
        now_blocked, ours = _state(key)
        if blocked:
            if now_blocked:
                return now_blocked, ours
            before = _read(key, POLICY_VALUE)
            if before not in (None, (0, winreg.REG_DWORD)) or _read(key, BACKUP_VALUE) is not None:
                raise RuntimeError("已有其他更新策略或有未完成的策略变更，请在 Windows 中核对")
            winreg.SetValueEx(key, BACKUP_VALUE, 0, winreg.REG_SZ, "absent" if before is None else "0")
            try:
                winreg.SetValueEx(key, POLICY_VALUE, 0, winreg.REG_DWORD, 1)
            except OSError:
                winreg.DeleteValue(key, BACKUP_VALUE)
                raise
        else:
            if not ours:
                raise RuntimeError("此策略由其他来源设置，或已发生变化")
            previous, _ = _read(key, BACKUP_VALUE)
            if previous == "absent":
                winreg.DeleteValue(key, POLICY_VALUE)
            else:
                winreg.SetValueEx(key, POLICY_VALUE, 0, winreg.REG_DWORD, 0)
            try:
                winreg.DeleteValue(key, BACKUP_VALUE)
            except OSError:
                winreg.SetValueEx(key, POLICY_VALUE, 0, winreg.REG_DWORD, 1)
                raise
        return _state(key)
