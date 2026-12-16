# -*- coding: utf-8 -*-
"""长跑收尾编排：等线程真退出 → 才允许最终 flush → 才允许出正常报告。

R4 的老写法：
    stop.set(); th_p.join(timeout=5); th_f.join(timeout=8); flush_once(...)
`join` 超时后线程可能还活着，却照样 flush、照样判通过，于是可能出现：
 - flush 与还活着的 flusher 线程并发跑 → 同一批 PEND 被算两次（重复计数）；
 - producer 还活着 → flush 之后又有键进 PEND，最后一批数据永远没落盘；
 - 报告写「PASSED」，其实进程里还有线程在改数据。

这里把「等」和「判」拆成纯逻辑，能离线测：
  drain()    等每一路线程，并**确认** is_alive() 为 False
  verdict()  把收尾状态和账目合成一个结论（任一异常都不许 PASSED）
"""
import time


def drain(threads, default_timeout=5.0):
    """等线程退出，并确认真的退了。

    threads: [(name, thread) 或 (name, thread, timeout_s), ...]
    返回 {"ok", "alive", "waited", "detail"}
      ok     False 表示至少一路线程超时后仍存活
      alive  仍存活的线程名列表
      waited {name: 实际等待秒数}
    """
    alive = []
    waited = {}
    for item in threads or ():
        name, th = item[0], item[1]
        to = item[2] if len(item) > 2 and item[2] is not None else default_timeout
        t0 = time.monotonic()
        th.join(timeout=to)
        waited[name] = round(time.monotonic() - t0, 3)
        if th.is_alive():
            alive.append(name)
    if alive:
        detail = "这些线程超过等待时间仍然存活：%s（不做最终 flush，不出成功报告）" \
                 % ", ".join(alive)
    else:
        detail = "线程均已确认退出：%s" % ", ".join(
            "%s %.3fs" % (k, v) for k, v in waited.items())
    return {"ok": not alive, "alive": alive, "waited": waited, "detail": detail}


def verdict(drain_res, acct=None, mem=None, flush_error="", save_scan=None):
    """汇总收尾结论。任何一项异常都不许判通过，任何一项核不了也不许判通过。

    返回 {"ok", "result", "reasons", "unverified"}
      result = "PASSED"    全部核验通过（三层计数 + 内存 + 线程 + 日志扫描完整且零失败）
      result = "UNVERIFIED" 核心账目通过，但有东西核不了（每日分布 / 日志扫描）
                            —— 明确不是通过，用不同名字，别和 PASSED 混
      result = "FAILED"    明确失败，看 reasons 首位
      ok 只等于 (result == "PASSED")，它不再兼任「差不多通过」。
    """
    reasons = []
    unverified = []

    if not drain_res or not drain_res.get("ok"):
        reasons.append("THREAD_STUCK")
    if flush_error:
        reasons.append("FINAL_FLUSH_FAILED")

    if acct is None:
        reasons.append("NO_ACCOUNT")        # 没账目就不许判过
    elif not acct.get("core_ok"):
        reasons.append(acct.get("reason") or "COUNT_FAILED")
    elif acct.get("status") != "OK":
        # 核心对得上，但例如没给每日期望 → 每日分布无法验证
        unverified.append("DIST_UNVERIFIED")

    if mem is None:
        reasons.append("NO_MEMORY_STATS")
    elif not mem.get("ok"):
        reasons.append("MEMORY_DRIFT")

    # 日志扫描：不完整 ≠ 零失败；确认有失败 ≠ 没事
    if not save_scan:
        unverified.append("LOG_SCAN_MISSING")
    elif not save_scan.get("complete"):
        unverified.append("LOG_SCAN_INCOMPLETE")
    elif int(save_scan.get("count") or 0) > 0:
        reasons.append("WRITE_FAILURES")

    if reasons:
        result = "FAILED"
    elif unverified:
        result = "UNVERIFIED"
    else:
        result = "PASSED"
    return {"ok": result == "PASSED", "result": result,
            "reasons": reasons, "unverified": unverified}


def build_final(base, drain_res, acct, mem, flush_n=0, flush_error="",
                save_scan=None):
    """组装 final JSON。

    result 只由 verdict() 给，不在这里自己拼；顺手把「哪一项没核」写成字段，
    免得读报告的人只看 result 就以为是全绿。
    """
    v = verdict(drain_res, acct, mem, flush_error, save_scan)
    scan_complete = bool(save_scan.get("complete")) if save_scan else False
    out = dict(base or {})
    out.update({
        "sent": acct.get("sent") if acct else None,
        "saved": acct.get("saved") if acct else None,
        "total": acct.get("disk_total") if acct else None,
        "total_kind": "cumulative_all_days",
        "today_key": acct.get("today_key") if acct else None,
        "today_keys": acct.get("today_keys") if acct else None,
        "per_day": acct.get("per_day") if acct else None,
        "tolerance": acct.get("tolerance") if acct else None,
        "reason": (acct.get("reason") if acct else None),
        "status": (acct.get("status") if acct else None),
        "detail": (acct.get("detail") if acct else ""),
        "ok_count": bool(acct.get("core_ok")) if acct else False,
        "ok": bool(acct.get("ok")) if acct else False,
        "dist_verified": bool(acct.get("dist_verified")) if acct else False,
        "dist": (acct.get("dist") if acct else None),
        "anomalies": (acct.get("anomalies") if acct else None),
        "ok_mem": bool(mem.get("ok")) if mem else False,
        "mem": mem,
        "threads": drain_res,
        "final_flush_keys": flush_n,
        "final_flush_error": flush_error,
        "save_scan": save_scan,
        "log_scan_complete": scan_complete,
        "log_scan_count": (int(save_scan.get("count") or 0) if save_scan else None),
        "log_scan_verified": scan_complete and bool(save_scan),
        "fail_reasons": v["reasons"],
        "unverified_items": v["unverified"],
        "verified": v["result"] == "PASSED",
        "result": v["result"],
    })
    return out