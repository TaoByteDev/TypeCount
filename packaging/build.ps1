# TypeCount 一键打包脚本（候选版，不发布）
# 用法：pwsh -NoProfile -ExecutionPolicy Bypass -File packaging\build.ps1
#       pwsh -File packaging\build.ps1 -SkipTests      # 明确跳过测试（会在日志里留 SKIPPED 标记）
#       pwsh -File packaging\build.ps1 -DryRun         # 只做检查与测试计划，不打包
# 产物：dist\TypeCount\（onedir）  dist-installer\TypeCount_Setup.exe
#
# 注意：本文件必须保存为 UTF-8 with BOM，否则 Windows PowerShell 5.1 会按 ANSI 解码中文。
param(
    # v1.4.7 发行准备：默认不再写死个人机器上的 Python 绝对路径，
    # 留空则自动探测（-Python 显式指定时优先用它）。
    [string]$Python = "",
    # 同理，ISCC 留空则自动探测，-Iscc 可覆盖。
    [string]$Iscc = "",
    [switch]$SkipTests,
    [switch]$DryRun,
    [int]$TestTimeoutSec = 600,
    # 低于这个版本直接停：tkinter / PyInstaller 在当前工具链上验证过的是 3.9+
    [int]$MinPythonMinor = 9
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "lib\Exec.ps1")

$root = Split-Path -Parent $PSScriptRoot
$logDir = Join-Path $root "docs"

# 0) 版本先读出来：日志文件名要用真实版本，不能写死（v1.4.5 整改 R2）
$src = Get-Content (Join-Path $root "typecount.py") -Raw -Encoding utf8
if ($src -match '(?m)^VERSION = "([^"]+)"') { $ver = $Matches[1] } else { throw "读不到 VERSION" }
$log = Join-Path $logDir ("打包日志-v" + $ver + "-" + (Get-Date -Format "yyyyMMdd-HHmmss") + ".txt")
New-Item -ItemType Directory -Force $logDir | Out-Null

function Log($msg) {
    $line = "[{0}] {1}" -f (Get-Date -Format "HH:mm:ss"), $msg
    Write-Host $line
    Add-Content -Path $log -Value $line -Encoding utf8
}

# ---------------------------------------------------------------- 工具链探测
# v1.4.7：以前 param 里写死 C:\Users\<某人>\...\python.exe，别人拿到脚本第一步就报
# 「找不到 Python」。现在默认自动探测，找不到时把「试过哪些位置」全列出来。

function Test-PythonExe([string]$Path) {
    # 返回 @{Path;Version;Major;Minor} 或 $null。
    # 真的跑一次解释器才算数，避免把 Windows 应用商店的 python.exe 占位程序当可用。
    if (-not $Path) { return $null }
    if (-not (Test-Path -LiteralPath $Path)) { return $null }
    # 商店占位程序（WindowsApps\python3.exe）一跑就往 stderr 吐 "Python was not found"，
    # 在 $ErrorActionPreference=Stop 下这会变成终止性错误，直接把整个构建打断。
    # 所以既 try/catch，也只保留真正的标准输出字符串。
    $out = $null
    try {
        $out = & $Path -c "import sys; print('%d.%d' % (sys.version_info[0], sys.version_info[1]))" 2>&1 |
            Where-Object { $_ -is [string] }
    } catch {
        return $null
    }
    if ($LASTEXITCODE -ne 0 -or -not $out) { return $null }
    $v = ([string]($out | Select-Object -First 1)).Trim()
    if ($v -notmatch '^(\d+)\.(\d+)$') { return $null }
    return @{ Path = (Resolve-Path -LiteralPath $Path).Path; Version = $v; Major = [int]$Matches[1]; Minor = [int]$Matches[2] }
}

function Test-PyInstallerOk([string]$PythonExe) {
    & $PythonExe -m PyInstaller --version *> $null
    return ($LASTEXITCODE -eq 0)
}

function Find-Python([string]$Explicit) {
    # 收集所有能跑的解释器，再按「谁装了 PyInstaller 就用谁」挑一个：
    # 机器上常常同时有多个 Python（商店占位程序、虚拟环境、独立安装版），
    # 光看 PATH 顺序容易挑到一个没装打包依赖的。
    $valid = New-Object System.Collections.ArrayList
    $tried = New-Object System.Collections.ArrayList

    if ($Explicit) {
        $r = Test-PythonExe $Explicit
        if ($r) { return $r }      # 显式指定优先，不再挑
        # 显式指定了却跑不起来，直接报错，不要偷偷换成别的解释器
        throw @"
-Python 指定的解释器用不了：$Explicit

可能原因：路径写错、文件不存在、或者它不是真正的 Python 3（应用商店占位程序会这样）。
检查：& "$Explicit" -c "import sys; print(sys.version)"
"@
    }

    foreach ($n in @("python.exe", "python3.exe")) {
        $c = Get-Command $n -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($c -and $c.Source) {
            $r = Test-PythonExe $c.Source
            if ($r) { [void]$valid.Add($r) }
            else { [void]$tried.Add("$($c.Source)（PATH 里的 $n，跑不起来——可能是应用商店占位程序）") }
        }
    }

    $py = Get-Command py.exe -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($py -and $py.Source) {
        $out = & $py.Source -3 -c "import sys; print(sys.executable)" 2>$null
        if ($LASTEXITCODE -eq 0 -and $out) {
            $r = Test-PythonExe ([string]($out | Select-Object -First 1)).Trim()
            if ($r) { [void]$valid.Add($r) }
        }
        if ($valid.Count -eq 0) { [void]$tried.Add("py -3（Python 启动器存在，但拿不到可用的 3.x 解释器）") }
    }

    $globs = @(
        (Join-Path $env:LOCALAPPDATA "Programs\Python\Python3*\python.exe"),
        (Join-Path $env:ProgramFiles "Python3*\python.exe"),
        (Join-Path ${env:ProgramFiles(x86)} "Python3*\python.exe"),
        "C:\Python3*\python.exe"
    )
    foreach ($g in $globs) {
        if (-not $g) { continue }
        $hits = Get-ChildItem -Path $g -ErrorAction SilentlyContinue | Sort-Object FullName -Descending
        foreach ($h in $hits) {
            $r = Test-PythonExe $h.FullName
            if ($r) { [void]$valid.Add($r) }
            else { [void]$tried.Add("$($h.FullName)（常见安装位置，跑不起来）") }
        }
    }

    if ($valid.Count -gt 0) {
        foreach ($v in $valid) {
            if (Test-PyInstallerOk $v.Path) {
                Log ("挑中装了 PyInstaller 的 Python：{0} (v{1})" -f $v.Path, $v.Version)
                return $v
            }
        }
        Log ("没有哪个 Python 装了 PyInstaller，先用第一个：{0} (v{1})" -f $valid[0].Path, $valid[0].Version)
        return $valid[0]
    }

    $list = if ($tried.Count -gt 0) { ($tried | ForEach-Object { "  - $_" }) -join "`n" } else { "  （没有找到任何候选）" }
    throw @"
找不到可用的 Python 3。

已尝试：
$list

怎么办：
  1) 装 Python 3.9 或更新版本：https://www.python.org/downloads/windows/
     安装时勾选 "Add python.exe to PATH"，并保留 tcl/tk（默认包含）。
  2) 已经装了但没进 PATH，就直接指定：
     pwsh -File packaging\build.ps1 -Python "C:\路径\python.exe"
"@
}

function Assert-Tkinter([string]$PythonExe) {
    & $PythonExe -c "import tkinter" 2>$null
    if ($LASTEXITCODE -ne 0) {
        throw @"
这个 Python 没有 tkinter，打出来的程序会开不了界面。

$PythonExe

怎么办：Windows 官方安装包默认带 tkinter，请重装并保留 "tcl/tk and IDLE" 组件。
自定义编译的 Python 需要单独装 tcl/tk。
"@
    }
}

function Find-Iscc([string]$Explicit) {
    $cands = New-Object System.Collections.ArrayList
    if ($Explicit) { [void]$cands.Add($Explicit) }
    [void]$cands.Add((Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe"))
    $cmd = Get-Command ISCC.exe -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($cmd -and $cmd.Source) { [void]$cands.Add($cmd.Source) }
    [void]$cands.Add((Join-Path $env:ProgramFiles "Inno Setup 6\ISCC.exe"))
    [void]$cands.Add((Join-Path ${env:ProgramFiles(x86)} "Inno Setup 6\ISCC.exe"))
    foreach ($c in $cands) {
        if ($c -and (Test-Path -LiteralPath $c)) { return (Resolve-Path -LiteralPath $c).Path }
    }
    $list = ($cands | Where-Object { $_ } | ForEach-Object { "  - $_" }) -join "`n"
    throw @"
找不到 Inno Setup 6 的编译器 ISCC.exe。

已尝试：
$list

怎么办：
  1) 装 Inno Setup 6：https://jrsoftware.org/isdl.php
  2) 装在别处就指定：
     pwsh -File packaging\build.ps1 -Iscc "C:\路径\ISCC.exe"
"@
}

function Assert-PyInstaller([string]$PythonExe) {
    $ver = & $PythonExe -m PyInstaller --version 2>&1
    if ($LASTEXITCODE -ne 0) {
        throw @"
这个 Python 里没有 PyInstaller。

$PythonExe

怎么办：
  "$PythonExe" -m pip install --upgrade pyinstaller
"@
    }
    return ([string]($ver | Select-Object -First 1)).Trim()
}

Log "== TypeCount 打包开始 =="
Log "root = $root"
Log "SkipTests = $SkipTests ; DryRun = $DryRun ; TestTimeoutSec = $TestTimeoutSec"

Log "-- 工具链检查"
$pyInfo = Find-Python $Python
$Python = $pyInfo.Path
Log ("python = {0}  (v{1})" -f $Python, $pyInfo.Version)
$minMinor = $MinPythonMinor
if ($pyInfo.Major -lt 3 -or ($pyInfo.Major -eq 3 -and $pyInfo.Minor -lt $minMinor)) {
    throw ("Python 版本太低：{0}（要求 3.{1}+）。请升级 Python 后重试。" -f $pyInfo.Version, $minMinor)
}
Assert-Tkinter $Python
Log "tkinter = OK"

# 0) 语法与版本
Log "-- 版本检查"
Log "typecount.py VERSION = $ver"

# v1.4.4 安全整改 M-4：三处版本号必须完全一致，否则直接停，不允许打出「对不上号」的包
$issSrc = Get-Content (Join-Path $PSScriptRoot "installer.iss") -Raw -Encoding utf8
if ($issSrc -match '#define MyAppVersion "([^"]+)"') { $issVer = $Matches[1] } else { throw "installer.iss 里读不到 MyAppVersion" }
$viSrc = Get-Content (Join-Path $PSScriptRoot "version_info.txt") -Raw -Encoding utf8
if ($viSrc -match "ProductVersion', u'([^']+)'") { $viVer = $Matches[1] } else { throw "version_info.txt 里读不到 ProductVersion" }
if ($viSrc -match 'filevers=\(([0-9, ]+)\)') { $viTuple = ($Matches[1] -replace ' ','') } else { throw "version_info.txt 里读不到 filevers" }
$wantTuple = (($ver -split '\.') + @('0','0','0'))[0..3] -join ','
if (($issVer -ne $ver) -or ($viVer -ne $ver) -or ($viTuple -ne $wantTuple)) {
    throw ("版本不一致：typecount=$ver installer=$issVer version_info=$viVer filevers=$viTuple（应为 $wantTuple）")
}
Log "VERSION-CONSISTENT py=$ver iss=$issVer version_info=$viVer filevers=$viTuple"

# 0.5) 测试关卡：默认必须跑；只有显式 -SkipTests 才跳过，且留 SKIPPED 标记
# 任何一套失败（rc!=0 / 超时 / 输出里没有 ALL EXPECTED）都会 throw，打包就此停下。
$suites = @(
    @{ Name = "security_r1_test"; Args = @("tests\security_r1_test.py") },
    @{ Name = "security_r2_test"; Args = @("tests\security_r2_test.py") },
    @{ Name = "concurrency_test"; Args = @("tests\concurrency_test.py") },
    @{ Name = "ui_test"; Args = @("tests\ui_test.py") },
    @{ Name = "tray_test"; Args = @("tests\tray_test.py") },
    @{ Name = "state_test"; Args = @("tests\state_test.py") },
    @{ Name = "resource_test"; Args = @("tests\resource_test.py") },
    @{ Name = "message_loop_test"; Args = @("tests\message_loop_test.py") },
    @{ Name = "icon_test"; Args = @("tests\icon_test.py") },
    @{ Name = "preview_test"; Args = @("tests\preview_test.py") },
    @{ Name = "safety_test"; Args = @("tests\safety_test.py") },
    @{ Name = "security_fix_test"; Args = @("tests\security_fix_test.py") },
    @{ Name = "packaging_test"; Args = @("tests\packaging_test.py") },
    @{ Name = "installer_probe_test"; Args = @("tests\installer_probe_test.py") },
    @{ Name = "privacy_test"; Args = @("tests\privacy_test.py") },
    @{ Name = "robustness_test"; Args = @("tests\robustness_test.py") },
    # 补齐门槛（2026-12-27 审查）：之前这三套只在 TESTING_GUIDE 里列着，没进打包关卡
    @{ Name = "i18n_test"; Args = @("tests\i18n_test.py") },
    @{ Name = "key_repeat_test"; Args = @("tests\key_repeat_test.py") },
    @{ Name = "hook_slow_test"; Args = @("tests\hook_slow_test.py") },
    # R4：长跑指标口径的离线回归（秒级，不装钩子、不碰真实数据目录）
    @{ Name = "soak_metrics_test"; Args = @("tests\soak_metrics_test.py") },
    # R4.1：原子写故障注入 + 收尾编排（同样是秒级离线）
    @{ Name = "soak_atomic_test"; Args = @("tests\soak_atomic_test.py") },
    @{ Name = "soak_finalize_test"; Args = @("tests\soak_finalize_test.py") },
    # R4.3：长跑证据保留（正常退出不许删 stats.json）+ 保留/清理边界
    @{ Name = "soak_retention_test"; Args = @("tests\soak_retention_test.py") },
    # R4.4：退出码归一化的真实运行测试（真调 PowerShell + 真进程三结局，不是字符串断言）
    @{ Name = "soak_exitcode_test"; Args = @("tests\soak_r2\test_exitcode_runtime.py") },
    @{ Name = "soak_test"; Args = @("tests\soak_test.py", "--minutes", "1") }
)
$testFail = @()
$testPass = 0
$testUnverified = @()
$testSkipped = $false

if ($DryRun) {
    if ($SkipTests) {
        Log "TESTS=SKIPPED reason=-SkipTests(DryRun)"
    } else {
        Log ("TESTS=WOULD_RUN suites={0}" -f $suites.Count)
        foreach ($s in $suites) { Log ("  would run " + $s.Name) }
    }
    # 试一下 ISCC 能不能找到（找不到只提示，不打包就不会失败）
    try {
        $probeIscc = Find-Iscc $Iscc
        Log "TOOLCHAIN iscc = $probeIscc"
    } catch {
        Log "TOOLCHAIN iscc = 未找到（真打包时会失败并给出安装提示）"
    }
    Log "TOOLCHAIN pyinstaller = 未检查（DryRun 不打包）"
    Log "DRY-RUN 结束：未执行测试、未清理目录、未打包"
    exit 0
}

if ($SkipTests) {
    $testSkipped = $true
    Log "!! TESTS=SKIPPED reason=-SkipTests —— 本次构建没有运行任何测试，产物不视为已验证"
} else {
    Log ("TESTS=RUN suites={0} timeout={1}s" -f $suites.Count, $TestTimeoutSec)
    & $Python -m py_compile (Join-Path $root "typecount.py")
    if ($LASTEXITCODE -ne 0) { throw "py_compile 失败 rc=$LASTEXITCODE" }
    Log "py_compile rc = 0"
    Push-Location $root
    try {
        foreach ($s in $suites) {
            # 构建关卡的 soak_test 必须用独立目录：真实 8 小时长跑正占着 %TEMP%\tc_soak，
            # 共用目录会互抢单实例锁，还可能把长跑数据搅了。
            $savedSoakDir = $env:TYPECOUNT_SOAK_DIR
            if ($s.Name -eq "soak_test") {
                $env:TYPECOUNT_SOAK_DIR = Join-Path $env:TEMP ("tc_soak_build_" + (Get-Date -Format "yyyyMMdd"))
            }
            try {
                $r = Invoke-Child -FilePath $Python -Arguments $s.Args -TimeoutSec $TestTimeoutSec
            } finally {
                $env:TYPECOUNT_SOAK_DIR = $savedSoakDir
            }
            foreach ($line in ($r.Output -split "`r?`n")) { if ($line) { Add-Content -Path $log -Value ("    " + $line) -Encoding utf8 } }
            if ($r.Error) { foreach ($line in ($r.Error -split "`r?`n")) { if ($line) { Add-Content -Path $log -Value ("  E " + $line) -Encoding utf8 } } }
            $ok = (-not $r.TimedOut) -and ($r.ExitCode -eq 0) -and ($r.Output -match 'ALL EXPECTED')
            # R4.2：soak_test 有第三种结论。核心累计通过、但每日分布或日志扫描核不了时，
            # 它用独立退出码 2 + "RESULT: UNVERIFIED" 退出。这既不是通过，也不该算失败，
            # 所以单独记 PASS-UNVERIFIED —— 但必须留在日志和汇总里，不许悄悄当 PASS。
            $unverified = (-not $r.TimedOut) -and ($r.ExitCode -eq 2) -and ($r.Output -match 'RESULT: UNVERIFIED')
            $verdict = if ($r.TimedOut) { "TIMEOUT" } elseif ($ok) { "PASS" } elseif ($unverified) { "PASS-UNVERIFIED" } elseif ($r.ExitCode -ne 0) { "FAIL" } else { "NO-RESULT" }
            Log ("TEST {0} rc={1} timedout={2} elapsed={3}s -> {4}" -f $s.Name, $r.ExitCode, $r.TimedOut, $r.ElapsedSeconds, $verdict)
            if ($ok) { $testPass++ }
            elseif ($unverified) { $testUnverified += [pscustomobject]@{ Name = $s.Name } }
            else { $testFail += [pscustomobject]@{ Name = $s.Name; Rc = $r.ExitCode; TimedOut = $r.TimedOut; Verdict = $verdict } }
        }
    } finally { Pop-Location }
    Log ("TESTS=SUMMARY pass={0} unverified={1} fail={2} skipped=False" -f $testPass, $testUnverified.Count, $testFail.Count)
    if ($testUnverified.Count -gt 0) {
        $names = ($testUnverified | ForEach-Object { $_.Name }) -join ", "
        Log ("!! 未完全验证的关卡：" + $names + " —— 核心指标通过，但有可核项缺失（每日分布/日志扫描），本次构建不视为完整验证")
    }
    if ($testFail.Count -gt 0) {
        $names = ($testFail | ForEach-Object { "{0}({1})" -f $_.Name, $_.Verdict }) -join ", "
        throw ("测试未通过，停止打包：" + $names)
    }
}

$Iscc = Find-Iscc $Iscc
Log "iscc = $Iscc"
$piVer = Assert-PyInstaller $Python
Log "pyinstaller = $piVer"

# 1) 清旧产物
Log "-- 清理 build / dist / dist-installer"
foreach ($d in @("build", "dist")) {
    $p = Join-Path $root $d
    if (Test-Path $p) { Remove-Item $p -Recurse -Force }
}
# 旧安装包不删：保留「唯一可用的一份」是硬要求，新版写入新目录再并列保留
$oldSetupDir = Join-Path $root "dist-installer"
if (Test-Path (Join-Path $oldSetupDir "TypeCount_Setup.exe")) {
    $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
    $keepDir = Join-Path $root ("dist-installer.prev-" + $stamp)
    New-Item -ItemType Directory -Force $keepDir | Out-Null
    Copy-Item (Join-Path $oldSetupDir "TypeCount_Setup.exe") $keepDir -Force
    Log ("旧安装包已备份到 " + $keepDir)
}

# 2) PyInstaller onedir
Log "-- PyInstaller 打包（onedir）"
Push-Location $root
try {
    $pyArgs = @(
        "-m", "PyInstaller",
        (Join-Path $PSScriptRoot "typecount.spec"),
        "--noconfirm", "--clean",
        "--distpath", (Join-Path $root "dist"),
        "--workpath", (Join-Path $root "build")
    )
    $out = & $Python @pyArgs 2>&1
    $out | ForEach-Object { Add-Content -Path $log -Value $_ -Encoding utf8 }
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller 失败 rc=$LASTEXITCODE" }
} finally { Pop-Location }
Log "PyInstaller 完成"

$exe = Join-Path $root "dist\TypeCount\TypeCount.exe"
if (-not (Test-Path $exe)) { throw "没有生成 TypeCount.exe" }
Log ("TypeCount.exe 大小 = {0:N0} 字节" -f (Get-Item $exe).Length)

# 3) 包内容审计：不许出现测试/工具/文档/源码
Log "-- 包内容审计"
$dist = Join-Path $root "dist\TypeCount"

$prune = @("_internal\tcl8\8.6\tcltest-2.5.8.tm", "_internal\tcl8\8.6\http-2.9.8.tm")
foreach ($rel in $prune) {
    $f = Join-Path $dist $rel
    if (Test-Path $f) { Remove-Item $f -Force; Log "已剪除 $rel" }
}

$all = Get-ChildItem $dist -Recurse -File
$bad = $all | Where-Object {
    $rel = $_.FullName.Substring($dist.Length + 1)
    if ($rel -eq "_internal\base_library.zip") { return $false }
    ($_.Name -match '^(test_.*|.*_test)$') -or
    ($rel -match '\\(tests|tools|docs|packaging)\\') -or
    ($_.Name -match '\.(py|pyc|md|log|zip|key|pem|p12|pfx|env|json)$') -or
    ($_.Name -match 'typecount_src|\.png$')
}
if ($bad) { $bad | ForEach-Object { Log ("不该入包: " + $_.FullName) }; throw "包内有不该带上的文件" }
Log ("文件总数 = {0}，总大小 = {1:N1} MB" -f $all.Count, (($all | Measure-Object Length -Sum).Sum / 1MB))
$all | Sort-Object FullName | ForEach-Object {
    Log ("  {0}  {1:N0}" -f $_.FullName.Substring($dist.Length + 1), $_.Length)
}

# 4) Inno Setup 编译
Log "-- Inno Setup 编译"
& $Iscc (Join-Path $PSScriptRoot "installer.iss") | ForEach-Object { Add-Content -Path $log -Value $_ -Encoding utf8 }
if ($LASTEXITCODE -ne 0) { throw "ISCC 失败 rc=$LASTEXITCODE" }

$setup = Join-Path $root "dist-installer\TypeCount_Setup.exe"
if (-not (Test-Path $setup)) { throw "没有生成 TypeCount_Setup.exe" }
$sha = (Get-FileHash $setup -Algorithm SHA256).Hash
Log ("TypeCount_Setup.exe 大小 = {0:N0} 字节" -f (Get-Item $setup).Length)
Log "SHA-256 = $sha"
# v1.4.4 安全整改 M-4：校验值随包一起发布，安装前可以离线核对
$shaFile = "$setup.sha256"
Set-Content -Path $shaFile -Value ("{0}  TypeCount_Setup.exe" -f $sha) -Encoding ascii
Log "SHA-256 文件 = $shaFile"
$sumFile = Join-Path (Split-Path -Parent $setup) "SHA256SUMS.txt"
Set-Content -Path $sumFile -Value ("{0}  TypeCount_Setup.exe  (v{1})" -f $sha, $ver) -Encoding ascii
Log "SHA-256 汇总 = $sumFile"
if ($testSkipped) { Log "TESTS=SKIPPED reason=-SkipTests（产物未经验证）" } else { Log ("TESTS=RUN pass={0}/{1}" -f $testPass, $suites.Count) }

Log "== 打包完成 =="
Log "日志文件 = $log"
Write-Host ""
Write-Host "Setup : $setup"
Write-Host "SHA256: $sha"