# -*- coding: utf-8 -*-
<# 第二轮长跑看门狗。

只在一种情况下重启：launcher 心跳陈旧 + launcher 进程不在 + 没有干净的 exit.json。
绝不重启的情况：stop.flag 存在（人工停）、exit.json 的映射退出码是 0 或 10（跑满/正常结束）、
                 12/13/14/15（实例冲突/磁盘/目录/预检问题）、重启次数已满。

每次判断都写 watchdog-events.jsonl：时间、第几次、退出码、原因、结果。不隐藏重启。
#>
param(
    [double]$StaleMinutes = 15,
    [int]$MaxRestarts = 3,
    [string]$OutRoot = "",
    [string]$TaskName = '\TypeCount\TypeCountSoakR2'
)

$ErrorActionPreference = "Continue"
$Repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
if (-not $OutRoot) { $OutRoot = Join-Path $Repo "docs\soak-r2" }
$LogPath = Join-Path $OutRoot "watchdog.log"
$Events = Join-Path $OutRoot "watchdog-events.jsonl"
$Heartbeat = Join-Path $OutRoot "launcher.heartbeat"
$ExitFile = Join-Path $OutRoot "exit.json"
$StopFlag = Join-Path $OutRoot "stop.flag"
$Counter = Join-Path $OutRoot "restarts.json"

function Log($m) { Add-Content -Path $LogPath -Value ((Get-Date -Format "yyyy-MM-dd HH:mm:ss") + " " + $m) -Encoding utf8 }
function Emit($obj) {
    Add-Content -Path $Events -Value ($obj | ConvertTo-Json -Compress) -Encoding utf8
    Log ($obj | ConvertTo-Json -Compress)
}

$now = Get-Date
$state = [ordered]@{ ts = $now.ToString("yyyy-MM-ddTHH:mm:ss"); attempt = 0; exit_code = $null;
                     reason = ""; result = ""; next_run_id = "" }

# 1) 人工停止优先
if (Test-Path -LiteralPath $StopFlag) {
    $state.reason = "human-stop"; $state.result = "skipped"
    Emit $state; exit 0
}

# 2) 干净退出优先
if (Test-Path -LiteralPath $ExitFile) {
    try { $ex = Get-Content -LiteralPath $ExitFile -Raw | ConvertFrom-Json } catch { $ex = $null }
    if ($ex) {
        $code = [int]$ex.exit_code_mapped
        $state.exit_code = $code
        if ($code -in @(0, 10, 12, 13, 14, 15)) {
            $state.reason = if ($code -in @(0, 10)) { "clean-exit" } else { "fatal-condition-$code" }
            $state.result = "skipped"
            Emit $state; exit 0
        }
    }
}

# 3) 重启次数
$cnt = 0
if (Test-Path -LiteralPath $Counter) {
    try { $cnt = [int](Get-Content -LiteralPath $Counter -Raw | ConvertFrom-Json).count } catch { $cnt = 0 }
}
if ($cnt -ge $MaxRestarts) {
    $state.attempt = $cnt; $state.reason = "max-restarts-reached"; $state.result = "giveup"
    Emit $state
    Set-Content -LiteralPath (Join-Path $OutRoot "watchdog-giveup.md") -Encoding utf8 -Value @"
# Watchdog 放弃自动恢复

- 时间：$($state.ts)
- 已重启次数：$cnt / $MaxRestarts
- 结论：不再自动重启，等人工处理。请检查 docs\soak-r2\ 下的 launcher.log / run.stderr.log / events.jsonl。
"@
    foreach ($t in @("\TypeCount\TypeCountSoakR2", "\TypeCount\TypeCountSoakR2Watchdog")) {
        schtasks /Change /TN $t /DISABLE 2>&1 | Out-Null
    }
    Log "两个任务已禁用，等待人工"
    exit 0
}

# 4) 心跳判断
$hb = $null
if (Test-Path -LiteralPath $Heartbeat) {
    try { $hb = Get-Content -LiteralPath $Heartbeat -Raw | ConvertFrom-Json } catch { $hb = $null }
}
$stale = $true
$ageMin = $null
if ($hb -and $hb.epoch) {
    $ageMin = [math]::Round(($now - [datetime]'1970-01-01').TotalSeconds - [double]$hb.epoch, 1) / 60
    $ageMin = [math]::Round((([DateTimeOffset]::UtcNow.ToUnixTimeSeconds() - [double]$hb.epoch) / 60.0), 1)
    $stale = ($ageMin -gt $StaleMinutes)
}
$launcherAlive = $false
if ($hb -and $hb.pid) {
    $launcherAlive = [bool](Get-Process -Id ([int]$hb.pid) -ErrorAction SilentlyContinue)
}

$state.reason = if ($stale) { "heartbeat-stale" } else { "healthy" }
$state.exit_code = $null
if (-not $stale -or $launcherAlive) {
    $state.result = "no-action"
    Emit $state; exit 0
}

# 5) 防重入：已有 launcher 在跑就跳过
$dup = Get-CimInstance Win32_Process -Filter "Name='pwsh.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like '*soak_r2\launcher.ps1*' }
if ($dup) {
    $state.result = "refused-duplicate"
    $state.reason = "launcher-already-running"
    Emit $state; exit 0
}

# 6) 重启
$cnt++
[ordered]@{ count = $cnt; last = $state.ts } | ConvertTo-Json | Set-Content -LiteralPath $Counter -Encoding utf8
$state.attempt = $cnt
$state.next_run_id = "r2-wd$cnt-" + (Get-Date -Format "yyyyMMdd-HHmmss")
$out = schtasks /Run /TN $TaskName 2>&1
$ok = ($LASTEXITCODE -eq 0)
$state.result = if ($ok) { "restarted" } else { "failed" }
Emit $state
if (-not $ok) { Log ("schtasks 失败：" + ($out -join " ")) }
exit 0
