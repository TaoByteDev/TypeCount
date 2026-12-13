# -*- coding: utf-8 -*-
"""TypeCount v1.4.1 安全修复回归测试。

复跑方式（在仓库根目录）：
    python tests/security_fix_test.py

覆盖本轮五项修复：
  P1  apps 开关只停新增、不清历史；--forget-apps 只清 apps
  P2  stop_daemon 靠命令行确认身份，不误杀别的 python
  P2  TerminateProcess 失败时保留 pid 文件并记错误
  P2  日期 key 真实解析、active_seconds 拦 NaN/±inf、apps 键值加固
  额外 ACL 收紧覆盖**已存在**的文件，不只目录

全程不注入系统输入、不抢焦点；子进程用独立 TYPECOUNT_DIR。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

BASE = os.path.join(tempfile.gettempdir(), "tc_fix141")
shutil.rmtree(BASE, ignore_errors=True)
os.makedirs(BASE, exist_ok=True)
os.environ["TYPECOUNT_DIR"] = BASE
os.environ["TYPECOUNT_NO_ACL"] = "1"

import typecount as tc  # noqa: E402

PY = sys.executable
RESULTS = []
CHILDREN = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond)))
    print("%-30s : %s %s" % (name, "PASS" if cond else "FAIL", detail))


def write_stats(days):
    with open(tc.DATA_FILE, "w", encoding="utf-8") as f:
        json.dump({"days": days}, f, ensure_ascii=False)
    tc.Store._cache = None if hasattr(tc.Store, "_cache") else None


def mk_day(keys=100, backspace=5, apps=None, active=60.0):
    return {"keys": keys, "backspace": backspace, "hourly": [1] * 24,
            "apps": apps or {}, "active_seconds": active,
            "report_shown": False, "first_ts": "2026-12-13T09:00:00"}


def spawn(args):
    p = subprocess.Popen([PY] + args, cwd=ROOT,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    CHILDREN.append(p)
    return p


def kill_all():
    for p in CHILDREN:
        try:
            if p.poll() is None:
                p.kill()
                p.wait(timeout=5)
        except Exception:
            pass


# ------------------------------------------------ P1 开关只停新增
print("== P1 关闭开关不清历史 ==")
HIST = {"2026-12-11": mk_day(900, 30, {"Chrome": 120, "微信": 45}),
        "2026-12-12": mk_day(400, 12, {"Chrome": 80, "Code": 20})}
write_stats(HIST)
os.environ["TYPECOUNT_NO_APPS"] = "1"
s = tc.Store()
check("开关生效", tc.apps_disabled() is True)
check("历史apps仍在", len(s.data["days"]["2026-12-11"]["apps"]) == 2,
      str(s.data["days"]["2026-12-11"]["apps"]))

tc.LISTENER.set(tc.ST_LISTEN)
with tc.LISTENER.lock:
    tc.LISTENER.seen = tc.LISTENER.dropped = tc.LISTENER.rejected = 0
with tc.PEND_LOCK:
    tc.PEND["apps"].clear()
for _ in range(5):
    tc.on_key(65)
with tc.PEND_LOCK:
    pend_apps = dict(tc.PEND["apps"])
    tc.PEND["apps"].clear()
    tc.PEND["keys"] = 0
    tc.PEND["hourly"] = [0] * 24
    tc.PEND["touched"] = False
check("开关期间不新增apps", pend_apps == {}, str(pend_apps))
check("落盘开关开着历史还在", len(tc.Store().data["days"]["2026-12-11"]["apps"]) == 2)

# ------------------------------------------------ P1 显式清除
print("== P1 --forget-apps 只清 apps ==")
write_stats(HIST)
s = tc.Store()
days, entries = s.forget_apps(dry_run=True)
check("dry-run 报告条数", (days, entries) == (2, 4), "%s %s" % (days, entries))
check("dry-run 不改内存", len(s.data["days"]["2026-12-11"]["apps"]) == 2)
check("dry-run 不写盘", len(tc.Store().data["days"]["2026-12-11"]["apps"]) == 2)

s = tc.Store()
days, entries = s.forget_apps()
check("真清条数一致", (days, entries) == (2, 4), "%s %s" % (days, entries))
disk = tc.Store().data["days"]
check("磁盘apps已清空", all(d["apps"] == {} for d in disk.values()))
check("keys未动", disk["2026-12-11"]["keys"] == 900 and disk["2026-12-12"]["keys"] == 400)
check("backspace未动", disk["2026-12-11"]["backspace"] == 30)
check("hourly未动", disk["2026-12-11"]["hourly"] == [1] * 24)
check("active未动", disk["2026-12-11"]["active_seconds"] == 60.0)
os.environ.pop("TYPECOUNT_NO_APPS", None)

# ------------------------------------------------ P2 日期/数值/apps 校验
print("== P2 坏数据清洗 ==")
BAD = {
    "2026-12-13": mk_day(10, 1),
    "2026-13-40": mk_day(999, 9),          # 不存在的月日
    "2026-02-30": mk_day(999, 9),          # 2 月没有 30 号
    "2026-1-1":   mk_day(999, 9),          # 格式不对
    "abcd-ef-gh": mk_day(999, 9),
    "0000-00-00": mk_day(999, 9),
}
write_stats(BAD)
d = tc.Store().data["days"]
check("只留真实日期", list(d.keys()) == ["2026-12-13"], str(list(d.keys())))
check("valid_date_key", tc.valid_date_key("2026-12-13")
      and not tc.valid_date_key("2026-13-40")
      and not tc.valid_date_key("2026-02-30"))

write_stats({"2026-12-13": {"keys": 1, "backspace": 0, "hourly": [],
                            "apps": {}, "active_seconds": float("nan")}})
check("NaN→0", tc.Store().data["days"]["2026-12-13"]["active_seconds"] == 0.0)
write_stats({"2026-12-13": {"keys": 1, "backspace": 0, "hourly": [],
                            "apps": {}, "active_seconds": float("inf")}})
check("+inf→0", tc.Store().data["days"]["2026-12-13"]["active_seconds"] == 0.0)
write_stats({"2026-12-13": {"keys": 1, "backspace": 0, "hourly": [],
                            "apps": {}, "active_seconds": float("-inf")}})
check("-inf→0", tc.Store().data["days"]["2026-12-13"]["active_seconds"] == 0.0)
write_stats({"2026-12-13": {"keys": 1, "backspace": 0, "hourly": [],
                            "apps": {}, "active_seconds": 12.5}})
check("正常值保留", tc.Store().data["days"]["2026-12-13"]["active_seconds"] == 12.5)

mesh = {"Chrome": 10, "__meta": 5, "bad\x07name": 3, "x" * 200: 2,
        "neg": -3, "zero": 0, "float": "abc", "huge": 10 ** 12,
        "  wechat  ": 6}
write_stats({"2026-12-13": mk_day(apps=mesh)})
apps = tc.Store().data["days"]["2026-12-13"]["apps"]
check("apps 只留合法键", set(apps.keys()) == {"Chrome", "wechat"}, str(apps))
check("apps 值正确", apps.get("Chrome") == 10 and apps.get("wechat") == 6)
# JSON 的键只能是字符串，非字符串键只能在内存里验
check("非字符串键被拒", tc._clean_apps({7: 4, b"x": 3, "ok": 1}) == {"ok": 1})

# ------------------------------------------------ P2 stop_daemon 身份
print("== P2 stop_daemon 身份与失败路径 ==")
foreign = spawn(["-c", "import time; time.sleep(30)"])
time.sleep(1.2)
created = tc._process_created_epoch(foreign.pid)
with open(tc.PID_FILE, "w", encoding="ascii") as f:
    f.write("%d\n%d" % (foreign.pid, int(created)))
rc = tc.stop_daemon()
alive = tc._process_created_epoch(foreign.pid) is not None
check("外来python不被杀", rc == 0 and alive, "rc=%d alive=%s" % (rc, alive))
check("外来python pid文件清掉", not os.path.exists(tc.PID_FILE))
foreign.kill()

# 真起一个 headless 统计进程
child = spawn(["typecount.py", "--headless"])
real_pid = None
for _ in range(50):
    time.sleep(0.2)
    p, c = tc.read_pid_file()
    if p and tc._process_created_epoch(p) is not None:
        real_pid = p
        break
check("headless 子进程起来了", real_pid is not None, str(real_pid))

if real_pid:
    orig = tc._terminate
    tc._terminate = lambda h: (False, 5)
    rc = tc.stop_daemon()
    tc._terminate = orig
    still = tc._process_created_epoch(real_pid) is not None
    check("TerminateProcess失败→rc=1", rc == 1, "rc=%d" % rc)
    check("失败保留pid文件", os.path.exists(tc.PID_FILE))
    check("失败进程仍在", still)
    log = ""
    try:
        with open(tc.LOG_FILE, "r", encoding="utf-8") as f:
            log = f.read()
    except OSError:
        pass
    check("失败写入error.log", "TerminateProcess" in log)

    rc = tc.stop_daemon()
    gone = False
    for _ in range(50):            # 子进程由本测试当父进程，用 poll 回收才算真没了
        if child.poll() is not None:
            gone = True
            break
        time.sleep(0.1)
    check("重试成功 rc=0", rc == 0, "rc=%d" % rc)
    check("进程已退出", gone, "rc=%s" % child.poll())
    check("成功后pid文件删除", not os.path.exists(tc.PID_FILE))

# ------------------------------------------------ ACL 覆盖已有文件
print("== ACL 已存在文件 ==")
if os.name == "nt":
    acl_dir = os.path.join(BASE, "acl_case")
    shutil.rmtree(acl_dir, ignore_errors=True)
    os.makedirs(acl_dir)
    for n, body in (("stats.json", "{}"), ("error.log", "x\n"), ("daemon.pid", "1\n")):
        with open(os.path.join(acl_dir, n), "w", encoding="utf-8") as f:
            f.write(body)
    ok = tc.harden_data_dir(acl_dir)
    check("harden 返回成功", ok is True)
    icacls = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                          "System32", "icacls.exe")
    all_clean = True
    detail = []
    for n in ("stats.json", "error.log", "daemon.pid"):
        r = subprocess.run([icacls, os.path.join(acl_dir, n)], capture_output=True)
        out = r.stdout.decode("gbk", "ignore")
        inherited = [ln.strip() for ln in out.splitlines() if "(I)(" in ln]
        if inherited:
            all_clean = False
        detail.append("%s:inherit=%d" % (n, len(inherited)))
    check("已有文件无继承ACE", all_clean, " ".join(detail))
    # 目录也应是干净的
    r = subprocess.run([icacls, acl_dir], capture_output=True)
    dlines = [ln for ln in r.stdout.decode("gbk", "ignore").splitlines() if "(I)(" in ln]
    check("目录无继承ACE", dlines == [], "left=%d" % len(dlines))
else:
    check("ACL 用例仅 Windows", True)

kill_all()
shutil.rmtree(BASE, ignore_errors=True)

print()
bad = [n for n, ok in RESULTS if not ok]
print("TOTAL %d, FAIL %d" % (len(RESULTS), len(bad)))
print("RESULT: ALL EXPECTED" if not bad else "RESULT: FAILED " + ", ".join(bad))
sys.exit(0 if not bad else 1)