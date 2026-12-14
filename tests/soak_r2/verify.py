# -*- coding: utf-8 -*-
"""第二轮长跑的事后核对器。

只读 docs/soak-r2 下的证据，不碰被测进程、不改任何采样。
对账三方：soak_test 自己记的 sent / 落盘的 saved / stats.json 里的 total，
并统计采样缺口、重启段数、退出码，给出 PASS / CONDITIONAL / FAIL。

用法：
  python tests/soak_r2/verify.py --out docs/soak-r2 --planned-seconds 86400
"""
import argparse
import json
import os
import sys
from datetime import datetime


def load_json(path):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except Exception:
        return None


def read_csv(path):
    rows, gaps = [], []
    if not os.path.exists(path):
        return rows, gaps
    with open(path, "r", encoding="utf-8") as f:
        header = f.readline().strip().split(",")
        for line in f:
            parts = line.rstrip("\n").split(",")
            if not parts or parts[0] == "":
                continue
            if parts[0] == "GAP":
                try:
                    gaps.append({"from": parts[1], "to": parts[2], "seconds": float(parts[3])})
                except Exception:
                    pass
                continue
            if len(parts) < len(header):
                continue
            rows.append(dict(zip(header, parts)))
    return rows, gaps


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="docs/soak-r2")
    ap.add_argument("--planned-seconds", type=float, default=86400.0)
    ap.add_argument("--tolerance-s", type=float, default=60.0)
    args = ap.parse_args()

    out = os.path.abspath(args.out)
    final = load_json(os.path.join(out, "final.json"))
    progress = load_json(os.path.join(out, "progress.json"))
    exitj = load_json(os.path.join(out, "exit.json"))
    precheck = load_json(os.path.join(out, "precheck.json"))
    rows, gaps = read_csv(os.path.join(out, "run.csv"))

    report, verdict_notes = {}, []
    durations = []
    prev_elapsed = None
    for r in rows:
        try:
            el = float(r.get("mono_elapsed_s") or 0)
        except Exception:
            continue
        durations.append(el)

    actual = None
    if exitj and exitj.get("duration_s"):
        actual = float(exitj["duration_s"])
    elif durations:
        actual = max(durations)

    gap_total = round(sum(g["seconds"] for g in gaps), 1)
    run_ids = sorted({r.get("run_id") for r in rows if r.get("run_id")})

    sent = saved = total = None
    if final:
        sent, saved, total = final.get("sent"), final.get("saved"), final.get("total")
    elif progress:
        sent, saved = progress.get("sent"), progress.get("saved")
        total = None

    # 磁盘/预检状态
    disk_ok = None
    waived = False
    if precheck:
        for c in precheck.get("checks", []):
            if c.get("name") == "disk_free_gb":
                disk_ok = bool(c.get("pass"))
                waived = bool(c.get("waived"))

    ok_full = (actual is not None) and (actual >= args.planned_seconds - args.tolerance_s)
    ok_count = (sent is not None and saved is not None and total is not None
                and sent == saved == total)
    ok_gap = (gap_total <= max(1.0, args.planned_seconds * 0.01))
    ok_disk = (disk_ok is True) or waived

    report.update({
        "out_dir": out,
        "planned_seconds": args.planned_seconds,
        "actual_seconds": round(actual, 1) if actual else None,
        "reached_planned": bool(ok_full),
        "samples": len(rows),
        "gap_count": len(gaps),
        "gap_total_seconds": gap_total,
        "gap_ratio": round(gap_total / args.planned_seconds, 5) if args.planned_seconds else None,
        "run_segments": len(run_ids),
        "run_ids": run_ids,
        "exit_code_mapped": (exitj or {}).get("exit_code_mapped"),
        "sent": sent, "saved": saved, "total": total,
        "count_consistent": bool(ok_count),
        "disk_gate_pass": disk_ok, "disk_gate_waived": waived,
    })

    if not ok_full:
        verdict_notes.append("未跑满计划时长（%s / %s 秒）" % (report["actual_seconds"],
                                                              args.planned_seconds))
    if not ok_count:
        verdict_notes.append("三方计数不一致或缺失：sent=%s saved=%s total=%s" % (sent, saved, total))
    if not ok_gap:
        verdict_notes.append("采样缺口占比 %.2f%% 超过 1%%" % (report["gap_ratio"] * 100))
    if not ok_disk:
        verdict_notes.append("磁盘门槛未通过且未声明豁免")

    if not verdict_notes:
        verdict = "PASS"
    elif ok_count and ok_gap and ok_full:
        verdict = "CONDITIONAL"
    else:
        verdict = "FAIL"
    report["verdict"] = verdict
    report["notes"] = verdict_notes

    with open(os.path.join(out, "verify.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if verdict == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())