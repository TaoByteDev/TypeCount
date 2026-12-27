# -*- coding: utf-8 -*-
"""v1.4.4 第一轮安全整改的回归测试。

覆盖：M-1 跨会话单实例、M-2 钩子回调瘦身与健康监控、M-3 应用名开关+隐私告知、
M-4 版本号统一与 SHA-256 发布信息、L-1 tmp 符号链接、L-2 互斥量创建失败。

原则：断言按「必须成立」写，不因为环境差异放宽。确实需要系统能力（建符号链接）
的用例，单独报 SKIP，并在最后统计里明确显示，不混进 PASS。
"""
import ctypes
import json
import os
import shutil
import subprocess
import sys
import tempfile

import _tmpdir

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = _tmpdir.make("tc_sec_r1")     # 本次独占目录，只删这一份（v1.4.6）
os.environ["TYPECOUNT_DIR"] = BASE
os.environ["TYPECOUNT_NO_ACL"] = "1"
os.environ.pop("TYPECOUNT_NO_APPS", None)

sys.path.insert(0, ROOT)
import typecount as tc  # noqa: E402

RESULTS = []
SKIPS = []
PY = sys.executable


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond)))
    print("%-34s : %s %s" % (name, "PASS" if cond else "FAIL", detail))


def skip(name, why):
    SKIPS.append((name, why))
    print("%-34s : SKIP %s" % (name, why))


def read(path):
    with open(path, "r", encoding="utf-8-sig") as f:
        return f.read()


# ================================================================ M-4 版本统一
def case_versions():
    print("== M-4 版本号统一 ==")
    src = read(os.path.join(ROOT, "typecount.py"))
    ver = tc.VERSION
    iss = read(os.path.join(ROOT, "packaging", "installer.iss"))
    vi = read(os.path.join(ROOT, "packaging", "version_info.txt"))
    build = read(os.path.join(ROOT, "packaging", "build.ps1"))
    verify = read(os.path.join(ROOT, "packaging", "verify.ps1"))

    check("version-python-nonempty", bool(ver) and ver.count(".") == 2, ver)
    import re
    m = re.search(r'#define MyAppVersion "([^"]+)"', iss)
    check("version-installer-match", bool(m) and m.group(1) == ver,
          m.group(1) if m else "not found")
    m2 = re.search(r"ProductVersion', u'([^']+)'", vi)
    check("version-versioninfo-match", bool(m2) and m2.group(1) == ver,
          m2.group(1) if m2 else "not found")
    want = ",".join((ver.split(".") + ["0"] * 4)[:4])
    m3 = re.search(r"filevers=\(([0-9, ]+)\)", vi)
    got = (m3.group(1).replace(" ", "") if m3 else "")
    check("version-filevers-match", got == want, "%s vs %s" % (got, want))
    check("version-source-has-v144", 'VERSION = "%s"' % ver in src, ver)

    check("build-guards-version", "VERSION-CONSISTENT" in build and
          "版本不一致" in build)
    check("build-emits-sha256", ".sha256" in build and "SHA256SUMS.txt" in build)
    check("verify-checks-sha256", "T2 安装包 SHA-256 一致性" in verify)


# ================================================================ M-1 单实例
def _run_child_lock():
    code = (
        "import os,sys;"
        "os.environ['TYPECOUNT_DIR']=sys.argv[1];"
        "os.environ['TYPECOUNT_NO_ACL']='1';"
        "sys.path.insert(0,sys.argv[2]);"
        "import typecount as tc;"
        "print('LOCKED' if tc._acquire_instance_lock() else 'BLOCKED')"
    )
    r = subprocess.run([PY, "-c", code, BASE, ROOT],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    return (r.stdout.decode("utf-8", "ignore").strip(),
            r.stderr.decode("utf-8", "ignore").strip())


def case_single_instance():
    print("== M-1 跨会话单实例（文件锁） ==")
    tc._release_mutex()
    tc.INSTANCE_LOCK[0] = None

    first = tc._acquire_instance_lock()
    check("lock-first-acquired", bool(first), str(tc.INSTANCE_LOCK[0]))
    second = tc._acquire_instance_lock()          # 同进程再开一次也必须失败
    check("lock-second-denied", second is False, str(second))

    out, err = _run_child_lock()
    check("lock-cross-process-denied", out == "BLOCKED", "out=%s err=%s" % (out, err[-120:]))

    tc._release_instance_lock()
    check("lock-released", tc.INSTANCE_LOCK[0] is None)
    out2, err2 = _run_child_lock()
    check("lock-after-release-acquired", out2 == "LOCKED", "out=%s err=%s" % (out2, err2[-120:]))

    # 守卫本身：同会话第二次必须是 None，且原因可区分
    tc._release_mutex()
    tc.INSTANCE_LOCK[0] = None
    h1 = tc.single_instance_guard()
    check("guard-first-ok", bool(h1))
    h2 = tc.single_instance_guard()
    check("guard-second-none", h2 is None, str(h2))
    check("guard-reason-same-session", tc.INSTANCE_FAIL_REASON[0] == "same-session",
          tc.INSTANCE_FAIL_REASON[0])
    tc._release_mutex()
    h3 = tc.single_instance_guard()
    check("guard-reacquire", bool(h3))
    tc._release_mutex()
    # 数据目录里必须真的落了锁文件（不是靠运气）
    check("lock-file-exists", os.path.exists(tc.INSTANCE_LOCK_FILE),
          tc.INSTANCE_LOCK_FILE)


# ================================================================ L-2 互斥量失败
class _FakeKernel(object):
    """只实现守卫用到的那三个入口，模拟 CreateMutexW / CreateFileW 的失败分支。"""

    def __init__(self, mutex_handle, file_handle):
        self.mutex_handle = mutex_handle
        self.file_handle = file_handle
        self.closed = []

    def CreateMutexW(self, *a):
        return self.mutex_handle

    def CreateFileW(self, *a):
        return self.file_handle

    def CloseHandle(self, h):
        self.closed.append(h)
        return 1


def case_mutex_failure():
    print("== L-2 CreateMutexW 失败 ==")
    real = tc.kernel32
    tc._release_mutex()
    tc.INSTANCE_LOCK[0] = None
    try:
        # 互斥量建不出来、锁文件能拿到：必须继续跑，但原因要有记录
        tc.kernel32 = _FakeKernel(0, 0x1234)
        got = tc.single_instance_guard()
        check("mutex-fail-lock-ok-starts", bool(got), str(got))
        check("mutex-fail-lock-ok-no-reason", tc.INSTANCE_FAIL_REASON[0] == "",
              tc.INSTANCE_FAIL_REASON[0])
        log = read(tc.LOG_FILE) if os.path.exists(tc.LOG_FILE) else ""
        check("mutex-fail-logged", "CreateMutexW 失败" in log)

        # 两个都拿不到：必须拒绝启动，不能假装正常
        tc._release_mutex()
        tc.INSTANCE_LOCK[0] = None
        bad = _FakeKernel(0, tc.INVALID_HANDLE_VALUE)
        tc.kernel32 = bad
        got2 = tc.single_instance_guard()
        check("mutex-and-lock-fail-refuses", got2 is None, str(got2))
        check("mutex-and-lock-fail-reason",
              tc.INSTANCE_FAIL_REASON[0] == "other-session",
              tc.INSTANCE_FAIL_REASON[0])
    finally:
        tc.kernel32 = real
        tc._release_mutex()
        tc.INSTANCE_LOCK[0] = None


# ================================================================ M-2 钩子回调
def _reset_runtime():
    with tc.LISTENER.lock:
        tc.LISTENER.state = tc.ST_LISTEN
        tc.LISTENER.dropped = tc.LISTENER.rejected = 0
    with tc.PEND_LOCK:
        tc.PEND["keys"] = 0
        tc.PEND["backspace"] = 0
        tc.PEND["hourly"] = [0] * 24
        tc.PEND["apps"] = {}
        tc.PEND["touched"] = False
    while True:
        try:
            tc.RESOLVE_QUEUE.get_nowait()
        except Exception:
            break
    tc.APP_LABELS.clear()
    tc.FG_HWND[0] = 0
    tc._SETTINGS_CACHE[0] = dict(tc.DEFAULT_SETTINGS)
    os.environ.pop("TYPECOUNT_NO_APPS", None)


def case_hook_callback():
    print("== M-2 钩子回调不再解析进程 / 不再写盘 ==")
    _reset_runtime()
    tc.HOOK_EXC[0] = 0
    tc.HOOK_EXC_DIRTY[0] = 0
    real_log = tc.log_error
    real_on_key = tc.on_key
    real_resolve = tc._resolve_app

    called = {"log": 0, "resolve": 0}

    def boom_log(*a, **k):
        called["log"] += 1
        raise AssertionError("回调里不许写日志")

    def boom_on_key(vk):
        raise RuntimeError("模拟回调内部异常")

    def boom_resolve(hwnd):
        called["resolve"] += 1
        raise AssertionError("回调里不许解析进程名")

    kb = tc.KBDLLHOOKSTRUCT()
    kb.vkCode = 65
    p = ctypes.cast(ctypes.byref(kb), ctypes.c_void_p).value
    log_before = os.path.getsize(tc.LOG_FILE) if os.path.exists(tc.LOG_FILE) else -1

    try:
        tc.log_error = boom_log
        tc.on_key = boom_on_key
        try:
            tc._hook_proc(0, tc.WM_KEYDOWN, p)
            raised = False
        except Exception:
            raised = True
        check("hook-callback-swallows", not raised)
        check("hook-exc-counted", tc.HOOK_EXC[0] == 1, str(tc.HOOK_EXC[0]))
        check("hook-exc-marked-dirty", tc.HOOK_EXC_DIRTY[0] == 1,
              str(tc.HOOK_EXC_DIRTY[0]))
        check("hook-no-log-in-callback", called["log"] == 0, str(called["log"]))
        log_after = os.path.getsize(tc.LOG_FILE) if os.path.exists(tc.LOG_FILE) else -1
        check("hook-callback-no-disk-io", log_after == log_before,
              "before=%s after=%s" % (log_before, log_after))

        tc.on_key = real_on_key
        tc._resolve_app = boom_resolve
        try:
            tc.on_key(65)
            raised2 = False
        except Exception:
            raised2 = True
        check("on_key-no-resolve", (not raised2) and called["resolve"] == 0,
              "raised=%s resolve=%s" % (raised2, called["resolve"]))
        check("on_key-enqueued", tc.RESOLVE_QUEUE.qsize() >= 1,
              str(tc.RESOLVE_QUEUE.qsize()))

        # 解析线程那条路仍然要能出结果
        tc._resolve_app = lambda hwnd: "chrome"
        label = tc.resolve_pending_one(timeout=0.5)
        check("resolver-produces-label", label == "chrome", str(label))
        check("resolver-caches-label", tc.APP_LABELS.get(tc.FG_HWND[0]) == "chrome",
              str(tc.APP_LABELS))
        tc.on_key(66)
        with tc.PEND_LOCK:
            apps = dict(tc.PEND["apps"])
        check("app-counted-after-resolve", apps.get("chrome") == 1, str(apps))

        # 关掉开关后：连队列都不该再进新窗口
        tc._SETTINGS_CACHE[0]["collect_apps"] = False
        tc.FG_HWND[0] = 0
        while True:
            try:
                tc.RESOLVE_QUEUE.get_nowait()
            except Exception:
                break
        tc.on_key(67)
        check("apps-off-no-enqueue", tc.RESOLVE_QUEUE.qsize() == 0,
              str(tc.RESOLVE_QUEUE.qsize()))
    finally:
        tc.log_error = real_log
        tc.on_key = real_on_key
        tc._resolve_app = real_resolve

    # 日志由非回调线程补写
    tc.HOOK_EXC_DIRTY[0] = 1
    ok = tc.drain_hook_exc_log()
    log = read(tc.LOG_FILE) if os.path.exists(tc.LOG_FILE) else ""
    check("drain-writes-log", ok and "钩子回调异常" in log)
    check("drain-clears-flag", tc.HOOK_EXC_DIRTY[0] == 0)


def case_hook_health():
    print("== M-2 监听异常检测 ==")
    now = 10000.0
    # 系统没输入：不动
    check("decide-no-input", tc.decide_hook_action(
        now, now - 999, 10, 10, 500, 500, -1e9) == "none")
    # 最近有键：不动
    check("decide-recent-key", tc.decide_hook_action(
        now, now - 5, 10, 10, 900, 500, -1e9) == "none")
    # 计数在涨：不动
    check("decide-counter-moving", tc.decide_hook_action(
        now, now - 999, 11, 10, 900, 500, -1e9) == "none")
    # 冷却期内：不动
    check("decide-cooldown", tc.decide_hook_action(
        now, now - 999, 10, 10, 900, 500, now - 10) == "none")
    # 系统有输入、我们没计数、过了冷却：重装（冷却长度跟着常量走，v1.5.2 起是 30 分钟）
    check("decide-rehook", tc.decide_hook_action(
        now, now - 999, 10, 10, 900, 500,
        now - tc.HOOK_REHOOK_COOLDOWN - 1) == "rehook")

    # 心跳判定：给一个不存在的线程号，两 ping 都失败 → 判死并回调
    _reset_runtime()
    real_tid = tc.PUMP_TID[0]
    real_cb = tc.HEALTH_ON_DEAD[0]
    hits = []
    tc.HEALTH_STATE["last_action"] = -1e9
    tc.HEALTH_STATE["input_tick"] = None
    tc.KEY_MONO[0] = now - 1
    try:
        tc.PUMP_TID[0] = 999999          # 不存在的线程：PostThreadMessageW 必失败
        tc.HEALTH_ON_DEAD[0] = lambda: hits.append(1)
        action = tc.health_tick(now)
        check("health-detects-dead-pump", action == "pump-dead", action)
        check("health-calls-restart-cb", len(hits) >= 1, str(hits))
    finally:
        tc.PUMP_TID[0] = real_tid
        tc.HEALTH_ON_DEAD[0] = real_cb
        tc.HEALTH_STATE["last_action"] = -1e9


# ================================================================ M-3 隐私开关
def case_privacy_switch():
    print("== M-3 应用名开关 + 首次告知 ==")
    for f in (tc.SETTINGS_FILE, tc.SETTINGS_FILE + ".tmp"):
        try:
            os.remove(f)
        except OSError:
            pass
    tc.load_settings(force=True)

    check("settings-default-on", tc.apps_enabled() is True)
    check("notice-pending-first-run", tc.privacy_notice_pending() is True)

    check("settings-save-off", tc.save_settings({"collect_apps": False}) is True)
    check("settings-off-takes-effect", tc.apps_enabled() is False)
    tc.load_settings(force=True)
    check("settings-off-persisted", tc.apps_enabled() is False)

    # 环境变量仍然能一票否决
    tc.save_settings({"collect_apps": True})
    os.environ["TYPECOUNT_NO_APPS"] = "1"
    check("env-overrides-on", tc.apps_enabled() is False)
    os.environ.pop("TYPECOUNT_NO_APPS", None)

    check("notice-ack", tc.ack_privacy_notice() is True)
    check("notice-not-pending-after-ack", tc.privacy_notice_pending() is False)
    tc.load_settings(force=True)
    check("notice-ack-persisted", tc.privacy_notice_pending() is False)

    # 损坏的设置文件不能让程序起不来
    with open(tc.SETTINGS_FILE, "w", encoding="utf-8") as f:
        f.write("{ not json")
    tc.load_settings(force=True)
    check("settings-corrupt-fallback", tc.apps_enabled() is True)

    # 结构测试：界面必须真有开关、首次告知必须挂在界面显示路径上
    src = read(os.path.join(ROOT, "typecount.py"))
    check("ui-has-checkbox", "记录前台程序名" in src and "apps_chk" in src)
    check("ui-notice-hooked", "maybe_show_privacy_notice" in src and
          "PRIVACY_NOTICE_TEXT" in src)
    check("notice-text-no-promises", "不记录" in src and "不联网" in src)

    # 关掉开关后 on_key 不再新增程序名（统计本身不受影响）
    _reset_runtime()
    tc._SETTINGS_CACHE[0]["collect_apps"] = False
    tc.on_key(65)
    with tc.PEND_LOCK:
        check("apps-off-no-record", tc.PEND["apps"] == {}, str(tc.PEND["apps"]))
        check("apps-off-still-counts", tc.PEND["keys"] == 1, str(tc.PEND["keys"]))


# ================================================================ 数据兼容
def case_backward_compat():
    print("== 向后兼容 ==")
    old = {"days": {"2026-12-01": {"keys": 5, "backspace": 1, "hourly": [0] * 24,
                                   "apps": {"Chrome": 2}, "active_seconds": 1.5,
                                   "report_shown": False, "first_ts": None}}}
    with open(tc.DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(old, f)
    s = tc.Store()
    day = s.day("2026-12-01")
    check("old-stats-loads", day["keys"] == 5 and day["apps"] == {"Chrome": 2},
          str(day["apps"]))
    check("old-schema-unchanged",
          set(day.keys()) == {"keys", "backspace", "hourly", "apps",
                              "active_seconds", "report_shown", "first_ts"},
          str(sorted(day.keys())))
    on_disk = json.loads(read(tc.DATA_FILE))
    check("disk-format-unchanged", set(on_disk.keys()) == {"days"},
          str(sorted(on_disk.keys())))
    check("settings-separate-file", os.path.basename(tc.SETTINGS_FILE) == "settings.json")


# ================================================================ L-1 符号链接
def _make_junction(link, target):
    """用 PowerShell 的 New-Item -ItemType Junction 建目录联接（不需要管理员）。

    cmd.exe / mklink 在这台机器上不可用，改成直接调 powershell，仍然只依赖
    系统自带能力，不引入第三方组件。
    """
    ps = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                      "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    if not os.path.exists(ps):
        return False, "powershell.exe 不存在"
    cmd = ("New-Item -ItemType Junction -Path '%s' -Target '%s' -Force | Out-Null"
           % (link.replace("'", "''"), target.replace("'", "''")))
    try:
        r = subprocess.run([ps, "-NoProfile", "-NonInteractive", "-Command", cmd],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    except Exception as e:
        return False, repr(e)
    ok = os.path.isdir(link) and os.path.islink(link) or os.path.isdir(link)
    return (r.returncode == 0 and ok,
            r.stderr.decode("utf-8", "ignore").strip()[:80])


def case_tmp_symlink():
    print("== L-1 tmp 符号链接 / 目录联接 ==")
    work = os.path.join(BASE, "tmp_link")
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work, exist_ok=True)
    victim_dir = os.path.join(work, "victim")
    os.makedirs(victim_dir, exist_ok=True)
    victim_file = os.path.join(victim_dir, "keep.txt")
    with open(victim_file, "w", encoding="utf-8") as f:
        f.write("do not touch")

    # 1) 普通残留文件：必须先被清掉，不能顺手往里追加
    leftover = os.path.join(work, "leftover.tmp")
    with open(leftover, "w", encoding="utf-8") as f:
        f.write("stale")
    check("tmp-plain-removed", tc._clear_tmp(leftover) is True and
          not os.path.exists(leftover))

    # 2) 目录联接（junction）：指向 victim 目录。写穿就会覆盖 keep.txt
    junction = os.path.join(work, "link.tmp")
    made, why = _make_junction(junction, victim_dir)
    check("tmp-junction-created", made, why)
    if made:
        ok = tc._clear_tmp(junction)
        check("tmp-junction-removed", ok and not os.path.exists(junction),
              "ok=%s exists=%s" % (ok, os.path.exists(junction)))
        with open(victim_file, encoding="utf-8") as f:
            check("tmp-junction-no-writethrough", f.read() == "do not touch")

        # 3) 真正走一遍 save()：tmp 位置被联接占着也要正常落盘，且目标不被改
        real_file = tc.DATA_FILE
        real_log = tc.LOG_FILE
        try:
            tc.DATA_FILE = os.path.join(work, "stats.json")
            tc.LOG_FILE = os.path.join(work, "error.log")
            link = tc.DATA_FILE + ".tmp"
            made2, why2 = _make_junction(link, victim_dir)
            check("save-tmp-junction-created", made2, why2)
            if made2:
                s = tc.Store()
                with s.lock:
                    s.day()["keys"] = 3
                    saved = s.save()
                check("save-with-junction-tmp", saved is True, str(saved))
                with open(victim_file, encoding="utf-8") as f:
                    check("save-junction-no-writethrough", f.read() == "do not touch")
                written = json.loads(read(tc.DATA_FILE))
                check("save-junction-data-ok",
                      sum(d["keys"] for d in written["days"].values()) == 3)
        finally:
            tc.DATA_FILE = real_file
            tc.LOG_FILE = real_log
    else:
        skip("tmp-junction-removed", why)
        skip("tmp-junction-no-writethrough", why)
        skip("save-with-junction-tmp", why)

    # 4) 非空普通目录占着 tmp 位置：必须拒绝落盘，而不是把里面的东西删掉
    real_file = tc.DATA_FILE
    real_log = tc.LOG_FILE
    try:
        tc.DATA_FILE = os.path.join(work, "stats2.json")
        tc.LOG_FILE = os.path.join(work, "error2.log")
        blocked = tc.DATA_FILE + ".tmp"
        os.makedirs(blocked, exist_ok=True)
        inner = os.path.join(blocked, "inner.txt")
        with open(inner, "w", encoding="utf-8") as f:
            f.write("inner")
        s2 = tc.Store()
        with s2.lock:
            s2.day()["keys"] = 1
            saved2 = s2.save()
        check("save-blocked-by-dir-tmp", saved2 is False, str(saved2))
        with open(inner, encoding="utf-8") as f:
            check("save-dir-tmp-inner-intact", f.read() == "inner")
    finally:
        tc.DATA_FILE = real_file
        tc.LOG_FILE = real_log
    shutil.rmtree(work, ignore_errors=True)


# ================================================================ 收尾
def main():
    case_versions()
    case_single_instance()
    case_mutex_failure()
    case_hook_callback()
    case_hook_health()
    case_privacy_switch()
    case_backward_compat()
    case_tmp_symlink()

    bad = [r for r in RESULTS if not r[1]]
    print("")
    print("共 %d 条，失败 %d 条，跳过 %d 条" % (len(RESULTS), len(bad), len(SKIPS)))
    if SKIPS:
        for n, w in SKIPS:
            print("  SKIP %s：%s" % (n, w))
    print("RESULT: " + ("ALL EXPECTED" if not bad else "FAILURES: " +
                        ", ".join(r[0] for r in bad)))
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())