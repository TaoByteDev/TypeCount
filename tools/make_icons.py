# -*- coding: utf-8 -*-
"""离线生成托盘图标（开发时跑一次，运行时不依赖 Pillow）。

两种来源：
  1) 默认：代码画的矢量图标（蓝底白键 / 灰底双竖条）；
  2) `--png 图片路径`：从一张方形设计稿生成，自动裁掉四周暗边、给圆角外做透明，
     正常态用原图，暂停态用去色压暗的版本。

输出 assets/typecount.ico 与 assets/typecount_paused.ico，多尺寸。
加 `--preview` 会另存一张 docs/图标预览.png，方便肉眼检查 16/32/48/256 的辨识度。
"""
import argparse
import os

from PIL import Image, ImageDraw, ImageEnhance

SIZES = [16, 24, 32, 48, 64, 128, 256]
BASE = 256


# ---------------------------------------------------------------- 矢量版（兜底）
def draw_normal():
    img = Image.new("RGBA", (BASE, BASE), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([8, 8, BASE - 8, BASE - 8], radius=56, fill=(47, 107, 255, 255))
    d.rounded_rectangle([52, 84, BASE - 52, BASE - 84], radius=22, fill=(255, 255, 255, 255))
    for row, y in enumerate((104, 132, 160)):
        n = 5 - row
        w = 22
        gap = (BASE - 104 - n * w) // (n + 1)
        for i in range(n):
            x = 52 + gap + i * (w + gap)
            d.rounded_rectangle([x, y, x + w, y + 16], radius=5, fill=(47, 107, 255, 255))
    d.rounded_rectangle([88, 186, BASE - 88, 202], radius=6, fill=(47, 107, 255, 255))
    return img


def draw_paused():
    img = Image.new("RGBA", (BASE, BASE), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([8, 8, BASE - 8, BASE - 8], radius=56, fill=(122, 130, 143, 255))
    d.rounded_rectangle([86, 64, 118, 192], radius=12, fill=(255, 255, 255, 255))
    d.rounded_rectangle([138, 64, 170, 192], radius=12, fill=(255, 255, 255, 255))
    return img


# ---------------------------------------------------------------- 设计稿版
def _content_box(img, thr=40):
    """找出亮主体（蓝块 + 发光）的外接框，暗背景不算。"""
    g = img.convert("RGB")
    w, h = g.size
    px = g.load()
    step = max(1, w // 320)          # 采样加速，够精确到几个像素
    x0, y0, x1, y1 = w, h, -1, -1
    for y in range(0, h, step):
        for x in range(0, w, step):
            r, gg, b = px[x, y]
            if max(r, gg, b) > thr:
                if x < x0:
                    x0 = x
                if x > x1:
                    x1 = x
                if y < y0:
                    y0 = y
                if y > y1:
                    y1 = y
    if x1 < 0:
        return (0, 0, w, h)
    return (x0, y0, x1 + 1, y1 + 1)


def _rounded_mask(size, radius_ratio=0.225, inset=2):
    mask = Image.new("L", (size, size), 0)
    d = ImageDraw.Draw(mask)
    r = int(size * radius_ratio)
    d.rounded_rectangle([inset, inset, size - inset - 1, size - inset - 1],
                        radius=r, fill=255)
    return mask


def from_png(path):
    src = Image.open(path).convert("RGB")
    box = _content_box(src)
    bw, bh = box[2] - box[0], box[3] - box[1]
    side = max(bw, bh)
    cx, cy = (box[0] + box[2]) // 2, (box[1] + box[3]) // 2
    half = side // 2
    crop = (cx - half, cy - half, cx + half, cy + half)
    crop = (max(0, crop[0]), max(0, crop[1]),
            min(src.size[0], crop[2]), min(src.size[1], crop[3]))
    square = src.crop(crop).resize((BASE, BASE), Image.LANCZOS)

    normal = square.convert("RGBA")
    normal.putalpha(_rounded_mask(BASE))

    # 暂停态：去色 + 压暗，形状还认得出来，但一眼看出「不干活了」
    gray = square.convert("L").convert("RGB")
    gray = ImageEnhance.Brightness(gray).enhance(0.62)
    paused = gray.convert("RGBA")
    paused.putalpha(_rounded_mask(BASE))
    return normal, paused


def preview(normal, paused, out_path):
    """深色/浅色两种底上排 256 / 48 / 32 / 16，检查小尺寸下认不认得。"""
    pad = 16
    sizes = [256, 48, 32, 16]
    w = sum(sizes) + pad * (len(sizes) + 1)
    h = 256 + pad * 3
    canvas = Image.new("RGB", (w, h * 2), (18, 20, 26))
    ImageDraw.Draw(canvas).rectangle([0, h, w, h * 2], fill=(240, 241, 245))
    for row, bg in enumerate((None, None)):
        y = pad + row * h
        if row == 1:
            y = h + pad
        x = pad
        for s in sizes:
            tile = normal.resize((s, s), Image.LANCZOS)
            canvas.paste(tile, (x, y + (256 - s) // 2), tile)
            x += s + pad
    canvas.save(out_path)
    print("%s  %d bytes" % (out_path, os.path.getsize(out_path)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--png", default=None, help="设计稿路径，方形 PNG")
    ap.add_argument("--preview", action="store_true", help="另存 docs/图标预览.png")
    a = ap.parse_args()

    here = os.path.dirname(os.path.abspath(__file__))
    root = os.path.dirname(here)
    out = os.path.join(root, "assets")
    os.makedirs(out, exist_ok=True)

    if a.png:
        normal, paused = from_png(a.png)
    else:
        normal, paused = draw_normal(), draw_paused()

    for name, img in (("typecount.ico", normal), ("typecount_paused.ico", paused)):
        path = os.path.join(out, name)
        img.save(path, format="ICO", sizes=[(s, s) for s in SIZES])
        print("%s  %d bytes" % (path, os.path.getsize(path)))

    if a.preview:
        docs = os.path.join(root, "docs")
        os.makedirs(docs, exist_ok=True)
        preview(normal, paused, os.path.join(docs, "图标预览.png"))


if __name__ == "__main__":
    main()