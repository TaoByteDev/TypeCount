"""TypeCount 并发与报告重试测试。

复跑方式（在仓库根目录）：
    python tests/concurrency_test.py

四个用例：
 1 naive-natural  : v1.0 的取值写法，自然交错（窗口窄，可能撞不上）
 2 naive-injected : v1.0 的取值写法，在"读完未清零"的缝隙注入一次线程切换，稳定复现丢数
 3 locked-slow    : v1.1 的写法，临界区人为拖慢 0.5ms，压力最大化，验证零丢失
 4 report-retry   : 报告渲染失败不落标记、冷却后可重试，成功才落标记
 5 internal-except: 真实 render_report + 真实 Tk，窗口内部回调异常能否传回调度线程
 6 mark-then-crash: 标记已落、窗口随后崩，标记是否能撤回
"""
import os
import shutil
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

# 数据写到临时目录，绝不碰真实统计
BASE = os.path.join(tempfile.gettempdir(), "tc_stress")
shutil.rmtree(BASE, ignore_errors=True)
os.environ["TYPECOUNT_DIR"] = BASE

import typecount as tc  # noqa: E402

sys.setswitchinterval(1e-6)   # 把 GIL 切换压到 1 微秒


def reset_pend():
    tc.PEND.update({"keys": 0, "backspace": 0, "hourly": [0] * 24,
                    "apps": {}, "last_ts": 0.0, "touched": False})


def naive_flush(inject_gap=False):
    """v1.0 的取值逻辑：读和清零是两条独立语句，中间没有任何保护。"""
    if not tc.PEND["touched"]:
        return 0
    d = tc.PEND["keys"]
    if inject_gap:
        time.sleep(0)          # 一切换线程，这几毫秒内进来的键就被清零带走了
    tc.PEND["keys"] = 0
    tc.PEND["touched"] = False
    return d


def run_naive(n, inject):
    reset_pend()
    total = [0]

    def hammer():
        for _ in range(n):
            tc.PEND["keys"] += 1
            tc.PEND["touched"] = True
            time.sleep(0)

    th = threading.Thread(target=hammer)
    th.start()
    while th.is_alive():
        total[0] += naive_flush(inject)
    total[0] += naive_flush(inject)
    return total[0]


class SlowLock:
    """仍是真互斥锁，只在进入临界区后多睡一会儿，用来放大交错压力。"""

    def __init__(self, inner, delay):
        self.inner = inner
        self.delay = delay

    def __enter__(self):
        self.inner.acquire()
        time.sleep(self.delay)
        return self

    def __exit__(self, *exc):
        self.inner.release()


def run_locked(n, slow_ms):
    reset_pend()
    # v1.3.2 起 admit() 是白名单，只有 listening 才放行；
    # 这条用例验的是锁，不是状态机，先把状态摆到 listening
    tc.LISTENER.set(tc.ST_LISTEN)
    real_lock = tc.PEND_LOCK
    if slow_ms:
        tc.PEND_LOCK = SlowLock(real_lock, slow_ms / 1000.0)
    store = tc.Store()
    total = [0]
    try:
        def hammer():
            for _ in range(n):
                tc.on_key(0x41)
                time.sleep(0)

        th = threading.Thread(target=hammer)
        th.start()
        while th.is_alive():
            d, _ = tc.flush_once(store)
            total[0] += d
        d, _ = tc.flush_once(store)
        total[0] += d
    finally:
        tc.PEND_LOCK = real_lock
    return total[0]


def test_report_retry():
    store = tc.Store()
    with store.lock:
        store.day()["keys"] = 100
        store.day()["report_shown"] = False
        store.save()

    tc.REPORT_HOUR = 0
    tc._last_check[0] = 0.0
    tc.REPORT_RETRY_AT[0] = 0.0
    tc.REPORT_BUSY[0] = False
    original = tc.render_report

    def boom(*a, **k):
        raise RuntimeError("simulated render failure")

    tc.render_report = boom
    tc._maybe_report(store)
    time.sleep(0.6)
    shown_after_fail = store.day()["report_shown"]
    cooldown = tc.REPORT_RETRY_AT[0] - time.monotonic()
    busy_after_fail = tc.REPORT_BUSY[0]

    def ok(store_, date_key=None, on_ready=None):
        if on_ready:
            on_ready()

    tc.render_report = ok
    tc.REPORT_RETRY_AT[0] = 0.0
    tc._last_check[0] = 0.0
    tc._maybe_report(store)
    time.sleep(0.6)
    shown_after_ok = store.day()["report_shown"]
    tc.render_report = original
    return shown_after_fail, cooldown, busy_after_fail, shown_after_ok


def _wait_idle(timeout=20.0):
    deadline = time.time() + timeout
    while tc.REPORT_BUSY[0] and time.time() < deadline:
        time.sleep(0.05)
    return not tc.REPORT_BUSY[0]


def _fresh_store(shown=False):
    store = tc.Store()
    with store.lock:
        store.day()["keys"] = 100
        store.day()["report_shown"] = shown
        store.save()
    tc.REPORT_BUSY[0] = False
    tc.REPORT_RETRY_AT[0] = 0.0
    return store


def test_internal_exception():
    """真实 render_report + 真实 Tk 窗口，让窗口内部回调抛异常。

    GPT 复审第 2 点：异常被 render_report 内部吃掉时，调度线程看不到失败，
    300 秒冷却就不会触发。这里验证异常一路抛回 show_report_async。
    """
    store = _fresh_store()
    real_mark = tc._mark_shown

    def boom(store_, date_key):
        raise RuntimeError("simulated internal failure")

    tc._mark_shown = boom
    try:
        started = tc.show_report_async(store, mark_on_ready=True)
        _wait_idle()
    finally:
        tc._mark_shown = real_mark

    shown = store.day()["report_shown"]
    cooldown = tc.REPORT_RETRY_AT[0] - time.monotonic()
    return started, shown, cooldown, tc.REPORT_BUSY[0]


def test_mark_then_crash():
    """标记已落、窗口随后崩：标记必须撤回，当天还能再弹。"""
    import tkinter
    store = _fresh_store()
    orig = tkinter.Misc.mainloop

    def crash(self, n=0):
        raise RuntimeError("simulated mainloop crash")

    tkinter.Misc.mainloop = crash
    try:
        tc.show_report_async(store, mark_on_ready=True)
        _wait_idle()
    finally:
        tkinter.Misc.mainloop = orig

    return store.day()["report_shown"], tc.REPORT_RETRY_AT[0] - time.monotonic()


def test_hidden_window_ok():
    """真实窗口但建好就隐藏（不抢焦点），300ms 后自动关。

    覆盖成功路径：标记要落、busy 要复位，进程退出不能崩。
    """
    import tkinter
    store = _fresh_store()
    orig_tk = tkinter.Tk
    orig_loop = tkinter.Misc.mainloop

    class HiddenTk(orig_tk):
        def __init__(self, *a, **k):
            orig_tk.__init__(self, *a, **k)
            self.withdraw()

    def brief_loop(self, n=0):
        self.after(300, self.destroy)
        return orig_loop(self, n)

    tkinter.Tk = HiddenTk
    tkinter.Misc.mainloop = brief_loop
    try:
        tc.show_report_async(store, mark_on_ready=True)
        _wait_idle()
    finally:
        tkinter.Tk = orig_tk
        tkinter.Misc.mainloop = orig_loop

    return store.day()["report_shown"], tc.REPORT_BUSY[0]


def test_start_failure():
    """Thread.start() 抛异常：忙标志必须复位、冷却生效、之后还能再弹。"""
    store = _fresh_store()
    orig_thread = tc.threading.Thread

    class BadThread(object):
        def __init__(self, *a, **k):
            pass

        def start(self):
            raise RuntimeError("simulated thread start failure")

    tc.threading.Thread = BadThread
    try:
        started = tc.show_report_async(store, mark_on_ready=True)
    finally:
        tc.threading.Thread = orig_thread

    busy = tc.REPORT_BUSY[0]
    cooldown = tc.REPORT_RETRY_AT[0] - time.monotonic()

    # 冷却期内 _maybe_report 不该再尝试
    tc._last_check[0] = 0.0
    tc.REPORT_HOUR = 0
    blocked = tc.REPORT_BUSY[0]
    tc._maybe_report(store)
    still_blocked = (tc.REPORT_BUSY[0] is False and
                     store.day()["report_shown"] is False)

    # 冷却过了、线程能起了，必须还能弹（这里用假渲染，不开真窗口）
    orig_render = tc.render_report

    def fake(store_, date_key=None, on_ready=None):
        if on_ready:
            on_ready()
        return True

    tc.render_report = fake
    tc.REPORT_RETRY_AT[0] = 0.0
    try:
        again = tc.show_report_async(store, mark_on_ready=True)
        _wait_idle()
    finally:
        tc.render_report = orig_render
    shown_after_retry = store.day()["report_shown"]

    return started, busy, cooldown, blocked, still_blocked, again, shown_after_retry


def test_callback_exception():
    """真的走 root.report_callback_exception：Tk 回调里抛异常。

    不复用 _mark_shown 抛异常那条路径——这里让窗口立起来之后，
    由 after 定时回调主动抛 ZeroDivisionError，看钩子能否收住并上抛。
    """
    import tkinter
    store = _fresh_store()
    orig_loop = tkinter.Misc.mainloop

    def loop_with_bad_callback(self, n=0):
        self.after(80, lambda: 1 / 0)
        return orig_loop(self, n)

    tkinter.Misc.mainloop = loop_with_bad_callback
    try:
        started = tc.show_report_async(store, mark_on_ready=True)
        _wait_idle()
    finally:
        tkinter.Misc.mainloop = orig_loop

    return (started, store.day()["report_shown"],
            tc.REPORT_RETRY_AT[0] - time.monotonic(), tc.REPORT_BUSY[0])


def main():
    n1, rounds1 = 40000, 5
    lost = sum(n1 - run_naive(n1, False) for _ in range(rounds1))
    print("[1] naive-natural  : sent=%-7d lost=%-6d (%s)"
          % (n1 * rounds1, lost, "lost" if lost else "window too narrow this round"))

    n2, rounds2 = 10000, 3
    lost2 = sum(n2 - run_naive(n2, True) for _ in range(rounds2))
    print("[2] naive-injected : sent=%-7d lost=%-6d -> %s"
          % (n2 * rounds2, lost2, "BUG REPRODUCED" if lost2 else "unexpected"))

    n3 = 5000
    got3 = run_locked(n3, slow_ms=0.5)
    print("[3] locked-slow    : sent=%-7d captured=%-6d lost=%-6d -> %s"
          % (n3, got3, n3 - got3, "PASS" if got3 == n3 else "FAIL"))

    f1, cooldown, busy, f2 = test_report_retry()
    print("[4] report-failure : report_shown=%s (want False) cooldown=%.0fs busy=%s"
          % (f1, cooldown, busy))
    print("[5] report-retry   : report_shown=%s (want True)" % f2)

    started, shown3, cd3, busy3 = test_internal_exception()
    print("[6] internal-except: started=%s report_shown=%s (want False) "
          "cooldown=%.0fs (want ~300) busy=%s"
          % (started, shown3, cd3, busy3))
    shown4, cd4 = test_mark_then_crash()
    print("[7] mark-then-crash: report_shown=%s (want False) cooldown=%.0fs (want ~300)"
          % (shown4, cd4))
    shown5, busy5 = test_hidden_window_ok()
    print("[8] real-window-ok : report_shown=%s (want True) busy=%s (want False)"
          % (shown5, busy5))

    s6, b6, cd6, blk6, still6, again6, shown6 = test_start_failure()
    print("[9] start-failure  : started=%s (want False) busy=%s (want False) "
          "cooldown=%.0fs (want ~300)" % (s6, b6, cd6))
    print("[10] retry-after-fail: again=%s (want True) report_shown=%s (want True) "
          "still-blocked=%s" % (again6, shown6, still6))
    s7, shown7, cd7, busy7 = test_callback_exception()
    print("[11] tk-callback-exc: started=%s report_shown=%s (want False) "
          "cooldown=%.0fs (want ~300) busy=%s" % (s7, shown7, cd7, busy7))

    ok_all = (lost2 > 0 and got3 == n3 and f1 is False and f2 is True
              and started is True and shown3 is False and 250 < cd3 < 320
              and busy3 is False
              and shown4 is False and 250 < cd4 < 320
              and shown5 is True and busy5 is False
              and s6 is False and b6 is False and 250 < cd6 < 320 and blk6 is False
              and again6 is True and shown6 is True and still6 is True
              and s7 is True and shown7 is False and 250 < cd7 < 320
              and busy7 is False)
    print("RESULT:", "ALL EXPECTED" if ok_all else "CHECK FAILED")
    return 0 if ok_all else 1


if __name__ == "__main__":
    sys.exit(main())