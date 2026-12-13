# -*- coding: utf-8 -*-
"""采样一个正在运行的 TypeCount 进程的内存（真实环境驻留数据）。

用法：
    python tools/mem_watch.py --pid 1234 --minutes 60 --csv docs/real-1h.csv
    python tools/mem_watch.py --name pythonw --minutes 60

不依附、不暂停、不影响被测进程，只读 GetProcessMemoryInfo 和 GetProcessTimes。
"""
import argparse
import ctypes
import csv
import ctypes.wintypes as wt
import os
import sys
import time


class PMC_EX(ctypes.Structure):
    _fields_ = [("cb", wt.DWORD), ("PageFaultCount", wt.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
                ("PrivateUsage", ctypes.c_size_t)]


psapi = ctypes.WinDLL("psapi")
k32 = ctypes.WinDLL("kernel32")
k32.OpenProcess.restype = ctypes.c_void_p
k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
k32.CloseHandle.argtypes = [ctypes.c_void_p]
psapi.GetProcessMemoryInfo.restype = wt.BOOL
psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(PMC_EX), wt.DWORD]

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def read_mem(pid):
    h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return None
    try:
        c = PMC_EX()
        c.cb = ctypes.sizeof(c)
        if not psapi.GetProcessMemoryInfo(ctypes.c_void_p(h), ctypes.byref(c), c.cb):
            return None
        return c.PrivateUsage / 1048576.0, c.WorkingSetSize / 1048576.0
    finally:
        k32.CloseHandle(ctypes.c_void_p(h))


def find_pid(name):
    import subprocess
    exe = name if name.lower().endswith(".exe") else name + ".exe"
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq " + exe, "/FO", "CSV", "/NH"],
                         capture_output=True, text=True, errors="ignore").stdout
    pids = []
    for line in out.splitlines():
        parts = [p.strip('"') for p in line.split('","')]
        if len(parts) >= 2 and parts[0].lower() == exe.lower():
            try:
                pids.append(int(parts[1]))
            except ValueError:
                pass
    return pids


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pid", type=int, default=0)
    ap.add_argument("--name", default="")
    ap.add_argument("--minutes", type=float, default=10)
    ap.add_argument("--sample", type=float, default=60)
    ap.add_argument("--csv", default="")
    args = ap.parse_args()

    pid = args.pid
    if not pid:
        cands = find_pid(args.name or "pythonw")
        if len(cands) != 1:
            print("找到 %d 个候选进程：%s，请用 --pid 指定" % (len(cands), cands))
            return 2
        pid = cands[0]

    print("采样 pid=%d，%.1f 分钟，每 %.0f 秒一次" % (pid, args.minutes, args.sample))
    rows = []
    t0 = time.monotonic()
    while time.monotonic() - t0 < args.minutes * 60:
        m = read_mem(pid)
        if not m:
            print("进程不在了，停止")
            break
        el = time.monotonic() - t0
        rows.append((round(el, 1), round(m[0], 2), round(m[1], 2)))
        print("%8.1f s  private %6.2f MB  ws %6.2f MB" % rows[-1])
        time.sleep(min(args.sample, max(1.0, args.minutes * 60 - (time.monotonic() - t0))))

    if rows:
        print("均值 private %.2f MB / ws %.2f MB ；首末差 %+.2f MB"
              % (sum(r[1] for r in rows) / len(rows), sum(r[2] for r in rows) / len(rows),
                 rows[-1][1] - rows[0][1]))
    if args.csv and rows:
        with open(args.csv, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["elapsed_s", "private_mb", "workingset_mb"])
            w.writerows(rows)
        print("CSV: " + args.csv)
    return 0


if __name__ == "__main__":
    sys.exit(main())