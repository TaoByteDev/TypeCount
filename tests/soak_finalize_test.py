# -*- coding: utf-8 -*-
"""长跑收尾编排（tests/soak_finalize.py）的测试。

两部分：
  F1~F4  真的起线程、真的跑 drain()、真的事件触发（运行类）
  F5     对 tests/soak_test.py 的收尾顺序做源码文本断言（静态类，不代表运行验证）

不装钩子、不开 UI、不产生真实输入；线程都是本地短命线程，跑完 join 干净。
"""
import os
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _tmpdir  # noqa: E402
import soak_finalize as sf  # noqa: E402
import soak_metrics as sm  # noqa: E402

_tmpdir.make("tc_fin")      # 只为统一清理，本文件不写数据
FAILED = []
PASSED = [0]


def check(name, cond, extra=""):
    if cond:
        PASSED[0] += 1
    else:
        FAILED.append(name)
        print("FAIL %s  %s" % (name, extra))


def day(keys, hourly=None):
    h = hourly if hourly is not None else [0] * 24
    return {"keys": keys, "hourly": h, "backspace": 0, "active_seconds": 0.0}


def eqb(keys):
    h = [0] * 24
    h[12] = keys
    return h


print("== F1 线程正常退出 ==")
ev = threading.Event()
th = threading.Thread(target=lambda: ev.wait(5), daemon=True)
th.start()
ev.set()
d = sf.drain([("producer", th, 1.0)])
check("f1-ok", d["ok"] is True, d["detail"])
check("f1-no-alive", d["alive"] == [], str(d["alive"]))
check("f1-waited-recorded", "producer" in d["waited"], str(d["waited"]))

print("== F2 线程超过等待时间仍然存活 ==")
gate = threading.Event()


def stubborn():
    gate.wait(5)            # 不理会 stop，模拟卡住的 flusher


slow = threading.Thread(target=stubborn, daemon=True)
slow.start()
t0 = time.monotonic()
d = sf.drain([("flusher", slow, 0.2)])
cost = time.monotonic() - t0
check("f2-not-ok", d["ok"] is False, d["detail"])
check("f2-alive-named", d["alive"] == ["flusher"], str(d["alive"]))
check("f2-respects-timeout", 0.15 <= cost < 1.0, "%.3fs" % cost)
check("f2-detail-says", "仍然存活" in d["detail"], d["detail"])
# 线程还活着时不许 flush —— 这是纯函数给出的开关
check("f2-blocks-flush", d["ok"] is False, "居然允许 flush")
gate.set()
slow.join(2.0)
check("f2-thread-cleaned", not slow.is_alive(), "测试自己没收干净线程")

print("== F3 verdict 组合 ==")
acct_ok = sm.account(100, 100, {"2026-12-16": day(100, eqb(100))},
                     kps=10, flush_sec=5, expect_days=["2026-12-16"],
                     expect_per_day={"2026-12-16": 100})
acct_lag = sm.account(100, 100, {"2026-12-16": day(90, eqb(90))},
                      kps=10, flush_sec=5, expect_days=["2026-12-16"],
                      expect_per_day={"2026-12-16": 90})
# 核心累计全对、但没给每日期望 → 每日分布无法验证（R4.2 的第三种状态）
acct_unverified = sm.account(100, 100, {"2026-12-16": day(100, eqb(100))},
                             kps=10, flush_sec=5, expect_days=["2026-12-16"])
mem_ok = sm.memory_stats([(i * 30.0, 11.0) for i in range(20)], 1.5)
mem_bad = sm.memory_stats([(i * 30.0, 11.0 + 3.0 * i / 19.0) for i in range(20)], 1.5)
d_ok = {"ok": True, "alive": [], "waited": {}, "detail": "ok"}
d_bad = {"ok": False, "alive": ["flusher"], "waited": {}, "detail": "stuck"}

# 日志扫描结果（R4.2：它必须进结论，不能只打印）
SCAN_ZERO = {"count": 0, "dups": 0, "files": {}, "complete": True,
             "note": "已读全当前日志与轮转日志"}
SCAN_INCOMPLETE = {"count": 0, "dups": 0, "files": {}, "complete": False,
                   "note": "日志文件都不存在（本次没产生日志，也就无法确认「零失败」）"}
SCAN_TWO = {"count": 2, "dups": 0, "files": {}, "complete": True,
            "note": "已读全当前日志与轮转日志"}

check("f3-acct-ok", acct_ok["ok"] is True and acct_ok["dist_verified"] is True,
      acct_ok["detail"])
check("f3-acct-lag", acct_lag["reason"] == "STORAGE_LAG", acct_lag["reason"])
check("f3-mem-ok", mem_ok["ok"] is True, mem_ok["detail"])
check("f3-mem-bad", mem_bad["ok"] is False, mem_bad["detail"])

v = sf.verdict(d_ok, acct_ok, mem_ok, save_scan=SCAN_ZERO)
check("f3-pass", v["ok"] is True and v["reasons"] == [], str(v))
v = sf.verdict(d_bad, acct_ok, mem_ok, save_scan=SCAN_ZERO)
check("f3-stuck", v["ok"] is False and v["reasons"][0] == "THREAD_STUCK", str(v))
v = sf.verdict(d_ok, acct_ok, mem_ok, flush_error="PermissionError: x",
               save_scan=SCAN_ZERO)
check("f3-flush-error", "FINAL_FLUSH_FAILED" in v["reasons"], str(v))
v = sf.verdict(d_ok, acct_lag, mem_ok, save_scan=SCAN_ZERO)
check("f3-count-lag", "STORAGE_LAG" in v["reasons"], str(v))
v = sf.verdict(d_ok, acct_ok, mem_bad, save_scan=SCAN_ZERO)
check("f3-mem-drift", "MEMORY_DRIFT" in v["reasons"], str(v))
v = sf.verdict(d_ok, None, mem_ok, save_scan=SCAN_ZERO)
check("f3-missing-acct", v["ok"] is False, "没有账目也判过了")

print("== F4 build_final 生成的报告 ==")
base = {"run_id": "t", "kps": 10.0}
r = sf.build_final(base, d_ok, acct_ok, mem_ok, save_scan=SCAN_ZERO)
check("f4-passed", r["result"] == "PASSED", r["result"])
check("f4-verified", r["verified"] is True and r["unverified_items"] == [],
      str(r["unverified_items"]))
check("f4-fields", r["total"] == 100 and r["total_kind"] == "cumulative_all_days",
      str(r.get("total")))
check("f4-dist-flag", r["dist_verified"] is True, str(r["dist_verified"]))

r = sf.build_final(base, d_bad, acct_ok, mem_ok, save_scan=SCAN_ZERO)
check("f4-stuck-not-passed", r["result"] == "FAILED", r["result"])
check("f4-stuck-reason", r["fail_reasons"][0] == "THREAD_STUCK", str(r["fail_reasons"]))

# 报告生成时数据还没写完：内存有 100、磁盘只有 90
r = sf.build_final(base, d_ok, acct_lag, mem_ok, save_scan=SCAN_ZERO)
check("f4-partial-not-passed", r["result"] == "FAILED", r["result"])
check("f4-partial-reason", r["reason"] == "STORAGE_LAG", str(r.get("reason")))
check("f4-partial-okcount-false", r["ok_count"] is False, str(r["ok_count"]))

# 最终 flush 失败：即便账目侥幸对得上，也不许 PASSED
acct_zero = sm.account(0, 0, {}, kps=10, flush_sec=5, expect_days=["2026-12-16"])
r = sf.build_final(base, d_ok, acct_zero, mem_ok, flush_error="OSError: x",
                   save_scan=SCAN_ZERO)
check("f4-flush-error-not-passed", r["result"] == "FAILED", r["result"])
check("f4-flush-error-kept", r["final_flush_error"] == "OSError: x",
      str(r["final_flush_error"]))

print("== F5 日志扫描完整性进入最终结论（R4.2）==")
v = sf.verdict(d_ok, acct_ok, mem_ok, save_scan=SCAN_INCOMPLETE)
check("f5-incomplete-not-passed", v["ok"] is False, "日志没读全也判过了")
check("f5-incomplete-result", v["result"] == "UNVERIFIED", v["result"])
check("f5-incomplete-named", "LOG_SCAN_INCOMPLETE" in v["unverified"], str(v))
check("f5-incomplete-no-fail", v["reasons"] == [],
      "证据不完整不等于确认有失败：%s" % v["reasons"])

v = sf.verdict(d_ok, acct_ok, mem_ok, save_scan=None)
check("f5-missing-scan-not-passed", v["ok"] is False, "没扫日志也判过了")
check("f5-missing-scan-named", "LOG_SCAN_MISSING" in v["unverified"], str(v))

v = sf.verdict(d_ok, acct_ok, mem_ok, save_scan=SCAN_TWO)
check("f5-confirmed-failures", v["result"] == "FAILED" and
      "WRITE_FAILURES" in v["reasons"], str(v))

r = sf.build_final(base, d_ok, acct_ok, mem_ok, save_scan=SCAN_INCOMPLETE)
check("f5-final-fields", r["log_scan_complete"] is False and
      r["log_scan_verified"] is False, str(r.get("log_scan_complete")))
check("f5-final-unverified", r["result"] == "UNVERIFIED" and r["verified"] is False,
      r["result"])

print("== F6 三种最终状态互不混淆 ==")
STATE = [
    ("passed", sf.build_final(base, d_ok, acct_ok, mem_ok, save_scan=SCAN_ZERO),
     "PASSED", True),
    ("unverified", sf.build_final(base, d_ok, acct_unverified, mem_ok,
                                  save_scan=SCAN_ZERO), "UNVERIFIED", False),
    ("failed", sf.build_final(base, d_ok, acct_ok, mem_bad, save_scan=SCAN_ZERO),
     "FAILED", False),
]
for tag, rep, want, ver in STATE:
    check("f6-result-" + tag, rep["result"] == want, rep["result"])
    check("f6-verified-" + tag, rep["verified"] is ver, str(rep["verified"]))
    # result/verified/fail_reasons/unverified_items 必须互相自洽
    okv = (rep["result"] == "PASSED")
    check("f6-consistent-" + tag,
          rep["verified"] == okv and bool(rep["fail_reasons"]) == (rep["result"] == "FAILED")
          and (rep["result"] != "UNVERIFIED" or bool(rep["unverified_items"])),
          "%s / %s / %s / %s" % (rep["result"], rep["verified"],
                                 rep["fail_reasons"], rep["unverified_items"]))
# 未验证态不能叫 PASSED，也不能有 ok=True 的分项
rep = STATE[1][1]
check("f6-unverified-not-passed-name", "PASSED" not in rep["result"], rep["result"])
check("f6-unverified-items", "DIST_UNVERIFIED" in rep["unverified_items"],
      str(rep["unverified_items"]))
check("f6-unverified-ok-count", rep["ok_count"] is True and rep["ok"] is False,
      "核心通过（ok_count）与完整通过（ok）必须分开：%s/%s"
      % (rep["ok_count"], rep["ok"]))

print("== F7 soak_test 收尾顺序（静态断言，不等于运行验证）==")
src = open(os.path.join(ROOT, "tests", "soak_test.py"), encoding="utf-8").read()
check("f7-uses-drain", "soak_finalize.drain(" in src, "没接 drain")
check("f7-no-bare-join", "th_p.join(timeout=5)" not in src, "旧的无确认 join 还在")
i_drain = src.find("drain_res = soak_finalize.drain(")
i_guard = src.find('if drain_res["ok"]:')
i_flush = src.find("n, _ = tc.flush_once(store)", i_guard if i_guard > 0 else 0)
check("f7-guard-before-flush", 0 < i_drain < i_guard < i_flush,
      "%s/%s/%s" % (i_drain, i_guard, i_flush))
check("f7-flush-once-twice", src.count("tc.flush_once(store)") == 2,
      "flush_once 实际调用 %d 次" % src.count("tc.flush_once(store)"))
check("f7-verdict-used", "soak_finalize.verdict(" in src, "报告没走统一判定")
check("f7-no-self-passed", '"result": "PASSED" if' not in src, "还有自拼 PASSED 的写法")
# 低 kps 时 producer 的间隔可长达 10 秒，必须能被 stop 立刻唤醒，
# 否则 join 超时会把正常退出误报成 THREAD_STUCK（R4.1 修过这个）
check("f7-producer-stop-wait", "if stop.wait(gap):" in src,
      "producer 还在用 time.sleep，低 kps 会误报卡住")

print("\n== 汇总 ==")
print("PASS %d / FAIL %d" % (PASSED[0], len(FAILED)))
if FAILED:
    print("失败项：%s" % ", ".join(FAILED))
_tmpdir.cleanup_all()
print("RESULT: %s" % ("ALL EXPECTED" if not FAILED else "FAILED"))
sys.exit(0 if not FAILED else 1)