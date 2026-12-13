# -*- coding: utf-8 -*-
"""TypeCount v1.3.2 托盘资源生命周期测试。

复跑方式（在仓库根目录）：
    python tests/resource_test.py

验四件事：
 1 stop() 幂等，没 start 过也能随便调
 2 反复 start/stop 之后 GDI 图标句柄和 USER 窗口句柄不累积
 3 初始化失败的各条路径（窗口建不起来 / 图标读不到 / 托盘注册失败）都不留半初始化状态
 4 共享系统图标（LoadIconW 的 IDI_APPLICATION）绝对不被 DestroyIcon

全部在测试线程里同步调用，不建消息循环、不抢焦点。
"""
import ctypes
import ctypes.wintypes as wt
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

BASE = os.path.join(tempfile.gettempdir(), "tc_resource")
shutil.rmtree(BASE, ignore_errors=True)
os.environ["TYPECOUNT_DIR"] = BASE

import typecount as tc  # noqa: E402

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond)))
    print("%-24s : %s %s" % (name, "PASS" if cond else "FAIL", detail))


k32 = ctypes.WinDLL("kernel32")
u32 = ctypes.WinDLL("user32")
k32.GetCurrentProcess.restype = ctypes.c_void_p
u32.GetGuiResources.restype = wt.DWORD
u32.GetGuiResources.argtypes = [ctypes.c_void_p, wt.DWORD]
GR_GDIOBJECTS = 0
GR_USEROBJECTS = 1


def gui_counts():
    h = ctypes.c_void_p(k32.GetCurrentProcess())
    return u32.GetGuiResources(h, GR_GDIOBJECTS), u32.GetGuiResources(h, GR_USEROBJECTS)


# ---------------------------------------------------------------- 1 幂等 stop
def case_stop_idempotent():
    tray = tc.Tray()
    ok = True
    detail = ""
    try:
        tray.stop()
        tray.stop()
        tray.stop()
    except Exception as e:
        ok = False
        detail = repr(e)
    clean = tray.hwnd is None and tray.added is False and tray.hicon_ok is None
    check("1 stop-idempotent", ok and clean,
          "ex=%s hwnd=%s added=%s icon=%s" % (detail, tray.hwnd, tray.added, tray.hicon_ok))


# ---------------------------------------------------------------- 2 反复开关
def case_loop_no_leak():
    # 第一轮会顺手把图标缓存、窗口类这些一次性资源建起来，
    # 所以先热 3 轮再取基线，比较的是「反复开关有没有累积」，不是首轮开销。
    tray = tc.Tray()
    for _ in range(3):
        tray.start()
        tray.stop()
    base_gdi, base_user = gui_counts()
    started = 0
    for _ in range(20):
        if tray.start():
            started += 1
        tray.stop()
    after_gdi, after_user = gui_counts()
    ok = (started == 20
          and tray.hwnd is None and tray.added is False
          and tray.hicon_ok is None and tray.hicon_paused is None
          and after_gdi - base_gdi <= 1
          and after_user - base_user <= 1)
    check("2 loop-no-leak", ok,
          "started=%d gdi %d->%d user %d->%d"
          % (started, base_gdi, after_gdi, base_user, after_user))


# ---------------------------------------------------------------- 3 图标销毁计数
def as_int(h):
    """句柄统一转成 int 比较：c_void_p 不能直接 int()，也不能塞进 set。"""
    if h is None:
        return 0
    if isinstance(h, ctypes.c_void_p):
        return h.value or 0
    return int(h)


def case_icons_destroyed():
    calls = []
    orig = tc.user32.DestroyIcon

    def spy(h):
        calls.append(as_int(h))
        return orig(h)

    tc.user32.DestroyIcon = spy
    try:
        tray = tc.Tray()
        ok_start = tray.start()
        h_ok = as_int(tray.hicon_ok)
        h_paused = as_int(tray.hicon_paused)
        tray.stop()
    finally:
        tc.user32.DestroyIcon = orig
    distinct = {h for h in calls}
    ok = (ok_start and len(calls) == 2 and len(distinct) == 2
          and h_ok in distinct and h_paused in distinct)
    check("3 icons-destroyed", ok,
          "start=%s destroy_calls=%d distinct=%d" % (ok_start, len(calls), len(distinct)))


# ---------------------------------------------------------------- 4 重复 start
def case_double_start():
    tray = tc.Tray()
    a = tray.start()
    hwnd1 = tray.hwnd
    b = tray.start()          # 内部先 stop 再重建
    hwnd2 = tray.hwnd
    tray.stop()
    ok = (a and b and hwnd1 and hwnd2 and hwnd1 != hwnd2
          and tray.hwnd is None and tray.hicon_ok is None)
    check("4 double-start", ok, "a=%s b=%s hwnd %s->%s" % (a, b, hwnd1, hwnd2))


# ---------------------------------------------------------------- 5 图标读不到
def case_icon_load_fail():
    orig_img = tc.user32.LoadImageW
    orig_ico = tc.user32.LoadIconW
    tc.user32.LoadImageW = lambda *a: None      # 两个 ico 都读不到
    tc.user32.LoadIconW = lambda *a: None       # 系统兜底图标也拿不到
    try:
        tray = tc.Tray()
        started = tray.start()
        hwnd = tray.hwnd
        added = tray.added
        hicon = tray.hicon_ok
        tray.stop()
    finally:
        tc.user32.LoadImageW = orig_img
        tc.user32.LoadIconW = orig_ico
    ok = (started is False and hwnd is None and added is False and hicon is None)
    check("5 icon-load-fail", ok,
          "start=%s hwnd=%s added=%s icon=%s" % (started, hwnd, added, hicon))


# ---------------------------------------------------------------- 6 托盘注册失败
def case_nim_add_fail():
    orig = tc.shell32.Shell_NotifyIconW
    tc.shell32.Shell_NotifyIconW = lambda a, b: 0
    try:
        tray = tc.Tray()
        started = tray.start()
        hwnd = tray.hwnd
        added = tray.added
        icon_ok = tray.hicon_ok
        icon_paused = tray.hicon_paused
        tray.stop()
    finally:
        tc.shell32.Shell_NotifyIconW = orig
    ok = (started is False and hwnd is None and added is False
          and icon_ok is None and icon_paused is None)
    check("6 nim-add-fail", ok,
          "start=%s hwnd=%s added=%s icons=%s/%s"
          % (started, hwnd, added, icon_ok, icon_paused))


# ---------------------------------------------------------------- 7 共享图标不释放
def case_shared_icon():
    fake = 0x1234
    calls = []
    orig_img = tc.user32.LoadImageW
    orig_ico = tc.user32.LoadIconW
    orig_destroy = tc.user32.DestroyIcon
    orig_nim = tc.shell32.Shell_NotifyIconW
    tc.user32.LoadImageW = lambda *a: None
    tc.user32.LoadIconW = lambda *a: fake          # 假装拿到系统共享图标
    tc.user32.DestroyIcon = lambda h: calls.append(as_int(h)) or 1
    tc.shell32.Shell_NotifyIconW = lambda a, b: 0  # 注册失败，走清理分支
    try:
        tray = tc.Tray()
        started = tray.start()
        tray.stop()
        tray.stop()
    finally:
        tc.user32.LoadImageW = orig_img
        tc.user32.LoadIconW = orig_ico
        tc.user32.DestroyIcon = orig_destroy
        tc.shell32.Shell_NotifyIconW = orig_nim
    ok = (started is False and fake not in calls)
    check("7 shared-icon-kept", ok,
          "start=%s destroy_calls=%s" % (started, calls))


# ---------------------------------------------------------------- 8 窗口真的销毁
def case_window_gone():
    tray = tc.Tray()
    tray.start()
    hwnd = tray.hwnd
    alive_before = bool(u32.IsWindow(ctypes.c_void_p(hwnd))) if hwnd else False
    tray.stop()
    alive_after = bool(u32.IsWindow(ctypes.c_void_p(hwnd))) if hwnd else False
    ok = alive_before and not alive_after
    check("8 window-destroyed", ok, "before=%s after=%s" % (alive_before, alive_after))


def main():
    case_stop_idempotent()
    case_loop_no_leak()
    case_icons_destroyed()
    case_double_start()
    case_icon_load_fail()
    case_nim_add_fail()
    case_shared_icon()
    case_window_gone()

    failed = [n for n, ok in RESULTS if not ok]
    print("\n共 %d 条，失败 %d 条" % (len(RESULTS), len(failed)))
    print("RESULT: %s" % ("ALL EXPECTED" if not failed else "FAILED: " + ", ".join(failed)))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())