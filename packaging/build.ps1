# TypeCount 一键打包脚本（候选版，不发布）
# 用法：powershell -ExecutionPolicy Bypass -File packaging\build.ps1
# 产物：dist\TypeCount\（onedir）  dist-installer\TypeCount_Setup.exe
param(
    [string]$Python = "C:\Users\38251\AppData\Local\Programs\Python\Python313\python.exe",
    [string]$Iscc = "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
    [switch]$SkipTests
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$logDir = Join-Path $root "docs"
$log = Join-Path $logDir ("打包日志-v1.4.1-" + (Get-Date -Format "yyyyMMdd-HHmmss") + ".txt")
New-Item -ItemType Directory -Force $logDir | Out-Null

function Log($msg) {
    $line = "[{0}] {1}" -f (Get-Date -Format "HH:mm:ss"), $msg
    Write-Host $line
    Add-Content -Path $log -Value $line -Encoding utf8
}

Log "== TypeCount 打包开始 =="
Log "root = $root"
Log "python = $Python"
if (-not (Test-Path $Python)) { throw "找不到 Python: $Python" }
if (-not (Test-Path $Iscc)) { throw "找不到 ISCC: $Iscc" }

# 0) 语法与版本
Log "-- 版本检查"
$src = Get-Content (Join-Path $root "typecount.py") -Raw -Encoding utf8
if ($src -match '(?m)^VERSION = "([^"]+)"') { $ver = $Matches[1] } else { throw "读不到 VERSION" }
Log "typecount.py VERSION = $ver"
& $Python -m py_compile (Join-Path $root "typecount.py")
Log "py_compile rc = $LASTEXITCODE"

# 1) 清旧产物
Log "-- 清理 build / dist / dist-installer"
foreach ($d in @("build", "dist", "dist-installer")) {
    $p = Join-Path $root $d
    if (Test-Path $p) { Remove-Item $p -Recurse -Force }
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

# 先剪掉 Tcl 的调试/网络脚本包，程序用不到
$prune = @("_internal\tcl8\8.6\tcltest-2.5.8.tm", "_internal\tcl8\8.6\http-2.9.8.tm")
foreach ($rel in $prune) {
    $f = Join-Path $dist $rel
    if (Test-Path $f) { Remove-Item $f -Force; Log "已剪除 $rel" }
}

$all = Get-ChildItem $dist -Recurse -File
$bad = $all | Where-Object {
    $rel = $_.FullName.Substring($dist.Length + 1)
    # PyInstaller 自带的 base_library.zip 属于运行时必需，放行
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

Log "== 打包完成 =="
Log "日志文件 = $log"
Write-Host ""
Write-Host "Setup : $setup"
Write-Host "SHA256: $sha"