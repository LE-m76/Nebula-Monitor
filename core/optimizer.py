"""Windows 优化与系统级操作：DNS 刷新、电源计划、开机自启、一键优化流水线。

约束：一键优化只做可逆、非破坏性操作；不写系统策略、不禁用服务、不改动安全设置。
开机自启仅写 HKCU\\...\\Run 单个值，可随时关闭。
（Windows 自动更新策略是独立的、需用户确认的系统级开关，见 ``core.update_policy``。）

本模块还提供优化页「系统健康」所需的只读探测：临时文件体积、启动项数量、
上次优化记录，以及据此估算的健康分。这些函数可能读注册表或遍历目录，
应在后台线程调用。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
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


# ---- 健康探测（只读，后台线程调用） ----
_TEMP_KEYS = ("user_temp", "windows_temp", "thumbnails")
_LAST_RUN_FILE = "optimize_last.json"


def temp_size(*, cancel=None) -> int:
    """一键优化「清理临时文件」可处理的体积（只读扫描）。"""
    return sum(max(t.size_bytes, 0) for t in disk_cleaner.scan(keys=_TEMP_KEYS, cancel=cancel, snapshot=False))


def startup_counts() -> tuple[int, int]:
    """返回 (已启用, 总数) 的注册表 Run 启动项数量；读取失败返回 (-1, -1)。"""
    try:
        from core.windows_tools import startup_entries

        rows = startup_entries()
    except Exception:  # noqa: BLE001
        return -1, -1
    return sum(1 for r in rows if not r.get("disabled")), len(rows)


def _last_run_path() -> str:
    return os.path.join(config._config_dir(), _LAST_RUN_FILE)  # noqa: SLF001


def last_run() -> dict | None:
    """上次一键优化的摘要：time / ok / total / freed_bytes / seconds。"""
    try:
        with open(_last_run_path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) and "time" in data else None
    except (OSError, ValueError):
        return None


def _save_last_run(summary: dict) -> None:
    try:
        with open(_last_run_path(), "w", encoding="utf-8") as f:
            json.dump(summary, f, ensure_ascii=False)
    except OSError:
        pass


def health_score(mem_percent: float | None, disk_free_percent: float | None,
                 temp_bytes: int | None, startup_enabled: int | None) -> tuple[int, list[str]]:
    """粗略的系统健康分（0–100）与扣分原因；缺失的指标不扣分。"""
    score = 100.0
    reasons: list[str] = []
    if mem_percent is not None:
        if mem_percent >= 60:
            score -= min(40.0, (mem_percent - 60) * 1.0 + 5)
            reasons.append("内存占用过高" if mem_percent >= 85 else "内存占用偏高")
    if disk_free_percent is not None:
        if disk_free_percent < 10:
            score -= 30
            reasons.append("系统盘空间不足")
        elif disk_free_percent < 20:
            score -= 15
            reasons.append("系统盘空间偏少")
    if temp_bytes is not None:
        if temp_bytes >= 2 * 1024 ** 3:
            score -= 15
            reasons.append("临时文件较多")
        elif temp_bytes >= 500 * 1024 ** 2:
            score -= 8
            reasons.append("可清理临时文件")
    if startup_enabled is not None and startup_enabled >= 0:
        if startup_enabled > 12:
            score -= 10
            reasons.append("启动项过多")
        elif startup_enabled > 8:
            score -= 5
            reasons.append("启动项偏多")
    return max(0, min(100, round(score))), reasons


# ---- 一键优化 ----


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
    t0 = time.monotonic()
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
            skipped = 0
            for t in targets:
                if t.size_bytes <= 0:
                    continue
                res = disk_cleaner.clean_target(t)
                freed += res["freed_bytes"]
                removed += res["removed_files"]
                skipped += res["skipped_files"]
                say(f"  {t.label}：{fmt_bytes(res['freed_bytes'])}，{res['removed_files']} 项")
            freed_total += freed
            say(f"  临时文件：共释放 {fmt_bytes(freed)}，删除 {removed} 项，跳过 {skipped} 项")
            ok = not skipped or bool(removed)
            report.append({"name": "临时文件", "ok": ok, "freed": freed, "skipped": skipped})
            detail = f"释放 {fmt_bytes(freed)}" + (f" · 跳过 {skipped} 项" if skipped else "")
            mark("temp", "done" if ok else "failed", detail)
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
    summary = {"time": time.time(), "ok": ok_count, "total": len(report),
               "freed_bytes": freed_total, "seconds": round(time.monotonic() - t0, 1)}
    _save_last_run(summary)
    return {**summary, "steps": report}
