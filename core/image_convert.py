"""图片格式批量转换：PNG / JPG / WEBP / BMP / TIFF / GIF，可选尺寸限制与质量。

Pillow 延迟导入：未使用该功能时不占用启动时间。
"""
from __future__ import annotations

import os
from dataclasses import dataclass

SUPPORTED_INPUT = {
    ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff", ".ico",
}
FORMATS = {
    "PNG": {"ext": ".png", "pillow": "PNG", "lossy": False},
    "JPEG": {"ext": ".jpg", "pillow": "JPEG", "lossy": True},
    "WEBP": {"ext": ".webp", "pillow": "WEBP", "lossy": True},
    "BMP": {"ext": ".bmp", "pillow": "BMP", "lossy": False},
    "TIFF": {"ext": ".tiff", "pillow": "TIFF", "lossy": False},
}


@dataclass
class ConvertResult:
    src: str
    dst: str = ""
    ok: bool = False
    before: int = 0
    after: int = 0
    error: str = ""


def collect_images(paths: list[str], recursive: bool = True) -> list[str]:
    """展开目录，收集受支持的图片文件。"""
    found: list[str] = []
    for p in paths:
        if os.path.isdir(p):
            for dirpath, _dirs, files in os.walk(p):
                for name in files:
                    if os.path.splitext(name)[1].lower() in SUPPORTED_INPUT:
                        found.append(os.path.join(dirpath, name))
                if not recursive:
                    break
        elif os.path.isfile(p):
            if os.path.splitext(p)[1].lower() in SUPPORTED_INPUT:
                found.append(p)
    # 去重并保持顺序
    seen: set[str] = set()
    unique = []
    for f in found:
        key = os.path.normcase(f)
        if key not in seen:
            seen.add(key)
            unique.append(f)
    return unique


def _unique_path(dst: str) -> str:
    if not os.path.exists(dst):
        return dst
    stem, ext = os.path.splitext(dst)
    i = 1
    while os.path.exists(f"{stem}_{i}{ext}"):
        i += 1
    return f"{stem}_{i}{ext}"


def convert_one(
    src: str,
    out_dir: str,
    fmt: str = "WEBP",
    quality: int = 88,
    max_side: int = 0,
    overwrite_dir: bool = True,
) -> ConvertResult:
    """转换单张图片。max_side>0 时按长边等比缩放。"""
    res = ConvertResult(src=src)
    try:
        from PIL import Image, ImageOps
    except ImportError:
        res.error = "缺少 Pillow 组件"
        return res

    spec = FORMATS.get(fmt.upper())
    if spec is None:
        res.error = "不支持的格式"
        return res

    try:
        res.before = os.path.getsize(src)
        with Image.open(src) as im:
            im = ImageOps.exif_transpose(im)
            if max_side and max(im.size) > max_side:
                im.thumbnail((max_side, max_side), Image.LANCZOS)

            # JPEG/BMP 不支持透明：铺白底
            if spec["pillow"] in ("JPEG", "BMP") and im.mode in ("RGBA", "LA", "P"):
                im = im.convert("RGBA")
                bg = Image.new("RGB", im.size, (255, 255, 255))
                bg.paste(im, mask=im.split()[-1])
                im = bg
            elif spec["pillow"] == "JPEG" and im.mode != "RGB":
                im = im.convert("RGB")
            elif spec["pillow"] == "WEBP" and im.mode == "P":
                im = im.convert("RGBA")

            stem = os.path.splitext(os.path.basename(src))[0]
            target_dir = out_dir or os.path.dirname(src)
            os.makedirs(target_dir, exist_ok=True)
            dst = _unique_path(os.path.join(target_dir, stem + spec["ext"]))

            save_kw: dict = {}
            if spec["lossy"]:
                save_kw["quality"] = int(quality)
                save_kw["method"] = 4 if spec["pillow"] == "WEBP" else 3
            if spec["pillow"] == "PNG":
                save_kw["optimize"] = True
            if spec["pillow"] == "TIFF":
                save_kw["compression"] = "tiff_lzw"

            im.save(dst, spec["pillow"], **save_kw)
            res.dst = dst
            res.after = os.path.getsize(dst)
            res.ok = True
    except Exception as exc:  # noqa: BLE001
        res.error = exc.__class__.__name__
    return res
