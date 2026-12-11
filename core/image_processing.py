import os
from pathlib import Path
from PIL import Image, ImageOps, ImageDraw, ImageFont
from core.image_convert import _unique_path


def process_images(paths,dest,rotation=0,crop=(0,0,0,0),watermark=''):
    results = []
    for path in paths:
        try:
            with Image.open(path) as source:
                im = ImageOps.exif_transpose(source).convert('RGBA')
                x,y,width,height = crop
                if width or height:
                    if width<=0 or height<=0 or x+width>im.width or y+height>im.height:
                        raise ValueError('裁剪区域超出图片或宽高不完整')
                    im = im.crop((x,y,x+width,y+height))
                if rotation:
                    im = im.rotate(rotation,expand=True)
                if watermark:
                    draw = ImageDraw.Draw(im)
                    font_path = os.path.join(os.environ.get('WINDIR',r'C:\Windows'),'Fonts','msyh.ttc')
                    font = ImageFont.truetype(font_path,max(14,im.width//40))
                    box = draw.textbbox((0,0),watermark,font=font)
                    px,py = max(0,im.width-(box[2]-box[0])-16),max(0,im.height-(box[3]-box[1])-16)
                    draw.text((px,py),watermark,font=font,fill='white',stroke_width=1,stroke_fill='#202832')
                # Fresh image strips EXIF and other source metadata.
                clean = Image.new('RGBA',im.size)
                clean.paste(im)
                target = _unique_path(str(Path(dest)/(Path(path).stem+'_processed.png')))
                clean.save(target,'PNG')
                results.append(f'完成：{target}')
        except Exception as exc:
            results.append(f'失败：{Path(path).name} · {exc}')
    return results
