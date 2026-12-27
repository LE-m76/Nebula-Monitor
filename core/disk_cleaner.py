"""磁盘清理：白名单路径的只读扫描 + 安全清理。

风险分级（参考 BleachBit / Windows 存储感知）：
- L1 safe   只删可再生的临时/缓存文件，删完应用会自己重建；
- L2 caution 可删但有小副作用（如 Prefetch 删除后首次启动略慢、图标缓存需重启资源管理器）；
- L3 irreversible 回收站需单独确认，Windows.old 仅只读估算。
- 不碰个人目录（桌面/文档/下载/图片/视频等）
- 不删系统关键目录、程序文件
- 被占用/无权限文件跳过并记录
"""
from __future__ import annotations

import ctypes
import fnmatch
import os
import heapq
import json
import stat
import time
import zlib
from concurrent.futures import CancelledError, ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path

SAFE, CAUTION, IRREVERSIBLE = "safe", "caution", "irreversible"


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
    # 风险等级：safe / caution / irreversible
    risk: str = SAFE
    # 默认是否勾选（不可逆项默认不勾）
    default_on: bool = True
    # 只处理目录下匹配这些通配符的文件（为空表示整个目录）
    globs: tuple[str, ...] = ()
    # 不可逆项：需用户单独确认（保留该字段以兼容旧调用）
    irreversible: bool = False
    min_days: int = 0
    protected: int = 0
    unreadable: int = 0
    preview: list[tuple[int, str]] = field(default_factory=list)
    # 分块压缩快照，仅在当前进程内保存，避免为每个候选文件常驻 Python 对象。
    _blocks: list[bytes] = field(default_factory=list, repr=False)
    _roots: tuple[str, ...] = field(default=(), repr=False)
    _ready: bool = field(default=False, repr=False)

    def __post_init__(self):
        if self.irreversible:
            self.risk = IRREVERSIBLE
            self.default_on = False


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
            candidates.append(os.path.join(profile, "GPUCache"))
    for profile in _chromium_profiles(os.path.join(local, "BraveSoftware", "Brave-Browser", "User Data")):
        candidates.extend(os.path.join(profile, name) for name in ("Cache", "Code Cache", "GPUCache"))
    ff_root = os.path.join(local, "Mozilla", "Firefox", "Profiles")
    if os.path.isdir(ff_root):
        try:
            for name in os.listdir(ff_root):
                candidates.append(os.path.join(ff_root, name, "cache2"))
        except OSError:
            pass
    return [p for p in candidates if os.path.isdir(p)]


def _dev_cache_paths() -> list[str]:
    """包管理器的下载缓存（删除后下次安装会重新下载，不影响已装软件）。"""
    local = os.environ.get("LOCALAPPDATA", "")
    appdata = os.environ.get("APPDATA", "")
    home = os.path.expanduser("~")
    candidates = [
        os.path.join(local, "npm-cache", "_cacache"),
        os.path.join(appdata, "npm-cache", "_cacache"),
        os.path.join(home, ".npm", "_cacache"),
        os.path.join(local, "pip", "Cache"),
        os.path.join(local, "Yarn", "Cache"),
        os.path.join(local, "uv", "cache", "wheels-v5"),
    ]
    return [p for p in candidates if os.path.isdir(p)]


def _gpu_cache_paths() -> list[str]:
    local = os.environ.get("LOCALAPPDATA", "")
    candidates = [
        os.path.join(local, "D3DSCache"),
        os.path.join(local, "NVIDIA", "DXCache"),
        os.path.join(local, "NVIDIA", "GLCache"),
        os.path.join(local, "AMD", "DxCache"),
    ]
    return [p for p in candidates if os.path.isdir(p)]


def build_targets() -> list[CleanTarget]:
    """构造清理项白名单。路径全部来自环境变量或固定缓存目录。"""
    local = os.environ.get("LOCALAPPDATA", "")
    win_dir = os.environ.get("WINDIR", r"C:\Windows")
    system_drive = os.environ.get("SystemDrive", r"C:\\")
    explorer_dir = os.path.join(local, "Microsoft", "Windows", "Explorer")

    targets = [
        CleanTarget(
            key="user_temp",
            label="用户临时文件",
            category="临时文件",
            paths=[os.path.join(local, "Temp")], min_days=7,
            description="用户本地 Temp 目录，保留最近 7 天的文件",
        ),
        CleanTarget(
            key="windows_temp",
            label="系统临时文件",
            category="临时文件",
            paths=[os.path.join(win_dir, "Temp")], min_days=7,
            description="Windows 临时目录，保留最近 7 天的文件",
        ),
        CleanTarget(
            key="thumbnails",
            label="缩略图缓存",
            category="缓存",
            paths=[explorer_dir],
            globs=("thumbcache_*.db",),
            description="资源管理器缩略图缓存（删除后自动重建）",
        ),
        CleanTarget(
            key="browser_cache",
            label="浏览器缓存",
            category="缓存",
            paths=_browser_cache_paths(), min_days=1,
            description="Edge / Chrome / Brave / Firefox 网页缓存，不含书签、密码与历史记录",
        ),
        CleanTarget(
            key="icon_cache",
            label="图标缓存",
            category="缓存",
            paths=[explorer_dir],
            globs=("iconcache_*.db",),
            risk=CAUTION,
            default_on=False,
            description="桌面与资源管理器的图标缓存；清理后需重启资源管理器才会重新生成",
        ),
        CleanTarget(
            key="gpu_shader_cache",
            label="显卡着色器缓存",
            category="缓存",
            paths=_gpu_cache_paths(), min_days=1,
            description="DirectX / NVIDIA / AMD 着色器缓存，删除后游戏首次启动会略慢",
        ),
        CleanTarget(
            key="font_cache",
            label="字体缓存",
            category="缓存",
            paths=[os.path.join(local, "Microsoft", "Windows", "FontCache")],
            description="系统字体缓存，删除后开机由系统自动重建",
        ),
        CleanTarget(
            key="windows_update", min_days=14, risk=CAUTION, default_on=False,
            label="Windows 更新缓存",
            category="系统缓存",
            paths=[os.path.join(win_dir, "SoftwareDistribution", "Download")],
            description="已下载的更新安装包；清理后不影响已安装补丁",
        ),
        CleanTarget(
            key="delivery_optimization", min_days=14, risk=CAUTION, default_on=False,
            label="传递优化缓存",
            category="系统缓存",
            paths=[os.path.join(local, "Microsoft", "Windows", "DeliveryOptimization")],
            description="Windows 更新/应用商店的 P2P 分发缓存，可安全删除",
        ),
        CleanTarget(
            key="dev_cache",
            label="开发工具缓存",
            category="应用缓存",
            paths=_dev_cache_paths(), min_days=7, risk=CAUTION, default_on=False,
            description="npm / pip / Yarn / uv 的下载缓存，不影响已安装的依赖",
        ),
        CleanTarget(
            key="windows_logs", globs=("*.log", "*.log.*", "*.etl", "*.cab"), min_days=14, risk=CAUTION, default_on=False,
            label="系统日志",
            category="诊断",
            paths=[os.path.join(win_dir, "Logs")],
            description="Windows 组件日志（CBS、DISM 等）；正在被占用的日志会自动跳过",
        ),
        CleanTarget(
            key="crash_dumps", min_days=14, risk=CAUTION, default_on=False,
            label="崩溃转储与错误报告",
            category="诊断",
            paths=[
                os.path.join(local, "CrashDumps"),
                os.path.join(local, "Microsoft", "Windows", "WER"),
                os.path.join(win_dir, "Minidump"),
            ],
            description="程序崩溃转储与 Windows 错误报告，删除不影响使用",
        ),
        CleanTarget(
            key="prefetch", min_days=30, globs=("*.pf",),
            label="预读取文件",
            category="系统缓存",
            paths=[os.path.join(win_dir, "Prefetch")],
            risk=CAUTION,
            default_on=False,
            description="应用预读取记录；删除后最初几次启动会稍慢，之后自动重建",
        ),
        CleanTarget(
            key="recycle_bin",
            label="回收站",
            category="其它",
            paths=[],
            description="清空所有驱动器的回收站，删除后无法恢复",
            irreversible=True,
        ),
        CleanTarget(
            key="windows_old",
            label="旧版本 Windows 备份",
            category="其它",
            paths=[os.path.join(system_drive, os.sep, "Windows.old")],
            removable=False,
            description="仅统计。请在 Windows 存储设置中管理系统回退文件",
            irreversible=True,
        ),
    ]
    for t in targets:
        t.paths = list(dict.fromkeys(os.path.normpath(p) for p in t.paths if os.path.isabs(p)))
    return targets


# Temp 可能含恢复副本、开发项目和仍在使用的解压版程序。
_TEMP_SKIP = frozenset({".git", ".svn", "node_modules", ".venv", "venv", "autosave", "recovery"})
_PERSONAL = frozenset({
    ".doc", ".docx", ".ppt", ".pptx", ".xls", ".xlsx", ".pdf", ".rtf", ".odt", ".csv",
    ".psd", ".ai", ".dwg", ".blend", ".db", ".sqlite", ".sqlite3", ".kdbx", ".key", ".pem",
    ".asd", ".wbk", ".bak", ".sav", ".part", ".crdownload", ".download",
})


def _redirected(st):
    return stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400


def _valid_root(path: str) -> bool:
    # 不能将相对路径、整个盘、网络共享或联接点作为清理根。
    root = Path(path)
    if not root.is_absolute() or root == root.parent or path.startswith("\\\\"):
        return False
    if ".." in root.parts:
        return False
    return all(not _redirected(os.lstat(p)) for p in (root, *root.parents))


def _candidates(target, cancel):
    cutoff = time.time_ns() - target.min_days * 86400 * 10**9
    temporary = target.key in {"user_temp", "windows_temp"}
    for index, root in enumerate(target._roots):
        try:
            if not _valid_root(root):
                target.protected += 1
                continue
        except FileNotFoundError:
            continue
        except OSError:
            target.unreadable += 1
            continue
        pending = [root]
        while pending:
            if cancel is not None and cancel.is_set():
                raise CancelledError()
            folder = pending.pop()
            try:
                with os.scandir(folder) as entries:
                    for entry in entries:
                        if cancel is not None and cancel.is_set():
                            raise CancelledError()
                        try:
                            st = entry.stat(follow_symlinks=False)
                        except OSError:
                            target.unreadable += 1
                            continue
                        if _redirected(st):
                            target.protected += 1
                            continue
                        if stat.S_ISDIR(st.st_mode):
                            name = entry.name.casefold()
                            if name.startswith("_mei") or (temporary and name in _TEMP_SKIP):
                                target.protected += 1
                            else:
                                pending.append(entry.path)
                            continue
                        if not stat.S_ISREG(st.st_mode):
                            continue
                        if temporary and os.path.splitext(entry.name)[1].casefold() in _PERSONAL:
                            target.protected += 1
                            continue
                        if target.globs and not any(fnmatch.fnmatch(entry.name, g) for g in target.globs):
                            continue
                        # 只读、系统、离线文件以及近期写入的文件一律保留。
                        if (getattr(st, "st_file_attributes", 0) & 0x1005 or
                                st.st_mtime_ns > cutoff or st.st_nlink > 1):
                            target.protected += 1
                            continue
                        yield index, entry.path, st
            except OSError:
                target.unreadable += 1


def _dir_size(path: str, globs: tuple[str, ...] = (), cancel=None) -> tuple[int, int]:
    target = CleanTarget("size", "", "", [path], "", globs=globs)
    _measure(target, cancel=cancel, snapshot=False)
    return target.size_bytes, target.file_count


def _compress(rows):
    return zlib.compress(json.dumps(rows, separators=(",", ":")).encode("ascii"), level=1)


def _measure(target: CleanTarget, *, cancel=None, snapshot=True) -> CleanTarget:
    if cancel is not None and cancel.is_set():
        raise CancelledError()
    target._ready = False
    target._blocks.clear()
    target.preview.clear()
    target.protected = target.unreadable = 0
    target.size_bytes = target.file_count = 0
    if target.key == "recycle_bin":
        target.size_bytes, target.file_count = _recycle_bin_size()
    else:
        roots = {}
        for path in target.paths:
            roots.setdefault(os.path.normcase(os.path.normpath(path)), os.path.normpath(path))
        # 多个配置指向同一棵目录树时只走一次。
        target._roots = tuple(p for p in roots.values()
                              if not any(os.path.normcase(str(a)) in roots for a in Path(p).parents))
        batch = []
        for index, path, st in _candidates(target, cancel):
            target.size_bytes += st.st_size
            target.file_count += 1
            if not snapshot:
                continue
            if len(target.preview) < 8:
                heapq.heappush(target.preview, (st.st_size, path))
            elif st.st_size > target.preview[0][0]:
                heapq.heapreplace(target.preview, (st.st_size, path))
            if target.removable:
                rel = path[len(target._roots[index]) + 1:]
                birth = getattr(st, "st_birthtime_ns", st.st_ctime_ns)
                batch.append((index, rel, st.st_size, st.st_mtime_ns, birth))
                if len(batch) == 512:
                    target._blocks.append(_compress(batch))
                    batch.clear()
        if batch:
            target._blocks.append(_compress(batch))
        target.preview.sort(reverse=True)
    target._ready = snapshot
    return target


def scan(keys=None, progress=None, *, cancel=None, snapshot=True) -> list[CleanTarget]:
    """按完成顺序报告进度，返回顺序始终与清理列表相同。评估时可关闭快照。"""
    if cancel is not None and cancel.is_set():
        raise CancelledError()
    targets = build_targets()
    if keys is not None:
        wanted = set(keys)
        targets = [t for t in targets if t.key in wanted]
    if targets:
        with ThreadPoolExecutor(max_workers=min(3, len(targets))) as executor:
            jobs = [executor.submit(_measure, t, cancel=cancel, snapshot=snapshot) for t in targets]
            for n, job in enumerate(as_completed(jobs), 1):
                target = job.result()
                if progress is not None:
                    progress(f"{n}/{len(targets)} · {target.label}")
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


def _remove_candidate(path, size, modified, birth):
    if os.name == "nt":
        from core.safe_delete import delete_verified
        return delete_verified(path, size, modified, birth)
    st = os.lstat(path)
    if (not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or
            (st.st_size, st.st_mtime_ns, getattr(st, "st_birthtime_ns", st.st_ctime_ns))
            != (size, modified, birth) or os.path.realpath(path) != path):
        return False
    os.unlink(path)
    return True


def clean_target(target: CleanTarget, *, cancel=None, progress=None) -> dict:
    """仅消费已扫描的文件快照。文件被替换、修改或正在写入时保留。"""
    result = dict(freed_bytes=0, removed_files=0, skipped_files=0, errors=[])
    if cancel is not None and cancel.is_set():
        return result
    if not target._ready or not target.removable or target.key == "windows_old":
        result.update(skipped_files=target.file_count, errors=["请重新扫描或通过 Windows 存储设置管理"])
        return result
    target._ready = False
    if target.key == "recycle_bin":
        if (_recycle_bin_size() == (target.size_bytes, target.file_count)
                and target.file_count and _empty_recycle_bin()):
            result.update(freed_bytes=target.size_bytes, removed_files=target.file_count)
        else:
            result.update(skipped_files=target.file_count, errors=["回收站已变化或清空失败，请重新扫描"])
        return result

    for block in target._blocks:
        for index, rel, size, modified, birth in json.loads(zlib.decompress(block)):
            if cancel is not None and cancel.is_set():
                return result
            path = os.path.join(target._roots[index], rel)
            try:
                removed = _remove_candidate(path, size, modified, birth)
                reason = "文件已变化或受保护"
            except OSError as exc:
                removed = False
                reason = "文件已移走" if isinstance(exc, FileNotFoundError) else "占用或无权限"
            if removed:
                result["freed_bytes"] += size
                result["removed_files"] += 1
            else:
                result["skipped_files"] += 1
                if len(result["errors"]) < 3:
                    result["errors"].append(f"{target.label} · {reason}")
        if progress:
            progress(result["removed_files"] + result["skipped_files"])
    target._blocks.clear()
    return result


def clean_targets(targets: list[CleanTarget], progress=None, *, cancel=None) -> dict:
    """依次清理多个目标并汇总结果。

    progress(str)：每项开始前回调 ``"序号\t总数\t显示名"``（序号从 1 开始），
    便于界面显示逐项进度。单项失败不影响其它项。
    返回 {freed_bytes, removed_files, skipped_files, errors, items:[{key,label,...}]}
    """
    total = len(targets)
    summary = {"freed_bytes": 0, "removed_files": 0, "skipped_files": 0,
               "errors": [], "items": []}
    for i, t in enumerate(targets, 1):
        if cancel is not None and cancel.is_set():
            break
        if progress is not None:
            progress(f"{i}\t{total}\t{t.label}")
        try:
            def update(count):
                if progress is not None and t.file_count > 512:
                    progress(f"{i}\t{total}\t{t.label} · {count:,}/{t.file_count:,}")
            res = clean_target(t, cancel=cancel, progress=update)
        except Exception as exc:  # noqa: BLE001
            res = {"freed_bytes": 0, "removed_files": 0, "skipped_files": 0,
                   "errors": [f"{t.label}: {exc.__class__.__name__}"]}
        summary["freed_bytes"] += res["freed_bytes"]
        summary["removed_files"] += res["removed_files"]
        summary["skipped_files"] += res["skipped_files"]
        summary["errors"].extend(res["errors"])
        summary["items"].append({"key": t.key, "label": t.label, **res})
    summary["cancelled"] = cancel is not None and cancel.is_set()
    if progress is not None and not summary["cancelled"]:
        progress(f"{total}\t{total}\t完成")
    summary["errors"] = summary["errors"][:20]
    try:
        from core.records import record_clean
        record_clean("磁盘清理",summary)
    except (OSError, __import__('sqlite3').Error):
        pass
    return summary
