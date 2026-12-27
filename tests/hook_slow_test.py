# -*- coding: utf-8 -*-
"""TypeCount v1.5.2 钩子回调卡顿留痕测试。

复跑方式（在仓库根目录）：
    python tests/hook_slow_test.py

验的是：键盘钩子链上别的程序卡住时，本程序能不能把「我这一段等了多久」记下来。

- 回调本身快（几百微秒）→ 不记脏、不刷日志；
- CallNextHookEx 被拖慢（模拟别的钩子卡）→ 记脏、计数、记最大耗时；
- 健康线程把脏标记落成日志后，脏标记清掉、日志里带毫秒数；
- 只有一条日志的限流语义：连续卡顿累加成一条，不刷屏。
"""
import os
import sys
import time

import _tmpdir

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

BASE = _tmpdir.make("tc_slow")     # 本次独占目录
os.environ["TYPECOUNT_DIR"] = BASE
os.environ["TYPECOUNT_LANG"] = "zh"
os.environ["TYPECOUNT_NO_APPS"] = "1"

import typecount as tc  # noqa: E402

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond)))
    print("%-26s : %s %s" % (name, "PASS" if cond else "FAIL", detail))


class FakeUser32(object):
    """替掉 tc.user32：CallNextHookEx 可以人为拖慢，其它属性照旧转发。"""

    def __init__(self, delay=0.0):
        self.delay = delay
        self.calls = 0

    def CallNextHookEx(self, h, nCode, wParam, lParam):
        self.calls += 1
        if self.delay:
            time.sleep(self.delay)
        return 0

    def __getattr__(self, name):
        return getattr(tc.user32, name)


def reset_state():
    tc.HOOK_SLOW_N[0] = 0
    tc.HOOK_SLOW_MAX[0] = 0.0
    tc.HOOK_SLOW_LAST[0] = 0.0
    tc.HOOK_SLOW_DIRTY[0] = 0
    tc.HOOK_EXC_DIRTY[0] = 0
    tc.LISTENER.set(tc.ST_LISTEN)


def feed(wParam, vk=0x41):
    kb = tc.KBDLLHOOKSTRUCT()
    kb.vkCode = vk
    addr = __import__("ctypes").cast(__import__("ctypes").byref(kb),
                                    __import__("ctypes").c_void_p).value
    return tc._hook_proc(0, wParam, addr)


def case_fast_not_flagged():
    reset_state()
    real = tc.user32
    tc.user32 = FakeUser32(0.0)
    try:
        for i in range(20):
            feed(tc.WM_KEYDOWN, 0x41 + i)
            feed(tc.WM_KEYUP, 0x41 + i)
    finally:
        tc.user32 = real
    ok = tc.HOOK_SLOW_N[0] == 0 and not tc.HOOK_SLOW_DIRTY[0]
    check("1 fast-not-flagged", ok,
          "慢计数=%d 脏=%d" % (tc.HOOK_SLOW_N[0], tc.HOOK_SLOW_DIRTY[0]))


def case_slow_flagged():
    reset_state()
    real = tc.user32
    tc.user32 = FakeUser32(0.25)          # 每次回调被拖 250ms
    try:
        feed(tc.WM_KEYDOWN, 0x41)
        feed(tc.WM_KEYUP, 0x41)
    finally:
        tc.user32 = real
    ok = (tc.HOOK_SLOW_N[0] == 2 and tc.HOOK_SLOW_DIRTY[0] == 1
          and tc.HOOK_SLOW_MAX[0] >= 0.2)
    check("2 slow-flagged", ok,
          "慢计数=%d 脏=%d 最长=%.0fms"
          % (tc.HOOK_SLOW_N[0], tc.HOOK_SLOW_DIRTY[0], tc.HOOK_SLOW_MAX[0] * 1000))


def case_max_kept():
    reset_state()
    real = tc.user32
    tc.user32 = FakeUser32(0.10)          # 100ms：不到阈值
    try:
        feed(tc.WM_KEYDOWN, 0x41)
    finally:
        tc.user32 = real
    small = tc.HOOK_SLOW_N[0]
    tc.user32 = FakeUser32(0.30)
    try:
        feed(tc.WM_KEYDOWN, 0x42)
        feed(tc.WM_KEYDOWN, 0x43)
    finally:
        tc.user32 = real
    ok = small == 0 and tc.HOOK_SLOW_N[0] == 2 and tc.HOOK_SLOW_MAX[0] >= 0.25
    check("3 threshold-and-max", ok,
          "100ms计=%d 300ms计=%d 最长=%.0fms"
          % (small, tc.HOOK_SLOW_N[0], tc.HOOK_SLOW_MAX[0] * 1000))


def case_drain_writes_log():
    reset_state()
    real = tc.user32
    tc.user32 = FakeUser32(0.22)
    try:
        feed(tc.WM_KEYDOWN, 0x41)
    finally:
        tc.user32 = real
    old = tc.LOG_FILE
    tc.LOG_FILE = os.path.join(BASE, "slow.log")
    try:
        wrote = tc.drain_hook_slow_log()
        again = tc.drain_hook_slow_log()
        text = ""
        if os.path.exists(tc.LOG_FILE):
            with open(tc.LOG_FILE, "r", encoding="utf-8") as f:
                text = f.read()
    finally:
        tc.LOG_FILE = old
    ok = (wrote is True and again is False and "钩子回调变慢" in text
          and "ms" in text and tc.HOOK_SLOW_DIRTY[0] == 0)
    check("4 drain-writes-once", ok,
          "第一次=%s 第二次=%s 脏=%d 日志=%r"
          % (wrote, again, tc.HOOK_SLOW_DIRTY[0], text.strip()[:60]))


def case_one_line_per_period():
    """连续卡 5 次，落盘只该有一行（累计 5 次），不刷屏。"""
    reset_state()
    real = tc.user32
    tc.user32 = FakeUser32(0.21)
    try:
        for i in range(5):
            feed(tc.WM_KEYDOWN, 0x50 + i)
    finally:
        tc.user32 = real
    old = tc.LOG_FILE
    tc.LOG_FILE = os.path.join(BASE, "slow2.log")
    try:
        tc.drain_hook_slow_log()
        lines = []
        if os.path.exists(tc.LOG_FILE):
            with open(tc.LOG_FILE, "r", encoding="utf-8") as f:
                lines = [x for x in f.read().splitlines() if x.strip()]
    finally:
        tc.LOG_FILE = old
    ok = (len(lines) == 1 and "5 次" in lines[0] and tc.HOOK_SLOW_N[0] == 5)
    check("5 one-line-not-spam", ok,
          "行数=%d 内容=%r" % (len(lines), lines[0][:70] if lines else ""))


def case_health_calls_drain():
    src = open(os.path.join(ROOT, "typecount.py"), encoding="utf-8").read()
    ok = ("drain_hook_slow_log()" in src and
          "HOOK_SLOW_SEC = 0.2" in src and
          src.count("time.perf_counter()") >= 2)
    check("6 wired-in-source", ok, "健康线程里调了 drain、阈值 0.2s")


def main():
    print("== 钩子卡顿留痕 ==")
    case_fast_not_flagged()
    case_slow_flagged()
    case_max_kept()
    case_drain_writes_log()
    case_one_line_per_period()
    case_health_calls_drain()

    failed = [n for n, ok in RESULTS if not ok]
    print("\n共 %d 条，失败 %d 条" % (len(RESULTS), len(failed)))
    print("RESULT: %s" % ("ALL EXPECTED" if not failed else "FAILED: " + ", ".join(failed)))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
