# -*- coding: utf-8 -*-
<# 第二轮长跑启动器（由 Windows 任务计划程序托管，不依附任何终端）。

职责：
 1 预检（磁盘、路径前缀、目标目录、旧数据隔离快照）；
 2 起 soak_test.py（独立进程、隐藏窗口、不继承控制台输出）；
 3 同时起 observer.py 收尸（拿真实退出码）；
 4 每 60 秒写心跳，供 watchdog 判断；
 5 结束后写 exit.json（退出码、实际时长、是否跑满）。

参数：
  -RunIdBase r2-20261215-0900   必填，实际 run_id 会再拼上启动时刻
  -Minutes 1440                 跑多久（分钟）
  -Kps 5                        注入速率
  -OutRoot <repo>\\docs\\soak-r2 证据目录
  -DataRoot %TEMP%\\tc_r2        数据根（必须以此结尾的目录）
  -SkipObserver                 调试用，不推荐
  -SelfCheckOnly                T0 用：只做预检，不起进程

退出码：0 跑满；10 未跑满；11 进程异常退出；12 单实例冲突；13 磁盘不足；14 数据目录不可写；15 预检失败
#>
param(
    [Parameter(Mandatory = $true)][string]$RunIdBase,
    [double]$Minutes = 1440,
    [double]$Kps = 5,
    [string]$OutRoot = "",
    [string]$DataRoot = "",
    [switch]$SkipObserver,
    [switch]$SelfCheckOnly,
    # 仅用于机制验证（T1~T4）：磁盘不足时仍允许短跑，但预检结果里如实记 waived
    [switch]$AllowLowDisk,
    [string]$HeartbeatIntervalSeconds = "20",
    [double]$ObserverIntervalSeconds = 300
)

$ErrorActionPreference = "Continue"
$Repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$Py = "C:\Users\38251\AppData\Local\Programs\Python\Python313\python.exe"
if (-not (Test-Path $Py)) { $Py = (Get-Command python.exe).Source }
if (-not $OutRoot) { $OutRoot = Join-Path $Repo "docs\soak-r2" }
if (-not $DataRoot) { $DataRoot = Join-Path $env:TEMP "tc_r2" }

New-Item -ItemType Directory -Force -Path $OutRoot | Out-Null
$LogPath = Join-Path $OutRoot "launcher.log"
$Heartbeat = Join-Path $OutRoot "launcher.heartbeat"

function Log($msg) {
    $line = (Get-Date -Format "yyyy-MM-dd HH:mm:ss") + " " + $msg
    Add-Content -Path $LogPath -Value $line -Encoding utf8
    Write-Output $line
}

function Write-Heartbeat($stage, $pid_, $runId) {
    $obj = [ordered]@{ ts = (Get-Date -Format "yyyy-MM-ddTHH:mm:ss"); epoch = [int][DateTimeOffset]::UtcNow.ToUnixTimeSeconds();
                       pid = $PID; stage = $stage; target_pid = $pid_; run_id = $runId }
    $tmp = "$Heartbeat.tmp"
    ($obj | ConvertTo-Json -Compress) | Set-Content -Path $tmp -Encoding utf8
    Move-Item -Force -LiteralPath $tmp -Destination $Heartbeat
}

$RunId = $RunIdBase + "-" + (Get-Date -Format "yyyyMMdd-HHmmss")
$DataDir = Join-Path $DataRoot ("run-" + (Get-Date -Format "yyyyMMdd-HHmmss"))
$Csv = Join-Path $OutRoot "run.csv"
$Events = Join-Path $OutRoot "events.jsonl"

Log "===== launcher start run_id=$RunId ====="
Log "repo=$Repo python=$Py minutes=$Minutes kps=$Kps"

# ---------- 预检 ----------
$pre = [ordered]@{ run_id = $RunId; ts = (Get-Date -Format "yyyy-MM-ddTHH:mm:ss"); checks = @() }
$fail = @()

# 磁盘门槛检查数据目录所在盘，而不是写死 C 盘（允许把测试整体迁到其它盘）
$dataDrive = (Split-Path -Qualifier $DataRoot).TrimEnd(':')
if (-not $dataDrive) { $dataDrive = "C" }
$freeGB = [math]::Round((Get-PSDrive $dataDrive).Free / 1GB, 2)
$diskPass = ($freeGB -ge 2)
$pre.checks += [ordered]@{ name = "disk_free_gb"; value = $freeGB; drive = $dataDrive; pass = $diskPass; waived = ($AllowLowDisk -and -not $diskPass) }
if (-not $diskPass -and -not $AllowLowDisk) { $fail += "disk_free_gb=$($dataDrive): $freeGB < 2" }
if (-not $diskPass -and $AllowLowDisk) { Log "WARNING: ${dataDrive} 盘 ${freeGB}GB < 2GB，按 -AllowLowDisk 豁免（仅限机制验证，不可用于 24h 准入）" }

# 数据目录必须落在 -DataRoot 下，且 DataRoot 不能是系统临时目录（会被存储感知清理）
$prefixOk = $DataDir.StartsWith($DataRoot, [StringComparison]::OrdinalIgnoreCase)
if ($DataRoot -match '[\\/](Temp|tmp)([\\/]|$)') { $prefixOk = $false }
$pre.checks += [ordered]@{ name = "datadir_under_root"; value = $DataDir; root = $DataRoot; pass = $prefixOk }
if (-not $prefixOk) { $fail += "datadir-not-under-dataroot-or-in-temp" }

$forbidden = @("tc_soak", "tc_soak24")
foreach ($f in $forbidden) {
    $hit = $DataDir -match "[\\/]$f([\\/]|$)"
    $pre.checks += [ordered]@{ name = "not_touching_$f"; value = $DataDir; pass = (-not $hit) }
    if ($hit) { $fail += "touching-$f" }
}

$existed = Test-Path -LiteralPath $DataDir
$pre.checks += [ordered]@{ name = "datadir_new"; value = $DataDir; pass = (-not $existed) }

# 旧数据隔离快照（只读）
$snap = [ordered]@{ ts = (Get-Date -Format "yyyy-MM-ddTHH:mm:ss"); dirs = @() }
foreach ($d in @("tc_soak", "tc_soak24")) {
    $p = Join-Path $env:TEMP $d
    if (Test-Path -LiteralPath $p) {
        $files = Get-ChildItem -LiteralPath $p -Recurse -File -Force -ErrorAction SilentlyContinue |
            ForEach-Object { [ordered]@{ rel = $_.FullName.Substring($p.Length); len = $_.Length;
                                         mtime_epoch = [long](($_.LastWriteTimeUtc - [datetime]'1970-01-01').TotalSeconds) } }
        $snap.dirs += [ordered]@{ dir = $d; count = @($files).Count; files = @($files) }
    } else {
        $snap.dirs += [ordered]@{ dir = $d; count = 0; files = @(); missing = $true }
    }
}
$snapPath = Join-Path $OutRoot "isolation-before.json"
($snap | ConvertTo-Json -Depth 6) | Set-Content -Path $snapPath -Encoding utf8
Log "isolation snapshot -> $snapPath"

$preexisting = Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like '*soak_test.py*' }
if ($preexisting) {
    $pre.checks += [ordered]@{ name = "no_stale_soak"; value = ($preexisting.ProcessId -join ','); pass = $false }
    $fail += "stale-soak-test-running"
} else {
    $pre.checks += [ordered]@{ name = "no_stale_soak"; value = ""; pass = $true }
}

$pre.pass = ($fail.Count -eq 0)
$pre.failures = $fail
($pre | ConvertTo-Json -Depth 5) | Set-Content -Path (Join-Path $OutRoot "precheck.json") -Encoding utf8

if (-not $pre.pass) {
    Log ("PRECHECK FAILED: " + ($fail -join "; "))
    Write-Heartbeat "precheck-failed" 0 $RunId
    if ($SelfCheckOnly) { exit 15 }
    $code = 15
    if ($fail -match "disk_free") { $code = 13 }
    exit $code
}
Log "precheck ok (disk=${freeGB}GB)"

if ($SelfCheckOnly) {
    Log "self-check only, not starting anything"
    exit 0
}

# ---------- 起长跑进程 ----------
New-Item -ItemType Directory -Force -Path $DataDir | Out-Null
$env:TYPECOUNT_SOAK_DIR = $DataDir
$stdout = Join-Path $OutRoot "run.stdout.log"
$stderr = Join-Path $OutRoot "run.stderr.log"
$progress = Join-Path $OutRoot "progress.json"
$finalJson = Join-Path $OutRoot "final.json"

$argList = @(
    "tests\soak_test.py",
    "--minutes", "$Minutes",
    "--kps", "$Kps",
    "--progress-json", $progress,
    "--final-json", $finalJson,
    "--run-id", $RunId
)
Log ("starting: " + $Py + " " + ($argList -join " "))
$t0 = Get-Date
$startEpoch = [int][DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
$proc = Start-Process -FilePath $Py -ArgumentList $argList -WorkingDirectory $Repo `
    -WindowStyle Hidden -PassThru -RedirectStandardOutput $stdout -RedirectStandardError $stderr

$runJson = [ordered]@{
    run_id = $RunId; target_pid = $proc.Id; launcher_pid = $PID
    start = $t0.ToString("yyyy-MM-ddTHH:mm:ss"); minutes = $Minutes; kps = $Kps
    data_dir = $DataDir; cmdline = "$Py $($argList -join ' ')"
    launcher_parent = (Get-CimInstance Win32_Process -Filter "ProcessId=$PID" -ErrorAction SilentlyContinue).ParentProcessId
    target_parent = (Get-CimInstance Win32_Process -Filter "ProcessId=$($proc.Id)" -ErrorAction SilentlyContinue).ParentProcessId
    host = "TaskScheduler"
}
($runJson | ConvertTo-Json -Depth 4) | Set-Content -Path (Join-Path $OutRoot "run.json") -Encoding utf8
Log "soak pid=$($proc.Id) target_parent=$($runJson.target_parent)"

if (-not $SkipObserver) {
    $obsArgs = @(
        "tests\soak_r2\observer.py",
        "--target-pid", "$($proc.Id)",
        "--run-id", $RunId,
        "--csv", $Csv,
        "--events", $Events,
        "--heartbeat", (Join-Path $OutRoot "observer.heartbeat"),
        "--interval", "$ObserverIntervalSeconds", "--start-epoch", "$startEpoch",
        "--stats", (Join-Path $DataDir "stats.json")
    )
    $obs = Start-Process -FilePath $Py -ArgumentList $obsArgs -WorkingDirectory $Repo `
        -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $OutRoot "observer.stdout.log") `
        -RedirectStandardError (Join-Path $OutRoot "observer.stderr.log")
    Log "observer pid=$($obs.Id)"
}

# ---------- 等它结束，同时心跳 ----------
$lastHb = Get-Date
while (-not $proc.HasExited) {
    if (((Get-Date) - $lastHb).TotalSeconds -ge 20) {
        Write-Heartbeat "running" $proc.Id $RunId
        $lastHb = Get-Date
    }
    Start-Sleep -Milliseconds 700
}
$proc.WaitForExit()
$code = $proc.ExitCode
$ev = Join-Path $OutRoot "events.jsonl"
if ($null -eq $code) {
    # Start-Process + 重定向在 PS 5.1 下常拿不到 ExitCode，等 observer 收尸后读它的记录
    for ($i = 0; $i -lt 60; $i++) {
        Start-Sleep -Seconds 1
        if (Test-Path -LiteralPath $ev) {
            $hit = Get-Content -LiteralPath $ev | Where-Object { $_ -like '*"event": "EXIT"*' } | Select-Object -Last 1
            if ($hit) {
                try { $code = [int](($hit | ConvertFrom-Json).exit_code); break } catch { }
            }
        }
    }
    Log "ExitCode 取自 observer 记录：$code"
}
if ($null -eq $code) { $code = 1; Log "拿不到退出码，按 1 处理（不可信，需人工看 observer 日志）" }
$t1 = Get-Date
$dur = ($t1 - $t0).TotalSeconds
$target = $Minutes * 60
$full = ($Minutes -ge 0.01) -and ($dur -ge ($target - 30))

$mapped = 0
if (-not $full) { $mapped = 10 }
if ($code -ne 0 -and $code -ne 10) { $mapped = 11 }

$exit = [ordered]@{
    run_id = $RunId; target_pid = $proc.Id; exit_code_raw = $code; exit_code_mapped = $mapped
    start = $t0.ToString("yyyy-MM-ddTHH:mm:ss"); end = $t1.ToString("yyyy-MM-ddTHH:mm:ss")
    duration_s = [math]::Round($dur, 1); planned_s = [math]::Round($target, 1)
    reached_full_hours = $full; reached_24h = ($dur -ge 86400 - 60)
}
($exit | ConvertTo-Json -Depth 4) | Set-Content -Path (Join-Path $OutRoot "exit.json") -Encoding utf8
Log ("soak exited raw=$code mapped=$mapped duration=$([math]::Round($dur,1))s full=$full")

# 收尾：等 observer 收尸（最多 90 秒）
Start-Sleep -Seconds 3
$obsLeft = Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like '*soak_r2\observer.py*' }
if ($obsLeft) {
    Log "observer 仍在运行，等待收尸"
    Start-Sleep -Seconds 60
    $obsLeft = Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -like '*soak_r2\observer.py*' }
    if ($obsLeft) { Log "observer 未退出：$($obsLeft.ProcessId -join ',')" } else { Log "observer 已退出" }
} else { Log "observer 已退出" }

Write-Heartbeat "finished" $proc.Id $RunId
Log "===== launcher end ====="
exit $mapped
