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

# 支持写入 EXIF 的输出格式
EXIF_FORMATS = {"JPEG", "WEBP", "PNG", "TIFF"}


@dataclass
class ConvertResult:
    src: str
    dst: str = ""
    ok: bool = False
    before: int = 0
    after: int = 0
    error: str = ""


def iter_images(paths, recursive=True, cancel=None):
    """单次枚举获取文件路径及大小，避免目录联接点循环。"""
    seen = set()
    for source in paths:
        pending = [os.path.abspath(source)]
        while pending:
            if cancel is not None and cancel.is_set():
                return
            path = pending.pop()
            try:
                if os.path.islink(path) or (hasattr(os.path, "isjunction") and os.path.isjunction(path)):
                    continue
                if os.path.isdir(path):
                    with os.scandir(path) as entries:
                        for entry in entries:
                            if cancel is not None and cancel.is_set():
                                return
                            try:
                                st = entry.stat(follow_symlinks=False)
                                if getattr(st, "st_file_attributes", 0) & 0x400 or entry.is_symlink():
                                    continue
                                if entry.is_dir(follow_symlinks=False):
                                    if recursive:
                                        pending.append(entry.path)
                                    continue
                                if os.path.splitext(entry.name)[1].lower() not in SUPPORTED_INPUT:
                                    continue
                                key = os.path.normcase(entry.path)
                                if key not in seen and entry.is_file(follow_symlinks=False):
                                    seen.add(key)
                                    yield entry.path, st.st_size
                            except OSError:
                                continue
                elif os.path.splitext(path)[1].lower() in SUPPORTED_INPUT and os.path.isfile(path):
                    key = os.path.normcase(path)
                    if key not in seen:
                        seen.add(key)
                        yield path, os.path.getsize(path)
            except OSError:
                continue


def collect_images(paths: list[str], recursive: bool = True) -> list[str]:
    return [path for path, _ in iter_images(paths, recursive)]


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
    keep_exif: bool = False,
) -> ConvertResult:
    """转换单张图片。max_side>0 时按长边等比缩放。

    永不覆盖：目标重名（包括与源文件同名）时自动追加 ``_1``、``_2`` 序号。
    keep_exif=True 时保留拍摄信息（JPEG / WEBP / PNG / TIFF）；方向已按 EXIF
    旋转到位，写回时会去掉方向标记，避免二次旋转。
    """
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
            exif = None
            if keep_exif and spec["pillow"] in EXIF_FORMATS:
                try:
                    exif = im.getexif()  # 旋转后的副本，方向标记已失效
                    exif.pop(0x0112, None)  # Orientation
                except Exception:  # noqa: BLE001
                    exif = None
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

            if exif:
                save_kw["exif"] = exif.tobytes()

            im.save(dst, spec["pillow"], **save_kw)
            res.dst = dst
            res.after = os.path.getsize(dst)
            res.ok = True
    except Exception as exc:  # noqa: BLE001
        res.error = _describe_error(exc)
    return res


def _describe_error(exc: Exception) -> str:
    """把异常翻译成简短的中文原因（界面展示用）。"""
    name = exc.__class__.__name__
    if name == "UnidentifiedImageError":
        return "无法识别的图片"
    if isinstance(exc, PermissionError):
        return "没有写入权限"
    if isinstance(exc, FileNotFoundError):
        return "文件不存在"
    if isinstance(exc, MemoryError) or name == "DecompressionBombError":
        return "图片过大"
    if isinstance(exc, OSError):
        return "读写失败"
    return name


def is_lossy(fmt: str) -> bool:
    spec = FORMATS.get(fmt.upper())
    return bool(spec and spec["lossy"])
