# -*- coding: utf-8 -*-
"""第二轮长跑的事后核对器（v3）。

只读 evidence 目录，不碰被测进程、不改任何采样。对账三方：
soak_test 自己记的 sent / 落盘的 saved / stats.json 里的 total，
并统计采样缺口、重启段数、退出码，给出 PASS / CONDITIONAL / FAIL。

v3 修订（第二次独立审查）：
 1 引入 campaign_id（测试批次）：只统计属于本次批次的分段，history 里其它批次只作参考；
 2 逐段校验退出码：本批次任意一段异常/缺失/不一致/来源 fallback 都不判 PASS；
 3 缺 campaign_id 直接 FAIL，不允许默默把全部历史累计进来。

v4 修订（第三次审查）：
 exit_code_consistent 必须是明确的布尔 true；缺失、null、false、"true" 之类一律判该段不合格。

用法：
  python tests/soak_r2/verify.py --out docs/soak-r2 --planned-seconds 86400 \
      --campaign-id r2-real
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
    ex = load_json(os.path.join(seg_dir, "exit.json"))
    runj = load_json(os.path.join(seg_dir, "run.json"))
    pre = load_json(os.path.join(seg_dir, "precheck.json"))
    campaign = ""
    for src in (ex, runj, pre):
        if src and src.get("campaign_id"):
            campaign = str(src["campaign_id"])
            break
    return {
        "dir": name,
        "exit": ex,
        "run": runj,
        "final": load_json(os.path.join(seg_dir, "final.json")),
        "progress": load_json(os.path.join(seg_dir, "progress.json")),
        "precheck": pre,
        "campaign_id": campaign,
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
    cur = read_segment(out, "current")
    segs.append(cur)
    return segs, cur


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="docs/soak-r2")
    ap.add_argument("--planned-seconds", type=float, default=86400.0)
    ap.add_argument("--tolerance-s", type=float, default=60.0)
    ap.add_argument("--expect-exit", type=int, default=0)
    ap.add_argument("--campaign-id", default="",
                    help="本次测试批次标识；不给则取当前段记录，仍取不到直接 FAIL")
    ap.add_argument("--allow-waived", action="store_true",
                    help="仅机制验证用：允许磁盘门槛豁免。正式 24h 不得使用。")
    args = ap.parse_args()

    out = os.path.abspath(args.out)
    segs, cur = collect_segments(out)

    target_campaign = (args.campaign_id or "").strip()
    campaign_source = "cli" if target_campaign else ""
    if not target_campaign:
        for src in (cur["exit"], cur["run"], cur["precheck"]):
            if src and src.get("campaign_id"):
                target_campaign = str(src["campaign_id"]).strip()
                campaign_source = "evidence"
                break

    in_campaign, ignored = [], []
    for s in segs:
        if target_campaign and s["campaign_id"] == target_campaign:
            in_campaign.append(s)
        else:
            ignored.append({
                "segment": s["dir"],
                "campaign_id": s["campaign_id"] or None,
                "run_id": (s["exit"] or {}).get("run_id") or (s["run"] or {}).get("run_id"),
                "duration_s": (s["exit"] or {}).get("duration_s"),
                "reason": "campaign-missing" if not s["campaign_id"] else "other-campaign",
            })

    seg_reports, segment_bad = [], []
    gap_total = 0.0
    samples = 0
    total_duration = 0.0
    missing_exit = []
    count_bad = []

    for s in in_campaign:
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
        # 一致性必须是明确的布尔 true：缺失 / null / false / "true" 等字符串一律不算通过
        consistent_ok = isinstance(consistent, bool) and consistent is True
        source = ex.get("exit_code_source") if ex else None
        seg_problems = []
        if ex is None:
            seg_problems.append("missing-exit.json")
        else:
            if mapped != args.expect_exit:
                seg_problems.append("mapped=%s(expected %s)" % (mapped, args.expect_exit))
            if not consistent_ok:
                seg_problems.append("exit-code-consistent-not-true(%s)" % json.dumps(consistent))
            if source == "fallback":
                seg_problems.append("exit-code-fallback")
            if source not in ("kernel", "observer", "fallback"):
                seg_problems.append("exit-code-source-unknown(%s)" % source)
        if seg_problems:
            segment_bad.append({"segment": s["dir"], "problems": seg_problems})

        seg_reports.append({
            "segment": s["dir"],
            "run_id": (ex or {}).get("run_id") or (s["run"] or {}).get("run_id"),
            "campaign_id": s["campaign_id"],
            "duration_s": dur,
            "exit_code_mapped": mapped,
            "exit_code_raw": (ex or {}).get("exit_code_raw"),
            "exit_code_source": source,
            "exit_code_consistent": consistent,
            "counts": counts,
            "counts_ok": ok_counts,
            "samples": len(rows),
            "gap_seconds": round(sum(g["seconds"] for g in gaps), 1),
            "problems": seg_problems,
        })

    # 磁盘门槛：以当前段 precheck 为准；waived 默认不算通过
    disk_ok = None
    waived = False
    dataroot_ok = None
    cur_pre = cur["precheck"]
    if cur_pre:
        for c in cur_pre.get("checks", []):
            if c.get("name") == "disk_free_gb":
                disk_ok = bool(c.get("pass"))
                waived = bool(c.get("waived"))
            if c.get("name") == "dataroot_policy":
                dataroot_ok = bool(c.get("pass"))
    ok_disk = (disk_ok is True) and not (waived and not args.allow_waived)

    ok_campaign = bool(target_campaign) and bool(in_campaign)
    ok_full = ok_campaign and (not missing_exit) and \
        total_duration >= args.planned_seconds - args.tolerance_s
    ok_gap = gap_total <= max(1.0, args.planned_seconds * 0.01)
    ok_count = (not count_bad) and ok_campaign
    ok_exit = (not segment_bad) and ok_campaign
    single_segment = (len(in_campaign) == 1)

    notes = []
    if not target_campaign:
        notes.append("缺少 campaign_id，无法确定本次测试批次；旧数据不得累计")
    elif not in_campaign:
        notes.append("没有任何分段属于 campaign=%s" % target_campaign)
    if ignored:
        notes.append("已排除 %d 段非本批次记录（仅作历史参考）：%s" % (
            len(ignored), ", ".join(x["segment"] for x in ignored)))
    if missing_exit:
        notes.append("本批次以下段没有 exit.json：%s" % ", ".join(missing_exit))
    if not ok_full:
        notes.append("本批次累计时长 %.1f 秒，未达计划 %.0f 秒" % (total_duration, args.planned_seconds))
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
    if segment_bad:
        notes.append("本批次有分段退出码不合格：%s" % json.dumps(segment_bad, ensure_ascii=False))
    if len(in_campaign) > 1:
        notes.append("本批次含 %d 段（发生过重启），不是单段完整 24h" % len(in_campaign))

    hard_fail = (not ok_campaign) or (not ok_full) or (not ok_count) or \
        (not ok_gap) or (not ok_disk) or (not ok_exit)
    if hard_fail:
        verdict = "FAIL"
    elif not single_segment:
        verdict = "CONDITIONAL"
    else:
        verdict = "PASS"

    report = {
        "out_dir": out,
        "campaign_id": target_campaign,
        "campaign_source": campaign_source,
        "planned_seconds": args.planned_seconds,
        "actual_seconds": round(total_duration, 1),
        "reached_planned": bool(ok_full),
        "samples": samples,
        "gap_count": sum(len(s["gaps"]) for s in in_campaign),
        "gap_total_seconds": round(gap_total, 1),
        "gap_ratio": round(gap_total / args.planned_seconds, 5) if args.planned_seconds else None,
        "segments": seg_reports,
        "run_segments": len(in_campaign),
        "segments_ignored": ignored,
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