"""GitHub release checks and verified updates for the Windows portable build."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

VERSION = "2.6.1"
REPO = "LE-m76/Nebula-Monitor"
RELEASE_ROOT = "https://github.com/LE-m76/Nebula-Monitor/releases/"
MAX_ASSET_BYTES = 256 * 1024**2
CACHE_SECONDS = 900          # 15 分钟内复用上次查询结果，避免触发 GitHub 未认证限流（60 次/小时）


def version_tuple(text):
    match = re.fullmatch(r"v?(\d+)\.(\d+)(?:\.(\d+))?",text.strip())
    if not match:
        return None
    return tuple(int(v or 0) for v in match.groups())


def _cache_file() -> Path:
    base = os.environ.get("APPDATA") or tempfile.gettempdir()
    return Path(base) / "NebulaMonitor" / "update_cache.json"


def _read_cache():
    try:
        data = json.loads(_cache_file().read_text("utf-8"))
        if (isinstance(data, dict) and data.get("version") == VERSION and data.get("tag")
                and 0 <= time.time() - float(data.get("at", 0)) < CACHE_SECONDS):
            data.pop("at", None)
            data.pop("version", None)
            data.setdefault("note", "")
            return data
    except (OSError, ValueError, TypeError):
        pass
    return None


def _write_cache(info):
    try:
        path = _cache_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({**info, "at": time.time(), "version": VERSION},
                                   ensure_ascii=False), "utf-8")
    except OSError:
        pass


def _api_headers():
    headers = {"User-Agent": "Nebula-Monitor/" + VERSION,
               "Accept": "application/vnd.github+json"}
    token = os.environ.get("NEBULA_GITHUB_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = "Bearer " + token
    return headers


def _web_latest_tag():
    """不调用 API 也能拿到最新 tag：跟随 /releases/latest 的重定向地址。"""
    try:
        with urlopen(Request(f"https://github.com/{REPO}/releases/latest",
                             headers={"User-Agent": f"Nebula-Monitor/{VERSION}"}), timeout=12) as response:
            final = response.geturl() or ""
    except (HTTPError, URLError, OSError):
        return None
    match = re.search(r"/releases/tag/([^/?#]+)", final)
    return match.group(1) if match else None


def _fallback(tag):
    remote = version_tuple(tag)
    newer = bool(remote and remote > version_tuple(VERSION))
    return dict(
        tag=tag,
        body=(f"GitHub 接口暂时限流（未登录请求限 60 次/小时），已改用发布页判断版本。\n\n"
              f"当前版本 {VERSION}，最新正式版本 {tag}。\n"
              "需要更新时请点击下方「打开 GitHub 发布页」手动下载，或稍后重试自动更新。"),
        url=f"{RELEASE_ROOT}tag/{tag}",
        new=newer,
        asset=None,
        note="GitHub 接口限流：自动安装暂不可用，可手动下载",
    )


NO_RELEASE = dict(tag="暂无正式发布版本", body="仓库尚未创建正式 Release。",
                  url="", new=False, asset=None, note="")


def check_release(force=False):
    """查询最新正式版本。带 15 分钟本地缓存，接口限流时改用网页发布页判断。"""
    if not force:
        cached = _read_cache()
        if cached:
            return cached
    req = Request(f"https://api.github.com/repos/{REPO}/releases/latest", headers=_api_headers())
    try:
        with urlopen(req, timeout=15) as f:
            data = json.load(f)
    except HTTPError as exc:
        if exc.code == 404:
            _write_cache(NO_RELEASE)
            return dict(NO_RELEASE)
        if exc.code in (403, 429):
            tag = _web_latest_tag()
            if tag:
                info = _fallback(tag)
                _write_cache(info)
                return info
            raise RuntimeError("GitHub 接口请求过于频繁（未登录限 60 次/小时），请稍后再试，"
                               "或到发布页手动下载。") from exc
        raise RuntimeError(f"查询更新失败：HTTP {exc.code}") from exc
    except (URLError, OSError) as exc:
        tag = _web_latest_tag()
        if tag:
            info = _fallback(tag)
            _write_cache(info)
            return info
        raise RuntimeError("无法连接 GitHub，请检查网络或代理设置后再试。") from exc
    tag = data.get("tag_name", "")
    remote = version_tuple(tag)
    url = data.get('html_url', '')
    if not url.startswith(RELEASE_ROOT):
        url = ""
    newer = bool(remote and remote > version_tuple(VERSION))
    asset = choose_asset(tag, data.get("assets", [])) if newer and url else None
    info = dict(tag=tag or "未知版本", body=data.get("body") or "暂无更新说明",
                url=url, new=newer, asset=asset, note="")
    _write_cache(info)
    return info


def choose_asset(tag, assets):
    """挑选可安装的产物：exe 优先，其次 zip；不要求精确文件名（GitHub 会把空格规范成点）。"""
    candidates = []
    for asset in assets:
        name = asset.get("name", "")
        lower = name.lower()
        digest = asset.get("digest") or ""
        address = asset.get("browser_download_url") or ""
        size = asset.get("size") or 0
        if asset.get("state") != "uploaded":
            continue
        if not (lower.endswith(".exe") or lower.endswith(".zip")):
            continue
        if not 0 < size <= MAX_ASSET_BYTES:
            continue
        if not address.startswith(f"{RELEASE_ROOT}download/"):
            continue
        sha = digest[7:].lower() if re.fullmatch(r"sha256:[a-f\d]{64}", digest, re.I) else ""
        rank = 0 if lower.endswith(".exe") else 2
        if "nebula" not in lower:
            rank += 1
        candidates.append({"name": name, "sha256": sha, "url": address,
                           "size": size, "rank": rank})
    return min(candidates, key=lambda asset: asset["rank"], default=None)


def stage_update(asset, *, progress=lambda message: None, opener=urlopen):
    """Download and authenticate the exact release artifact before extracting."""
    directory = Path(tempfile.mkdtemp(prefix="nebula-update-"))
    source = directory / asset["name"]
    executable = directory / "replacement.exe"
    try:
        digest = hashlib.sha256()
        size = 0
        last_percent = -1
        request = Request(asset["url"], headers={"User-Agent": f"Nebula-Monitor/{VERSION}"})
        with opener(request, timeout=25) as response, source.open("xb") as output:
            host = urlsplit(response.geturl())
            if host.scheme != "https" or host.hostname not in {
                "github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"
            }:
                raise RuntimeError("下载跳转到了非 GitHub 地址")
            while chunk := response.read(256 * 1024):
                size += len(chunk)
                if size > asset["size"]:
                    raise RuntimeError("下载大小与发布信息不符")
                digest.update(chunk)
                output.write(chunk)
                percent = size * 100 // asset["size"]
                if percent != last_percent:
                    progress(f"正在下载… {percent}%")
                    last_percent = percent
        if size != asset["size"]:
            raise RuntimeError("下载大小与发布信息不符")
        if asset.get("sha256") and digest.hexdigest() != asset["sha256"]:
            raise RuntimeError("更新包 SHA-256 校验未通过")
        if source.suffix.lower() == ".zip":
            with zipfile.ZipFile(source) as archive:
                expected = source.name.removesuffix("-windows-x64.zip") + ".exe"
                members = [item for item in archive.infolist() if item.filename == expected]
                if len(members) != 1 or not 0 < members[0].file_size <= MAX_ASSET_BYTES:
                    raise RuntimeError("便携包中找不到对应版本的可执行文件")
                with archive.open(members[0]) as content, executable.open("xb") as output:
                    shutil.copyfileobj(content, output)
            source.unlink()
        else:
            source.rename(executable)
        with executable.open("rb") as package:
            if package.read(2) != b"MZ":
                raise RuntimeError("更新包不包含 Windows 可执行文件")
        return executable
    except Exception:
        shutil.rmtree(directory, ignore_errors=True)
        raise


def can_install():
    if not getattr(sys, "frozen", False) or sys.platform != "win32":
        return False
    import platform
    return platform.machine().upper() in ("AMD64", "X86_64")


def launch_installer(replacement):
    """After both PyInstaller processes exit, replace and restart the portable EXE."""
    if not can_install():
        raise RuntimeError("请从便携程序中安装更新")
    import psutil
    from core.config import _config_dir
    program = Path(sys.executable).resolve()
    if Path(replacement).parent == program.parent:
        raise RuntimeError("更新文件必须位于临时目录")
    # Verify same-directory write permission before closing the running application.
    with tempfile.NamedTemporaryFile(dir=program.parent, prefix=".nebula-update-"):
        pass
    pids = [os.getpid()]
    parent = psutil.Process().parent()
    try:
        if parent and Path(parent.exe()).resolve() == program:
            pids.append(parent.pid)
    except psutil.Error:
        pass
    work = dict(target=str(program), source=str(replacement), pids=pids,
                log=str(Path(_config_dir()) / "update-install.log"))
    payload = base64.b64encode(json.dumps(work).encode()).decode()
    script = r"""
$ErrorActionPreference = 'Stop'
$data = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('PAYLOAD')) | ConvertFrom-Json
$next = $data.target + '.update-' + [Guid]::NewGuid().ToString('N')
$backup = $next + '.bak'
try {
    foreach ($processId in $data.pids) {
        $existing = Get-Process -Id $processId -ErrorAction SilentlyContinue
        if ($existing -and !$existing.HasExited) { Wait-Process -InputObject $existing -Timeout 90 -ErrorAction Stop }
    }
    [IO.File]::Copy($data.source, $next, $false)
    [IO.File]::Replace($next, $data.target, $backup)
    try {
        Start-Process -FilePath $data.target -WorkingDirectory ([IO.Path]::GetDirectoryName($data.target))
    } catch {
        [IO.File]::Replace($backup, $data.target, $null)
        throw
    }
    Remove-Item -LiteralPath $backup -ErrorAction SilentlyContinue
    Set-Content -LiteralPath $data.log -Value 'Update installed'
} catch {
    Set-Content -LiteralPath $data.log -Value $_.Exception.Message
    if ([IO.File]::Exists($data.target)) {
        Start-Process -FilePath $data.target -WorkingDirectory ([IO.Path]::GetDirectoryName($data.target))
    }
} finally {
    Remove-Item -LiteralPath $next -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $data.source -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath ([IO.Path]::GetDirectoryName($data.source)) -ErrorAction SilentlyContinue
}
"""
    script = script.replace("PAYLOAD", payload)
    encoded = base64.b64encode(script.encode("utf-16le")).decode()
    env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
    subprocess.Popen(["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
                     creationflags=subprocess.CREATE_NO_WINDOW, env=env)
