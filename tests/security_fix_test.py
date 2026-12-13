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
print("== P2 命令行路径核对 ==")
check("本脚本路径识别", tc._owns_script_token(tc.OUR_SCRIPT) is True)
check("其他目录同名拒绝",
      tc._owns_script_token(os.path.join(BASE, "other", "typecount.py")) is False)
check("相对文件名接受", tc._owns_script_token("typecount.py") is True)
check("参数里含词不算", tc._owns_script_token("import typecount") is False)
check("-c 形式不算", tc.cmdline_is_ours(
    'python.exe -c "import typecount"') is False)
check("真实脚本路径算", tc.cmdline_is_ours(
    'pythonw.exe "%s"' % tc.OUR_SCRIPT) is True)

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

# 参数里碰巧带 typecount 词的 python
word = spawn(["-c", "print('typecount'); import time; time.sleep(30)"])
time.sleep(1.2)
created = tc._process_created_epoch(word.pid)
with open(tc.PID_FILE, "w", encoding="ascii") as f:
    f.write("%d\n%d" % (word.pid, int(created)))
rc = tc.stop_daemon()
alive = tc._process_created_epoch(word.pid) is not None
check("含词的python不被杀", rc == 0 and alive, "rc=%d alive=%s" % (rc, alive))
word.kill()

# 另一个目录下同名 typecount.py
other_dir = os.path.join(BASE, "other")
os.makedirs(other_dir, exist_ok=True)
fake = os.path.join(other_dir, "typecount.py")
with open(fake, "w", encoding="utf-8") as f:
    f.write("import time\ntime.sleep(30)\n")
other = subprocess.Popen([PY, fake], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
CHILDREN.append(other)
time.sleep(1.5)
created = tc._process_created_epoch(other.pid)
with open(tc.PID_FILE, "w", encoding="ascii") as f:
    f.write("%d\n%d" % (other.pid, int(created)))
rc = tc.stop_daemon()
alive = tc._process_created_epoch(other.pid) is not None
check("别的目录同名脚本不被杀", rc == 0 and alive, "rc=%d alive=%s" % (rc, alive))
other.kill()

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


def read_log():
    try:
        with open(tc.LOG_FILE, "r", encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


if real_pid:
    # 身份读不出来（命令行读取失败）：必须当「无法判断」，保留 pid 文件并返回非零
    orig_cmd = tc._process_cmdline
    tc._process_cmdline = lambda p: None
    rc = tc.stop_daemon()
    tc._process_cmdline = orig_cmd
    check("身份无法判断→rc=1", rc == 1, "rc=%d" % rc)
    check("身份无法判断保留pid文件", os.path.exists(tc.PID_FILE))
    check("身份无法判断进程仍在", tc._process_created_epoch(real_pid) is not None)
    check("身份无法判断写日志", "无法确认" in read_log())

    # 创建时间对不上（pid 复用）：确认不是我们，清掉过期记录、不动进程
    with open(tc.PID_FILE, "w", encoding="ascii") as f:
        f.write("%d\n%d" % (real_pid, int(tc._process_created_epoch(real_pid)) - 600))
    rc = tc.stop_daemon()
    check("pid复用→rc=0", rc == 0, "rc=%d" % rc)
    check("pid复用清pid文件", not os.path.exists(tc.PID_FILE))
    check("pid复用进程仍在", tc._process_created_epoch(real_pid) is not None)
    # 把正确记录写回去，后续用例继续用这个进程
    with open(tc.PID_FILE, "w", encoding="ascii") as f:
        f.write("%d\n%d" % (real_pid, int(tc._process_created_epoch(real_pid))))

    # TerminateProcess 失败
    orig = tc._terminate
    tc._terminate = lambda h: (False, 5)
    rc = tc.stop_daemon()
    tc._terminate = orig
    check("TerminateProcess失败→rc=1", rc == 1, "rc=%d" % rc)
    check("失败保留pid文件", os.path.exists(tc.PID_FILE))
    check("失败进程仍在", tc._process_created_epoch(real_pid) is not None)
    check("失败写入error.log", "TerminateProcess" in read_log())

    # OpenProcess 权限不足（真实句柄拿不到，模拟错误码）
    orig_open = tc._open_daemon
    tc._open_daemon = lambda p: (None, tc.ERROR_ACCESS_DENIED)
    rc = tc.stop_daemon()
    tc._open_daemon = orig_open
    check("权限不足→rc=1", rc == 1, "rc=%d" % rc)
    check("权限不足保留pid文件", os.path.exists(tc.PID_FILE))
    check("权限不足写日志", "权限不足" in read_log())

    # OpenProcess 其他错误
    tc._open_daemon = lambda p: (None, 1234)
    rc = tc.stop_daemon()
    tc._open_daemon = orig_open
    check("未知错误→rc=1", rc == 1, "rc=%d" % rc)
    check("未知错误保留pid文件", os.path.exists(tc.PID_FILE))

    # WaitForSingleObject 超时（模拟已请求结束但没死）
    orig_term = tc._terminate
    tc._terminate = lambda h: (True, 0)
    rc = tc.stop_daemon(timeout=0.3)
    tc._terminate = orig_term
    check("等待超时→rc=1", rc == 1, "rc=%d" % rc)
    check("超时保留pid文件", os.path.exists(tc.PID_FILE))
    check("超时进程仍在", tc._process_created_epoch(real_pid) is not None)
    check("超时写日志", "未退出" in read_log())

    # WaitForSingleObject 返回意外码
    orig_wait = tc._wait_handle_exit
    tc._wait_handle_exit = lambda h, t: 5
    rc = tc.stop_daemon()
    tc._wait_handle_exit = orig_wait
    check("等待返回异常码→rc=1", rc == 1, "rc=%d" % rc)
    check("异常码保留pid文件", os.path.exists(tc.PID_FILE))
    check("异常码写日志", "WaitForSingleObject" in read_log())

    # 到此进程应已被真的杀掉（上一条已经 TerminateProcess 成功）
    for _ in range(50):
        if child.poll() is not None:
            break
        time.sleep(0.1)

    # 正常路径：重起一个，正常停
    child2 = spawn(["typecount.py", "--headless"])
    real2 = None
    for _ in range(50):
        time.sleep(0.2)
        p, c = tc.read_pid_file()
        if p and tc._process_created_epoch(p) is not None:
            real2 = p
            break
    check("第二个 headless 起来", real2 is not None, str(real2))
    rc = tc.stop_daemon()
    gone = False
    for _ in range(50):
        if child2.poll() is not None:
            gone = True
            break
        time.sleep(0.1)
    check("正常停止 rc=0", rc == 0, "rc=%d" % rc)
    check("正常停止进程已退出", gone, "rc=%s" % child2.poll())
    check("正常停止删pid文件", not os.path.exists(tc.PID_FILE))

    # 进程已经退出（核对通过但 pid 已不存在）：走 ERROR_INVALID_PARAMETER 分支
    # 注意不能拿刚 wait 过的子进程 pid 来测：父进程还握着句柄时 OpenProcess 仍能成功。
    free_pid = None
    for cand in range(65000, 60000, -1):
        h, err = tc._open_daemon(cand)
        if h:
            tc.kernel32.CloseHandle(h)
        elif err == tc.ERROR_INVALID_PARAMETER:
            free_pid = cand
            break
    check("找到不存在的 pid", free_pid is not None, str(free_pid))
    if free_pid:
        with open(tc.PID_FILE, "w", encoding="ascii") as f:
            f.write("%d" % free_pid)
        orig_id = tc.pid_is_our_daemon
        tc.pid_is_our_daemon = lambda p, c=None: True
        try:
            rc = tc.stop_daemon()
        finally:
            tc.pid_is_our_daemon = orig_id
        check("进程已退出→rc=0", rc == 0, "rc=%d" % rc)
        check("进程已退出清pid文件", not os.path.exists(tc.PID_FILE))

# ------------------------------------------------ 单句柄：核验与结束不再分两次打开
print("== 单句柄核验 ==")
child0 = spawn(["typecount.py", "--headless"])
pid0 = None
for _ in range(50):
    time.sleep(0.2)
    p, c = tc.read_pid_file()
    if p and tc._process_created_epoch(p) is not None:
        pid0 = p
        break
check("单句柄用例子进程起来", pid0 is not None, str(pid0))

if pid0:
    # 核验阶段若去重新打开进程（按 pid），这里会炸；只用句柄则不受影响
    def boom(*a, **k):
        raise AssertionError("核验时不应按 pid 重新打开进程")

    orig_img, orig_created = tc._process_image_path, tc._process_created_epoch
    tc._process_image_path = boom
    tc._process_created_epoch = boom
    try:
        rc = tc.stop_daemon()
    finally:
        tc._process_image_path = orig_img
        tc._process_created_epoch = orig_created
    gone0 = False
    for _ in range(50):
        if child0.poll() is not None:
            gone0 = True
            break
        time.sleep(0.1)
    check("核验+结束走同一句柄 rc=0", rc == 0, "rc=%d" % rc)
    check("单句柄停止成功", gone0, "rc=%s" % child0.poll())
    check("单句柄清pid文件", not os.path.exists(tc.PID_FILE))

# ------------------------------------------------ 身份读取失败四条路径
print("== 身份读取失败 ==")
child1 = spawn(["typecount.py", "--headless"])
pid1 = None
for _ in range(50):
    time.sleep(0.2)
    p, c = tc.read_pid_file()
    if p and tc._process_created_epoch(p) is not None:
        pid1 = p
        break
check("异常用例子进程起来", pid1 is not None, str(pid1))


def left_alone(tag):
    return (os.path.exists(tc.PID_FILE)
            and tc._process_created_epoch(pid1) is not None)


if pid1:
    # 1) 打开进程被拒
    orig_open = tc._open_daemon
    tc._open_daemon = lambda p: (None, tc.ERROR_ACCESS_DENIED)
    rc = tc.stop_daemon()
    tc._open_daemon = orig_open
    check("打开被拒→rc=1", rc == 1, "rc=%d" % rc)
    check("打开被拒保留pid", left_alone("denied"))

    # 2) QueryFullProcessImageNameW 失败
    orig_img = tc._handle_image_path
    tc._handle_image_path = lambda h: None
    rc = tc.stop_daemon()
    tc._handle_image_path = orig_img
    check("映像路径读失败→rc=1", rc == 1, "rc=%d" % rc)
    check("映像路径读失败保留pid", left_alone("img"))

    # 3) PowerShell/CIM 查询失败
    orig_cmd = tc._process_cmdline
    tc._process_cmdline = lambda p: None
    rc = tc.stop_daemon()
    tc._process_cmdline = orig_cmd
    check("CIM失败→rc=1", rc == 1, "rc=%d" % rc)
    check("CIM失败保留pid", left_alone("cim"))

    # 4) 创建时间读失败
    orig_cr = tc._handle_created_epoch
    tc._handle_created_epoch = lambda h: None
    rc = tc.stop_daemon()
    tc._handle_created_epoch = orig_cr
    check("创建时间读失败→rc=1", rc == 1, "rc=%d" % rc)
    check("创建时间读失败保留pid", left_alone("cr"))

    check("四条失败都没杀进程", tc._process_created_epoch(pid1) is not None)
    check("四条失败都写了日志", "无法确认" in read_log())

    # 恢复后能正常停
    rc = tc.stop_daemon()
    gone1 = False
    for _ in range(50):
        if child1.poll() is not None:
            gone1 = True
            break
        time.sleep(0.1)
    check("恢复后正常停止 rc=0", rc == 0, "rc=%d" % rc)
    check("恢复后进程退出", gone1, "rc=%s" % child1.poll())

# ------------------------------------------------ 旧格式 / 非法 pid 记录
print("== pid 记录格式 ==")
check("created 校验：正数通过", tc._valid_created(1700000000.0))
check("created 校验：0 拒绝", not tc._valid_created(0))
check("created 校验：0.0 拒绝", not tc._valid_created(0.0))
check("created 校验：负数拒绝", not tc._valid_created(-5))
check("created 校验：None 拒绝", not tc._valid_created(None))
check("created 校验：字符串拒绝", not tc._valid_created("1700000000"))
check("created 校验：NaN 拒绝", not tc._valid_created(float("nan")))
check("created 校验：inf 拒绝", not tc._valid_created(float("inf")))
check("created 校验：bool 拒绝", not tc._valid_created(True))

childF = spawn(["typecount.py", "--headless"])
pidF = None
for _ in range(50):
    time.sleep(0.2)
    r = tc.read_pid_record()
    if r["state"] == tc.PID_OK and tc._process_created_epoch(r["pid"]) is not None:
        pidF = r["pid"]
        break
check("旧格式用例子进程起来", pidF is not None, str(pidF))

if pidF:
    good_created = tc._process_created_epoch(pidF)
    with open(tc.PID_FILE, "r", encoding="ascii") as f:
        body = [x for x in f.read().splitlines() if x.strip()]
    check("新格式写两行", len(body) == 2, str(body))
    check("新格式创建时间正数", float(body[1]) > 0)

    def write_pid(body_text):
        with open(tc.PID_FILE, "w", encoding="ascii") as f:
            f.write(body_text)

    # 旧格式：只有一行 pid
    write_pid("%d" % pidF)
    r = tc.read_pid_record()
    check("旧格式→state=legacy", r["state"] == tc.PID_LEGACY, r["state"])
    check("旧格式→created=None", r["created"] is None, str(r["created"]))
    rc = tc.stop_daemon()
    check("旧格式拒绝停止 rc=1", rc == 1, "rc=%d" % rc)
    check("旧格式保留pid文件", os.path.exists(tc.PID_FILE))
    check("旧格式进程仍在", tc._process_created_epoch(pidF) is not None)
    check("旧格式写日志", "旧格式" in read_log())

    # 创建时间为 0
    write_pid("%d\n0" % pidF)
    r = tc.read_pid_record()
    check("created=0→state=invalid", r["state"] == tc.PID_INVALID, r["state"])
    rc = tc.stop_daemon()
    check("created=0 拒绝停止 rc=1", rc == 1, "rc=%d" % rc)
    check("created=0 保留pid文件", os.path.exists(tc.PID_FILE))
    check("created=0 进程仍在", tc._process_created_epoch(pidF) is not None)
    check("created=0 写日志", "创建时间非法" in read_log())

    # 创建时间非法
    write_pid("%d\nabc" % pidF)
    r = tc.read_pid_record()
    check("created乱码→state=invalid", r["state"] == tc.PID_INVALID, r["state"])
    rc = tc.stop_daemon()
    check("created乱码 拒绝停止 rc=1", rc == 1, "rc=%d" % rc)
    check("created乱码 进程仍在", tc._process_created_epoch(pidF) is not None)

    # 创建时间负数
    write_pid("%d\n-7" % pidF)
    r = tc.read_pid_record()
    check("created负数→state=invalid", r["state"] == tc.PID_INVALID, r["state"])

    # pid 本身不合法
    write_pid("abc\n123")
    r = tc.read_pid_record()
    check("pid乱码→state=invalid", r["state"] == tc.PID_INVALID, r["state"])

    # 正常新格式：真的停掉
    write_pid("%d\n%d" % (pidF, int(good_created)))
    r = tc.read_pid_record()
    check("正常新格式→state=ok", r["state"] == tc.PID_OK, r["state"])
    rc = tc.stop_daemon()
    goneF = False
    for _ in range(50):
        if childF.poll() is not None:
            goneF = True
            break
        time.sleep(0.1)
    check("正常新格式停止 rc=0", rc == 0, "rc=%d" % rc)
    check("正常新格式进程退出", goneF, "rc=%s" % childF.poll())
    check("正常新格式清pid文件", not os.path.exists(tc.PID_FILE))

    # 旧格式 + 进程已经不存在：残留记录可以清
    free_pid2 = None
    for cand in range(61000, 60000, -1):
        h, err = tc._open_daemon(cand)
        if h:
            tc.kernel32.CloseHandle(h)
        elif err == tc.ERROR_INVALID_PARAMETER:
            free_pid2 = cand
            break
    if free_pid2:
        write_pid("%d" % free_pid2)
        rc = tc.stop_daemon()
        check("旧格式+进程已空→rc=0", rc == 0, "rc=%d" % rc)
        check("旧格式+进程已空→清记录", not os.path.exists(tc.PID_FILE))
    else:
        check("旧格式+进程已空 用例跳过", True)

    # 完全读不到记录
    if os.path.exists(tc.PID_FILE):
        os.remove(tc.PID_FILE)
    r = tc.read_pid_record()
    check("无文件→state=missing", r["state"] == tc.PID_MISSING, r["state"])
    rc = tc.stop_daemon()
    check("无文件→rc=0", rc == 0, "rc=%d" % rc)

# ------------------------------------------------ 损坏 pid 文件：不许抛异常、不许误杀
print("== 损坏 pid 文件 ==")
childG = spawn(["typecount.py", "--headless"])
pidG = None
for _ in range(50):
    time.sleep(0.2)
    r = tc.read_pid_record()
    if r["state"] == tc.PID_OK and tc._process_created_epoch(r["pid"]) is not None:
        pidG = r["pid"]
        break
check("损坏用例守护进程起来", pidG is not None, str(pidG))


def write_raw(body_text, mode="w"):
    with open(tc.PID_FILE, mode, encoding="ascii") as f:
        f.write(body_text)


def call_stop():
    """调用 stop_daemon，返回 (rc, 是否抛异常)。"""
    try:
        return tc.stop_daemon(), False
    except Exception as e:                                  # noqa: BLE001
        return e, True


def alive(p):
    return tc._process_created_epoch(p) is not None


if pidG:
    good_g = tc._process_created_epoch(pidG)

    # 1. 空文件
    write_raw("")
    r = tc.read_pid_record()
    check("空文件→invalid", r["state"] == tc.PID_INVALID, r["state"])
    check("空文件→pid=None", r["pid"] is None, str(r["pid"]))
    rc, raised = call_stop()
    check("空文件→rc=2", rc == 2, "rc=%s" % rc)
    check("空文件→不抛异常", not raised, str(rc))
    check("空文件→记录保留", os.path.exists(tc.PID_FILE))
    check("空文件→守护进程仍活", alive(pidG))
    check("空文件→写日志", "记录损坏" in read_log())

    # 2. 第一行不是整数
    write_raw("abc\n123")
    r = tc.read_pid_record()
    check("乱码pid→invalid", r["state"] == tc.PID_INVALID and r["pid"] is None, r["state"])
    rc, raised = call_stop()
    check("乱码pid→rc=2", rc == 2, "rc=%s" % rc)
    check("乱码pid→不抛异常", not raised)
    check("乱码pid→记录保留", os.path.exists(tc.PID_FILE))
    check("乱码pid→守护进程仍活", alive(pidG))

    # 3. 负数 PID
    write_raw("-5\n123")
    r = tc.read_pid_record()
    check("负pid→invalid", r["state"] == tc.PID_INVALID and r["pid"] is None, r["state"])
    rc, raised = call_stop()
    check("负pid→rc=2", rc == 2, "rc=%s" % rc)
    check("负pid→守护进程仍活", alive(pidG))

    # 4. 第三行（不能静默忽略）
    write_raw("%d\n%d\n999" % (pidG, int(good_g)))
    r = tc.read_pid_record()
    check("第三行→invalid", r["state"] == tc.PID_INVALID, r["state"])
    rc, raised = call_stop()
    check("第三行→rc=1", rc == 1, "rc=%s" % rc)
    check("第三行→记录保留", os.path.exists(tc.PID_FILE))
    check("第三行→守护进程仍活", alive(pidG))
    check("第三行→写日志", "格式不合规" in read_log())

    # 5. 尾部多余空行
    write_raw("%d\n%d\n\n" % (pidG, int(good_g)))
    r = tc.read_pid_record()
    check("尾部空行→invalid", r["state"] == tc.PID_INVALID, r["state"])
    rc, raised = call_stop()
    check("尾部空行→rc=1", rc == 1, "rc=%s" % rc)
    check("尾部空行→守护进程仍活", alive(pidG))

    # 6. 中间空行
    write_raw("%d\n\n%d" % (pidG, int(good_g)))
    r = tc.read_pid_record()
    check("中间空行→invalid", r["state"] == tc.PID_INVALID, r["state"])
    rc, raised = call_stop()
    check("中间空行→守护进程仍活", alive(pidG))

    # 7. 非法字符
    write_raw("%d\n1e5" % pidG)
    check("科学计数→invalid", tc.read_pid_record()["state"] == tc.PID_INVALID)
    write_raw("%d %d\n%d" % (pidG, pidG, int(good_g)))
    check("空格分隔→invalid", tc.read_pid_record()["state"] == tc.PID_INVALID)

    # 8. 读取失败（拿一个目录占住 pid 文件位置，open 必失败）
    os.remove(tc.PID_FILE)
    os.makedirs(tc.PID_FILE)
    try:
        r = tc.read_pid_record()
        check("读取失败→invalid", r["state"] == tc.PID_INVALID and r["pid"] is None, r["state"])
        rc, raised = call_stop()
        check("读取失败→rc=2", rc == 2, "rc=%s" % rc)
        check("读取失败→不抛异常", not raised)
        check("读取失败→守护进程仍活", alive(pidG))
    finally:
        os.rmdir(tc.PID_FILE)

    # 9. 尾部单个换行是正常写法，必须判 ok
    write_raw("%d\n%d\n" % (pidG, int(good_g)))
    r = tc.read_pid_record()
    check("尾部单换行→ok", r["state"] == tc.PID_OK, r["state"])

    # 守护进程全程没被误杀，最后正常停掉
    check("损坏用例结束前进程仍活", alive(pidG))
    rc, raised = call_stop()
    goneG = False
    for _ in range(50):
        if childG.poll() is not None:
            goneG = True
            break
        time.sleep(0.1)
    check("恢复正常记录后停止 rc=0", rc == 0, "rc=%s" % rc)
    check("恢复正常记录后进程退出", goneG, "rc=%s" % childG.poll())

# ------------------------------------------------ 严格字节校验：空格 / 制表符 / 非 ASCII
print("== 严格字节校验 ==")
childH = spawn(["typecount.py", "--headless"])
pidH = None
for _ in range(50):
    time.sleep(0.2)
    r = tc.read_pid_record()
    if r["state"] == tc.PID_OK and tc._process_created_epoch(r["pid"]) is not None:
        pidH = r["pid"]
        break
check("字节用例守护进程起来", pidH is not None, str(pidH))


def write_bytes(body_bytes):
    with open(tc.PID_FILE, "wb") as f:
        f.write(body_bytes)


if pidH:
    good_h = int(tc._process_created_epoch(pidH))
    H = str(pidH)
    C = str(good_h)

    def log_size():
        return os.path.getsize(tc.LOG_FILE) if os.path.exists(tc.LOG_FILE) else 0

    def expect_invalid(name, body_bytes, want_rc):
        """损坏记录：解析必须 invalid、stop 返回 want_rc、不抛异常、不杀进程、留文件、写日志。"""
        write_bytes(body_bytes)
        r = tc.read_pid_record()
        ok_state = r["state"] == tc.PID_INVALID
        before = log_size()
        rc, raised = call_stop()
        grew = log_size() > before
        kept = os.path.exists(tc.PID_FILE)
        alive_now = alive(pidH)
        check(name + "→INVALID", ok_state, r["state"])
        check(name + "→rc=%d" % want_rc, rc == want_rc, "rc=%s" % rc)
        check(name + "→不抛异常", not raised)
        check(name + "→不改动进程", alive_now)
        check(name + "→记录保留", kept)
        check(name + "→日志有记录", grew)

    # PID 前有空格
    expect_invalid("pid前空格", (" %s\n%s" % (H, C)).encode(), 2)
    # PID 后有空格
    expect_invalid("pid后空格", ("%s \n%s" % (H, C)).encode(), 2)
    # PID 含制表符
    expect_invalid("pid含制表符", ("12\t%s\n%s" % (H, C)).encode(), 2)
    # 创建时间前后有空格
    expect_invalid("created前空格", ("%s\n %s" % (H, C)).encode(), 1)
    expect_invalid("created后空格", ("%s\n%s " % (H, C)).encode(), 1)
    # PID 中间夹非法字节（NUL）
    expect_invalid("pid夹NUL", (H[:1] + "\x00" + H[1:] + "\n" + C).encode(), 2)
    # 创建时间中间夹非法字节
    expect_invalid("created夹NUL", ("%s\n%s\x000" % (H, C)).encode(), 1)
    # 文件含非 ASCII 字节（0xFF 解码失败）
    expect_invalid("非ASCII字节", (H + "\n" + C).encode() + b"\xff", 2)
    # 非 ASCII 字节冒充数字（全角数字，UTF-8 编码后必然含高字节 → 直接 decode 失败）
    expect_invalid("全角数字", ("%s\n%s" % (H, "１２３")).encode("utf-8"), 2)

    # 正常格式必须能过
    write_bytes(("%s\r\n%s\r\n" % (H, C)).encode())
    check("CRLF 正常→ok", tc.read_pid_record()["state"] == tc.PID_OK)
    write_bytes(("%s\n%s\n" % (H, C)).encode())
    check("LF 正常→ok", tc.read_pid_record()["state"] == tc.PID_OK)
    check("LF 正常→pid对得上", tc.read_pid_record()["pid"] == pidH)
    check("LF 正常→created对得上", abs(tc.read_pid_record()["created"] - good_h) < 1)

    # 正常记录仍然是能停掉的（说明前面的损坏用例没有把守护进程弄死）
    check("字节用例结束前进程仍活", alive(pidH))
    rc, raised = call_stop()
    goneH = False
    for _ in range(50):
        if childH.poll() is not None:
            goneH = True
            break
        time.sleep(0.1)
    check("正常记录停止 rc=0", rc == 0, "rc=%s" % rc)
    check("正常记录进程退出", goneH, "rc=%s" % childH.poll())

# ------------------------------------------------ 数值范围与文件大小上限
print("== 范围与大小上限 ==")
childI = spawn(["typecount.py", "--headless"])
pidI = None
for _ in range(50):
    time.sleep(0.2)
    r = tc.read_pid_record()
    if r["state"] == tc.PID_OK and tc._process_created_epoch(r["pid"]) is not None:
        pidI = r["pid"]
        break
check("范围用例守护进程起来", pidI is not None, str(pidI))

if pidI:
    good_i = int(tc._process_created_epoch(pidI))

    def wb(body_bytes):
        with open(tc.PID_FILE, "wb") as f:
            f.write(body_bytes)

    def log_len():
        return os.path.getsize(tc.LOG_FILE) if os.path.exists(tc.LOG_FILE) else 0

    def expect_bad(name, body_bytes):
        wb(body_bytes)
        rec = tc.read_pid_record()
        before = log_len()
        rc, raised = call_stop()
        grew = log_len() > before
        check(name + "→INVALID", rec["state"] == tc.PID_INVALID, rec["state"])
        check(name + "→pid为None", rec["pid"] is None, str(rec["pid"]))
        check(name + "→rc=2", rc == 2, "rc=%s" % rc)
        check(name + "→不抛异常", not raised)
        check(name + "→不改动进程", alive(pidI))
        check(name + "→记录保留", os.path.exists(tc.PID_FILE))
        check(name + "→日志有记录", grew)

    # 边界内：4294967295（DWORD 最大值）应当解析成合法记录
    wb(("%d\n%d" % (4294967295, good_i)).encode())
    rec = tc.read_pid_record()
    check("pid=4294967295→ok", rec["state"] == tc.PID_OK, rec["state"])
    check("pid=4294967295→值正确", rec["pid"] == 4294967295, str(rec["pid"]))

    # 越界：4294967296
    expect_bad("pid=4294967296", ("%d\n%d" % (4294967296, good_i)).encode())

    # 11 位数字
    expect_bad("pid=11位", ("12345678901\n%d" % good_i).encode())

    # 4301 位数字：不能走到 int()，也不能慢
    t0 = time.time()
    expect_bad("pid=4301位", ("9" * 4301 + "\n%d" % good_i).encode())
    check("4301位→耗时<2秒", time.time() - t0 < 2.0, "%.2fs" % (time.time() - t0))

    # 文件超过 64 字节
    expect_bad("文件70字节", b"1" * 70)
    expect_bad("文件1MB", b"9" * (1024 * 1024))

    # 大量数字 + 异常内容组合
    expect_bad("组合异常", b"#\t" + b"9" * 200 + b"\x00\n" + b"7" * 200)

    # 正常记录仍要能解析
    wb(("%d\n%d" % (pidI, good_i)).encode())
    check("正常两行→ok", tc.read_pid_record()["state"] == tc.PID_OK)
    wb(("%d\r\n%d\r\n" % (pidI, good_i)).encode())
    check("CRLF→ok", tc.read_pid_record()["state"] == tc.PID_OK)
    wb(("%d\n%d\n" % (pidI, good_i)).encode())
    check("LF+末尾换行→ok", tc.read_pid_record()["state"] == tc.PID_OK)
    wb(("%d\n%d" % (pidI, good_i)).encode())
    check("无末尾换行→ok", tc.read_pid_record()["state"] == tc.PID_OK)

    check("范围用例结束前进程仍活", alive(pidI))
    rc, raised = call_stop()
    goneI = False
    for _ in range(50):
        if childI.poll() is not None:
            goneI = True
            break
        time.sleep(0.1)
    check("正常记录停止 rc=0", rc == 0, "rc=%s" % rc)
    check("正常记录进程退出", goneI, "rc=%s" % childI.poll())

# ------------------------------------------------ ACL：逐条核对每个账户
print("== ACL 已存在文件 ==")
if os.name == "nt":
    import re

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
    sid = (tc._current_user_sid() or "").lstrip("*").lower()
    user = os.environ.get("USERNAME", "").lower()
    host = os.environ.get("COMPUTERNAME", "").lower()

    # 只有「完整账户名」或「完整 SID」算命中，子串一律不认：
    # 否则 Administrators2 / SYSTEMX / 用户名后缀 这类相似账户会被误认。
    USER_FULL = {"%s\\%s" % (host, user), user}
    SYSTEM_EXACT = {"s-1-5-18", "nt authority\\system", "system"}
    ADMIN_EXACT = {"s-1-5-32-544", "builtin\\administrators", "administrators"}

    def acl_lines(path):
        r = subprocess.run([icacls, path], capture_output=True)
        return r.stdout.decode("gbk", "ignore")

    def parse_aces(text, path):
        """把 icacls 输出拆成 {账户: 权限}，续行也能对上。"""
        pairs = {}
        for line in text.splitlines():
            s = line.strip()
            if s.startswith(path):
                s = s[len(path):].strip()
            if ":(" not in s:
                continue
            left, right = s.rsplit(":(", 1)
            pairs[left.strip()] = right.rstrip(")").strip()
        return pairs

    def perms(r):
        """把 icacls 括号串拆成权限集合，如 "OI)(CI)(F" → {OI, CI, F}。"""
        return set(re.findall(r"([A-Z]+)\)", "(" + (r or "") + ")"))

    def account_of(kind, prin):
        """账户精确匹配：完整账户名或完整 SID，不做子串包含。"""
        norm = (prin or "").strip().lower()
        if not norm:
            return False
        if kind == "user":
            return norm in USER_FULL or (bool(sid) and norm == sid)
        if kind == "system":
            return norm in SYSTEM_EXACT
        if kind == "admin":
            return norm in ADMIN_EXACT
        return False

    def rights_of(pairs, kind):
        for prin, r in pairs.items():
            if account_of(kind, prin):
                return r
        return None

    def acl_verdict(text, path):
        """返回 {user/system/admin: 'F' 或 None}，供正反用例共用。"""
        pairs = parse_aces(text, path)
        return {k: rights_of(pairs, k) for k in ("user", "system", "admin")}

    def all_f(verdict):
        return all(v is not None and "F" in perms(v) for v in verdict.values())

    targets = [acl_dir] + [os.path.join(acl_dir, n)
                           for n in ("stats.json", "error.log", "daemon.pid")]
    real = {}
    for p in targets:
        text = acl_lines(p)
        name = os.path.basename(p) or "目录"
        real[p] = text
        inherited = [ln.strip() for ln in text.splitlines() if "(I)(" in ln]
        check("%s 无继承ACE" % name, inherited == [], "left=%d" % len(inherited))
        v = acl_verdict(text, p)
        check("%s 用户有F" % name, "F" in perms(v["user"]), str(v["user"]))
        check("%s SYSTEM有F" % name, "F" in perms(v["system"]), str(v["system"]))
        check("%s 管理员有F" % name, "F" in perms(v["admin"]), str(v["admin"]))
        check("%s 整体判定通过" % name, all_f(v))

    # ---- 反向用例：拿真实输出改一处，验证校验会失败
    sample = targets[1]                      # stats.json 的真实输出
    text = real[sample]
    lines = text.splitlines()

    def mutate(drop_kind=None, weaken_kind=None, weaken_right="(R)"):
        # 先掐掉行首的文件路径再判账户：路径里含用户名，直接整行匹配会把
        # 「BUILTIN\Administrators」那行误判成当前用户
        out = []
        for ln in lines:
            s = ln.strip()
            if s.startswith(sample):
                s = s[len(sample):].strip()
            kind = None
            if ":(" in s:
                prin = s.rsplit(":(", 1)[0].strip()
                kind = ("user" if account_of("user", prin)
                        else "system" if account_of("system", prin)
                        else "admin" if account_of("admin", prin) else None)
            if kind == drop_kind:
                continue
            if kind == weaken_kind:
                ln = re.sub(r"\(F\)", weaken_right, ln, count=1)
            out.append(ln)
        return "\n".join(out)

    check("反向：缺用户→失败", not all_f(acl_verdict(mutate(drop_kind="user"), sample)))
    check("反向：缺SYSTEM→失败", not all_f(acl_verdict(mutate(drop_kind="system"), sample)))
    check("反向：缺管理员→失败", not all_f(acl_verdict(mutate(drop_kind="admin"), sample)))
    check("反向：用户仅R→失败",
          not all_f(acl_verdict(mutate(weaken_kind="user"), sample)))
    check("反向：SYSTEM仅R→失败",
          not all_f(acl_verdict(mutate(weaken_kind="system"), sample)))
    check("反向：管理员仅R→失败",
          not all_f(acl_verdict(mutate(weaken_kind="admin"), sample)))

    # 权限不能串账户：用户有 F、管理员只有 R，判定必须失败且只失败在管理员
    v = acl_verdict(mutate(weaken_kind="admin"), sample)
    check("反向：不把用户的F算给管理员",
          "F" in perms(v["user"]) and "R" in perms(v["admin"]) and not all_f(v),
          "%s / %s" % (v["user"], v["admin"]))
    # 只有用户有 F，另外两方都缺：必须失败
    def principled(ln):
        s = ln.strip()
        if s.startswith(sample):
            s = s[len(sample):].strip()
        if ":(" not in s:
            return None
        return s.rsplit(":(", 1)[0].strip()

    two_missing = "\n".join([
        ln for ln in lines
        if not (account_of("system", principled(ln) or "")
                or account_of("admin", principled(ln) or ""))])
    v = acl_verdict(two_missing, sample)
    check("反向：只剩用户F→失败",
          "F" in perms(v["user"]) and not all_f(v),
          "%s/%s/%s" % (v["user"], v["system"], v["admin"]))
    # 正确配置必须通过（同一份真实输出）
    check("正向：真实输出通过", all_f(acl_verdict(real[sample], sample)))

    # ---- 相似账户名不得误匹配（精确匹配的核心价值）
    fake = "\n".join([
        "%s BUILTIN\\Administrators2:(F)" % sample,
        "        NT AUTHORITY\\SYSTEMX:(F)",
        "        %s\\%sX:(F)" % (host, user),
        "        S-1-5-32-5440:(F)",
    ])
    v = acl_verdict(fake, sample)
    check("相似名：Administrators2 不算管理员", v["admin"] is None, str(v["admin"]))
    check("相似名：SYSTEMX 不算 SYSTEM", v["system"] is None, str(v["system"]))
    check("相似名：用户名后缀 不算当前用户", v["user"] is None, str(v["user"]))
    check("相似名：整体判定失败", not all_f(v))

    # ---- SID 形式必须认（账户名解析不出来时的写法）
    sid_text = "\n".join([
        "%s S-1-5-32-544:(F)" % sample,
        "        S-1-5-18:(F)",
        "        %s:(F)" % sid.upper(),
    ])
    v = acl_verdict(sid_text, sample)
    check("SID：S-1-5-32-544 认管理员", "F" in perms(v["admin"]), str(v["admin"]))
    check("SID：S-1-5-18 认 SYSTEM", "F" in perms(v["system"]), str(v["system"]))
    check("SID：当前用户 SID 认用户", "F" in perms(v["user"]), str(v["user"]))
    check("SID：整体判定通过", all_f(v))

    # ---- 反向：相似名混在真实三方中间，不能因为「存在相似名」就判通过
    mixed = real[sample] + "\n        BUILTIN\\Administrators2:(F)"
    check("相似名混入不影响正确判定", all_f(acl_verdict(mixed, sample)))
else:
    check("ACL 用例仅 Windows", True)

kill_all()
shutil.rmtree(BASE, ignore_errors=True)

print()
bad = [n for n, ok in RESULTS if not ok]
print("TOTAL %d, FAIL %d" % (len(RESULTS), len(bad)))
print("RESULT: ALL EXPECTED" if not bad else "RESULT: FAILED " + ", ".join(bad))
sys.exit(0 if not bad else 1)