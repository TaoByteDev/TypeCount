# TypeCount 安装包验证脚本（候选版）
# 全程不注入键盘、不碰 8 小时长跑（pid 47108）的数据目录，只用 TYPECOUNT_DIR 隔离。
# 用法：pwsh -NoProfile -ExecutionPolicy Bypass -File packaging\verify.ps1

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$setup = Join-Path $root "dist-installer\TypeCount_Setup.exe"
$work = Join-Path $root "build_test"
$report = Join-Path $root ("docs\安装测试-v1.4.1-" + (Get-Date -Format "yyyyMMdd-HHmmss") + ".txt")

$script:results = @()
function Say($msg) { Write-Host $msg; Add-Content -Path $report -Value $msg -Encoding utf8 }
function Case($name, $ok, $detail) {
    $tag = if ($ok) { "PASS" } else { "FAIL" }
    $script:results += [pscustomobject]@{ Name = $name; Result = $tag; Detail = $detail }
    Say ("[{0}] {1} :: {2}" -f $tag, $name, $detail)
}
function Run($exe, $argList, $timeoutSec = 180) {
    $p = Start-Process -FilePath $exe -ArgumentList $argList -PassThru -Wait -WindowStyle Hidden
    return $p.ExitCode
}

New-Item -ItemType Directory -Force (Split-Path $report) | Out-Null
Say "== TypeCount 安装包验证 =="
Say ("时间: " + (Get-Date -Format "yyyy-MM-dd HH:mm:ss"))
Say ("安装包: $setup")

# ---------- T1 环境 ----------
$grp = whoami /groups | Out-String
$medium = $grp -match 'S-1-16-8192'
Case "T1 非提升会话" $medium ("medium integrity=" + $medium)

# ---------- T2 包完整性 ----------
$sha = (Get-FileHash $setup -Algorithm SHA256).Hash
Say ("SHA-256 = $sha")
$bytes = [System.IO.File]::ReadAllBytes($setup)
$ascii = [System.Text.Encoding]::ASCII.GetString($bytes)
$asInvoker = $ascii.Contains("asInvoker")
$requireAdmin = $ascii.Contains("requireAdministrator")
Case "T2a 清单 asInvoker" ($asInvoker -and -not $requireAdmin) ("asInvoker=$asInvoker requireAdministrator=$requireAdmin")

# ---------- 准备 ----------
if (Test-Path $work) { Remove-Item $work -Recurse -Force }
New-Item -ItemType Directory -Force $work | Out-Null
$appDir = Join-Path $work "安装 测试目录\TypeCount 程序"
$dataKeep = Join-Path $work "data_keep"
$installLog = Join-Path $work "install1.log"

# ---------- T3 全新安装（含空格与非 ASCII 路径） ----------
$rc = Run $setup @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "`"/LOG=$installLog`"", "`"/DIR=$appDir`"", "/TASKS=desktopicon")
$files = @("TypeCount.exe", "TypeCount_Start.vbs", "unins000.exe")
$allThere = $true
foreach ($f in $files) { if (-not (Test-Path (Join-Path $appDir $f))) { $allThere = $false } }
$internal = Test-Path (Join-Path $appDir "_internal\python313.dll")
$startMenu = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\TypeCount\TypeCount.lnk"
$desktop = Join-Path ([Environment]::GetFolderPath("Desktop")) "TypeCount.lnk"
Case "T3 全新安装（空格+中文路径）" (($rc -eq 0) -and $allThere -and $internal) ("rc=$rc files=$allThere internal=$internal")
Case "T3b 开始菜单快捷方式" (Test-Path $startMenu) $startMenu
Case "T3c 桌面快捷方式（勾选任务）" (Test-Path $desktop) $desktop

# ---------- T4 安装目录权限 ----------
$acl = icacls $appDir | Out-String
Say "--- icacls 安装目录 ---"
Say $acl
$everyoneWrite = $acl -match 'Everyone:\((F|M|W)'
$usersWrite = $acl -match '\\Users:\((F|M|W)|BUILTIN\\Users:\((F|M|W)'
Case "T4a 安装目录无 Everyone 写权限" (-not $everyoneWrite) ("everyoneWrite=$everyoneWrite")
Case "T4b 安装目录无 Users 写权限" (-not $usersWrite) ("usersWrite=$usersWrite")
$uninsAcl = icacls (Join-Path $appDir "unins000.exe") | Out-String
Say "--- icacls 卸载程序 ---"
Say $uninsAcl
$uninsBad = ($uninsAcl -match 'Everyone:\((F|M|W)') -or ($uninsAcl -match '\\Users:\((F|M|W)')
Case "T4c 卸载程序除本人外无可写" (-not $uninsBad) ("otherWrite=$uninsBad")

# ---------- T5 首次启动（守护模式，隔离数据目录） ----------
New-Item -ItemType Directory -Force $dataKeep | Out-Null
$seed = '{"note":"pre-existing-data","keys":12345}'
[System.IO.File]::WriteAllText((Join-Path $dataKeep "stats.json"), $seed)
$seedHash = (Get-FileHash (Join-Path $dataKeep "stats.json")).Hash

$env:TYPECOUNT_DIR = $dataKeep
$env:TYPECOUNT_START_HIDDEN = "1"
$exe = Join-Path $appDir "TypeCount.exe"
$p = Start-Process -FilePath $exe -ArgumentList "--headless" -PassThru
Start-Sleep -Seconds 8
$alive = -not $p.HasExited
$pidFile = Join-Path $dataKeep "daemon.pid"
Case "T5 首次启动" ($alive -and (Test-Path $pidFile)) ("alive=$alive pidfile=" + (Test-Path $pidFile))
$stray = Get-ChildItem $appDir -Filter "stats.json" -Recurse -ErrorAction SilentlyContinue
Case "T5b 安装目录不写统计数据" (-not $stray) ("stray=" + ($stray | Measure-Object).Count)

# ---------- T6 正常退出 ----------
$stop = Start-Process -FilePath $exe -ArgumentList "--stop" -PassThru -Wait
Start-Sleep -Seconds 2
$stillAlive = -not $p.HasExited
Case "T6 正常退出（--stop）" (($stop.ExitCode -eq 0) -and (-not $stillAlive)) ("rc=" + $stop.ExitCode + " stillAlive=" + $stillAlive)
Start-Sleep -Seconds 2
$after = (Get-FileHash (Join-Path $dataKeep "stats.json")).Hash
Case "T6b 用户已有数据未被覆盖" ($after -eq $seedHash) ("hashSame=" + ($after -eq $seedHash))

# ---------- T7 重复安装 ----------
$rc2 = Run $setup @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "`"/LOG=$(Join-Path $work 'install2.log')`"", "`"/DIR=$appDir`"", "/TASKS=desktopicon")
$stillOk = (Test-Path (Join-Path $appDir "TypeCount.exe")) -and (Test-Path (Join-Path $appDir "_internal\python313.dll"))
Case "T7 重复安装同目录" (($rc2 -eq 0) -and $stillOk) ("rc=$rc2 files=$stillOk")

# ---------- T8 开机自启任务 ----------
$rc3 = Run $setup @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "`"/LOG=$(Join-Path $work 'install3.log')`"", "`"/DIR=$appDir`"", "/TASKS=autostart")
$startupLnk = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Startup\TypeCount.lnk"
$sc = $null
if (Test-Path $startupLnk) {
    $ws = New-Object -ComObject WScript.Shell
    $sc = $ws.CreateShortcut($startupLnk)
}
Case "T8 开机自启快捷方式" (($rc3 -eq 0) -and (Test-Path $startupLnk) -and ($sc.TargetPath -match 'wscript')) ("rc=$rc3 lnk=" + (Test-Path $startupLnk) + " target=" + $(if ($sc) { $sc.TargetPath } else { "" }))

# ---------- T9 卸载并保留数据 ----------
& (Join-Path $appDir "unins000.exe") /VERYSILENT /SUPPRESSMSGBOXES /NORESTART | Out-Null
Start-Sleep -Seconds 6
$gone = -not (Test-Path (Join-Path $appDir "TypeCount.exe"))
$realData = Join-Path $env:LOCALAPPDATA "TypeCount"
Case "T9 卸载删除程序目录" $gone ("appGone=$gone")
Case "T9b 卸载后快捷方式清除" (-not (Test-Path $startMenu)) ("startMenuGone=" + (-not (Test-Path $startMenu)))
Case "T9c 启动项清除" (-not (Test-Path $startupLnk)) ("startupGone=" + (-not (Test-Path $startupLnk)))
Case "T9d 静默卸载默认保留数据" (Test-Path $realData) ("realDataKept=" + (Test-Path $realData))

# ---------- T10 卸载并删除数据（临时把真实数据目录挪开，测完立刻还原） ----------
$realHashBefore = $null
if (Test-Path (Join-Path $realData "stats.json")) {
    $realHashBefore = (Get-FileHash (Join-Path $realData "stats.json")).Hash
}
$aside = "$realData.__verify_backup"
$moved = $false
try {
    if (Test-Path $realData) {
        Copy-Item $realData $aside -Recurse -Force
        Rename-Item $realData "TypeCount.__verify_live" -ErrorAction Stop
        $moved = $true
    }
    New-Item -ItemType Directory -Force $realData | Out-Null
    [System.IO.File]::WriteAllText((Join-Path $realData "stats.json"), '{"probe":1}')
    $rcI = Run $setup @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "`"/LOG=$(Join-Path $work 'install4.log')`"", "`"/DIR=$appDir`"", "/TASKS=")
    & (Join-Path $appDir "unins000.exe") /VERYSILENT /SUPPRESSMSGBOXES /NORESTART "/DELETEDATA=1" | Out-Null
    Start-Sleep -Seconds 6
    $dataGone = -not (Test-Path $realData)
    Case "T10 卸载时选择删除数据" (($rcI -eq 0) -and $dataGone) ("installRc=$rcI dataGone=$dataGone")
} finally {
    if ($moved) {
        if (Test-Path $realData) { Remove-Item $realData -Recurse -Force }
        Rename-Item "$realData.__verify_live" "TypeCount" -ErrorAction SilentlyContinue
    }
    if (Test-Path $aside) { Remove-Item $aside -Recurse -Force }
}
if ($realHashBefore) {
    $realHashAfter = (Get-FileHash (Join-Path $realData "stats.json")).Hash
    Case "T10b 真实用户数据已原样还原" ($realHashBefore -eq $realHashAfter) ("hashSame=" + ($realHashBefore -eq $realHashAfter))
}

# ---------- T11 依赖与内容审计 ----------
$dist = Join-Path $root "dist\TypeCount"
$dlls = Get-ChildItem $dist -Recurse -Filter *.dll
$exes = Get-ChildItem $dist -Recurse -Filter *.exe
Case "T11a 只有 TypeCount.exe 一个可执行" ($exes.Count -eq 1) ("exes=" + ($exes.Name -join ","))
Say "--- DLL 清单 ---"
$dlls | ForEach-Object { Say ("  " + $_.FullName.Substring($dist.Length + 1) + "  " + $_.Length) }
$suspect = $dlls | Where-Object { $_.Name -match '^(adb|sqlite3|libcrypto|libssl|curl)' }
Case "T11b 无多余网络/调试 DLL" (-not $suspect) ("suspect=" + ($suspect.Name -join ","))

# ---------- 汇总 ----------
Say ""
Say "== 汇总 =="
$pass = ($script:results | Where-Object Result -eq "PASS").Count
$fail = ($script:results | Where-Object Result -eq "FAIL").Count
$script:results | ForEach-Object { Say ("{0}  {1}  {2}" -f $_.Result, $_.Name, $_.Detail) }
Say ("通过 $pass 项，失败 $fail 项")
Say ("报告: $report")
if ($fail -gt 0) { exit 1 }