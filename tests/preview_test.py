# -*- coding: utf-8 -*-
"""TypeCount v1.3.5 预览图测试（开发工具，需要 Pillow）。

复跑方式（仓库根目录）：
    python tests/preview_test.py

专门盯 `tools/make_icons.py` 的 `preview()`：深色行必须是正常态（蓝），
浅色行必须是暂停态（灰），而且两行都要有 256/48/32/16 四个尺寸。

为什么单独一个文件：icon_test.py 自称不依赖 Pillow，预览这条绕不开 Pillow，
放一起就把那句承诺打破了。
"""
import importlib.util
import os
import sys
from PIL import Image

import _tmpdir     # 本次独占临时目录（v1.4.7）

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RESULTS = []
SIZES = [256, 48, 32, 16]
PAD = 16


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond)))
    print("%-20s : %s %s" % (name, "PASS" if cond else "FAIL", detail))


def load_make_icons():
    path = os.path.join(ROOT, "tools", "make_icons.py")
    spec = importlib.util.spec_from_file_location("make_icons_mod", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def solid(color):
    return Image.new("RGBA", (256, 256), color)


def slot_center(row, size, x_left):
    """某个尺寸槽位里图标中心的坐标（和 preview 里的排布一致）。"""
    cx = x_left + size // 2
    cy = row * (256 + PAD * 2) + PAD + (256 - size) // 2 + size // 2
    return cx, cy


def is_blue(px):
    r, g, b = px[:3]
    return b > r + 40 and b > 80


def is_gray(px):
    r, g, b = px[:3]
    return max(r, g, b) - min(r, g, b) <= 12


def main():
    mod = load_make_icons()

    # 正常态给纯蓝，暂停态给纯灰，两者一眼分得开，采样判定才可靠
    normal = solid((30, 90, 255, 255))
    paused = solid((120, 120, 120, 255))

    # v1.4.7：以前固定落在 %TEMP% 下一个写死的文件名上，会和并发运行撞名，
    # 收尾还会顺手删掉同名文件。改成每次独占目录，只删自己那一份。
    preview_dir = _tmpdir.make("tc_preview")
    out = os.path.join(preview_dir, "preview_check.png")
    mod.preview(normal, paused, out)

    img = Image.open(out).convert("RGB")
    want_w = sum(SIZES) + PAD * (len(SIZES) + 1)
    want_h = (256 + PAD * 2) * 2
    check("1 canvas-size", img.size == (want_w, want_h),
          "size=%s want=%s" % (img.size, (want_w, want_h)))

    # 深色行：每个尺寸槽位都应该是蓝的（正常态）
    dark_ok, dark_bad = True, []
    x = PAD
    for s in SIZES:
        px = img.getpixel(slot_center(0, s, x))
        if not is_blue(px):
            dark_ok = False
            dark_bad.append((s, px))
        x += s + PAD
    check("2 dark-row-normal", dark_ok, "bad=%s" % (dark_bad,))

    # 浅色行：每个尺寸槽位都应该是灰的（暂停态）
    light_ok, light_bad = True, []
    x = PAD
    for s in SIZES:
        px = img.getpixel(slot_center(1, s, x))
        if not is_gray(px):
            light_ok = False
            light_bad.append((s, px))
        x += s + PAD
    check("3 light-row-paused", light_ok, "bad=%s" % (light_bad,))

    # 两行不能是同一张图
    diff = sum(abs(a - b) for a, b in zip(
        img.getpixel(slot_center(0, 48, PAD + 256 + PAD)),
        img.getpixel(slot_center(1, 48, PAD + 256 + PAD))))
    check("4 rows-differ", diff > 100, "diff=%d" % diff)

    _tmpdir.drop(preview_dir)

    failed = [n for n, ok in RESULTS if not ok]
    print("\n共 %d 条，失败 %d 条" % (len(RESULTS), len(failed)))
    print("RESULT: %s" % ("ALL EXPECTED" if not failed else "FAILED: " + ", ".join(failed)))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())