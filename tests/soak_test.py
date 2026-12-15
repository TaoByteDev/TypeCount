# -*- coding: utf-8 -*-
"""TypeCount 长跑（soak）测试。

目的：把「8 小时 / 24 小时长跑」这条验证做实，并且不碰真实键盘——
      按键由测试线程直接调用真实的 on_key() 产生，不注入任何系统输入事件。

复跑方式（在仓库根目录）：
    python tests/soak_test.py --minutes 30 --kps 8
    python tests/soak_test.py --minutes 480 --kps 8 --csv docs/soak-8h.csv

跑起来做三件事：
 1 生产者线程按 kps 调 on_key()，走的是钩子回调里那条真实路径
 2 落盘线程按 FLUSH_SEC=5 调 flush_once()，和后台驻留时完全一致的节奏
 3 采样线程按 --sample 记录私有内存、工作集、CPU 时间和 stats.json 大小

判据（R4 修正，见 tests/soak_metrics.py 的说明）：
 - 完整性用「累计事件数」判：发出 == 落盘累计 == 磁盘所有日期桶之和。
   绝不再拿「当天桶」判长跑完整性——跨午夜之后当天桶必然只含零点以后的部分。
 - 内存漂移两条都算：首末段均值之差 + 回归斜率折合 24 小时增长，任一超预算即失败。

说明：本测试不安装键盘钩子、不开窗口、不碰真实用户数据目录（TYPECOUNT_DIR 指向
      本次独占临时目录），也从不删除调用方给的父目录。
"""
import argparse
import ctypes
import csv
import ctypes.wintypes as wt
import datetime as dt
import json
import os
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _tmpdir  # noqa: E402  本次独占临时目录（v1.4.6）
import soak_metrics  # noqa: E402  纯函数指标（R4）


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


def _atomic_json(path, obj):
    """原子写一份 JSON（先写 .tmp 再 replace）。写失败只退回控制台，不掩盖结果。"""
    if not path:
        return False
    try:
        d = os.path.dirname(path)
        if d:
            os.makedirs(d, exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        return True
    except Exception:
        return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=30)
    ap.add_argument("--kps", type=float, default=8.0)
    ap.add_argument("--sample", type=float, default=30.0)
    ap.add_argument("--csv", default="")
    # 给 launcher / 看门狗 / verify 留可对账的进度与总结（不传则行为与以前一致）
    ap.add_argument("--progress-json", default="")
    ap.add_argument("--final-json", default="")
    ap.add_argument("--run-id", default="")
    ap.add_argument("--mem-budget-mb", type=float, default=1.5,
                    help="24 小时允许的私有内存净增长（默认 1.5，不要为了通过而调大）")
    args = ap.parse_args()

    # 采样间隔自适应：保证至少采到 10 个点，否则内存判据会因为「样本不足」
    # 直接判失败（build.ps1 的 1 分钟关卡就会永远红）。样本不足本身不判过，
    # 这里只是让短跑也能采够，判据强度不变。
    args.sample = max(1.0, min(args.sample, args.minutes * 60.0 / 10.0))

    # v1.4.6：调用方用 TYPECOUNT_SOAK_DIR 指定目录时，只在其下开本次独占子目录，
    # 绝不删调用方给的那个目录（以前的 rmtree(base) 会连它一起删掉）。
    env_base = os.environ.get("TYPECOUNT_SOAK_DIR")
    if env_base:
        base = _tmpdir.make_in(env_base, "soak_run")
    else:
        base = _tmpdir.make("tc_soak")
    os.environ["TYPECOUNT_DIR"] = base

    import typecount as tc

    # 开局自检：真实生效的数据目录必须就是本次新建的空目录。
    # 只查「base 是空的」没有意义（base 本来就是刚建的），必须核对 typecount
    # 真正用的 DATA_DIR，否则窗口期里一次读缓存就会把键写进真实用户目录。
    pre_files = sorted(os.listdir(base)) if os.path.isdir(base) else []
    same = os.path.normcase(os.path.abspath(tc.DATA_DIR)) == \
        os.path.normcase(os.path.abspath(base))
    if pre_files or not same:
        print("!! 数据目录隔离失败：base=%s 内容=%s，typecount 实际用 %s"
              % (base, pre_files, tc.DATA_DIR))
        print("RESULT: FAILED: DATA_DIR_NOT_ISOLATED")
        return 1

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
    started_at = dt.datetime.now()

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
    samples = []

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
            samples.append((el, priv))
            print("%8.1f %10.2f %10.2f %8.2f %10d %10.1f" % rows[-1])
            if csv_w:
                csv_w.writerow(rows[-1])
                csv_f.flush()
            _atomic_json(args.progress_json, {
                "run_id": args.run_id, "pid": os.getpid(),
                "ts": dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
                "elapsed_s": round(el, 1), "sent": sent[0], "saved": saved[0],
                "planned_s": round(args.minutes * 60.0, 1),
                "data_dir": base, "updated_epoch": int(time.time())})
    except KeyboardInterrupt:
        print("== 手动中断")
    finally:
        stop.set()
        th_p.join(timeout=5)
        th_f.join(timeout=8)
        time.sleep(0.2)
        n, _ = tc.flush_once(store)
        saved[0] += n
        # 从磁盘重新读一遍，而不是读内存里的 store：这样「内存有、磁盘没有」
        # 的写盘失败能被对账发现（旧实现直接读 store.day()，掩盖了写盘失败）
        fr = tc.Store()
        with fr.lock:
            days_snapshot = json.loads(json.dumps(fr.data["days"]))
        try:
            ctypes.WinDLL("winmm").timeEndPeriod(1)
        except Exception:
            pass

    elapsed = time.monotonic() - t0
    ended_at = dt.datetime.now()
    try:
        with open(tc.DATA_FILE, "r", encoding="utf-8") as f:
            disk_days = json.load(f).get("days", {})
    except Exception:
        disk_days = days_snapshot

    acct = soak_metrics.account(sent[0], saved[0], disk_days, kps=args.kps,
                               flush_sec=tc.FLUSH_SEC,
                               expect_days=soak_metrics.expected_days(
                                   started_at.date().isoformat(),
                                   ended_at.date().isoformat()))
    mem = soak_metrics.memory_stats(samples, threshold_mb=args.mem_budget_mb)
    try:
        with open(os.path.join(base, "error.log"), "r", encoding="utf-8",
                  errors="replace") as f:
            err_txt = f.read()
    except Exception:
        err_txt = ""
    save_fails = soak_metrics.save_failures(err_txt)

    print("\n== 结果 ==")
    print("发出按键   : %d" % acct["sent"])
    print("落盘累计   : %d" % acct["saved"])
    print("磁盘合计   : %d（所有日期桶之和，长跑完整性看这个）" % acct["disk_total"])
    print("当天桶     : %s = %d（只用于日报表，不参与完整性判定）"
          % (acct["today_key"], acct["today_keys"]))
    for k in sorted(acct["per_day"]):
        print("  %s : %d" % (k, acct["per_day"][k]))
    print("跨日容差   : ≤ %d 个键（kps × flush）" % acct["tolerance"])
    print("跑时长     : %.1f 分钟（%s → %s）"
          % (elapsed / 60.0, started_at.strftime("%Y-%m-%d %H:%M:%S"),
             ended_at.strftime("%Y-%m-%d %H:%M:%S")))
    print("计数校验   : %s，%s" % ("通过" if acct["ok"] else "失败（%s）" % acct["reason"],
                                  acct["detail"]))
    print("内存校验   : %s，%s" % ("通过" if mem["ok"] else "失败", mem["detail"]))
    print("写盘失败   : error.log 中 %d 条（与丢键分开统计）" % save_fails)

    ok = acct["ok"] and mem["ok"]
    if not ok:
        reasons = []
        if not acct["ok"]:
            reasons.append(acct["reason"])
        if not mem["ok"]:
            reasons.append("MEMORY_DRIFT")
        print("FAILED 原因: %s" % ", ".join(reasons))

    if args.csv:
        if csv_f:
            csv_f.close()
        print("CSV      : %s" % csv_path)

    _atomic_json(args.final_json, {
        "run_id": args.run_id, "pid": os.getpid(),
        "ts": ended_at.strftime("%Y-%m-%dT%H:%M:%S"),
        "started_at": started_at.strftime("%Y-%m-%dT%H:%M:%S"),
        "ended_at": ended_at.strftime("%Y-%m-%dT%H:%M:%S"),
        "sent": acct["sent"], "saved": acct["saved"],
        "total": acct["disk_total"], "total_kind": "cumulative_all_days",
        "today_key": acct["today_key"], "today_keys": acct["today_keys"],
        "per_day": acct["per_day"], "tolerance": acct["tolerance"],
        "reason": acct["reason"], "detail": acct["detail"], "ok_count": acct["ok"],
        "elapsed_s": round(elapsed, 1), "planned_s": round(args.minutes * 60.0, 1),
        "kps": args.kps, "ok_mem": mem["ok"], "mem": mem,
        "save_failures": save_fails, "data_dir": base,
        "result": "PASSED" if ok else "FAILED"})

    print("RESULT: %s" % ("ALL EXPECTED" if ok else "FAILED"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())