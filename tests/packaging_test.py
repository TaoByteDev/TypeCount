# -*- coding: utf-8 -*-
"""打包工具链测试（v1.4.1 打包轮后的补课）。

复跑方式（仓库根目录）：
    python tests/packaging_test.py

覆盖上一轮独立审查指出的两个缺陷：
  - build.ps1 声明了 -SkipTests 却从没实现 → 现在默认必须跑测试，
    只有显式 -SkipTests 才跳过，并在日志里留 TESTS=SKIPPED 标记；
  - verify.ps1 的 Run() 声明了 timeoutSec 却用 -Wait → 现在走
    Invoke-Child，超时会杀整棵进程树，超时与失败分开记录。

这里既做静态检查（源码里那几条路径确实存在），也做真实运行
（真起子进程、真超时、真杀进程树）。静态检查挡不住「写了但没接上」，
所以运行部分不能省。
"""
import os
import re
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PKG = os.path.join(ROOT, "packaging")
BUILD = os.path.join(PKG, "build.ps1")
VERIFY = os.path.join(PKG, "verify.ps1")
EXEC = os.path.join(PKG, "lib", "Exec.ps1")

RESULTS = []

# ---------------------------------------------------------------- 关卡权威清单
# build.ps1 里 $suites 的权威副本（2026-12-27 审查：22 套 → 25 套）。
# 加/删套件时三处必须同步：这里、packaging/build.ps1 的 $suites、docs/RELEASE_CHECKLIST.md。
# 顺序跟 build.ps1 保持一致，方便人眼对。
EXPECTED_SUITES = {
    "security_r1_test": "tests/security_r1_test.py",
    "security_r2_test": "tests/security_r2_test.py",
    "concurrency_test": "tests/concurrency_test.py",
    "ui_test": "tests/ui_test.py",
    "tray_test": "tests/tray_test.py",
    "state_test": "tests/state_test.py",
    "resource_test": "tests/resource_test.py",
    "message_loop_test": "tests/message_loop_test.py",
    "icon_test": "tests/icon_test.py",
    "preview_test": "tests/preview_test.py",
    "safety_test": "tests/safety_test.py",
    "security_fix_test": "tests/security_fix_test.py",
    "packaging_test": "tests/packaging_test.py",
    "installer_probe_test": "tests/installer_probe_test.py",
    "privacy_test": "tests/privacy_test.py",
    "robustness_test": "tests/robustness_test.py",
    "i18n_test": "tests/i18n_test.py",
    "key_repeat_test": "tests/key_repeat_test.py",
    "hook_slow_test": "tests/hook_slow_test.py",
    "soak_metrics_test": "tests/soak_metrics_test.py",
    "soak_atomic_test": "tests/soak_atomic_test.py",
    "soak_finalize_test": "tests/soak_finalize_test.py",
    "soak_retention_test": "tests/soak_retention_test.py",
    "soak_exitcode_test": "tests/soak_r2/test_exitcode_runtime.py",
    "soak_test": "tests/soak_test.py",
}

# 顶层 tests/*_test.py 里故意不进打包门槛的，必须写清理由。
# 目前一个都没有：进了 tests/ 的 *_test.py 就默认必须进门槛。
GATE_EXEMPT = {}


def parse_would_run(out):
    """从 -DryRun 输出里扒出（声明套数, 实际列出的套件名）。"""
    declared = None
    names = []
    for line in out.splitlines():
        m = re.search(r"TESTS=WOULD_RUN suites=(\d+)", line)
        if m:
            declared = int(m.group(1))
        m2 = re.search(r"would run (\S+)\s*$", line)
        if m2:
            names.append(m2.group(1))
    return declared, names


def suite_problems(declared, names, expected):
    """dry-run 输出跟权威清单对不上就返回问题列表；空列表=通过。"""
    problems = []
    if declared is None:
        problems.append("没有 TESTS=WOULD_RUN suites=N 行")
    elif declared != len(names):
        problems.append("数量对不上：声明 %d 套，实际列出 %d 套" % (declared, len(names)))
    dup = sorted({n for n in names if names.count(n) > 1})
    if dup:
        problems.append("重复的套件：%s" % ", ".join(dup))
    missing = [n for n in expected if n not in names]
    if missing:
        problems.append("清单里有但没列出来：%s" % ", ".join(missing))
    extra = [n for n in names if n not in expected]
    if extra:
        problems.append("列出来了但清单里没有（清单要同步）：%s" % ", ".join(extra))
    return problems


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond)))
    print("%-30s : %s %s" % (name, "PASS" if cond else "FAIL", detail))


def read(path):
    with open(path, "rb") as f:
        raw = f.read()
    return raw


def text(path):
    return read(path).decode("utf-8-sig")


def pwsh(script, timeout=120):
    """跑一段 PowerShell，返回 CompletedProcess。"""
    return subprocess.run(
        ["pwsh", "-NoProfile", "-NonInteractive", "-Command", script],
        cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        timeout=timeout)


# ---------------------------------------------------------------- 静态

def case_build_bom():
    raw = read(BUILD)
    check("build-bom", raw.startswith(b"\xef\xbb\xbf"),
          "前 3 字节=%s（Windows PowerShell 5.1 需要 BOM 才不会按 ANSI 解码中文）"
          % raw[:3].hex())


def case_build_tests_gate():
    src = text(BUILD)
    has_skip_if = "if ($SkipTests)" in src
    has_run_log = "TESTS=RUN" in src
    has_skip_log = "TESTS=SKIPPED" in src
    has_throw = "throw (\"测试未通过" in src or "throw ('测试未通过" in src
    uses_exec = "Invoke-Child" in src and "lib\\Exec.ps1" in src
    check("build-skip-tests-wired", has_skip_if and has_skip_log,
          "if=%s hasSkipLog=%s" % (has_skip_if, has_skip_log))
    check("build-tests-default-run", has_run_log and uses_exec and has_throw,
          "runLog=%s exec=%s throwOnFail=%s" % (has_run_log, uses_exec, has_throw))


def case_verify_timeout():
    import re
    src = text(VERIFY)
    uses_exec = "lib\\Exec.ps1" in src and "Invoke-Child" in src
    # 只看 Run() 自己的函数体：别处（起进程做验证）用 -PassThru -Wait 是合理的，
    # 真正的缺陷是 Run() 用 -Wait 把 timeoutSec 变成摆设。
    m = re.search(r"function Run\(.*?\n\}", src, re.S)
    body = m.group(0) if m else ""
    blind_wait = ("-Wait" in body) or ("Invoke-Child" not in body)
    has_timeout_case = "T12a 超时能杀掉子进程" in src
    check("verify-run-no-blind-wait", uses_exec and (not blind_wait),
          "usesExec=%s Run体用Invoke-Child=%s" % (uses_exec, "Invoke-Child" in body))
    check("verify-timeout-case", has_timeout_case, "T12a 存在=%s" % has_timeout_case)


def case_exec_api():
    src = text(EXEC)
    fields = all(k in src for k in ("ExitCode", "TimedOut", "Reaped", "ElapsedSeconds"))
    kills_tree = "/T" in src and "taskkill" in src
    check("exec-return-fields", fields, "四字段齐=%s" % fields)
    check("exec-kills-tree", kills_tree, "taskkill /T=%s" % kills_tree)


# ---------------------------------------------------------------- 运行

def case_runtime_timeout():
    script = (
        ". '%s';"
        "$r = Invoke-Child -FilePath pwsh -Arguments @('-NoProfile','-Command','Start-Sleep -Seconds 60') -TimeoutSec 2;"
        "Write-Output ('T=' + $r.TimedOut + ' EC=' + $r.ExitCode + ' R=' + $r.Reaped + ' S=' + $r.ElapsedSeconds)"
    ) % EXEC.replace("'", "''")
    t0 = time.time()
    p = pwsh(script, timeout=90)
    elapsed = time.time() - t0
    out = p.stdout.decode("utf-8", "ignore")
    ok = ("T=True" in out) and ("EC=" in out) and ("EC= " in out or "EC=None" in out) \
        and ("R=True" in out) and elapsed < 40
    check("run-timeout-kills", ok, "耗时%.1fs 输出=%s" % (elapsed, out.strip().replace("\r", "")))


def case_runtime_exitcode():
    script = (
        ". '%s';"
        "$r = Invoke-Child -FilePath pwsh -Arguments @('-NoProfile','-Command','exit 7') -TimeoutSec 30;"
        "Write-Output ('T=' + $r.TimedOut + ' EC=' + $r.ExitCode)"
    ) % EXEC.replace("'", "''")
    p = pwsh(script, timeout=90)
    out = p.stdout.decode("utf-8", "ignore")
    ok = ("T=False" in out) and ("EC=7" in out)
    check("run-real-exitcode", ok, out.strip().replace("\r", ""))


def case_runtime_tree_kill():
    """父进程起一个孙进程，孙进程 8 秒后写标记文件。

    超时 2 秒杀父进程树；等 12 秒后标记文件必须不存在，
    否则说明只杀了父、孙进程还在跑（就是「子进程遗留」）。
    """
    tmp = tempfile.mkdtemp(prefix="tc_pkg_")
    marker = os.path.join(tmp, "grandchild_alive.txt")
    script = (
        ". '{exec}';"
        "$child = \"Start-Sleep -Seconds 8; Set-Content -LiteralPath '{mk}' -Value 'alive'\";"
        "$outer = \"Start-Process pwsh -ArgumentList '-NoProfile','-Command',$child -WindowStyle Hidden; Start-Sleep -Seconds 60\";"
        "$r = Invoke-Child -FilePath pwsh -Arguments @('-NoProfile','-Command',$outer) -TimeoutSec 2;"
        "Write-Output ('T=' + $r.TimedOut + ' R=' + $r.Reaped)"
    ).format(exec=EXEC.replace("'", "''"), mk=marker.replace("'", "''"))
    p = pwsh(script, timeout=90)
    out = p.stdout.decode("utf-8", "ignore")
    time.sleep(12)
    alive = os.path.exists(marker)
    check("run-tree-kill", (not alive) and ("T=True" in out),
          "标记文件存在=%s 输出=%s" % (alive, out.strip().replace("\r", "")))
    try:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)
    except Exception:
        pass


def case_build_dryrun():
    p = subprocess.run(["pwsh", "-NoProfile", "-ExecutionPolicy", "Bypass",
                        "-File", BUILD, "-DryRun"],
                       cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       timeout=120)
    out = p.stdout.decode("utf-8", "ignore")
    declared, names = parse_would_run(out)
    problems = suite_problems(declared, names, EXPECTED_SUITES)
    check("build-dryrun-plans-tests",
          (p.returncode == 0) and ("TESTS=WOULD_RUN" in out) and not problems,
          "rc=%d suites=%s 列出=%d 问题=%s"
          % (p.returncode, declared, len(names), problems or "无"))


def case_build_gate_covers_every_test_file():
    """tests/*_test.py 里每一个都必须进 build.ps1 门槛，否则红。

    这条是给「后来加了新测试但忘了注册」兜底的：加文件不注册，这里必红。
    """
    on_disk = sorted(f[:-3] for f in os.listdir(os.path.join(ROOT, "tests"))
                     if f.endswith("_test.py"))
    unregistered = [n for n in on_disk
                    if n not in EXPECTED_SUITES and n not in GATE_EXEMPT]
    missing_file = [n for n, rel in EXPECTED_SUITES.items()
                    if not os.path.exists(os.path.join(ROOT, rel.replace("/", os.sep)))]
    check("build-gate-covers-every-test-file", not unregistered,
          "没注册=%s" % (unregistered or "无"))
    check("build-gate-suites-exist", not missing_file,
          "清单里路径不存在=%s" % (missing_file or "无"))


def case_build_dryrun_gate_is_sensitive():
    """证明核对逻辑不是摆设：喂假输出，漏一套 / 多一套 / 重复都要被抓住。"""
    base = ["TESTS=WOULD_RUN suites=%d" % len(EXPECTED_SUITES)]
    base += ["[22:00:00]   would run " + n for n in EXPECTED_SUITES]

    dropped = [x for x in base if "would run i18n_test" not in x]
    dropped[0] = "TESTS=WOULD_RUN suites=%d" % (len(EXPECTED_SUITES) - 1)
    probs_drop = suite_problems(*parse_would_run("\n".join(dropped)),
                                EXPECTED_SUITES)

    dup = base + ["[22:00:00]   would run i18n_test"]
    dup[0] = "TESTS=WOULD_RUN suites=%d" % (len(EXPECTED_SUITES) + 1)
    probs_dup = suite_problems(*parse_would_run("\n".join(dup)), EXPECTED_SUITES)

    count_off = list(base)
    count_off[0] = "TESTS=WOULD_RUN suites=%d" % (len(EXPECTED_SUITES) + 3)
    probs_count = suite_problems(*parse_would_run("\n".join(count_off)),
                                EXPECTED_SUITES)

    check("build-dryrun-detects-dropped-suite",
          any("i18n_test" in x for x in probs_drop), "问题=%s" % (probs_drop or "无"))
    check("build-dryrun-detects-duplicate-suite",
          any("重复" in x for x in probs_dup), "问题=%s" % (probs_dup or "无"))
    check("build-dryrun-detects-count-mismatch",
          any("数量" in x for x in probs_count), "问题=%s" % (probs_count or "无"))


def case_build_dryrun_skip():
    p = subprocess.run(["pwsh", "-NoProfile", "-ExecutionPolicy", "Bypass",
                        "-File", BUILD, "-DryRun", "-SkipTests"],
                       cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       timeout=120)
    out = p.stdout.decode("utf-8", "ignore")
    ok = ("TESTS=SKIPPED" in out) and ("-SkipTests" in out) and p.returncode == 0
    check("build-skip-marker", ok,
          "rc=%d 含SKIPPED=%s" % (p.returncode, "TESTS=SKIPPED" in out))


def case_verify_args_not_pre_quoted():
    """verify.ps1 里 /DIR /LOG 必须传裸字符串，交给 Quote-Arg 加引号。

    早期版本手写了 "`"/DIR=$p`""，Quote-Arg 又把引号转义一遍，
    结果 Inno 收到 /DIR=\"...\" 直接当无效参数忽略，静默装进默认目录。
    """
    src = open(os.path.join(ROOT, "packaging", "verify.ps1"),
               encoding="utf-8-sig").read()
    bad = '`"/DIR=' in src or '`"/LOG=' in src
    good = '"/DIR=$appDir"' in src
    check("verify-args-not-pre-quoted", (not bad) and good,
          "手动引号=%s 裸传=%s" % (bad, good))


def case_quote_arg_keeps_dir_form():
    """/DIR=C:\\有 空格\\x 必须变成 /DIR="C:\\有 空格\\x"，不是 "/DIR=C:\\有 空格\\x"。"""
    ps = (". '" + os.path.join(ROOT, "packaging", "lib", "Exec.ps1") +
          "'; Quote-Arg '/DIR=C:\\a b\\c d'")
    p = subprocess.run(["pwsh", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
                       cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
    got = p.stdout.decode("utf-8", "ignore").strip()
    want = '"/DIR=C:\\a b\\c d"'   # 整段加引号，Inno 实测接受这种形式
    check("quote-arg-dir-form", got == want, "得到 %s" % got)

def case_soak_dir_isolated():
    """构建关卡里的 soak_test 必须走独立目录，不能跟真实长跑抢 %TEMP%\tc_soak。"""
    b = open(os.path.join(ROOT, "packaging", "build.ps1"), encoding="utf-8-sig").read()
    t = open(os.path.join(ROOT, "tests", "soak_test.py"), encoding="utf-8").read()
    build_ok = "TYPECOUNT_SOAK_DIR" in b and "tc_soak_build_" in b
    test_ok = 'os.environ.get("TYPECOUNT_SOAK_DIR")' in t
    check("soak-dir-isolated", build_ok and test_ok,
          "build设置=%s soak_test支持=%s" % (build_ok, test_ok))


def case_verify_real_data_untouched():
    """v1.4.7：verify.ps1 的 T10 绝不能碰真实数据目录。

    上一版会 Rename-Item / Remove-Item / Copy-Item %LOCALAPPDATA%\\TypeCount，
    中途异常退出就把用户数据挪走或删掉。这里做结构化静态检查：
    真实数据目录只允许出现在「读」的位置（Test-Path / Get-FileHash / Get-ChildItem 快照）。
    """
    v = text(VERIFY)
    lines = v.splitlines()
    banned = ("Rename-Item", "Remove-Item", "Copy-Item", "Move-Item",
              "Set-Content", "New-Item", "DelTree")
    hits = []
    for i, ln in enumerate(lines, 1):
        if any(k in ln for k in banned) and "realData" in ln:
            # 只读的 Get-ChildItem / Test-Path 不算
            hits.append("%d:%s" % (i, ln.strip()))
    check("verify-no-write-to-real-data", not hits, "可疑行=%s" % (hits or "无"))

    # 真实数据目录必须出现在「快照」和「原样比对」里
    has_snapshot = "function Get-DataSnapshot" in v
    has_compare = "T10b 真实用户数据未被触碰" in v
    check("verify-real-data-snapshot", has_snapshot and has_compare,
          "snapshot=%s compare=%s" % (has_snapshot, has_compare))

    # 删数据分支必须走独占临时目录 + /DATADIR 钩子，且钩子缺失时不许退化成删默认目录
    check("verify-t10-uses-temp-probe",
          ("GetTempPath()" in v) and ("tc_verify_" in v) and ("/DATADIR=$probeData" in v),
          "tempPath=%s probe=%s datadir=%s"
          % ("GetTempPath()" in v, "tc_verify_" in v, "/DATADIR=$probeData" in v))
    check("verify-t10-refuses-without-hook",
          ("hasDataDirHook" in v) and ("SKIP-NOT-RUN" in v),
          "hook检查=%s 跳过标记=%s" % ("hasDataDirHook" in v, "SKIP-NOT-RUN" in v))

    # 清理运行目录要有双重限制：必须在 %TEMP% 内、名字必须是本次 PID 的 tc_verify_<pid>_*
    check("verify-temp-cleanup-guarded",
          ("tc_verify_\"" in v or "tc_verify_\" + $PID" in v)
          and ("拒绝清理运行目录" in v)
          and ("okLeaf = $leaf.StartsWith(\"tc_verify_\" + $PID + \"_\")" in v),
          "PID名字校验=%s 拒绝分支=%s"
          % ("okLeaf = $leaf.StartsWith" in v, "拒绝清理运行目录" in v))

    # R3：不得再整目录删固定 build_test；每次运行必须建唯一工作目录
    check("verify-no-whole-build_test-delete",
          ('Remove-Item $work -Recurse' not in v)
          and ('Join-Path $root "build_test"' not in v),
          "旧整删=%s 旧固定目录=%s"
          % ('Remove-Item $work -Recurse' in v, 'Join-Path $root "build_test"' in v))
    check("verify-workdir-unique",
          ('tc_verify_" + $PID + "_" + (Get-Date -Format' in v)
          and ("$script:runDir = Join-Path" in v)
          and ("本次运行目录：" in v),
          "唯一目录=%s 记录在案=%s"
          % ("tc_verify_\" + $PID" in v, "本次运行目录：" in v))

    # outsideProbe 必须有独立的、带范围校验的清理逻辑（不能只靠顺带删工作目录）
    check("verify-outside-probe-cleanup",
          ("function Remove-OutsideDir" in v) and ("tc_outside_" in v)
          and ("拒绝清理越界探针目录" in v),
          "函数=%s 前缀=%s 拒绝分支=%s"
          % ("function Remove-OutsideDir" in v, "tc_outside_" in v,
             "拒绝清理越界探针目录" in v))

    # 异常退出要走到清理（trap），且顺序是先 outside 再运行目录
    check("verify-trap-cleanup",
          ("trap {" in v) and ("异常终止：" in v) and ("Remove-OutsideDir" in v),
          "trap=%s 文案=%s" % ("trap {" in v, "异常终止：" in v))

    # 目录联接用例必须在（换掉 TEMP 里的 tc_ 目录后再要求安装器拒绝）
    check("verify-junction-case",
          ("T10e 目录联接不被跟随" in v) and ("New-Item -ItemType Junction" in v),
          "用例=%s 建联接=%s"
          % ("T10e 目录联接不被跟随" in v, "New-Item -ItemType Junction" in v))


def case_verify_probe_runtime():
    """运行检查（真文件系统，模拟 verify 的探针命名/清理约定）。

    真正跑安装器删数据要构建安装包，本轮禁止；这里验证的是「临时探针目录」
    这套约定本身在真实文件系统上不会波及用户数据目录。
    """
    import shutil
    real = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "TypeCount")
    before = sorted(os.listdir(real)) if os.path.isdir(real) else None

    probe = tempfile.mkdtemp(prefix="tc_verify_test_")
    try:
        with open(os.path.join(probe, "stats.json"), "w", encoding="utf-8") as f:
            f.write('{"probe":1}')
        in_temp = os.path.realpath(probe).lower().startswith(
            os.path.realpath(tempfile.gettempdir()).lower())
        leaf_ok = os.path.basename(probe).startswith("tc_verify_")
        check("probe-dir-convention", in_temp and leaf_ok,
              "path=%s inTemp=%s leaf=%s" % (probe, in_temp, leaf_ok))
    finally:
        shutil.rmtree(probe, ignore_errors=True)
    check("probe-dir-cleaned", not os.path.exists(probe), probe)

    after = sorted(os.listdir(real)) if os.path.isdir(real) else None
    check("probe-run-user-data-unchanged", before == after,
          "before=%s after=%s" % (before, after))


def case_build_toolchain_detect():
    """v1.4.7：build.ps1 不得写死个人机器上的 Python / ISCC 绝对路径。"""
    b = text(BUILD)
    head = "\n".join(b.splitlines()[:30])
    check("build-no-hardcoded-python",
          ("$Python = \"C:\\Users\\" not in b) and ("$Python = \"\"" in head),
          "写死绝对路径=%s 默认空=%s"
          % ("$Python = \"C:\\Users\\" in b, "$Python = \"\"" in head))
    check("build-python-autodetect",
          ("function Find-Python" in b) and ("function Test-PythonExe" in b)
          and ("py.exe" in b) and ("Programs\\Python\\Python3*" in b),
          "Find-Python=%s py启动器=%s 常见路径=%s"
          % ("function Find-Python" in b, "py.exe" in b, "Programs\\Python\\Python3*" in b))
    check("build-tool-missing-hint",
          ("找不到可用的 Python 3" in b) and ("https://www.python.org/downloads/windows/" in b)
          and ("找不到 Inno Setup 6 的编译器" in b),
          "python提示=%s 下载地址=%s iscc提示=%s"
          % ("找不到可用的 Python 3" in b,
             "https://www.python.org/downloads/windows/" in b,
             "找不到 Inno Setup 6 的编译器" in b))
    check("build-tool-override",
          ("-Python 指定的解释器用不了" in b) and ("function Find-Iscc" in b),
          "坏参数报错=%s iscc探测=%s"
          % ("-Python 指定的解释器用不了" in b, "function Find-Iscc" in b))
    # 真的跑一次 -DryRun，确认自动探测能挑出解释器
    r = subprocess.run(
        ["pwsh", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
         "-File", BUILD, "-DryRun"],
        cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=180)
    out = r.stdout.decode("utf-8", "replace")
    check("build-dryrun-detects-python",
          r.returncode == 0 and ("python = " in out) and ("(v3." in out),
          "rc=%s 尾部=%s" % (r.returncode, out.strip().splitlines()[-1:] or ""))


def case_installer_hardened():
    """v1.4.7：installer.iss 的 AppMutex 等价检测 / MinVersion / 运行中处理 / 测试钩子。"""
    iss = text(os.path.join(PKG, "installer.iss"))
    iss_lines = iss.splitlines()
    # 说明性注释里会出现 "AppMutex" 这个词，真正要断的是没把它当指令用
    directive = [ln for ln in iss_lines
                 if ln.strip().startswith("AppMutex=")]
    check("iss-no-static-appmutex", not directive,
          "静态 AppMutex 指令=%s（程序互斥量名随数据目录变化，静态名对不上）" % directive)
    check("iss-mutex-equivalent",
          ("function AppMutexName" in iss) and ("CheckForMutexes" in iss)
          and ("2166136261" in iss) and ("16777619" in iss),
          "算名字=%s CheckForMutexes=%s FNV常量=%s"
          % ("function AppMutexName" in iss, "CheckForMutexes" in iss,
             ("2166136261" in iss and "16777619" in iss)))
    check("iss-minversion", "MinVersion=10.0" in iss, "MinVersion=10.0 -> %s" % ("MinVersion=10.0" in iss))
    check("iss-running-instance-handling",
          ("function InitializeSetup" in iss) and ("--stop" in iss)
          and ("WizardSilent" in iss) and ("WaitTypeCountExit" in iss),
          "InitializeSetup=%s --stop=%s 静默分支=%s"
          % ("function InitializeSetup" in iss, "--stop" in iss, "WizardSilent" in iss))
    check("iss-datadir-test-hook-guarded",
          ("{param:DATADIR|}" in iss) and ("UninstallSilent" in iss)
          and ("{%TEMP}" in iss) and ("拒绝删除数据" in iss),
          "钩子=%s 仅静默=%s 限TEMP=%s 拒绝分支=%s"
          % ("{param:DATADIR|}" in iss, "UninstallSilent" in iss,
             "{%TEMP}" in iss, "拒绝删除数据" in iss))
    # R3.1：路径规范化换成 CanonicalizePath（逐段对齐真实长名，UNC/设备路径/.. 一律拒绝）
    check("iss-datadir-normalized",
          ("function CanonicalizePath" in iss) and ("function IsDriveAbs" in iss)
          and ("if S[I] = '/' then" in iss)
          and ("if Comp = '..' then" in iss)
          and ("Copy(S, 1, 2) = '\\\\'" in iss),
          "规范化函数=%s 斜杠归一=%s 拒绝..=%s 拒绝UNC=%s"
          % ("function CanonicalizePath" in iss, "if S[I] = '/' then" in iss,
             "if Comp = '..' then" in iss, "Copy(S, 1, 2) = '\\\\'" in iss))
    check("iss-datadir-tc-prefix",
          ("Copy(Lowercase(Leaf), 1, 3) <> 'tc_'" in iss),
          "只接受 tc_ 前缀=%s" % ("Copy(Lowercase(Leaf), 1, 3) <> 'tc_'" in iss))
    # 祖先链从卷根开始查（含 %TEMP% 自身及其上级），不是只看 %TEMP% 以下
    check("iss-datadir-no-reparse",
          ("function IsReparsePoint" in iss) and ("$400" in iss)
          and ("function ChainHasReparse" in iss)
          and ("Copy(Canon, 1, 3)" in iss)
          and ("function ScanTree" in iss)
          and ("删除前复查未通过" in iss),
          "重解析点检测=%s 卷根起查=%s 内部扫描=%s 删除前复查=%s"
          % ("function IsReparsePoint" in iss, "Copy(Canon, 1, 3)" in iss,
             "function ScanTree" in iss, "删除前复查未通过" in iss))
    # R3.2：深度用到底还遇到子目录必须判不安全（不能「没扫到=没风险」）
    check("iss-scantree-depth-refuses",
          ("if Depth <= 1 then" in iss)
          and ("Bad := True;" in iss)
          and ("and (Depth > 1)" not in iss),
          "到底拒绝=%s 旧跳过写法已移除=%s"
          % ("if Depth <= 1 then" in iss, "and (Depth > 1)" not in iss))
    # 条目预算保留
    check("iss-scantree-budget-kept",
          ("ScanBudget := ScanBudget - 1;" in iss)
          and ("if ScanBudget < 0 then" in iss)
          and ("ScanBudget := 4000;" in iss),
          "预算递减=%s 超预算拒绝=%s"
          % ("ScanBudget := ScanBudget - 1;" in iss, "if ScanBudget < 0 then" in iss))

    # 正常卸载不套 %TEMP% 边界，走数据目录自己那条路径链
    check("iss-uninstall-uses-own-root",
          ("if Trim(ExpandConstant('{param:DATADIR|}')) = '' then" in iss)
          and ("ChainHasReparse(DataDir)" in iss),
          "区分正常卸载=%s 用自己的链=%s"
          % ("if Trim(ExpandConstant('{param:DATADIR|}')) = '' then" in iss,
             "ChainHasReparse(DataDir)" in iss))
    # 正常卸载（不给 /DATADIR）必须仍然只删 ExpectedDataDir
    check("iss-uninstall-default-keeps",
          ("Result := ExpectedDataDir();" in iss)
          and ("mbConfirmation, MB_YESNO or MB_DEFBUTTON2" in iss),
          "默认路径=%s 默认保留询问=%s"
          % ("Result := ExpectedDataDir();" in iss,
             "mbConfirmation, MB_YESNO or MB_DEFBUTTON2" in iss))
    raw = read(os.path.join(PKG, "installer.iss"))
    check("iss-bom", raw.startswith(b"\xef\xbb\xbf"), "前 3 字节=%s" % raw[:3].hex())


def case_license_and_notices():
    """v1.4.8：MIT 正文 + 第三方声明，且不擅改第三方版权文本。"""
    lic_path = os.path.join(ROOT, "LICENSE")
    if not os.path.isfile(lic_path):
        check("license-exists", False, "缺 LICENSE")
        return
    lic = open(lic_path, encoding="utf-8").read()
    checks = [
        ("MIT License" in lic),
        ("Permission is hereby granted, free of charge" in lic),
        ('THE SOFTWARE IS PROVIDED "AS IS"' in lic),
        ("Copyright (c) 2026 TaoByteDev" in lic),
        ("GNU GENERAL PUBLIC LICENSE" not in lic),
        (500 < len(lic) < 3000),
    ]
    check("license-is-mit", all(checks), "长度=%d 各项=%s" % (len(lic), checks))

    notices = os.path.join(ROOT, "THIRD_PARTY_NOTICES.md")
    if not os.path.isfile(notices):
        check("third-party-notices", False, "缺 THIRD_PARTY_NOTICES.md")
        return
    nt = open(notices, encoding="utf-8").read()
    need = ["Python", "Tcl/Tk", "PyInstaller", "Inno Setup", "Pillow"]
    missing = [k for k in need if k not in nt]
    check("third-party-notices", not missing, "缺=%s" % (missing or "无"))
    # 明确写清「不改第三方版权声明」，避免有人顺手改许可文本
    check("notices-no-license-rewrite",
          "不修改" in nt and ("版权声明" in nt),
          "含不改声明=%s" % ("不修改" in nt and "版权声明" in nt))
    readme = open(os.path.join(ROOT, "README.md"), encoding="utf-8").read()
    check("readme-mentions-license",
          ("LICENSE" in readme) and ("MIT" in readme),
          "README 指向许可证=%s" % (("LICENSE" in readme) and ("MIT" in readme)))


def case_release_docs():
    """v1.4.7 发行准备：普通用户文档齐全 + 发行脚本不写死版本号。"""
    want = ["README.md", os.path.join("docs", "INSTALL.md"),
            os.path.join("docs", "UNINSTALL.md"), os.path.join("docs", "UPGRADE.md"),
            os.path.join("docs", "RELEASE_CHECKLIST.md"),
            os.path.join("docs", "RELEASE_NOTES_DRAFT.md")]
    missing = [p for p in want
               if not (os.path.isfile(os.path.join(ROOT, p))
                       and os.path.getsize(os.path.join(ROOT, p)) > 800)]
    check("release-docs-exist", not missing, "缺/太短=%s" % missing)

    readme = open(os.path.join(ROOT, "README.md"), encoding="utf-8").read()
    head = "\n".join(readme.splitlines()[:60])
    check("readme-user-first",
          ("TypeCount_Setup.exe" in head) and ("pip install" not in head)
          and ("git clone" not in head),
          "前 60 行含安装包名=%s 无 git/pip 前置=%s"
          % ("TypeCount_Setup.exe" in head,
             ("pip install" not in head) and ("git clone" not in head)))

    chk = open(os.path.join(ROOT, "docs", "RELEASE_CHECKLIST.md"),
               encoding="utf-8").read()
    check("checklist-separates-stages",
          ("构建成功不等于安装验证成功" in chk) and ("模拟测试不等于真机测试" in chk),
          "两条边界说明都在=%s" % (("构建成功不等于安装验证成功" in chk)
                                  and ("模拟测试不等于真机测试" in chk)))

    v = text(VERIFY)
    check("verify-report-version-not-hardcoded",
          ("安装测试-v1.4.1" not in v) and ('安装测试-v" + $ver' in v),
          "写死=%s 读版本=%s" % ("安装测试-v1.4.1" in v, '安装测试-v" + $ver' in v))

    raw = read(VERIFY)
    check("verify-bom", raw.startswith(b"\xef\xbb\xbf"), "前 3 字节=%s" % raw[:3].hex())


def main():
    case_build_bom()
    case_build_tests_gate()
    case_verify_timeout()
    case_exec_api()
    case_runtime_timeout()
    case_runtime_exitcode()
    case_runtime_tree_kill()
    case_build_dryrun()
    case_build_dryrun_skip()
    case_build_gate_covers_every_test_file()
    case_build_dryrun_gate_is_sensitive()
    case_verify_args_not_pre_quoted()
    case_quote_arg_keeps_dir_form()
    case_soak_dir_isolated()
    case_release_docs()
    case_verify_real_data_untouched()
    case_verify_probe_runtime()
    case_build_toolchain_detect()
    case_installer_hardened()
    case_license_and_notices()

    failed = [n for n, ok in RESULTS if not ok]
    print("\n共 %d 条，失败 %d 条" % (len(RESULTS), len(failed)))
    print("RESULT: %s" % ("ALL EXPECTED" if not failed else "FAILED: " + ", ".join(failed)))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())