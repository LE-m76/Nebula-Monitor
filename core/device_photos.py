"""蓝牙设备图。型号匹配不联网。仅在用户请求时批量下载固定图库。"""
from __future__ import annotations

import os
from pathlib import Path
import re
import unicodedata


# 资源路径只来自受控表。产品名保留版本号，不用子串或前缀猜测代次。
_VGN = {
    "v98pro": "vgn-v98-pro",
    "v98prov2": "vgn-v98-pro-v2",
    "v98prov3": "vgn-v98-pro-v3",
    "v98prov4": "vgn-v98-pro-v4",
    "v98prov48k": "vgn-v98-pro-v4",
    "v87": "vgn-v87",
    "v87v2": "vgn-v87-v2",
    "n75": "vgn-n75",
    "n75pro": "vgn-n75-pro",
    "n75v2": "vgn-n75-v2",
    "v108": "vgn-v108",
    "s99": "vgn-s99",
    "s99pro": "vgn-s99-pro",
    "a75": "vgn-a75",
    "s87": "vgn-s87",
    "霓虹75turbo": "vgn-neon75-turbo",
    "neon75turbo": "vgn-neon75-turbo",
    "霓虹75air": "vgn-neon75-air",
    "neon75air": "vgn-neon75-air",
    "neon75heair": "vgn-neon75-air",
    "y2promax": "vgn-y2-pro-max",
    "飞龙y2promax": "vgn-y2-pro-max",
    "f1se": "vgn-f1-se",
    "蜻蜓f1se": "vgn-f1-se",
    "dragonflyf1se": "vgn-f1-se",
    "海妖v1": "vgn-haiyao-v1",
    "海妖v2": "vgn-haiyao-v2",
    "周听": "vgn-zhouting",
    "周听turbo": "vgn-zhouting-turbo",
}
# 这些完整商品名在 Windows 蓝牙列表中常省略前面的 Logitech。
_LOGI_NAMES = {
    "mxmaster3s": "logi-master-3s",
    "mxmaster4": "logi-master-4",
    "mxanywhere3s": "logi-anywhere-3s",
    "mxkeyss": "logi-mxkeys-s",
    "mxkeysmini": "logi-mxkeys-mini",
    "pebblemouse2m350s": "logi-m350s",
    "pebblekeys2k380s": "logi-k380s",
    "signaturem650": "logi-m650",
    "m720triathlon": "logi-m720",
    "zonevibe100": "logi-zone-vibe-100",
    "zone300": "logi-zone-300",
}
# 短型号需品牌前缀，以免把不同厂商的同名产品混淆。
_LOGI_SHORT = {
    "m350s": "logi-m350s",
    "k380s": "logi-k380s",
    "m650": "logi-m650",
    "m720": "logi-m720",
    "lift": "logi-lift",
}


def _model(name: str) -> str | None:
    key = unicodedata.normalize("NFKC", name).casefold()
    key = re.sub(r"[\s._()\-]+", "", key)
    key = re.sub(r"(?:bluetooth|bt)[123]?$", "", key)
    if key.startswith("vgn"):
        return _VGN.get(key[3:].removesuffix("keyboard"))
    for brand in ("logitech", "logi", "罗技"):
        if key.startswith(brand):
            code = key[len(brand):]
            return _LOGI_NAMES.get(code) or _LOGI_SHORT.get(code)
    return _LOGI_NAMES.get(key)


def _directory() -> Path | None:
    base = os.environ.get("LOCALAPPDATA")
    if base and os.path.isabs(base) and not base.startswith(("\\\\", "//")):
        return Path(base) / "NebulaMonitor" / "device_photos"
    return None


def device_photo(name: str) -> str | None:
    """只返回已保存在本机的图片。未知型号或缺图时使用分类图标。"""
    model = _model(name) if isinstance(name, str) and 0 < len(name) <= 256 else None
    directory = _directory() if model else None
    if directory:
        path = directory / (model + ".png")
        if path.is_file():
            return str(path)
    return None


def _fetch_photo(path: Path, url: str, digest: str) -> bool:
    import hashlib
    import tempfile
    from http.client import HTTPException
    from urllib.request import Request, urlopen
    from core.updates import VERSION

    try:
        if path.is_file():
            return True
        request = Request(url, headers={"User-Agent": "Nebula-Monitor/" + VERSION, "Accept": "image/png"})
        with urlopen(request, timeout=8) as response:
            data = response.read(512 * 1024 + 1)
        if (len(data) > 512 * 1024 or not data.startswith(b"\x89PNG\r\n\x1a\n")
                or hashlib.sha256(data).hexdigest() != digest):
            return False
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
            temp = Path(out.name)
        try:
            temp.write_bytes(data)
            # Windows 上 rename 不会覆盖下载期间用户放入的同名图。
            if not path.exists():
                temp.rename(path)
            return path.is_file()
        finally:
            temp.unlink(missing_ok=True)
    except (OSError, HTTPException):
        return False


def download_gallery(cancel, progress):
    """下载固定清单中缺少的图。所有设备使用相同清单，不读取蓝牙信息。"""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    from core.device_catalog import CATALOG

    directory = _directory()
    if directory is None:
        raise RuntimeError("本机应用数据目录不可用")
    directory.mkdir(parents=True, exist_ok=True)

    def fetch(model):
        return not cancel.is_set() and _fetch_photo(directory / (model + ".png"), *CATALOG[model])

    ready = 0
    total = len(CATALOG)
    with ThreadPoolExecutor(max_workers=4) as pool:
        tasks = [pool.submit(fetch, model) for model in CATALOG]
        for index, future in enumerate(as_completed(tasks), 1):
            ready += int(future.result())
            if not cancel.is_set():
                progress(f"正在获取设备图库  {index} / {total}")
    return ready, total
