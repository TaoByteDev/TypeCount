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
    ok = ("TESTS=WOULD_RUN" in out) and ("suites=" in out) and p.returncode == 0
    check("build-dryrun-plans-tests", ok,
          "rc=%d 含计划=%s" % (p.returncode, "TESTS=WOULD_RUN" in out))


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
    case_verify_args_not_pre_quoted()
    case_quote_arg_keeps_dir_form()
    case_soak_dir_isolated()
    case_release_docs()

    failed = [n for n, ok in RESULTS if not ok]
    print("\n共 %d 条，失败 %d 条" % (len(RESULTS), len(failed)))
    print("RESULT: %s" % ("ALL EXPECTED" if not failed else "FAILED: " + ", ".join(failed)))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())