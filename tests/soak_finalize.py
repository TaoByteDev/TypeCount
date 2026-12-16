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


def verdict(drain_res, acct=None, mem=None, flush_error=""):
    """汇总收尾结论。任何一项异常都不许判通过。

    返回 {"ok": bool, "reasons": [..]}，reasons 首个就是主因。
    """
    reasons = []
    if not drain_res or not drain_res.get("ok"):
        reasons.append("THREAD_STUCK")
    if flush_error:
        reasons.append("FINAL_FLUSH_FAILED")
    if acct is None:
        reasons.append("NO_ACCOUNT")     # 没账目就不许判过
    elif not acct.get("ok"):
        reasons.append(acct.get("reason") or "COUNT_FAILED")
    if mem is None:
        reasons.append("NO_MEMORY_STATS")
    elif not mem.get("ok"):
        reasons.append("MEMORY_DRIFT")
    return {"ok": not reasons, "reasons": reasons}


def build_final(base, drain_res, acct, mem, flush_n=0, flush_error="",
                save_scan=None):
    """组装 final JSON。result 只在总数都对、线程都退、内存过关时才是 PASSED。"""
    v = verdict(drain_res, acct, mem, flush_error)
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
        "detail": (acct.get("detail") if acct else ""),
        "ok_count": bool(acct.get("ok")) if acct else False,
        "dist_verified": bool(acct.get("dist_verified")) if acct else False,
        "dist": (acct.get("dist") if acct else None),
        "ok_mem": bool(mem.get("ok")) if mem else False,
        "mem": mem,
        "threads": drain_res,
        "final_flush_keys": flush_n,
        "final_flush_error": flush_error,
        "save_scan": save_scan,
        "fail_reasons": v["reasons"],
        "result": "PASSED" if v["ok"] else "FAILED",
    })
    return out