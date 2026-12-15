# -*- coding: utf-8 -*-
"""TypeCount v1.4.2 数据健壮性与钩子回调容错测试。

复跑方式（在仓库根目录）：
    python tests/robustness_test.py

覆盖本轮修的四类问题：

1. stats.json 损坏时不再静默覆盖（旧文件改名留档，新文件另起）
2. stats.json 体积异常时同样留档，不加载
3. save() 只在写盘成功后才裁剪内存里的旧天，且写完 fsync
4. 钩子回调里的异常会被计数并写进 error.log，而不是无声吞掉
5. 单实例互斥量：重复加锁返回 None，句柄在退出时释放

全程用临时目录，不碰真实数据目录；不注入系统输入。
"""
import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

TMP = tempfile.mkdtemp(prefix="tc_robust_")
os.environ["TYPECOUNT_DIR"] = TMP
os.environ["TYPECOUNT_NO_APPS"] = "1"
os.environ["TYPECOUNT_NO_ACL"] = "1"

import typecount as tc  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))
    print("%-26s: %s %s" % (name, "PASS" if cond else "FAIL", detail))


def reset_dir():
    for n in os.listdir(TMP):
        p = os.path.join(TMP, n)
        if os.path.isdir(p):
            shutil.rmtree(p, ignore_errors=True)
        else:
            try:
                os.remove(p)
            except OSError:
                pass


def broken_files():
    return [n for n in os.listdir(TMP) if ".broken-" in n]


# ---------- 1. 损坏 JSON：留档，不静默覆盖 ----------
reset_dir()
with open(tc.DATA_FILE, "w", encoding="utf-8") as f:
    f.write('{"days": {"2026-12-01": {"keys": 12')      # 截断的半个 JSON
s = tc.Store()
check("corrupt-load-empty", s.data["days"] == {}, str(list(s.data["days"])[:3]))
baks = broken_files()
check("corrupt-preserved", len(baks) == 1, str(baks))
st = tc.Store().save()
check("corrupt-save-ok", st is True, str(st))
check("corrupt-backup-kept", len(broken_files()) == 1, str(broken_files()))
with open(tc.DATA_FILE, "r", encoding="utf-8") as f:
    check("corrupt-new-valid-json", isinstance(json.load(f), dict))

# ---------- 2. 结构不对（缺 days）也要留档 ----------
reset_dir()
with open(tc.DATA_FILE, "w", encoding="utf-8") as f:
    json.dump({"keys": 1}, f)
s = tc.Store()
check("bad-schema-empty", s.data["days"] == {})
check("bad-schema-preserved", len(broken_files()) >= 1, str(broken_files()))

# ---------- 3. 体积异常留档 ----------
reset_dir()
with open(tc.DATA_FILE, "w", encoding="utf-8") as f:
    f.write("x" * (tc.DATA_MAX_BYTES + 10))
s = tc.Store()
check("too-large-empty", s.data["days"] == {})
check("too-large-preserved", any("too-large" in n for n in broken_files()), str(broken_files()))

# ---------- 4. 正常读写 + 旧天裁剪只在成功后发生 ----------
reset_dir()
s = tc.Store()
s.data["days"] = {"2026-01-01": tc.new_day(), "2026-12-14": tc.new_day()}
s.data["days"]["2026-12-14"]["keys"] = 7
s.save()
reloaded = tc.Store()
check("roundtrip-keys", reloaded.data["days"]["2026-12-14"]["keys"] == 7,
      str(reloaded.data["days"].get("2026-12-14", {}).get("keys")))

old = tc.KEEP_DAYS
tc.KEEP_DAYS = 1
try:
    s2 = tc.Store()
    s2.data["days"] = {"2026-01-01": tc.new_day(), "2026-12-14": tc.new_day()}
    before = sorted(s2.data["days"])
    s2.save()
    after = sorted(s2.data["days"])
    on_disk = json.load(open(tc.DATA_FILE, encoding="utf-8"))["days"]
    check("trim-after-success", len(after) == 1, "before=%s after=%s" % (before, after))
    check("trim-disk-matches", list(on_disk) == after, str(list(on_disk)))
finally:
    tc.KEEP_DAYS = old
tc.KEEP_DAYS = old

# ---------- 5. save 失败时内存不丢历史 ----------
reset_dir()
os.makedirs(tc.DATA_FILE)          # 用同名目录占位，让 os.replace 必然失败
s3 = tc.Store()
s3.data["days"] = {"2026-01-01": tc.new_day(), "2026-12-14": tc.new_day()}
ok = s3.save()
check("save-fail-returns-false", ok is False, str(ok))
check("save-fail-keeps-days", len(s3.data["days"]) == 2, str(sorted(s3.data["days"])))
try:
    os.rmdir(tc.DATA_FILE)
except OSError:
    pass

# ---------- 6. 钩子回调异常：只计数不写盘，日志由非回调线程补写 ----------
# v1.4.4 起契约变了：回调里禁止任何磁盘 IO（写盘会拉长回调、更容易被系统摘钩），
# 只累计次数并置脏标记；日志由 drain_hook_exc_log() 在别的线程补写。
reset_dir()
tc.HOOK_EXC[0] = 0
tc.HOOK_EXC_DIRTY[0] = 0
import ctypes  # noqa: E402

kb = tc.KBDLLHOOKSTRUCT()
kb.vkCode = 65
p = ctypes.cast(ctypes.byref(kb), ctypes.c_void_p).value
orig_on_key = tc.on_key
orig_log = tc.log_error
log_hits = [0]


def boom(vk):
    raise RuntimeError("模拟 on_key 内部异常")


def angry_log(*a, **k):
    log_hits[0] += 1
    raise AssertionError("钩子回调里不允许写日志")


tc.on_key = boom
tc.log_error = angry_log
try:
    try:
        tc._hook_proc(0, tc.WM_KEYDOWN, p)
    except Exception as e:                          # 绝不能冒出去
        check("hook-proc-no-raise", False, repr(e))
    else:
        check("hook-proc-no-raise", True)
finally:
    tc.on_key = orig_on_key
    tc.log_error = orig_log
check("hook-exc-counted", tc.HOOK_EXC[0] >= 1, str(tc.HOOK_EXC[0]))
check("hook-exc-dirty", tc.HOOK_EXC_DIRTY[0] == 1, str(tc.HOOK_EXC_DIRTY[0]))
check("hook-exc-no-log-in-callback", log_hits[0] == 0, str(log_hits[0]))
check("hook-exc-log-not-written", not os.path.exists(tc.LOG_FILE),
      tc.LOG_FILE if os.path.exists(tc.LOG_FILE) else "no log file")
tc.drain_hook_exc_log()
log = ""
if os.path.exists(tc.LOG_FILE):
    log = open(tc.LOG_FILE, encoding="utf-8").read()
check("hook-exc-logged", "钩子回调异常" in log, log.splitlines()[-1][:60] if log else "no log")
check("hook-exc-dirty-cleared", tc.HOOK_EXC_DIRTY[0] == 0)

# ---------- 7. 单实例互斥量 ----------
h1 = tc.single_instance_guard()
h2 = tc.single_instance_guard()
check("mutex-first-ok", bool(h1))
check("mutex-second-none", h2 is None, str(h2))
tc._release_mutex()
check("mutex-released", tc.MUTEX_HANDLE[0] is None)
h3 = tc.single_instance_guard()
check("mutex-reacquire", bool(h3))
tc._release_mutex()

# ---------- 收尾 ----------
shutil.rmtree(TMP, ignore_errors=True)
bad = [r for r in results if not r[1]]
print("")
print("共 %d 条，失败 %d 条" % (len(results), len(bad)))
print("RESULT: " + ("ALL EXPECTED" if not bad else "FAILURES: " + ", ".join(r[0] for r in bad)))
sys.exit(0 if not bad else 1)