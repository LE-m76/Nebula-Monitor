"""Windows 优化与系统级操作：DNS 刷新、电源计划、开机自启、一键优化流水线。

约束：只做可逆、非破坏性操作；不写系统策略、不禁用服务、不改动安全设置。
开机自启仅写 HKCU\\...\\Run 单个值，可随时关闭。
"""
from __future__ import annotations

import os
import subprocess
import sys
from typing import Callable

from core import config, disk_cleaner, memory_cleaner
from core.sys_stats import fmt_bytes

_CREATE_NO_WINDOW = 0x08000000
_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_RUN_VALUE = "NebulaMonitor"

POWER_PLANS = {
    "balanced": ("381b4222-f694-41f0-9685-ff5bb260df2e", "平衡"),
    "high": ("8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c", "高性能"),
    "saver": ("a1841308-3541-4fab-bc81-f71556f20b4a", "节能"),
}


def _run(args: list[str], timeout: int = 8) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            args,
            capture_output=True,
            timeout=timeout,
            creationflags=_CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        out = (proc.stdout or b"") + (proc.stderr or b"")
        try:
            text = out.decode("mbcs", errors="replace")
        except Exception:
            text = out.decode("utf-8", errors="replace")
        return proc.returncode, text.strip()
    except Exception as exc:  # noqa: BLE001
        return -1, exc.__class__.__name__


# ---- DNS ----
def flush_dns() -> tuple[bool, str]:
    code, out = _run(["ipconfig", "/flushdns"])
    ok = code == 0
    return ok, "DNS 解析缓存已刷新" if ok else f"刷新失败：{out[:80] or code}"


# ---- 电源计划 ----
def active_power_plan() -> tuple[str, str]:
    """返回 (key, 显示名)，失败时返回 ("", "未知")。"""
    code, out = _run(["powercfg", "/getactivescheme"])
    if code != 0:
        return "", "未知"
    for key, (guid, label) in POWER_PLANS.items():
        if guid.lower() in out.lower():
            return key, label
    return "", out.strip()[:40] or "未知"


def set_power_plan(key: str) -> tuple[bool, str]:
    if key not in POWER_PLANS:
        return False, "未知电源计划"
    guid, label = POWER_PLANS[key]
    code, out = _run(["powercfg", "/setactive", guid])
    return code == 0, f"已切换到「{label}」" if code == 0 else f"切换失败：{out[:80]}"


# ---- 开机自启 ----
def _launch_command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --minimized'
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    exe = pyw if os.path.exists(pyw) else sys.executable
    return f'"{exe}" "{os.path.join(root, "run.py")}" --minimized'


def autostart_enabled() -> bool:
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as key:
            try:
                winreg.QueryValueEx(key, _RUN_VALUE)
                return True
            except FileNotFoundError:
                return False
    except Exception:
        return False


def set_autostart(enabled: bool) -> bool:
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE
        ) as key:
            if enabled:
                winreg.SetValueEx(
                    key, _RUN_VALUE, 0, winreg.REG_SZ, _launch_command()
                )
            else:
                try:
                    winreg.DeleteValue(key, _RUN_VALUE)
                except FileNotFoundError:
                    pass
        return True
    except Exception:
        return False


# ---- 一键优化 ----
_TEMP_KEYS = ("user_temp", "windows_temp", "thumbnails")


def run_optimization(
    tasks: dict[str, bool],
    cfg: "config.Settings | None" = None,
    log: Callable[[str], None] | None = None,
    step: Callable[[str, str, str], None] | None = None,
) -> dict:
    """按勾选执行优化，返回统计。tasks 键：memory / temp / dns / power。

    每个步骤独立 try，单步失败不影响其它步骤。
    log(str)：逐行日志；step(key, state, detail)：步骤状态，
    state 为 running / done / failed，detail 为简短结果文字（可为空）。
    """
    cfg = cfg or config.get_settings()
    say = log or (lambda _s: None)
    mark = step or (lambda _k, _s, _d="": None)
    report: list[dict] = []
    freed_total = 0

    if tasks.get("memory"):
        mark("memory", "running", "")
        try:
            say("正在释放内存…")
            result = memory_cleaner.clean_memory(cfg)
            freed = result["freed_bytes"]
            freed_total += freed
            say(f"  内存：释放 {fmt_bytes(freed)}，处理 {result['processed']} 个进程")
            if not result.get("is_admin"):
                say("  提示：非管理员运行，仅裁剪了进程工作集")
            report.append({"name": "内存", "ok": True, "freed": freed})
            mark("memory", "done", f"释放 {fmt_bytes(freed)}")
        except Exception as exc:  # noqa: BLE001
            say(f"  内存：失败（{exc.__class__.__name__}）")
            report.append({"name": "内存", "ok": False})
            mark("memory", "failed", exc.__class__.__name__)

    if tasks.get("temp"):
        mark("temp", "running", "")
        try:
            say("正在清理临时文件…")
            # 只扫描需要的几项，避免把浏览器缓存、更新缓存也扫一遍
            targets = disk_cleaner.scan(keys=_TEMP_KEYS)
            freed = 0
            removed = 0
            for t in targets:
                if t.size_bytes <= 0:
                    continue
                res = disk_cleaner.clean_target(t)
                freed += res["freed_bytes"]
                removed += res["removed_files"]
                say(f"  {t.label}：{fmt_bytes(res['freed_bytes'])}，{res['removed_files']} 项")
            freed_total += freed
            say(f"  临时文件：共释放 {fmt_bytes(freed)}，删除 {removed} 项")
            report.append({"name": "临时文件", "ok": True, "freed": freed})
            mark("temp", "done", f"释放 {fmt_bytes(freed)}")
        except Exception as exc:  # noqa: BLE001
            say(f"  临时文件：失败（{exc.__class__.__name__}）")
            report.append({"name": "临时文件", "ok": False})
            mark("temp", "failed", exc.__class__.__name__)

    if tasks.get("dns"):
        mark("dns", "running", "")
        say("正在刷新 DNS 缓存…")
        ok, msg = flush_dns()
        say(f"  {msg}")
        report.append({"name": "DNS", "ok": ok})
        mark("dns", "done" if ok else "failed", "已刷新" if ok else "刷新失败")

    if tasks.get("power"):
        mark("power", "running", "")
        say("正在切换电源计划…")
        ok, msg = set_power_plan("high")
        say(f"  {msg}")
        report.append({"name": "电源计划", "ok": ok})
        mark("power", "done" if ok else "failed", "已切换" if ok else "切换失败")

    ok_count = sum(1 for r in report if r["ok"])
    say(f"完成：{ok_count}/{len(report)} 项成功，累计释放 {fmt_bytes(freed_total)}")
    return {"freed_bytes": freed_total, "steps": report, "ok": ok_count,
            "total": len(report)}
