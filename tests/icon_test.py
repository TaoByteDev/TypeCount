# -*- coding: utf-8 -*-
"""TypeCount v1.3.4 图标资源测试。

复跑方式（仓库根目录）：
    python tests/icon_test.py

六条：
 1 ico-sizes      : typecount.ico 是合法 ICO，且含 16/24/32/48/64/128/256
 2 paused-sizes   : typecount_paused.ico 同样合法、尺寸齐全
 3 png-source     : assets/typecount_src.png 是合法 PNG，边长 >= 256
 4 window-icon    : 主窗口能挂上图标，挂的是托盘同一张 ico
 5 tray-icon      : 托盘真加载这张 ico，句柄归自己（要销毁的那种）
 6 missing-grace  : 图标文件不存在时不崩：窗口挂图标返回 False，托盘退到系统图标

只解析文件头，不依赖 Pillow，测试环境和运行环境一致。
"""
import os
import struct
import sys
import tkinter as tk

import _tmpdir     # 本次独占临时目录（v1.4.7）

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

# v1.4.7：以前是固定名 %TEMP%\tc_icon，跨次运行会留着上次的 stats.json 等文件，
# 污染本次断言；改成每次独占目录。
os.environ["TYPECOUNT_DIR"] = _tmpdir.make("tc_icon")

import typecount as tc  # noqa: E402

RESULTS = []
WANT = {16, 24, 32, 48, 64, 128, 256}


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond)))
    print("%-18s : %s %s" % (name, "PASS" if cond else "FAIL", detail))


def ico_sizes(path):
    """读 ICO 目录，返回 (是否合法, 尺寸集合)。纯 struct，不引第三方。"""
    with open(path, "rb") as f:
        head = f.read(6)
    if len(head) < 6:
        return False, set()
    reserved, typ, count = struct.unpack("<HHH", head)
    if reserved != 0 or typ != 1 or count == 0:
        return False, set()
    sizes = set()
    with open(path, "rb") as f:
        f.seek(6)
        for _ in range(count):
            ent = f.read(16)
            if len(ent) < 16:
                return False, sizes
            w, h = ent[0], ent[1]
            sizes.add(256 if w == 0 else w)
    return True, sizes


def png_size(path):
    with open(path, "rb") as f:
        head = f.read(24)
    if head[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    return struct.unpack(">II", head[16:24])


# ---------------------------------------------------------------- 1 / 2
def case_ico():
    p = os.path.join(tc.assets_dir(), "typecount.ico")
    ok, sizes = ico_sizes(p)
    check("1 ico-sizes", ok and WANT <= sizes,
          "ok=%s sizes=%s" % (ok, sorted(sizes)))

    p2 = os.path.join(tc.assets_dir(), "typecount_paused.ico")
    ok2, sizes2 = ico_sizes(p2)
    check("2 paused-sizes", ok2 and WANT <= sizes2,
          "ok=%s sizes=%s" % (ok2, sorted(sizes2)))


# ---------------------------------------------------------------- 3
def case_png():
    p = os.path.join(tc.assets_dir(), "typecount_src.png")
    size = png_size(p) if os.path.isfile(p) else None
    check("3 png-source", bool(size) and min(size) >= 256, "size=%s" % (size,))


# ---------------------------------------------------------------- 4
def case_window_icon():
    root = tk.Tk()
    root.withdraw()
    try:
        mounted = tc.apply_window_icon(root)
        # Windows 上 wm iconbitmap 回读是空串（Tk 的老毛病），所以查不了路径；
        # 这里只确认「挂的过程没抛异常」，路径一致性靠下面的 window_icon_path 断言。
        try:
            root.tk.call("wm", "iconbitmap", root._w)
            readable = True
        except Exception:
            readable = False
    finally:
        root.destroy()
    path = tc.window_icon_path()
    same = bool(path) and os.path.basename(path) == "typecount.ico"
    check("4 window-icon", mounted and readable and same,
          "mounted=%s readable=%s path=%s" % (mounted, readable, path))


# ---------------------------------------------------------------- 5
def case_tray_icon():
    tray = tc.Tray(tip="图标测试")
    started = tray.start()
    ok = bool(started and tray.hicon_ok and tray._own_ok)
    # 顺手确认暂停图标也真加载了，不是退化成 ok 那一份
    ok = ok and bool(tray.hicon_paused)
    tray.stop()
    freed = tray.hicon_ok is None and tray.hicon_paused is None
    check("5 tray-icon", ok and freed, "started=%s freed=%s" % (started, freed))


# ---------------------------------------------------------------- 6
def case_missing_grace():
    # v1.4.7：同样改成独占目录（原来的 tc_icon_empty 是固定名，会留下上次的 ico）
    empty = _tmpdir.make("tc_icon_empty")
    for name in ("typecount.ico", "typecount_paused.ico"):
        p = os.path.join(empty, name)
        if os.path.exists(p):
            os.remove(p)

    orig = tc.assets_dir
    tc.assets_dir = lambda: empty
    try:
        path = tc.window_icon_path()
        root = tk.Tk()
        root.withdraw()
        try:
            mounted = tc.apply_window_icon(root)     # 不许抛
        finally:
            root.destroy()
        tray = tc.Tray(tip="缺图标测试")
        started = tray.start()                       # 退到 LoadIconW 的系统图标
        fallback = bool(tray.hicon_ok) and tray._own_ok is False
        tray.stop()
    finally:
        tc.assets_dir = orig

    ok = path is None and mounted is False and started and fallback
    check("6 missing-grace", ok,
          "path=%s mounted=%s started=%s fallback=%s"
          % (path, mounted, started, fallback))


def main():
    case_ico()
    case_png()
    case_window_icon()
    case_tray_icon()
    case_missing_grace()

    failed = [n for n, ok in RESULTS if not ok]
    print("\n共 %d 条，失败 %d 条" % (len(RESULTS), len(failed)))
    print("RESULT: %s" % ("ALL EXPECTED" if not failed else "FAILED: " + ", ".join(failed)))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())