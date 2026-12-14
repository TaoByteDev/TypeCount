# -*- coding: utf-8 -*-
"""第二轮长跑的事后核对器（v2）。

只读 evidence 目录，不碰被测进程、不改任何采样。对账三方：
soak_test 自己记的 sent / 落盘的 saved / stats.json 里的 total，
并统计采样缺口、重启段数、退出码，给出 PASS / CONDITIONAL / FAIL。

v2 修订（独立审查要求）：
 1 磁盘门槛 waived 不再当通过：正式 24h 只要 waived 就判 FAIL；
 2 强制校验 exit_code_mapped，等于 --expect-exit（默认 0）才算通过；
 3 退出码必须有可信来源（kernel/observer），fallback 一律 FAIL；
 4 支持 history/<run_id>/ 多段归档，按段累计时长、计数、缺口。

用法：
  python tests/soak_r2/verify.py --out docs/soak-r2 --planned-seconds 86400
  python tests/soak_r2/verify.py --out <dir> --allow-waived   # 仅机制验证
"""
import argparse
import json
import os
import sys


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


def read_segment(seg_dir, name):
    rows, gaps = read_csv(os.path.join(seg_dir, "run.csv"))
    return {
        "dir": name,
        "exit": load_json(os.path.join(seg_dir, "exit.json")),
        "final": load_json(os.path.join(seg_dir, "final.json")),
        "progress": load_json(os.path.join(seg_dir, "progress.json")),
        "precheck": load_json(os.path.join(seg_dir, "precheck.json")),
        "rows": rows,
        "gaps": gaps,
    }


def collect_segments(out):
    segs = []
    hist = os.path.join(out, "history")
    if os.path.isdir(hist):
        for d in sorted(os.listdir(hist)):
            p = os.path.join(hist, d)
            if os.path.isdir(p):
                segs.append(read_segment(p, d))
    segs.append(read_segment(out, "current"))
    return segs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="docs/soak-r2")
    ap.add_argument("--planned-seconds", type=float, default=86400.0)
    ap.add_argument("--tolerance-s", type=float, default=60.0)
    ap.add_argument("--expect-exit", type=int, default=0)
    ap.add_argument("--allow-waived", action="store_true",
                    help="仅机制验证用：允许磁盘门槛豁免。正式 24h 不得使用。")
    args = ap.parse_args()

    out = os.path.abspath(args.out)
    segs = collect_segments(out)

    seg_reports = []
    gap_total = 0.0
    samples = 0
    total_duration = 0.0
    missing_exit = []
    count_bad = []
    exit_bad = []

    for s in segs:
        rows, gaps = s["rows"], s["gaps"]
        samples += len(rows)
        gap_total += sum(g["seconds"] for g in gaps)

        ex = s["exit"]
        dur = None
        if ex and ex.get("duration_s") is not None:
            dur = float(ex["duration_s"])
            total_duration += dur
        else:
            missing_exit.append(s["dir"])

        counts = None
        if s["final"]:
            counts = {k: s["final"].get(k) for k in ("sent", "saved", "total")}
        elif s["progress"]:
            counts = {k: s["progress"].get(k) for k in ("sent", "saved")}
            counts["total"] = None

        ok_counts = bool(counts) and all(counts.get(k) is not None for k in ("sent", "saved", "total")) \
            and counts["sent"] == counts["saved"] == counts["total"]
        if not ok_counts:
            count_bad.append({"segment": s["dir"], "counts": counts})

        mapped = ex.get("exit_code_mapped") if ex else None
        consistent = ex.get("exit_code_consistent") if ex else None
        source = ex.get("exit_code_source") if ex else None

        seg_reports.append({
            "segment": s["dir"],
            "run_id": (ex or {}).get("run_id") or (s["progress"] or {}).get("run_id"),
            "duration_s": dur,
            "exit_code_mapped": mapped,
            "exit_code_raw": (ex or {}).get("exit_code_raw"),
            "exit_code_source": source,
            "exit_code_consistent": consistent,
            "counts": counts,
            "counts_ok": ok_counts,
            "samples": len(rows),
            "gap_seconds": round(sum(g["seconds"] for g in gaps), 1),
        })

    # 最后一段 = 有 exit 的最后一段，没有就用 current
    final_seg = None
    for s in reversed(seg_reports):
        if s["exit_code_mapped"] is not None or s["counts"] is not None:
            final_seg = s
            break
    if final_seg is None:
        final_seg = seg_reports[-1]

    final_mapped = final_seg.get("exit_code_mapped")
    final_ok = (final_mapped == args.expect_exit)
    if not final_ok:
        exit_bad.append({"segment": final_seg["segment"], "exit_code_mapped": final_mapped,
                         "expected": args.expect_exit})
    if final_seg.get("exit_code_consistent") is False:
        exit_bad.append({"segment": final_seg["segment"], "problem": "exit-code-inconsistent"})
    if final_seg.get("exit_code_source") == "fallback":
        exit_bad.append({"segment": final_seg["segment"], "problem": "exit-code-fallback"})

    # 磁盘门槛：以 current 的 precheck 为准；waived 默认不算通过
    disk_ok = None
    waived = False
    dataroot_ok = None
    cur_pre = segs[-1]["precheck"] if segs else None
    if cur_pre:
        for c in cur_pre.get("checks", []):
            if c.get("name") == "disk_free_gb":
                disk_ok = bool(c.get("pass"))
                waived = bool(c.get("waived"))
            if c.get("name") == "dataroot_policy":
                dataroot_ok = bool(c.get("pass"))
    disk_gate = (disk_ok is True) and not (waived and not args.allow_waived)

    ok_full = (not missing_exit) and total_duration >= args.planned_seconds - args.tolerance_s
    ok_gap = gap_total <= max(1.0, args.planned_seconds * 0.01)
    ok_count = (not count_bad)
    ok_disk = disk_gate
    ok_exit = (not exit_bad) and (len(seg_reports) > 0)
    single_segment = (len(seg_reports) == 1)

    notes = []
    if missing_exit:
        notes.append("以下段没有 exit.json（时长无法核对）：%s" % ", ".join(missing_exit))
    if not ok_full:
        notes.append("累计时长 %.1f 秒，未达计划 %.0f 秒" % (total_duration, args.planned_seconds))
    if not ok_count:
        notes.append("三方计数不一致或缺失：%s" % json.dumps(count_bad, ensure_ascii=False))
    if not ok_gap:
        notes.append("采样缺口 %.1f 秒，超过计划时长的 1%%" % gap_total)
    if disk_ok is False:
        notes.append("磁盘门槛未通过")
    if waived and disk_ok is False:
        notes.append("磁盘门槛靠 waived 豁免，正式 24h 不得据此判 PASS")
    if waived and args.allow_waived:
        notes.append("磁盘门槛被 waived，仅因 --allow-waived 放行（非正式结论）")
    if dataroot_ok is False:
        notes.append("数据目录策略检查未通过（dataroot_policy）")
    if exit_bad:
        notes.append("退出码不符合预期：%s" % json.dumps(exit_bad, ensure_ascii=False))
    if not single_segment:
        notes.append("本次结果包含 %d 段（发生过重启），不是单段完整 24h" % len(seg_reports))

    hard_fail = (not ok_full) or (not ok_count) or (not ok_gap) or (not ok_disk) or (not ok_exit)
    if hard_fail:
        verdict = "FAIL"
    elif not single_segment:
        verdict = "CONDITIONAL"
    else:
        verdict = "PASS"

    report = {
        "out_dir": out,
        "planned_seconds": args.planned_seconds,
        "actual_seconds": round(total_duration, 1),
        "reached_planned": bool(ok_full),
        "samples": samples,
        "gap_count": sum(len(s["gaps"]) for s in segs),
        "gap_total_seconds": round(gap_total, 1),
        "gap_ratio": round(gap_total / args.planned_seconds, 5) if args.planned_seconds else None,
        "segments": seg_reports,
        "run_segments": len(seg_reports),
        "final_exit_code_mapped": final_mapped,
        "expected_exit": args.expect_exit,
        "exit_gate_pass": bool(ok_exit),
        "disk_gate_pass": disk_ok,
        "disk_gate_waived": waived,
        "dataroot_policy_pass": dataroot_ok,
        "count_consistent": bool(ok_count),
        "verdict": verdict,
        "notes": notes,
    }
    with open(os.path.join(out, "verify.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if verdict == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())