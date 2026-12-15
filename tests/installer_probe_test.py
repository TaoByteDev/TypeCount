# -*- coding: utf-8 -*-
"""安装器（installer.iss）编译与运行验证。

为什么要有这个测试：
  前几轮 installer.iss 的改动一直停留在「静态代码检查」——Pascal 语法对不对、
  CheckForMutexes 能不能用、互斥量名算出来和 typecount.py 一不一样，全靠推断。
  这一轮把它前推两步：
    1) 用 ISCC 真编译（编译产物只落在本次独占的临时目录里，不进 dist-installer，
       不上传、不发布）；
    2) 编译一个只做「算名字 + 写文件 + 直接退出」的探针安装器，真跑一次，
       把 Fnv1a32Tag 的结果和 typecount.stable_tag 逐条比对。

边界（必须说清楚）：
  - 探针里跑的代码是从 installer.iss 原文里抽出来的同一份函数，不是复制粘贴的副本；
  - 但它验证的是「编译通过 + 算法一致 + 能在 Windows 上真跑」，不等于
    「在干净 VM 里真装真卸一遍」——那是 verify.ps1 的活，本轮不跑；
  - ISCC 不存在时记 SKIP，不当 PASS。

复跑方式（仓库根目录）：
    python tests/installer_probe_test.py
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import _tmpdir  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ISS = os.path.join(ROOT, "packaging", "installer.iss")

RESULTS = []


def check(name, cond, detail="", skip=False):
    tag = "SKIP" if skip else ("PASS" if cond else "FAIL")
    RESULTS.append((name, tag))
    print("%-34s : %s %s" % (name, tag, detail))
    return cond


def find_iscc():
    cands = []
    la = os.environ.get("LOCALAPPDATA") or ""
    if la:
        cands.append(os.path.join(la, "Programs", "Inno Setup 6", "ISCC.exe"))
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
        if base:
            cands.append(os.path.join(base, "Inno Setup 6", "ISCC.exe"))
    exe = shutil.which("ISCC.exe") or shutil.which("iscc")
    if exe:
        cands.append(exe)
    for c in cands:
        if c and os.path.isfile(c):
            return c
    return None


def read_iss():
    with open(ISS, "rb") as f:
        raw = f.read()
    return raw.decode("utf-8-sig")


def extract_function(src, name):
    """从 installer.iss 原文里抽出一个 Pascal 函数（到下一个单独的 end; 为止）。"""
    pat = re.compile(r"(?ms)^(?:function|procedure)\s+" + re.escape(name) + r"\b.*?^end;")
    m = pat.search(src)
    if not m:
        return None
    return m.group(0)


def stable_tag(s):
    h = 2166136261
    for b in s.encode("utf-8"):
        h = ((h ^ b) * 16777619) & 0xFFFFFFFF
    return "%08x" % h


def run(cmd, timeout=300):
    return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          timeout=timeout)


def case_static_extract():
    src = read_iss()
    need = ["ExpectedDataDir", "FnvStep", "Fnv1a32Tag", "AppMutexName"]
    got = {n: extract_function(src, n) for n in need}
    missing = [n for n, v in got.items() if not v]
    check("iss-functions-extractable", not missing, "缺=%s" % (missing or "无"))
    # 必须按码点自己拆 UTF-8 字节（否则中文用户名下和 Python 算法对不上）
    check("iss-utf8-not-ansi",
          ("procedure FnvStep" in src) and ("$E0 or" in src)
          and ("AnsiString(ExpectedDataDir())" not in src),
          "按码点拆字节=%s 无 ANSI 直转=%s"
          % (("procedure FnvStep" in src and "$E0 or" in src),
             "AnsiString(ExpectedDataDir())" not in src))
    return got


def case_compile_full(iscc):
    """真编译 installer.iss（[Files] 换成桩文件，产物只落临时目录）。"""
    work = _tmpdir.make("tc_iss_")
    src = read_iss()
    stub = os.path.join(work, "stub_dist")
    os.makedirs(os.path.join(stub, "_internal"), exist_ok=True)
    with open(os.path.join(stub, "TypeCount.exe"), "wb") as f:
        f.write(b"MZ stub")
    with open(os.path.join(stub, "_internal", "python313.dll"), "wb") as f:
        f.write(b"stub")
    vbs = os.path.join(work, "TypeCount_Start.vbs")
    with open(vbs, "w", encoding="utf-8") as f:
        f.write("' stub\n")
    out = os.path.join(work, "out")
    os.makedirs(out, exist_ok=True)

    rewritten = src
    rewritten = rewritten.replace('Source: "..\\dist\\TypeCount\\*"',
                                  'Source: "%s\\*"' % stub)
    rewritten = rewritten.replace('Source: "launcher\\TypeCount_Start.vbs"',
                                  'Source: "%s"' % vbs)
    rewritten = rewritten.replace('SetupIconFile=..\\assets\\typecount.ico',
                                  'SetupIconFile=%s' % os.path.join(ROOT, "assets", "typecount.ico"))
    rewritten = rewritten.replace('OutputDir=..\\dist-installer',
                                  'OutputDir=%s' % out)
    # 脚本被复制到临时目录，语言文件的相对路径会失效 → 换成仓库里的绝对路径
    rewritten = rewritten.replace(
        'MessagesFile: "languages\\ChineseSimplified.isl"',
        'MessagesFile: "%s"' % os.path.join(ROOT, "packaging", "languages",
                                            "ChineseSimplified.isl"))
    rewritten = rewritten.replace('OutputBaseFilename=TypeCount_Setup',
                                  'OutputBaseFilename=tc_compilecheck')

    probe_iss = os.path.join(work, "compilecheck.iss")
    with open(probe_iss, "w", encoding="utf-8-sig") as f:
        f.write(rewritten)

    t0 = time.time()
    r = run([iscc, "/Qp", probe_iss])
    cost = time.time() - t0
    text = r.stdout.decode("utf-8", "replace")
    built = os.path.isfile(os.path.join(out, "tc_compilecheck.exe"))
    check("iss-compiles", r.returncode == 0 and built,
          "rc=%s 产物=%s 耗时=%.1fs%s"
          % (r.returncode, built, cost,
             "" if r.returncode == 0 else " 输出尾=" + text.strip()[-400:]))
    # 编译成功不代表安装成功，这里另外确认产物没落到 dist-installer
    check("iss-compile-output-isolated",
          not os.path.isdir(os.path.join(ROOT, "dist-installer")),
          "dist-installer 未被创建")
    return rewritten


def case_mutex_probe(iscc, work):
    """编译并运行探针安装器，核对互斥量算法与 typecount.py 一致。"""
    src = read_iss()
    funcs = []
    for n in ("ExpectedDataDir", "FnvStep", "Hex8", "Fnv1a32Tag", "AppMutexName"):
        body = extract_function(src, n)
        if not body:
            check("mutex-probe-build", False, "抽不到函数 %s" % n)
            return
        funcs.append(body)

    out_txt = os.path.join(tempfile.gettempdir(), "tc_probe_out.txt")
    cases = ["abc", "打字统计", r"C:\Users\张三\AppData\Local\TypeCount"]
    expr = "'MUTEX=' + AppMutexName() + #13#10"
    for i, s in enumerate(cases, 1):
        expr += " + 'H%d=' + Fnv1a32Tag('%s') + #13#10" % (i, s)
    probe = """[Setup]
AppName=TC Probe
AppVersion=1.0
DefaultDirName={tmp}\\tcprobe
CreateUninstallRegKey=no
Uninstallable=no
OutputDir=%s
OutputBaseFilename=tc_probe
PrivilegesRequired=lowest
DisableDirPage=yes
DisableProgramGroupPage=yes
ShowLanguageDialog=no

[Code]
%s

function InitializeSetup(): Boolean;
begin
  SaveStringToFile(ExpandConstant('{%%TEMP}') + '\\tc_probe_out.txt',
    %s, False);
  Result := False;
end;
""" % (work, "\n\n".join(funcs), expr)

    probe_iss = os.path.join(work, "probe.iss")
    with open(probe_iss, "w", encoding="utf-8-sig") as f:
        f.write(probe)

    r = run([iscc, "/Qp", probe_iss])
    exe = os.path.join(work, "tc_probe.exe")
    if not (r.returncode == 0 and os.path.isfile(exe)):
        check("mutex-probe-build", False,
              "rc=%s 输出尾=%s" % (r.returncode,
                                   r.stdout.decode("utf-8", "replace").strip()[-500:]))
        return
    check("mutex-probe-build", True, "编译成功")

    if os.path.isfile(out_txt):
        os.remove(out_txt)              # 只删本次探针自己写的文件
    rr = run([exe, "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], timeout=120)
    # 探针在 InitializeSetup 里直接返回 False，不会装任何东西
    deadline = time.time() + 20
    while not os.path.isfile(out_txt) and time.time() < deadline:
        time.sleep(0.2)

    if not os.path.isfile(out_txt):
        check("mutex-probe-run", False, "探针没有写出结果文件 rc=%s" % rr.returncode)
        return
    check("mutex-probe-run", True, "探针退出码=%s 未安装任何文件" % rr.returncode)

    got = {}
    with open(out_txt, encoding="utf-8", errors="replace") as f:
        for ln in f.read().splitlines():
            if "=" in ln:
                k, v = ln.split("=", 1)
                got[k.strip()] = v.strip()

    import typecount as tc
    want_mutex = "Local\\TypeCount_" + tc.stable_tag(tc.DATA_DIR.lower())
    check("mutex-name-matches-app",
          got.get("MUTEX") == want_mutex,
          "安装器=%s 程序=%s" % (got.get("MUTEX"), want_mutex))

    ok = True
    detail = []
    for i, s in enumerate(cases, 1):
        want = stable_tag(s.lower())
        have = got.get("H%d" % i)
        detail.append("%r: %s/%s" % (s, have, want))
        if have != want:
            ok = False
    check("fnv-matches-python", ok, " | ".join(detail))
    os.remove(out_txt)


def main():
    iscc = find_iscc()
    if not iscc:
        check("iscc-available", False, "未安装 Inno Setup 6，编译验证跳过（不算通过）", skip=True)
        print("\n共 %d 条，SKIP %d 条" % (len(RESULTS), sum(1 for _, t in RESULTS if t == "SKIP")))
        print("RESULT: SKIPPED-NO-ISCC")
        _tmpdir.cleanup_all()
        return 0

    print("ISCC = %s" % iscc)
    case_static_extract()
    work = _tmpdir.make("tc_iss_probe_")
    try:
        case_compile_full(iscc)
        case_mutex_probe(iscc, work)
    finally:
        pass

    failed = [n for n, t in RESULTS if t == "FAIL"]
    print("\n共 %d 条，失败 %d 条" % (len(RESULTS), len(failed)))
    print("RESULT: %s" % ("ALL EXPECTED" if not failed else "FAILED: " + ", ".join(failed)))
    _tmpdir.cleanup_all()
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())