# -*- coding: utf-8 -*-
"""TypeCount v1.4.0 安全审查测试。

复跑方式（仓库根目录）：
    python tests/safety_test.py

九条，全部对着「安全审查报告」里列的风险点：
 1 schema-only      : 落盘只有 7 个固定字段，什么都没有键值/字符/扫描码
 2 no-network       : 源码里没有任何联网模块
 3 no-key-capture   : 源码里没有任何取字符/取扫描码/读窗口标题的 API
 4 log-rotation     : error.log 超过 1 MB 会滚成 .1，不会无限长大
 5 pid-identity     : pid 文件的创建时间能验；pid 复用时不会认成自己的进程
 6 acl-harden       : 数据目录权限能收成「当前用户 + SYSTEM + 管理员」，去掉继承
 7 startup-quote    : 自启快捷方式对含单引号/空格的路径安全，命令不拼接
 8 apps-off         : TYPECOUNT_NO_APPS=1 时完全不记前台程序名
 9 store-sanitize   : 被写坏/被塞私货的 stats.json 读回来只剩固定 schema
"""
import ast
import ctypes
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

import _tmpdir

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

BASE = _tmpdir.make("tc_safety")   # 本次独占目录，只删这一份（v1.4.6）
os.environ["TYPECOUNT_DIR"] = BASE
os.environ["TYPECOUNT_NO_ACL"] = "1"      # 本测试自己单独验 ACL，别在导入时就改

import typecount as tc  # noqa: E402

RESULTS = []
SRC = os.path.join(ROOT, "typecount.py")


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond)))
    print("%-18s : %s %s" % (name, "PASS" if cond else "FAIL", detail))


def src_text():
    with open(SRC, "r", encoding="utf-8") as f:
        return f.read()


# ---------------------------------------------------------------- 1
def case_schema_only():
    tc.LISTENER.set(tc.ST_LISTEN)
    for vk in (65, 66, 67, 8):
        tc.on_key(vk)
    store = tc.Store()
    tc.flush_once(store)
    with open(tc.DATA_FILE, "r", encoding="utf-8") as f:
        raw = f.read()
    data = json.loads(raw)
    day = list(data["days"].values())[0]
    want = {"keys", "backspace", "hourly", "apps", "active_seconds",
            "report_shown", "first_ts"}
    ok = set(day.keys()) == want and day["keys"] == 4 and day["backspace"] == 1
    # 文件里不能出现任何「键」「字符」语义的字段名
    banned = ("vk", "scan", "char", "keycode", "key_name", "window_title")
    ok = ok and not any(b in raw.lower() for b in banned)
    check("1 schema-only", ok, "fields=%s" % sorted(day.keys()))


# ---------------------------------------------------------------- 2
def case_no_network():
    tree = ast.parse(src_text())
    mods = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                mods.add(a.name.split(".")[0].lower())
        elif isinstance(node, ast.ImportFrom) and node.module:
            mods.add(node.module.split(".")[0].lower())
    bad = mods & {"socket", "urllib", "http", "requests", "ssl", "ftplib",
                  "smtplib", "xmlrpc", "telnetlib", "asyncio"}
    check("2 no-network", not bad, "imports=%s bad=%s" % (sorted(mods), sorted(bad)))


# ---------------------------------------------------------------- 3
def case_no_key_capture():
    text = src_text()
    banned = ["GetWindowText", "ToUnicode", "MapVirtualKey", "GetKeyboardState",
              "GetKeyNameText", "GetAsyncKeyState", "GetKeyboardLayout"]
    hits = [b for b in banned if b in text]
    # vkCode 最多三处：结构体声明 + 按下分支交给重复过滤器 + 松开分支清状态。
    # 三处都只是整数键码比较，不换字符、不查键盘布局（v1.5.1 起才有松开分支）
    uses = text.count("vkCode")
    ok = not hits and uses <= 3
    check("3 no-key-capture", ok, "hits=%s vkCode_uses=%d" % (hits, uses))


# ---------------------------------------------------------------- 4
def case_log_rotation():
    lf = os.path.join(BASE, "rot.log")
    old = tc.LOG_FILE
    tc.LOG_FILE = lf
    try:
        with open(lf, "w", encoding="utf-8") as f:
            f.write("x" * (tc.LOG_MAX_BYTES + 1024))
        tc.log_error("rotation check")
        rolled = os.path.exists(lf + ".1")
        small = os.path.getsize(lf) < 4096
        ok = rolled and small
    finally:
        tc.LOG_FILE = old
    check("4 log-rotation", ok, "rolled=%s new_size=%d" % (rolled, os.path.getsize(lf)))


# ---------------------------------------------------------------- 5
def case_pid_identity():
    tc._write_pid()
    pid, created = tc.read_pid_file()
    # 本测试进程的命令行里没有 typecount，v1.4.1 起必须判为「不是」
    no_cmd_rejected = not tc.pid_is_our_daemon(pid, created)
    # 命令行里带**本脚本真实路径**才算自己（真实进程覆盖见 security_fix_test）
    orig = tc._process_cmdline
    tc._process_cmdline = lambda p: 'pythonw.exe "%s"' % tc.OUR_SCRIPT
    try:
        mine = tc.pid_is_our_daemon(pid, created)
    finally:
        tc._process_cmdline = orig
    # 另一个目录下的同名脚本不是我们
    tc._process_cmdline = lambda p: 'python.exe "C:\\other\\typecount.py"'
    try:
        other_dir_rejected = not tc.pid_is_our_daemon(pid, created)
    finally:
        tc._process_cmdline = orig
    # 冒充：pid 对，创建时间错（模拟 pid 被复用）
    with open(tc.PID_FILE, "w", encoding="ascii") as f:
        f.write("%d\n%d" % (os.getpid(), int(time.time()) - 600))
    fake_pid, fake_created = tc.read_pid_file()
    impostor_rejected = not tc.pid_is_our_daemon(fake_pid, fake_created)
    # 不存在的 pid
    ghost = not tc.pid_is_our_daemon(9999999, int(time.time()))
    ok = (pid == os.getpid() and mine and no_cmd_rejected
          and other_dir_rejected and impostor_rejected and ghost)
    check("5 pid-identity", ok,
          "pid=%s cmdline_ok=%s no_cmdline=%s other_dir=%s impostor=%s ghost=%s"
          % (pid, mine, no_cmd_rejected, other_dir_rejected,
             impostor_rejected, ghost))


# ---------------------------------------------------------------- 6
def case_acl_harden():
    d = os.path.join(BASE, "acl_probe")
    os.makedirs(d, exist_ok=True)
    ok_h = tc.harden_data_dir(d)
    icacls = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                          "System32", "icacls.exe")
    out = subprocess.run([icacls, d], stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, timeout=20).stdout.decode("utf-8", "ignore")
    user = os.environ.get("USERNAME", "")
    sid = tc._current_user_sid()
    # icacls 默认显示账户名而不是 SID，两种都接受
    has_me = (bool(sid) and sid.lstrip("*") in out) or (bool(user) and user in out)
    leftovers = [x for x in ("CodexSandboxUsers", "Everyone", "Users:(I)") if x in out]
    ok = ok_h and has_me and not leftovers
    check("6 acl-harden", ok, "harden=%s has_me=%s leftovers=%s" % (ok_h, has_me, leftovers))


# ---------------------------------------------------------------- 7
def case_startup_quote():
    weird = os.path.join(BASE, "O'Brien 测试 目录")
    os.makedirs(weird, exist_ok=True)
    startup = os.path.join(BASE, "StartupProbe")
    lnk = tc.install_startup(here=weird, startup_dir=startup)
    ok = os.path.exists(lnk) and os.path.getsize(lnk) > 0
    q = tc._ps_quote("C:\\a b\\O'Brien\\$x`y")
    ok_q = q == "'C:\\a b\\O''Brien\\$x`y'" and q.count("''") == 1
    check("7 startup-quote", ok and ok_q, "lnk=%s quoted=%s" % (ok, q))


# ---------------------------------------------------------------- 8
def case_apps_off():
    os.environ["TYPECOUNT_NO_APPS"] = "1"
    try:
        # 换个干净的数据文件，免得上一条用例留下的 apps 混进来
        for f in (tc.DATA_FILE, tc.DATA_FILE + ".tmp"):
            if os.path.exists(f):
                os.remove(f)
        with tc.PEND_LOCK:
            tc.PEND["apps"] = {}
            tc.PEND["keys"] = 0
            tc.PEND["backspace"] = 0
            tc.PEND["hourly"] = [0] * 24
            tc.PEND["touched"] = False
        tc.LISTENER.set(tc.ST_LISTEN)
        tc.on_key(65)
        store = tc.Store()
        tc.flush_once(store)
        day = store.day()
        ok = day["apps"] == {} and day["keys"] == 1
    finally:
        os.environ.pop("TYPECOUNT_NO_APPS", None)
    check("8 apps-off", ok, "apps=%s" % (day["apps"],))


class _noop(object):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


# ---------------------------------------------------------------- 9
def case_store_sanitize():
    junk = {"days": {
        "2026-13-40": {"keys": "很多", "apps": {"a": "x", "__hidden": 5},
                       "hourly": [1, 2, 3], "keylog": "hello"},
        "bad": "not a day",
        "2026-12-13": {"keys": 10, "backspace": -5, "hourly": list(range(24)),
                       "apps": {"Chrome": 7, "__x": 1}, "active_seconds": -3,
                       "report_shown": 1, "first_ts": 123},
    }, "extra": "should be dropped"}
    with open(tc.DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(junk, f)
    tc._DATA_DIR_READY[0] = True
    s = tc.Store()
    days = s.data["days"]
    d1 = days.get("2026-13-40", {})
    d2 = days.get("2026-12-13", {})
    # v1.4.1：不存在的日期整条丢弃（旧版只是把字段洗一遍）
    ok = ("bad" not in days
          and "2026-13-40" not in days
          and "extra" not in s.data
          and d1 == {}
          and d2.get("backspace", -1) == 0
          and d2.get("active_seconds") == 0.0
          and d2.get("apps") == {"Chrome": 7}
          and d2.get("first_ts") is None)
    check("9 store-sanitize", ok, "days=%s d1=%s" % (sorted(days), d1))


def main():
    case_schema_only()
    case_no_network()
    case_no_key_capture()
    case_log_rotation()
    case_pid_identity()
    case_acl_harden()
    case_startup_quote()
    case_apps_off()
    case_store_sanitize()

    failed = [n for n, ok in RESULTS if not ok]
    print("\n共 %d 条，失败 %d 条" % (len(RESULTS), len(failed)))
    print("RESULT: %s" % ("ALL EXPECTED" if not failed else "FAILED: " + ", ".join(failed)))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())