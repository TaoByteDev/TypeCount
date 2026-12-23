"""TypeCount v1.3.0 托盘 / 监听状态 / 数据完整性测试。

复跑方式（在仓库根目录）：
    python tests/tray_test.py

全部为自动化测试，跑在开发机上，不注入键盘、不抢焦点：
  1 status-basics      : 状态文案齐全、暂停只对 listening 生效、恢复只对 paused 生效
  2 pause-drop         : 暂停期间按键被计入 dropped，不再累计
  3 concurrent-pause   : 多线程狂按 + 反复暂停恢复，计数 + dropped == 回调总次数
  4 tray-real          : 真实 Shell_NotifyIcon 建图标、切暂停态、删图标
  5 tray-fail          : 托盘注册失败时 start() 返回 False 且不留窗口
  6 hook-start-stop    : 装钩 + 停止，线程退出、句柄归零
  7 hook-before-fail   : 托盘子步骤失败时钩子被摘掉，不留半启动
  8 no-duplicate-hook  : 反复开关主界面不会重复装钩子
  9 data-persist       : 暂停不丢已存数据、落盘后重启能读回、异常数据不炸
 10 flusher-no-loss    : 多轮落盘不丢数，暂停期间不新增
"""
import os
import shutil
import sys
import tempfile
import threading
import time

import _tmpdir

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

# 这个用例集断的是中文文案（ST_TEXT / 按钮字），所以把语言钉死在 zh，
# 免得在英文界面的机器上跑出假失败
os.environ["TYPECOUNT_LANG"] = "zh"

BASE = _tmpdir.make("tc_tray")   # 本次独占目录，只删这一份（v1.4.6）
os.environ["TYPECOUNT_DIR"] = BASE

import typecount as tc  # noqa: E402

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond)))
    print("%-20s : %s %s" % (name, "PASS" if cond else "FAIL", detail))


def reset_pend():
    with tc.PEND_LOCK:
        tc.PEND.update({"keys": 0, "backspace": 0, "hourly": [0] * 24,
                        "apps": {}, "last_ts": 0.0, "touched": False})


def reset_listener():
    tc.LISTENER.set(tc.ST_LISTEN)
    with tc.LISTENER.lock:
        tc.LISTENER.dropped = 0
        tc.LISTENER.seen = 0


# ---------------------------------------------------------------- 1 状态机
def case_status_basics():
    reset_listener()
    texts = [tc.ST_TEXT[k] for k in (tc.ST_INIT, tc.ST_LISTEN, tc.ST_PAUSED,
                                     tc.ST_ERROR, tc.ST_QUIT)]
    want = {"正在监听", "已暂停", "初始化中", "监听异常", "正在退出"}
    check("1a status-text", set(texts) == want, str(texts))

    tc.LISTENER.set(tc.ST_PAUSED)
    resumed_from_paused = tc.LISTENER.resume()
    paused_from_listen = tc.LISTENER.pause()
    again = tc.LISTENER.pause()          # 重复暂停必须无效
    check("1b transitions", resumed_from_paused and paused_from_listen
          and again is False,
          "resume=%s pause=%s pause2=%s" % (resumed_from_paused,
                                            paused_from_listen, again))
    reset_listener()


# ---------------------------------------------------------------- 2 暂停不计数
def case_pause_drop():
    reset_listener()
    reset_pend()
    tc.LISTENER.pause()
    for _ in range(500):
        tc.on_key(0x41)
    with tc.PEND_LOCK:
        keys = tc.PEND["keys"]
    state, dropped, seen = tc.LISTENER.snapshot()
    check("2a paused-no-count", keys == 0 and dropped == 500,
          "keys=%d dropped=%d" % (keys, dropped))

    tc.LISTENER.resume()
    for _ in range(300):
        tc.on_key(0x41)
    with tc.PEND_LOCK:
        keys = tc.PEND["keys"]
    check("2b resume-counts", keys == 300, "keys=%d" % keys)
    reset_pend()
    reset_listener()


# ---------------------------------------------------------------- 3 并发暂停
def case_concurrent_pause():
    reset_listener()
    reset_pend()
    n_threads, per_thread = 4, 6000
    stop = threading.Event()

    def hammer():
        for _ in range(per_thread):
            tc.on_key(0x41)

    def toggler():
        # 先等第一个按键被准入，保证 keys>0；
        # 再在每个暂停窗口里等到真的丢了键才恢复，保证 dropped>0。
        # 原来固定 sleep 2ms 的做法有竞态：hammer 可能整批落在一个暂停窗口里，keys=0。
        deadline = time.time() + 5.0
        while time.time() < deadline:
            with tc.PEND_LOCK:
                if tc.PEND["keys"] > 0:
                    break
            time.sleep(0.0005)
        while not stop.is_set():
            tc.LISTENER.pause()
            dropped0 = tc.LISTENER.snapshot()[1]
            t0 = time.time()
            while (time.time() - t0) < 0.2:
                if tc.LISTENER.snapshot()[1] > dropped0:
                    break
                time.sleep(0.0005)
            tc.LISTENER.resume()
            time.sleep(0.002)

    tg = threading.Thread(target=toggler)
    tg.start()
    ts = [threading.Thread(target=hammer) for _ in range(n_threads)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    stop.set()
    tg.join()

    with tc.PEND_LOCK:
        keys = tc.PEND["keys"]
    state, dropped, seen = tc.LISTENER.snapshot()
    total = n_threads * per_thread
    ok = (seen == total) and (keys + dropped == total) and keys > 0 and dropped > 0
    check("3a no-loss-no-dup", ok,
          "seen=%d keys=%d dropped=%d sum=%d want=%d"
          % (seen, keys, dropped, keys + dropped, total))
    reset_pend()
    reset_listener()


# ---------------------------------------------------------------- 4 真实托盘
def case_tray_real():
    tray = tc.Tray(tip="打字统计测试")
    started = tray.start()
    added = getattr(tray, "added", False)
    hwnd_ok = bool(tray.hwnd)
    paused_ok = tray.set_paused(True) if added else False
    tray.stop()
    check("4a tray-add", started and added and hwnd_ok,
          "start=%s added=%s hwnd=%s" % (started, added, hwnd_ok))
    check("4b tray-paused-icon", paused_ok, "modify=%s" % paused_ok)
    check("4c tray-clean", (not tray.added) and tray.hwnd is None,
          "added=%s hwnd=%s" % (tray.added, tray.hwnd))


# ---------------------------------------------------------------- 5 托盘失败
def case_tray_fail():
    orig = tc.shell32.Shell_NotifyIconW
    tc.shell32.Shell_NotifyIconW = lambda a, b: 0     # 假装注册不上
    try:
        tray = tc.Tray()
        started = tray.start()
        added = tray.added
        hwnd = tray.hwnd
        tray.stop()
    finally:
        tc.shell32.Shell_NotifyIconW = orig
    check("5 tray-fail-clean", (started is False) and (added is False) and hwnd is None,
          "start=%s added=%s hwnd=%s" % (started, added, hwnd))


# ---------------------------------------------------------------- 6 钩子启停
def case_hook_start_stop():
    ok = tc.start_hook()
    tid = tc.PUMP_TID[0]
    th = tc.PUMP_THREAD[0]
    running = bool(ok) and tid != 0 and th is not None and th.is_alive()
    stopped = tc.stop_hook()
    clean = (tc.HOOK_HANDLE[0] is None) and (not th.is_alive()) and tc.PUMP_TID[0] == 0
    check("6 hook-start-stop", running and stopped and clean,
          "start=%s tid=%s stopped=%s handle=%s alive=%s"
          % (ok, tid, stopped, tc.HOOK_HANDLE[0], th.is_alive()))


# ---------------------------------------------------------------- 7 子步骤失败
def case_hook_before_fail():
    ok = tc.start_hook(before_loop=lambda: False)
    th = tc.PUMP_THREAD[0]
    time.sleep(0.3)
    clean = (tc.HOOK_HANDLE[0] is None) and (not th.is_alive()) and tc.PUMP_TID[0] == 0
    check("7 hook-before-fail", (ok is False) and clean,
          "start=%s handle=%s alive=%s" % (ok, tc.HOOK_HANDLE[0], th.is_alive()))


# ---------------------------------------------------------------- 8 不重复装钩
def case_no_duplicate_hook():
    calls = [0]
    orig = tc.user32.SetWindowsHookExW

    def counting(*a):
        calls[0] += 1
        return orig(*a)

    tc.user32.SetWindowsHookExW = counting
    app = tc.App()
    try:
        tc.TRAY[0] = tc.Tray()
        ok = tc.start_hook()
        for _ in range(4):
            app.ensure_ui()          # 打开主界面
            app.hide()               # 关掉收进托盘
        one_install = calls[0] == 1
        same_hook = tc.HOOK_HANDLE[0] is not None
    finally:
        tc.user32.SetWindowsHookExW = orig
        tc.stop_hook()
        if app.root is not None:
            try:
                app.root.destroy()
            except Exception:
                pass
        app.root = None
        tc.TRAY[0] = None
    check("8 no-duplicate-hook", ok and one_install and same_hook,
          "start=%s installs=%d hook=%s" % (ok, calls[0], same_hook))


# ---------------------------------------------------------------- 9 数据持久化
def case_data_persist():
    store = tc.Store()
    with store.lock:
        day = store.day()
        base = day["keys"]
        day["keys"] = base + 1234
        day["backspace"] = day.get("backspace", 0) + 7
        store.save()

    # 暂停：已存数据不受影响
    tc.LISTENER.pause()
    tc.on_key(0x41)
    tc.LISTENER.resume()
    reloaded = tc.Store()
    with reloaded.lock:
        got = reloaded.day()["keys"]
    check("9a pause-keeps-data", got == base + 1234, "keys=%d want=%d" % (got, base + 1234))

    # 再重启一次，值还在
    again = tc.Store()
    with again.lock:
        got2 = again.day()["keys"]
    check("9b restart-keep", got2 == base + 1234, "keys=%d" % got2)

    # 文件被写坏时不能崩，能兜住
    path = tc.DATA_FILE
    with open(path, "w", encoding="utf-8") as f:
        f.write("{ this is not json")
    broken = tc.Store()
    with broken.lock:
        alive = isinstance(broken.day()["keys"], int)
    check("9c broken-file-safe", alive, "loading broken json did not raise")


# ---------------------------------------------------------------- 10 落盘不丢
def case_flusher_no_loss():
    store = tc.Store()
    reset_listener()
    reset_pend()
    with store.lock:
        start_keys = store.day()["keys"]
    total = 0
    for round_no in range(3):
        for _ in range(1000):
            tc.on_key(0x41)
        total += 1000
        tc.flush_once(store)

    # 中途暂停一轮，暂停里按下的不该进账
    tc.LISTENER.pause()
    for _ in range(500):
        tc.on_key(0x41)
    tc.LISTENER.resume()
    tc.flush_once(store)

    with store.lock:
        got = store.day()["keys"] - start_keys
    with tc.PEND_LOCK:
        left = tc.PEND["keys"]
    check("10 flusher-no-loss", got == total and left == 0,
          "added=%d want=%d pending=%d" % (got, total, left))
    reset_pend()
    reset_listener()


def case_ui_status():
    """主界面四种状态都要有文字，不能只靠颜色区分。"""
    app = tc.App()
    try:
        app.ensure_ui()          # 只建不显，不会抢焦点
        seen = {}
        for state in (tc.ST_LISTEN, tc.ST_PAUSED, tc.ST_INIT, tc.ST_ERROR, tc.ST_QUIT):
            tc.LISTENER.set(state)
            app.refresh()
            seen[state] = (app.status_label.cget("text"),
                           app.status_label.cget("fg"),
                           app.toggle_btn.cget("text"))
        text_ok = all(tc.ST_TEXT[s] in seen[s][0] for s in seen)
        btn_ok = (seen[tc.ST_PAUSED][2] == "恢复监听"
                  and seen[tc.ST_LISTEN][2] == "暂停监听")
        distinct = len({v[0] for v in seen.values()}) == 5
        check("11 ui-status-text", text_ok and btn_ok,
              "toggle=%s/%s" % (seen[tc.ST_LISTEN][2], seen[tc.ST_PAUSED][2]))
        check("12 ui-status-distinct", distinct,
              " / ".join(seen[s][0] for s in seen))

        tid = tc.LISTENER.set(tc.ST_LISTEN)
        app.refresh()
        err_color = seen[tc.ST_ERROR][1]
        ok_color = seen[tc.ST_LISTEN][1]
        check("13 ui-error-not-green", err_color != ok_color,
              "%s vs %s" % (err_color, ok_color))

        app.hide()
        hidden = (app.root.state() == "withdrawn") and bool(app.root.winfo_exists())
        check("14 close-hides-not-exits", hidden, "state=%s" % app.root.state())
        app.show()
        back = app.root.state() != "withdrawn"
        check("15 reopen-same-window", back, "state=%s" % app.root.state())
        app.hide()
    finally:
        tc.LISTENER.set(tc.ST_LISTEN)
        if app.root is not None:
            try:
                app.root.destroy()
            except Exception:
                pass
            app.root = None


def main():
    for fn in (case_status_basics, case_pause_drop, case_concurrent_pause,
               case_tray_real, case_tray_fail, case_hook_start_stop,
               case_hook_before_fail, case_no_duplicate_hook,
               case_data_persist, case_flusher_no_loss, case_ui_status):
        try:
            fn()
        except Exception as e:
            import traceback
            traceback.print_exc()
            RESULTS.append((fn.__name__, False))
            print("%-20s : FAIL (exception %s)" % (fn.__name__, e))
    bad = [n for n, ok in RESULTS if not ok]
    print("RESULT:", "ALL EXPECTED" if not bad else "FAILED -> %s" % ", ".join(bad))
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())