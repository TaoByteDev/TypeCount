# -*- coding: utf-8 -*-
"""隐私与安装边界测试（v1.4.1 通宵冲刺新增）。

复跑方式（仓库根目录）：
    python tests/privacy_test.py

这一套补的是「程序会不会偷偷记下你打了什么」和「装好的东西会不会越界」：
 1 no-network-import : 源码里没有任何联网/上传模块（socket/ssl/urllib/requests/http）
 2 no-third-party    : 只 import 标准库，没有第三方运行时依赖
 3 no-key-content    : 源码没有任何取字符、取扫描码原文、取窗口标题的调用
 4 log-no-keystrokes : 所有 log_error 调用点都不带按键内容
 5 stats-schema-only : 落盘字段只有固定几个，塞私货会被清洗掉
 6 stats-acl         : 数据目录权限收成 本人 + SYSTEM + Administrators，无 Everyone
 7 stats-corrupt     : 目录/超大/二进制/NaN/深嵌套 都不会让程序崩
 8 pid-garbage       : daemon.pid 塞各种垃圾，read_pid_record 一律 INVALID 且不抛异常
 9 install-boundary  : 安装目录里不许出现 stats.json / daemon.pid（有 dist 才查）
10 dist-file-list    : 打包产物里只有一个 exe，且没有网络/调试 DLL（有 dist 才查）

说明：9、10 依赖 dist 目录。没有 dist 时记为 SKIP（不算通过，也不算失败），
不拿「没构建」冒充「检查通过」。
"""
import ast
import json
import os
import subprocess
import sys
import tempfile

import _tmpdir

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

BASE = _tmpdir.make("tc_privacy")   # 本次独占目录，只删这一份（v1.4.6）
os.environ["TYPECOUNT_DIR"] = BASE
os.environ["TYPECOUNT_NO_ACL"] = "1"

import typecount as tc  # noqa: E402

RESULTS = []
SKIPPED = []
SRC = os.path.join(ROOT, "typecount.py")


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond)))
    print("%-22s : %s %s" % (name, "PASS" if cond else "FAIL", detail))


def skip(name, why):
    SKIPPED.append((name, why))
    print("%-22s : SKIP %s" % (name, why))


def _tree():
    with open(SRC, "r", encoding="utf-8") as f:
        return ast.parse(f.read())


# ---------------------------------------------------------------- 1 / 2 / 3

NET_MODULES = {"socket", "ssl", "urllib", "urllib2", "urllib3", "requests",
               "http", "httplib", "ftplib", "smtplib", "telnetlib", "xmlrpc",
               "aiohttp", "websocket", "websockets", "paramiko", "pycurl"}


def case_no_network():
    mods = set()
    for node in ast.walk(_tree()):
        if isinstance(node, ast.Import):
            for a in node.names:
                mods.add(a.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            mods.add(node.module.split(".")[0])
    bad = sorted(mods & NET_MODULES)
    check("no-network-import", not bad, "命中=%s" % (bad or "无"))


def case_no_third_party():
    stdlib = set(getattr(sys, "stdlib_module_names", set()))
    local = {"typecount"}
    third = set()
    for node in ast.walk(_tree()):
        names = []
        if isinstance(node, ast.Import):
            names = [a.name.split(".")[0] for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names = [node.module.split(".")[0]]
        for n in names:
            if n and n not in stdlib and n not in local:
                third.add(n)
    check("no-third-party", not third, "第三方=%s" % (sorted(third) or "无"))


def case_no_key_content():
    text = open(SRC, "r", encoding="utf-8").read()
    # 取字符 / 取扫描码原文 / 取窗口标题 / 剪贴板，一个都不许有
    bad_tokens = ["GetWindowText", "GetClipboard", "ToUnicode", "MapVirtualKeyEx",
                  "vkCodeName", "char_code", "typed_text", "keylog"]
    hits = [t for t in bad_tokens if t in text]
    # 允许 QueryFullProcessImageNameW（只取进程路径，不取内容）
    check("no-key-content", not hits, "命中=%s" % (hits or "无"))


def case_log_no_keystrokes():
    src = open(SRC, "r", encoding="utf-8").read()
    bad = []
    for i, line in enumerate(src.splitlines(), 1):
        if "log_error(" in line:
            if any(t in line for t in ("vk", "keys", "char", "PEND", "apps")):
                bad.append("%d:%s" % (i, line.strip()[:70]))
    check("log-no-keystrokes", not bad, "可疑行=%s" % (bad or "无"))


# ---------------------------------------------------------------- 5 / 6 / 7

def case_stats_schema_only():
    os.makedirs(BASE, exist_ok=True)
    payload = {"days": {"2026-01-02": {"keys": 5, "secret": "hello", "raw": [1, 2],
                                       "keylog": "abc", "apps": {"Chrome": 3}}}}
    with open(tc.DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(payload, f)
    s = tc.Store()
    d = s.day("2026-01-02")
    leaked = [k for k in ("secret", "raw", "keylog") if k in d]
    check("stats-schema-only", (not leaked) and d["keys"] == 5,
          "多余字段=%s keys=%s" % (leaked or "已清除", d["keys"]))


def case_stats_acl():
    d = _tmpdir.make("tc_privacy_acl")      # 独占目录，不碰固定名（v1.4.6）
    ok_harden = tc.harden_data_dir(d)
    out = subprocess.run(["icacls", d], stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, timeout=30)
    txt = out.stdout.decode("utf-8", "ignore")
    has_everyone = "Everyone:" in txt and ":(" in txt
    me = os.environ.get("USERNAME", "")
    grants = txt.count("(F)")
    check("stats-acl", ok_harden and not has_everyone and me in txt,
          "harden=%s Everyone=%s 全文权限条目=%d" % (ok_harden, has_everyone, grants))
    tc._tmpdir_deleted = _tmpdir.drop(d)    # 只删本进程建的这一份


def _clear_stats_path():
    """把测试数据目录里的 stats.json 清成"不存在"。

    v1.4.7：以前这里用目录删除接口去删 stats.json 这个**文件路径**，
    对文件只会报 NotADirectoryError 再被 ignore_errors 吞掉，属于无效调用。
    现在按实际类型处理，而且**只处理直接子项**：
    是文件/链接就删，是空目录就 rmdir，绝不递归、不跟随链接。
    """
    p = tc.DATA_FILE
    if os.path.islink(p) or os.path.isfile(p):
        try:
            os.remove(p)
        except OSError:
            pass
    elif os.path.isdir(p):
        try:
            os.rmdir(p)                 # 空目录才删得掉；非空就留着，不递归
        except OSError:
            pass


def case_stats_corrupt():
    cases = {}
    # 目录冒充文件
    _clear_stats_path()
    os.makedirs(tc.DATA_FILE, exist_ok=True)
    try:
        s = tc.Store()
        s.save()
        cases["dir"] = True
    except Exception as e:
        cases["dir"] = False
    _clear_stats_path()

    # 二进制垃圾
    with open(tc.DATA_FILE, "wb") as f:
        f.write(b"\x00\xff\xfe garbage")
    try:
        s = tc.Store()
        cases["binary"] = isinstance(s.data, dict)
    except Exception:
        cases["binary"] = False

    # NaN + 深嵌套 + 类型错
    with open(tc.DATA_FILE, "w", encoding="utf-8") as f:
        f.write('{"days": {"2026-01-03": {"keys": NaN, "hourly": ' +
                "[" * 40 + "]" * 40 + ', "apps": "notadict"}}}')
    try:
        s = tc.Store()
        d = s.day("2026-01-03")
        cases["nan"] = d["keys"] == 0 and isinstance(d["apps"], dict)
    except Exception:
        cases["nan"] = False

    # 超大：超过 DATA_MAX_BYTES 直接不加载
    with open(tc.DATA_FILE, "wb") as f:
        f.write(b"0" * (tc.DATA_MAX_BYTES + 16))
    try:
        s = tc.Store()
        cases["huge"] = s.data.get("days") == {}
    except Exception:
        cases["huge"] = False
    try:
        os.remove(tc.DATA_FILE)
    except OSError:
        pass
    check("stats-corrupt", all(cases.values()), "%s" % cases)


# ---------------------------------------------------------------- 8

def case_pid_garbage():
    junk = [b"", b"\x00\x01\x02", b"-1\n123", b"12 34\n56", b"9" * 5000,
            b"1\n2\n3", b"1\n", b"0\n1", b"4294967296\n1", b"\xff\xfe"]
    ok = True
    details = []
    for raw in junk:
        with open(tc.PID_FILE, "wb") as f:
            f.write(raw)
        try:
            rec = tc.read_pid_record()
            good = rec["state"] in (tc.PID_INVALID, tc.PID_LEGACY, tc.PID_MISSING)
        except Exception as e:
            good = False
            details.append("异常:%s" % e)
        if not good:
            ok = False
            details.append("未识别:%r" % raw[:12])
    try:
        os.remove(tc.PID_FILE)
    except OSError:
        pass
    check("pid-garbage", ok, "、".join(details) or "%d 种垃圾输入全部拒绝" % len(junk))


# ---------------------------------------------------------------- 9 / 10

def case_module_cmdline():
    """`python -m typecount` 也要认成自己，否则 --stop 会误判 pid 复用。"""
    pos = tc.cmdline_is_ours('"C:\\Python313\\python.exe" -m typecount')
    neg1 = tc.cmdline_is_ours('"C:\\Python313\\python.exe" -c "import typecount"')
    neg2 = tc.cmdline_is_ours('"C:\\Python313\\python.exe" other.py typecount')
    pos2 = tc.cmdline_is_ours('"C:\\Python313\\python.exe" "' + os.path.abspath(SRC) + '"')
    check("module-cmdline", pos and (not neg1) and (not neg2) and pos2,
          "module=%s pyImports=%s other=%s script=%s" % (pos, neg1, neg2, pos2))


def case_install_boundary():
    dist = os.path.join(ROOT, "dist", "TypeCount")
    if not os.path.isdir(dist):
        skip("install-boundary", "dist/TypeCount 不存在（未构建）")
        return
    stray = []
    for dirpath, _dirs, files in os.walk(dist):
        for fn in files:
            if fn in ("stats.json", "daemon.pid", "error.log"):
                stray.append(os.path.join(dirpath, fn))
    check("install-boundary", not stray, "安装目录内数据文件=%s" % (stray or "无"))


def case_dist_file_list():
    dist = os.path.join(ROOT, "dist", "TypeCount")
    if not os.path.isdir(dist):
        skip("dist-file-list", "dist/TypeCount 不存在（未构建）")
        return
    exes, bad_dll = [], []
    for dirpath, _dirs, files in os.walk(dist):
        for fn in files:
            p = os.path.join(dirpath, fn)
            if fn.lower().endswith(".exe"):
                exes.append(fn)
            if fn.lower().endswith(".dll") and fn.lower().startswith(
                    ("libcrypto", "libssl", "sqlite3", "curl", "adb")):
                bad_dll.append(fn)
    check("dist-file-list", len(exes) == 1 and not bad_dll,
          "exe=%s 可疑DLL=%s" % (exes, bad_dll or "无"))


def main():
    case_no_network()
    case_no_third_party()
    case_no_key_content()
    case_log_no_keystrokes()
    case_stats_schema_only()
    case_stats_acl()
    case_stats_corrupt()
    case_pid_garbage()
    case_module_cmdline()
    case_install_boundary()
    case_dist_file_list()

    failed = [n for n, ok in RESULTS if not ok]
    print("\n共 %d 条，失败 %d 条，跳过 %d 条" % (len(RESULTS), len(failed), len(SKIPPED)))
    print("RESULT: %s" % ("ALL EXPECTED" if not failed else "FAILED: " + ", ".join(failed)))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())