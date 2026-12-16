# -*- coding: utf-8 -*-
"""长跑（soak）验收指标计算。纯函数，不碰 Win32、不碰 UI；日志扫描只读。

为什么单独拆出来（R4 审计结论）：
  2026-12-14 的 24 小时长跑报 `ok_count = False`，旧代码判据是
      ok_count = (sent == saved == total)
  而 `total` 取的是 `store.day()["keys"]`，也就是**当天**那个桶。跨午夜之后
  当天桶里只剩零点以后的部分，必然小于累计发出数，于是无论数据有没有丢都会 FAIL。
  这不是数据问题，是口径问题。

现在把三层数分开，任何一层都不能互相顶替：
  累计（cumulative）：磁盘上所有日期桶 keys 之和，对应「这次跑了多少键」；
  每日（per-day）：某一天的桶，只用于日报表和分日核对，不能拿来判长跑完整性；
  容差（tolerance）：跨午夜时每跨一次最多 kps*flush 个键的**日归属**会落到次日，
                   只用在「每日分布」这一层的首末两天，绝不放宽「累计必须相等」。

判定顺序（互斥，先命中先返回），报告照抄 reason：
  LOST_IN_FLUSH        发出数 != 落盘累计数（钩子/落盘之间丢了）
  STORAGE_LAG          落盘累计数 > 磁盘合计（增量进了内存但没成功写盘）
  DUPLICATE_COUNT      磁盘合计 > 落盘累计数（重复计数）
  DAY_MISMATCH         日期桶集合不符，或运行区间里的某天有桶但为 0
  BUCKET_INCONSISTENT  某天桶的 keys 与它自己的 hourly 之和对不上（数据自相矛盾）
  DAY_DIST_MISMATCH    合计与桶集合都对，但某天计数超出容差（分布不对）
  OK                   全部通过
  OK_UNVERIFIED_DIST   累计对得上，但调用方没给每日期望，**每日分布无法验证**
                       （明确标记，绝不当作「分布也没问题」）
"""

import os
import re

REASONS = ("OK", "OK_UNVERIFIED_DIST", "LOST_IN_FLUSH", "STORAGE_LAG",
           "DUPLICATE_COUNT", "DAY_MISMATCH", "BUCKET_INCONSISTENT",
           "DAY_DIST_MISMATCH")


def day_keys(days):
    """把 {date: {"keys": n, ...}} 洗成 {date: n}，脏数据按 0 计。

    只认 keys 为非负整数；其他一律 0，避免把 "12" 这种字符串算成 12 又算成 0。
    """
    out = {}
    if not isinstance(days, dict):
        return out
    for k, v in days.items():
        if not isinstance(k, str) or len(k) != 10:
            continue
        n = 0
        if isinstance(v, dict):
            raw = v.get("keys", 0)
            if isinstance(raw, bool):
                n = 0
            elif isinstance(raw, int):
                n = raw if raw > 0 else 0
        out[k] = n
    return out


def cumulative_keys(days):
    """累计事件数 = 所有日期桶 keys 之和（这才是长跑该比的数）。"""
    return sum(day_keys(days).values())


def bucket_keys(days, date_key):
    """某一个自然日桶里的键数；不存在返回 0。"""
    return day_keys(days).get(date_key, 0)


def today_bucket(days):
    """最大日期那天的桶（等价于运行结束时 store.day() 指向的那天）。"""
    ks = day_keys(days)
    if not ks:
        return None, 0
    k = max(ks)
    return k, ks[k]


def bucket_inconsistency(days):
    """找出「桶内自相矛盾」的日期：keys 与 hourly 之和不等。

    这一层不需要外部期望值就能验证，所以即使调用方没给每日期望，也必须跑。
    没有 hourly 字段（或格式不对）的日子不算矛盾——那属于「无法验证」，不诬告。
    """
    bad = []
    if not isinstance(days, dict):
        return bad
    for k, v in days.items():
        if not isinstance(v, dict):
            continue
        h = v.get("hourly")
        if not isinstance(h, list) or len(h) != 24:
            continue
        try:
            s = sum(int(x) for x in h
                    if isinstance(x, int) and not isinstance(x, bool))
        except Exception:
            continue
        if s != int(v.get("keys", 0) or 0):
            bad.append(k)
    return sorted(bad)


def boundary_tolerance(kps, flush_sec):
    """跨午夜时允许的「日归属」误差上限（键数）。

    落盘是每 flush_sec 一次，PEND 里的键在 flush 那一刻才决定归到哪天，
    所以零点前后最多 kps*flush_sec 个键可能落到次日。它只用于「每日分布」这一层的
    首末两天，绝不用来放宽「累计必须相等」。
    """
    try:
        kps = float(kps)
        flush_sec = float(flush_sec)
    except Exception:
        return 0
    if kps <= 0 or flush_sec <= 0:
        return 0
    return int(kps * flush_sec) + 1


def check_distribution(per_day, expect_days, expect_per_day=None, edge_tol=0):
    """核对每日计数分布。

    规则：
      - 首末两天（多日运行时）允许 ±edge_tol：跨午夜的归属错位只会落在这两天；
      - 中间整天零容差：一整天都没跨午夜，没有任何理由偏；
      - 单日运行零容差；
      - 没给 expect_per_day 就**不判**，返回 verified=False 并写明原因，
        绝不默认通过。
    """
    res = {"verified": False, "mismatch": [], "note": ""}
    if not isinstance(per_day, dict):
        per_day = {}
    if not expect_days:
        res["note"] = "没有运行区间（expect_days 为空），每日分布无法验证"
        return res
    if not expect_per_day:
        res["note"] = ("未提供每日期望计数（expect_per_day），只能核到"
                       "「桶是否齐、合计是否对、桶内是否自洽」，每日分布本身无法验证")
        return res

    days = sorted(expect_days)
    multi = len(days) > 1
    edges = {days[0], days[-1]} if multi else set()
    for d in sorted(set(days) | set(per_day)):
        got = int(per_day.get(d, 0))
        want_raw = expect_per_day.get(d, None)
        want = 0 if want_raw is None else int(want_raw)
        if d not in expect_per_day:
            tol = 0                      # 运行区间之外的桶，一天都不该有
        elif multi and d in edges:
            tol = int(edge_tol)
        else:
            tol = 0
        if abs(got - want) > tol:
            res["mismatch"].append({"date": d, "got": got, "want": want, "tol": tol})
    res["verified"] = True
    res["note"] = (("已核对每日分布：首末两天容差 ≤ %d 个键，中间整天与单日零容差" % edge_tol)
                   if multi else "单日运行，零容差")
    return res


def account(sent, saved, days, kps=None, flush_sec=None, expect_days=None,
            expect_per_day=None):
    """对账。返回一个字典，报告直接照抄，不用再二次推断。

    参数：
      sent            测试发出（调用 on_key）的次数
      saved           落盘累计（各次 flush 返回的 delta 之和，进程内计数）
      days            stats.json 里的 {"days": {...}} 的 days 部分
      kps/flush       仅用于算跨午夜归属容差
      expect_days     期望出现的日期列表（运行区间内的自然日）
      expect_per_day  期望的每日计数 {date: keys}；不给则每日分布标记为无法验证
    """
    per_day = day_keys(days)
    disk_total = sum(per_day.values())
    today_key, today_n = today_bucket(days)
    tol = boundary_tolerance(kps, flush_sec) if (kps and flush_sec) else 0

    res = {
        "sent": int(sent),
        "saved": int(saved),
        "disk_total": int(disk_total),
        "today_key": today_key,
        "today_keys": int(today_n),
        "per_day": per_day,
        "diff_sent_saved": int(sent) - int(saved),
        "diff_saved_disk": int(saved) - int(disk_total),
        "tolerance": tol,
        "tolerance_scope": "只用于首末两天的每日分布，不参与累计相等判定",
        "reason": "OK",
        "status": "OK",
        "detail": "",
        "ok": True,
        "dist_verified": False,
        "dist": {"verified": False, "mismatch": [], "note": ""},
        "hourly_bad": [],
    }

    if int(sent) != int(saved):
        res["reason"] = res["status"] = "LOST_IN_FLUSH"
        res["detail"] = ("发出 %d 与落盘累计 %d 不等，差 %+d 个键：钩子回调到 flush 之间丢了"
                         % (sent, saved, int(saved) - int(sent)))
        res["ok"] = False
        return res

    if int(saved) > int(disk_total):
        res["reason"] = res["status"] = "STORAGE_LAG"
        res["detail"] = ("落盘累计 %d 比磁盘合计 %d 多 %d 个键：增量进了内存但没写成功"
                         "（检查 error.log 里的 save 失败）"
                         % (saved, disk_total, int(saved) - int(disk_total)))
        if expect_days:
            gone = sorted(set(expect_days) - set(per_day))
            if gone:
                res["detail"] += "；缺少整日桶 %s" % ", ".join(gone)
        res["ok"] = False
        return res

    if int(saved) < int(disk_total):
        res["reason"] = res["status"] = "DUPLICATE_COUNT"
        res["detail"] = ("磁盘合计 %d 比落盘累计 %d 多 %d 个键：存在重复计数"
                         % (disk_total, saved, int(disk_total) - int(saved)))
        res["ok"] = False
        return res

    # 桶内自洽：不需要外部期望值，任何情况下都要查
    bad = bucket_inconsistency(days)
    res["hourly_bad"] = bad
    if bad:
        res["reason"] = res["status"] = "BUCKET_INCONSISTENT"
        res["detail"] = ("这些日期的 keys 与自身 hourly 之和不符：%s"
                         "（数据自相矛盾，不能当作有效结果）" % ", ".join(bad))
        res["ok"] = False
        return res

    if expect_days:
        want = set(expect_days)
        got = set(per_day)
        extra = sorted(got - want)
        missing = sorted(want - got)
        if extra or missing:
            res["reason"] = res["status"] = "DAY_MISMATCH"
            res["detail"] = ("分日桶与运行区间不符：多出 %s，缺少 %s"
                             % (extra or "无", missing or "无"))
            res["ok"] = False
            return res
        zero_days = [d for d in sorted(want) if per_day.get(d, 0) <= 0]
        if zero_days and disk_total > 0:
            res["reason"] = res["status"] = "DAY_MISMATCH"
            res["detail"] = ("这些日期有桶但计数为 0（运行区间内不该出现空桶）：%s"
                             % ", ".join(zero_days))
            res["ok"] = False
            return res

    dist = check_distribution(per_day, expect_days or [], expect_per_day,
                              edge_tol=tol)
    res["dist"] = dist
    res["dist_verified"] = bool(dist["verified"])
    if dist["verified"] and dist["mismatch"]:
        res["reason"] = res["status"] = "DAY_DIST_MISMATCH"
        res["detail"] = "每日分布不符：" + "；".join(
            "%s 实际 %d / 期望 %d（容差 %d）"
            % (m["date"], m["got"], m["want"], m["tol"])
            for m in dist["mismatch"][:6])
        if len(dist["mismatch"]) > 6:
            res["detail"] += "；另有 %d 天" % (len(dist["mismatch"]) - 6)
        res["ok"] = False
        return res

    if not dist["verified"]:
        res["reason"] = res["status"] = "OK_UNVERIFIED_DIST"
        res["detail"] = ("发出 %d = 落盘累计 %d = 磁盘合计 %d；%s 那天桶 %d；"
                         "每日分布无法验证：%s"
                         % (sent, saved, disk_total, today_key, today_n, dist["note"]))
        return res

    res["detail"] = ("发出 %d = 落盘累计 %d = 磁盘合计 %d；其中 %s 那天桶 %d；"
                     "每日分布已核对（首末两天容差 ≤ %d 个键）"
                     % (sent, saved, disk_total, today_key, today_n, tol))
    return res


def memory_stats(samples, threshold_mb=1.5, hours=None):
    """内存漂移统计。

    samples: [(elapsed_s, private_mb), ...]；非法样本（None / <=0 / 非数）单独计数。

    判定（两条都算，任一超预算即失败，不放宽）：
      1) 首段均值与末段均值之差（各取 1/6 样本）—— 旧口径，保留可对比；
      2) 线性回归斜率换算成 24 小时增长量 —— 防止「缓慢但持续」被首末段抵消。
    预算：threshold_mb 表示「24 小时允许的净增长」，默认 1.5 MB。
    """
    clean = []
    bad = 0
    for item in samples or ():
        try:
            el = float(item[0])
            mb = float(item[1])
        except Exception:
            bad += 1
            continue
        if mb != mb or mb <= 0 or el != el:
            bad += 1
            continue
        clean.append((el, mb))

    res = {"n": len(clean), "bad": bad, "threshold_mb": threshold_mb,
           "head_mb": None, "tail_mb": None, "delta_mb": None,
           "slope_mb_per_h": None, "growth_24h_mb": None,
           "max_jump_mb": None, "ok": False, "detail": ""}

    if len(clean) < 4:
        res["detail"] = "有效内存样本只有 %d 个（异常 %d 个），不足以判定漂移" % (len(clean), bad)
        return res

    priv = [mb for _, mb in clean]
    els = [el for el, _ in clean]
    n = max(1, len(priv) // 6)
    head = sum(priv[:n]) / float(n)
    tail = sum(priv[-n:]) / float(n)
    delta = tail - head

    mx = sum(els) / float(len(els))
    my = sum(priv) / float(len(priv))
    den = sum((x - mx) ** 2 for x in els)
    slope = (sum((x - mx) * (y - my) for x, y in zip(els, priv)) / den) if den else 0.0

    jumps = [abs(priv[i + 1] - priv[i]) for i in range(len(priv) - 1)]
    max_jump = max(jumps) if jumps else 0.0

    # 斜率外推只在样本跨度足够长时才有意义：短跑（几分钟）里 0.1 MB 的正常抖动
    # 线性外推到 24 小时会变成几十 MB，纯属伪信号。跨度不足 1 小时只认首末差。
    span_s = (els[-1] - els[0]) if len(els) > 1 else 0.0
    slope_per_h = slope * 3600.0
    if span_s >= 3600.0:
        growth24 = max(delta, slope * 86400.0)
        slope_note = "回归 %.4f MB/h（折合 24h %+.2f MB）" % (slope_per_h, slope * 86400.0)
    else:
        slope_per_h = None       # 跨度太短，斜率外推没有意义，直接不报
        growth24 = max(delta, 0.0)
        slope_note = "回归 跨度仅 %.0f 分钟，不做 24h 外推" % (span_s / 60.0)

    ok = (abs(delta) < threshold_mb) and (growth24 < threshold_mb)

    res.update({"head_mb": round(head, 3), "tail_mb": round(tail, 3),
                "delta_mb": round(delta, 3),
                "slope_mb_per_h": (round(slope_per_h, 4)
                                   if slope_per_h is not None else None),
                "growth_24h_mb": round(growth24, 3),
                "max_jump_mb": round(max_jump, 3), "ok": ok})
    res["detail"] = ("首段 %.2f MB / 末段 %.2f MB / 差 %+.2f MB；%s；"
                     "预算 %.1f MB/24h；异常样本 %d 个"
                     % (head, tail, delta, slope_note, threshold_mb, bad))
    return res


# ---------------------------------------------------------------- 写盘失败统计

_FAIL_KEYS = ("stats.json", "os.replace", "PermissionError", "OSError")
_FAIL_RE = re.compile("(" + "|".join(_FAIL_KEYS) + ")")
_REC_HEAD = re.compile(r"^\[\d{4}-\d\d-\d\dT[\d:.]+")


def parse_log_records(text):
    """把 error.log 正文切成「记录」。

    log_error() 的格式是 `[ISO时间戳] 正文`，正文可能带多行 traceback，只有第一行有前缀。
    返回 (records, bad_lines)，records 每项 {"ts", "body"}。
    """
    records = []
    bad = 0
    cur = None
    for ln in (text or "").splitlines():
        if _REC_HEAD.match(ln):
            if cur:
                records.append(cur)
            ts = ln[1:ln.index("]")] if "]" in ln else ""
            cur = {"ts": ts, "body": ln}
        elif ln.strip():
            if cur:
                cur["body"] += "\n" + ln
            else:
                bad += 1        # 没有记录头的裸行：格式可疑
    if cur:
        records.append(cur)
    return records, bad


def is_write_failure(body):
    """判断一条记录是不是「写盘失败」。

    只认明确的落盘异常，避免把普通提示算成失败；另外 store.save() 有一条
    不抛异常就放弃落盘的分支（临时文件清不掉），也算。
    """
    if ("Traceback" in body or "Error" in body) and _FAIL_RE.search(body):
        return True
    return ("临时文件清理失败" in body and "不落盘" in body)


def save_failures(text):
    """从单份 error.log 正文里数写盘失败记录（兼容旧调用，不去重）。"""
    records, _bad = parse_log_records(text)
    return sum(1 for r in records if is_write_failure(r["body"]))


def scan_save_failures(paths):
    """扫描当前日志 + 轮转日志，统计写盘失败。

    TypeCount 的轮转规则（typecount.py:log_error）：error.log 超过 1 MB 时
    `os.replace(error.log, error.log.1)`，**只保留一份**旧档，不编号递增。

    返回：
      count     去重后的失败记录数
      dups      被去重掉的重复条数（同一时间戳+同一正文出现在多个文件里）
      files     每个文件的读取情况
      complete  是否「已经把可能含失败的日志都读全了」；False 时 count 不可当零看
      note      不完整时的原因
    """
    paths = [p for p in (paths or []) if p]
    # 同一个文件传两次会把同一条记录算两遍，先按出现顺序去掉重复路径
    paths = list(dict.fromkeys(paths))
    files = {}
    seen = {}
    dups = 0
    count = 0
    complete = True
    notes = []
    any_exists = False

    for p in paths:
        info = {"exists": False, "readable": False, "records": 0,
                "fail_records": 0, "bad_lines": 0}
        files[p] = info
        if not os.path.exists(p):
            continue
        any_exists = True
        info["exists"] = True
        try:
            with open(p, "r", encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            complete = False
            notes.append("%s 读不了" % os.path.basename(p))
            continue
        info["readable"] = True
        records, bad = parse_log_records(text)
        info["records"] = len(records)
        info["bad_lines"] = bad
        if bad:
            complete = False
            notes.append("%s 有 %d 行无法解析（格式异常）"
                         % (os.path.basename(p), bad))
        for r in records:
            if not is_write_failure(r["body"]):
                continue
            info["fail_records"] += 1
            key = (r["ts"], r["body"].strip()[:400])
            if key in seen:
                dups += 1
                continue
            seen[key] = p
            count += 1

    if not any_exists:
        complete = False
        notes.append("日志文件都不存在（本次没产生日志，也就无法确认「零失败」）")

    return {"count": count, "dups": dups, "files": files,
            "complete": complete,
            "note": "；".join(notes) if notes else "已读全当前日志与轮转日志"}


def expected_days(start_date, end_date):
    """运行区间覆盖的自然日列表（含首尾），用于 DAY_MISMATCH 判定。"""
    import datetime as dt
    try:
        a = dt.date.fromisoformat(start_date)
        b = dt.date.fromisoformat(end_date)
    except Exception:
        return []
    if b < a:
        a, b = b, a
    out = []
    d = a
    while d <= b:
        out.append(d.isoformat())
        d += dt.timedelta(days=1)
    return out