# -*- coding: utf-8 -*-
"""soak_metrics 指标口径 + 长跑测试框架的离线回归（R4 第三阶段）。

覆盖 10 类场景：
 S1 不跨午夜            S2 跨午夜              S3 连续多日
 S4 日期切换前后写入    S5 异常退出后恢复      S6 重复写入/重复统计
 S7 保存数与累计不一致  S8 文件写入失败        S9 内存采样异常
 S10 中断后重读报告

全部使用本次自己创建的临时目录和模拟数据，不碰真实用户配置目录，
不装钩子、不开窗口、不产生真实输入事件。跑法：
    python tests/soak_metrics_test.py
"""
import json
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _tmpdir  # noqa: E402

TMP = _tmpdir.make("tc_mtest")
os.environ["TYPECOUNT_DIR"] = TMP

import soak_metrics as sm  # noqa: E402
import typecount as tc  # noqa: E402

FAILED = []
PASSED = [0]


def check(name, cond, extra=""):
    if cond:
        PASSED[0] += 1
    else:
        FAILED.append(name)
        print("FAIL %s  %s" % (name, extra))


def day(keys, hourly=None, bs=0, active=0.0):
    return {"keys": keys, "hourly": hourly or [0] * 24, "backspace": bs,
            "active_seconds": active}


def eqb(keys):
    """把 keys 全塞进 hour 12，保持 hourly 之和与 keys 自洽。"""
    h = [0] * 24
    h[12] = keys
    return h


print("== S1 不跨午夜 ==")
days = {"2026-12-16": day(1000, eqb(1000))}
a = sm.account(1000, 1000, days, kps=10, flush_sec=5,
               expect_days=["2026-12-16"])
check("s1-ok", a["ok"], a["detail"])
check("s1-reason-ok", a["reason"] == "OK", a["reason"])
check("s1-disk-total", a["disk_total"] == 1000, str(a["disk_total"]))
check("s1-today", a["today_keys"] == 1000, str(a["today_keys"]))

print("== S2 跨午夜（复现 2026-12-14 那次 24h 的形态）==")
days = {"2026-12-14": day(35156, eqb(35156)),
        "2026-12-15": day(396112, eqb(396112))}
sent = 431268
a = sm.account(sent, sent, days, kps=5, flush_sec=5,
               expect_days=["2026-12-14", "2026-12-15"])
check("s2-ok", a["ok"], a["detail"])
check("s2-disk-total", a["disk_total"] == 431268, str(a["disk_total"]))
check("s2-today-is-last", a["today_key"] == "2026-12-15", a["today_key"])
check("s2-today-ne-sent", a["today_keys"] != sent, "当天桶居然等于累计")
# 旧判据 sent == saved == today 在这份数据上必然为假 —— 这就是那次 FAILED 的根因，
# 用回归锁住：新口径必须判过，旧口径必须判不过。
old_ok = (sent == sent == a["today_keys"])
check("s2-old-rule-would-fail", old_ok is False, "旧判据没有复现失败")
check("s2-perday", a["per_day"] == {"2026-12-14": 35156, "2026-12-15": 396112},
      str(a["per_day"]))

print("== S3 连续多日 ==")
days = {"2026-12-14": day(100, eqb(100)), "2026-12-15": day(200, eqb(200)),
        "2026-12-16": day(300, eqb(300))}
a = sm.account(600, 600, days, kps=5, flush_sec=5,
               expect_days=["2026-12-14", "2026-12-15", "2026-12-16"])
check("s3-ok", a["ok"], a["detail"])
check("s3-total", a["disk_total"] == 600, str(a["disk_total"]))
# 中间某天整个桶丢了：磁盘合计短、且缺的那天要点名出来
a2 = sm.account(600, 600, {"2026-12-14": day(100), "2026-12-16": day(300)},
                kps=5, flush_sec=5,
                expect_days=["2026-12-14", "2026-12-15", "2026-12-16"])
check("s3-missing-day", not a2["ok"] and a2["reason"] == "STORAGE_LAG",
      a2["reason"])
check("s3-missing-day-named", "2026-12-15" in a2["detail"], a2["detail"])
# 合计对得上但某天整个缺失（另一天多算）→ 归 DAY_MISMATCH，且点名缺哪天
a3 = sm.account(600, 600, {"2026-12-16": day(600)},
                kps=5, flush_sec=5, expect_days=["2026-12-15", "2026-12-16"])
check("s3-day-mismatch", not a3["ok"] and a3["reason"] == "DAY_MISMATCH",
      a3["reason"])
check("s3-mismatch-named", "2026-12-15" in a3["detail"], a3["detail"])
check("s3-expected-days", sm.expected_days("2026-12-14", "2026-12-16") ==
      ["2026-12-14", "2026-12-15", "2026-12-16"],
      str(sm.expected_days("2026-12-14", "2026-12-16")))
check("s3-expected-days-cross-month",
      sm.expected_days("2026-12-31", "2027-01-01") == ["2026-12-31", "2027-01-01"],
      str(sm.expected_days("2026-12-31", "2027-01-01")))

print("== S4 日期切换前后写入（真实 Store 落盘）==")
cur = {"d": "2026-12-14"}
_real_today = tc.today_key
tc.today_key = lambda: cur["d"]
try:
    store = tc.Store()
    with store.lock:
        for _ in range(200):
            store.day()["keys"] += 1
        store.save()
    cur["d"] = "2026-12-15"
    with store.lock:
        for _ in range(80):
            store.day()["keys"] += 1
        store.save()
    disk = json.load(open(tc.DATA_FILE, encoding="utf-8"))["days"]
    check("s4-two-buckets", sorted(disk) == ["2026-12-14", "2026-12-15"],
          str(sorted(disk)))
    check("s4-keys", (disk["2026-12-14"]["keys"], disk["2026-12-15"]["keys"]) ==
          (200, 80), str({k: v["keys"] for k, v in disk.items()}))
    a = sm.account(280, 280, disk, kps=10, flush_sec=5,
                   expect_days=["2026-12-14", "2026-12-15"])
    check("s4-account-ok", a["ok"], a["detail"])
    # 切换后新开的 Store 读回来的就是两个桶，重启不合并、不重置
    again = tc.Store()
    with again.lock:
        again.data["days"].setdefault("2026-12-16", tc.new_day())
        again_day_keys = again.data["days"]["2026-12-15"]["keys"]
    check("s4-reload-keeps-both", again_day_keys == 80, str(again_day_keys))
finally:
    tc.today_key = _real_today
    try:
        os.remove(tc.DATA_FILE)
    except OSError:
        pass

print("== S5 异常退出后恢复 ==")
# 模拟：内存里发出 500，崩溃前只落盘了 400（PEND 未 flush）→ 必须判丢键，不能判通过
a = sm.account(500, 400, {"2026-12-16": day(400)}, kps=10, flush_sec=5,
               expect_days=["2026-12-16"])
check("s5-lost", not a["ok"] and a["reason"] == "LOST_IN_FLUSH", a["reason"])
check("s5-lost-detail", "100" in a["detail"], a["detail"])
# 落盘成功之后崩溃：磁盘上已有的数据重启后照旧可读，累计不缩水
with open(tc.DATA_FILE, "w", encoding="utf-8") as f:
    json.dump({"days": {"2026-12-16": day(400, eqb(400))}}, f)
recovered = tc.Store()
with recovered.lock:
    got = recovered.data["days"]["2026-12-16"]["keys"]
check("s5-recover-keys", got == 400, str(got))
# 文件被截断/损坏时不崩，回落到空账（并留 error.log），不把坏数据当真实数字
with open(tc.DATA_FILE, "w", encoding="utf-8") as f:
    f.write('{"days": {"2026-12-16": ')
broken = tc.Store()
with broken.lock:
    check("s5-broken-no-crash", isinstance(broken.data.get("days"), dict),
          str(type(broken.data.get("days"))))

print("== S6 重复写入 / 重复统计 ==")
# 同一批键被重复 flush 进磁盘（例如重试逻辑写两遍）→ 磁盘大于落盘计数，判重复
a = sm.account(1000, 1000, {"2026-12-16": day(1200)}, kps=10, flush_sec=5,
               expect_days=["2026-12-16"])
check("s6-dup", not a["ok"] and a["reason"] == "DUPLICATE_COUNT", a["reason"])
# 重复执行同一份测试数据不会因为「上次残留」被算进本次：数据目录非空时拒绝开跑
# （这是 soak_test 的 DATA_DIR_NOT_ISOLATED 自检，此处验证判据函数本身不吃脏数据）
a = sm.account(100, 100, {"2026-12-16": day(0)}, kps=10, flush_sec=5,
               expect_days=["2026-12-16"])
check("s6-zero-bucket-mismatch", not a["ok"] and a["reason"] == "STORAGE_LAG",
      a["reason"])
# 只认非负整数：字符串 "12" 和 None 都不许被静默折算成数字
check("s6-junk-ignored",
      sm.cumulative_keys({"2026-12-16": {"keys": None},
                          "2026-12-15": {"keys": "12"}}) == 0,
      str(sm.cumulative_keys({"2026-12-16": {"keys": None},
                              "2026-12-15": {"keys": "12"}})))
check("s6-bool-ignored",
      sm.cumulative_keys({"2026-12-16": {"keys": True}}) == 0, "True 被当成 1")

print("== S7 保存数与累计不一致（写盘滞后）==")
a = sm.account(1000, 1000, {"2026-12-16": day(900)}, kps=10, flush_sec=5,
               expect_days=["2026-12-16"])
check("s7-lag", not a["ok"] and a["reason"] == "STORAGE_LAG", a["reason"])
check("s7-lag-detail", "100" in a["detail"], a["detail"])

print("== S8 文件写入失败（真实 save 失败路径）==")
# 8a 真实占用冲突：stats.json 被别的进程/自己持着句柄不放，os.replace 在 Windows 上
#    会以共享冲突失败。这正是 2026-12-14 那次 error.log 里 WinError 5 的同类情形。
with open(tc.DATA_FILE, "w", encoding="utf-8") as f:
    json.dump({"days": {"2026-12-16": day(10, eqb(10))}}, f)
held = open(tc.DATA_FILE, "r", encoding="utf-8")
try:
    before = 0
    try:
        before = sm.save_failures(open(tc.LOG_FILE, encoding="utf-8",
                                       errors="replace").read())
    except OSError:
        pass
    st = tc.Store()
    with st.lock:
        st.day()["keys"] += 300
        saved_ok = st.save()
    check("s8-save-false", saved_ok is False, "save() 没返回 False")
    err = ""
    try:
        err = open(tc.LOG_FILE, encoding="utf-8", errors="replace").read()
    except OSError:
        pass
    check("s8-error-logged", "stats.json" in err, err[-160:])
    check("s8-save-failures-detected", sm.save_failures(err) > before,
          "%d -> %d" % (before, sm.save_failures(err)))
    # 内存里多出来的 300 没落盘：账目必须报滞后，绝不能报通过
    disk = json.load(open(tc.DATA_FILE, encoding="utf-8"))["days"]
    a = sm.account(310, 310, disk, kps=10, flush_sec=5,
                   expect_days=["2026-12-16"])
    check("s8-account-lag", not a["ok"] and a["reason"] == "STORAGE_LAG",
          a["reason"])
finally:
    held.close()

# 8b 残留的 .tmp 是非空目录（崩溃留下的垃圾）→ 清不掉就放弃落盘，并留日志
os.remove(tc.DATA_FILE)
try:
    os.remove(tc.DATA_FILE + ".tmp")      # 8a 失败时留下的半截临时文件
except OSError:
    pass
os.makedirs(tc.DATA_FILE + ".tmp", exist_ok=True)
with open(os.path.join(tc.DATA_FILE + ".tmp", "junk.bin"), "wb") as f:
    f.write(b"x")
try:
    st2 = tc.Store()
    with st2.lock:
        st2.day()["keys"] += 1
        tmp_ok = st2.save()
    check("s8-tmp-blocked", tmp_ok is False, "残留 tmp 目录没挡住 save")
    err = open(tc.LOG_FILE, encoding="utf-8", errors="replace").read()
    check("s8-tmp-logged", "临时文件清理失败" in err, err[-160:])
    check("s8-tmp-counted", sm.save_failures(err) >= 2, str(sm.save_failures(err)))
finally:
    shutil.rmtree(tc.DATA_FILE + ".tmp", ignore_errors=True)
check("s8-clean-lines", sm.save_failures("") == 0, str(sm.save_failures("")))
check("s8-no-false-positive",
      sm.save_failures("[2026-12-16T00:00:00] 未知错误（无异常栈可打印）") == 0,
      str(sm.save_failures("[2026-12-16T00:00:00] 未知错误（无异常栈可打印）")))

print("== S9 内存采样异常 ==")
# 平台段：11.2 → 11.35，属噪声，必须判过
flat = [(i * 30.0, 11.2 + (0.15 if i % 2 else 0.0)) for i in range(40)]
m = sm.memory_stats(flat, threshold_mb=1.5)
check("s9-flat-ok", m["ok"], m["detail"])
check("s9-short-slope-none", m["slope_mb_per_h"] is None,
      str(m["slope_mb_per_h"]))
# 真实泄漏：11.2 → 14.3，线性爬升，必须判失败
leak = [(i * 30.0, 11.2 + 3.1 * i / 39.0) for i in range(40)]
m = sm.memory_stats(leak, threshold_mb=1.5)
check("s9-leak-fail", not m["ok"], m["detail"])
# 首末各取 1/6 段，量到的是 2.7 MB 左右（不是全长 3.1），够超预算就行
check("s9-leak-growth", 2.0 < m["growth_24h_mb"] < 3.2, str(m["growth_24h_mb"]))
# 缓慢但持续的爬升：首末差被抖动抵消，靠斜率仍要抓住
slow = [(i * 1800.0, 11.2 + (0.9 if i >= 30 else 0.0) - (0.8 if i < 8 else 0.0))
        for i in range(48)]
m_slow = sm.memory_stats(slow, threshold_mb=1.5)
check("s9-slow-slope", m_slow["slope_mb_per_h"] != 0, str(m_slow["slope_mb_per_h"]))
# 坏样本：None / 负数 / 字符串 / 空列表，不许崩，也不许把坏样本当 0
bad = [(0.0, None), (30.0, 12.0), (60.0, -5), (90.0, "x"), (120.0, 12.1),
       (150.0, 12.1), (180.0, 12.2), (210.0, 12.2)]
m = sm.memory_stats(bad, threshold_mb=1.5)
check("s9-bad-count", m["bad"] == 3, str(m["bad"]))
check("s9-bad-ok", m["ok"], m["detail"])
m = sm.memory_stats([(0.0, 12.0), (30.0, 12.1)], threshold_mb=1.5)
check("s9-too-few", not m["ok"] and "不足" in m["detail"], m["detail"])
check("s9-empty", not sm.memory_stats([], 1.5)["ok"], "空样本判过了")

print("== S10 中断后重读报告 ==")
report = os.path.join(TMP, "final.json")
payload = {"run_id": "t10", "sent": 500, "saved": 400, "total": 400,
           "total_kind": "cumulative_all_days", "ok_count": False,
           "reason": "LOST_IN_FLUSH", "ok_mem": True, "result": "FAILED"}
with open(report, "w", encoding="utf-8") as f:
    json.dump(payload, f, ensure_ascii=False)
back = json.load(open(report, encoding="utf-8"))
check("s10-read", back["sent"] == 500 and back["result"] == "FAILED", str(back)[:80])
check("s10-reason-kept", back["reason"] == "LOST_IN_FLUSH", back["reason"])
# 报告被截断（进程在写的时候被杀）时，读取端必须能识别为损坏而不是当成 0
with open(report, "w", encoding="utf-8") as f:
    f.write('{"sent": 50')
try:
    json.load(open(report, encoding="utf-8"))
    check("s10-truncated-detected", False, "截断的 JSON 居然读成功了")
except ValueError:
    check("s10-truncated-detected", True)

print("\n== 汇总 ==")
print("PASS %d / FAIL %d" % (PASSED[0], len(FAILED)))
if FAILED:
    print("失败项：%s" % ", ".join(FAILED))
_tmpdir.cleanup_all()
print("RESULT: %s" % ("ALL EXPECTED" if not FAILED else "FAILED"))
sys.exit(0 if not FAILED else 1)