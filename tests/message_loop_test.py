# -*- coding: utf-8 -*-
"""TypeCount v1.3.3 消息循环退出语义测试。

复跑方式（在仓库根目录）：
    python tests/message_loop_test.py

GetMessageW 三种返回值必须分开处理：
  > 0  正常消息
  = 0  WM_QUIT，正常退出，状态不能被改成「监听异常」
  = -1 出错，必须进 ST_ERROR、写日志、并且照样把钩子和托盘窗口清干净

四条用例：
 1 quit-zero      : 打桩返回 0（模拟 WM_QUIT）：不算异常，状态保持 listening，资源收回
 2 error-minus1   : 打桩返回 -1 且 last_error=87：状态变 ST_ERROR、日志有错误码、钩子摘掉
 3 error-cleans   : -1 退出时托盘窗口/图标同样被 stop() 清掉
 4 real-quit      : 真消息循环 + stop_hook()：状态仍是 listening，未被误判为异常
"""
import ctypes
import os
import shutil
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

BASE = os.path.join(tempfile.gettempdir(), "tc_msgloop")
shutil.rmtree(BASE, ignore_errors=True)
os.environ["TYPECOUNT_DIR"] = BASE

import typecount as tc  # noqa: E402

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond)))
    print("%-22s : %s %s" % (name, "PASS" if cond else "FAIL", detail))


def log_after(mark_size):
    """只读本次用例新写进去的那段日志，避免被历史内容干扰。"""
    try:
        with open(tc.LOG_FILE, "r", encoding="utf-8") as f:
            f.seek(mark_size)
            return f.read()
    except Exception:
        return ""


def log_size():
    try:
        return os.path.getsize(tc.LOG_FILE)
    except Exception:
        return 0


def reset_state(state=tc.ST_LISTEN):
    tc.LISTENER.set(state)
    with tc.LISTENER.lock:
        tc.LISTENER.seen = 0
        tc.LISTENER.dropped = 0
        tc.LISTENER.rejected = 0


def wait_pump_gone(timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        th = tc.PUMP_THREAD[0]
        if (tc.PUMP_TID[0] == 0 and tc.HOOK_HANDLE[0] is None
                and (th is None or not th.is_alive())):
            return True
        time.sleep(0.05)
    return False


# ---------------------------------------------------------------- 1 返回 0
def case_quit_zero():
    reset_state(tc.ST_LISTEN)
    mark = log_size()
    orig = tc.user32.GetMessageW
    tc.user32.GetMessageW = lambda *a: 0          # 立刻模拟 WM_QUIT
    try:
        tc.start_hook()
        gone = wait_pump_gone()
    finally:
        tc.user32.GetMessageW = orig
        tc.stop_hook()
    state = tc.LISTENER.get()
    text = log_after(mark)
    ok = gone and state == tc.ST_LISTEN and "消息循环异常退出" not in text
    check("1 quit-zero", ok,
          "gone=%s state=%s log_err=%s" % (gone, state, bool(text.strip())))


# ---------------------------------------------------------------- 2 返回 -1
def case_error_minus1():
    reset_state(tc.ST_LISTEN)
    tc.HOOK_ERR[0] = 0
    mark = log_size()

    def bad(*a):
        ctypes.set_last_error(87)                 # ERROR_INVALID_PARAMETER
        return -1

    orig = tc.user32.GetMessageW
    tc.user32.GetMessageW = bad
    try:
        tc.start_hook()
        gone = wait_pump_gone()
    finally:
        tc.user32.GetMessageW = orig
        tc.stop_hook()
    state, _, _ = tc.LISTENER.snapshot()
    text = log_after(mark)
    ok = (gone and state == tc.ST_ERROR
          and "消息循环异常退出" in text
          and "错误码 87" in text
          and "GetMessageW=-1 err=87" in text)
    check("2 error-minus1", ok,
          "gone=%s state=%s code_logged=%s" % (gone, state, "错误码 87" in text))


# ---------------------------------------------------------------- 3 -1 时清托盘
def case_error_cleans_tray():
    reset_state(tc.ST_LISTEN)
    tray = tc.Tray(tip="消息循环测试")
    tc.TRAY[0] = tray

    def before_loop():
        return tray.start()

    def bad(*a):
        ctypes.set_last_error(5)                  # ERROR_ACCESS_DENIED
        return -1

    orig = tc.user32.GetMessageW
    tc.user32.GetMessageW = bad
    try:
        tc.start_hook(before_loop=before_loop)
        gone = wait_pump_gone()
    finally:
        tc.user32.GetMessageW = orig
        tc.stop_hook()
    ok = (gone and tray.added is False and tray.hwnd is None
          and tray.hicon_ok is None and tray.hicon_paused is None
          and tray._own_ok is False)
    tc.TRAY[0] = None
    check("3 error-cleans-tray", ok,
          "gone=%s added=%s hwnd=%s icons=%s"
          % (gone, tray.added, tray.hwnd, tray.hicon_ok))


# ---------------------------------------------------------------- 4 真消息循环
def case_real_quit():
    reset_state(tc.ST_LISTEN)
    mark = log_size()
    started = tc.start_hook()
    time.sleep(0.3)
    stopped = tc.stop_hook()
    gone = wait_pump_gone()
    state = tc.LISTENER.get()
    text = log_after(mark)
    ok = (started and stopped and gone and state == tc.ST_LISTEN
          and "消息循环异常退出" not in text)
    check("4 real-quit", ok,
          "start=%s stop=%s state=%s" % (started, stopped, state))


def main():
    case_quit_zero()
    case_error_minus1()
    case_error_cleans_tray()
    case_real_quit()

    failed = [n for n, ok in RESULTS if not ok]
    print("\n共 %d 条，失败 %d 条" % (len(RESULTS), len(failed)))
    print("RESULT: %s" % ("ALL EXPECTED" if not failed else "FAILED: " + ", ".join(failed)))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())