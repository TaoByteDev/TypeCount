# -*- coding: utf-8 -*-
"""长跑（soak）验收指标计算。纯函数，不碰磁盘、不碰 Win32、不碰 UI。

为什么单独拆出来（R4 审计结论）：
  2026-12-14 的 24 小时长跑报 `ok_count = False`，旧代码判据是
      ok_count = (sent == saved == total)
  而 `total` 取的是 `store.day()["keys"]`，也就是**当天**那个桶。跨午夜之后
  当天桶里只剩零点以后的部分，必然小于累计发出数，于是无论数据有没有丢都会 FAIL。
  这不是数据问题，是口径问题。

现在把「累计事件数」和「自然日统计数」分开：
  - 累计（cumulative）：磁盘上所有日期桶 keys 之和，对应「这次跑了多少键」；
  - 当天（today/bucket）：某一天的桶，只用于日报表，绝不能拿来判长跑完整性；
  - 分日明细（per-day）：用于解释跨日、跨月、跨年时数字怎么分。

同时把 FAILED 的原因拆成互斥的几类，报告里必须点名是哪一类，不再只印一个 False：
  LOST_IN_FLUSH    发出数 != 落盘累计数（钩子/落盘之间丢了）
  STORAGE_LAG      落盘累计数 > 磁盘合计（增量进了内存但没成功写盘）
  DUPLICATE_COUNT  磁盘合计 > 落盘累计数（重复计数）
  DAY_MISMATCH     合计对得上但分日分布不符合运行区间（日期切换归属异常）
  OK               三者一致
"""

# 单次 flush 窗口内可能被划到次日的小量键：跨午夜时最多 kps*flush 个键
# 的「日归属」会落到次日（键总数不丢，只是归属日变了），报告要用它解释差异。

REASONS = ("OK", "LOST_IN_FLUSH", "STORAGE_LAG", "DUPLICATE_COUNT", "DAY_MISMATCH")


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


def boundary_tolerance(kps, flush_sec):
    """跨午夜时允许的「日归属」误差上限（键数）。

    落盘是每 flush_sec 一次，PEND 里的键在 flush 那一刻才决定归到哪天，
    所以零点前后最多 kps*flush_sec 个键可能落到次日。这里只用于解释分日差异，
    绝不用来放宽「总数必须相等」这一条。
    """
    try:
        kps = float(kps)
        flush_sec = float(flush_sec)
    except Exception:
        return 0
    if kps <= 0 or flush_sec <= 0:
        return 0
    return int(kps * flush_sec) + 1


def account(sent, saved, days, kps=None, flush_sec=None, expect_days=None):
    """对账。返回一个字典，报告直接照抄，不用再二次推断。

    参数：
      sent        测试发出（调用 on_key）的次数
      saved       落盘累计（各次 flush 返回的 delta 之和，进程内计数）
      days        stats.json 里的 {"days": {...}} 的 days 部分
      kps/flush   仅用于算跨午夜归属容差
      expect_days 期望出现的日期列表（运行区间内的自然日）；给了才做 DAY_MISMATCH 判定
    """
    per_day = day_keys(days)
    disk_total = sum(per_day.values())
    today_key, today_n = today_bucket(days)

    res = {
        "sent": int(sent),
        "saved": int(saved),
        "disk_total": int(disk_total),
        "today_key": today_key,
        "today_keys": int(today_n),
        "per_day": per_day,
        "diff_sent_saved": int(sent) - int(saved),
        "diff_saved_disk": int(saved) - int(disk_total),
        "tolerance": boundary_tolerance(kps, flush_sec) if (kps and flush_sec) else 0,
        "reason": "OK",
        "detail": "",
        "ok": True,
    }

    if int(sent) != int(saved):
        res["reason"] = "LOST_IN_FLUSH"
        res["detail"] = ("发出 %d 与落盘累计 %d 不等，差 %+d 个键：钩子回调到 flush 之间丢了"
                         % (sent, saved, int(saved) - int(sent)))
        res["ok"] = False
        return res

    if int(saved) > int(disk_total):
        res["reason"] = "STORAGE_LAG"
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
        res["reason"] = "DUPLICATE_COUNT"
        res["detail"] = ("磁盘合计 %d 比落盘累计 %d 多 %d 个键：存在重复计数"
                         % (disk_total, saved, int(disk_total) - int(saved)))
        res["ok"] = False
        return res

    if expect_days:
        want = set(expect_days)
        got = set(per_day)
        extra = sorted(got - want)
        missing = sorted(want - got)
        if extra or missing:
            res["reason"] = "DAY_MISMATCH"
            res["detail"] = "分日桶与运行区间不符：多出 %s，缺少 %s" % (extra or "无", missing or "无")
            res["ok"] = False
            return res
        zero_days = [d for d in sorted(want) if per_day.get(d, 0) <= 0]
        if len(zero_days) == len(want) and disk_total > 0:
            res["reason"] = "DAY_MISMATCH"
            res["detail"] = "所有日期桶都是 0，但磁盘合计是 %d" % disk_total
            res["ok"] = False
            return res

    res["detail"] = ("发出 %d = 落盘累计 %d = 磁盘合计 %d；其中 %s 那天桶 %d，"
                     "跨日归属容差 ≤ %d 个键"
                     % (sent, saved, disk_total, today_key, today_n, res["tolerance"]))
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
        growth24 = max(delta, 0.0)
        slope_per_h = None       # 跨度太短，斜率外推没有意义，直接不报
        slope_note = "回归 跨度仅 %.0f 分钟，不做 24h 外推" % (span_s / 60.0)

    ok = (abs(delta) < threshold_mb) and (growth24 < threshold_mb)

    res.update({"head_mb": round(head, 3), "tail_mb": round(tail, 3),
                "delta_mb": round(delta, 3),
                "slope_mb_per_h": (round(slope_per_h, 4) if slope_per_h is not None else None),
                "growth_24h_mb": round(growth24, 3),
                "max_jump_mb": round(max_jump, 3), "ok": ok})
    res["detail"] = ("首段 %.2f MB / 末段 %.2f MB / 差 %+.2f MB；%s；"
                     "预算 %.1f MB/24h；异常样本 %d 个"
                     % (head, tail, delta, slope_note, threshold_mb, bad))
    return res


def save_failures(error_log_text):
    """从 error.log 里数出「写盘失败」的证据行，单独成一类，不混进丢键。

    只认明确的落盘异常关键字，避免把普通提示也算成失败。
    """
    if not error_log_text:
        return 0
    n = 0
    for ln in error_log_text.splitlines():
        hard = ("Traceback" in ln or "Error" in ln) and (
            "stats.json" in ln or "os.replace" in ln or "PermissionError" in ln
            or "OSError" in ln)
        # store.save() 还有一条不抛异常就放弃落盘的分支（临时文件清不掉）
        soft = "临时文件清理失败" in ln and "不落盘" in ln
        if hard or soft:
            n += 1
    return n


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