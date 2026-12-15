# -*- coding: utf-8 -*-
"""v1.4.5 第二轮安全整改的回归测试。

覆盖：
  1. 构建关卡必须包含 security_r1_test / security_r2_test，失败必须挡住打包；
     打包日志文件名必须跟真实版本走，不许再写死 v1.4.1。
  2. 健康检测的边界：32 位 tick 回绕、只有鼠标输入、取不到 tick、冷却期、连续确认。
  3. 钩子重装生命周期：旧钩子摘不掉不许装新钩（防双钩重复计数）、
     并发重装串行且各拿各的结果、pump 退出时挂起的重装立刻失败、
     收尾阶段拒绝一切 start/restart/rehook。
  4. 单实例文件锁异常路径：句柄无效、重复调用、重复释放、失败时不动别人的锁。
  5. settings.json：写坏回滚 .bak、双坏按隐私关闭、保存失败不动旧文件、
     环境变量覆盖、重启后仍然生效。

原则：断言按「必须成立」写。确实依赖系统能力才成立的用例单独 SKIP 并计数，
不混进 PASS。这里不安装真实键盘钩子，只替换 user32/kernel32 的对应入口。
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

import _tmpdir

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = _tmpdir.make("tc_sec_r2")     # 本次独占目录，只删这一份（v1.4.6）
os.environ["TYPECOUNT_DIR"] = BASE
os.environ["TYPECOUNT_NO_ACL"] = "1"
os.environ.pop("TYPECOUNT_NO_APPS", None)

sys.path.insert(0, ROOT)
import typecount as tc  # noqa: E402

RESULTS = []
SKIPS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond)))
    print("%-38s : %s %s" % (name, "PASS" if cond else "FAIL", detail))


def skip(name, why):
    SKIPS.append((name, why))
    print("%-38s : SKIP %s" % (name, why))


def read(path):
    with open(path, "r", encoding="utf-8-sig") as f:
        return f.read()


# ================================================================ 1. 构建关卡
def case_build_gate():
    print("== 构建测试清单 / 打包日志版本 ==")
    build = read(os.path.join(ROOT, "packaging", "build.ps1"))

    check("build-includes-security-r1", "security_r1_test" in build)
    check("build-includes-security-r2", "security_r2_test" in build)
    check("build-blocks-on-failure", "测试未通过，停止打包" in build)
    # 失败必须发生在打包之前：throw 的行号要早于 PyInstaller 调用
    idx_throw = build.find("测试未通过，停止打包")
    idx_pyinstaller = build.find("PyInstaller 打包")
    check("build-fail-before-pyinstaller",
          0 < idx_throw < idx_pyinstaller, "%s < %s" % (idx_throw, idx_pyinstaller))
    check("build-no-hardcoded-log-version", "打包日志-v1.4" not in build)
    check("build-log-uses-version-var", '打包日志-v" + $ver' in build)
    check("build-version-parse-before-log",
          build.find('VERSION = "([^"]+)"') < build.find('打包日志-v" + $ver'))

    # 版本三处一致
    iss = read(os.path.join(ROOT, "packaging", "installer.iss"))
    vi = read(os.path.join(ROOT, "packaging", "version_info.txt"))
    m = re.search(r'#define MyAppVersion "([^"]+)"', iss)
    check("version-installer-match", bool(m) and m.group(1) == tc.VERSION,
          m.group(1) if m else "not found")
    m2 = re.search(r"ProductVersion', u'([^']+)'", vi)
    check("version-versioninfo-match", bool(m2) and m2.group(1) == tc.VERSION,
          m2.group(1) if m2 else "not found")
    want = ",".join((tc.VERSION.split(".") + ["0"] * 4)[:4])
    m3 = re.search(r"filevers=\(([0-9, ]+)\)", vi)
    got = (m3.group(1).replace(" ", "") if m3 else "")
    check("version-filevers-match", got == want, "%s vs %s" % (got, want))
    # iss 必须保 BOM，否则中文串在 Inno Setup 里会乱码
    with open(os.path.join(ROOT, "packaging", "installer.iss"), "rb") as f:
        check("iss-keeps-bom", f.read(3) == b"\xef\xbb\xbf")


# ================================================================ 2. 健康判定
def case_decide_hook():
    print("== 健康判定（含 tick 回绕 / 鼠标-only） ==")
    now = 10000.0
    stall = tc.HOOK_STALL_SEC
    far = now - stall - 10          # 早就超过 stall 没收到键
    cool = now - tc.HOOK_REHOOK_COOLDOWN - 1

    # 完全没输入：不动作
    check("decide-no-input", tc.decide_hook_action(
        now, far, 10, 10, 777, 777, cool) == "none")
    # 输入在动、计数也在涨：钩子活着
    check("decide-counter-moving", tc.decide_hook_action(
        now, far, 11, 10, 900, 777, cool) == "none")
    # 输入在动、我们 stall 内收到过键：活着
    check("decide-recent-key", tc.decide_hook_action(
        now, now - 1, 10, 10, 900, 777, cool) == "none")
    # 典型可疑：有输入、没键、计数不动、不在冷却
    check("decide-suspect", tc.decide_hook_action(
        now, far, 10, 10, 900, 777, cool) == "rehook")
    # 冷却期内不抖
    check("decide-cooldown", tc.decide_hook_action(
        now, far, 10, 10, 900, 777, now - 1) == "none")
    # 拿不到系统 tick：一律不动作（宁可漏判）
    check("decide-no-tick", tc.decide_hook_action(
        now, far, 10, 10, None, None, cool) == "none")
    check("decide-first-tick-none", tc.decide_hook_action(
        now, far, 10, 10, 900, None, cool) == "none")

    # 32 位 tick 回绕：4294967000 → 500。回绕这一下差值不可信，
    # 必须返回 none（v1.4.6 修正：以前会把回绕当成"有输入"）
    check("decide-wrap-moment-none", tc.decide_hook_action(
        now, far, 10, 10, 500, 4294967000, cool) == "none")
    # 回绕后恰好相等（同一 tick）：仍然按"没输入"处理
    check("decide-wrap-equal", tc.decide_hook_action(
        now, far, 10, 10, 500, 500, cool) == "none")

    # 鼠标-only：系统 tick 在动但键盘计数不动 → 会判可疑（已知误判，靠确认+冷却压频）
    mouse_only = tc.decide_hook_action(now, far, 10, 10, 901, 900, cool)
    check("decide-mouse-only-is-suspect", mouse_only == "rehook", mouse_only)


class _Stub(object):
    """用来替换 health_tick 依赖的若干入口，记录调用次数。"""

    def __init__(self):
        self.rehooks = 0
        self.result = True

    def __call__(self, *a, **k):
        self.rehooks += 1
        return self.result


def case_health_tick_confirm():
    print("== 健康检查：连续确认 + 冷却 ==")
    now = [20000.0]
    real_tick = tc._system_input_tick
    real_rehook = tc.request_rehook
    real_ping = tc.ping_pump
    real_drain = tc.drain_hook_exc_log
    stub = _Stub()

    ticks = [1000]

    def fake_tick():
        ticks[0] += 5               # 每轮系统都有输入
        return ticks[0]

    tc._system_input_tick = fake_tick
    tc.request_rehook = stub
    tc.ping_pump = lambda timeout=1.0: True     # pump 活着，别触发 pump-dead
    tc.drain_hook_exc_log = lambda: None
    tc.KEY_MONO[0] = now[0] - tc.HOOK_STALL_SEC - 5
    tc.HEALTH_STATE.update({"last_seen": tc.LISTENER.counters()["seen"],
                            "input_tick": 1000, "last_action": -1e9,
                            "suspect": 0, "wrap": 0})
    tc.HOOK_CLOSING[0] = False
    try:
        r1 = tc.health_tick(now[0])
        check("health-first-confirming", r1 == "confirming", r1)
        check("health-no-rehook-yet", stub.rehooks == 0, str(stub.rehooks))
        r2 = tc.health_tick(now[0] + 10)
        check("health-second-rehooks", r2 == "rehook", r2)
        check("health-rehook-once", stub.rehooks == 1, str(stub.rehooks))
        # 冷却期内即使继续可疑，也不再重装
        r3 = tc.health_tick(now[0] + 20)
        check("health-cooldown-blocks", r3 in ("none", "confirming"), r3)
        check("health-still-one-rehook", stub.rehooks == 1, str(stub.rehooks))

        # 系统没输入 → 什么都不做
        ticks[0] = 0
        tc.HEALTH_STATE["suspect"] = 0
        tc.HEALTH_STATE["last_action"] = -1e9

        def flat_tick():
            return 5000

        tc._system_input_tick = flat_tick
        tc.HEALTH_STATE["input_tick"] = 5000
        r4 = tc.health_tick(now[0] + 100)
        check("health-idle-none", r4 == "none", r4)
        check("health-idle-no-rehook", stub.rehooks == 1, str(stub.rehooks))

        # 收尾阶段：一律不动作
        tc.HOOK_CLOSING[0] = True
        r5 = tc.health_tick(now[0] + 200)
        check("health-closing-none", r5 == "none", r5)
    finally:
        tc._system_input_tick = real_tick
        tc.request_rehook = real_rehook
        tc.ping_pump = real_ping
        tc.drain_hook_exc_log = real_drain
        tc.HOOK_CLOSING[0] = False


# ================================================================ 3. 钩子生命周期
class _FakeUser32(object):
    """只实现钩子重装相关入口。"""

    def __init__(self, unhook_ok=True, install_handle=0x999):
        self.unhook_ok = unhook_ok
        self.install_handle = install_handle
        self.unhook_calls = []
        self.install_calls = 0

    def UnhookWindowsHookEx(self, h):
        self.unhook_calls.append(h)
        return 1 if self.unhook_ok else 0

    def SetWindowsHookExW(self, *a):
        self.install_calls += 1
        return self.install_handle


def case_install_hook():
    print("== 装钩：旧钩摘不掉就不装新钩 ==")
    real = tc.user32
    tc.HOOK_REF[0] = tc.HOOK_REF[0] or object()
    prev_handle = tc.HOOK_HANDLE[0]
    prev_fail = tc.HOOK_REHOOK_FAIL[0]
    try:
        # 1) 摘不掉：必须放弃，且绝不能装第二个钩子
        tc.HOOK_HANDLE[0] = 0x111
        fake = _FakeUser32(unhook_ok=False)
        tc.user32 = fake
        ok = tc._install_hook_here()
        check("install-refused-when-unhook-fails", ok is False, str(ok))
        check("install-no-second-hook", fake.install_calls == 0, str(fake.install_calls))
        check("install-keeps-old-handle", tc.HOOK_HANDLE[0] == 0x111,
              str(tc.HOOK_HANDLE[0]))
        check("install-fail-counted", tc.HOOK_REHOOK_FAIL[0] == prev_fail + 1,
              str(tc.HOOK_REHOOK_FAIL[0]))

        # 2) 摘得掉：装新的，句柄换成新的
        fake2 = _FakeUser32(unhook_ok=True, install_handle=0x222)
        tc.user32 = fake2
        ok2 = tc._install_hook_here()
        check("install-ok", ok2 is True, str(ok2))
        check("install-new-handle", tc.HOOK_HANDLE[0] == 0x222, str(tc.HOOK_HANDLE[0]))
        check("install-unhooked-old", fake2.unhook_calls == [0x111],
              str(fake2.unhook_calls))

        # 3) 装不上（SetWindowsHookExW 返回 0）：句柄必须保持空
        fake3 = _FakeUser32(unhook_ok=True, install_handle=0)
        tc.user32 = fake3
        tc.HOOK_HANDLE[0] = 0x333
        ok3 = tc._install_hook_here()
        check("install-fail-no-handle", ok3 is False and tc.HOOK_HANDLE[0] is None,
              "%s/%s" % (ok3, tc.HOOK_HANDLE[0]))
    finally:
        tc.user32 = real
        tc.HOOK_HANDLE[0] = prev_handle
        tc.HOOK_REHOOK_FAIL[0] = prev_fail


class _FakePump(object):
    """模拟 pump 线程：收到 WM_REHOOK 后延迟一会儿给结果。"""

    def __init__(self, delay=0.15, result=True, record=None):
        self.delay = delay
        self.result = result
        self.record = record if record is not None else []
        self.timers = []

    def PostThreadMessageW(self, tid, msg, w, l):
        self.record.append((msg, time.monotonic()))
        if msg == tc.WM_REHOOK:
            t = threading.Timer(self.delay, self._finish, args=(self.result,))
            t.daemon = True
            t.start()
            self.timers.append(t)
        elif msg == tc.WM_PING:
            tc.PING_EVENT.set()
        return 1

    def _finish(self, result):
        tc.REHOOK_OK[0] = result
        tc.REHOOK_EVENT.set()


def case_rehook_concurrency():
    print("== 重装并发 / 退出竞态 ==")
    real_user32 = tc.user32
    prev_tid = tc.PUMP_TID[0]
    prev_count = tc.HOOK_REHOOK_COUNT[0]
    prev_fail = tc.HOOK_REHOOK_FAIL[0]
    try:
        tc.PUMP_TID[0] = 4242

        # 1) 两个线程同时要求重装：各自拿到自己的结果，请求不会串
        rec = []
        pump = _FakePump(delay=0.15, result=True, record=rec)
        tc.user32 = pump
        out = {}

        def worker(tag):
            out[tag] = tc.request_rehook(timeout=5.0)

        th1 = threading.Thread(target=worker, args=("a",))
        th2 = threading.Thread(target=worker, args=("b",))
        th1.start()
        time.sleep(0.02)
        th2.start()
        th1.join(10)
        th2.join(10)
        check("rehook-concurrent-both-true",
              out.get("a") is True and out.get("b") is True, str(out))
        posts = [t for m, t in rec if m == tc.WM_REHOOK]
        check("rehook-concurrent-two-posts", len(posts) == 2, str(len(posts)))
        check("rehook-serialized", len(posts) == 2 and (posts[1] - posts[0]) >= 0.12,
              "gap=%.3f" % ((posts[1] - posts[0]) if len(posts) == 2 else -1))
        check("rehook-count-accumulated",
              tc.HOOK_REHOOK_COUNT[0] == prev_count + 2,
              str(tc.HOOK_REHOOK_COUNT[0]))

        # 2) 重装失败也要如实返回 False，并计入失败数
        tc.user32 = _FakePump(delay=0.05, result=False)
        check("rehook-fail-returns-false", tc.request_rehook(timeout=3.0) is False)
        check("rehook-fail-counted", tc.HOOK_REHOOK_FAIL[0] == prev_fail + 1,
              str(tc.HOOK_REHOOK_FAIL[0]))

        # 3) 收尾阶段：一个请求都不许发出去
        tc.user32 = _FakePump(delay=0.01, result=True)
        tc.HOOK_CLOSING[0] = True
        check("rehook-refused-when-closing", tc.request_rehook(1.0) is False)
        check("ping-refused-when-closing", tc.ping_pump(0.2) is False)
        tc.HOOK_CLOSING[0] = False

        # 4) 已有 pump 在跑时 start_hook 不许再起一个
        stop = threading.Event()

        def dummy():
            stop.wait(2.0)

        dth = threading.Thread(target=dummy, daemon=True)
        dth.start()
        prev_thread = tc.PUMP_THREAD[0]
        tc.PUMP_THREAD[0] = dth
        try:
            check("start-reuses-live-pump", tc.start_hook() is True)
            check("start-kept-same-thread", tc.PUMP_THREAD[0] is dth)
        finally:
            tc.PUMP_THREAD[0] = prev_thread
            stop.set()
            dth.join(3.0)
    finally:
        tc.user32 = real_user32
        tc.PUMP_TID[0] = prev_tid
        tc.HOOK_CLOSING[0] = False


def case_closing_gate():
    print("== 收尾闸门 ==")
    prev = tc.HOOK_CLOSING[0]
    prev_thread = tc.PUMP_THREAD[0]
    tc.HOOK_CLOSING[0] = True
    try:
        check("start-refused-when-closing", tc.start_hook() is False)
        check("restart-refused-when-closing", tc.restart_hook() is False)
        check("no-thread-created", tc.PUMP_THREAD[0] is prev_thread)
    finally:
        tc.HOOK_CLOSING[0] = prev
        tc.PUMP_THREAD[0] = prev_thread


# ================================================================ 4. 单实例锁
class _FakeKernel2(object):
    def __init__(self, mutex_handle=0, file_handle=0):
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


def case_instance_paths():
    print("== 单实例文件锁异常路径 ==")
    real = tc.kernel32
    real_release = tc._release_mutex
    try:
        tc._release_mutex()
        tc.INSTANCE_LOCK[0] = None
        tc.MUTEX_HANDLE[0] = None

        # 1) CreateFileW 返回 INVALID_HANDLE_VALUE：必须算失败
        tc.kernel32 = _FakeKernel2(mutex_handle=0, file_handle=tc.INVALID_HANDLE_VALUE)
        check("lock-invalid-handle-fails", tc._acquire_instance_lock() is False)
        check("lock-invalid-keeps-none", tc.INSTANCE_LOCK[0] is None)

        # 2) 返回 0（另一种失败写法）：也算失败，不许当句柄用
        tc.kernel32 = _FakeKernel2(mutex_handle=0, file_handle=0)
        check("lock-zero-handle-fails", tc._acquire_instance_lock() is False)

        # 3) 别人持锁、我们抢不到：绝不能关掉别人的句柄
        fake = _FakeKernel2(mutex_handle=0x500, file_handle=tc.INVALID_HANDLE_VALUE)
        tc.kernel32 = fake
        got = tc.single_instance_guard()
        check("guard-denied-when-locked", got is None, str(got))
        check("guard-denied-reason-other-session",
              tc.INSTANCE_FAIL_REASON[0] == "other-session",
              tc.INSTANCE_FAIL_REASON[0])
        check("guard-denied-no-lock-handle-touched", tc.INSTANCE_LOCK[0] is None)
        check("guard-denied-closes-own-mutex", fake.closed == [0x500],
              str(fake.closed))

        # 4) 同一进程重复调用：第二次必须直接判"已有实例"，且不再碰文件锁
        tc.kernel32 = real
        tc.MUTEX_HANDLE[0] = None
        tc.INSTANCE_LOCK[0] = None
        h1 = tc.single_instance_guard()
        check("guard-first-ok", bool(h1))
        calls = {"n": 0}
        real_create = tc.kernel32.CreateFileW

        def counting_create(*a, **k):
            calls["n"] += 1
            return real_create(*a, **k)

        tc.CreateFileW_probe = True
        tc.kernel32.CreateFileW = counting_create
        try:
            h2 = tc.single_instance_guard()
        finally:
            tc.kernel32.CreateFileW = real_create
        check("guard-repeat-none", h2 is None, str(h2))
        check("guard-repeat-open-lock", calls["n"] == 0, str(calls["n"]))

        # 5) 重复释放：CloseHandle 每个句柄只该被调一次
        # 先把真实句柄正常放掉，避免拿假内核去"关"真实句柄（那是测试自己的坑）
        tc.kernel32 = real
        tc._release_mutex()
        closes = []
        tc.kernel32 = _FakeKernel2()
        tc.kernel32.CloseHandle = lambda h: (closes.append(h), 1)[1]
        tc.INSTANCE_LOCK[0] = 0xABC
        tc._release_instance_lock()
        tc._release_instance_lock()
        check("release-idempotent-one-close", closes == [0xABC], str(closes))
        check("release-clears-slot", tc.INSTANCE_LOCK[0] is None)

        # 6) 释放后能重新拿到
        tc.kernel32 = real
        check("reacquire-after-release", bool(tc._acquire_instance_lock()))
        tc._release_instance_lock()
        check("atexit-registered-once", tc.INSTANCE_ATEXIT_REGISTERED is True)
    finally:
        tc.kernel32 = real
        tc.INSTANCE_LOCK[0] = None
        tc.MUTEX_HANDLE[0] = None
        tc._release_mutex = real_release
        tc._release_mutex()


# ================================================================ 5. settings
def _wipe_settings():
    for f in (tc.SETTINGS_FILE, tc.SETTINGS_BAK, tc.SETTINGS_FILE + ".tmp"):
        try:
            os.remove(f)
        except OSError:
            pass


def case_settings():
    print("== settings.json 写入 / 损坏恢复 ==")
    _wipe_settings()
    tc.load_settings(force=True)
    check("settings-first-run-source",
          tc.SETTINGS_LOAD_SOURCE[0] == "default", tc.SETTINGS_LOAD_SOURCE[0])
    check("settings-first-run-on", tc.apps_enabled() is True)

    # 1) 正常保存：生效、落盘、重启后仍然有效
    check("save-off-ok", tc.save_settings({"collect_apps": False}) is True)
    check("save-off-effective", tc.apps_enabled() is False)
    tc._SETTINGS_CACHE[0] = None                 # 模拟重启
    tc.load_settings(force=True)
    check("save-off-survives-restart", tc.apps_enabled() is False)
    check("save-off-source-file", tc.SETTINGS_LOAD_SOURCE[0] == "file")

    # 2) 保存失败：旧文件、旧缓存都不能被改动
    before = read(tc.SETTINGS_FILE)
    real_clear = tc._clear_tmp
    tc._clear_tmp = lambda p: False
    try:
        bad = tc.save_settings({"collect_apps": True})
    finally:
        tc._clear_tmp = real_clear
    check("save-fail-returns-false", bad is False, str(bad))
    check("save-fail-file-intact", read(tc.SETTINGS_FILE) == before)
    tc._SETTINGS_CACHE[0] = None
    tc.load_settings(force=True)
    check("save-fail-cache-intact", tc.apps_enabled() is False)

    # 3) 主文件写坏、.bak 完好 → 回滚 .bak，不能偷偷变回默认
    #     先再存一次，让 .bak 里留下「已关闭」这一版（首次保存时还没有旧文件）
    check("save-again-to-create-bak",
          tc.save_settings({"collect_apps": False}) is True)
    check("bak-exists", os.path.exists(tc.SETTINGS_BAK))
    with open(tc.SETTINGS_FILE, "w", encoding="utf-8") as f:
        f.write("{ truncated")
    tc._SETTINGS_CACHE[0] = None
    tc.load_settings(force=True)
    check("corrupt-falls-back-to-bak", tc.SETTINGS_LOAD_SOURCE[0] == "backup",
          tc.SETTINGS_LOAD_SOURCE[0])
    check("corrupt-bak-keeps-off", tc.apps_enabled() is False)

    # 4) 主文件和 .bak 都坏 → 默认值，但应用名采集必须关（向隐私一侧倒）
    with open(tc.SETTINGS_BAK, "w", encoding="utf-8") as f:
        f.write("garbage")
    tc._SETTINGS_CACHE[0] = None
    tc.load_settings(force=True)
    check("corrupt-both-source", tc.SETTINGS_LOAD_SOURCE[0] == "corrupt",
          tc.SETTINGS_LOAD_SOURCE[0])
    check("corrupt-both-apps-off", tc.apps_enabled() is False)

    # 5) 超大文件按坏文件处理（不许无上限读进内存）
    with open(tc.SETTINGS_FILE, "w", encoding="utf-8") as f:
        f.write("{" + " " * (70 * 1024) + "}")
    tc._SETTINGS_CACHE[0] = None
    tc.load_settings(force=True)
    check("oversize-treated-corrupt",
          tc.SETTINGS_LOAD_SOURCE[0] in ("corrupt", "backup"),
          tc.SETTINGS_LOAD_SOURCE[0])

    # 6) 环境变量一票否决，且重启后依然生效
    _wipe_settings()
    tc.save_settings({"collect_apps": True})
    os.environ["TYPECOUNT_NO_APPS"] = "1"
    check("env-overrides-settings", tc.apps_enabled() is False)
    tc._SETTINGS_CACHE[0] = None
    tc.load_settings(force=True)
    check("env-survives-restart", tc.apps_enabled() is False)
    os.environ.pop("TYPECOUNT_NO_APPS", None)
    check("env-off-restores-setting", tc.apps_enabled() is True)

    # 7) 保存的内容必须是干净的 JSON 对象（不含未知字段）
    with open(tc.SETTINGS_FILE, "r", encoding="utf-8-sig") as f:
        raw = json.load(f)
    check("settings-json-shape",
          set(raw.keys()) <= set(tc.DEFAULT_SETTINGS.keys()), str(sorted(raw)))


# ================================================================ 6. tick 回绕
def case_tick_wrap():
    print("== 32 位 tick 回绕：回绕本身不许触发重装 ==")
    now = 30000.0
    far = now - tc.HOOK_STALL_SEC - 10
    cool = now - tc.HOOK_REHOOK_COOLDOWN - 1

    # 回绕前：正常递增 + 我们收不到键 → 允许判可疑
    check("wrap-before-increasing", tc.decide_hook_action(
        now, far, 10, 10, 4294967100, 4294967000, cool) == "rehook")
    # 回绕瞬间：值突然变小 → 一律不动，回绕本身不能当"有输入"
    check("wrap-moment-none", tc.decide_hook_action(
        now, far, 10, 10, 400, 4294967100, cool) == "none")
    # 回绕之后：两边都是小值、正常递增 → 该判还可以判（不是把之后的输入全忽略）
    check("wrap-after-increasing", tc.decide_hook_action(
        now, far, 10, 10, 900, 400, cool) == "rehook")
    # 回绕之后完全没输入：仍然不动
    check("wrap-after-flat", tc.decide_hook_action(
        now, far, 10, 10, 900, 900, cool) == "none")

    # 连续多轮健康检查：回绕前后都要按预期走
    stub = _Stub()
    real_tick = tc._system_input_tick
    real_rehook = tc.request_rehook
    real_ping = tc.ping_pump
    real_drain = tc.drain_hook_exc_log
    seq = [4294967000, 4294967100, 400, 900, 1300]
    pos = {"i": 0}

    def next_tick():
        i = pos["i"]
        pos["i"] = min(i + 1, len(seq) - 1)
        return seq[i]

    tc._system_input_tick = next_tick
    tc.request_rehook = stub
    tc.ping_pump = lambda timeout=1.0: True
    tc.drain_hook_exc_log = lambda: None
    tc.KEY_MONO[0] = now - tc.HOOK_STALL_SEC - 5
    tc.HEALTH_STATE.update({"last_seen": tc.LISTENER.counters()["seen"],
                            "input_tick": seq[0], "last_action": -1e9,
                            "suspect": 0, "wrap": 0})
    tc.HOOK_CLOSING[0] = False
    try:
        results = [tc.health_tick(now + i * 10) for i in range(5)]
        # 逐轮：先见到 4294967100（可疑1）→ 回绕轮（none）→ 900（可疑1）→ 1300（重装）
        check("wrap-health-round0-none", results[0] == "none", results[0])
        check("wrap-health-round1-confirming", results[1] == "confirming", results[1])
        check("wrap-health-round2-none", results[2] == "none", results[2])
        check("wrap-health-round3-confirming", results[3] == "confirming", results[3])
        check("wrap-health-round4-rehook", results[4] == "rehook", results[4])
        check("wrap-health-one-rehook", stub.rehooks == 1, str(stub.rehooks))
        check("wrap-health-wrap-counted", tc.HEALTH_STATE["wrap"] >= 1,
              str(tc.HEALTH_STATE["wrap"]))
    finally:
        tc._system_input_tick = real_tick
        tc.request_rehook = real_rehook
        tc.ping_pump = real_ping
        tc.drain_hook_exc_log = real_drain


# ================================================================ 7. 临时目录安全
def case_tmpdir_safety():
    print("== 测试临时目录：独占、只删自己的 ==")
    a = _tmpdir.make("tc_r2_probe")
    b = _tmpdir.make("tc_r2_probe")
    check("tmpdir-exists", os.path.isdir(a) and os.path.isdir(b))
    check("tmpdir-unique", a != b)
    check("tmpdir-under-temp", os.path.abspath(a).startswith(
        os.path.abspath(tempfile.gettempdir()) + os.sep), a)
    check("tmpdir-rt1-owned", _tmpdir.owned(a) and _tmpdir.owned(b))
    check("tmpdir-rt2-foreign-refused", _tmpdir.owned(
        os.path.join(tempfile.gettempdir(), "tc_not_ours")) is False)

    # 拒绝删外来目录：必须真的拒绝，且目录还在
    outside = _tmpdir.make("tc_r2_outside")
    keep = os.path.join(outside, "keep.txt")
    with open(keep, "w", encoding="utf-8") as f:
        f.write("x")
    stranger = os.path.join(tempfile.gettempdir(), "tc_r2_stranger_should_not_exist")
    check("tmpdir-drop-stranger-false", _tmpdir.drop(stranger) is False)
    check("tmpdir-keep-file-intact", os.path.exists(keep))

    # 清理失败要明确报出来，且不扩大范围
    # 注意：这里不能真让 cleanup_all 删目录（BASE 和 .bak 还在用），
    # 所以用一个"只对 victim 报错、其它假装成功"的假 rmtree。
    real_remove = _tmpdir._remove_tree
    victim = _tmpdir.make("tc_r2_fail")

    def angry(path):
        if os.path.abspath(path) == os.path.abspath(victim):
            raise OSError("模拟占用")
        return None                            # 假装删掉，别真的动 BASE

    _tmpdir._remove_tree = angry
    try:
        ok = _tmpdir.cleanup_all()
    finally:
        _tmpdir._remove_tree = real_remove
        _tmpdir.drop(victim)
    check("tmpdir-cleanup-reports-failure", ok is False, str(ok))

    # 静态检查（AST，不看字符串字面量）：不许 rmtree 一个 gettempdir 拼出来的固定路径
    import ast
    bad = []

    def _is_gettempdir(node):
        return (isinstance(node, ast.Call) and
                isinstance(node.func, ast.Attribute) and
                node.func.attr == "join" and
                isinstance(node.func.value, ast.Attribute) and
                node.func.value.attr == "path" and
                node.args and isinstance(node.args[0], ast.Call) and
                isinstance(node.args[0].func, ast.Attribute) and
                node.args[0].func.attr == "gettempdir")

    for name in os.listdir(os.path.join(ROOT, "tests")):
        if not name.endswith(".py"):
            continue
        src = read(os.path.join(ROOT, "tests", name))
        try:
            tree = ast.parse(src)
        except SyntaxError:
            bad.append(name + "(syntax)")
            continue
        fixed = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and _is_gettempdir(node.value):
                for t in node.targets:
                    if isinstance(t, ast.Name):
                        fixed.add(t.id)
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and
                    isinstance(node.func, ast.Attribute) and
                    node.func.attr == "rmtree"):
                continue
            for arg in node.args:
                if _is_gettempdir(arg):
                    bad.append(name + "(literal)")
                elif isinstance(arg, ast.Name) and arg.id in fixed:
                    bad.append(name + "(" + arg.id + ")")
    check("tests-no-fixed-temp-rmtree", not bad, str(sorted(set(bad))))

    for name in ("security_r1_test.py", "security_r2_test.py"):
        src = read(os.path.join(ROOT, "tests", name))
        needle = "shutil.rmtree(" + "BASE"      # 拼出来，避免本检查自己被扫到
        check("r1r2-use-mkdtemp", "_tmpdir.make(" in src and needle not in src, name)


# ================================================================ 8. 保存失败语义
def case_save_failure_paths():
    print("== settings 保存失败：不许半成功 ==")
    import unittest.mock as mock

    _wipe_settings()
    tc.load_settings(force=True)
    tc.save_settings({"collect_apps": False})
    tc.save_settings({"collect_apps": False})     # 让 .bak 也是一份可解析的旧版本
    tc.load_settings(force=True)
    main_before = read(tc.SETTINGS_FILE)
    bak_before = read(tc.SETTINGS_BAK)
    tmp_path = tc.SETTINGS_FILE + ".tmp"
    bak_tmp_path = tc.SETTINGS_BAK + ".tmp"
    real_open = open

    def guarded_open(path, *a, **k):
        p = str(path)
        if p == tmp_path and getattr(guarded_open, "boom", None) == "tmp":
            raise OSError(28, "No space left on device")
        if p == bak_tmp_path and getattr(guarded_open, "boom", None) == "bak":
            raise OSError(28, "No space left on device")
        return real_open(path, *a, **k)

    # 1) 临时文件写入失败（磁盘满）
    guarded_open.boom = "tmp"
    with mock.patch("builtins.open", guarded_open):
        r = tc.save_settings({"collect_apps": True})
    check("save-tmp-write-fail-false", r is False, str(r))
    check("save-tmp-write-fail-main-intact", read(tc.SETTINGS_FILE) == main_before)
    check("save-tmp-write-fail-no-tmp", not os.path.exists(tmp_path))

    # 2) 备份写入失败：必须整体失败，不能覆盖主文件
    guarded_open.boom = "bak"
    with mock.patch("builtins.open", guarded_open):
        r = tc.save_settings({"collect_apps": True})
    guarded_open.boom = None
    check("save-bak-write-fail-false", r is False, str(r))
    check("save-bak-write-fail-main-intact", read(tc.SETTINGS_FILE) == main_before)
    check("save-bak-write-fail-bak-intact", read(tc.SETTINGS_BAK) == bak_before)
    check("save-bak-write-fail-cache-old", tc.apps_enabled() is False)
    check("save-bak-write-fail-no-tmp", not os.path.exists(tmp_path))

    # 3) 备份位置被一个非空目录占着：清不掉就必须整体放弃，且不动那个目录里的东西
    real_bak = tc.SETTINGS_BAK
    keep_bak = real_bak + ".saved"
    if os.path.exists(real_bak):
        os.replace(real_bak, keep_bak)
    os.makedirs(real_bak, exist_ok=True)
    inner = os.path.join(real_bak, "user_file.txt")
    with open(inner, "w", encoding="utf-8") as f:
        f.write("不要删我")
    try:
        r = tc.save_settings({"collect_apps": True})
    finally:
        check("save-bak-clear-fail-false", r is False, str(r))
        check("save-bak-clear-fail-main-intact", read(tc.SETTINGS_FILE) == main_before)
        check("save-bak-clear-fail-inner-kept", os.path.exists(inner))
        shutil.rmtree(real_bak, ignore_errors=True)
        if os.path.exists(keep_bak):
            os.replace(keep_bak, real_bak)

    # 4) 主文件替换失败
    real_replace = tc.os.replace

    def boom_replace(src, dst):
        raise OSError(13, "Permission denied")

    tc.os.replace = boom_replace
    try:
        r = tc.save_settings({"collect_apps": True})
    finally:
        tc.os.replace = real_replace
    check("save-replace-fail-false", r is False, str(r))
    check("save-replace-fail-main-intact", read(tc.SETTINGS_FILE) == main_before)
    check("save-replace-fail-no-tmp", not os.path.exists(tmp_path))

    # 5) 五次失败之后，旧设置仍然能正常读回（可恢复副本没丢）
    tc._SETTINGS_CACHE[0] = None
    tc.load_settings(force=True)
    check("save-fail-still-recoverable", tc.apps_enabled() is False)
    check("save-fail-then-save-ok", tc.save_settings({"collect_apps": True}) is True)
    tc._SETTINGS_CACHE[0] = None
    tc.load_settings(force=True)
    check("save-ok-after-failures", tc.apps_enabled() is True)


# ================================================================ 9. 测试卫生
def case_tmpdir_hygiene():
    print("== 测试卫生：icon/privacy 与 _tmpdir 使用纪律 ==")
    icon = read(os.path.join(ROOT, "tests", "icon_test.py"))
    priv = read(os.path.join(ROOT, "tests", "privacy_test.py"))

    # icon_test：数据目录和假 asset 目录都必须独占
    check("icon-uses-tmpdir", '_tmpdir.make("tc_icon")' in icon)
    check("icon-empty-uses-tmpdir", '_tmpdir.make("tc_icon_empty")' in icon)
    check("icon-no-fixed-dir",
          "tc_icon\")" not in icon.replace('_tmpdir.make("tc_icon")', ""),
          "still has literal tc_icon")

    # privacy_test：不许再把文件路径交给 rmtree
    rmtree_on_datafile = "shutil.rmtree(" + "tc.DATA_FILE"
    check("privacy-no-rmtree-datafile", rmtree_on_datafile not in priv)
    check("privacy-has-narrow-cleaner", "def _clear_stats_path()" in priv)
    check("privacy-cleaner-not-recursive",
          "shutil.rmtree" not in priv.split("def _clear_stats_path()")[1][:600])

    # preview_test：临时预览图也不许落在固定名上
    prev = read(os.path.join(ROOT, "tests", "preview_test.py"))
    check("preview-uses-tmpdir", '_tmpdir.make("tc_preview")' in prev)
    check("preview-no-fixed-file", "tc_preview_check.png" not in prev)
    check("preview-no-bare-remove", "os.remove(out)" not in prev)

    # 所有用 _tmpdir 的脚本都要 import 它
    missing = []
    for name in os.listdir(os.path.join(ROOT, "tests")):
        if not name.endswith(".py"):
            continue
        src = read(os.path.join(ROOT, "tests", name))
        if "_tmpdir." in src and "import _tmpdir" not in src:
            missing.append(name)
    check("tmpdir-imports-consistent", not missing, str(missing))

    # 测试里不许出现长跑目录的字面路径（防止谁手滑写死一个 rmtree）
    leaked = []
    for name in os.listdir(os.path.join(ROOT, "tests")):
        if name.endswith(".py") and ("TypeCount" + "Soak") in read(
                os.path.join(ROOT, "tests", name)):
            leaked.append(name)
    check("tests-no-soak-literal", not leaked, str(leaked))

    # 运行时：不是自己建的目录，一律拒绝删，且目录还在
    repo_still = _tmpdir.drop(ROOT) is False and os.path.isdir(ROOT)
    check("tmpdir-refuses-repo", repo_still)

    sibling = tempfile.mkdtemp(prefix="tc_r2_sibling_")   # 模拟"别人建的目录"，故意不登记
    os.makedirs(sibling, exist_ok=True)
    marker = os.path.join(sibling, "keep.txt")
    with open(marker, "w", encoding="utf-8") as f:
        f.write("别人测试的数据")
    try:
        refused = _tmpdir.drop(sibling) is False
        check("tmpdir-refuses-sibling", refused and os.path.exists(marker))
    finally:
        shutil.rmtree(sibling, ignore_errors=True)

    # 运行时：自己建的就该删干净
    mine = _tmpdir.make("tc_r2_mine")
    with open(os.path.join(mine, "x.txt"), "w", encoding="utf-8") as f:
        f.write("x")
    ok = _tmpdir.drop(mine) is True and not os.path.exists(mine)
    check("tmpdir-drops-own", ok)

    # 运行时：已有文件不会被"顺手"删掉（make 只新建，不动同名旧内容以外的东西）
    probe = _tmpdir.make("tc_r2_isolate")
    victim_file = os.path.join(probe, "user_owned.txt")
    with open(victim_file, "w", encoding="utf-8") as f:
        f.write("不算测试数据")
    other = _tmpdir.make("tc_r2_other")
    _tmpdir.drop(other)
    check("tmpdir-drop-does-not-touch-others", os.path.exists(victim_file))


# ================================================================ 10. 目录归属边界
def _make_junction(link, target):
    """Windows 目录联接。没有权限/工具就返回 False，由调用方 SKIP。"""
    ps = shutil.which("powershell") or shutil.which("pwsh")
    if not ps:
        return False
    cmd = ("New-Item -ItemType Junction -Path '%s' -Target '%s' | Out-Null"
           % (link, target))
    try:
        r = subprocess.run([ps, "-NoProfile", "-NonInteractive", "-Command", cmd],
                           capture_output=True, text=True, timeout=60)
    except Exception:
        return False
    return r.returncode == 0 and os.path.exists(link)


def _junction_block(prefix, forced_fail=False):
    """建一个指到外部目录的联接，验证拒绝语义。

    forced_fail=True 用来证明"环境不支持链接时只 SKIP、不算 PASS"。
    """
    ext = tempfile.mkdtemp(prefix="tc_r2_ext_")      # 故意不登记，模拟“外部目录”
    marker = os.path.join(ext, "marker.txt")
    with open(marker, "w", encoding="utf-8") as f:
        f.write("外部目录的数据，不许被删")

    holder = _tmpdir.make("tc_r2_link")
    link = os.path.join(holder, "jump")
    made = False if forced_fail else _make_junction(link, ext)
    if not made:
        skip(prefix + "-link-refused", "本环境建不了目录联接（权限/工具缺失）")
        skip(prefix + "-subpath-refused", "同上")
        skip(prefix + "-no-follow-delete", "同上")
        _tmpdir.drop(holder)
        shutil.rmtree(ext, ignore_errors=True)
        return
    try:
        check("junction-owned-false", _tmpdir.owned(link) is False)
        refused = _tmpdir.drop(link) is False
        check(prefix + "-link-refused", refused and os.path.exists(marker))
        deep = os.path.join(link, "marker.txt")
        refused2 = _tmpdir.drop(deep) is False
        check(prefix + "-subpath-refused",
              refused2 and _tmpdir.owned(deep) is False and os.path.exists(marker))
        # 删包含链接的登记目录：只删链接本身，绝不进去删外部内容
        ok_drop = _tmpdir.drop(holder) is True
        check(prefix + "-no-follow-delete",
              ok_drop and os.path.exists(marker) and not os.path.exists(link))
    finally:
        if os.path.exists(holder):
            _tmpdir.drop(holder)
        shutil.rmtree(ext, ignore_errors=True)


def case_tmpdir_exact_ownership():
    print("== 目录归属边界：只认登记的那一个完整目录 ==")

    # 1. 自己建的完整目录能删
    d = _tmpdir.make("tc_r2_own")
    with open(os.path.join(d, "a.txt"), "w", encoding="utf-8") as f:
        f.write("a")
    check("own-drop-full-dir-ok", _tmpdir.drop(d) is True and not os.path.exists(d))

    # 2. 自己建目录的普通子目录，不能单独 drop
    p = _tmpdir.make("tc_r2_sub")
    sub = os.path.join(p, "child")
    os.makedirs(sub)
    keep = os.path.join(sub, "keep.txt")
    with open(keep, "w", encoding="utf-8") as f:
        f.write("子目录里的数据")
    check("sub-owned-false", _tmpdir.owned(sub) is False)
    check("sub-drop-refused", _tmpdir.drop(sub) is False)
    check("sub-drop-kept-file", os.path.exists(keep))
    check("parent-drop-ok", _tmpdir.drop(p) is True and not os.path.exists(p))

    # 3. 指到外部的目录联接：链接本身与链接内部子路径都必须拒绝
    _junction_block("junction")

    # 3b. 环境建不了链接时：只能 SKIP，不算 PASS（反向验证 skip 语义）
    n_res, n_skip = len(RESULTS), len(SKIPS)
    _junction_block("junction-nolink", forced_fail=True)
    check("no-link-is-skip-not-pass",
          len(RESULTS) == n_res and len(SKIPS) == n_skip + 3,
          "res %d->%d skip %d->%d" % (n_res, len(RESULTS), n_skip, len(SKIPS)))
    del SKIPS[n_skip:]      # 这三条是探针，不进最终统计

    # 4. 没登记过的目录（真实存在）一定不在 cleanup_all 的处理范围里
    outside = tempfile.mkdtemp(prefix="tc_r2_outside_")
    try:
        check("cleanup-scope-registered-only",
              outside not in _tmpdir._CREATED and _tmpdir.owned(outside) is False
              and _tmpdir.drop(outside) is False and os.path.isdir(outside))
    finally:
        shutil.rmtree(outside, ignore_errors=True)

    # 5. 同名路径重建（删掉后原路径又建了个目录）不算“自己的”
    r = _tmpdir.make("tc_r2_reborn")
    _tmpdir.drop(r)
    os.makedirs(r)
    try:
        check("recreated-path-refused", _tmpdir.owned(r) is False
              and _tmpdir.drop(r) is False and os.path.isdir(r))
    finally:
        os.rmdir(r)


# ================================================================ main
def main():
    case_build_gate()
    case_decide_hook()
    case_health_tick_confirm()
    case_install_hook()
    case_rehook_concurrency()
    case_closing_gate()
    case_instance_paths()
    case_settings()
    case_tick_wrap()
    case_tmpdir_safety()
    case_save_failure_paths()
    case_tmpdir_hygiene()
    case_tmpdir_exact_ownership()

    failed = [n for n, ok in RESULTS if not ok]
    print("")
    print("共 %d 条，失败 %d 条，跳过 %d 条" % (len(RESULTS), len(failed), len(SKIPS)))
    if failed:
        for n in failed:
            print("  FAIL: " + n)
        print("RESULT: FAILED")
        return 1
    print("RESULT: ALL EXPECTED")
    return 0


if __name__ == "__main__":
    sys.exit(main())