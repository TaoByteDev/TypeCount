# -*- coding: utf-8 -*-
"""第二轮 24h 长跑的独立观察者。

设计要点：
 - 不依附任何控制台：由 launcher 以独立进程启动，自己读写文件；
 - 用 OpenProcess + WaitForSingleObject + GetExitCodeProcess 拿被测进程的**真实退出码**
   （第一轮就是因为没人收尸，连进程怎么死的都查不出来）；
 - 每行采样写完 flush + os.fsync，掉电/被杀也留得下已经写的内容；
 - 采样缺口按 wall clock 检测，插一条 GAP 行，不补数、不插值。

用法（一般由 launcher 调用）：
  python tests/soak_r2/observer.py --target-pid 1234 --run-id r2-xxx \
      --csv docs/soak-r2/run.csv --events docs/soak-r2/events.jsonl \
      --heartbeat docs/soak-r2/observer.heartbeat --interval 300 \
      --stats "%TEMP%\tc_r2\run-xxx\stats.json"
"""
import argparse
import ctypes
import ctypes.wintypes as wt
import json
import os
import sys
import time

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
psapi = ctypes.WinDLL("psapi")

PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_VM_READ = 0x0010
SYNCHRONIZE = 0x00100000
STILL_ACTIVE = 259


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


psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p,
                                       ctypes.POINTER(PROCESS_MEMORY_COUNTERS_EX),
                                       wt.DWORD]
psapi.GetProcessMemoryInfo.restype = wt.BOOL


def fsync_append(path, line):
    with open(path, "a", encoding="utf-8", newline="") as f:
        f.write(line)
        f.flush()
        os.fsync(f.fileno())


def atomic_write(path, text):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def open_target(pid):
    return k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ | SYNCHRONIZE,
                           False, int(pid))


def mem_of(handle):
    c = PROCESS_MEMORY_COUNTERS_EX()
    c.cb = ctypes.sizeof(c)
    if not psapi.GetProcessMemoryInfo(ctypes.c_void_p(handle), ctypes.byref(c), c.cb):
        return 0.0, 0.0
    return c.PrivateUsage / 1048576.0, c.WorkingSetSize / 1048576.0


def cpu_of(handle):
    ct, et, kt, ut = (wt.FILETIME() for _ in range(4))
    if not k32.GetProcessTimes(ctypes.c_void_p(handle), ctypes.byref(ct), ctypes.byref(et),
                               ctypes.byref(kt), ctypes.byref(ut)):
        return None
    return ((kt.dwHighDateTime << 32 | kt.dwLowDateTime) +
            (ut.dwHighDateTime << 32 | ut.dwLowDateTime)) / 1e7


def stats_fields(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)
        days = d.get("days") or {}
        keys = sum(int(v.get("keys", 0)) for v in days.values())
        size_kb = os.path.getsize(path) / 1024.0
        return keys, size_kb
    except Exception:
        try:
            return None, os.path.getsize(path) / 1024.0
        except Exception:
            return None, 0.0


HEADER = ("run_id,wall_ts,mono_elapsed_s,private_mb,workingset_mb,cpu_pct,"
          "saved_keys,json_kb,alive\n")


def last_sample_wall(csv_path):
    """返回 CSV 里最后一条 SAMPLE 行的 wall_ts（epoch 秒）；没有则 None。"""
    try:
        last = None
        with open(csv_path, "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("run_id") or line.startswith("GAP"):
                    continue
                parts = line.rstrip("\n").split(",")
                if len(parts) < 3:
                    continue
                try:
                    last = time.mktime(time.strptime(parts[1], "%Y-%m-%dT%H:%M:%S"))
                except Exception:
                    continue
        return last
    except FileNotFoundError:
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--target-pid", type=int, required=True)
    ap.add_argument("--run-id", default="")
    ap.add_argument("--csv", required=True)
    ap.add_argument("--events", required=True)
    ap.add_argument("--heartbeat", required=True)
    ap.add_argument("--interval", type=float, default=300.0)
    ap.add_argument("--stats", default="")
    ap.add_argument("--max-hours", type=float, default=26.0)
    # 观察者重启后 elapsed 不能归零：给一个绝对起点（epoch 秒），有它就按绝对时间算
    ap.add_argument("--start-epoch", type=float, default=0.0)
    args = ap.parse_args()

    for p in (args.csv, args.events, args.heartbeat):
        os.makedirs(os.path.dirname(os.path.abspath(p)), exist_ok=True)
    if not os.path.exists(args.csv):
        fsync_append(args.csv, HEADER)

    # 启动时先补一条 GAP：上一段观察者如果中途死了，这里把缺口记下来，不补数
    prev_wall = last_sample_wall(args.csv)
    if prev_wall is not None:
        hole = time.time() - prev_wall
        if hole > args.interval * 2 + 60:
            fsync_append(args.csv, "GAP,%s,%s,%.1f\n" % (
                time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(prev_wall)),
                now_iso(), hole))
            fsync_append(args.events, json.dumps({
                "ts": now_iso(), "event": "GAP_ON_START", "seconds": round(hole, 1),
                "run_id": args.run_id}) + "\n")

    handle = open_target(args.target_pid)
    if not handle:
        fsync_append(args.events, json.dumps({
            "ts": now_iso(), "event": "TARGET_UNOPENABLE", "pid": args.target_pid,
            "err": ctypes.get_last_error()}) + "\n")
        return 2

    fsync_append(args.events, json.dumps({
        "ts": now_iso(), "event": "OBSERVER_START", "pid": args.target_pid,
        "run_id": args.run_id, "interval": args.interval}) + "\n")

    t0 = time.monotonic()
    prev_cpu = None
    prev_mono = None
    deadline = t0 + args.max_hours * 3600.0

    while True:
        rc = k32.WaitForSingleObject(handle, 0)
        alive = (rc != 0)  # WAIT_OBJECT_0 == 0 表示已退出
        if not alive:
            code = wt.DWORD(0)
            k32.GetExitCodeProcess(handle, ctypes.byref(code))
            exit_code = int(code.value)
            fsync_append(args.events, json.dumps({
                "ts": now_iso(), "event": "EXIT", "pid": args.target_pid,
                "exit_code": exit_code, "exit_code_hex": "0x%08X" % (exit_code & 0xFFFFFFFF),
                "run_id": args.run_id}) + "\n")
            fsync_append(args.csv, "%s,%s,%.1f,,,0,, ,0\n" % (args.run_id, now_iso(),
                                                            time.monotonic() - t0))
            break

        mono = time.monotonic()
        priv, ws = mem_of(handle)
        cpu = cpu_of(handle)
        cpu_pct = ""
        if cpu is not None and prev_cpu is not None and prev_mono is not None:
            dt = mono - prev_mono
            if dt > 0:
                cpu_pct = round((cpu - prev_cpu) / dt * 100.0, 2)
        prev_cpu, prev_mono = cpu, mono

        saved, json_kb = (stats_fields(args.stats) if args.stats else (None, 0.0))
        fsync_append(args.csv, "%s,%s,%.1f,%.2f,%.2f,%s,%s,%.1f,1\n" % (
            args.run_id, now_iso(), (time.time() - args.start_epoch) if args.start_epoch else (mono - t0), priv, ws, cpu_pct,
            "" if saved is None else saved, json_kb))

        atomic_write(args.heartbeat, json.dumps({
            "ts": now_iso(), "epoch": int(time.time()), "pid": os.getpid(),
            "target_pid": args.target_pid, "alive": True,
            "run_id": args.run_id, "elapsed_s": round(mono - t0, 1)}))

        if mono > deadline:
            fsync_append(args.events, json.dumps({
                "ts": now_iso(), "event": "OBSERVER_MAX_HOURS", "run_id": args.run_id}) + "\n")
            break

        # 分片睡，便于在被杀前尽量留下最后一条
        left = args.interval
        while left > 0:
            step = min(15.0, left)
            time.sleep(step)
            left -= step
            if k32.WaitForSingleObject(handle, 0) == 0:
                break

    k32.CloseHandle(handle)
    fsync_append(args.events, json.dumps({
        "ts": now_iso(), "event": "OBSERVER_STOP", "run_id": args.run_id}) + "\n")
    atomic_write(args.heartbeat, json.dumps({
        "ts": now_iso(), "epoch": int(time.time()), "pid": os.getpid(),
        "target_pid": args.target_pid, "alive": False, "run_id": args.run_id}))
    return 0


if __name__ == "__main__":
    sys.exit(main())