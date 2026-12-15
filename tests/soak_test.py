# -*- coding: utf-8 -*-
"""TypeCount 长跑（soak）测试。

目的：把「8 小时 / 24 小时长跑」这条未完成的验证补上，并且不碰真实键盘——
      按键由测试线程直接调用真实的 on_key() 产生，不注入任何系统输入事件。

复跑方式（在仓库根目录）：
    python tests/soak_test.py --minutes 30 --kps 8
    python tests/soak_test.py --minutes 480 --kps 8 --csv docs/soak-8h.csv

跑起来做三件事：
 1 生产者线程按 kps 调 on_key()，走的是钩子回调里那条真实路径
 2 落盘线程按 FLUSH_SEC=5 调 flush_once()，和后台驻留时完全一致的节奏
 3 采样线程每 30 秒记录私有内存、工作集、CPU 时间和 stats.json 大小

判定标准：
 - 落盘总数 == 发出的按键数（一个都不丢）
 - 私有内存没有持续上涨趋势（首小时均值和末段均值之差 < 1.5 MB）
"""
import argparse
import ctypes
import csv
import ctypes.wintypes as wt
import os
import shutil
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import _tmpdir  # noqa: E402  本次独占临时目录（v1.4.6）


class PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
    _fields_ = [("cb", wt.DWORD),
                ("PageFaultCount", wt.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
                ("PrivateUsage", ctypes.c_size_t)]


_psapi = ctypes.WinDLL("psapi")
_k32 = ctypes.WinDLL("kernel32")
_k32.GetCurrentProcess.restype = ctypes.c_void_p
_psapi.GetProcessMemoryInfo.restype = wt.BOOL
_psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p,
                                        ctypes.POINTER(PROCESS_MEMORY_COUNTERS_EX),
                                        wt.DWORD]


def mem_snapshot():
    c = PROCESS_MEMORY_COUNTERS_EX()
    c.cb = ctypes.sizeof(c)
    # 64 位句柄必须按 c_void_p 传，默认 int 会被截断，导致整次调用返回 0
    _psapi.GetProcessMemoryInfo(ctypes.c_void_p(_k32.GetCurrentProcess()),
                               ctypes.byref(c), c.cb)
    return c.PrivateUsage / 1048576.0, c.WorkingSetSize / 1048576.0


def cpu_seconds():
    k32 = ctypes.WinDLL("kernel32")
    k32.GetCurrentProcess.restype = ctypes.c_void_p
    h = k32.GetCurrentProcess()
    ct, et, kt, ut = (wt.FILETIME() for _ in range(4))
    k32.GetProcessTimes(ctypes.c_void_p(h), ctypes.byref(ct), ctypes.byref(et),
                        ctypes.byref(kt), ctypes.byref(ut))

    def to_s(ft):
        return ((ft.dwHighDateTime << 32) | ft.dwLowDateTime) / 1e7
    return to_s(kt) + to_s(ut)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=30)
    ap.add_argument("--kps", type=float, default=8.0)
    ap.add_argument("--sample", type=float, default=30.0)
    ap.add_argument("--csv", default="")
    args = ap.parse_args()

    # v1.4.6：调用方用 TYPECOUNT_SOAK_DIR 指定目录时，只在其下开本次独占子目录，
    # 绝不删调用方给的那个目录（以前的 rmtree(base) 会连它一起删掉）。
    env_base = os.environ.get("TYPECOUNT_SOAK_DIR")
    if env_base:
        base = _tmpdir.make_in(env_base, "soak_run")
    else:
        base = _tmpdir.make("tc_soak")
    os.environ["TYPECOUNT_DIR"] = base

    import typecount as tc

    try:
        ctypes.WinDLL("winmm").timeBeginPeriod(1)
    except Exception:
        pass

    store = tc.Store()
    tc.LISTENER.set(tc.ST_LISTEN)

    sent = [0]
    saved = [0]
    stop = threading.Event()
    horizon = time.monotonic() + args.minutes * 60.0
    interval = 1.0 / max(args.kps, 0.1)

    def producer():
        next_at = time.perf_counter()
        while not stop.is_set():
            tc.on_key(0x41)
            sent[0] += 1
            next_at += interval
            gap = next_at - time.perf_counter()
            if gap > 0:
                time.sleep(gap)
            else:
                next_at = time.perf_counter()   # 落后就重新对齐，不追帧

    def flusher():
        prev = time.time()
        while not stop.is_set():
            stop.wait(tc.FLUSH_SEC)
            n, last_ts = tc.flush_once(store)
            saved[0] += n
            if n and last_ts:
                span = min(max(0.0, last_ts - prev), tc.FLUSH_SEC)
                with store.lock:
                    store.day()["active_seconds"] += span
                    store.save()
            prev = time.time()

    t0 = time.monotonic()
    c0 = cpu_seconds()
    rows = []

    csv_path = ""
    csv_f = None
    csv_w = None
    if args.csv:
        csv_path = args.csv if os.path.isabs(args.csv) else os.path.join(ROOT, args.csv)
        os.makedirs(os.path.dirname(csv_path), exist_ok=True)
        # 边跑边写：中途被打断也留得下已经采到的点
        csv_f = open(csv_path, "w", newline="", encoding="utf-8")
        csv_w = csv.writer(csv_f)
        csv_w.writerow(["elapsed_s", "private_mb", "workingset_mb", "cpu_pct",
                        "saved_keys", "json_kb"])
        csv_f.flush()

    th_p = threading.Thread(target=producer, daemon=True)
    th_f = threading.Thread(target=flusher, daemon=True)
    th_p.start()
    th_f.start()

    print("== 开始长跑：%.1f 分钟，%.1f 键/秒，数据目录 %s" % (args.minutes, args.kps, base))
    print("%8s %10s %10s %8s %10s %10s" % ("elapsed", "privateMB", "wsMB", "cpu%",
                                           "saved", "jsonKB"))
    try:
        while time.monotonic() < horizon and not stop.is_set():
            time.sleep(min(args.sample, max(1.0, horizon - time.monotonic())))
            el = time.monotonic() - t0
            priv, ws = mem_snapshot()
            cpu = (cpu_seconds() - c0) / max(el, 0.001) * 100.0
            try:
                jsz = os.path.getsize(tc.DATA_FILE) / 1024.0
            except Exception:
                jsz = 0.0
            rows.append((round(el, 1), round(priv, 2), round(ws, 2), round(cpu, 2),
                         saved[0], round(jsz, 1)))
            print("%8.1f %10.2f %10.2f %8.2f %10d %10.1f" % rows[-1])
            if csv_w:
                csv_w.writerow(rows[-1])
                csv_f.flush()
    except KeyboardInterrupt:
        print("== 手动中断")
    finally:
        stop.set()
        th_p.join(timeout=5)
        th_f.join(timeout=8)
        time.sleep(0.2)
        n, _ = tc.flush_once(store)
        saved[0] += n
        with store.lock:
            total = store.day()["keys"]
        try:
            ctypes.WinDLL("winmm").timeEndPeriod(1)
        except Exception:
            pass

    elapsed = time.monotonic() - t0
    print("\n== 结果 ==")
    print("发出按键 : %d" % sent[0])
    print("落盘累计 : %d" % saved[0])
    print("存储总数 : %d" % total)
    print("跑时长   : %.1f 分钟" % (elapsed / 60.0))

    if rows:
        head = [r[1] for r in rows[:max(1, len(rows) // 6)]]
        tail = [r[1] for r in rows[-max(1, len(rows) // 6):]]
        drift = sum(tail) / len(tail) - sum(head) / len(head)
        print("私有内存 : 首段 %.2f MB / 末段 %.2f MB / 漂移 %+.2f MB"
              % (sum(head) / len(head), sum(tail) / len(tail), drift))
    else:
        drift = 0.0

    ok_count = (sent[0] == saved[0] == total)
    ok_mem = abs(drift) < 1.5
    print("计数校验 : %s" % ("通过（零丢失）" if ok_count else "失败"))
    print("内存校验 : %s" % ("通过（无持续上涨）" if ok_mem else "失败（存在上涨趋势）"))

    if args.csv:
        if csv_f:
            csv_f.close()
        print("CSV      : %s" % csv_path)

    print("RESULT: %s" % ("ALL EXPECTED" if (ok_count and ok_mem) else "FAILED"))
    return 0 if (ok_count and ok_mem) else 1


if __name__ == "__main__":
    sys.exit(main())