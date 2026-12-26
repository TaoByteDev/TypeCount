# -*- coding: utf-8 -*-
"""TypeCount v1.5.1 自动重复过滤 + 外壳窗口降噪测试。

复跑方式（在仓库根目录）：
    python tests/key_repeat_test.py

验两件事：

A. KeyRepeatFilter / _hook_proc 这条链路
   - 按住不放时系统刷出来的那串 KEYDOWN，只算一次；
   - 松开再按，算新的一次；
   - 漏掉 KEYUP（在别的会话里松开、钩子被短暂摘掉）不会让一个键永久失效；
   - WM_KEYUP / WM_SYSKEYUP 本身不计数；
   - 按下表不会无限增长；
   - 重装钩子 / 停止钩子会把按下状态清干净。

B. 外壳窗口（开始菜单、搜索、输入法候选框宿主）不再占「程序」榜，
   但普通程序的别名、按键总数照旧。

全程直接喂 _hook_proc 和 on_key()，不注入系统输入、不抢焦点。
"""
import ctypes
import os
import sys

import _tmpdir

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

BASE = _tmpdir.make("tc_repeat")   # 本次独占目录，只删这一份
os.environ["TYPECOUNT_DIR"] = BASE
os.environ["TYPECOUNT_LANG"] = "zh"
os.environ["TYPECOUNT_NO_APPS"] = "1"   # 不解析前台程序，结果只跟过滤器有关

import typecount as tc  # noqa: E402

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond)))
    print("%-24s : %s %s" % (name, "PASS" if cond else "FAIL", detail))


def reset_pend():
    tc.LISTENER.set(tc.ST_LISTEN)          # 不置监听态，on_key 会直接拒收
    with tc.PEND_LOCK:
        tc.PEND.update({"keys": 0, "backspace": 0, "hourly": [0] * 24,
                        "apps": {}, "last_ts": 0.0, "touched": False})


def pend_keys():
    with tc.PEND_LOCK:
        return tc.PEND["keys"]


def pend_apps():
    with tc.PEND_LOCK:
        return dict(tc.PEND["apps"])


def make_msg(vk):
    """造一个真的 KBDLLHOOKSTRUCT，返回它的地址（_hook_proc 的 lParam）。"""
    kb = tc.KBDLLHOOKSTRUCT()
    kb.vkCode = vk
    kb.scanCode = 0
    kb.flags = 0
    kb.time = 0
    kb.dwExtraInfo = 0
    return ctypes.cast(ctypes.byref(kb), ctypes.c_void_p).value, kb


def feed(wparam, vk):
    """走真实回调入口，模拟系统送来一条键盘消息。"""
    addr, kb = make_msg(vk)
    tc._hook_proc(0, wparam, addr)


# ---------------------------------------------------------------- A 过滤器本身
def case_hold_once():
    f = tc.KeyRepeatFilter()
    got = [f.key_down(0x41, 1000.0 + i * 0.031) for i in range(300)]
    check("1 hold-counts-once", sum(1 for g in got if g) == 1,
          "按下 300 次（约 9 秒）计了 %d 次" % sum(1 for g in got if g))


def case_release_then_press():
    f = tc.KeyRepeatFilter()
    a = f.key_down(0x41, 1000.0)
    f.key_up(0x41)
    b = f.key_down(0x41, 1000.4)
    f.key_up(0x41)
    c = f.key_down(0x41, 1000.8)
    check("2 release-then-press", (a, b, c) == (True, True, True), "%s" % ((a, b, c),))


def case_missed_keyup_stale():
    f = tc.KeyRepeatFilter()
    a = f.key_down(0x41, 1000.0)          # 按下
    b = f.key_down(0x41, 1002.0)          # 自动重复
    c = f.key_down(0x41, 1002.0 + f.STALE_SEC + 1.0)   # 早就该松开了，当新的一次
    check("3 missed-keyup-recovers", (a, b, c) == (True, False, True),
          "%s stale=%.0fs" % ((a, b, c), f.STALE_SEC))


def case_multi_keys():
    f = tc.KeyRepeatFilter()
    seq = [0x41, 0x42, 0x41, 0x42]        # 两个键交替，都还没松开
    got = [f.key_down(v, 1000.0 + i * 0.03) for i, v in enumerate(seq)]
    check("4 multi-key-alternate", got == [True, True, False, False], "%s" % (got,))


def case_bounded():
    f = tc.KeyRepeatFilter()
    for i in range(5000):
        f.key_down(i % 400, 1000.0 + i * 0.001)
    check("5 table-bounded", len(f.down) <= f.MAX_KEYS,
          "表里 %d 项，上限 %d" % (len(f.down), f.MAX_KEYS))


def case_reset():
    f = tc.KeyRepeatFilter()
    f.key_down(0x41, 1000.0)
    f.reset()
    check("6 reset-clears", f.down == {} and f.key_down(0x41, 1000.1) is True,
          "清空后可正常计数")


# ---------------------------------------------------------------- A' 真实回调
def case_hook_path_hold():
    reset_pend()
    tc.REPEAT_FILTER.reset()
    for _ in range(200):
        feed(tc.WM_KEYDOWN, 0x41)
    n = pend_keys()
    check("7 hook-hold-once", n == 1, "200 条 KEYDOWN 计了 %d 次" % n)


def case_hook_path_keyup_not_counted():
    reset_pend()
    tc.REPEAT_FILTER.reset()
    feed(tc.WM_KEYDOWN, 0x41)
    for _ in range(50):
        feed(tc.WM_KEYUP, 0x41)
    n = pend_keys()
    check("8 keyup-not-counted", n == 1, "KEYUP 刷 50 条后计了 %d 次" % n)


def case_hook_path_type_again():
    reset_pend()
    tc.REPEAT_FILTER.reset()
    feed(tc.WM_KEYDOWN, 0x41)
    feed(tc.WM_KEYDOWN, 0x41)          # 按住刷的
    feed(tc.WM_KEYUP, 0x41)
    feed(tc.WM_KEYDOWN, 0x41)          # 真的又按了一次
    feed(tc.WM_KEYUP, 0x41)
    n = pend_keys()
    check("9 type-twice-counts-2", n == 2, "两次真按 + 一次重复 = %d 次" % n)


def case_hook_path_syskey():
    reset_pend()
    tc.REPEAT_FILTER.reset()
    feed(tc.WM_SYSKEYDOWN, 0x12)       # Alt 按住
    feed(tc.WM_SYSKEYDOWN, 0x12)
    feed(tc.WM_SYSKEYUP, 0x12)
    n = pend_keys()
    check("10 syskey-hold-once", n == 1, "Alt 按住刷两下 = %d 次" % n)


def case_hook_path_backspace():
    reset_pend()
    tc.REPEAT_FILTER.reset()
    for _ in range(30):
        feed(tc.WM_KEYDOWN, tc.VK_BACK)     # 退格按住不放
    with tc.PEND_LOCK:
        back = tc.PEND["backspace"]
    check("11 backspace-hold-once", pend_keys() == 1 and back == 1,
          "keys=%d backspace=%d" % (pend_keys(), back))


def case_hook_exc_clean():
    """正常路径不能往 HOOK_EXC 里攒异常（攒了说明回调在天天出问题）。"""
    reset_pend()
    tc.REPEAT_FILTER.reset()
    before = tc.HOOK_EXC[0]
    for i in range(60):
        feed(tc.WM_KEYDOWN, 0x41 + (i % 5))
        feed(tc.WM_KEYUP, 0x41 + (i % 5))
    check("12 normal-path-no-exc", tc.HOOK_EXC[0] == before and pend_keys() == 60,
          "异常 %d → %d，计了 %d 次" % (before, tc.HOOK_EXC[0], pend_keys()))


# ---------------------------------------------------------------- B 外壳降噪
def case_shell_noise():
    noise = ["StartMenuExperienceHost.exe", "ShellExperienceHost.exe",
             "SearchHost.exe", "ShellHost.exe", "TextInputHost.exe",
             "startmenuexperiencehost.EXE"]
    got = [tc.app_label(x) for x in noise]
    check("13 shell-noise-dropped", all(g is None for g in got), "%s" % (got,))


def case_alias_kept():
    want = {"chrome.exe": "Chrome", "WeChat.exe": "微信",
            "explorer.exe": "资源管理器", "Minecraft.Windows.exe": "我的世界",
            "unknownthing.exe": "unknownthing", "noext": "noext"}
    got = {k: tc.app_label(k) for k in want}
    check("14 alias-unchanged", got == want, "%s" % (got,))


def case_noise_not_in_apps():
    """外壳窗口即使解析出空名字，也不会出现在 apps 里，按键照算。"""
    reset_pend()
    tc.REPEAT_FILTER.reset()
    os.environ.pop("TYPECOUNT_NO_APPS", None)      # 这一次要真的走程序名分支
    try:
        hw = tc.user32.GetForegroundWindow()
        tc.APP_LABELS[hw] = None                   # 模拟前台是开始菜单、解析结果为空
        tc.on_key(0x41)
        got, n = pend_apps(), pend_keys()
    finally:
        tc.APP_LABELS.pop(hw, None)
        os.environ["TYPECOUNT_NO_APPS"] = "1"
    check("15 noise-not-in-apps", got == {} and n == 1, "%s keys=%d" % (got, n))


def case_real_app_still_counted():
    reset_pend()
    tc.REPEAT_FILTER.reset()
    os.environ.pop("TYPECOUNT_NO_APPS", None)
    try:
        hw = tc.user32.GetForegroundWindow()
        tc.APP_LABELS[hw] = "微信"
        tc.on_key(0x41)
        tc.on_key(0x41)
        apps, n = pend_apps(), pend_keys()
    finally:
        tc.APP_LABELS.pop(hw, None)
        os.environ["TYPECOUNT_NO_APPS"] = "1"
    check("16 real-app-counted", apps.get("微信") == 2 and n == 2,
          "%s keys=%d" % (apps, n))


def case_source_wiring():
    """源码里 KEYUP 分支和重装/停止时的清空必须真的在。"""
    src = open(os.path.join(ROOT, "typecount.py"), encoding="utf-8").read()
    hooks = [
        ("WM_KEYUP", "def _hook_proc" in src and "wParam == WM_KEYUP" in src),
        ("WM_SYSKEYUP", "wParam == WM_SYSKEYUP" in src),
        ("keyup-consts", "WM_KEYUP = 0x0101" in src and "WM_SYSKEYUP = 0x0105" in src),
        ("reset-on-install", src.count("REPEAT_FILTER.reset()") >= 2),
        ("filter-before-count", "if REPEAT_FILTER.key_down(vk, time.monotonic()):" in src),
    ]
    bad = [n for n, ok in hooks if not ok]
    check("17 source-wiring", not bad, "缺：%s" % (bad,) if bad else "5 处全在")


def main():
    print("== 自动重复过滤 ==")
    case_hold_once()
    case_release_then_press()
    case_missed_keyup_stale()
    case_multi_keys()
    case_bounded()
    case_reset()
    print("== 真实回调链路 ==")
    case_hook_path_hold()
    case_hook_path_keyup_not_counted()
    case_hook_path_type_again()
    case_hook_path_syskey()
    case_hook_path_backspace()
    case_hook_exc_clean()
    print("== 外壳窗口降噪 ==")
    case_shell_noise()
    case_alias_kept()
    case_noise_not_in_apps()
    case_real_app_still_counted()
    case_source_wiring()

    failed = [n for n, ok in RESULTS if not ok]
    print("\n共 %d 条，失败 %d 条" % (len(RESULTS), len(failed)))
    print("RESULT: %s" % ("ALL EXPECTED" if not failed else "FAILED: " + ", ".join(failed)))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
