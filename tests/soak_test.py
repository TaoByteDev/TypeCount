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
import soak_finalize  # noqa: E402  收尾编排（R4.1）
from soak_atomic import atomic_json  # noqa: E402  原子写（R4.1，可离线故障注入）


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


def parse_expect_per_day(text):
    """把 "2026-12-15=396112,2026-12-16=35156" 解析成 {date: n}；解析不了就抛 ValueError。"""
    out = {}
    for part in (text or "").replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        if "=" not in part:
            raise ValueError("每日期望格式不对：%r（应为 日期=键数）" % part)
        k, v = part.split("=", 1)
        k, v = k.strip(), v.strip()
        if len(k) != 10 or k[4] != "-" or k[7] != "-":
            raise ValueError("每日期望的日期格式不对：%r" % k)
        try:
            out[k] = int(v)
        except ValueError:
            raise ValueError("每日期望的键数不是整数：%r" % v)
    return out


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
    # 每日期望计数，形如 "2026-12-15=396112,2026-12-16=35156"。
    # 不传就只能核「桶齐不齐 / 合计对不对 / 桶内自洽」，每日分布会标记为无法验证。
    ap.add_argument("--expect-per-day", default="",
                    help="每日期望计数，如 2026-12-15=396112,2026-12-16=35156")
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
        # R4.3：调用方指定了持久数据根，说明这次数据是**证据**，报告要能核对原始 stats.json。
        # 以前 atexit 会把这份目录一并删掉，结果是 final.json 里的 data_dir 指向一个
        # 已经不存在的目录（正常退出必删，只有被 watchdog 打死才侥幸留下）。这里摘掉自动清理。
        _tmpdir.retain(base)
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
                # 用 stop.wait 而不是 time.sleep：低 kps 时 gap 可能长达 10 秒，
                # time.sleep 会让收尾的 drain 白白等到超时，把正常退出误报成线程卡住。
                if stop.wait(gap):
                    break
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
            atomic_json(args.progress_json, {
                "run_id": args.run_id, "pid": os.getpid(),
                "ts": dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
                "elapsed_s": round(el, 1), "sent": sent[0], "saved": saved[0],
                "planned_s": round(args.minutes * 60.0, 1),
                "data_dir": base, "updated_epoch": int(time.time())})
    except KeyboardInterrupt:
        print("== 手动中断")
    finally:
        # 顺序不能乱：先停 → 再确认线程真的退了 → 才允许最终 flush。
        # 线程还活着就 flush，会和它并发写同一份 PEND：要么重复计数，
        # 要么漏掉它后面又加进来的键，两种都会污染结论。
        stop.set()
        drain_res = soak_finalize.drain([("producer", th_p, 5.0),
                                         ("flusher", th_f, 8.0)])
        flush_n = 0
        flush_error = ""
        days_snapshot = {}
        if drain_res["ok"]:
            time.sleep(0.2)
            try:
                n, _ = tc.flush_once(store)
                flush_n = n
                saved[0] += n
            except Exception as e:      # 最终 flush 自己炸了，也必须留痕
                flush_error = "%s: %s" % (type(e).__name__, e)
            # 从磁盘重新读一遍，而不是读内存里的 store：这样「内存有、磁盘没有」
            # 的写盘失败能被对账发现（旧实现直接读 store.day()，掩盖了写盘失败）
            try:
                fr = tc.Store()
                with fr.lock:
                    days_snapshot = json.loads(json.dumps(fr.data["days"]))
            except Exception as e:
                if not flush_error:
                    flush_error = "READ_BACK_FAILED %s: %s" % (type(e).__name__, e)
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

    expect_per_day = {}
    expect_err = ""
    try:
        expect_per_day = parse_expect_per_day(args.expect_per_day)
    except ValueError as e:
        expect_err = str(e)
        print("!! --expect-per-day 解析失败：%s（本次按「无法验证分布」处理，不能算通过）" % e)

    # 指标计算自己炸了（例如统计文件里有解析不了的字段）也必须留一份报告：
    # 不许因为一个异常就什么都不写、什么都不打。R4.2 加了这层网。
    internal_error = ""
    try:
        acct = soak_metrics.account(
            sent[0], saved[0], disk_days, kps=args.kps, flush_sec=tc.FLUSH_SEC,
            expect_days=soak_metrics.expected_days(started_at.date().isoformat(),
                                                  ended_at.date().isoformat()),
            expect_per_day=expect_per_day or None)
        mem = soak_metrics.memory_stats(samples, threshold_mb=args.mem_budget_mb)
        save_scan = soak_metrics.scan_save_failures(
            [tc.LOG_FILE, tc.LOG_FILE + ".1"])
    except Exception as e:
        internal_error = "%s: %s" % (type(e).__name__, e)
        acct = mem = save_scan = None
        print("!! 指标计算异常：%s（照常写报告，判 FAILED）" % internal_error)

    print("\n== 结果 ==")
    if acct is None:
        print("计数校验   : 未完成（指标计算异常）")
        print("内存校验   : 未完成")
        print("写盘失败   : 未扫描")
    else:
        print("发出按键   : %d" % acct["sent"])
        print("落盘累计   : %d" % acct["saved"])
        print("磁盘合计   : %d（所有日期桶之和，长跑完整性看这个）" % acct["disk_total"])
        print("当天桶     : %s = %d（只用于日报表，不参与完整性判定）"
              % (acct["today_key"], acct["today_keys"]))
        for k in sorted(acct["per_day"]):
            print("  %s : %d" % (k, acct["per_day"][k]))
        print("跨日容差   : ≤ %d 个键（只用于首末两天的每日分布）" % acct["tolerance"])
        print("计数校验   : %s，%s"
              % ("完整通过" if acct["ok"] else
                 ("核心累计通过（每日分布未验证）" if acct["core_ok"]
                  else "失败（%s）" % acct["reason"]),
                 acct["detail"]))
        print("每日分布   : %s" % ("已验证：" + acct["dist"]["note"] if acct["dist_verified"]
                                   else "无法验证：" + acct["dist"]["note"]))
        print("内存校验   : %s，%s" % ("通过" if mem["ok"] else "失败", mem["detail"]))
        print("写盘失败   : %d 条（%s）"
              % (save_scan["count"], "统计完整" if save_scan["complete"]
                 else "统计不完整，不能当零失败：" + save_scan["note"]))
    print("跑时长     : %.1f 分钟（%s → %s）"
          % (elapsed / 60.0, started_at.strftime("%Y-%m-%d %H:%M:%S"),
             ended_at.strftime("%Y-%m-%d %H:%M:%S")))
    print("线程收尾   : %s" % ("OK，" + drain_res["detail"] if drain_res["ok"]
                              else "失败，" + drain_res["detail"]))
    print("最终 flush : %s" % (("做了，补落盘 %d 个键" % flush_n) if drain_res["ok"]
                               else "跳过（线程没退，不允许 flush）"))

    v = soak_finalize.verdict(drain_res, acct, mem, flush_error, save_scan)
    if v["reasons"]:
        print("FAILED 原因: %s" % ", ".join(v["reasons"]))
    if v["unverified"]:
        print("未验证项   : %s%s"
              % (", ".join(v["unverified"]),
                 "" if v["reasons"] else "（这些没法核，所以本次不算通过）"))

    if args.csv:
        if csv_f:
            csv_f.close()
        print("CSV      : %s" % csv_path)

    final = soak_finalize.build_final(
        {"run_id": args.run_id, "pid": os.getpid(),
         "ts": ended_at.strftime("%Y-%m-%dT%H:%M:%S"),
         "started_at": started_at.strftime("%Y-%m-%dT%H:%M:%S"),
         "ended_at": ended_at.strftime("%Y-%m-%dT%H:%M:%S"),
         "elapsed_s": round(elapsed, 1), "planned_s": round(args.minutes * 60.0, 1),
         "kps": args.kps, "data_dir": base,
         "save_failures": save_scan["count"] if save_scan else None,
         "save_failures_complete": save_scan["complete"] if save_scan else False,
         "save_failures_note": save_scan["note"] if save_scan else "未扫描",
         "expect_per_day_error": expect_err},
        drain_res, acct, mem, flush_n=flush_n, flush_error=flush_error,
        save_scan=save_scan)
    if internal_error:
        # 指标没算出来：result 不能靠 build_final 的默认值混过去
        final["result"] = "FAILED"
        final["verified"] = False
        final["internal_error"] = internal_error
        final["fail_reasons"] = ["INTERNAL_ERROR"] + list(final["fail_reasons"])
    atomic_json(args.final_json, final)

    if final["result"] == "PASSED":
        rc, label = 0, "ALL EXPECTED"
    elif final["result"] == "UNVERIFIED":
        rc, label = 2, "UNVERIFIED"      # 独立退出码：脚本不能把它当 0 吞掉
    else:
        rc, label = 1, "FAILED"
    print("RESULT: %s" % label)
    return rc


if __name__ == "__main__":
    sys.exit(main())