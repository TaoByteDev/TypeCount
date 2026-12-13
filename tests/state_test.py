# -*- coding: utf-8 -*-
"""TypeCount v1.3.2 监听状态准入测试。

复跑方式（在仓库根目录）：
    python tests/state_test.py

验的是 ListenerState.admit() 改成白名单之后的行为：
只有 ST_LISTEN 放行，其余四个状态一律不计数，并且分开记账：

    paused  -> dropped（用户主动暂停）
    init / error / quitting -> rejected（本来就不该有按键进来）

恒等式：seen == 准入数 + dropped + rejected。

全程直接调用 on_key()，不注入系统输入、不抢焦点。
"""
import os
import shutil
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

BASE = os.path.join(tempfile.gettempdir(), "tc_state")
shutil.rmtree(BASE, ignore_errors=True)
os.environ["TYPECOUNT_DIR"] = BASE

import typecount as tc  # noqa: E402

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond)))
    print("%-22s : %s %s" % (name, "PASS" if cond else "FAIL", detail))


def reset_all(state=tc.ST_LISTEN):
    tc.LISTENER.set(state)
    with tc.LISTENER.lock:
        tc.LISTENER.seen = 0
        tc.LISTENER.dropped = 0
        tc.LISTENER.rejected = 0
    with tc.PEND_LOCK:
        tc.PEND.update({"keys": 0, "backspace": 0, "hourly": [0] * 24,
                        "apps": {}, "last_ts": 0.0, "touched": False})


def pend_keys():
    with tc.PEND_LOCK:
        return tc.PEND["keys"]


def counters():
    return tc.LISTENER.counters()


# ---------------------------------------------------------------- 1~5 五个状态
def case_state(state, name, want_keys, want_drop, want_reject):
    reset_all(state)
    for _ in range(300):
        tc.on_key(0x41)          # 普通键
        tc.on_key(tc.VK_BACK)    # 退格键，走另一条分支
    c = counters()
    keys = pend_keys()
    ok = (keys == want_keys and c["dropped"] == want_drop
          and c["rejected"] == want_reject and c["seen"] == 600)
    check(name, ok, "keys=%d dropped=%d rejected=%d seen=%d"
          % (keys, c["dropped"], c["rejected"], c["seen"]))


def case_listening_counts():
    reset_all(tc.ST_LISTEN)
    for _ in range(300):
        tc.on_key(0x41)
        tc.on_key(tc.VK_BACK)     # 退格键，走另一条分支
    c = counters()
    keys = pend_keys()
    with tc.PEND_LOCK:
        back = tc.PEND["backspace"]
    ok = (keys == 600 and back == 300 and c["rejected"] == 0
          and c["dropped"] == 0 and c["seen"] == 600)
    check("2 listening-counts", ok, "keys=%d back=%d seen=%d" % (keys, back, c["seen"]))


# ---------------------------------------------------------------- 6 多线程切换
def case_concurrent_switch():
    """6 个线程狂按，同时另一个线程不停切状态。

    两条硬要求：
    - 不重复：keys 必须等于 admit() 返回 True 的次数；
    - 不丢失：keys + dropped + rejected 必须等于回调总次数。
    """
    reset_all(tc.ST_LISTEN)
    threads = 6
    per_thread = 4000
    total = threads * per_thread
    admitted = [0]
    stop = threading.Event()

    orig_admit = tc.LISTENER.admit

    def counting_admit():
        r = orig_admit()
        if r:
            admitted[0] += 1
        return r

    # 实例属性会挡住同名方法，on_key 里调的是这一层
    tc.LISTENER.admit = counting_admit

    states = [tc.ST_LISTEN, tc.ST_PAUSED, tc.ST_INIT, tc.ST_ERROR, tc.ST_QUIT]

    def flipper():
        i = 0
        while not stop.is_set():
            tc.LISTENER.set(states[i % len(states)])
            i += 1
            time.sleep(0.001)

    def hammer():
        for _ in range(per_thread):
            tc.on_key(0x41)

    try:
        fl = threading.Thread(target=flipper, daemon=True)
        fl.start()
        hs = [threading.Thread(target=hammer) for _ in range(threads)]
        for h in hs:
            h.start()
        for h in hs:
            h.join()
        stop.set()
        fl.join(timeout=3)
    finally:
        tc.LISTENER.admit = orig_admit
        tc.LISTENER.set(tc.ST_LISTEN)

    c = counters()
    keys = pend_keys()
    ok = (c["seen"] == total
          and keys == admitted[0]
          and keys + c["dropped"] + c["rejected"] == total)
    check("6 concurrent-switch", ok,
          "seen=%d keys=%d admitted=%d dropped=%d rejected=%d"
          % (c["seen"], keys, admitted[0], c["dropped"], c["rejected"]))


# ---------------------------------------------------------------- 7 暂停语义不变
def case_pause_semantics():
    reset_all(tc.ST_LISTEN)
    tc.on_key(0x41)
    pause_ok = tc.LISTENER.pause()
    for _ in range(50):
        tc.on_key(0x41)
    pause_again = tc.LISTENER.pause()      # 重复暂停无效
    resume_ok = tc.LISTENER.resume()
    tc.on_key(0x41)
    c = counters()
    keys = pend_keys()
    ok = (pause_ok and resume_ok and not pause_again and keys == 2
          and c["dropped"] == 50 and c["rejected"] == 0)
    check("7 pause-semantics", ok,
          "pause=%s again=%s resume=%s keys=%d dropped=%d"
          % (pause_ok, pause_again, resume_ok, keys, c["dropped"]))


# ---------------------------------------------------------------- 8 错误状态可恢复
def case_error_recover():
    reset_all(tc.ST_LISTEN)
    tc.LISTENER.error("模拟钩子异常")
    for _ in range(20):
        tc.on_key(0x41)
    before = counters()["rejected"]
    tc.LISTENER.set(tc.ST_LISTEN)
    for _ in range(20):
        tc.on_key(0x41)
    keys = pend_keys()
    ok = (before == 20 and keys == 20 and counters()["rejected"] == 20)
    check("8 error-recover", ok,
          "rejected=%d keys-after-recover=%d" % (before, keys))


def main():
    print("== 状态准入 ==")
    case_state(tc.ST_INIT, "1 init-no-count", 0, 0, 600)
    case_listening_counts()
    case_state(tc.ST_PAUSED, "3 paused-no-count", 0, 600, 0)
    case_state(tc.ST_ERROR, "4 error-no-count", 0, 0, 600)
    case_state(tc.ST_QUIT, "5 quit-no-count", 0, 0, 600)
    case_concurrent_switch()
    case_pause_semantics()
    case_error_recover()

    failed = [n for n, ok in RESULTS if not ok]
    print("\n共 %d 条，失败 %d 条" % (len(RESULTS), len(failed)))
    print("RESULT: %s" % ("ALL EXPECTED" if not failed else "FAILED: " + ", ".join(failed)))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())