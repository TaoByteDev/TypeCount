# -*- coding: utf-8 -*-
"""多语言（中文 / English）测试。

复跑方式（仓库根目录）：
    python tests/i18n_test.py

覆盖三件事：
  1 词表完整：每个 key 中英两列都有内容，英文列里不许混中文；
  2 语言解析优先级：环境变量 > settings.json > 系统界面语言；
  3 真界面：主窗口按钮/状态跟着语言变，统计卡片整张画布都是英文，
    切换语言后 settings.json 里留下选择。

窗口一律隐藏 / 屏幕外 / 不抢焦点，不注入键盘，数据写临时目录。
"""
import json
import os
import sys
import tkinter

import _tmpdir

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

BASE = _tmpdir.make("tc_i18n")
os.environ["TYPECOUNT_DIR"] = BASE
os.environ["TYPECOUNT_REPORT_HOUR"] = "3"
os.environ["TYPECOUNT_LANG"] = "zh"      # 起点固定，用例自己再切

import typecount as tc  # noqa: E402

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond)))
    print("%-30s : %s %s" % (name, "PASS" if cond else "FAIL", detail))


def has_cjk(s):
    return any("\u4e00" <= ch <= "\u9fff" for ch in s)


# ---------------------------------------------------------------- 1 词表
def case_str_table():
    bad_lang = [k for k, v in tc.STR.items() if set(v) != set(tc.LANGS)]
    check("str-pairs-complete", not bad_lang, "缺列: %s" % bad_lang[:5])

    empty = [k for k, v in tc.STR.items() if not all(str(v.get(l, "")).strip()
                                                   for l in tc.LANGS)]
    check("str-no-empty", not empty, "空值: %s" % empty[:5])

    # 英文列出现汉字，说明漏翻了。ui.lang 是例外：这个按钮显示的是
    # 「点它会变成哪门语言」，英文界面里就该写着“中文”
    cjk = [k for k, v in tc.STR.items()
           if k != "ui.lang" and has_cjk(v.get("en", ""))]
    check("str-en-no-cjk", not cjk, "英文列含中文: %s" % cjk[:5])

    # 隐私说明单独一张表，也要两列都在
    check("privacy-both-langs",
          all(tc.PRIVACY_NOTICE_TEXT.get(l) for l in tc.LANGS)
          and not has_cjk(tc.PRIVACY_NOTICE_TEXT["en"]))

    # 状态名：老的中文表原样保留（别的测试还认它），新接口跟语言走
    zh_ok = all(tc.STR[tc.ST_KEY[s]]["zh"] == tc.ST_TEXT[s] for s in tc.ST_TEXT)
    check("state-zh-unchanged", zh_ok)
    tc.set_language("en")
    en_names = [tc.state_text(s) for s in tc.ST_TEXT]
    tc.set_language("zh")
    check("state-en-distinct",
          len(set(en_names)) == len(en_names) and not any(has_cjk(x) for x in en_names),
          " / ".join(en_names))

    # 缺 key 时要把 key 原样吐出来，别静默变空串
    check("missing-key-echoes", tc.L("no.such.key") == "no.such.key")


# ---------------------------------------------------------------- 2 数字与时长
def case_formats():
    tc.set_language("zh")
    zh = (tc.human(12345), tc.fmt_dur(3725), tc.fmt_dur(90), tc.fmt_dur(5),
          tc.peak_range([0] * 24))
    tc.set_language("en")
    en = (tc.human(12345), tc.fmt_dur(3725), tc.fmt_dur(90), tc.fmt_dur(5),
          tc.peak_range([0] * 24))
    tc.set_language("zh")
    check("fmt-zh", zh[0] == "1.2 万" and "小时" in zh[1] and "秒" in zh[3]
          and zh[4] == "还没开始", str(zh))
    check("fmt-en", en[0] == "1.2k" and en[1] == "1h 02m" and en[2] == "1m"
          and en[3] == "5s" and en[4] == "Not yet", str(en))
    check("fmt-en-no-cjk", not any(has_cjk(x) for x in en), str(en))

    # 有数据时峰值区间两边一样，都是 24 小时制
    hourly = [0] * 24
    hourly[14] = 50
    check("peak-range-same", tc.peak_range(hourly) == "14:00 - 15:00")


# ---------------------------------------------------------------- 3 语言解析
def case_resolve():
    old = os.environ.get("TYPECOUNT_LANG")

    os.environ["TYPECOUNT_LANG"] = "en"
    check("env-en-wins", tc.resolve_language({"language": "zh"}) == "en")

    os.environ["TYPECOUNT_LANG"] = "zh-cn"
    check("env-alias-zh", tc.resolve_language({"language": "en"}) == "zh")

    os.environ.pop("TYPECOUNT_LANG", None)
    check("settings-zh", tc.resolve_language({"language": "zh"}) == "zh")
    check("settings-en", tc.resolve_language({"language": "en"}) == "en")
    auto = tc.resolve_language({"language": "auto"})
    check("auto-falls-back", auto in tc.LANGS, "auto=%s" % auto)
    check("garbage-settings", tc.resolve_language({"language": "klingon"}) in tc.LANGS)

    if old is None:
        os.environ.pop("TYPECOUNT_LANG", None)
    else:
        os.environ["TYPECOUNT_LANG"] = old


def case_settings_clean():
    clean = tc._clean_settings({"language": "en"})
    check("clean-keep-en", clean["language"] == "en")
    check("clean-default-auto",
          tc._clean_settings({})["language"] == "auto")
    check("clean-reject-garbage",
          tc._clean_settings({"language": "xx"})["language"] == "auto")
    check("clean-reject-nonstr",
          tc._clean_settings({"language": 5})["language"] == "auto")

    s = tc.load_settings(force=True)
    s["language"] = "en"
    ok = tc.save_settings(s)
    back = tc.load_settings(force=True)
    check("settings-roundtrip", ok and back.get("language") == "en",
          "saved=%s read=%s" % (ok, back.get("language")))
    s["language"] = "auto"
    tc.save_settings(s)
    tc.load_settings(force=True)


# ---------------------------------------------------------------- 4 真界面
def fresh_store():
    store = tc.Store()
    with store.lock:
        day = store.day()
        day["keys"] = 8800
        day["backspace"] = 120
        day["active_seconds"] = 3600.0
        day["report_shown"] = False
        day["apps"] = {"chrome.exe": 600, "Code.exe": 200}
        hourly = [0] * 24
        for h in (9, 10, 14, 15, 16, 16, 17, 20):
            hourly[h] = 300
        day["hourly"] = hourly
        store.save()
    return store


def canvas_texts(lang):
    """同一条数据、两种语言各画一次，把画布上的文字全收回来。"""
    tc.set_language(lang)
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
                spec = spec.split("+")[0] + "+4000+4000"
            return orig_tk.geometry(self, spec)

        def focus_force(self):
            pass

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
            cv = [w for w in self.winfo_children()
                  if isinstance(w, tkinter.Canvas)][0]
            texts = []
            for item in cv.find_all():
                if cv.type(item) == "text":
                    texts.append(cv.itemcget(item, "text"))
            out["texts"] = texts
            out["title"] = self.title()
            out["chip"] = cv.bbox([i for i in cv.find_all()
                                   if cv.type(i) == "text"][:6][-1])
        except Exception as e:
            out["error"] = "%s: %s" % (type(e).__name__, e)
        finally:
            try:
                self.destroy()
            except Exception:
                pass

    tkinter.Tk = QuietTk
    tkinter.Misc.mainloop = probe_loop
    os.environ["TYPECOUNT_THEME"] = "light"
    try:
        tc.render_report(fresh_store(), tc.today_key(), on_ready=None)
    finally:
        tkinter.Tk = orig_tk
        tkinter.Misc.mainloop = orig_loop
        os.environ.pop("TYPECOUNT_THEME", None)
    return out


def case_report_canvas():
    zh = canvas_texts("zh")
    en = canvas_texts("en")
    tc.set_language("zh")

    if zh.get("error") or en.get("error"):
        check("report-render", False, "%s / %s" % (zh.get("error"), en.get("error")))
        return

    zt, et = zh["texts"], en["texts"]
    check("report-zh-labels",
          any("今天一共打了" == t for t in zt) and "知道了" in zt
          and "复制文字版" in zt and "全天分布" in zt,
          " | ".join(zt[:6]))
    check("report-en-labels",
          any("Typed today" == t for t in et) and "Got it" in et
          and "Copy as text" in et and "By hour" in et
          and "Where you typed" in et,
          " | ".join(et[:6]))
    # 英文界面里只要出现汉字，就是漏翻译
    leaked = [t for t in et if has_cjk(t)]
    check("report-en-no-cjk", not leaked, "漏翻: %s" % leaked[:5])
    check("report-title-tracked", zh["title"] != en["title"],
          "%s / %s" % (zh["title"], en["title"]))


def case_app_toggle():
    tc.set_language("zh")
    app = tc.App()
    try:
        app.ensure_ui()
        tc.LISTENER.set(tc.ST_LISTEN)
        app.refresh()
        zh_state = (app.status_label.cget("text"), app.toggle_btn.cget("text"),
                    app.sub_label.cget("text"))
        app.toggle_language()
        app.refresh()
        en_state = (app.status_label.cget("text"), app.toggle_btn.cget("text"),
                    app.sub_label.cget("text"))
        saved = json.loads(open(tc.SETTINGS_FILE, "r", encoding="utf-8").read())
        app.toggle_language()
        back = tc.LANG[0]
        check("toggle-state-zh",
              zh_state[0] == "● 正在监听" and zh_state[1] == "暂停监听"
              and "次按键" in zh_state[2], str(zh_state))
        check("toggle-state-en",
              en_state[0] == "● Tracking" and en_state[1] == "Pause"
              and "keys" in en_state[2] and not has_cjk(en_state[2]), str(en_state))
        check("toggle-persisted", saved.get("language") == "en", str(saved))
        check("toggle-back-zh", back == "zh")
        check("toggle-widgets-alive",
              app.status_label is not None and app.toggle_btn is not None)
    finally:
        tc.LISTENER.set(tc.ST_LISTEN)
        if app.root is not None:
            try:
                app.root.destroy()
            except Exception:
                pass
            app.root = None
    s = tc.load_settings(force=True)
    s["language"] = "auto"
    tc.save_settings(s)


def case_source_no_hardcoded():
    """源码里这几处必须走词表，别再写死中文——静态兜一道。"""
    src = open(os.path.join(ROOT, "typecount.py"), "r", encoding="utf-8").read()
    must = ['L("report.ok")', 'L("report.copy")', 'L("tray.menu_open")',
            'L("ui.pause")', 'L("ui.resume")', 'L("tray.paused_suffix")',
            'L("msg.start_fail")', 'L("stop.unexpected")', "state_text("]
    missing = [m for m in must if src.count(m) < 1]
    check("source-uses-words", not missing, "缺: %s" % missing)
    # 老的写死写法不该再出现
    gone = ['root.title("打字统计")', 'text="知道了"', 'text="复制文字版"',
            'print("没有在跑：找不到 pid 记录")']
    left = [g for g in gone if g in src]
    check("source-no-legacy", not left, "残留: %s" % left)


def main():
    case_str_table()
    case_formats()
    case_resolve()
    case_settings_clean()
    case_report_canvas()
    case_app_toggle()
    case_source_no_hardcoded()

    failed = [n for n, ok in RESULTS if not ok]
    print("\n共 %d 条，失败 %d 条" % (len(RESULTS), len(failed)))
    print("RESULT: %s" % ("ALL EXPECTED" if not failed else "FAILED: " + ", ".join(failed)))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
