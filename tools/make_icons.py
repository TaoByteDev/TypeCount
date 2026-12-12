# -*- coding: utf-8 -*-
"""离线生成托盘图标（开发时跑一次，运行时不依赖 Pillow）。

正常态：蓝底白键；暂停态：灰底双竖条。
输出 assets/typecount.ico 与 assets/typecount_paused.ico，多尺寸。
"""
import os
from PIL import Image, ImageDraw

SIZES = [16, 24, 32, 48, 64, 128, 256]
BASE = 256


def draw_normal():
    img = Image.new("RGBA", (BASE, BASE), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([8, 8, BASE - 8, BASE - 8], radius=56, fill=(47, 107, 255, 255))
    # 键盘底座
    d.rounded_rectangle([52, 84, BASE - 52, BASE - 84], radius=22, fill=(255, 255, 255, 255))
    # 三排小键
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


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    out = os.path.join(os.path.dirname(here), "assets")
    os.makedirs(out, exist_ok=True)
    for name, img in (("typecount.ico", draw_normal()),
                      ("typecount_paused.ico", draw_paused())):
        path = os.path.join(out, name)
        img.save(path, format="ICO", sizes=[(s, s) for s in SIZES])
        print("%s  %d bytes" % (path, os.path.getsize(path)))


if __name__ == "__main__":
    main()