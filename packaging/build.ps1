# TypeCount 一键打包脚本（候选版，不发布）
# 用法：pwsh -NoProfile -ExecutionPolicy Bypass -File packaging\build.ps1
#       pwsh -File packaging\build.ps1 -SkipTests      # 明确跳过测试（会在日志里留 SKIPPED 标记）
#       pwsh -File packaging\build.ps1 -DryRun         # 只做检查与测试计划，不打包
# 产物：dist\TypeCount\（onedir）  dist-installer\TypeCount_Setup.exe
#
# 注意：本文件必须保存为 UTF-8 with BOM，否则 Windows PowerShell 5.1 会按 ANSI 解码中文。
param(
    [string]$Python = "C:\Users\38251\AppData\Local\Programs\Python\Python313\python.exe",
    [string]$Iscc = "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
    [switch]$SkipTests,
    [switch]$DryRun,
    [int]$TestTimeoutSec = 600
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

Log "== TypeCount 打包开始 =="
Log "root = $root"
Log "python = $Python"
Log "SkipTests = $SkipTests ; DryRun = $DryRun ; TestTimeoutSec = $TestTimeoutSec"
if (-not (Test-Path $Python)) { throw "找不到 Python: $Python" }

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
    @{ Name = "privacy_test"; Args = @("tests\privacy_test.py") },
    @{ Name = "robustness_test"; Args = @("tests\robustness_test.py") },
    @{ Name = "soak_test"; Args = @("tests\soak_test.py", "--minutes", "1") }
)
$testFail = @()
$testPass = 0
$testSkipped = $false

if ($DryRun) {
    if ($SkipTests) {
        Log "TESTS=SKIPPED reason=-SkipTests(DryRun)"
    } else {
        Log ("TESTS=WOULD_RUN suites={0}" -f $suites.Count)
        foreach ($s in $suites) { Log ("  would run " + $s.Name) }
    }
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
            $verdict = if ($r.TimedOut) { "TIMEOUT" } elseif ($r.ExitCode -ne 0) { "FAIL" } elseif ($ok) { "PASS" } else { "NO-RESULT" }
            Log ("TEST {0} rc={1} timedout={2} elapsed={3}s -> {4}" -f $s.Name, $r.ExitCode, $r.TimedOut, $r.ElapsedSeconds, $verdict)
            if ($ok) { $testPass++ } else { $testFail += [pscustomobject]@{ Name = $s.Name; Rc = $r.ExitCode; TimedOut = $r.TimedOut; Verdict = $verdict } }
        }
    } finally { Pop-Location }
    Log ("TESTS=SUMMARY pass={0} fail={1} skipped=False" -f $testPass, $testFail.Count)
    if ($testFail.Count -gt 0) {
        $names = ($testFail | ForEach-Object { "{0}({1})" -f $_.Name, $_.Verdict }) -join ", "
        throw ("测试未通过，停止打包：" + $names)
    }
}

if (-not (Test-Path $Iscc)) { throw "找不到 ISCC: $Iscc" }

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