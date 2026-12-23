"""TypeCount 界面测试。

复跑方式（在仓库根目录）：
    python tests/ui_test.py

覆盖 GPT v1.2.0 复审要求补的界面用例：
 1 ok-click      : 点「知道了」文字本身能关窗（原来只有多边形有绑定）
 2 copy-click    : 点「复制文字版」文字本身能复制到剪贴板
 3 copy-revert   : 复制 1.2 秒后按钮文字自己变回来
 4 hover-text    : 鼠标压在文字上也有悬停反馈，移开恢复
 5 theme-light   : 强制浅色，画布底色与配色正确
 6 theme-dark    : 强制深色，画布底色与配色正确
 7 rows-0 / 8 rows-1 / 9 rows-4 : 零条、一条、四条应用时的布局与高度

约定与并发测试一致：窗口建好就隐藏，不抢焦点、不注入按键；数据写临时目录。
"""
import os
import shutil
import sys
import tempfile
import time

import _tmpdir

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

BASE = _tmpdir.make("tc_ui")   # 本次独占目录，只删这一份（v1.4.6）
os.environ["TYPECOUNT_DIR"] = BASE
os.environ["TYPECOUNT_REPORT_HOUR"] = "3"
# 用例按中文文案找按钮（「知道了」「复制文字版」），语言钉死 zh
os.environ["TYPECOUNT_LANG"] = "zh"

import tkinter  # noqa: E402

import typecount as tc  # noqa: E402

# 两张主题下 render_report 里写死的底色，测试直接对照
LIGHT_BG = "#eef1f6"
DARK_BG = "#0d0f14"


def fresh_store(apps=None, keys=8800):
    """造一份当天的数据，应用分布按传入列表。"""
    store = tc.Store()
    with store.lock:
        day = store.day()
        day["keys"] = keys
        day["backspace"] = 120
        day["active_seconds"] = 3600.0
        day["report_shown"] = False
        day["apps"] = dict(apps or {})
        hourly = [0] * 24
        for h in (9, 10, 14, 15, 16, 16, 17, 20):
            hourly[h] = 300
        day["hourly"] = hourly
        store.save()
    return store


def run_ui(store, theme, probe, date_key=None):
    """跑一次 render_report，把真窗口交给 probe 检查，结束自己关掉。

    窗口必须真的 map 起来，画布才对坐标做命中测试（隐藏的窗口收不到
    合成的鼠标事件，测出来全是假的「没反应」）。所以这里让窗口存在、
    但透明 + 屏幕外 + 不抢焦点，肉眼和键盘都不会被打断。

    probe(root, canvas) 返回 dict，里面放要断言的观察值。
    """
    os.environ["TYPECOUNT_THEME"] = theme
    out = {}
    orig_tk = tkinter.Tk
    orig_loop = tkinter.Misc.mainloop

    class QuietTk(orig_tk):
        def __init__(self, *a, **k):
            orig_tk.__init__(self, *a, **k)
            try:
                orig_tk.attributes(self, "-alpha", 0.0)
            except Exception:
                pass

        def geometry(self, spec=None):
            if spec:
                head = spec.split("+")[0]
                spec = head + "+4000+4000"     # 挪到屏幕外
            return orig_tk.geometry(self, spec)

        def focus_force(self):
            pass                                # 不抢焦点

        def lift(self):
            pass

        def attributes(self, *a, **k):
            if a and a[0] == "-topmost":
                return
            return orig_tk.attributes(self, *a, **k)

    def probe_loop(self, n=0):
        try:
            self.update()
            self.update_idletasks()
            cv = [w for w in self.winfo_children() if isinstance(w, tkinter.Canvas)][0]
            out.update(probe(self, cv) or {})
        except Exception as e:       # 探针自己炸了也要把窗口收掉
            out["error"] = "%s: %s" % (type(e).__name__, e)
        finally:
            try:
                self.destroy()
            except Exception:
                pass

    tkinter.Tk = QuietTk
    tkinter.Misc.mainloop = probe_loop
    try:
        tc.render_report(store, date_key or tc.today_key(), on_ready=None)
    finally:
        tkinter.Tk = orig_tk
        tkinter.Misc.mainloop = orig_loop
        os.environ.pop("TYPECOUNT_THEME", None)
    return out


def pick(cv, tag, kind):
    for item in cv.find_withtag(tag):
        if cv.type(item) == kind:
            return item
    return None


def center(cv, item):
    x0, y0, x1, y1 = cv.bbox(item)
    return (x0 + x1) / 2, (y0 + y1) / 2


def whitebox(height):
    """按可数的事实做断言，不比对像素。"""
    return height > 0


def deep_get(store, field):
    with store.lock:
        return store.day()[field]


def test_ok_click():
    """点「知道了」的文字中心：窗口必须真的关掉，进程不能崩。

    这条同时守住一个真机 bug：在画布 item 绑定里直接 destroy 顶层窗口，
    Tcl 会在派发栈里踩已释放的结构，进程 panic（0xC0000003）。
    所以按钮里的关窗走 after_idle，这条用例真点、真关、真退出。
    """
    store = fresh_store()
    seen = {}

    def probe(root, cv):
        text = pick(cv, "btn_ok", "text")
        seen["hit_text"] = text is not None
        seen["text_tagged"] = ("btn_ok" in cv.gettags(text)) if text else False
        x, y = center(cv, text)
        cv.event_generate("<Button-1>", x=int(x), y=int(y))
        root.update()
        try:
            seen["closed"] = root.winfo_exists() == 0
        except tkinter.TclError:
            seen["closed"] = True      # 窗口没了，连 winfo 都问不到
        return seen

    res = run_ui(store, "light", probe)
    return res.get("hit_text"), res.get("text_tagged"), res.get("closed"), res.get("error")


def test_copy_click_and_revert():
    """点「复制文字版」文字中心：剪贴板要有内容，按钮先变「已复制」，1.2 秒后变回来。"""
    store = fresh_store()
    seen = {}

    def probe(root, cv):
        text = pick(cv, "btn_copy", "text")
        seen["text_tagged"] = ("btn_copy" in cv.gettags(text)) if text else False
        x, y = center(cv, text)
        cv.event_generate("<Button-1>", x=int(x), y=int(y))
        root.update()
        seen["label"] = cv.itemcget(text, "text")
        try:
            seen["clip"] = root.clipboard_get()
        except tkinter.TclError:
            seen["clip"] = ""
        # 等 1.2 秒那个 after 跑完
        until = time.time() + 1.6
        while time.time() < until:
            root.update()
            time.sleep(0.05)
        seen["label_after"] = cv.itemcget(text, "text")
        return seen

    res = run_ui(store, "light", probe)
    return (res.get("text_tagged"), res.get("label"), res.get("label_after"),
            bool(res.get("clip")), res.get("error"))


def test_hover_text():
    """鼠标压住按钮文字：背景那块要变色，移开恢复。"""
    store = fresh_store()
    seen = {}

    def probe(root, cv):
        text = pick(cv, "btn_copy", "text")
        bg = pick(cv, "btn_copy_bg", "polygon")
        seen["base"] = cv.itemcget(bg, "fill")
        x, y = center(cv, text)
        cv.event_generate("<Enter>", x=int(x), y=int(y))
        root.update()
        seen["hover"] = cv.itemcget(bg, "fill")
        seen["cursor"] = cv.cget("cursor")
        cv.event_generate("<Leave>", x=int(x), y=int(y))
        root.update()
        seen["back"] = cv.itemcget(bg, "fill")
        return seen

    res = run_ui(store, "light", probe)
    return (res.get("base"), res.get("hover"), res.get("back"),
            res.get("cursor"), res.get("error"))


def test_theme(theme, want_bg):
    store = fresh_store()

    def probe(root, cv):
        return {"bg": cv.cget("bg"), "items": len(cv.find_all())}

    res = run_ui(store, theme, probe)
    return res.get("bg"), res.get("items"), res.get("error"), want_bg


def test_rows(n):
    """n 条应用分布下的布局：窗口高度随条数变，0 条显示占位文案。"""
    apps = {}
    for name in ["msedge.exe", "Code.exe", "notepad.exe", "javaw.exe"][:n]:
        apps[name] = 1000 - 100 * len(apps)
    store = fresh_store(apps=apps, keys=4000)
    seen = {}

    def probe(root, cv):
        texts = [cv.itemcget(i, "text") for i in cv.find_all() if cv.type(i) == "text"]
        seen["h"] = root.winfo_reqheight()
        seen["placeholder"] = any("还没有记录" == t for t in texts)
        seen["bars"] = len([i for i in cv.find_withtag("all") if cv.type(i) == "polygon"])
        seen["error_in_window"] = None
        return seen

    res = run_ui(store, "light", probe)
    return res.get("h"), res.get("placeholder"), res.get("bars"), res.get("error")


def main():
    fails = []

    a, b, c, err = test_ok_click()
    print("[1] ok-click     : text=%s tagged=%s closed=%s %s"
          % (a, b, c, "" if not err else "ERR " + err))
    if not (a is True and b is True and c is True):
        fails.append("1")

    t, lbl, lbl2, clip, err = test_copy_click_and_revert()
    print("[2] copy-click   : tagged=%s label=%r -> %r clipboard=%s %s"
          % (t, lbl, lbl2, clip, "" if not err else "ERR " + err))
    if not (t is True and lbl == "已复制" and lbl2 == "复制文字版" and clip):
        fails.append("2")

    base, hov, back, cur, err = test_hover_text()
    print("[3] hover-text   : base=%s hover=%s back=%s cursor=%r %s"
          % (base, hov, back, cur, "" if not err else "ERR " + err))
    if not (hov != base and back == base and cur == "hand2"):
        fails.append("3")

    bg, items, err, want = test_theme("light", LIGHT_BG)
    print("[4] theme-light  : bg=%s (want %s) items=%s %s"
          % (bg, want, items, "" if not err else "ERR " + err))
    if not (bg == want and items and items > 20):
        fails.append("4")

    bg, items, err, want = test_theme("dark", DARK_BG)
    print("[5] theme-dark   : bg=%s (want %s) items=%s %s"
          % (bg, want, items, "" if not err else "ERR " + err))
    if not (bg == want and items and items > 20):
        fails.append("5")

    heights = {}
    for n in (0, 1, 4):
        h, placeholder, bars, err = test_rows(n)
        heights[n] = h
        print("[6.%d] rows-%d    : height=%s placeholder=%s polygons=%s %s"
              % (n, n, h, placeholder, bars, "" if not err else "ERR " + err))
        if err or not whitebox(h or 0):
            fails.append("6.%d" % n)
        if n == 0 and not placeholder:
            fails.append("6.0")
        if n == 4 and placeholder:
            fails.append("6.4")

    # 零条时用一行占位文案顶着，所以高度与一条相同；四条要更高
    grew = heights.get(4, 0) > heights.get(1, 0) == heights.get(0, 0)
    print("[7] rows-grow    : 4 条更高、0 与 1 条等高 -> %s (%s/%s/%s)"
          % (grew, heights.get(0), heights.get(1), heights.get(4)))
    if not grew:
        fails.append("7")

    # 顺带确认底线上没被改坏：不注入按键、不联网
    src = open(os.path.join(ROOT, "typecount.py"), encoding="utf-8").read()
    banned = ["keybd_event", "SendInput", "SendKeys", "socket.", "urllib", "requests.", "http.client"]
    hits = [w for w in banned if w in src]
    print("[8] no-inject-net: hits=%s" % (hits or "none"))
    if hits:
        fails.append("8")

    ok_all = not fails
    print("RESULT:", "ALL EXPECTED" if ok_all else "FAILED " + ",".join(fails))
    return 0 if ok_all else 1


if __name__ == "__main__":
    sys.exit(main())