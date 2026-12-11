"""Crop / rotate / watermark images into new PNG files (never overwrites, strips EXIF).

``preview`` renders the same pipeline at a reduced size for the live preview pane.
"""
import os
from pathlib import Path
from PIL import Image, ImageOps, ImageDraw, ImageFont
from core.image_convert import _unique_path

WATERMARK_POSITIONS = ("br", "bl", "tr", "tl", "center")


def _font(size):
    font_path = os.path.join(os.environ.get('WINDIR', r'C:\Windows'), 'Fonts', 'msyh.ttc')
    try:
        return ImageFont.truetype(font_path, size)
    except OSError:
        return ImageFont.load_default()


def _watermark(im, text, scale=1.0, position="br", base_width=None):
    """Draw ``text``; ``scale``/``base_width`` keep previews proportional to the full-size output."""
    draw = ImageDraw.Draw(im)
    size = max(14, (base_width or im.width) // 40)
    font = _font(max(6, round(size * scale)))
    margin = max(4, round(16 * scale))
    box = draw.textbbox((0, 0), text, font=font)
    tw, th = box[2] - box[0], box[3] - box[1]
    xs = {"l": margin, "r": im.width - tw - margin, "c": (im.width - tw) // 2}
    ys = {"t": margin, "b": im.height - th - margin, "c": (im.height - th) // 2}
    if position == "center":
        px, py = xs["c"], ys["c"]
    else:
        px, py = xs[position[1]], ys[position[0]]
    draw.text((max(0, px) - box[0], max(0, py) - box[1]), text, font=font, fill='white',
              stroke_width=max(1, round(scale)), stroke_fill='#202832')


_TRANSPOSE = {
    90: Image.Transpose.ROTATE_90,
    180: Image.Transpose.ROTATE_180,
    270: Image.Transpose.ROTATE_270,
}


def _rotate(im, rotation):
    """直角旋转用无损 transpose；只有任意角度才走 rotate 插值。"""
    deg = rotation % 360
    if deg == 0:
        return im
    op = _TRANSPOSE.get(deg)
    if op is not None:
        return im.transpose(op)
    return im.rotate(deg, expand=True, resample=Image.Resampling.BICUBIC)


def _transform(im, rotation=0, crop=(0, 0, 0, 0)):
    x, y, width, height = crop
    if width or height:
        if width <= 0 or height <= 0 or x + width > im.width or y + height > im.height:
            raise ValueError('裁剪区域超出图片或宽高不完整')
        im = im.crop((x, y, x + width, y + height))
    if rotation:
        im = _rotate(im, rotation)
    return im


def process_images(paths, dest, rotation=0, crop=(0, 0, 0, 0), watermark='', position="br"):
    results = []
    for path in paths:
        try:
            with Image.open(path) as source:
                im = ImageOps.exif_transpose(source).convert('RGBA')
                im = _transform(im, rotation, crop)
                if watermark:
                    _watermark(im, watermark, position=position)
                # Fresh image strips EXIF and other source metadata.
                clean = Image.new('RGBA', im.size)
                clean.paste(im)
                target = _unique_path(str(Path(dest) / (Path(path).stem + '_processed.png')))
                clean.save(target, 'PNG')
                results.append(f'完成：{target}')
        except Exception as exc:
            results.append(f'失败：{Path(path).name} · {exc}')
    return results


def image_size(path):
    """Upright (EXIF-corrected) pixel size without decoding the whole image."""
    with Image.open(path) as im:
        w, h = im.size
        try:
            orientation = im.getexif().get(0x0112, 1)
        except Exception:  # noqa: BLE001
            orientation = 1
    return (h, w) if orientation in (5, 6, 7, 8) else (w, h)


def preview(path, rotation=0, crop=(0, 0, 0, 0), watermark='', position="br", max_side=960):
    """Render a downscaled preview. Returns dict(data, width, height, out_w, out_h, src_w, src_h).

    ``data`` is raw RGBA bytes of the preview (width × height), safe to build a QImage from.
    """
    with Image.open(path) as source:
        source.draft('RGB', (max_side * 2, max_side * 2))  # cheap JPEG downscale when possible
        full_w, full_h = image_size(path)
        im = ImageOps.exif_transpose(source).convert('RGBA')
    factor = im.width / full_w if full_w else 1.0
    x, y, w, h = crop
    if w or h:
        if w <= 0 or h <= 0 or x + w > full_w or y + h > full_h:
            raise ValueError('裁剪区域超出图片或宽高不完整')
        crop = (round(x * factor), round(y * factor), max(1, round(w * factor)), max(1, round(h * factor)))
        crop = (crop[0], crop[1], min(crop[2], im.width - crop[0]), min(crop[3], im.height - crop[1]))
        out_w, out_h = w, h
    else:
        out_w, out_h = full_w, full_h
    if rotation and (rotation % 360) % 180 == 90:
        out_w, out_h = out_h, out_w
    im = _transform(im, rotation, crop)
    im.thumbnail((max_side, max_side))
    if watermark:
        scale = im.width / out_w if out_w else 1.0
        _watermark(im, watermark, scale=scale, position=position, base_width=out_w)
    return dict(data=im.tobytes('raw', 'RGBA'), width=im.width, height=im.height,
                out_w=out_w, out_h=out_h, src_w=full_w, src_h=full_h)
