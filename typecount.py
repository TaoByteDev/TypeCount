# -*- coding: utf-8 -*-
"""
打字统计 TypeCount  v1.5.2
----------------
后台静默监听全局按键（中文、英文、数字、符号、表情面板全都算），
每 5 秒把增量落盘，每晚 22:00 弹出「今天打了多少」。

许可证：MIT（v1.4.8 起；v1.4.7 及更早的已发布版本为 GPL-3.0）

v1.5.0 起界面支持中文 / English：默认跟系统界面语言走，也可以在主界面右上角
一键切换，或用环境变量 TYPECOUNT_LANG=zh|en 钉死。

v1.5.1：按住不放不再被系统自动重复灌成一大片数字；开始菜单、输入法这类
Windows 外壳窗口不再占「程序」榜（按键总数照算）。

v1.5.2：钩子回调超过 200ms 就写一行日志（配合「收不到按键」那条，
能判断卡顿是在本程序前面还是后面）；重装钩子的冷却从 5 分钟拉到 30 分钟，
鼠标一动就误判重装的情况不再频繁发生。

用法：
    pythonw typecount.py            后台常驻
    pythonw typecount.py --report   立刻看今天统计
    python typecount.py --stats     终端打印今天数字（调试用）
    python typecount.py --install   安装开机自启
    python typecount.py --version   看版本
"""
import ctypes
import ctypes.wintypes as wt
import datetime as dt
import gc
import json
import math
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
import traceback

VERSION = "1.5.2"

REPORT_HOUR = int(os.environ.get("TYPECOUNT_REPORT_HOUR", "22"))
FLUSH_SEC = 5.0
CHECK_SEC = 10.0
KEEP_DAYS = 400
TOPN = 4

# ---------------------------------------------------------------- 多语言
# 界面上的每一句人话都放这张表，key 只写一次，语言一行一列。
# 加一门新语言：每条补一列，再把语言码加进 LANGS 就行，代码别处不用动。
LANGS = ("zh", "en")
LANG = ["zh"]        # 当前生效语言；resolve_language() 在启动时定下来

STR = {
    # 应用名与托盘
    "app.name": {"zh": "打字统计", "en": "TypeCount"},
    "tray.paused_suffix": {"zh": "（已暂停）", "en": " (paused)"},
    "tray.menu_open": {"zh": "打开主界面", "en": "Open window"},
    "tray.menu_pause": {"zh": "暂停监听", "en": "Pause tracking"},
    "tray.menu_resume": {"zh": "恢复监听", "en": "Resume tracking"},
    "tray.menu_status": {"zh": "查看当前监听状态", "en": "Status"},
    "tray.menu_quit": {"zh": "退出程序", "en": "Quit"},

    # 监听状态
    "state.init": {"zh": "初始化中", "en": "Starting"},
    "state.listening": {"zh": "正在监听", "en": "Tracking"},
    "state.paused": {"zh": "已暂停", "en": "Paused"},
    "state.error": {"zh": "监听异常", "en": "Hook error"},
    "state.quitting": {"zh": "正在退出", "en": "Quitting"},
    "status.current": {"zh": "当前状态：%s", "en": "Status: %s"},
    "status.paused_dropped": {
        "zh": "，暂停期间已忽略 %d 次按键（不算丢失）",
        "en": " — %d keypresses ignored while paused (not lost)"},

    # 主窗口
    "ui.starting": {"zh": "初始化中", "en": "Starting"},
    "ui.unit_keys": {"zh": "次按键", "en": "keys"},
    "ui.sub_count": {"zh": "次按键 · 删除 %d 次", "en": "keys · %d backspaces"},
    "ui.pause": {"zh": "暂停监听", "en": "Pause"},
    "ui.resume": {"zh": "恢复监听", "en": "Resume"},
    "ui.today": {"zh": "查看今天", "en": "Today"},
    "ui.quit": {"zh": "退出", "en": "Quit"},
    "ui.hint": {"zh": "关掉这个窗口只是收进托盘，统计继续跑",
                "en": "Closing this window only hides it to the tray; counting keeps running"},
    "ui.apps_check": {"zh": "记录前台程序名（只记 exe 名，不记窗口标题和输入内容）",
                      "en": "Record foreground app names (exe name only, no window titles or typed text)"},
    # 切换按钮显示的是“点它会变成哪门语言”
    "ui.lang": {"zh": "English", "en": "中文"},
    "ui.settings_fail_title": {"zh": "设置没保存", "en": "Settings not saved"},
    "ui.settings_fail_body": {
        "zh": "这个开关没能写进磁盘，已恢复成原来的状态。\n可能是磁盘满或数据目录不可写，稍后再试。",
        "en": "That switch could not be written to disk, so it was reverted.\nThe disk may be full or the data folder unwritable. Try again later."},
    "ui.privacy_title": {"zh": "打字统计 · 隐私说明", "en": "TypeCount · Privacy"},

    # 统计卡片
    "report.date_md": {"zh": "%d 月 %d 日", "en": "%s %d"},
    "report.weekday": {"zh": "周%s", "en": "%s"},
    "report.generated": {"zh": "%s 生成", "en": "%s"},
    "report.today": {"zh": "今天一共打了", "en": "Typed today"},
    "report.keys_unit": {"zh": "次按键", "en": "keys"},
    "report.cmp_up": {"zh": "▲ 比昨天多 %s（+%.0f%%）", "en": "▲ %s more than yesterday (+%.0f%%)"},
    "report.cmp_down": {"zh": "▼ 比昨天少 %s（-%.0f%%）", "en": "▼ %s fewer than yesterday (-%.0f%%)"},
    "report.cmp_none": {"zh": "· 昨天没有记录", "en": "· no data yesterday"},
    "report.peak": {"zh": "最忙时段", "en": "Busiest"},
    "report.backspace": {"zh": "删除键", "en": "Backspace"},
    "report.active": {"zh": "动着的时间", "en": "Active"},
    "report.times": {"zh": "%d 次", "en": "%d"},
    "report.hourly": {"zh": "全天分布", "en": "By hour"},
    "report.hourly_peak": {"zh": "峰值 %s 次", "en": "peak %s"},
    "report.apps": {"zh": "主要在哪儿打的", "en": "Where you typed"},
    "report.no_data": {"zh": "还没有记录", "en": "No data yet"},
    "report.ok": {"zh": "知道了", "en": "Got it"},
    "report.copy": {"zh": "复制文字版", "en": "Copy as text"},
    "report.copied": {"zh": "已复制", "en": "Copied"},
    "report.footer": {"zh": "含中英文、数字、标点、表情面板的全部按键",
                      "en": "Counts every key: letters, digits, punctuation, emoji"},
    "report.copy_body": {"zh": "%s 打字统计\n一共 %d 次按键，删除 %d 次\n最忙时段 %s\n动着的时间 %s",
                         "en": "TypeCount %s\n%d keys, %d backspaces\nBusiest %s\nActive %s"},

    # 数字与时长单位
    "unit.wan": {"zh": "%.1f 万", "en": "%.1fk"},
    "unit.hour_min": {"zh": "%d 小时 %d 分", "en": "%dh %02dm"},
    "unit.min": {"zh": "%d 分钟", "en": "%dm"},
    "unit.sec": {"zh": "%d 秒", "en": "%ds"},
    "unit.not_started": {"zh": "还没开始", "en": "Not yet"},

    # 启动期弹窗
    "msg.start_fail": {
        "zh": "打字统计启动失败：托盘或键盘钩子没能初始化。\n\n"
              "程序会安全退出，不会留下后台监听。\n"
              "想只用后台统计、不要托盘，可以用 --headless 启动。",
        "en": "TypeCount failed to start: the tray icon or the keyboard hook could not be initialized.\n\n"
              "The program will exit safely and leave nothing running in the background.\n"
              "To count in the background without a tray icon, start it with --headless."},
    "msg.already_running": {
        "zh": "打字统计已经在运行了，不会重复启动。\n\n",
        "en": "TypeCount is already running, so a second copy was not started.\n\n"},
    "msg.other_session": {
        "zh": "打字统计已经在另一个登录会话里运行了。\n\n"
              "两个实例同时写一份统计数据会互相覆盖，所以这次不启动。\n",
        "en": "TypeCount is already running in another sign-in session.\n\n"
              "Two instances writing the same stats file would overwrite each other, so this copy was not started.\n"},
    "msg.running_hint": {
        "zh": "如果托盘里看不到图标，可以用任务管理器确认一下，或先执行 --stop 再启动。",
        "en": "If the tray icon is missing, check Task Manager, or run --stop and start again."},

    # 命令行
    "cli.date": {"zh": "日期:", "en": "Date:"},
    "cli.keys": {"zh": "按键:", "en": "Keys:"},
    "cli.backspace": {"zh": "退格:", "en": "Backspace:"},
    "cli.active": {"zh": "活跃秒:", "en": "Active seconds:"},
    "cli.peak": {"zh": "最忙时段:", "en": "Busiest:"},
    "cli.apps": {"zh": "应用:", "en": "Apps:"},
    "cli.report_shown": {"zh": "已经弹过报告:", "en": "Report shown:"},
    "cli.forget_none": {"zh": "没有应用名记录需要清除", "en": "No app-name records to clear"},
    "cli.forget_dry": {"zh": "将会删除 %d 天里的 %d 条应用名统计（按键、退格、时段不受影响）",
                       "en": "Would remove %d app-name entries across %d days (keys, backspaces and hourly data unaffected)"},
    "cli.forget_done": {"zh": "已删除 %d 天里的 %d 条应用名统计；按键、退格、时段数据未改动",
                        "en": "Removed %d app-name entries across %d days; keys, backspaces and hourly data unchanged"},
    "cli.forget_confirm": {"zh": "确认清除请再执行一次并加 --yes：python typecount.py --forget-apps --yes",
                           "en": "Run it again with --yes to confirm: python typecount.py --forget-apps --yes"},
    "cli.no_stats": {"zh": "还没有统计数据", "en": "No stats yet"},

    # --stop 的输出
    "stop.unexpected": {
        "zh": "停止操作遇到未预期的错误（已记录到 error.log）。没有结束任何进程，pid 文件保留；"
              "可以重试一次，或用任务管理器按 pid 手动处理。",
        "en": "Stop hit an unexpected error (logged to error.log). No process was ended and the pid file was kept; "
              "retry once, or end the process by pid in Task Manager."},
    "stop.no_pid": {"zh": "没有在跑：找不到 pid 记录",
                    "en": "Not running: no pid file found"},
    "stop.rec_corrupt": {
        "zh": "daemon.pid 的内容已经损坏（空文件、不是数字、负数 PID 或读取失败），"
              "读不出有效的进程号。没有结束任何进程，这份记录原样保留。\n"
              "处理办法：确认后台统计没在跑之后，直接删除 daemon.pid，再重新启动一次"
              "后台统计；如果后台统计还在跑，请用任务管理器按名字结束 python.exe / "
              "pythonw.exe 对应的统计进程。",
        "en": "daemon.pid is corrupt (empty file, not a number, negative pid, or unreadable), "
              "so there is no usable process id. No process was ended and the file was kept as is.\n"
              "What to do: once you are sure the counter is not running, delete daemon.pid and "
              "start it again; if it is still running, end the python.exe / pythonw.exe process "
              "by name in Task Manager."},
    "stop.legacy": {
        "zh": "pid %d 的记录是旧格式（只有 pid、没有创建时间）。pid 会被系统复用，"
              "只凭 pid 和脚本路径没法确认它是不是统计进程，所以没有动它，记录保留。\n"
              "处理办法：用任务管理器结束 pid %d 后重新启动一次统计（新版会把记录写成两行）；"
              "确认没有统计在跑时，也可以删除 daemon.pid。",
        "en": "The record for pid %d is the old format (pid only, no creation time). Pids get "
              "reused, so a pid plus script path cannot prove this is the counting process; it "
              "was left alone and the record kept.\n"
              "What to do: end pid %d in Task Manager and start the counter again (new versions "
              "write two lines); if you are sure nothing is running, you may delete daemon.pid."},
    "stop.bad_format": {
        "zh": "pid %d 的记录格式不合规（多余行、空行、或创建时间非法）。无法确认它"
              "是不是统计进程，没有动它，记录保留。\n"
              "处理办法：用任务管理器结束 pid %d 后重新启动一次统计（新版会写入严格两行）；"
              "确认没有统计在跑时，也可以删除 daemon.pid。",
        "en": "The record for pid %d is malformed (extra lines, blank lines, or an invalid "
              "creation time). It cannot be confirmed as the counting process, so it was left "
              "alone and the record kept.\n"
              "What to do: end pid %d in Task Manager and start the counter again (new versions "
              "write exactly two lines); if you are sure nothing is running, you may delete daemon.pid."},
    "stop.pid_gone": {"zh": "pid %d 对应的进程已经不存在，清掉残留的 pid 记录",
                      "en": "Pid %d no longer exists; removed the stale pid record"},
    "stop.untrusted": {
        "zh": "pid %s 的记录不可信，且打不开这个进程（Win32 错误码 %d），无法确认它是否"
              "存在；没有动任何进程，记录保留",
        "en": "The record for pid %s is untrustworthy and the process cannot be opened "
              "(Win32 error %d), so its existence is unconfirmed; nothing was touched and the "
              "record was kept"},
    "stop.no_perm": {
        "zh": "没有权限访问 pid %d（Win32 错误码 5）：进程可能属于其他用户或"
              "以管理员身份运行。无法确认身份，也没有动它，pid 文件保留。",
        "en": "No permission to open pid %d (Win32 error 5): it may belong to another user or "
              "run as administrator. Its identity is unconfirmed, nothing was touched and the "
              "pid file was kept."},
    "stop.open_fail": {
        "zh": "打不开 pid %d（Win32 错误码 %d），无法确认身份；没有动它，pid 文件保留",
        "en": "Cannot open pid %d (Win32 error %d), so its identity is unconfirmed; nothing was "
              "touched and the pid file was kept"},
    "stop.foreign": {
        "zh": "pid %d 现在被别的进程占用了（不是统计进程），没有动它，"
              "清掉过期的 pid 记录",
        "en": "Pid %d is now used by another process (not ours); it was left alone and the "
              "stale pid record was removed"},
    "stop.unknown": {
        "zh": "无法确认 pid %d 是不是统计进程（读取失败）；没有动任何进程，"
              "pid 文件保留。可以用任务管理器看一下这个 pid，或稍后重试。",
        "en": "Cannot confirm that pid %d is the counting process (read failed); nothing was "
              "touched and the pid file was kept. Check that pid in Task Manager, or retry later."},
    "stop.term_fail": {
        "zh": "结束进程失败（Win32 错误码 %d）；pid 文件保留，可以重试一次，"
              "或用任务管理器手动结束 pid %d",
        "en": "Ending the process failed (Win32 error %d); the pid file was kept — retry once, "
              "or end pid %d manually in Task Manager"},
    "stop.ok": {"zh": "已停止统计：pid %d", "en": "Stopped: pid %d"},
    "stop.timeout": {
        "zh": "已经请求结束，但 pid %d 在 %s 秒内还没退出；无法确认已停止，"
              "pid 文件保留，稍后再试一次",
        "en": "Exit was requested but pid %d had not exited within %s seconds; stopping is "
              "unconfirmed, the pid file was kept — try again later"},
    "stop.wait_err": {
        "zh": "等待 pid %d 退出时出错（返回码 %d），无法确认已停止；pid 文件保留",
        "en": "Error while waiting for pid %d to exit (code %d); stopping is unconfirmed and "
              "the pid file was kept"},
}

# 隐私说明：security_r1_test 会按名字找这个常量，所以保留原名，值改成多语言。
PRIVACY_NOTICE_TEXT = {
    "zh": "打字统计只做三件事：数你按了多少次键、按了多少次退格、每个小时按了多少次。\n\n"
          "默认还会记下前台程序的 exe 名（比如 chrome.exe），用来告诉你主要在哪儿打字；"
          "这个可以在主界面关掉，关掉后不再采集。\n\n"
          "不记录你打了什么字，不记录窗口标题，不联网，不上传，不读剪贴板。"
          "全部数据只存在本机数据目录里的 stats.json 和 error.log 里，随时可以整个删掉。\n\n"
          "不想保留程序名，可以在主界面取消勾选「记录前台程序名」；"
          "历史里的程序名可以用 --forget-apps 清除。",
    "en": "TypeCount does exactly three things: it counts how many keys you press, how many "
          "backspaces you press, and how many keys you press in each hour of the day.\n\n"
          "By default it also records the exe name of the foreground app (for example chrome.exe) "
          "so it can tell you where you type the most. You can turn that off in the main window; "
          "once off, it is no longer collected.\n\n"
          "It never records what you type, never records window titles, never goes online, never "
          "uploads anything and never reads the clipboard. Everything stays in stats.json and "
          "error.log inside the local data folder, and you can delete the whole folder at any time.\n\n"
          "If you would rather not keep app names, untick \"Record foreground app names\" in the "
          "main window; older app names can be erased with --forget-apps.",
}


def L(key, **kw):
    """取当前语言的一句文案。缺语言时退回中文，缺 key 时把 key 原样吐出来，方便发现漏翻。"""
    row = STR.get(key)
    if not row:
        return key
    s = row.get(LANG[0]) or row.get("zh") or key
    if kw:
        try:
            return s % kw
        except (TypeError, ValueError):
            return s
    return s


def detect_system_language():
    """看 Windows 界面语言：中文（含繁体、香港、新加坡）→ zh，其余 → en。"""
    try:
        langid = kernel32.GetUserDefaultUILanguage()
        return "zh" if (langid & 0xFF) == 0x04 else "en"
    except Exception:
        return "en"


def resolve_language(settings=None):
    """优先级：环境变量 TYPECOUNT_LANG > settings.json 的 language > 系统界面语言。"""
    env = (os.environ.get("TYPECOUNT_LANG") or "").strip().lower()
    if env in LANGS:
        return env
    if env in ("zh-cn", "zh_cn", "zh-hans", "zh-hant", "zh-tw", "chinese", "cn"):
        return "zh"
    if env in ("en-us", "en_us", "english"):
        return "en"
    if env:
        return "en"
    if settings is None:
        try:
            settings = load_settings()
        except Exception:
            settings = {}
    want = str(settings.get("language") or "auto").strip().lower()
    if want in LANGS:
        return want
    return detect_system_language()


def set_language(code=None):
    """定下当前语言；code 为空就按优先级自己算。返回最终语言码。"""
    if code is None:
        code = resolve_language()
    LANG[0] = code if code in LANGS else "en"
    return LANG[0]


user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WH_KEYBOARD_LL = 13
WM_KEYDOWN = 0x0100
WM_SYSKEYDOWN = 0x0104
WM_KEYUP = 0x0101
WM_SYSKEYUP = 0x0105
VK_BACK = 0x08
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

# 线程内部消息（PostThreadMessageW）：pump 线程心跳 / 重新装钩
WM_PING = 0x8001
WM_REHOOK = 0x8002


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.UINT), ("dwTime", wt.DWORD)]

LRESULT = ctypes.c_ssize_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wt.WPARAM, wt.LPARAM)

user32.CallNextHookEx.restype = LRESULT
user32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, wt.WPARAM, wt.LPARAM]
user32.SetWindowsHookExW.restype = ctypes.c_void_p
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, ctypes.c_void_p, wt.DWORD]
user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
user32.GetForegroundWindow.restype = wt.HWND
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.GetMessageW.restype = ctypes.c_int      # 必须是有符号：-1 表示出错
user32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
user32.GetLastInputInfo.argtypes = [ctypes.POINTER(LASTINPUTINFO)]
user32.GetLastInputInfo.restype = wt.BOOL

# 64 位下必须显式声明句柄返回值，否则默认 int 会把指针截断
kernel32.GetModuleHandleW.restype = ctypes.c_void_p
kernel32.CreateMutexW.restype = ctypes.c_void_p
kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.LPCWSTR]
kernel32.OpenProcess.restype = ctypes.c_void_p
kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
kernel32.QueryFullProcessImageNameW.argtypes = [ctypes.c_void_p, wt.DWORD,
                                                wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
kernel32.GetProcessTimes.argtypes = [ctypes.c_void_p, ctypes.POINTER(wt.FILETIME),
                                     ctypes.POINTER(wt.FILETIME),
                                     ctypes.POINTER(wt.FILETIME),
                                     ctypes.POINTER(wt.FILETIME)]
kernel32.TerminateProcess.argtypes = [ctypes.c_void_p, wt.UINT]
kernel32.WaitForSingleObject.restype = wt.DWORD
kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, wt.DWORD]
kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
kernel32.LocalFree.restype = ctypes.c_void_p
kernel32.LocalFree.argtypes = [ctypes.c_void_p]

# 命令行拆词交给系统：CommandLineToArgvW 才是 Windows 真正的分词规则
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
shell32.CommandLineToArgvW.restype = ctypes.POINTER(wt.LPWSTR)
shell32.CommandLineToArgvW.argtypes = [wt.LPCWSTR, ctypes.POINTER(ctypes.c_int)]

# 自己是谁：开发态是脚本路径，打包态是 exe 路径
OUR_SCRIPT = os.path.abspath(__file__)
OUR_EXE = os.path.abspath(sys.executable)
FROZEN = bool(getattr(sys, "frozen", False))

ERROR_ACCESS_DENIED = 5
ERROR_INVALID_PARAMETER = 87          # OpenProcess 对不存在的 pid 返回这个
WAIT_OBJECT_0 = 0
WAIT_TIMEOUT = 258


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wt.DWORD),
                ("scanCode", wt.DWORD),
                ("flags", wt.DWORD),
                ("time", wt.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]


# ---------------------------------------------------------------- 存储

def data_dir():
    d = os.environ.get("TYPECOUNT_DIR")
    if not d:
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        d = os.path.join(base, "TypeCount")
    return d


DATA_DIR = data_dir()
DATA_FILE = os.path.join(DATA_DIR, "stats.json")
LOG_FILE = os.path.join(DATA_DIR, "error.log")
PID_FILE = os.path.join(DATA_DIR, "daemon.pid")
# 设置与单实例锁：v1.4.4 新增。settings.json 与 stats.json 分开，统计文件格式不动。
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")
# v1.4.5 安全整改 R2：保留上一份可解析的设置副本，写坏/半截写时能回滚，
# 不至于把用户的开关偷偷恢复成默认值。
SETTINGS_BAK = SETTINGS_FILE + ".bak"
INSTANCE_LOCK_FILE = os.path.join(DATA_DIR, "instance.lock")

# 日志超过这个大小就滚一份 error.log.1（只留一份旧档），避免一年下来涨成几十 MB
LOG_MAX_BYTES = 1024 * 1024
# stats.json 超过这个大小直接不加载：正常一年也就几十 KB，这么大基本是被写坏了
DATA_MAX_BYTES = 16 * 1024 * 1024
# settings.json 只是几个开关，正常几百字节；超过这个上限按默认设置跑
SETTINGS_MAX_BYTES = 64 * 1024

SETTINGS_VERSION = 1
PRIVACY_NOTICE_VERSION = 1

# collect_apps=True 与 v1.4.3 之前的默认行为一致，升级不会改用户既有数据口径；
# privacy_notice_version=0 表示这次构建还没给用户看过隐私说明。
DEFAULT_SETTINGS = {"settings_version": SETTINGS_VERSION,
                    "collect_apps": True,
                    "privacy_notice_version": 0,
                    # "auto" 跟系统界面语言走；也可以钉成 "zh" / "en"
                    "language": "auto"}
_SETTINGS_CACHE = [None]
# 这次设置是从哪儿读来的："file" / "backup" / "default"(首次) / "corrupt"(坏且无备份)
SETTINGS_LOAD_SOURCE = ["unloaded"]


def _handle_created_epoch(h):
    """在已打开的句柄上读创建时间（Unix 秒）。读不到返回 None。"""
    try:
        c, e, k, u = wt.FILETIME(), wt.FILETIME(), wt.FILETIME(), wt.FILETIME()
        if not kernel32.GetProcessTimes(h, ctypes.byref(c), ctypes.byref(e),
                                        ctypes.byref(k), ctypes.byref(u)):
            return None
        v = (c.dwHighDateTime << 32) | c.dwLowDateTime
        return v / 1e7 - 11644473600.0        # FILETIME 起点 1601-01-01
    except Exception:
        return None


def _process_created_epoch(pid):
    """拿某个进程的创建时间（Unix 秒）。拿不到返回 None。

    pid 会被系统复用，所以「pid 对得上」不等于「还是那个进程」；
    pid 文件里记下创建时间，关闭前比一下，避免误杀别人的进程。
    """
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return None
    try:
        return _handle_created_epoch(h)
    finally:
        kernel32.CloseHandle(h)


def _handle_image_path(h):
    """在已打开的句柄上读可执行文件全路径。读不到返回 None。"""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wt.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value or None
        return None
    except Exception:
        return None


def _process_image_path(pid):
    """进程可执行文件的完整路径。拿不到返回 None。"""
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return None
    try:
        return _handle_image_path(h)
    finally:
        kernel32.CloseHandle(h)


def _process_image_name(pid):
    path = _process_image_path(pid)
    return os.path.basename(path).lower() if path else None


def _current_user_sid():
    """当前登录用户的 SID（形如 *S-1-5-21-…）。拿不到返回 None。"""
    try:
        who = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                           "System32", "whoami.exe")
        if not os.path.exists(who):
            return None
        r = subprocess.run([who, "/user", "/fo", "csv", "/nh"],
                           creationflags=0x08000000, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, timeout=10)
        parts = r.stdout.decode("utf-8", "ignore").strip().strip('"').split('","')
        if len(parts) >= 2 and parts[1].startswith("S-1-"):
            return "*" + parts[1]
    except Exception:
        pass
    return None


def _icacls_grant_cut(icacls, path, ace, cut=True):
    """给某个路径加 ACE；成功后再断继承（失败就停在加完 ACE 那一步）。"""
    try:
        args = [icacls, path]
        for a in ace:
            args += ["/grant:r", a]
        r1 = subprocess.run(args, creationflags=0x08000000,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20)
        if r1.returncode != 0:
            return False
        if not cut:
            return True
        r2 = subprocess.run([icacls, path, "/inheritance:r"], creationflags=0x08000000,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20)
        return r2.returncode == 0
    except Exception:
        return False


def harden_data_dir(d=None):
    """把数据目录的权限收成「当前用户 + SYSTEM + 管理员」，去掉继承来的其他授权。

    v1.4.1 起不只改目录：目录里**已经存在**的文件（stats.json / error.log /
    daemon.pid 等）也逐个断继承，否则老文件会一直挂着 %LOCALAPPDATA% 继承来的
    授权（比如沙箱账户组的只读权限）。之后新建的文件靠目录的 (OI)(CI) ACE 继承。
    任何一步失败就停在原样；设 TYPECOUNT_NO_ACL=1 可跳过。
    """
    d = d or DATA_DIR
    if os.name != "nt":
        return False
    icacls = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                          "System32", "icacls.exe")
    if not os.path.exists(icacls):
        return False
    sid = _current_user_sid()
    if sid:
        who = sid
    else:
        who = os.environ.get("USERNAME")
        if not who:
            return False
    dir_ace = [who + ":(OI)(CI)F", "*S-1-5-18:(OI)(CI)F", "*S-1-5-32-544:(OI)(CI)F"]
    file_ace = [who + ":F", "*S-1-5-18:F", "*S-1-5-32-544:F"]

    dir_ok = _icacls_grant_cut(icacls, d, dir_ace)
    files_ok = True
    for name in ("stats.json", "stats.json.tmp", "error.log", "error.log.1",
                 "daemon.pid", "daemon.pid.tmp",
                 "settings.json", "settings.json.tmp", "settings.json.bak",
                 "instance.lock"):
        p = os.path.join(d, name)
        if os.path.exists(p):
            if not _icacls_grant_cut(icacls, p, file_ace):
                files_ok = False
    return dir_ok and files_ok


_DATA_DIR_READY = [False]


def ensure_log_file():
    """把 error.log 先建成空文件，让「通道活着但零失败」和「日志压根没建」能区分开。

    v1.4.8：以前只有真出错才创建 error.log。长跑跑得干干净净时日志文件不存在，
    验收侧按规矩只能说「无法确认零失败」，于是再干净的长跑也拿不到 PASSED。
    先建空文件不改变任何记录内容（出错照旧 append），只是给"零失败"提供一个正面证据。
    """
    try:
        if not os.path.exists(LOG_FILE):
            with open(LOG_FILE, "a", encoding="utf-8"):
                pass
    except OSError:
        pass


def ensure_data_dir():
    """建目录 + 收权限，整个进程只做一次。"""
    if _DATA_DIR_READY[0]:
        return
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
    except Exception:
        return
    _DATA_DIR_READY[0] = True
    ensure_log_file()
    if os.environ.get("TYPECOUNT_NO_ACL", "").strip().lower() in ("1", "true", "yes"):
        return
    if not harden_data_dir(DATA_DIR):
        log_error("harden_data_dir 未成功，数据目录沿用 %LOCALAPPDATA% 的继承权限")


def _write_pid():
    """pid 文件两行：第一行 pid，第二行进程创建时间。

    第一行是 pid 的老写法，是为了老的关闭脚本还能按老格式读；
    第二行给「这个 pid 还是不是原来那个进程」做校验。

    v1.4.1 第六轮起：拿不到自己的创建时间就**不写** pid 文件。
    宁可让关闭脚本找不到记录，也不留一份「无法确认身份」的旧格式文件——
    旧格式是没法安全结束进程的（见 read_pid_record/stop_daemon）。
    """
    try:
        ensure_data_dir()
        created = _process_created_epoch(os.getpid())
        if not _valid_created(created):
            log_error("_write_pid: 读不到本进程创建时间，按保守策略不写 pid 记录")
            return False
        body = "%d\n%d" % (os.getpid(), int(created))
        tmp = PID_FILE + ".tmp"
        if not _clear_tmp(tmp):
            log_error("_write_pid: pid 临时文件清理失败")
            return False
        with open(tmp, "w", encoding="ascii") as f:
            f.write(body)
        os.replace(tmp, PID_FILE)
        return True
    except Exception:
        log_error()
        return False


PID_OK, PID_LEGACY, PID_INVALID, PID_MISSING = "ok", "legacy", "invalid", "missing"


def _write_pid_retry(tries=2, gap=0.2):
    """写 pid 记录失败时重试一次，还失败就明确记日志。

    以前调用点不看返回值：pid 文件没写成功也照常跑，用户 `--stop` 时找不到
    记录，只能去任务管理器杀进程。现在至少让 error.log 里有一句话。
    """
    for i in range(max(1, tries)):
        if _write_pid():
            return True
        if i + 1 < tries:
            time.sleep(gap)
    log_error("pid 记录写入失败：--stop/关闭脚本将无法按记录结束本进程（托盘退出仍可用）")
    return False


def _valid_created(v):
    """创建时间必须是有限的正数，0 / None / NaN / inf 都不算。"""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return False
    try:
        return math.isfinite(v) and v > 0
    except Exception:
        return False


PID_RE = re.compile(r"^[0-9]+$")
CREATED_RE = re.compile(r"^[0-9]+(\.[0-9]+)?$")

# pid 文件正常就十来字节；给 64 字节已经非常宽松。
# 读取时多读 1 字节，用来判断「是不是超了」，不会把大文件整个读进内存。
PID_FILE_MAX_BYTES = 64
# Windows 的 pid 是 DWORD；最多 10 位十进制数字
PID_MAX = 4294967295
PID_MAX_DIGITS = 10


def read_pid_record():
    """读 pid 文件，返回 {"pid", "created", "state"}。

    state 四种：
      ok      —— 正好两行：pid、创建时间，且创建时间是有效正数
      legacy  —— 正好一行 pid（老版本写的），没有创建时间，无法充分确认身份
      invalid —— 其它一切：空文件、第一行不是正十进制整数、第二行不是有效正数、
                 出现第三行、出现空行、含非法字符、读文件本身出错
      missing —— 文件不存在

    格式是**严格**的：不多不少两行，空行和多余行都不静默忽略——多出来的内容
    说明文件已经不是本程序写的那份，宁可按损坏处理。

    区分 legacy/invalid 和 ok 是要紧的：前两种只能保守处理，不能凭 pid 加
    脚本路径就去结束进程——pid 会被系统复用，光有 pid 说明不了什么。
    """
    try:
        if not os.path.exists(PID_FILE):
            return {"pid": None, "created": None, "state": PID_MISSING}
        # 有上限地读：最多 64 + 1 字节。多出来的那 1 字节只用来判断超限，
        # 不把整个文件读进内存（防止有人拿一个几百 MB 的文件来喂这条路径）。
        with open(PID_FILE, "rb") as f:
            raw_bytes = f.read(PID_FILE_MAX_BYTES + 1)
    except Exception:
        return {"pid": None, "created": None, "state": PID_INVALID}

    if len(raw_bytes) > PID_FILE_MAX_BYTES:
        return {"pid": None, "created": None, "state": PID_INVALID}   # 文件过大

    # 严格 ASCII：一个非 ASCII 字节都不放过，不能用 errors="ignore" 悄悄丢——
    # 丢掉坏字节很可能正好把「12xx34」读成合法的 pid。
    try:
        text = raw_bytes.decode("ascii")
    except Exception:
        return {"pid": None, "created": None, "state": PID_INVALID}

    # Windows 的 CRLF 算正常换行；孤立 CR（没有紧跟 LF）算损坏
    if "\r" in text.replace("\r\n", ""):
        return {"pid": None, "created": None, "state": PID_INVALID}
    text = text.replace("\r\n", "\n")
    if text.endswith("\n"):
        text = text[:-1]              # 文件末尾允许一个换行
    if not text:
        return {"pid": None, "created": None, "state": PID_INVALID}
    lines = text.split("\n")

    # 注意：这里不 strip。首尾空格、制表符都靠正则整串匹配挡掉。
    # 先看长度再 int()：几千位的数字不该走到 Python 的整数转换里
    if len(lines[0]) > PID_MAX_DIGITS or not PID_RE.match(lines[0]):
        return {"pid": None, "created": None, "state": PID_INVALID}
    pid = int(lines[0])
    if pid <= 0 or pid > PID_MAX:                 # DWORD 范围外
        return {"pid": None, "created": None, "state": PID_INVALID}
    if len(lines) == 1:
        return {"pid": pid, "created": None, "state": PID_LEGACY}
    if len(lines) > 2:
        return {"pid": pid, "created": None, "state": PID_INVALID}    # 第三行及之后
    if not CREATED_RE.match(lines[1]):
        return {"pid": pid, "created": None, "state": PID_INVALID}    # 空行 / 空格 / 非法字符
    created = float(lines[1])
    if not _valid_created(created):
        return {"pid": pid, "created": None, "state": PID_INVALID}
    return {"pid": pid, "created": created, "state": PID_OK}


def read_pid_file():
    """兼容旧调用：返回 (pid, created|None)，读不出来返回 (None, None)。

    注意 created 为 None 只代表「记录里没有可信的创建时间」，不代表可以
    「只凭 pid 就认人」；需要判断身份请用 read_pid_record() 看 state。
    """
    rec = read_pid_record()
    return rec["pid"], rec["created"]


def _process_cmdline(pid):
    """读目标进程的命令行。读不到（权限、进程已退、CIM 失败）返回 None。

    这是「只凭 python.exe 不能认定是本程序」的关键证据：我们的伴随进程命令行
    必定含脚本名 typecount.py（打包后是 typecount.exe 的完整路径）。
    """
    try:
        ps = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                          "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
        if not os.path.exists(ps):
            ps = "powershell"
        script = ("$p = Get-CimInstance Win32_Process -Filter 'ProcessId=%d';"
                  " if ($p) { $p.CommandLine }" % int(pid))
        r = subprocess.run([ps, "-NoProfile", "-NonInteractive", "-Command", script],
                           creationflags=0x08000000, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, timeout=20)
        out = r.stdout.decode("utf-8", "ignore").strip()
        return out or None
    except Exception:
        return None


def _cmdline_tokens(cmdline):
    """按 Windows 规则把命令行拆成参数。拆不出来返回空列表。"""
    if not cmdline:
        return []
    try:
        n = ctypes.c_int(0)
        arr = shell32.CommandLineToArgvW(cmdline, ctypes.byref(n))
        if not arr:
            return []
        try:
            return [arr[i] for i in range(n.value) if arr[i]]
        finally:
            kernel32.LocalFree(ctypes.cast(arr, ctypes.c_void_p))
    except Exception:
        return []


def _same_file(a, b):
    if not a or not b:
        return False
    try:
        if os.path.exists(a) and os.path.exists(b):
            return os.path.samefile(a, b)
    except Exception:
        pass
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def _owns_script_token(tok):
    """这个参数是不是「我们那个 typecount.py」的路径。

    绝对路径：必须和本进程的脚本是同一个文件（samefile 或规范化后相等），
    光文件名一样不算——另一个目录下的 typecount.py 是别人的。
    相对路径：只认文件名恰好 typecount.py（`python typecount.py` 这种启动方式
    拿不到对方的工作目录，只能靠文件名）。
    """
    t = (tok or "").strip().strip('"')
    if not t or t.startswith("-"):
        return False
    if os.path.isabs(t):
        return _same_file(t, OUR_SCRIPT)
    return os.path.basename(t).lower() == "typecount.py"


def cmdline_is_ours(cmdline):
    """命令行里有一个参数指向我们的脚本，才算是我们的进程。

    `python -c "import typecount"`、`python other.py typecount` 这类只是
    「碰巧含这个词」，拆词后没有脚本路径参数，一律不算。

    v1.4.1 通宵冲刺补充：`python -m typecount` 这种以模块方式启动的，
    命令行里根本没有脚本路径，只有 `-m` 后面跟模块名。以前这种进程会被判成
    「不是我们的」，于是 --stop 会把还活着的统计进程当成 pid 复用、删掉 pid
    记录走人——进程还在跑，记录却没了。这里把 `-m typecount` 也认作自己。
    """
    toks = _cmdline_tokens(cmdline)
    for i, t in enumerate(toks):
        if _owns_script_token(t):
            return True
        bare = (t or "").strip().strip('"').lower()
        if bare == "typecount" and i > 0 and \
                (toks[i - 1] or "").strip().strip('"').lower() == "-m":
            return True
    return False


OURS, NOT_OURS, UNKNOWN, GONE = "ours", "not_ours", "unknown", "gone"


def _open_daemon(pid):
    """打开「查询 + 结束 + 同步」三合一权限的句柄，返回 (句柄, 错误码)。

    v1.4.1 第五轮起，核验身份、结束进程、等待退出都在这同一个句柄上做：
    句柄开着期间进程对象不会消失、pid 不会被复用，从根上消掉
    「核验完关句柄、再按 pid 打开」之间的竞态。
    """
    if not pid:
        return None, ERROR_INVALID_PARAMETER
    ctypes.set_last_error(0)
    access = (PROCESS_QUERY_LIMITED_INFORMATION | 0x0001 | 0x00100000)  # QUERY|TERMINATE|SYNCHRONIZE
    h = kernel32.OpenProcess(access, False, pid)
    return (h or None), ctypes.get_last_error()


def classify_daemon(pid, created=None):
    """判断 pid 到底是不是我们的统计进程，返回四种结果之一。

    OURS      —— 确认是我们的
    NOT_OURS  —— 确认不是（进程名不对、命令行不指向本脚本、创建时间对不上）
    GONE      —— 确认这个 pid 已经不存在
    UNKNOWN   —— 读不到信息（权限不足、CIM 失败、系统调用出错），无法判断

    这个区分很重要：只有 GONE 和 NOT_OURS 才能清理残留 pid 文件；
    UNKNOWN 必须保留记录并报警，不能因为「查不出来」就当「不是」。
    """
    h, err = _open_daemon(pid)
    if not h:
        if err == ERROR_INVALID_PARAMETER:
            return GONE
        return UNKNOWN                      # 权限不足或未知错误：不能下结论
    try:
        return classify_handle(h, pid, created)
    finally:
        kernel32.CloseHandle(h)


def classify_handle(h, pid, created=None):
    """在**已经打开的句柄**上核对身份，不再重新打开进程。

    句柄同时带查询、结束、同步权限，核验通过后调用方直接用同一个句柄结束
    并等待，pid 在这中间被复用的风险就不存在了：只要句柄开着，这个进程对象
    就不会消失，pid 也不会被系统重新分配。
    """
    path = _handle_image_path(h)
    if not path:
        return UNKNOWN

    name = os.path.basename(path).lower()
    if name == "typecount.exe":
        # 开发态下跑着任何 typecount.exe 都不是我们；打包态必须是本 exe
        if not (FROZEN and _same_file(path, OUR_EXE)):
            return NOT_OURS
    elif name in ("python.exe", "pythonw.exe"):
        cl = _process_cmdline(pid)
        if cl is None:
            return UNKNOWN                  # CIM/PowerShell 读不到命令行
        if not cmdline_is_ours(cl):
            return NOT_OURS
    else:
        return NOT_OURS

    if not _valid_created(created):
        # 旧格式（没有创建时间）/ 创建时间为 0 / 非法 / 读不到：都不够确认身份。
        # pid 会被复用，只凭 pid + 映像名 + 命令行脚本路径不能认定是同一个进程。
        return UNKNOWN
    got = _handle_created_epoch(h)
    if got is None:
        return UNKNOWN                      # 拿不到创建时间，无法核对
    if abs(got - created) > 2.0:
        return NOT_OURS                     # pid 被复用了
    return OURS


def pid_is_our_daemon(pid, created=None):
    """兼容旧调用：只有确认是我们的才返回 True。"""
    return classify_daemon(pid, created) == OURS


def _remove_pid():
    """只删自己写的那个 pid 文件，避免把别人的记录抹掉。"""
    try:
        if os.path.exists(PID_FILE):
            pid, _ = read_pid_file()
            if pid == os.getpid():
                os.remove(PID_FILE)
    except Exception:
        pass


def new_day():
    return {"keys": 0, "backspace": 0, "hourly": [0] * 24,
            "apps": {}, "active_seconds": 0.0,
            "report_shown": False, "first_ts": None}


def _safe_int(v, lo=0, hi=10 ** 9):
    try:
        n = int(v)
    except Exception:
        return lo
    if n < lo:
        return lo
    return n if n <= hi else hi


def valid_date_key(k):
    """日期 key 必须是真实存在的 YYYY-MM-DD。

    `datetime.date.fromisoformat` 会拒绝 2026-13-40 这种；再比对一次
    `isoformat()`，防止 "2026-1-1" 这种写法混进来。
    """
    if not isinstance(k, str) or len(k) != 10:
        return False
    try:
        d = dt.date.fromisoformat(k)
    except Exception:
        return False
    return d.isoformat() == k


def _clean_apps(ra):
    """apps 只收「短字符串 → 正整数」；控制字符、双下划线、超长键一律丢。"""
    out = {}
    if not isinstance(ra, dict):
        return out
    for k, v in ra.items():
        if not isinstance(k, str):
            continue
        kk = k.strip()
        if not kk or len(kk) > 64 or kk.startswith("__"):
            continue
        if any(ord(c) < 32 for c in kk):
            continue
        try:
            n = int(v)
        except Exception:
            continue
        if n <= 0 or n > 10 ** 9:
            continue
        out[kk] = n
    return out


def _clean_day(raw):
    """把一天的数据洗成固定 schema，坏字段归零，不认识的字段直接丢掉。

    目的有两个：一是被写坏的文件不至于让界面崩；二是保证磁盘上只留
    这几个明确的字段，任何别的东西（哪怕有人手工塞进来）都不会被读回内存。
    """
    if not isinstance(raw, dict):
        return None
    hourly = raw.get("hourly")
    if not isinstance(hourly, list):
        hourly = [0] * 24
    hourly = [_safe_int(x) for x in hourly[:24]]
    hourly += [0] * (24 - len(hourly))

    apps = _clean_apps(raw.get("apps"))

    try:
        active = float(raw.get("active_seconds") or 0.0)
    except Exception:
        active = 0.0
    # NaN、±inf、负数都不收：它们会污染报表里的平均值和对比
    if not math.isfinite(active) or active < 0:
        active = 0.0

    first_ts = raw.get("first_ts")
    if not isinstance(first_ts, str) or len(first_ts) > 40:
        first_ts = None

    return {"keys": _safe_int(raw.get("keys")),
            "backspace": _safe_int(raw.get("backspace")),
            "hourly": hourly,
            "apps": apps,
            "active_seconds": active,
            "report_shown": bool(raw.get("report_shown")),
            "first_ts": first_ts}


def today_key():
    return dt.date.today().isoformat()


def _clear_tmp(path):
    """清掉上一次残留的临时文件，绝不跟随符号链接/目录联接。

    v1.4.4 安全整改 L-1：`open(tmp, "w")` 会跟随已存在的链接。数据目录里只要
    预置一个 `stats.json.tmp` 指向别的文件，一次保存就能把那个文件的内容改成
    JSON。所以写之前先把「目录项本身」删掉——普通文件 os.remove，目录/联接
    os.rmdir，都只动链接，不动链接指向的目标。
    """
    try:
        os.lstat(path)
    except OSError:
        return True                 # 不存在，正常起步
    try:
        os.remove(path)             # 普通文件 / 符号链接：删的是链接本身
        return True
    except OSError:
        pass
    try:
        os.rmdir(path)              # 目录联接：RemoveDirectory 只摘链接，不碰目标内容
        return True
    except OSError:
        return False


class Store:
    def __init__(self):
        # RLock：save() 会在已持锁的临界区里被调用（flush / 标记报告已弹）
        self.lock = threading.RLock()
        self.data = {"days": {}}
        self.load()

    _BROKEN_KEPT = [0]

    def _preserve_broken(self, why):
        """把读不动的 stats.json 改名留档，避免下一次 save 直接把它覆盖成空数据。

        旧行为是一句 `except: pass` 之后照常启动，5 秒后落盘就把损坏文件覆盖掉，
        用户的统计彻底没了。现在改成：文件挪到 stats.json.broken-<时间>-<原因>，
        原路径留给新数据，坏文件本身不删，能人工抢救。
        """
        if self._BROKEN_KEPT[0] >= 3:
            return None
        try:
            stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
            bak = "%s.broken-%s-%s" % (DATA_FILE, stamp, why)
            os.replace(DATA_FILE, bak)
            self._BROKEN_KEPT[0] += 1
            return bak
        except Exception:
            return None

    def load(self):
        try:
            size = os.path.getsize(DATA_FILE)
        except OSError:
            return          # 文件不存在：正常首次启动
        try:
            if size > DATA_MAX_BYTES:
                bak = self._preserve_broken("too-large")
                log_error("stats.json 体积异常（%d 字节 > %d），已留档到 %s，本次不加载"
                          % (size, DATA_MAX_BYTES, bak))
                return
            with open(DATA_FILE, "r", encoding="utf-8") as f:
                d = json.load(f)
            if not isinstance(d, dict) or not isinstance(d.get("days"), dict):
                bak = self._preserve_broken("bad-schema")
                log_error("stats.json 结构不对（缺 days），已留档到 %s" % bak)
                return
            days = {}
            for k, v in d["days"].items():
                if not valid_date_key(k):
                    continue
                c = _clean_day(v)
                if c is not None:
                    days[k] = c
            self.data = {"days": days}
        except Exception:
            bak = self._preserve_broken("unreadable")
            log_error("stats.json 解析失败，已留档到 %s" % bak)

    def day(self, key=None):
        key = key or today_key()
        d = self.data["days"].setdefault(key, new_day())
        base = new_day()
        for k, v in base.items():
            d.setdefault(k, list(v) if isinstance(v, list) else
                         dict(v) if isinstance(v, dict) else v)
        return d

    def save(self):
        with self.lock:
            days = self.data["days"]
            # 只序列化最近 KEEP_DAYS 天：旧行为是先把内存里的旧天删掉再落盘，
            # 一旦写盘失败，内存里的历史也一起没了。改成切副本，落盘成功再裁剪。
            keep = sorted(days)[-KEEP_DAYS:]
            payload = {"days": {k: days[k] for k in keep}}
            try:
                ensure_data_dir()
                tmp = DATA_FILE + ".tmp"
                if not _clear_tmp(tmp):
                    log_error("stats 临时文件清理失败（可能有链接或占用），本次不落盘")
                    return False
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
                    f.flush()
                    os.fsync(f.fileno())   # rename 只保证原子，掉电要靠 fsync 才落盘
                os.replace(tmp, DATA_FILE)
            except Exception:
                log_error()
                return False
            for k in [k for k in days if k not in keep]:
                days.pop(k, None)
            return True

    def forget_apps(self, dry_run=False):
        """只清 apps 字段，keys / hourly / backspace / active_seconds 一律不动。

        返回 (涉及天数, 条目数)。dry_run=True 只统计不改、不落盘。
        「停掉新增」和「删掉历史」是两件事，这个函数只做后者，必须显式调用。
        """
        with self.lock:
            days = 0
            entries = 0
            for d in self.data["days"].values():
                apps = d.get("apps") or {}
                if apps:
                    days += 1
                    entries += len(apps)
                    if not dry_run:
                        d["apps"] = {}
            if not dry_run and entries:
                self.save()
            return days, entries


def log_error(msg=None):
    """写错误日志。

    v1.0 有个坑：在没有活跃异常的情况下 traceback.format_exc() 只返回
    "NoneType: None"，等于什么都没记。现在支持直接传一句话说明。
    """
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        # 滚动一次，只留一份旧档，防止日志无限增长
        try:
            if os.path.getsize(LOG_FILE) > LOG_MAX_BYTES:
                os.replace(LOG_FILE, LOG_FILE + ".1")
        except OSError:
            pass
        text = msg if msg else traceback.format_exc()
        if not text or text.strip() == "NoneType: None":
            text = "未知错误（无异常栈可打印）"
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write("[%s] %s\n" % (dt.datetime.now().isoformat(), text.rstrip()))
    except Exception:
        pass


# ---------------------------------------------------------------- 计数器

# 钩子线程只做自增，主线程每 5 秒把增量搬走。
# 两边必须用同一把锁：否则"读完再清零"之间溜进来的按键会被清零吃掉。
PEND = {"keys": 0, "backspace": 0, "hourly": [0] * 24,
        "apps": {}, "last_ts": 0.0, "touched": False}
PEND_LOCK = threading.Lock()

_hour_cache = [0, 0.0]


def cur_hour():
    t = time.monotonic()
    if t >= _hour_cache[1]:
        _hour_cache[0] = time.localtime().tm_hour
        _hour_cache[1] = t + 10.0
    return _hour_cache[0]


_fg = [None, None]          # [hwnd, label] 前台窗口缓存（_resolve_app 内部查重用）
_app_cache = {}

# v1.4.4 安全整改 M-2：钩子回调只记「前台窗口变了」，解析进程名改由独立线程做。
# 回调里只剩 GetForegroundWindow + 一次队列 put，不再 OpenProcess、不写磁盘。
FG_HWND = [0]               # 上一次见过的前台窗口
APP_LABELS = {}             # hwnd -> 程序名，只由解析线程写、回调线程读（dict 读写在 GIL 下安全）
RESOLVE_QUEUE = queue.Queue(maxsize=64)
RESOLVE_DROPPED = [0]
RESOLVE_STOP = threading.Event()
RESOLVE_THREAD = [None]
KEY_MONO = [0.0]            # 最近一次按键的 monotonic 时间，给健康监控用


def _read_settings_file(path):
    """读一个设置文件。返回 (data, ok)。ok=False 表示文件坏到不能用。"""
    try:
        size = os.path.getsize(path)
    except OSError:
        return None, None                        # 不存在：既不是坏，也不是好
    if size > SETTINGS_MAX_BYTES:
        log_error("%s 体积异常，不作数" % os.path.basename(path))
        return None, False
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            raw = json.load(f)
    except Exception:
        log_error("%s 解析失败" % os.path.basename(path))
        return None, False
    if not isinstance(raw, dict):
        log_error("%s 结构不是对象" % os.path.basename(path))
        return None, False
    return _clean_settings(raw), True


def load_settings(force=False):
    """读 settings.json，坏了先退 .bak，再坏才退默认值。

    v1.4.5 安全整改 R2：
    - 主文件坏掉但 .bak 可用 → 用 .bak（一次写坏不该把用户的开关清掉）；
    - 两个都坏 / 都被删光 → 用默认值，但 **关掉应用名采集**（失败时向隐私
      一侧倒，宁可少收一点也不多收），并把来源标成 "corrupt"；
    - 文件本来就不存在（首次运行）→ 默认值，来源 "default"。

    结果缓存在 _SETTINGS_CACHE，钩子回调里只查缓存，不做磁盘 IO。
    """
    if _SETTINGS_CACHE[0] is not None and not force:
        return dict(_SETTINGS_CACHE[0])

    data, ok = _read_settings_file(SETTINGS_FILE)
    if ok:
        SETTINGS_LOAD_SOURCE[0] = "file"
    elif ok is None:
        # 主文件根本不存在：按首次运行处理。这里**不去翻 .bak**，
        # 否则用户手动删掉设置想恢复默认，重启后又被备份拽回旧值。
        SETTINGS_LOAD_SOURCE[0] = "default"
        data = dict(DEFAULT_SETTINGS)
    else:
        bak, bak_ok = _read_settings_file(SETTINGS_BAK)
        if bak_ok:
            data = bak
            SETTINGS_LOAD_SOURCE[0] = "backup"
            log_error("settings.json 不可用，已回滚到 settings.json.bak")
        else:
            data = dict(DEFAULT_SETTINGS)
            data["collect_apps"] = False         # 失败时向隐私一侧倒
            SETTINGS_LOAD_SOURCE[0] = "corrupt"
            log_error("settings.json 与 .bak 都不可用，应用名采集按关闭处理")
    _SETTINGS_CACHE[0] = dict(data)
    return dict(data)


def _clean_settings(raw):
    out = dict(DEFAULT_SETTINGS)
    if not isinstance(raw, dict):
        return out
    flag = raw.get("collect_apps", True)
    out["collect_apps"] = flag if isinstance(flag, bool) else True
    out["privacy_notice_version"] = _safe_int(raw.get("privacy_notice_version", 0),
                                              0, 10 ** 6)
    out["settings_version"] = _safe_int(raw.get("settings_version", SETTINGS_VERSION),
                                        0, 10 ** 6)
    lang = raw.get("language", "auto")
    if not isinstance(lang, str) or lang.strip().lower() not in ("auto",) + LANGS:
        lang = "auto"
    out["language"] = lang.strip().lower()
    return out


def _unlink_quiet(path):
    """尽量删掉一个文件，删不掉也不闹。只用于自己刚写的临时文件。"""
    try:
        os.remove(path)
    except OSError:
        pass


def save_settings(s):
    """原子写 settings.json（tmp → fsync → 备份 → replace），路径同样防符号链接。

    v1.4.6 第三轮修正后的统一失败策略：**任何一步失败都算保存失败**，
    返回 False，主文件与内存缓存都不动，界面必须回退勾选状态。
    不再出现"备份失败但照样覆盖主文件"——那会把用户唯一可回滚的旧副本写没。

    步骤与失败处理：
      1. 清 tmp        失败 → 不保存
      2. 写 tmp+fsync  失败 → 删 tmp，不保存（磁盘满走这条）
      3. 备份旧文件    失败 → 删 tmp，不保存（保住可回滚副本）
      4. replace 主文件 失败 → 删 tmp，不保存
      5. 目录 fsync    失败 → 只是尽力而为，不算失败
    """
    clean = _clean_settings(s)
    tmp = SETTINGS_FILE + ".tmp"
    try:
        ensure_data_dir()
    except Exception:
        log_error("数据目录创建失败，本次不保存设置")
        return False

    if not _clear_tmp(tmp):
        log_error("设置临时文件清理失败，本次不保存设置")
        return False
    try:
        with open(tmp, "wb") as f:
            f.write(json.dumps(clean, ensure_ascii=False, sort_keys=True).encode("utf-8"))
            f.flush()
            os.fsync(f.fileno())
    except Exception:
        log_error("设置临时文件写入失败（磁盘空间不足？），本次不保存设置")
        _unlink_quiet(tmp)
        return False

    # 覆盖前留底：只有「当前文件确实能解析」才当作可回滚的旧版本。
    # 旧文件已经坏了就没有可丢的东西，直接覆盖属于修复。
    # v1.4.6：备份也走 tmp → replace，写坏了不会把上一份 .bak 先删没。
    if os.path.exists(SETTINGS_FILE):
        old, old_ok = _read_settings_file(SETTINGS_FILE)
        if old_ok:
            bak_tmp = SETTINGS_BAK + ".tmp"
            if os.path.islink(SETTINGS_BAK) or os.path.isdir(SETTINGS_BAK):
                if not _clear_tmp(SETTINGS_BAK):      # 链接/目录先摘掉，别跟着写出去
                    log_error("旧设置备份位置异常且清理失败，本次不保存设置")
                    _unlink_quiet(tmp)
                    return False
            if not _clear_tmp(bak_tmp):
                log_error("旧设置备份临时文件清理失败，本次不保存设置")
                _unlink_quiet(tmp)
                return False
            try:
                with open(bak_tmp, "wb") as bf:
                    bf.write(json.dumps(old, ensure_ascii=False,
                                        sort_keys=True).encode("utf-8"))
                    bf.flush()
                    os.fsync(bf.fileno())
                os.replace(bak_tmp, SETTINGS_BAK)
            except Exception:
                log_error("旧设置备份写入失败，本次不保存设置（避免丢失可回滚副本）")
                _unlink_quiet(bak_tmp)
                _unlink_quiet(tmp)
                return False

    try:
        os.replace(tmp, SETTINGS_FILE)
    except Exception:
        log_error("设置主文件替换失败，原文件保持不变")
        _unlink_quiet(tmp)
        return False

    try:
        dfd = os.open(DATA_DIR, os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except Exception:
        pass                                  # Windows 上目录 fsync 常不可用，尽力而为
    _SETTINGS_CACHE[0] = dict(clean)
    SETTINGS_LOAD_SOURCE[0] = "file"
    return True


def apps_enabled(settings=None):
    """是否记录前台程序名。环境变量优先级最高，方便脚本一键关死。"""
    if os.environ.get("TYPECOUNT_NO_APPS", "").strip().lower() in (
            "1", "true", "yes", "on"):
        return False
    s = settings if settings is not None else load_settings()
    return bool(s.get("collect_apps", True))


def apps_disabled():
    """兼容旧调用：等价于 not apps_enabled()。"""
    return not apps_enabled()


def privacy_notice_pending(settings=None):
    s = settings if settings is not None else load_settings()
    return _safe_int(s.get("privacy_notice_version", 0)) < PRIVACY_NOTICE_VERSION


def ack_privacy_notice():
    s = load_settings()
    s["privacy_notice_version"] = PRIVACY_NOTICE_VERSION
    return save_settings(s)


def queue_app_resolve(hwnd):
    """钩子回调里调用：只入队，不做任何耗时操作。队列满了直接丢，计数不受影响。"""
    try:
        RESOLVE_QUEUE.put_nowait(hwnd)
        return True
    except queue.Full:
        RESOLVE_DROPPED[0] += 1
        return False


def resolve_pending_one(timeout=1.0):
    """解析线程调用：取一个 hwnd，查出程序名塞进 APP_LABELS。"""
    try:
        hwnd = RESOLVE_QUEUE.get(timeout=timeout)
    except queue.Empty:
        return None
    label = None
    try:
        label = _resolve_app(hwnd)
    except Exception:
        label = None
    if len(APP_LABELS) > 200:
        APP_LABELS.clear()
    APP_LABELS[hwnd] = label
    return label


def _resolver_loop():
    while not RESOLVE_STOP.is_set():
        resolve_pending_one(0.5)


def start_app_resolver():
    if RESOLVE_THREAD[0] is not None and RESOLVE_THREAD[0].is_alive():
        return True
    RESOLVE_STOP.clear()
    th = threading.Thread(target=_resolver_loop, daemon=True, name="app-resolver")
    RESOLVE_THREAD[0] = th
    th.start()
    return True


def stop_app_resolver(timeout=2.0):
    RESOLVE_STOP.set()
    th = RESOLVE_THREAD[0]
    if th is not None and th.is_alive():
        th.join(timeout)
    return not (th is not None and th.is_alive())


def app_label(exe):
    if not exe:
        return None
    low = exe.lower()
    if low in SHELL_NOISE:
        return None                      # 外壳界面宿主，不算「在哪儿打的」
    return APP_ALIAS.get(exe, exe[:-4] if low.endswith(".exe") else exe)


def _resolve_app(hwnd):
    if not hwnd:
        return None
    if hwnd in _app_cache:
        return _app_cache[hwnd]
    label = None
    try:
        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value and pid.value != os.getpid():
            h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
            if h:
                try:
                    buf = ctypes.create_unicode_buffer(512)
                    size = wt.DWORD(512)
                    if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                        label = app_label(os.path.basename(buf.value))
                finally:
                    kernel32.CloseHandle(h)
    except Exception:
        label = None
    if len(_app_cache) > 200:
        _app_cache.clear()
    _app_cache[hwnd] = label
    return label


# ---------------------------------------------------------------- 监听状态

ST_INIT = "init"
ST_LISTEN = "listening"
ST_PAUSED = "paused"
ST_ERROR = "error"
ST_QUIT = "quitting"

ST_TEXT = {
    ST_INIT: "初始化中",
    ST_LISTEN: "正在监听",
    ST_PAUSED: "已暂停",
    ST_ERROR: "监听异常",
    ST_QUIT: "正在退出",
}

# 界面上的状态文字按当前语言取；ST_TEXT 保留中文原样，测试和老代码都还认它
ST_KEY = {
    ST_INIT: "state.init",
    ST_LISTEN: "state.listening",
    ST_PAUSED: "state.paused",
    ST_ERROR: "state.error",
    ST_QUIT: "state.quitting",
}


def state_text(state):
    """当前语言下的状态名；认不出的状态原样返回，别把它吞成空串。"""
    key = ST_KEY.get(state)
    return L(key) if key else str(state)


class ListenerState(object):
    """监听状态的唯一真相，暂停/恢复/异常都走这里。

    暂停的边界就在这里定义：pause() 拿到锁并把状态改成 paused 之后，
    任何后来进入 admit() 的按键一律返回 False 并计入 dropped。
    钩子回调在暂停前已经进了临界区的，照常计数——那些是暂停之前发生的按键，
    本来就不该丢。所以任何时刻都有：计数 + 忽略 = 回调总次数，不会重复也不会漏。
    """

    def __init__(self):
        self.lock = threading.RLock()
        self.state = ST_INIT
        self.reason = ""
        self.dropped = 0            # paused 期间的按键：用户自己按的暂停，主动忽略
        self.rejected = 0           # init / error / quitting 期间的按键：本来就不该进来
        self.seen = 0               # 进入 admit() 的总次数（含被忽略的）

    def get(self):
        with self.lock:
            return self.state

    def set(self, state, reason=""):
        with self.lock:
            self.state = state
            if reason:
                self.reason = reason
        return state

    def error(self, reason=""):
        with self.lock:
            self.state = ST_ERROR
            self.reason = reason
        log_error("listener error: %s" % reason)

    def admit(self):
        """钩子回调进门：只有 listening 才放行。

        v1.3.2 之前这里只挡 paused / quitting，init 和 error 状态照样入账——
        钩子装好到状态切到 listening 之间、以及钩子出错之后，按键会被算进来，
        等于把一个「不可信区间」的按键当成真数据。现在改成白名单：
        除 listening 之外一律不放行，并且分开记账：

        - paused  ：用户主动暂停，计入 dropped（不算异常，也不算丢数据）
        - 其余状态：init / error / quitting，计入 rejected（不该发生的输入）

        恒等式：seen == 准入数 + dropped + rejected。
        """
        with self.lock:
            self.seen += 1
            if self.state == ST_LISTEN:
                return True
            if self.state == ST_PAUSED:
                self.dropped += 1
            else:
                self.rejected += 1
            return False

    def pause(self):
        with self.lock:
            if self.state != ST_LISTEN:
                return False
            self.state = ST_PAUSED
            return True

    def resume(self):
        with self.lock:
            if self.state != ST_PAUSED:
                return False
            self.state = ST_LISTEN
            return True

    def snapshot(self):
        with self.lock:
            return self.state, self.dropped, self.seen

    def counters(self):
        """四个计数的整体快照，给测试和排查用（snapshot 的三元组签名保持不变）。"""
        with self.lock:
            return {"state": self.state, "seen": self.seen,
                    "dropped": self.dropped, "rejected": self.rejected}


LISTENER = ListenerState()


def on_key(vk):
    """钩子回调里跑的函数：只做整数运算、一次取窗口、一次入队，绝不碰磁盘。

    v1.4.4 安全整改 M-2：以前前台窗口变化时会在这里同步 OpenProcess 解析程序名，
    解析慢或系统卡顿时会顶到系统的 LowLevelHooksTimeout，钩子被系统静默摘掉、
    而界面还显示「正在监听」。现在解析交给 app-resolver 线程，这里只把 hwnd
    丢进队列，并立刻从 APP_LABELS 里取现成的名字（没有就先不记程序名）。
    """
    lbl = None
    # 暂停判断放在最前面：暂停期间连前台窗口都不查，省得白费力气
    if not LISTENER.admit():
        return
    KEY_MONO[0] = time.monotonic()
    # 只取前台进程的可执行文件名，绝不取窗口标题、绝不取输入内容
    if apps_enabled():
        try:
            hw = user32.GetForegroundWindow()
            if hw != FG_HWND[0]:
                FG_HWND[0] = hw
                queue_app_resolve(hw)      # 只入队，解析在别的线程
            lbl = APP_LABELS.get(hw)
        except Exception:
            lbl = None
    h = cur_hour()
    ts = time.time()
    with PEND_LOCK:
        PEND["keys"] += 1
        PEND["hourly"][h] += 1
        PEND["last_ts"] = ts
        if vk == VK_BACK:
            PEND["backspace"] += 1
        if lbl:
            PEND["apps"][lbl] = PEND["apps"].get(lbl, 0) + 1
        PEND["touched"] = True


HOOK_REF = [None]
HOOK_HANDLE = [None]
HOOK_ERR = [0]
# 钩子回调里的异常次数：以前是一句 except: pass，回调炸了没人知道，表现是
# 「程序在跑但完全不计数」。v1.4.4 起回调里连日志都不写（写盘会把回调拖长，
# 反而更容易被系统摘钩），只累计次数并置脏标记，由健康监控线程落日志。
HOOK_EXC = [0]
HOOK_EXC_DIRTY = [0]
# v1.5.2：回调卡顿留痕。系统里要是有别的程序在键盘钩子链上卡住，
# 用户的体感就是「打字有延迟」，而这事儿跟我们一点关系都没有——
# 以前只能靠人肉猜，现在把「我们这一段花了多久」记进日志，
# 下次再卡，日志里能直接看到是卡在我们前面（收不到事件）还是后面（这里记数）。
HOOK_SLOW_SEC = 0.2
HOOK_SLOW_LAST = [0.0]
HOOK_SLOW_MAX = [0.0]
HOOK_SLOW_N = [0]
HOOK_SLOW_DIRTY = [0]


def drain_hook_exc_log():
    """把回调里攒下的异常次数写成日志。只允许非回调线程调用。"""
    if not HOOK_EXC_DIRTY[0]:
        return False
    HOOK_EXC_DIRTY[0] = 0
    log_error("钩子回调异常（累计第 %d 次），该次按键已跳过" % HOOK_EXC[0])
    return True


def drain_hook_slow_log():
    """把回调里攒下的卡顿写成日志。只允许非回调线程调用。"""
    if not HOOK_SLOW_DIRTY[0]:
        return False
    HOOK_SLOW_DIRTY[0] = 0
    log_error("钩子回调变慢：最近一次 %.0f ms，累计 %d 次，最长 %.0f ms"
              "（不是本程序的计数逻辑，是键盘钩子链上其他程序在拖）"
              % (HOOK_SLOW_LAST[0] * 1000.0, HOOK_SLOW_N[0], HOOK_SLOW_MAX[0] * 1000.0))
    return True


def _hook_proc(nCode, wParam, lParam):
    t0 = time.perf_counter()          # v1.5.2：量自己这一段花了多久
    try:
        if nCode == 0:
            if wParam == WM_KEYDOWN or wParam == WM_SYSKEYDOWN:
                kb = ctypes.cast(lParam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                vk = int(kb.vkCode)
                # 长按产生的自动重复不算新按键（v1.5.1）
                if REPEAT_FILTER.key_down(vk, time.monotonic()):
                    on_key(vk)
            elif wParam == WM_KEYUP or wParam == WM_SYSKEYUP:
                # 松开只是清状态，不计数；回调里依然只做整数运算
                kb = ctypes.cast(lParam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                REPEAT_FILTER.key_up(int(kb.vkCode))
    except Exception:
        HOOK_EXC[0] += 1
        HOOK_EXC_DIRTY[0] = 1
    # CallNextHookEx 会把键盘事件交给链上更早装的那些钩子，它们卡，我们就在这儿等
    r = user32.CallNextHookEx(None, nCode, wParam, lParam)
    dt = time.perf_counter() - t0
    if dt >= HOOK_SLOW_SEC:
        HOOK_SLOW_LAST[0] = dt
        HOOK_SLOW_N[0] += 1
        if dt > HOOK_SLOW_MAX[0]:
            HOOK_SLOW_MAX[0] = dt
        HOOK_SLOW_DIRTY[0] = 1
    return r


APP_ALIAS = {
    "chrome.exe": "Chrome",
    "msedge.exe": "Edge",
    "firefox.exe": "Firefox",
    "Code.exe": "VS Code",
    "notepad.exe": "记事本",
    "WeChat.exe": "微信",
    "QQ.exe": "QQ",
    "explorer.exe": "资源管理器",
    "WindowsTerminal.exe": "终端",
    "powershell.exe": "PowerShell",
    "pwsh.exe": "PowerShell",
    "WINWORD.EXE": "Word",
    "EXCEL.EXE": "Excel",
    "wps.exe": "WPS",
    "Minecraft.Windows.exe": "我的世界",
    "java.exe": "我的世界",
}

# v1.5.1：这几个是 Windows 外壳自己的界面宿主，不是「你在哪儿打字」。
# 以前它们会单独占一行（实测一天能刷到几千次），看着像在开始菜单里打了五千个字。
# 现在只丢掉程序名归属，按键总数和小时分布照旧算。
SHELL_NOISE = frozenset((
    "startmenuexperiencehost.exe",
    "shellexperiencehost.exe",
    "searchhost.exe",
    "shellhost.exe",
    "textinputhost.exe",
))


class KeyRepeatFilter(object):
    """按住不放时 Windows 会一直发 KEYDOWN（系统自动重复），那不是又按了一次。

    v1.5.1：实测抓到过一小时 16381 次、其中 78% 落在桌面和开始菜单上——
    就是某个键被按住（或卡住）在刷重复。这里按「键现在是按下状态」来判断：
    KEYUP 之前再来 KEYDOWN，一律当自动重复丢掉；KEYUP 之后才算新的一次。

    保险丝：某个键如果 30 秒内既没 KEYUP 也没新的 KEYDOWN（比如在别的会话里
    松开、钩子漏了松开事件），标记作废，下一次按下照常计数——宁可多算一次，
    也不能让一个键从此永远不计数。
    """

    STALE_SEC = 30.0
    MAX_KEYS = 256

    def __init__(self):
        self.down = {}            # vk -> 最近一次按下时刻（monotonic）

    def key_down(self, vk, now):
        """返回 True 表示这次要算一次按键。"""
        t = self.down.get(vk)
        self.down[vk] = now
        if len(self.down) > self.MAX_KEYS:
            self.down.clear()
            self.down[vk] = now
            return True
        if t is None:
            return True
        return (now - t) >= self.STALE_SEC

    def key_up(self, vk):
        self.down.pop(vk, None)

    def reset(self):
        self.down.clear()


REPEAT_FILTER = KeyRepeatFilter()


def flush_once(store):
    """把内存里的增量写盘，返回 (本次按键数, 最后一个按键的时间)。

    "读数值 + 清零"必须在同一个临界区里完成：拆成两步就存在窗口期，
    钩子在窗口期里加的那几个键会被清零带走，长年累月就是静默丢数。
    临界区内只做内存拷贝，写盘放在锁外，钩子不会被 IO 挡住。
    """
    with PEND_LOCK:
        if not PEND["touched"]:
            return 0, 0.0
        delta = PEND["keys"]
        back = PEND["backspace"]
        hourly = list(PEND["hourly"])
        apps = dict(PEND["apps"])
        last_ts = PEND["last_ts"]
        PEND["keys"] = 0
        PEND["backspace"] = 0
        PEND["hourly"] = [0] * 24
        PEND["apps"] = {}
        PEND["last_ts"] = 0.0
        PEND["touched"] = False

    with store.lock:
        day = store.day()
        day["keys"] += delta
        day["backspace"] += back
        h = day["hourly"]
        for i in range(24):
            if hourly[i]:
                h[i] += hourly[i]
        for k, v in apps.items():
            day["apps"][k] = day["apps"].get(k, 0) + v
        if day["first_ts"] is None:
            day["first_ts"] = dt.datetime.now().isoformat(timespec="seconds")
        store.save()
    return delta, last_ts


# ---------------------------------------------------------------- 报告窗口

FONT = "Microsoft YaHei UI"


def human(n):
    if n >= 10000:
        return L("unit.wan") % (n / 10000.0)
    return "%d" % n


def fmt_dur(sec):
    sec = int(sec)
    h, m = sec // 3600, (sec % 3600) // 60
    if h:
        return L("unit.hour_min") % (h, m)
    if m:
        return L("unit.min") % m
    return L("unit.sec") % sec


def peak_range(hourly):
    if not any(hourly):
        return L("unit.not_started")
    i = max(range(24), key=lambda k: hourly[k])
    return "%02d:00 - %02d:00" % (i, (i + 1) % 24)


def render_report(store, date_key=None, on_ready=None, parent=None):
    """统计卡片。

    不带 parent：自己建 Tk 并 mainloop（--report 命令行、现有测试都走这条路）。
    带 parent：建成 Toplevel 并 wait_window，挂在主界面的 Tcl 解释器上——
    两个 Tcl 解释器跨线程会直接 abort，这个是踩过的坑。
    """
    import tkinter as tk

    date_key = date_key or today_key()
    day = store.day(date_key)
    days = store.data["days"]
    yk = (dt.date.fromisoformat(date_key) - dt.timedelta(days=1)).isoformat()
    yday = days.get(yk) or new_day()

    # 配色跟随系统的明暗模式，不改数据、不联网，只读一个注册表值
    def prefers_light():
        try:
            import winreg
            k = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                               r"Software\Microsoft\Windows\CurrentVersion"
                               r"\Themes\Personalize")
            v, _ = winreg.QueryValueEx(k, "AppsUseLightTheme")
            winreg.CloseKey(k)
            return bool(v)
        except Exception:
            return True

    theme = os.environ.get("TYPECOUNT_THEME", "auto").lower()
    if theme == "dark":
        light_mode = False
    elif theme == "light":
        light_mode = True
    else:
        light_mode = prefers_light()

    if light_mode:
        bg, card, ink, sub = "#eef1f6", "#ffffff", "#101216", "#8b9099"
        line, accent, hot = "#e7ebf2", "#2f6bff", "#ff8a1f"
        ghost, track = "#f1f4f9", "#eef1f6"
        green, orange = "#0f9d58", "#d9480f"
        accent_hi = "#245ce0"       # 主按钮悬停色
    else:
        bg, card, ink, sub = "#0d0f14", "#171a21", "#f3f5f9", "#8d93a1"
        line, accent, hot = "#252a34", "#4d84ff", "#ff9a3c"
        ghost, track = "#1e232d", "#232936"
        green, orange = "#3ddc84", "#ff8a5c"
        accent_hi = "#3f74e0"       # 主按钮悬停色

    root = tk.Toplevel(parent) if parent is not None else tk.Tk()
    root.title(L("app.name"))
    if parent is None:
        apply_window_icon(root)
    root.configure(bg=bg)
    root.resizable(False, False)
    root.attributes("-topmost", True)

    W = 460
    sw = root.winfo_screenwidth()
    sh = root.winfo_screenheight()

    cv = tk.Canvas(root, width=W, height=640, bg=bg, highlightthickness=0)
    cv.pack()

    def rrect(x0, y0, x1, y1, r, **kw):
        pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r,
               x1, y1 - r, x1, y1, x1 - r, y1, x0 + r, y1,
               x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
        return cv.create_polygon(pts, smooth=True, splinesteps=28, **kw)

    def shadow(x0, y0, x1, y1, r):
        # Tk 没有半透明，用两层比背景稍深的圆角模拟一点浮起感
        rrect(x0, y0 + 3, x1, y1 + 3, r, fill=line, outline="")
        rrect(x0, y0 + 1, x1, y1 + 1, r, fill=line, outline="")

    pad = 20
    x0, x1 = pad, W - pad

    # ---------- 顶部 ----------
    d = dt.date.fromisoformat(date_key)
    if LANG[0] == "zh":
        week = "周" + "一二三四五六日"[d.weekday()]
        date_txt = L("report.date_md") % (d.month, d.day)
    else:
        week = d.strftime("%a")          # C locale，稳定出 Mon/Tue
        date_txt = L("report.date_md") % (d.strftime("%b"), d.day)
    date_id = cv.create_text(24, 30, text=date_txt,
                             anchor="w", fill=ink, font=(FONT, 17, "bold"))
    dbox = cv.bbox(date_id)
    cv.create_text(dbox[2] + 10, 33, text=week, anchor="w",
                   fill=sub, font=(FONT, 10))
    cv.create_text(W - 24, 32, text=L("report.generated") % time.strftime("%H:%M"),
                   anchor="e", fill=sub, font=(FONT, 9))

    # ---------- 主数字卡 ----------
    hy0, hy1 = 54, 178
    shadow(x0, hy0, x1, hy1, 18)
    rrect(x0, hy0, x1, hy1, 18, fill=card, outline="")

    cv.create_text(x0 + 20, hy0 + 24, text=L("report.today"), anchor="w",
                   fill=sub, font=(FONT, 10))
    num = cv.create_text(x0 + 20, hy0 + 70, text=human(day["keys"]), anchor="w",
                         fill=ink, font=(FONT, 42, "bold"))
    bx = cv.bbox(num)
    cv.create_text(bx[2] + 10, hy0 + 82, text=L("report.keys_unit"), anchor="w",
                   fill=sub, font=(FONT, 11))

    diff = day["keys"] - yday["keys"]
    if yday["keys"] > 0:
        if diff >= 0:
            pct = diff / float(yday["keys"]) * 100
            cmp_txt = L("report.cmp_up") % (human(diff), pct)
            cmp_fg, chip = green, ghost
        else:
            pct = -diff / float(yday["keys"]) * 100
            cmp_txt = L("report.cmp_down") % (human(-diff), pct)
            cmp_fg, chip = orange, ghost
    else:
        cmp_txt, cmp_fg, chip = L("report.cmp_none"), sub, ghost

    # 底板宽度按实测字形算，中英文都贴边；以前按字数估，英文会裁字
    chip_txt = cv.create_text(x0 + 34, hy0 + 112, text=cmp_txt, anchor="w",
                              fill=cmp_fg, font=(FONT, 9))
    _tb = cv.bbox(chip_txt)
    chip_bg = rrect(x0 + 20, hy0 + 100, _tb[2] + 12, hy0 + 124, 12,
                    fill=chip, outline="")
    cv.tag_lower(chip_bg, chip_txt)

    # ---------- 三宫格 ----------
    my0, my1 = 190, 272
    shadow(x0, my0, x1, my1, 16)
    rrect(x0, my0, x1, my1, 16, fill=card, outline="")
    items = [(L("report.peak"), peak_range(day["hourly"])),
             (L("report.backspace"), L("report.times") % day["backspace"]),
             (L("report.active"), fmt_dur(day["active_seconds"]))]
    span = (x1 - x0) / 3.0
    for i, (k, v) in enumerate(items):
        cx = x0 + span * (i + 0.5)
        cv.create_text(cx, my0 + 32, text=v, anchor="center", fill=ink,
                       font=(FONT, 13, "bold"))
        cv.create_text(cx, my0 + 56, text=k, anchor="center", fill=sub,
                       font=(FONT, 9))
        if i:
            cv.create_line(x0 + span * i, my0 + 20, x0 + span * i, my1 - 20,
                           fill=line)

    # ---------- 全天分布 ----------
    cy0, cy1 = 284, 440
    shadow(x0, cy0, x1, cy1, 16)
    rrect(x0, cy0, x1, cy1, 16, fill=card, outline="")
    cv.create_text(x0 + 20, cy0 + 24, text=L("report.hourly"), anchor="w", fill=ink,
                   font=(FONT, 10, "bold"))
    hourly = day["hourly"]
    mx = max(hourly) if any(hourly) else 1
    peak_i = max(range(24), key=lambda k: hourly[k]) if any(hourly) else -1
    if peak_i >= 0:
        cv.create_text(x1 - 20, cy0 + 24,
                       text=L("report.hourly_peak") % human(hourly[peak_i]),
                       anchor="e", fill=hot, font=(FONT, 9))

    area_y0, area_y1 = cy0 + 44, cy1 - 34
    base = area_y1
    cv.create_line(x0 + 18, base, x1 - 18, base, fill=line)
    bw = (x1 - 18 - (x0 + 18)) / 24.0
    for i, v in enumerate(hourly):
        bx0 = x0 + 18 + i * bw + 1.4
        bx1 = bx0 + bw - 2.8
        if v:
            hgt = max(3.0, (v / float(mx)) * (base - area_y0))
            rrect(bx0, base - hgt, bx1, base, 3,
                  fill=(hot if i == peak_i else accent), outline="")
        else:
            cv.create_line(bx0, base, bx1, base, fill=track, width=3)
        if i in (0, 6, 12, 18, 23):
            cv.create_text(bx0 + (bw - 2.8) / 2.0, cy1 - 16, text=str(i),
                           anchor="center", fill=sub, font=(FONT, 8))

    # ---------- 主要在哪儿打的 ----------
    apps = sorted(day["apps"].items(), key=lambda kv: -kv[1])[:TOPN]
    row_h = 30
    ay0 = 452
    ay1 = ay0 + 56 + max(1, len(apps)) * row_h
    shadow(x0, ay0, x1, ay1, 16)
    rrect(x0, ay0, x1, ay1, 16, fill=card, outline="")
    cv.create_text(x0 + 20, ay0 + 24, text=L("report.apps"), anchor="w", fill=ink,
                   font=(FONT, 10, "bold"))

    if not apps:
        cv.create_text(x0 + 20, ay0 + 60, text=L("report.no_data"), anchor="w",
                       fill=sub, font=(FONT, 9))
    colors = [accent, hot, green, "#9a6bff"]
    total = max(1, day["keys"])
    for i, (name, cnt) in enumerate(apps):
        ry = ay0 + 52 + i * row_h
        col = colors[i % len(colors)]
        cv.create_oval(x0 + 20, ry + 3, x0 + 30, ry + 13, fill=col, outline="")
        pretty = app_label(name) or name
        label = pretty if len(pretty) <= 10 else pretty[:9] + "…"
        cv.create_text(x0 + 38, ry + 8, text=label, anchor="w", fill=ink,
                       font=(FONT, 9))
        trx0, trx1 = x0 + 150, x1 - 74
        rrect(trx0, ry + 5, trx1, ry + 11, 3, fill=track, outline="")
        wbar = (trx1 - trx0) * (cnt / float(total))
        if wbar >= 3:
            rrect(trx0, ry + 5, trx0 + wbar, ry + 11, 3, fill=col, outline="")
        cv.create_text(x1 - 20, ry + 8, text="%d%%" % round(cnt * 100.0 / total),
                       anchor="e", fill=sub, font=(FONT, 9))

    # ---------- 底部按钮 ----------
    by0 = ay1 + 18
    by1 = by0 + 36
    note_y = by1 + 22
    H = note_y + 14

    def pill(x_from, w, fill, fg, text, tag, outline=""):
        # 形状和文字挂同一个动作标签：点在字上也算点按钮，悬停在字上也有反馈。
        # 只绑多边形的话，鼠标正对着字形那一小块是没反应的（v1.2.0 的问题）。
        action = "btn_" + tag
        bg_tag = action + "_bg"
        r = rrect(x_from, by0, x_from + w, by1, 18, fill=fill, outline=outline)
        cv.itemconfigure(r, tags=(action, bg_tag, "hand"))
        t = cv.create_text(x_from + w / 2.0, by0 + 18, text=text, fill=fg,
                           font=(FONT, 10), tags=(action, "hand"))
        return t

    pill(24, 150, accent, "#ffffff", L("report.ok"), "ok")
    copy_label = pill(186, 150, card, ink, L("report.copy"), "copy", outline=line)

    def do_copy():
        txt = L("report.copy_body") % (date_key, day["keys"], day["backspace"],
                                       peak_range(day["hourly"]),
                                       fmt_dur(day["active_seconds"]))
        root.clipboard_clear()
        root.clipboard_append(txt)
        cv.itemconfigure(copy_label, text=L("report.copied"))
        root.after(1200, lambda: cv.itemconfigure(copy_label, text=L("report.copy")))

    # 关窗必须挪到事件派发之后：在画布 item 绑定里直接 destroy 顶层窗口，
    # Tcl 会在自己派发栈里踩已释放的画布结构，进程直接 panic
    # （alloc: invalid block，退出码 0xC0000003，实机两次两次复现）。
    cv.tag_bind("btn_ok", "<Button-1>", lambda e: root.after_idle(root.destroy))
    cv.tag_bind("btn_copy", "<Button-1>", lambda e: do_copy())
    cv.tag_bind("hand", "<Enter>", lambda e: cv.configure(cursor="hand2"))
    cv.tag_bind("hand", "<Leave>", lambda e: cv.configure(cursor=""))

    cv.create_text(W / 2.0, note_y, anchor="center",
                   text=L("report.footer"),
                   fill=sub, font=(FONT, 8))

    # 鼠标移到按钮上有反馈，纯视觉；绑在动作标签上，所以移到字上一样会亮
    for action, base, hov in (("btn_ok", accent, accent_hi), ("btn_copy", card, ghost)):
        cv.tag_bind(action, "<Enter>",
                    lambda e, t=action + "_bg", c=hov: cv.itemconfigure(t, fill=c))
        cv.tag_bind(action, "<Leave>",
                    lambda e, t=action + "_bg", c=base: cv.itemconfigure(t, fill=c))

    cv.configure(height=H)
    root.geometry("%dx%d+%d+%d" % (W, H, (sw - W) // 2, max(30, (sh - H) // 2 - 30)))

    root.bind("<Escape>", lambda e: root.destroy())
    try:
        root.lift()
        root.focus_force()
        root.after(600, lambda: root.attributes("-topmost", True))
    except Exception:
        pass

    # 深色主题下把标题栏一起染黑，不然一片白框配黑卡片很割裂
    if not light_mode:
        try:
            u32 = ctypes.WinDLL("user32")
            u32.GetParent.restype = ctypes.c_void_p
            u32.GetParent.argtypes = [ctypes.c_void_p]
            dwm = ctypes.WinDLL("dwmapi")
            hwnd = u32.GetParent(root.winfo_id())
            on = ctypes.c_int(1)
            # 20 = DWMWA_USE_IMMERSIVE_DARK_MODE，19 是旧版 Windows 的编号
            dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(on), 4)
            dwm.DwmSetWindowAttribute(hwnd, 19, ctypes.byref(on), 4)
        except Exception:
            pass

    # 窗口内部的任何异常都收进 failure，退出时统一抛回调度线程。
    # 之前只 log 不上抛，show_report_async 看不到失败，300 秒冷却就不会触发。
    # 只留一句话不留异常对象：异常带着整条栈，栈里的 root 会形成引用环，
    # 最后在主线程被 gc 回收，触发 Tcl_AsyncDelete 直接 abort（实测必崩）。
    failure = []

    def _fail(exc=None):
        if exc is not None:
            msg = "%s: %s" % (type(exc).__name__, exc)
            failure.append(msg)
            log_error("report window failed: " + msg)
        try:
            root.destroy()
        except Exception:
            pass

    # Tk 回调（按钮、after 定时）里抛的异常不会自己冒出来，走这个钩子收
    root.report_callback_exception = lambda etype, evalue, tb: _fail(evalue)

    # 窗口真正立起来了才回调，调用方拿这个信号去落"今天已弹过"的标记
    if on_ready:
        try:
            root.update()
            on_ready()
        except Exception as e:
            _fail(e)

    if not failure:
        try:
            if parent is not None:
                root.wait_window()      # 挂在主界面下：等这个 Toplevel 关掉就回来
            else:
                root.mainloop()
        except Exception as e:
            _fail(e)

    # 收尾必须在本线程做完：Tk 解释器在哪条线程建的就该在哪条线程销毁，
    # 留到主线程 gc 会触发 Tcl_AsyncDelete 直接把进程 abort（实测三次三次崩）。
    try:
        root.destroy()
    except Exception:
        pass
    try:
        root.unbind("<Escape>")
        root.report_callback_exception = _noop_callback
    except Exception:
        pass
    del root
    if parent is None:
        gc.collect()

    if failure:
        raise RuntimeError("report window failed: " + failure[0])


def _noop_callback(*args):
    pass


REPORT_BUSY = [False]      # 窗口正在显示中，别叠第二个
REPORT_RETRY_AT = [0.0]    # 上次失败后的冷却时间


def _mark_shown(store, date_key):
    with store.lock:
        store.day(date_key)["report_shown"] = True
        store.save()


def _unmark_shown(store, date_key):
    """标记过之后又崩了，把标记撤回，别让今天从此不再弹。"""
    with store.lock:
        store.day(date_key)["report_shown"] = False
        store.save()


def show_report_async(store, date_key=None, mark_on_ready=True):
    """起一个线程显示统计窗口。

    成功显示 → 回调里把 report_shown 落成 True；
    中途抛异常（含窗口内部异常，render_report 会一路抛上来）
    → 撤回标记、记日志、冷却 5 分钟后再试，
      避免"标记了但其实没弹出来，当天就再也不弹"；
    连线程都没起来 → 复位忙标志 + 冷却，不能让报告功能永久卡死。
    """
    if REPORT_BUSY[0]:
        return False
    REPORT_BUSY[0] = True
    dk = date_key or today_key()

    def run():
        marked = [False]

        def ready():
            _mark_shown(store, dk)
            marked[0] = True

        try:
            render_report(store, dk, on_ready=ready if mark_on_ready else None)
        except Exception:
            log_error("report failed, retry in 300s")
            REPORT_RETRY_AT[0] = time.monotonic() + 300.0
            if marked[0]:
                _unmark_shown(store, dk)
        finally:
            REPORT_BUSY[0] = False

    # 线程起不来的话 run() 一次都不会跑，里面的 finally 也就不执行，
    # 光靠 finally 复位 REPORT_BUSY 会留下永久 True，报告从此再也不弹。
    # 所以 start() 本身也要兜一层。
    try:
        threading.Thread(target=run, daemon=True).start()
    except Exception as e:
        REPORT_BUSY[0] = False
        log_error("report thread failed to start (%s: %s), retry in 300s"
                  % (type(e).__name__, e))
        REPORT_RETRY_AT[0] = time.monotonic() + 300.0
        return False
    return True


# ---------------------------------------------------------------- 系统托盘
#
# 不引第三方托盘库（pystray 要配 Pillow，装完常驻多几 MB，还要额外打依赖说明），
# 直接用 shell32 的 Shell_NotifyIconW，图标是两个随包发的小 ico 文件。
# 托盘窗口是 message-only 窗口，挂在已有消息循环的那个线程上，不多开线程。

WM_TRAY = 0x8001              # WM_APP + 1，托盘回调消息
WM_NULL = 0x0000
WM_QUIT = 0x0012
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_STATE = 0x1, 0x2, 0x4, 0x8
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x10
LR_DEFAULTSIZE = 0x40
IDI_APPLICATION = 32512
MF_STRING, MF_SEPARATOR, MF_GRAYED = 0, 0x800, 0x1
TPM_RETURNCMD, TPM_RIGHTBUTTON, TPM_NONOTIFY = 0x100, 0x2, 0x80
HWND_MESSAGE = -3

# shell32 在文件开头就加载了（CommandLineToArgvW 用），这里直接复用。
# 注意别重新 WinDLL 一遍：那会把已经设好的函数原型全部清掉。
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)

user32.CreateWindowExW.restype = ctypes.c_void_p
user32.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                   ctypes.c_void_p]
user32.DefWindowProcW.restype = LRESULT
user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.RegisterClassW.argtypes = [ctypes.c_void_p]
user32.LoadImageW.restype = ctypes.c_void_p
user32.LoadImageW.argtypes = [ctypes.c_void_p, wt.LPCWSTR, wt.UINT,
                              ctypes.c_int, ctypes.c_int, wt.UINT]
user32.LoadIconW.restype = ctypes.c_void_p
user32.LoadIconW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
user32.CreatePopupMenu.restype = ctypes.c_void_p
user32.AppendMenuW.argtypes = [ctypes.c_void_p, wt.UINT, ctypes.c_size_t, wt.LPCWSTR]
user32.TrackPopupMenu.restype = ctypes.c_int
user32.TrackPopupMenu.argtypes = [ctypes.c_void_p, wt.UINT, ctypes.c_int, ctypes.c_int,
                                  ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p]
user32.DestroyMenu.argtypes = [ctypes.c_void_p]
user32.DestroyWindow.argtypes = [wt.HWND]
user32.DestroyIcon.restype = wt.BOOL
user32.DestroyIcon.argtypes = [ctypes.c_void_p]
user32.GetCursorPos.argtypes = [ctypes.POINTER(wt.POINT)]
user32.SetForegroundWindow.argtypes = [wt.HWND]
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.MessageBoxW.argtypes = [wt.HWND, wt.LPCWSTR, wt.LPCWSTR, wt.UINT]
kernel32.GetCurrentThreadId.restype = wt.DWORD
user32.PostThreadMessageW.argtypes = [wt.DWORD, wt.UINT, wt.WPARAM, wt.LPARAM]
shell32.Shell_NotifyIconW.argtypes = [wt.DWORD, ctypes.c_void_p]


class GUID(ctypes.Structure):
    _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD), ("Data3", wt.WORD),
                ("Data4", ctypes.c_ubyte * 8)]


class NOTIFYICONDATAW(ctypes.Structure):
    """只声明到 szInfoTitle 为止，够用且不受不同 Windows 版本结构体长度差异影响。"""
    _fields_ = [("cbSize", wt.DWORD),
                ("hWnd", wt.HWND),
                ("uID", wt.UINT),
                ("uFlags", wt.UINT),
                ("uCallbackMessage", wt.UINT),
                ("hIcon", ctypes.c_void_p),
                ("szTip", wt.WCHAR * 128),
                ("dwState", wt.DWORD),
                ("dwStateMask", wt.DWORD),
                ("szInfo", wt.WCHAR * 256),
                ("uVersion", wt.UINT),
                ("szInfoTitle", wt.WCHAR * 64),
                ("dwInfoFlags", wt.DWORD),
                ("guidItem", GUID),
                ("hBalloonIcon", ctypes.c_void_p)]


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wt.UINT),
                ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int),
                ("hInstance", ctypes.c_void_p),
                ("hIcon", ctypes.c_void_p),
                ("hCursor", ctypes.c_void_p),
                ("hbrBackground", ctypes.c_void_p),
                ("lpszMenuName", wt.LPCWSTR),
                ("lpszClassName", wt.LPCWSTR)]


def assets_dir():
    # 打包后（PyInstaller）资源在解包目录；源码运行仍是脚本同级
    if getattr(sys, "frozen", False):
        base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(sys.executable)))
    else:
        base = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, "assets")


def window_icon_path():
    """主窗口图标就用托盘那个 ico，保证两边是同一套视觉。缺文件返回 None。"""
    p = os.path.join(assets_dir(), "typecount.ico")
    return p if os.path.isfile(p) else None


def apply_window_icon(window):
    """给 Tk 窗口挂图标。图标缺失或 Tk 不认，都不许影响主程序，返回是否挂上。"""
    p = window_icon_path()
    if not p:
        log_error("window icon missing: %s" % os.path.join(assets_dir(), "typecount.ico"))
        return False
    try:
        window.iconbitmap(default=p)
        return True
    except Exception as e:
        log_error("window icon failed: %s" % e)
        return False


class Tray(object):
    """系统托盘。start() 必须跑在有消息循环的那个线程里。

    on_open / on_toggle / on_status / on_quit 都是在这个线程里被调用的回调，
    回调里绝对不能碰 Tk——只改状态、往队列里塞命令。
    """

    MENU_OPEN = 1
    MENU_TOGGLE = 2
    MENU_STATUS = 3
    MENU_QUIT = 4

    def __init__(self, tip=None, on_open=None, on_toggle=None,
                 on_status=None, on_quit=None):
        self.tip = tip if tip is not None else L("app.name")
        self.on_open = on_open
        self.on_toggle = on_toggle
        self.on_status = on_status
        self.on_quit = on_quit
        self.hwnd = None
        self.hicon_ok = None
        self.hicon_paused = None
        self._own_ok = False          # True 表示这个句柄是 LoadImageW 出来的，归我们销毁
        self._own_paused = False      # 共享系统图标 / 与 ok 共用同一个句柄时为 False
        self.paused = False
        self.added = False
        self.cls = "TypeCountTrayWnd"
        self._proc = WNDPROC(self._wndproc)   # 必须留引用，回收就崩

    # ---- 图标
    def _free_icons(self):
        """只销毁自己 LoadImageW 出来的图标句柄，幂等。

        LoadIconW(None, IDI_APPLICATION) 拿到的是全系统共享图标，
        DestroyIcon 它会影响到别的程序；paused 图标加载失败时会与 ok 共用同一个
        句柄，也不能销毁两次。所以按「谁创建的谁负责」记账，重复调用也不会出事。
        """
        targets = []
        if self._own_ok and self.hicon_ok:
            targets.append(self.hicon_ok)
        if self._own_paused and self.hicon_paused and self.hicon_paused not in targets:
            targets.append(self.hicon_paused)
        for h in targets:
            try:
                # LoadImageW 的 restype 是 c_void_p，句柄本身就是 c_void_p；
                # 再套一层 c_void_p() 会抛 "cannot be converted to pointer"
                user32.DestroyIcon(h if isinstance(h, ctypes.c_void_p)
                                   else ctypes.c_void_p(h))
            except Exception:
                log_error()
        self.hicon_ok = None
        self.hicon_paused = None
        self._own_ok = False
        self._own_paused = False

    def _load_icons(self):
        self._free_icons()            # 重复 start 时先清掉上一轮，避免句柄累积
        d = assets_dir()
        ok = os.path.join(d, "typecount.ico")
        paused = os.path.join(d, "typecount_paused.ico")
        self.hicon_ok = user32.LoadImageW(None, ok, IMAGE_ICON, 0, 0,
                                          LR_LOADFROMFILE | LR_DEFAULTSIZE)
        self._own_ok = bool(self.hicon_ok)
        self.hicon_paused = user32.LoadImageW(None, paused, IMAGE_ICON, 0, 0,
                                              LR_LOADFROMFILE | LR_DEFAULTSIZE)
        self._own_paused = bool(self.hicon_paused)
        if not self.hicon_ok:
            self.hicon_ok = user32.LoadIconW(None, ctypes.c_void_p(IDI_APPLICATION))
            self._own_ok = False      # 共享系统图标，不归我们销毁
        if not self.hicon_paused:
            self.hicon_paused = self.hicon_ok
            self._own_paused = False  # 与 ok 同一个句柄，销毁交给 ok 那一份

    def _nid(self):
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self.hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAY
        nid.hIcon = self.hicon_paused if self.paused else self.hicon_ok
        nid.szTip = self.tip if not self.paused else self.tip + L("tray.paused_suffix")
        return nid

    # ---- 生命周期
    def start(self):
        """建窗口 → 装图标 → 注册托盘。任何一步失败都不留半初始化状态。"""
        if self.hwnd or self.added:
            self.stop()               # 重复 start：先把上一轮清干净
        try:
            hinst = kernel32.GetModuleHandleW(None)
            wc = WNDCLASSW()
            wc.lpfnWndProc = self._proc
            wc.hInstance = hinst
            wc.lpszClassName = self.cls
            user32.RegisterClassW(ctypes.byref(wc))   # 已注册过就会失败，忽略
            self.hwnd = user32.CreateWindowExW(0, self.cls, "TypeCount", 0, 0, 0, 0, 0,
                                               ctypes.c_void_p(HWND_MESSAGE), None,
                                               hinst, None)
            if not self.hwnd:
                log_error("tray window create failed, err=%d" % ctypes.get_last_error())
                self.stop()
                return False
            self._load_icons()
            if not self.hicon_ok:
                # 两个 .ico 都读不到、连系统兜底图标也拿不到，托盘图标是空的
                log_error("tray icon load failed, err=%d" % ctypes.get_last_error())
                self.stop()           # 窗口 + 已加载的图标一起回收
                return False
            nid = self._nid()
            ctypes.set_last_error(0)
            if not shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)):
                log_error("Shell_NotifyIcon(NIM_ADD) failed, err=%d"
                          % ctypes.get_last_error())
                self.stop()           # 图标 + 窗口一起回收
                return False
            self.added = True
            return True
        except Exception:
            log_error()
            self.stop()
            return False

    def set_paused(self, paused):
        self.paused = bool(paused)
        if not self.added:
            return False
        nid = self._nid()
        return bool(shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid)))

    def stop(self):
        """删图标 + 销毁窗口 + 释放图标句柄，可重复调用。"""
        if self.added:
            try:
                nid = self._nid()
                shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
            except Exception:
                log_error()
            self.added = False
        if self.hwnd:
            try:
                user32.DestroyWindow(self.hwnd)
            except Exception:
                log_error()
            self.hwnd = None
        self._free_icons()

    # ---- 菜单
    def _menu(self):
        h = user32.CreatePopupMenu()
        user32.AppendMenuW(h, MF_STRING, self.MENU_OPEN, L("tray.menu_open"))
        user32.AppendMenuW(h, MF_SEPARATOR, 0, None)
        label = L("tray.menu_resume") if self.paused else L("tray.menu_pause")
        user32.AppendMenuW(h, MF_STRING, self.MENU_TOGGLE, label)
        user32.AppendMenuW(h, MF_STRING, self.MENU_STATUS, L("tray.menu_status"))
        user32.AppendMenuW(h, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(h, MF_STRING, self.MENU_QUIT, L("tray.menu_quit"))
        return h

    def _wndproc(self, hwnd, msg, wparam, lparam):
        try:
            if msg == WM_TRAY:
                evt = int(lparam) & 0xFFFF
                if evt == WM_LBUTTONDBLCLK:
                    if self.on_open:
                        self.on_open()
                elif evt == WM_RBUTTONUP:
                    self._show_menu()
            elif msg == 0x0010:      # WM_CLOSE
                return 0
        except Exception:
            log_error()
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _show_menu(self):
        h = self._menu()
        pt = wt.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(self.hwnd)     # 不设前台，菜单点一下就消失
        cmd = user32.TrackPopupMenu(h, TPM_RETURNCMD | TPM_RIGHTBUTTON | TPM_NONOTIFY,
                                    pt.x, pt.y, 0, self.hwnd, None)
        user32.PostMessageW(self.hwnd, WM_NULL, 0, 0)
        user32.DestroyMenu(h)
        if cmd == self.MENU_OPEN and self.on_open:
            self.on_open()
        elif cmd == self.MENU_TOGGLE and self.on_toggle:
            self.on_toggle()
        elif cmd == self.MENU_STATUS and self.on_status:
            self.on_status()
        elif cmd == self.MENU_QUIT and self.on_quit:
            self.on_quit()
        return cmd


def show_status_box(text):
    """托盘「查看当前监听状态」，用户主动点的，不算打扰。"""
    threading.Thread(target=lambda: user32.MessageBoxW(None, text, L("app.name"), 0x40),
                     daemon=True).start()


# ---------------------------------------------------------------- 主循环

def stable_tag(s):
    """FNV-1a，只为算一个稳定的互斥量名字。

    不用 hashlib 是为了省内存：md5 会把 _hashlib 和 OpenSSL 两个 DLL 拖进来，
    实测常驻进程多占 2 MB 左右，这个工具用不着密码学强度。
    """
    h = 2166136261
    for b in s.encode("utf-8"):
        h = ((h ^ b) * 16777619) & 0xFFFFFFFF
    return "%08x" % h


MUTEX_HANDLE = [None]
INSTANCE_LOCK = [None]
INSTANCE_FAIL_REASON = [""]
INSTANCE_ATEXIT_REGISTERED = False   # atexit 只注册一次，重复调用不叠回调

GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
OPEN_ALWAYS = 4
FILE_ATTRIBUTE_HIDDEN = 0x2
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

kernel32.CreateFileW.restype = ctypes.c_void_p
kernel32.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p,
                                 wt.DWORD, wt.DWORD, ctypes.c_void_p]


def _acquire_instance_lock():
    """用「独占打开一个锁文件」当跨会话的单实例闸。

    v1.4.4 安全整改 M-1：`Local\\` 互斥量是按登录会话隔离的，控制台 + RDP
    两个会话各起一份不会互相看见，两份都会写同一份 stats.json。文件句柄没有
    这个限制，而且进程一死系统就释放，不会留死锁。

    v1.4.5 安全整改 R2：句柄校验收严（0 和 INVALID_HANDLE_VALUE 都算失败）。
    本进程已经持锁时这里会照常失败（OpenProcess/共享冲突），但不会动已有句柄，
    所以重复调用不会把自己的锁放掉——单实例守卫在更上层已经先挡住了重入。
    """
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        h = kernel32.CreateFileW(INSTANCE_LOCK_FILE,
                                 GENERIC_READ | GENERIC_WRITE,
                                 0,                      # 共享模式 0：别人打不开
                                 None, OPEN_ALWAYS, FILE_ATTRIBUTE_HIDDEN, None)
        if not h or h == INVALID_HANDLE_VALUE:
            log_error("instance.lock 打开失败 err=%d" % ctypes.get_last_error())
            return False
        INSTANCE_LOCK[0] = h
        return True
    except Exception:
        log_error("instance.lock 打开异常")
        return False


def _release_instance_lock():
    h = INSTANCE_LOCK[0]
    INSTANCE_LOCK[0] = None
    if h:
        try:
            kernel32.CloseHandle(h)
        except Exception:
            pass


def _release_mutex():
    """释放单实例相关的全部句柄（互斥量 + 锁文件）。可重复调用。"""
    h = MUTEX_HANDLE[0]
    MUTEX_HANDLE[0] = None
    if h:
        try:
            kernel32.CloseHandle(h)
        except Exception:
            pass
    _release_instance_lock()


def single_instance_guard():
    """单实例守卫：同会话靠互斥量，跨会话靠 instance.lock。

    返回真值句柄表示拿到单实例；返回 None 表示已经有实例在跑（原因记在
    INSTANCE_FAIL_REASON）。CreateMutexW 失败（名字被占成别的对象、资源不足）
    不再当作「正常」——退到锁文件判定，锁文件也拿不到就明确返回 None，
    调用方必须拒绝启动。

    v1.4.5 安全整改 R2：同一进程重复调用时不再新建任何句柄（以前第二次会
    再建一个互斥量句柄再关掉，极端情况下会把自己的旧句柄覆盖掉），直接按
    「本进程已经有一份在跑」返回 None，既不泄漏也不会误放别人的锁。
    """
    global INSTANCE_ATEXIT_REGISTERED
    if MUTEX_HANDLE[0] or INSTANCE_LOCK[0]:
        INSTANCE_FAIL_REASON[0] = "same-session"
        return None

    INSTANCE_FAIL_REASON[0] = ""
    tag = stable_tag(DATA_DIR.lower())
    name = "Local\\TypeCount_%s" % tag
    ctypes.set_last_error(0)
    h = kernel32.CreateMutexW(None, False, name)
    err = ctypes.get_last_error()
    if not h or h == INVALID_HANDLE_VALUE:
        # v1.4.4 安全整改 L-2：这里以前直接当成成功，等于单实例守卫静默失效
        log_error("CreateMutexW 失败 err=%d，改用 instance.lock 判定单实例" % err)
        mutex_ok = False
        h = None
    elif err == 183:
        # 已经有同名实例：把自己的句柄关掉再返回，避免句柄泄漏
        try:
            kernel32.CloseHandle(h)
        except Exception:
            pass
        INSTANCE_FAIL_REASON[0] = "same-session"
        return None
    else:
        MUTEX_HANDLE[0] = h
        mutex_ok = True

    if not _acquire_instance_lock():
        if mutex_ok:
            try:
                kernel32.CloseHandle(h)
            except Exception:
                pass
            MUTEX_HANDLE[0] = None
        INSTANCE_FAIL_REASON[0] = "other-session"
        return None

    if not INSTANCE_ATEXIT_REGISTERED:
        import atexit
        atexit.register(_release_mutex)
        INSTANCE_ATEXIT_REGISTERED = True
    return MUTEX_HANDLE[0] or INSTANCE_LOCK[0]


PUMP_TID = [0]
PUMP_THREAD = [None]
TRAY = [None]
PUMP_READY = threading.Event()
PING_EVENT = threading.Event()
REHOOK_EVENT = threading.Event()
REHOOK_OK = [None]
# v1.4.5 安全整改 R2：并发保护。
# HOOK_LIFECYCLE_LOCK 串起 start/stop/restart，避免健康线程和退出流程同时起两个 pump；
# REHOOK_LOCK 让两次重装请求排队，不会互相抢 REHOOK_OK 这个单槽；
# PING_LOCK 避免两次心跳互相清掉对方的等待事件。
HOOK_LIFECYCLE_LOCK = threading.RLock()
REHOOK_LOCK = threading.Lock()
PING_LOCK = threading.Lock()
HOOK_REHOOK_COUNT = [0]         # 累计成功重装次数
HOOK_REHOOK_FAIL = [0]          # 累计重装失败次数（含旧钩子摘不掉）
PUMP_RESTARTS = [0]             # pump 线程被重建次数
HOOK_CLOSING = [False]          # 程序正在收尾：之后的 start/restart 一律拒绝


def _system_input_tick():
    """系统最近一次输入的时间戳（毫秒 tick）。拿不到返回 None。"""
    try:
        li = LASTINPUTINFO()
        li.cbSize = ctypes.sizeof(LASTINPUTINFO)
        if user32.GetLastInputInfo(ctypes.byref(li)):
            return int(li.dwTime)
    except Exception:
        return None
    return None


def _install_hook_here():
    """在当前线程装钩。只能在 pump 线程里调用。返回是否成功。

    v1.4.5 安全整改 R2：旧钩子摘不掉时**不装新钩**。以前不管摘没摘成功都继续装，
    结果两个钩子同时挂在链上，每个键被数两遍（数据直接翻倍）。
    """
    old = HOOK_HANDLE[0]
    if old:
        try:
            removed = bool(user32.UnhookWindowsHookEx(old))
        except Exception:
            removed = False
            log_error()
        if not removed:
            HOOK_ERR[0] = ctypes.get_last_error()
            log_error("旧钩子摘除失败 err=%d，放弃本次重装（避免双钩重复计数）" % HOOK_ERR[0])
            HOOK_REHOOK_FAIL[0] += 1
            return False
        HOOK_HANDLE[0] = None
    ctypes.set_last_error(0)
    h = user32.SetWindowsHookExW(WH_KEYBOARD_LL, HOOK_REF[0],
                                 kernel32.GetModuleHandleW(None), 0)
    if not h:
        HOOK_ERR[0] = ctypes.get_last_error()
        log_error("SetWindowsHookExW 失败 err=%d" % HOOK_ERR[0])
        return False
    HOOK_HANDLE[0] = h
    # 新钩子接手时，按住状态一律作废：旧钩子可能漏了松开事件，
    # 留着一堆「按下未松开」的键会让它们从此不计数
    REPEAT_FILTER.reset()
    return True


def request_rehook(timeout=3.0):
    """让 pump 线程原地重装钩子。返回是否装成功。

    v1.4.5 安全整改 R2：整段加 REHOOK_LOCK。健康线程和界面线程同时想重装时，
    第二个请求会等第一个出结果再发自己的，不会出现「A 等的事件被 B 的结果满足」。
    """
    if HOOK_CLOSING[0]:
        return False
    tid = PUMP_TID[0]
    if not tid:
        return False
    with REHOOK_LOCK:
        if not PUMP_TID[0]:                       # 排队期间 pump 可能已经退出
            return False
        REHOOK_OK[0] = None
        REHOOK_EVENT.clear()
        if not user32.PostThreadMessageW(tid, WM_REHOOK, 0, 0):
            return False
        if not REHOOK_EVENT.wait(timeout):
            HOOK_REHOOK_FAIL[0] += 1
            log_error("重装请求超时（pump 线程没回应）")
            return False
        ok = bool(REHOOK_OK[0])
        if ok:
            HOOK_REHOOK_COUNT[0] += 1
        else:
            HOOK_REHOOK_FAIL[0] += 1
        return ok


def ping_pump(timeout=2.0):
    """给 pump 线程发一次心跳，问它还活着吗。"""
    if HOOK_CLOSING[0]:
        return False
    tid = PUMP_TID[0]
    if not tid:
        return False
    with PING_LOCK:
        PING_EVENT.clear()
        if not user32.PostThreadMessageW(tid, WM_PING, 0, 0):
            return False
        return PING_EVENT.wait(timeout)


def start_hook(before_loop=None):
    """低层键盘钩必须装在有消息循环的那个线程里，所以在 pump 线程内安装。

    before_loop() 在消息循环开始前、同一个线程里被调用（托盘窗口就建在这儿），
    返回 False 表示这一步失败，整个线程收摊。
    退出时先解钩再销毁托盘窗口，不留残留。
    """
    ready = threading.Event()
    ok = [False]

    def pump():
        HOOK_REF[0] = HOOKPROC(_hook_proc)
        if not _install_hook_here():
            ready.set()
            return
        PUMP_TID[0] = kernel32.GetCurrentThreadId()
        try:
            if before_loop is not None and not before_loop():
                HOOK_ERR[0] = -1
                ready.set()
                return
            ok[0] = True
            ready.set()
            msg = wt.MSG()
            while True:
                # GetMessageW 有三种返回值，必须分开处理：
                #   > 0  拿到一条消息，正常派发
                #   = 0  WM_QUIT，主动要求退出，属正常收摊
                #   = -1 出错，之后的消息循环不可信，必须进 ST_ERROR
                ctypes.set_last_error(0)
                r = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if r == 0:
                    break                      # 正常退出
                if r == -1:
                    err = ctypes.get_last_error()
                    HOOK_ERR[0] = err
                    ok[0] = False              # 让 start() 的失败分支也知道
                    LISTENER.error("消息循环异常退出，Win32 错误码 %d" % err)
                    log_error("message loop failed, GetMessageW=-1 err=%d" % err)
                    break                      # 异常退出，同样要走 finally 清理
                if msg.message == WM_PING:
                    PING_EVENT.set()
                    continue
                if msg.message == WM_REHOOK:
                    REHOOK_OK[0] = _install_hook_here()
                    REHOOK_EVENT.set()
                    continue
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            # 顺序不能反：先摘钩子，再拆托盘，最后把线程号清掉
            try:
                if HOOK_HANDLE[0]:
                    if user32.UnhookWindowsHookEx(HOOK_HANDLE[0]):
                        HOOK_HANDLE[0] = None
                    else:
                        log_error("退出时钩子摘除失败 err=%d" % ctypes.get_last_error())
            except Exception:
                log_error()
            try:
                if TRAY[0]:
                    TRAY[0].stop()
            except Exception:
                log_error()
            PUMP_TID[0] = 0
            PUMP_READY.clear()
            # v1.4.5：pump 走了就把所有等着的人叫醒，别让他们干等超时
            # （退出时正好有一次重装/心跳在等，否则要白等 3 秒）
            REHOOK_OK[0] = False
            REHOOK_EVENT.set()
            PING_EVENT.set()

    th = threading.Thread(target=pump, daemon=True, name="hooked-pump")
    with HOOK_LIFECYCLE_LOCK:
        if HOOK_CLOSING[0]:
            return False
        alive = PUMP_THREAD[0]
        if alive is not None and alive.is_alive():
            # 已经有一个 pump 在跑：不要再起第二个（两个钩子会把键数两遍）
            return True
        PUMP_THREAD[0] = th
        PUMP_READY.clear()
        th.start()
    ready.wait(3.0)
    if ok[0]:
        PUMP_READY.set()
    return ok[0]


def stop_hook(timeout=3.0):
    """让 pump 线程退出消息循环并解钩。可重复调用。"""
    with HOOK_LIFECYCLE_LOCK:
        th = PUMP_THREAD[0]
        tid = PUMP_TID[0]
        if tid:
            user32.PostThreadMessageW(tid, WM_QUIT, 0, 0)
        if th is not None and th.is_alive():
            th.join(timeout)
        stuck = th is not None and th.is_alive()
        if not stuck:
            PUMP_THREAD[0] = None
            REPEAT_FILTER.reset()      # 收工顺手清掉按住状态，下次装钩从干净状态起步
        return not stuck


# ---------------------------------------------------------------- 监听健康监控

HOOK_STALL_SEC = 120.0          # 系统这段时间有输入，但我们一个键都没收到 → 可疑
HOOK_REHOOK_COOLDOWN = 1800.0   # 两次重装之间至少隔这么久（v1.5.2：300→1800，鼠标-only 的误判别老折腾）
HEALTH_INTERVAL = 10.0
HOOK_CONFIRM_TICKS = 2          # 连续这么多轮都可疑才真重装，压掉鼠标-only 的误判
HEALTH_STOP = threading.Event()
HEALTH_THREAD = [None]
HEALTH_STATE = {"last_seen": 0, "input_tick": None, "last_action": -1e9,
                "suspect": 0, "wrap": 0}
HEALTH_ON_DEAD = [None]         # pump 心跳连续失败时的回调（由 App 注册，重建托盘）


def decide_hook_action(now, last_key_mono, seen, last_seen, input_tick,
                       last_input_tick, last_action,
                       stall=HOOK_STALL_SEC, cooldown=HOOK_REHOOK_COOLDOWN):
    """纯函数：根据「系统有没有输入」和「我们有没有计数」判断要不要重装钩子。

    返回 "none" / "rehook"。

    能判的：
    - 系统这一轮有输入、我们 stall 秒没收到键、计数也没涨 → 可疑（"rehook"）。
    - 最近 stall 秒内收到过键 / 计数还在涨 → 钩子活着。
    - 刚重装过（冷却期内）→ 先不动，避免抖动。

    判不了的（别指望它 100%）：
    - **区分不了鼠标和键盘**。`GetLastInputInfo` 只给"最近一次输入"，鼠标划过
      也算输入。用户只动鼠标不打字时这里会显示"可疑"，靠
      `HOOK_CONFIRM_TICKS` 连续确认 + 冷却期把频率压到最低，重装本身是幂等的，
      不会弄脏计数。真要精确区分，得自己统计原始输入（`WM_INPUT`），那是另一个
      量级的改动，不在本版范围。
    - **完全没键盘输入时永远判不出来**：钩子被摘、用户又一直不打字，从我们的
      视角和"用户没打字"一模一样。只有下一次真正按键并对不上账才会暴露。
    - **`GetLastInputInfo` 拿不到时（返回 None）一律不动作**，宁可漏判也不乱重装。
    - **32 位 tick 回绕**（开机 49.7 天）：`input_tick < last_input_tick` 视为回绕，
    这一轮直接返回 "none"（差值不可信，绝不让回绕本身触发重装）。只跳过这一轮，
    回绕后两边都是小值、正常递增，比较照旧生效，不会把回绕之后的输入一起忽略。
    """
    if input_tick is None or last_input_tick is None:
        return "none"
    if input_tick < last_input_tick:
        # 32 位 tick 回绕的那一下：前后差值不可信（看起来"跳回过去"），
        # 这一轮只看不动，绝不能让回绕本身当成"系统有输入"去触发重装。
        # 注意只跳过这一轮：回绕之后两边都是小值、正常递增，比较逻辑照旧生效。
        return "none"
    if input_tick == last_input_tick:
        return "none"
    if now - last_key_mono < stall:
        return "none"
    if seen != last_seen:
        return "none"
    if now - last_action < cooldown:
        return "none"
    return "rehook"


def health_tick(now=None):
    """一次健康检查。返回这次做了什么："none" / "confirming" / "rehook" / "pump-dead"。"""
    now = time.monotonic() if now is None else now
    if HOOK_CLOSING[0]:
        return "none"
    drain_hook_exc_log()
    drain_hook_slow_log()

    tick = _system_input_tick()
    seen = LISTENER.counters()["seen"]
    # 32 位 tick 回绕：只比较相等，不做减法，回绕不影响判断；回绕本身记一笔便于排查
    last_tick = HEALTH_STATE["input_tick"]
    if last_tick is not None and tick is not None and tick < last_tick:
        HEALTH_STATE["wrap"] += 1
    action = decide_hook_action(now, KEY_MONO[0], seen, HEALTH_STATE["last_seen"],
                                tick, last_tick,
                                HEALTH_STATE["last_action"])
    HEALTH_STATE["last_seen"] = seen
    HEALTH_STATE["input_tick"] = tick

    if action == "rehook":
        # 连续 N 轮都可疑才动手：鼠标-only 场景每轮都会"可疑"，
        # 但真摘钩的场景也会持续可疑，所以只多等一轮，不牺牲召回。
        HEALTH_STATE["suspect"] += 1
        if HEALTH_STATE["suspect"] < HOOK_CONFIRM_TICKS:
            return "confirming"
        HEALTH_STATE["suspect"] = 0
        HEALTH_STATE["last_action"] = now
        if request_rehook(3.0):
            log_error("钩子长时间收不到按键，已重新安装")
        else:
            LISTENER.error("钩子重新安装失败")
            log_error("钩子重新安装失败")
        return "rehook"
    HEALTH_STATE["suspect"] = 0

    # 心跳：连续两次失败才判死，避免一次调度延迟就误报
    if PUMP_TID[0] and not ping_pump(1.0) and not ping_pump(1.0):
        log_error("钩子线程心跳超时")
        if now - HEALTH_STATE["last_action"] >= HOOK_REHOOK_COOLDOWN:
            HEALTH_STATE["last_action"] = now
            cb = HEALTH_ON_DEAD[0]
            if cb is not None:
                try:
                    cb()
                except Exception:
                    log_error()
            else:
                LISTENER.error("钩子线程无响应")
        return "pump-dead"
    return "none"


def _health_loop():
    while not HEALTH_STOP.wait(HEALTH_INTERVAL):
        try:
            health_tick()
        except Exception:
            log_error()


def start_health_monitor(on_dead=None):
    HEALTH_ON_DEAD[0] = on_dead
    if HEALTH_THREAD[0] is not None and HEALTH_THREAD[0].is_alive():
        return True
    HEALTH_STOP.clear()
    th = threading.Thread(target=_health_loop, daemon=True, name="hook-health")
    HEALTH_THREAD[0] = th
    th.start()
    return True


def stop_health_monitor(timeout=2.0):
    HEALTH_STOP.set()
    th = HEALTH_THREAD[0]
    if th is not None and th.is_alive():
        th.join(timeout)
    return not (th is not None and th.is_alive())


def restart_hook(before_loop=None):
    """彻底重启 pump 线程（钩子 + 托盘）。返回是否成功。

    v1.4.5 安全整改 R2：整段持 HOOK_LIFECYCLE_LOCK，健康线程和界面线程同时
    要求重建时只会串行执行一次；程序已经在收尾（HOOK_CLOSING）时直接拒绝，
    不会在退出过程中又冒出新的钩子和托盘。
    """
    with HOOK_LIFECYCLE_LOCK:
        if HOOK_CLOSING[0]:
            return False
        if not stop_hook():
            log_error("旧 pump 线程没停下，放弃重建")
            return False
        PUMP_RESTARTS[0] += 1
        return start_hook(before_loop=before_loop)


def run_daemon():
    """无界面模式：只有钩子和落盘，没有托盘。托盘起不来时的安全退路。"""
    store = Store()
    LISTENER.set(ST_INIT)
    load_settings()
    start_app_resolver()
    if not start_hook():
        LISTENER.error("钩子安装失败，Win32 错误码 %d" % HOOK_ERR[0])
        stop_app_resolver()
        return 1
    # 只把 init 推进到 listening：消息循环若是立刻 -1 退出，LISTENER 已经是
    # ST_ERROR，这里不能把它盖回「正在监听」
    if LISTENER.get() == ST_INIT:
        LISTENER.set(ST_LISTEN)
    _write_pid_retry()
    # 无界面时没有托盘可重建，心跳失败走 LISTENER.error（状态可见性靠日志与 pid）
    start_health_monitor()
    import atexit
    atexit.register(_remove_pid)
    prev = time.time()
    try:
        while LISTENER.get() != ST_QUIT:
            time.sleep(FLUSH_SEC)
            now = time.time()
            typed, last_ts = flush_once(store)
            if typed and last_ts:
                span = min(max(0.0, last_ts - prev), FLUSH_SEC)
                with store.lock:
                    store.day()["active_seconds"] += span
                    store.save()
            prev = now
            _maybe_report(store)
    finally:
        _remove_pid()
        HOOK_CLOSING[0] = True          # 先关门：之后的 start/restart/rehook 一律拒绝
        stop_health_monitor()
        stop_hook()
        stop_app_resolver()
    return 0


_last_check = [0.0]


def _maybe_report(store):
    t = time.monotonic()
    if t - _last_check[0] < CHECK_SEC:
        return
    _last_check[0] = t
    if REPORT_BUSY[0] or t < REPORT_RETRY_AT[0]:
        return
    now = dt.datetime.now()
    with store.lock:
        day = store.day()
        if now.hour < REPORT_HOUR or day.get("report_shown") or day["keys"] <= 0:
            return
    # 注意：这里不再预先把 report_shown 置 True。
    # 标记由窗口显示成功的回调负责，弹窗失败就保持 False，冷却后可重试。
    show_report_async(store)


# ---------------------------------------------------------------- 托盘 + 主界面

STATUS_COLORS = {
    ST_LISTEN: ("#1f9d55", "#e8f7ee"),
    ST_PAUSED: ("#c26a00", "#fff4e2"),
    ST_INIT: ("#6b7280", "#f1f3f7"),
    ST_ERROR: ("#c62828", "#fdeaea"),
    ST_QUIT: ("#6b7280", "#f1f3f7"),
}


def report_due(store):
    now = dt.datetime.now()
    with store.lock:
        day = store.day()
        if now.hour < REPORT_HOUR or day.get("report_shown") or day["keys"] <= 0:
            return False
    return True


class App(object):
    """托盘 + 主界面 + 后台统计的总装。

    线程分工：
      - 主线程：Tk，主界面和统计卡片都在这里，不碰钩子；
      - pump 线程：键盘钩子 + 托盘窗口 + Win32 消息循环（托盘菜单回调也在这）；
      - flusher 线程：每 5 秒把内存增量落盘。
    托盘回调只改状态和往队列里塞命令，绝不碰 Tk；界面刷新全在主线程 tick 里做。
    """

    TICK_MS = 200

    def __init__(self):
        self.store = Store()
        self.root = None
        self.tray = None
        self.q = queue.Queue()
        self.quitting = False
        self.flush_stop = threading.Event()
        self.flusher = None
        self.status_label = None
        self.big_label = None
        self.sub_label = None
        self.toggle_btn = None
        self.apps_var = None
        self.apps_chk = None
        self._shown_state = None

    # ---------- 组装
    def start(self):
        LISTENER.set(ST_INIT)
        load_settings()                 # 先把设置读进缓存，钩子回调里只查缓存
        start_app_resolver()

        self.tray = Tray(on_open=lambda: self.q.put("open"),
                         on_toggle=self.toggle_from_tray,
                         on_status=lambda: show_status_box(self.status_text()),
                         on_quit=lambda: self.q.put("quit"))
        TRAY[0] = self.tray

        if not start_hook(before_loop=self.tray.start):
            # 钩子或托盘没起来：绝不留半启动状态
            LISTENER.error("托盘或钩子初始化失败，错误码 %s" % HOOK_ERR[0])
            user32.MessageBoxW(
                None,
                L("msg.start_fail"),
                L("app.name"), 0x10)
            self.safe_abort()
            return 2

        # 同上：消息循环若已异常退出，状态是 ST_ERROR，不能再改成「正在监听」
        if LISTENER.get() == ST_INIT:
            LISTENER.set(ST_LISTEN)
        _write_pid_retry()
        self.start_flusher()
        start_health_monitor(on_dead=self.on_pump_dead)

        # 平时不进 Tk：光托盘 + 钩子大概 12 MB，拉起 Tk 要多背 8 MB 左右。
        # 真要开界面（双击托盘、手动启动、22 点出报告）才建，建了就一直在。
        try:
            if os.environ.get("TYPECOUNT_START_HIDDEN") != "1":
                self.ensure_ui(show=True)
            if self.root is not None:
                # 界面已经建好就直接进 Tk 主循环；留在轮询里窗口会画不出来、变"未响应"
                self.root.after(self.TICK_MS, self.tick)
                self.root.mainloop()
            else:
                self.run_loops()
        finally:
            self.quit(final=False)
        return 0

    def run_loops(self):
        """没有界面时跑轻量轮询，需要界面了再交给 Tk 的 mainloop。"""
        while not self.quitting:
            if self.idle_tick():
                self.ensure_ui(show=False)
                self.root.after(self.TICK_MS, self.tick)
                self.root.mainloop()
                return
        return

    def idle_tick(self, wait=0.2):
        """返回 True 表示该把 Tk 拉起来了。"""
        try:
            cmd = self.q.get(timeout=wait)
        except queue.Empty:
            cmd = None
        while cmd is not None:
            if cmd == "quit":
                self.quit()
                return False
            if cmd == "open":
                return True
            if cmd == "refresh":
                pass          # 没有界面，状态就在托盘提示里，刷新图标即可
            try:
                cmd = self.q.get_nowait()
            except queue.Empty:
                cmd = None
        if report_due(self.store) and not REPORT_BUSY[0] \
                and time.monotonic() >= REPORT_RETRY_AT[0]:
            return True       # 到点该弹卡片了
        return False

    def ensure_ui(self, show=False):
        import tkinter as tk
        if self.root is not None:
            if show:
                self.show()
            return self.root
        self.root = tk.Tk()
        self.root.title(L("app.name"))
        apply_window_icon(self.root)
        self.root.resizable(False, False)
        self.root.protocol("WM_DELETE_WINDOW", self.hide)
        self._build()
        self.root.withdraw()
        if show:
            self.show()
        return self.root

    def safe_abort(self):
        """半启动时的兜底收尾，重复调用无副作用。"""
        LISTENER.set(ST_QUIT)
        self.flush_stop.set()
        HOOK_CLOSING[0] = True
        stop_health_monitor()
        stop_hook()
        stop_app_resolver()
        _remove_pid()
        try:
            if self.root is not None:
                self.root.destroy()
        except Exception:
            pass
        self.quitting = True

    def on_pump_dead(self):
        """健康监控发现钩子线程没反应：重建（钩子 + 托盘）。"""
        log_error("钩子线程无响应，尝试重建")
        if restart_hook(before_loop=self.tray.start if self.tray else None):
            LISTENER.set(ST_LISTEN)
            self.q.put("refresh")
            log_error("钩子线程已重建")
        else:
            LISTENER.error("钩子线程重建失败")

    # ---------- 界面
    def _build(self):
        import tkinter as tk
        bg, card, ink, sub = "#f4f6fa", "#ffffff", "#101216", "#7c828c"
        self.root.configure(bg=bg)
        wrap = tk.Frame(self.root, bg=card, padx=22, pady=18)
        wrap.pack(fill="both", expand=True, padx=10, pady=10)

        # 标题左边，语言开关右边：点一下就是另一门语言
        top = tk.Frame(wrap, bg=card)
        top.pack(fill="x")
        tk.Label(top, text=L("app.name"), bg=card, fg=ink,
                 font=(FONT, 14, "bold")).pack(side="left")
        self.lang_btn = tk.Button(top, text=L("ui.lang"), command=self.toggle_language,
                                  font=(FONT, 8), relief="flat", bd=0, bg=card,
                                  fg=sub, padx=4, pady=0, cursor="hand2",
                                  activebackground=card, activeforeground=ink)
        self.lang_btn.pack(side="right")

        self.status_label = tk.Label(wrap, text=L("ui.starting"), bg=card, fg=ink,
                                     font=(FONT, 11))
        self.status_label.pack(anchor="w", pady=(10, 2))
        self.big_label = tk.Label(wrap, text="0", bg=card, fg=ink,
                                  font=(FONT, 30, "bold"))
        self.big_label.pack(anchor="w")
        self.sub_label = tk.Label(wrap, text=L("ui.unit_keys"), bg=card, fg=sub,
                                  font=(FONT, 9))
        self.sub_label.pack(anchor="w")

        row = tk.Frame(wrap, bg=card)
        row.pack(fill="x", pady=(14, 0))
        self.toggle_btn = tk.Button(row, text=L("ui.pause"), command=self.toggle,
                                    font=(FONT, 9), relief="flat", bd=0,
                                    bg="#eef2f9", fg=ink, padx=14, pady=6,
                                    activebackground="#e2e8f4")
        self.toggle_btn.pack(side="left")
        tk.Button(row, text=L("ui.today"), command=self.show_report,
                  font=(FONT, 9), relief="flat", bd=0, bg="#eef2f9", fg=ink,
                  padx=14, pady=6, activebackground="#e2e8f4").pack(side="left", padx=8)
        tk.Button(row, text=L("ui.quit"), command=lambda: self.q.put("quit"),
                  font=(FONT, 9), relief="flat", bd=0, bg="#fdeaea", fg="#c62828",
                  padx=14, pady=6, activebackground="#fbdcdc").pack(side="left")

        tk.Label(wrap, text=L("ui.hint"),
                 bg=card, fg=sub, font=(FONT, 8)).pack(anchor="w", pady=(14, 0))
        # v1.4.4 安全整改 M-3：应用名采集的界面开关，关掉就彻底不记程序名
        self.apps_var = tk.BooleanVar(master=self.root, value=apps_enabled())
        self.apps_chk = tk.Checkbutton(
            wrap, text=L("ui.apps_check"),
            variable=self.apps_var, command=self.on_toggle_apps,
            bg=card, fg=sub, font=(FONT, 8), anchor="w",
            activebackground=card, selectcolor=card, bd=0, highlightthickness=0)
        self.apps_chk.pack(anchor="w", pady=(6, 0))
        self.refresh()

    def rebuild(self):
        """换个语言：整块界面重画一遍，比逐个改文字稳。统计逻辑一行不动。"""
        if self.root is None:
            return
        try:
            for w in self.root.winfo_children():
                w.destroy()
            self.status_label = None
            self.big_label = None
            self.sub_label = None
            self.toggle_btn = None
            self.apps_chk = None
            self.apps_var = None
            self.lang_btn = None
            self.root.title(L("app.name"))
            self._build()
        except Exception:
            log_error()

    def toggle_language(self):
        """中英互换。语言记进 settings.json，下次启动还是这门语言。"""
        new = "en" if LANG[0] == "zh" else "zh"
        try:
            s = load_settings()
            s["language"] = new
            save_settings(s)          # 写不进去就只影响这一次，界面照样切
        except Exception:
            log_error()
        set_language(new)
        if self.tray is not None:
            self.tray.tip = L("app.name")
            self.tray.set_paused(LISTENER.get() == ST_PAUSED)   # 顺手刷新托盘提示
        self.rebuild()

    def hide(self):
        if self.root is None:
            return
        try:
            self.root.withdraw()
        except Exception:
            log_error()

    def show(self):
        if self.root is None:
            return
        try:
            self.root.deiconify()
            self.root.lift()
            self.root.attributes("-topmost", True)
            self.root.after(300, lambda: self.root.attributes("-topmost", False))
        except Exception:
            log_error()
        self.refresh()
        self.maybe_show_privacy_notice()

    def on_toggle_apps(self):
        """勾选框回调：只改设置文件，不动历史数据。"""
        s = load_settings()
        want = bool(self.apps_var.get())
        s["collect_apps"] = want
        if not save_settings(s):
            # 保存失败：界面回到实际生效值，不让开关骗人
            self.apps_var.set(apps_enabled())
            log_error("程序名开关保存失败，已回退到原状态")
            try:
                from tkinter import messagebox
                messagebox.showwarning(
                    L("ui.settings_fail_title"),
                    L("ui.settings_fail_body"),
                    parent=self.root)
            except Exception:
                pass                      # 弹不出来也不影响回退结果
            return
        if not s["collect_apps"]:
            # 关掉之后不再把内存里还没落盘的程序名写进去
            with PEND_LOCK:
                PEND["apps"].clear()

    def maybe_show_privacy_notice(self):
        """首次看到界面时弹一次隐私说明，确认后记版本号，不再重复弹。"""
        if not privacy_notice_pending():
            return False
        try:
            from tkinter import messagebox
            messagebox.showinfo(L("ui.privacy_title"), PRIVACY_NOTICE_TEXT[LANG[0]],
                                parent=self.root)
        except Exception:
            log_error()
            return False
        ack_privacy_notice()
        return True

    def status_text(self):
        state, dropped, seen = LISTENER.snapshot()
        text = state_text(state)
        if state == ST_PAUSED:
            text += L("status.paused_dropped") % dropped
        return L("status.current") % text

    def refresh(self):
        state = LISTENER.get()
        fg, _bg = STATUS_COLORS.get(state, ("#101216", "#ffffff"))
        label = {"● " + state_text(state)}
        if self.status_label is not None:
            self.status_label.configure(text="● " + state_text(state), fg=fg)
        with self.store.lock:
            day = self.store.day()
            keys, back = day["keys"], day["backspace"]
        if self.big_label is not None:
            self.big_label.configure(text="%d" % keys)
            self.sub_label.configure(text=L("ui.sub_count") % back)
        if self.toggle_btn is not None:
            paused = state == ST_PAUSED
            self.toggle_btn.configure(text=L("ui.resume") if paused else L("ui.pause"),
                                      bg="#fff4e2" if paused else "#eef2f9")
        self._shown_state = state
        return label

    # ---------- 状态切换
    def toggle(self):
        if LISTENER.get() == ST_PAUSED:
            LISTENER.resume()
        else:
            LISTENER.pause()
        self.after_state_change()

    def toggle_from_tray(self):
        """托盘线程里调用：只改状态和图标，界面刷新交给 tick。"""
        if LISTENER.get() == ST_PAUSED:
            LISTENER.resume()
        else:
            LISTENER.pause()
        if self.tray is not None:
            self.tray.set_paused(LISTENER.get() == ST_PAUSED)
        self.q.put("refresh")

    def after_state_change(self):
        if self.tray is not None:
            self.tray.set_paused(LISTENER.get() == ST_PAUSED)
        self.refresh()

    # ---------- 报告
    def show_report(self):
        try:
            render_report(self.store, parent=self.root)
        except Exception:
            log_error("report window failed (from main window)")

    def maybe_auto_report(self):
        if REPORT_BUSY[0] or time.monotonic() < REPORT_RETRY_AT[0]:
            return
        if not report_due(self.store):
            return
        REPORT_BUSY[0] = True
        try:
            render_report(self.store,
                          on_ready=lambda: _mark_shown(self.store, today_key()),
                          parent=self.root)
        except Exception:
            log_error("auto report failed")
            REPORT_RETRY_AT[0] = time.monotonic() + 300.0
            _unmark_shown(self.store, today_key())
        finally:
            REPORT_BUSY[0] = False

    # ---------- 主循环
    def tick(self):
        if self.quitting:
            return
        try:
            while True:
                cmd = self.q.get_nowait()
                if cmd == "open":
                    self.show()
                elif cmd == "refresh":
                    self.refresh()
                elif cmd == "quit":
                    self.quit()
                    return
        except queue.Empty:
            pass
        if LISTENER.get() != self._shown_state:
            self.refresh()
        try:
            self.maybe_auto_report()
        except Exception:
            log_error()
        self.root.after(self.TICK_MS, self.tick)

    # ---------- 落盘线程
    def start_flusher(self):
        def loop():
            prev = time.time()
            while not self.flush_stop.wait(FLUSH_SEC):
                now = time.time()
                typed, last_ts = flush_once(self.store)
                if typed and last_ts:
                    span = min(max(0.0, last_ts - prev), FLUSH_SEC)
                    with self.store.lock:
                        self.store.day()["active_seconds"] += span
                        self.store.save()
                prev = now
        self.flusher = threading.Thread(target=loop, daemon=True, name="flusher")
        self.flusher.start()

    # ---------- 退出
    def quit(self, final=True):
        if self.quitting:
            return
        self.quitting = True
        LISTENER.set(ST_QUIT)
        self.flush_stop.set()
        HOOK_CLOSING[0] = True              # 收尾闸：不再允许新的重装/重启
        if self.flusher is not None and self.flusher.is_alive():
            self.flusher.join(3.0)
        try:
            flush_once(self.store)          # 最后一段没落盘的数据写进去
        except Exception:
            log_error()
        _remove_pid()
        stop_health_monitor()
        stop_hook()                          # 解钩 + 删托盘图标，都在 pump 线程 finally 里
        stop_app_resolver()
        if final and self.root is not None:
            try:
                self.root.quit()
                self.root.destroy()
            except Exception:
                pass


def run_app():
    if not single_instance_guard():
        # v1.4.4：以前这里静默 return 0，用户以为「点了没反应」。
        # 现在明确区分「同一会话已有实例」和「另一个登录会话已有实例」。
        reason = INSTANCE_FAIL_REASON[0]
        log_error("已有实例在运行（%s），本次不启动" % (reason or "unknown"))
        text = (L("msg.already_running")
                if reason != "other-session" else
                L("msg.other_session"))
        try:
            user32.MessageBoxW(None, text + L("msg.running_hint"),
                               L("app.name"), 0x40)
        except Exception:
            pass
        return 0
    app = App()
    return app.start()


def _ps_quote(s):
    """PowerShell 单引号字面量：内部的单引号翻倍，其余原样。

    这样带空格、单引号、$、` 的路径都只是一个字符串，不会被当成命令片段。
    """
    return "'" + str(s).replace("'", "''") + "'"


def install_startup(here=None, startup_dir=None):
    """开机自启不走写死的 Python 路径，而是交给同目录的 VBS 自己去寻。

    这样换 Python 版本、换用户名、搬文件夹都不会失效。

    v1.4.0 安全整改：以前是把路径直接拼进 `powershell -Command "..."`，
    路径里有单引号（比如用户名 O'Brien）或双引号就会把命令拆坏，理论上还能
    注入命令片段。现在改成把脚本写进临时 .ps1，所有路径用单引号字面量 +
    原样转义，再用 `-File` 调用，路径根本不进命令行。
    """
    here = here or (os.path.dirname(os.path.abspath(sys.executable))
                    if getattr(sys, "frozen", False)
                    else os.path.dirname(os.path.abspath(__file__)))
    startup = startup_dir or os.path.join(
        os.environ.get("APPDATA", os.path.expanduser("~")),
        r"Microsoft\Windows\Start Menu\Programs\Startup")
    os.makedirs(startup, exist_ok=True)
    lnk = os.path.join(startup, "打字统计.lnk")
    wscript = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                           "System32", "wscript.exe")
    vbs = os.path.join(here, "启动后台统计.vbs")
    if getattr(sys, "frozen", False):
        # 打包版直接指向 exe，不依赖同目录的 VBS 与 pythonw
        target, args = sys.executable, ""
    elif os.path.exists(vbs) and os.path.exists(wscript):
        target, args = wscript, '"%s"' % vbs
    else:  # 没有 VBS 时退回直连，仍然尽量不写死版本号
        pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        target = pyw if os.path.exists(pyw) else sys.executable
        args = '"%s"' % os.path.join(here, "typecount.py")

    script = "\r\n".join([
        "$ErrorActionPreference = 'Stop'",
        "$s = New-Object -ComObject WScript.Shell",
        "$l = $s.CreateShortcut(%s)" % _ps_quote(lnk),
        "$l.TargetPath = %s" % _ps_quote(target),
        "$l.Arguments = %s" % _ps_quote(args),
        "$l.WorkingDirectory = %s" % _ps_quote(here),
        "$l.WindowStyle = 7",
        "$l.Description = %s" % _ps_quote(L("app.name")),
        "$l.Save()",
        "",
    ])

    ps = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                      "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    if not os.path.exists(ps):
        ps = "powershell"

    fd, ps1 = tempfile.mkstemp(prefix="typecount_lnk_", suffix=".ps1")
    try:
        with os.fdopen(fd, "w", encoding="utf-8-sig") as f:
            f.write(script)
        p = subprocess.run([ps, "-NoProfile", "-NonInteractive",
                            "-ExecutionPolicy", "Bypass", "-File", ps1],
                           creationflags=0x08000000,      # CREATE_NO_WINDOW
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           timeout=30)
        if p.returncode != 0:
            log_error("install_startup failed rc=%d err=%s"
                      % (p.returncode, p.stderr.decode("utf-8", "ignore").strip()))
    except Exception:
        log_error()
    finally:
        try:
            os.remove(ps1)
        except OSError:
            pass
    return lnk


def _terminate(handle):
    """结束进程并如实报告结果。返回 (是否成功, Win32 错误码)。"""
    ctypes.set_last_error(0)
    ok = kernel32.TerminateProcess(handle, 1)
    return bool(ok), ctypes.get_last_error()


def _open_for_terminate(pid):
    """兼容旧调用：只申请 TERMINATE | SYNCHRONIZE。"""
    ctypes.set_last_error(0)
    h = kernel32.OpenProcess(0x0001 | 0x00100000, False, pid)   # TERMINATE | SYNCHRONIZE
    return (h or None), ctypes.get_last_error()


def _wait_handle_exit(handle, timeout=5.0):
    """在已经打开的句柄上等它变成有信号。返回 WaitForSingleObject 的原始码。

    0   = WAIT_OBJECT_0，进程确实退出了
    258 = WAIT_TIMEOUT，超时了，不能认定退出
    其他 = 系统错误，同样不能认定退出
    """
    return kernel32.WaitForSingleObject(handle, int(timeout * 1000))


def stop_daemon(timeout=5.0):
    """停掉后台统计的对外入口：任何异常都不许逃出去。

    内部实现是 _stop_daemon()；这里兜底一层，异常只记为日志并返回非零，
    绝不把栈抛给调用方（BAT 脚本、--stop、托盘菜单都靠返回值判断）。
    """
    try:
        return _stop_daemon(timeout)
    except Exception:
        log_error("stop_daemon: 未预期异常，已中止，未确认结束任何进程")
        print(L("stop.unexpected"))
        return 3


def _stop_daemon(timeout=5.0):
    """按 pid 文件停掉后台统计：身份核验、结束、等待都在同一个句柄上完成。

    只打开一次进程（查询 + 结束 + 同步三合一权限），核验通过后直接用这个
    句柄结束并等待，不在核验和结束之间重新打开——避免 pid 在那段时间被复用。
    任何一步无法确认（记录不可信、打不开、读不到身份、结束失败、等不到退出）
    都保留 pid 文件并记错误，只有确认进程真的没了才删 pid 文件。

    返回值：0 = 不需要停/已停掉；1 = 无法确认，未动进程；2 = pid 记录本身损坏
    （连 pid 都读不出来，什么都没做）；3 = 未预期异常（由外层兜底）。

    旧格式（只有一行 pid）的处理：pid 会被系统复用，光凭 pid 加脚本路径不足以
    认定「这就是后台统计」，所以不结束进程、保留记录，让用户按提示处理；只有
    确认这个 pid 压根不存在了，才把残留记录清掉（此时身份已经无关）。
    """
    rec = read_pid_record()
    state, pid, created = rec["state"], rec["pid"], rec["created"]
    if state == PID_MISSING:
        print(L("stop.no_pid"))
        return 0
    if state == PID_INVALID and not pid:
        # 文件坏了，连 pid 都没解出来：什么都不做，也不猜
        log_error("stop_daemon: pid 记录损坏（读不出有效 pid），未执行任何操作")
        print(L("stop.rec_corrupt"))
        return 2
    if state in (PID_LEGACY, PID_INVALID):
        # 先进去看一眼进程还在不在：87 说明 pid 已经空了，残留记录可以直接清
        h, err = _open_daemon(pid) if pid else (None, ERROR_INVALID_PARAMETER)
        if h:
            kernel32.CloseHandle(h)
            if state == PID_LEGACY:
                log_error("stop_daemon: pid=%d 的记录是旧格式（无创建时间），"
                          "无法确认身份，未动进程" % pid)
                print(L("stop.legacy") % (pid, pid))
            else:
                log_error("stop_daemon: pid=%d 的记录格式不合规（多余行/空行/创建时间非法），"
                          "无法确认身份，未动进程" % pid)
                print(L("stop.bad_format") % (pid, pid))
            return 1
        if err == ERROR_INVALID_PARAMETER:
            print(L("stop.pid_gone") % pid)
            try:
                os.remove(PID_FILE)
            except OSError:
                pass
            return 0
        log_error("stop_daemon: 旧/非法记录 pid=%s 打开失败 err=%d，未清理记录"
                  % (pid, err))
        print(L("stop.untrusted") % (pid, err))
        return 1
    h, err = _open_daemon(pid)
    if not h:
        if err == ERROR_INVALID_PARAMETER:
            print(L("stop.pid_gone") % pid)
            try:
                os.remove(PID_FILE)
            except OSError:
                pass
            return 0
        if err == ERROR_ACCESS_DENIED:
            log_error("stop_daemon: OpenProcess 权限不足 pid=%d" % pid)
            print(L("stop.no_perm") % pid)
            return 1
        log_error("stop_daemon: OpenProcess 失败 pid=%d err=%d" % (pid, err))
        print(L("stop.open_fail") % (pid, err))
        return 1
    try:
        state = classify_handle(h, pid, created)
        if state == NOT_OURS:
            print(L("stop.foreign") % pid)
            try:
                os.remove(PID_FILE)
            except OSError:
                pass
            return 0
        if state == UNKNOWN:
            log_error("stop_daemon: 无法确认 pid=%d 的身份（读取失败），未动进程" % pid)
            print(L("stop.unknown") % pid)
            return 1
        ok, terr = _terminate(h)
        if not ok:
            log_error("stop_daemon: TerminateProcess 失败 pid=%d err=%d" % (pid, terr))
            print(L("stop.term_fail") % (terr, pid))
            return 1
        rc = _wait_handle_exit(h, timeout)
    finally:
        kernel32.CloseHandle(h)
    if rc == WAIT_OBJECT_0:
        try:
            os.remove(PID_FILE)
        except OSError:
            pass
        print(L("stop.ok") % pid)
        return 0
    if rc == WAIT_TIMEOUT:
        log_error("stop_daemon: 已请求结束但 pid=%d %s 秒内未退出" % (pid, timeout))
        print(L("stop.timeout") % (pid, timeout))
        return 1
    log_error("stop_daemon: WaitForSingleObject 失败 pid=%d rc=%d" % (pid, rc))
    print(L("stop.wait_err") % (pid, rc))
    return 1


def main():
    args = sys.argv[1:]
    if "--version" in args:
        print("TypeCount %s" % VERSION)
        return
    if "--report" in args:
        # 手动查看：不改 report_shown，免得把晚上的定时汇报吞掉
        render_report(Store())
        return
    if "--stats" in args:
        s = Store()
        d = s.day()
        print(L("cli.date"), today_key())
        print(L("cli.keys"), d["keys"])
        print(L("cli.backspace"), d["backspace"])
        print(L("cli.active"), round(d["active_seconds"], 1))
        print(L("cli.peak"), peak_range(d["hourly"]))
        print(L("cli.apps"), sorted(d["apps"].items(), key=lambda kv: -kv[1])[:5])
        print(L("cli.report_shown"), d["report_shown"])
        return
    if "--install" in args:
        print(install_startup())
        return
    if "--forget-apps" in args:
        # 只删历史里的应用名统计；不带 --yes 时只报告会删多少，不动文件
        s = Store()
        go = "--yes" in args
        days, entries = s.forget_apps(dry_run=not go)
        if not entries:
            print(L("cli.forget_none"))
            return
        if go:
            print(L("cli.forget_done") % (days, entries))
        else:
            print(L("cli.forget_dry") % (days, entries))
            print(L("cli.forget_confirm"))
        return
    if "--stop" in args:
        sys.exit(stop_daemon())
    if "--headless" in args:
        # 只有钩子和落盘，没有托盘和界面；托盘起不来时的退路
        if not single_instance_guard():
            log_error("已有实例在运行（%s），--headless 本次不启动"
                      % (INSTANCE_FAIL_REASON[0] or "unknown"))
            return
        sys.exit(run_daemon())

    # 默认：托盘 + 主界面，关窗收进托盘，后台继续统计
    sys.exit(run_app())


# 启动时读一次设置，钩子回调里只查缓存，绝不触发磁盘 IO
load_settings()
# 设置读完才知道用户想用哪门语言，这时把当前语言定下来
set_language()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        log_error()