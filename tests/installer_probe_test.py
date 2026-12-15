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


PATH_SAFETY_FUNCS = ("IsDriveAbs", "CanonicalizePath", "IsReparsePoint",
                     "ChainHasReparse", "ScanTree", "ValidateDataDirCandidate")


def extract_global_var(src, name):
    """抽出 [Code] 顶层 var 里的一行声明（ScanTree 需要共享 ScanBudget）。"""
    m = re.search(r"(?m)^var\s*\r?\n\s*" + re.escape(name) + r"\s*:\s*\w+;", src)
    return m.group(0) if m else None


def make_junction(link, target):
    """建目录联接（只能用 pwsh，本机 cmd.exe 不可用；不用符号链接，需要特权）。"""
    r = run(["pwsh", "-NoProfile", "-NonInteractive", "-Command",
             "New-Item -ItemType Junction -Path '%s' -Target '%s' -Force | Out-Null"
             % (link, target)], timeout=90)
    return r.returncode == 0 and os.path.isdir(link)


def case_path_safety_probe(iscc, work):
    """R3.1：路径规范化 / 祖先链 / 目录内部扫描 / 删除前判定的真机运行验证。

    探针里的函数全部从 installer.iss 原文抽出，不是副本；断言只认 PASS/FAIL，
    环境真的缺能力（如卷禁用 8.3）才记 SKIP，并明确写 SKIP-NOT-RUN。
    """
    src = read_iss()
    funcs = []
    for n in PATH_SAFETY_FUNCS:
        body = extract_function(src, n)
        if not body:
            check("pathsafety-functions-extractable", False, "抽不到函数 %s" % n)
            return
        funcs.append(body)
    gvar = extract_global_var(src, "ScanBudget")
    if not gvar:
        check("pathsafety-functions-extractable", False, "抽不到全局 var ScanBudget")
        return
    check("pathsafety-functions-extractable", True,
          "抽出 %d 个函数 + ScanBudget" % len(funcs))

    temp = tempfile.gettempdir()
    # 候选目录都建在本次独占目录（tc_pathsafety_*）里，绝不碰真实用户数据
    ok_dir = os.path.join(work, "tc_ok")
    empty_dir = os.path.join(work, "tc_empty")
    norm_dir = os.path.join(work, "tc_norm")
    tree_dir = os.path.join(work, "tc_tree")
    notc_dir = os.path.join(work, "not_tc")
    # 「%TEMP% 之外」的真实目录：放在仓库根的 build_test_outside 下（本测试自己建、自己删）
    outside_parent = os.path.join(ROOT, "build_test_outside")
    os.makedirs(outside_parent, exist_ok=True)
    outside_real = tempfile.mkdtemp(prefix="tc_pathsafety_out_", dir=outside_parent)
    for d in (ok_dir, empty_dir, norm_dir, tree_dir, notc_dir,
              os.path.join(norm_dir, "tc_sub"), os.path.join(tree_dir, "tc_sub")):
        os.makedirs(d, exist_ok=True)
    with open(os.path.join(ok_dir, "stats.json"), "w", encoding="utf-8") as f:
        f.write('{"probe":1}')
    with open(os.path.join(outside_real, "keep.txt"), "w", encoding="utf-8") as f:
        f.write("keep")

    link_child = os.path.join(work, "tc_link")          # 子级联接
    fake_root_real = os.path.join(work, "tc_fakeroot_real")
    fake_root = os.path.join(work, "tc_fakeroot")       # 模拟「%TEMP% 本身是联接」
    os.makedirs(fake_root_real, exist_ok=True)
    inner_link = os.path.join(tree_dir, "tc_sub", "link")   # 目标目录内部的联接

    j_child = make_junction(link_child, outside_real)
    j_root = make_junction(fake_root, fake_root_real)
    j_inner = make_junction(inner_link, outside_real)
    check("pathsafety-junctions-buildable", j_child and j_root and j_inner,
          "子级=%s 假根=%s 内部=%s" % (j_child, j_root, j_inner))

    out_txt = os.path.join(temp, "tc_r31_out.txt")
    probe = r"""[Setup]
AppName=TC PathSafety Probe
AppVersion=1.0
DefaultDirName={tmp}\tcps
CreateUninstallRegKey=no
Uninstallable=no
OutputDir=%s
OutputBaseFilename=tc_pathsafety
PrivilegesRequired=lowest
DisableDirPage=yes
DisableProgramGroupPage=yes
ShowLanguageDialog=no

[Code]
%s

procedure P(const K, V: String);
begin
  SaveStringToFile(ExpandConstant('{%%TEMP}') + '\tc_r31_out.txt', K + '=' + V + #13#10, True);
end;

function BoolStr(const B: Boolean): String;
begin
  if B then Result := '1' else Result := '0';
end;

function InitializeSetup(): Boolean;
var
  T, B, O, R, Alt: String;
  FR: TFindRec;
  Ok: Boolean;
begin
  T := ExpandConstant('{%%TEMP}');
  B := '%s';
  SaveStringToFile(T + '\tc_r31_out.txt', '', False);

  Ok := CanonicalizePath(B + '\tc_norm\.\\tc_sub\\', O);
  if Ok then P('canon_dot', O) else P('canon_dot', 'FALSE');

  Ok := CanonicalizePath(B + '\tc_ok\..\tc_evil', O);
  if Ok then P('canon_dotdot', O) else P('canon_dotdot', 'FALSE');

  Ok := CanonicalizePath('\\server\share\tc_x', O);
  if Ok then P('canon_unc', O) else P('canon_unc', 'FALSE');

  Ok := CanonicalizePath('\\?\C:\tc_x', O);
  if Ok then P('canon_device', O) else P('canon_device', 'FALSE');

  Ok := CanonicalizePath('tc_x', O);
  if Ok then P('canon_rel', O) else P('canon_rel', 'FALSE');

  Ok := CanonicalizePath('C:tc_x', O);
  if Ok then P('canon_drive_rel', O) else P('canon_drive_rel', 'FALSE');

  Ok := CanonicalizePath(Lowercase(B) + '\TC_OK', O);
  if Ok then P('canon_case', O) else P('canon_case', 'FALSE');

  Ok := False;
  Alt := '';
  if FindFirst(B + '\tc_ok', FR) then
  begin
    try
      Alt := FR.AlternateName;
    finally
      FindClose(FR);
    end;
  end;
  if Alt = '' then
    P('canon_short', 'NO83')
  else
  begin
    Ok := CanonicalizePath(B + '\' + Alt, O);
    if Ok then P('canon_short', O + '|' + Alt) else P('canon_short', 'FALSE');
  end;

  P('chain_child', BoolStr(ChainHasReparse(B + '\tc_link\tc_x')));
  P('chain_root', BoolStr(ChainHasReparse(B + '\tc_fakeroot\tc_x')));
  P('chain_clean', BoolStr(ChainHasReparse(B + '\tc_ok')));
  P('chain_missing', BoolStr(ChainHasReparse(B + '\tc_ok2\nope\tc_x')));

  ScanBudget := 4000;
  P('scan_inner', BoolStr(ScanTree(B + '\tc_tree', 8)));
  ScanBudget := 4000;
  P('scan_clean', BoolStr(ScanTree(B + '\tc_ok', 8)));
  ScanBudget := 4000;
  P('scan_empty', BoolStr(ScanTree(B + '\tc_empty', 8)));

  R := '';
  P('v_ok', ValidateDataDirCandidate(B + '\tc_ok', T, R));
  P('v_ok_reason', R);

  R := '';
  P('v_outside', ValidateDataDirCandidate('%s', T, R));
  P('v_outside_reason', R);

  R := '';
  P('v_notc', ValidateDataDirCandidate(B + '\not_tc', T, R));

  R := '';
  P('v_temp_itself', ValidateDataDirCandidate(T, T, R));

  R := '';
  P('v_temp_is_junction', ValidateDataDirCandidate(B + '\tc_fakeroot\tc_x', B + '\tc_fakeroot', R));
  P('v_temp_is_junction_reason', R);

  R := '';
  P('v_empty', ValidateDataDirCandidate(B + '\tc_empty', T, R));

  R := '';
  P('v_dotdot', ValidateDataDirCandidate(B + '\tc_ok\..\tc_evil', T, R));

  R := '';
  P('v_unc', ValidateDataDirCandidate('\\server\share\tc_x', T, R));

  R := '';
  P('v_dot_segment', ValidateDataDirCandidate(B + '\tc_ok\.\\', T, R));

  R := '';
  P('v_inner_junction', ValidateDataDirCandidate(B + '\tc_tree', T, R));

  Result := False;
end;
""" % (work, "\n\n".join([gvar] + funcs), work, outside_real)

    probe_iss = os.path.join(work, "pathsafety.iss")
    with open(probe_iss, "w", encoding="utf-8-sig") as f:
        f.write(probe)
    r = run([iscc, "/Qp", probe_iss])
    exe = os.path.join(work, "tc_pathsafety.exe")
    if not (r.returncode == 0 and os.path.isfile(exe)):
        check("pathsafety-probe-build", False,
              "rc=%s 输出尾=%s" % (r.returncode,
                                   r.stdout.decode("utf-8", "replace").strip()[-600:]))
        shutil.rmtree(outside_real, ignore_errors=True)
        return
    check("pathsafety-probe-build", True, "编译成功")

    if os.path.isfile(out_txt):
        os.remove(out_txt)
    rr = run([exe, "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], timeout=180)
    deadline = time.time() + 30
    while not os.path.isfile(out_txt) and time.time() < deadline:
        time.sleep(0.2)
    if not os.path.isfile(out_txt):
        check("pathsafety-probe-run", False, "探针没写结果 rc=%s" % rr.returncode)
        shutil.rmtree(outside_real, ignore_errors=True)
        return
    check("pathsafety-probe-run", True, "探针退出码=%s 未安装任何文件" % rr.returncode)

    got = {}
    # Inno 的 SaveStringToFile 写的是系统 ANSI（本机 GBK），不能按 UTF-8 读
    with open(out_txt, encoding="mbcs", errors="replace") as f:
        for ln in f.read().splitlines():
            if "=" in ln:
                k, v = ln.split("=", 1)
                got[k.strip()] = v.strip()
    os.remove(out_txt)

    want_ok = os.path.join(work, "tc_ok")
    want_norm = os.path.join(norm_dir, "tc_sub")

    check("canon-dot-and-dupsep",
          got.get("canon_dot", "").lower() == want_norm.lower(),
          "得到=%s 期望=%s" % (got.get("canon_dot"), want_norm))
    check("canon-dotdot-refused", got.get("canon_dotdot") == "FALSE",
          "得到=%s" % got.get("canon_dotdot"))
    check("canon-unc-refused", got.get("canon_unc") == "FALSE",
          "得到=%s" % got.get("canon_unc"))
    check("canon-device-path-refused", got.get("canon_device") == "FALSE",
          "得到=%s" % got.get("canon_device"))
    check("canon-relative-refused",
          got.get("canon_rel") == "FALSE" and got.get("canon_drive_rel") == "FALSE",
          "相对=%s 盘符相对=%s" % (got.get("canon_rel"), got.get("canon_drive_rel")))
    check("canon-case-and-drive-alias",
          got.get("canon_case", "").lower() == want_ok.lower(),
          "得到=%s 期望=%s" % (got.get("canon_case"), want_ok))
    short = got.get("canon_short", "")
    if short == "NO83":
        check("canon-8.3-alias", False, "SKIP-NOT-RUN：该卷未启用 8.3 短名，无法验证", skip=True)
    else:
        check("canon-8.3-alias", short.lower() == want_ok.lower(),
              "得到=%s 期望=%s" % (short, want_ok))

    check("chain-detects-child-junction", got.get("chain_child") == "1",
          "得到=%s" % got.get("chain_child"))
    check("chain-detects-root-junction", got.get("chain_root") == "1",
          "得到=%s" % got.get("chain_root"))
    check("chain-clean-path-ok", got.get("chain_clean") == "0",
          "得到=%s" % got.get("chain_clean"))
    check("chain-missing-segment-refused", got.get("chain_missing") == "1",
          "得到=%s" % got.get("chain_missing"))

    check("scan-detects-inner-junction", got.get("scan_inner") == "1",
          "得到=%s" % got.get("scan_inner"))
    check("scan-clean-ok", got.get("scan_clean") == "0",
          "得到=%s" % got.get("scan_clean"))
    # 空目录实测可以被枚举（FindFirst 成功、无条目），因此按「内部干净」处理；
    # 打不开的目录才会被判不安全（chain-missing-segment-refused 那条覆盖）
    check("scan-empty-dir-is-clean", got.get("scan_empty") == "0",
          "空目录可枚举=干净；得到=%s" % got.get("scan_empty"))

    check("validate-accepts-clean-tc-dir",
          os.path.normcase(got.get("v_ok", "")) == os.path.normcase(want_ok)
          and got.get("v_ok_reason") == "",
          "得到=%s 原因=%s" % (got.get("v_ok"), got.get("v_ok_reason")))
    check("validate-refuses-outside-temp",
          got.get("v_outside") == "" and "不在 %TEMP% 之内" in got.get("v_outside_reason", ""),
          "得到=%r 原因=%s" % (got.get("v_outside"), got.get("v_outside_reason")))
    check("validate-refuses-non-tc-leaf", got.get("v_notc") == "",
          "得到=%r" % got.get("v_notc"))
    check("validate-refuses-temp-itself", got.get("v_temp_itself") == "",
          "得到=%r" % got.get("v_temp_itself"))
    check("validate-refuses-when-temp-is-junction",
          got.get("v_temp_is_junction") == "",
          "得到=%r 原因=%s" % (got.get("v_temp_is_junction"),
                             got.get("v_temp_is_junction_reason")))
    check("validate-accepts-empty-dir",
          os.path.normcase(got.get("v_empty", "")) == os.path.normcase(empty_dir),
          "空目录可枚举即接受；得到=%s 期望=%s" % (got.get("v_empty"), empty_dir))
    check("validate-refuses-dotdot-candidate", got.get("v_dotdot") == "",
          "得到=%r" % got.get("v_dotdot"))
    check("validate-refuses-unc-candidate", got.get("v_unc") == "",
          "得到=%r" % got.get("v_unc"))
    check("validate-accepts-dot-segment",
          os.path.normcase(got.get("v_dot_segment", "")) == os.path.normcase(want_ok),
          "得到=%s 期望=%s" % (got.get("v_dot_segment"), want_ok))
    check("validate-refuses-inner-junction", got.get("v_inner_junction") == "",
          "得到=%r" % got.get("v_inner_junction"))

    # 只有本次测试自己建的目录才删；outside_real 是本测试建的，keep.txt 必须在
    keep_ok = os.path.isfile(os.path.join(outside_real, "keep.txt"))
    check("pathsafety-outside-data-intact", keep_ok, "keep.txt 存在=%s" % keep_ok)
    shutil.rmtree(outside_real, ignore_errors=True)


def _nested(root, levels):
    """建 root\l1\l2\... 这样的嵌套目录，返回最里层的路径。"""
    p = root
    for i in range(1, levels + 1):
        p = os.path.join(p, "l%d" % i)
        os.makedirs(p, exist_ok=True)
    return p


def case_scan_depth_probe(iscc, work):
    """R3.2：ScanTree 深度边界。深度用到底还有子目录必须判不安全。

    全部目录/联接/文件都由本测试在独占临时目录里自己创建，不碰真实用户数据。
    """
    src = read_iss()
    funcs = []
    for n in PATH_SAFETY_FUNCS:
        body = extract_function(src, n)
        if not body:
            check("depth-functions-extractable", False, "抽不到函数 %s" % n)
            return
        funcs.append(body)
    gvar = extract_global_var(src, "ScanBudget")
    if not gvar:
        check("depth-functions-extractable", False, "抽不到全局 var ScanBudget")
        return
    check("depth-functions-extractable", True,
          "抽出 %d 个函数 + ScanBudget" % len(funcs))

    temp = tempfile.gettempdir()
    outside_parent = os.path.join(ROOT, "build_test_outside")
    os.makedirs(outside_parent, exist_ok=True)
    outside_real = tempfile.mkdtemp(prefix="tc_depth_out_", dir=outside_parent)
    keep_file = os.path.join(outside_real, "keep.txt")
    with open(keep_file, "w", encoding="utf-8") as f:
        f.write("keep-depth")

    # 重解析点分别落在第 7 / 8 / 9 层
    d7 = os.path.join(work, "tc_d7")
    d8 = os.path.join(work, "tc_d8")
    d9 = os.path.join(work, "tc_d9")
    j7 = make_junction(os.path.join(_nested(d7, 6), "link"), outside_real)
    j8 = make_junction(os.path.join(_nested(d8, 7), "link"), outside_real)
    j9 = make_junction(os.path.join(_nested(d9, 8), "link"), outside_real)
    check("depth-junctions-buildable", j7 and j8 and j9,
          "第7层=%s 第8层=%s 第9层=%s" % (j7, j8, j9))

    # 纯普通目录：7 层（最里层为空）应通过；8 层起就超限并拒绝。
    # 深度 8 的语义 = 目标目录自身 + 7 层子目录，第 8 层子目录只能看见、进不去，
    # 于是「看见却扫不了」按不安全处理。
    chain7 = os.path.join(work, "tc_chain7")
    chain8 = os.path.join(work, "tc_chain8")
    chain9 = os.path.join(work, "tc_chain9")
    chain10 = os.path.join(work, "tc_chain10")
    _nested(chain7, 7)
    _nested(chain8, 8)
    _nested(chain9, 9)
    _nested(chain10, 10)

    shallow = os.path.join(work, "tc_shallow")
    os.makedirs(os.path.join(shallow, "a", "b"), exist_ok=True)
    with open(os.path.join(shallow, "a", "b", "stats.json"), "w", encoding="utf-8") as f:
        f.write('{"probe":1}')

    empty2 = os.path.join(work, "tc_empty2")
    os.makedirs(empty2, exist_ok=True)

    # 深度超限 + 联接指向外部：验证必须拒绝，外部文件和目标目录本身都不能动
    deepout = os.path.join(work, "tc_deepout")
    jdeep = make_junction(os.path.join(_nested(deepout, 8), "link"), outside_real)
    check("depth-deepout-junction-buildable", jdeep, "第9层联接=%s" % jdeep)

    out_txt = os.path.join(temp, "tc_r32_out.txt")
    probe = r"""[Setup]
AppName=TC Depth Probe
AppVersion=1.0
DefaultDirName={tmp}\tcdp
CreateUninstallRegKey=no
Uninstallable=no
OutputDir=%s
OutputBaseFilename=tc_depthprobe
PrivilegesRequired=lowest
DisableDirPage=yes
DisableProgramGroupPage=yes
ShowLanguageDialog=no

[Code]
%s

procedure P(const K, V: String);
begin
  SaveStringToFile(ExpandConstant('{%%TEMP}') + '\tc_r32_out.txt', K + '=' + V + #13#10, True);
end;

function BoolStr(const B: Boolean): String;
begin
  if B then Result := '1' else Result := '0';
end;

function InitializeSetup(): Boolean;
var
  T, B, R: String;
begin
  T := ExpandConstant('{%%TEMP}');
  B := '%s';
  SaveStringToFile(T + '\tc_r32_out.txt', '', False);

  ScanBudget := 4000; P('d7', BoolStr(ScanTree(B + '\tc_d7', 8)));
  ScanBudget := 4000; P('d8', BoolStr(ScanTree(B + '\tc_d8', 8)));
  ScanBudget := 4000; P('d9', BoolStr(ScanTree(B + '\tc_d9', 8)));
  ScanBudget := 4000; P('chain7', BoolStr(ScanTree(B + '\tc_chain7', 8)));
  ScanBudget := 4000; P('chain8', BoolStr(ScanTree(B + '\tc_chain8', 8)));
  ScanBudget := 4000; P('chain9', BoolStr(ScanTree(B + '\tc_chain9', 8)));
  ScanBudget := 4000; P('chain10', BoolStr(ScanTree(B + '\tc_chain10', 8)));
  ScanBudget := 4000; P('shallow', BoolStr(ScanTree(B + '\tc_shallow', 8)));
  ScanBudget := 4000; P('empty2', BoolStr(ScanTree(B + '\tc_empty2', 8)));

  R := '';
  P('v_chain7', ValidateDataDirCandidate(B + '\tc_chain7', T, R));
  R := '';
  P('v_chain9', ValidateDataDirCandidate(B + '\tc_chain9', T, R));
  P('v_chain9_reason', R);
  R := '';
  P('v_shallow', ValidateDataDirCandidate(B + '\tc_shallow', T, R));
  R := '';
  P('v_deepout', ValidateDataDirCandidate(B + '\tc_deepout', T, R));
  P('v_deepout_reason', R);

  Result := False;
end;
""" % (work, "\n\n".join([gvar] + funcs), work)

    probe_iss = os.path.join(work, "depth.iss")
    with open(probe_iss, "w", encoding="utf-8-sig") as f:
        f.write(probe)
    r = run([iscc, "/Qp", probe_iss])
    exe = os.path.join(work, "tc_depthprobe.exe")
    if not (r.returncode == 0 and os.path.isfile(exe)):
        check("depth-probe-build", False,
              "rc=%s 输出尾=%s" % (r.returncode,
                                   r.stdout.decode("utf-8", "replace").strip()[-600:]))
        shutil.rmtree(outside_real, ignore_errors=True)
        return
    check("depth-probe-build", True, "编译成功")

    if os.path.isfile(out_txt):
        os.remove(out_txt)
    rr = run([exe, "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], timeout=180)
    deadline = time.time() + 30
    while not os.path.isfile(out_txt) and time.time() < deadline:
        time.sleep(0.2)
    if not os.path.isfile(out_txt):
        check("depth-probe-run", False, "探针没写结果 rc=%s" % rr.returncode)
        shutil.rmtree(outside_real, ignore_errors=True)
        return
    check("depth-probe-run", True, "探针退出码=%s 未安装任何文件" % rr.returncode)

    got = {}
    with open(out_txt, encoding="mbcs", errors="replace") as f:
        for ln in f.read().splitlines():
            if "=" in ln:
                k, v = ln.split("=", 1)
                got[k.strip()] = v.strip()
    os.remove(out_txt)

    check("depth-junction-level7-refused", got.get("d7") == "1",
          "第7层联接 判定=%s（1=不安全）" % got.get("d7"))
    check("depth-junction-level8-refused", got.get("d8") == "1",
          "第8层联接 判定=%s" % got.get("d8"))
    check("depth-junction-level9-refused", got.get("d9") == "1",
          "第9层联接 判定=%s" % got.get("d9"))
    check("depth-plain-chain7-accepted", got.get("chain7") == "0",
          "7 层普通目录（最里层为空）判定=%s" % got.get("chain7"))
    check("depth-plain-chain8-refused", got.get("chain8") == "1",
          "8 层普通目录（超出可扫描深度）判定=%s" % got.get("chain8"))
    check("depth-plain-chain9-refused", got.get("chain9") == "1",
          "9 层普通目录判定=%s（深度到底还见子目录 → 拒绝）" % got.get("chain9"))
    check("depth-plain-chain10-refused", got.get("chain10") == "1",
          "10 层普通目录判定=%s" % got.get("chain10"))
    check("depth-shallow-accepted", got.get("shallow") == "0",
          "浅层目录判定=%s" % got.get("shallow"))
    check("depth-empty-accepted", got.get("empty2") == "0",
          "空目录判定=%s" % got.get("empty2"))

    check("depth-validate-chain7-accepted",
          os.path.normcase(got.get("v_chain7", "")) == os.path.normcase(chain7),
          "得到=%s 期望=%s" % (got.get("v_chain7"), chain7))
    check("depth-validate-shallow-accepted",
          os.path.normcase(got.get("v_shallow", "")) == os.path.normcase(shallow),
          "得到=%s 期望=%s" % (got.get("v_shallow"), shallow))
    check("depth-validate-chain9-refused", got.get("v_chain9") == "",
          "得到=%r 原因=%s" % (got.get("v_chain9"), got.get("v_chain9_reason")))
    check("depth-validate-deepout-refused",
          got.get("v_deepout") == "" and got.get("v_deepout_reason") != "",
          "得到=%r 原因=%s" % (got.get("v_deepout"), got.get("v_deepout_reason")))

    # 拒绝之后：外部目标文件与本次测试自己建的 tc_ 目录都必须原样在
    ok_keep = False
    if os.path.isfile(keep_file):
        with open(keep_file, encoding="utf-8") as f:
            ok_keep = f.read() == "keep-depth"
    check("depth-outside-file-intact", ok_keep, "keep.txt 内容未变=%s" % ok_keep)
    check("depth-target-dir-intact", os.path.isdir(deepout),
          "tc_deepout 仍在=%s" % os.path.isdir(deepout))
    check("depth-outside-dir-intact", os.path.isdir(outside_real),
          "外部目录仍在=%s" % os.path.isdir(outside_real))

    shutil.rmtree(outside_real, ignore_errors=True)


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
        case_path_safety_probe(iscc, work)
        case_scan_depth_probe(iscc, work)
    finally:
        pass

    failed = [n for n, t in RESULTS if t == "FAIL"]
    print("\n共 %d 条，失败 %d 条" % (len(RESULTS), len(failed)))
    print("RESULT: %s" % ("ALL EXPECTED" if not failed else "FAILED: " + ", ".join(failed)))
    _tmpdir.cleanup_all()
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())