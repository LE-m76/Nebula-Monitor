"""磁盘清理：白名单路径的只读扫描 + 安全清理。

风险分级（L1 安全清理）：只删除可再生的临时/缓存文件。
- 不碰个人目录（桌面/文档/下载/图片/视频等）
- 不删系统关键目录、程序文件
- 被占用/无权限文件跳过并记录
- 回收站、Windows.old、还原点不在默认清理范围
"""
from __future__ import annotations

import ctypes
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class CleanTarget:
    key: str
    label: str
    category: str
    paths: list[str]
    description: str
    size_bytes: int = 0
    file_count: int = 0
    removable: bool = True
    # 不可逆项：需用户单独确认
    irreversible: bool = False


def _chromium_profiles(user_data: str) -> list[str]:
    """Chromium 系浏览器的全部配置目录（Default、Profile 1、Profile 2…）。"""
    if not os.path.isdir(user_data):
        return []
    out = []
    try:
        for name in os.listdir(user_data):
            if name == "Default" or name.startswith("Profile "):
                full = os.path.join(user_data, name)
                if os.path.isdir(full):
                    out.append(full)
    except OSError:
        pass
    return out


def _browser_cache_paths() -> list[str]:
    """返回常见浏览器缓存目录（只取 Cache，不含书签/密码/历史/登录态）。

    覆盖 Edge / Chrome 的所有配置（多账号）以及 Firefox 的 cache2 目录，
    这些目录里只有网页资源缓存，删除后浏览器会按需重新下载。
    """
    local = os.environ.get("LOCALAPPDATA", "")
    candidates: list[str] = []
    for user_data in (
        os.path.join(local, "Microsoft", "Edge", "User Data"),
        os.path.join(local, "Google", "Chrome", "User Data"),
    ):
        for profile in _chromium_profiles(user_data):
            candidates.append(os.path.join(profile, "Cache"))
            candidates.append(os.path.join(profile, "Code Cache"))
    ff_root = os.path.join(local, "Mozilla", "Firefox", "Profiles")
    if os.path.isdir(ff_root):
        try:
            for name in os.listdir(ff_root):
                candidates.append(os.path.join(ff_root, name, "cache2"))
        except OSError:
            pass
    return [p for p in candidates if os.path.isdir(p)]


def build_targets() -> list[CleanTarget]:
    """构造清理项白名单。路径全部来自环境变量或固定缓存目录。"""
    local = os.environ.get("LOCALAPPDATA", "")
    win_dir = os.environ.get("WINDIR", r"C:\Windows")

    targets = [
        CleanTarget(
            key="user_temp",
            label="用户临时文件",
            category="临时文件",
            paths=[tempfile.gettempdir()],
            description="当前用户 %TEMP% 下的临时文件",
        ),
        CleanTarget(
            key="windows_temp",
            label="系统临时文件",
            category="临时文件",
            paths=[os.path.join(win_dir, "Temp")],
            description="Windows 系统临时目录",
        ),
        CleanTarget(
            key="thumbnails",
            label="缩略图缓存",
            category="缓存",
            paths=[os.path.join(local, "Microsoft", "Windows", "Explorer")],
            description="资源管理器缩略图缓存（删除后自动重建）",
        ),
        CleanTarget(
            key="browser_cache",
            label="浏览器缓存",
            category="缓存",
            paths=_browser_cache_paths(),
            description="Edge / Chrome / Firefox 网页缓存，不含书签、密码与历史记录",
        ),
        CleanTarget(
            key="windows_update",
            label="Windows 更新缓存",
            category="系统缓存",
            paths=[os.path.join(win_dir, "SoftwareDistribution", "Download")],
            description="已下载的更新安装包；清理后不影响已安装补丁",
            removable=True,
        ),
        CleanTarget(
            key="delivery_optimization",
            label="传递优化缓存",
            category="系统缓存",
            paths=[os.path.join(local, "Microsoft", "Windows", "DeliveryOptimization")],
            description="Windows 更新/应用商店的 P2P 分发缓存，可安全删除",
        ),
        CleanTarget(
            key="crash_dumps",
            label="崩溃转储与错误报告",
            category="诊断",
            paths=[
                os.path.join(local, "CrashDumps"),
                os.path.join(local, "Microsoft", "Windows", "WER"),
            ],
            description="程序崩溃转储与 Windows 错误报告，删除不影响使用",
        ),
        CleanTarget(
            key="recycle_bin",
            label="回收站",
            category="其它",
            paths=[],
            description="清空所有驱动器的回收站，删除后无法恢复",
            irreversible=True,
        ),
    ]
    return targets


def _dir_size(path: str) -> tuple[int, int]:
    """统计目录下文件总大小与文件数；跳过无权限/占用项。"""
    total = 0
    count = 0
    root = Path(path)
    if not root.exists():
        return 0, 0
    for dirpath, _dirs, files in os.walk(root, onerror=lambda e: None):
        for name in files:
            fp = os.path.join(dirpath, name)
            try:
                if os.path.islink(fp):
                    continue
                total += os.path.getsize(fp)
                count += 1
            except (OSError, PermissionError):
                continue
    return total, count


def scan(keys=None, progress=None) -> list[CleanTarget]:
    """只读扫描白名单项的大小与文件数。

    keys：只扫描这些 key（None 表示全部）；progress(str)：每项开始前回调显示名。
    """
    targets = build_targets()
    if keys is not None:
        wanted = set(keys)
        targets = [t for t in targets if t.key in wanted]
    for t in targets:
        if progress is not None:
            progress(t.label)
        if t.key == "recycle_bin":
            t.size_bytes, t.file_count = _recycle_bin_size()
            continue
        total = 0
        count = 0
        for p in t.paths:
            if os.path.isdir(p):
                s, c = _dir_size(p)
                total += s
                count += c
        t.size_bytes = total
        t.file_count = count
    return targets


class _SHQUERYRBINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_ulong),
        ("i64Size", ctypes.c_longlong),
        ("i64NumItems", ctypes.c_longlong),
    ]


def _recycle_bin_size() -> tuple[int, int]:
    """通过 Shell API 读取全部驱动器回收站大小与项数。"""
    try:
        import ctypes

        shell32 = ctypes.windll.shell32
        info = _SHQUERYRBINFO()
        info.cbSize = ctypes.sizeof(info)
        # pszRootPath=None 表示所有驱动器
        if shell32.SHQueryRecycleBinW(None, ctypes.byref(info)) == 0:
            return int(max(info.i64Size, 0)), int(max(info.i64NumItems, 0))
    except Exception:
        pass
    return 0, 0


def _empty_recycle_bin() -> bool:
    """静默清空所有驱动器回收站。"""
    try:
        import ctypes

        shell32 = ctypes.windll.shell32
        flags = 0x00000001 | 0x00000002 | 0x00000004
        return shell32.SHEmptyRecycleBinW(None, None, flags) == 0
    except Exception:
        return False


def _remove_dir(path: Path) -> tuple[int, int, int]:
    """递归删除目录内容，返回 (释放字节, 删除项数, 跳过项数)。"""
    freed = 0
    removed = 0
    skipped = 0
    for dirpath, dirnames, files in os.walk(path, topdown=False, onerror=lambda e: None):
        for name in files:
            fp = Path(dirpath) / name
            try:
                if fp.is_symlink():
                    continue
                size = fp.stat().st_size
                fp.unlink()
                freed += size
                removed += 1
            except (OSError, PermissionError, FileNotFoundError):
                skipped += 1
        for name in dirnames:
            dp = Path(dirpath) / name
            try:
                if not dp.is_symlink():
                    dp.rmdir()
                    removed += 1
            except (OSError, PermissionError, FileNotFoundError):
                skipped += 1
    return freed, removed, skipped


def clean_target(target: CleanTarget) -> dict:
    """清理指定目标。删除目录内文件/子目录，保留目录本身。

    返回 {freed_bytes, removed_files, skipped_files, errors}
    """
    if target.key == "recycle_bin":
        size = target.size_bytes
        ok = _empty_recycle_bin()
        return {
            "freed_bytes": size if ok else 0,
            "removed_files": target.file_count if ok else 0,
            "skipped_files": 0 if ok else target.file_count,
            "errors": [] if ok else ["回收站清空失败"],
        }

    freed = 0
    removed = 0
    skipped = 0
    errors: list[str] = []

    for base in target.paths:
        if not os.path.isdir(base):
            continue
        root = Path(base)
        for entry in list(root.iterdir()):
            try:
                if entry.is_symlink():
                    continue
                if entry.is_dir():
                    f, r, s = _remove_dir(entry)
                    freed += f
                    removed += r
                    skipped += s
                    try:
                        entry.rmdir()
                    except OSError:
                        skipped += 1
                else:
                    size = entry.stat().st_size
                    entry.unlink()
                    freed += size
                    removed += 1
            except (OSError, PermissionError, FileNotFoundError):
                skipped += 1
            except Exception as exc:  # noqa: BLE001
                skipped += 1
                errors.append(f"{entry.name}: {exc.__class__.__name__}")

    return {
        "freed_bytes": freed,
        "removed_files": removed,
        "skipped_files": skipped,
        "errors": errors[:20],
    }


def clean_targets(targets: list[CleanTarget], progress=None) -> dict:
    """依次清理多个目标并汇总结果。

    progress(str)：每项开始前回调 ``"序号\t总数\t显示名"``（序号从 1 开始），
    便于界面显示逐项进度。单项失败不影响其它项。
    返回 {freed_bytes, removed_files, skipped_files, errors, items:[{key,label,...}]}
    """
    total = len(targets)
    summary = {"freed_bytes": 0, "removed_files": 0, "skipped_files": 0,
               "errors": [], "items": []}
    for i, t in enumerate(targets, 1):
        if progress is not None:
            progress(f"{i}\t{total}\t{t.label}")
        try:
            res = clean_target(t)
        except Exception as exc:  # noqa: BLE001
            res = {"freed_bytes": 0, "removed_files": 0, "skipped_files": 0,
                   "errors": [f"{t.label}: {exc.__class__.__name__}"]}
        summary["freed_bytes"] += res["freed_bytes"]
        summary["removed_files"] += res["removed_files"]
        summary["skipped_files"] += res["skipped_files"]
        summary["errors"].extend(res["errors"])
        summary["items"].append({"key": t.key, "label": t.label, **res})
    if progress is not None:
        progress(f"{total}\t{total}\t完成")
    summary["errors"] = summary["errors"][:20]
    try:
        from core.records import record_clean
        record_clean("磁盘清理",summary)
    except (OSError, __import__('sqlite3').Error):
        pass
    return summary
