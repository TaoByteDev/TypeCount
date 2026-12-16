# -*- coding: utf-8 -*-
<# 第二轮长跑看门狗（v2）。

只在一种情况下重启：launcher 心跳陈旧 + launcher 进程不在 + 没有属于"当前 run_id"的干净 exit.json
                    + 没有残留的 soak_test.py 在跑 + 任务本身不在 Running。

绝不重启：
 - stop.flag 存在（人工停）；
 - 当前 run_id 的 exit.json 映射退出码是 0/10/12/13/14/15；
 - 心跳 stage=finished；
 - 还有 soak_test.py 活着（launcher 死了但被测进程没死，重启会造出两份计数）；
 - 已有 launcher 在跑（powershell.exe 或 pwsh.exe）；
 - 重启次数已满。

v2 修订：
 - 防重复实例同时识别 powershell.exe 和 pwsh.exe（宿主只有 5.1，原版只认 pwsh 会漏）；
 - exit.json 必须和当前 run_id 一致才作数（旧段落的 exit.json 不再误判为"已正常结束"）；
 - 心跳 pid 复用校验：pid 活着还要确认命令行真是 launcher.ps1；
 - -DryRun 只算决策不落副作用（供回归测试）。
#>
param(
    [double]$StaleMinutes = 15,
    [int]$MaxRestarts = 3,
    [string]$OutRoot = "",
    [string]$TaskName = '\TypeCount\TypeCountSoakR2',
    [switch]$DryRun
)

$ErrorActionPreference = "Continue"
$Repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
if (-not $OutRoot) { $OutRoot = Join-Path $Repo "docs\soak-r2" }
$LogPath = Join-Path $OutRoot "watchdog.log"
$Events = Join-Path $OutRoot "watchdog-events.jsonl"
$Heartbeat = Join-Path $OutRoot "launcher.heartbeat"
$ExitFile = Join-Path $OutRoot "exit.json"
$RunFile = Join-Path $OutRoot "run.json"
$StopFlag = Join-Path $OutRoot "stop.flag"
$Counter = Join-Path $OutRoot "restarts.json"

function Log($m) { Add-Content -Path $LogPath -Value ((Get-Date -Format "yyyy-MM-dd HH:mm:ss") + " " + $m) -Encoding utf8 }
function Emit($obj) {
    Add-Content -Path $Events -Value ($obj | ConvertTo-Json -Compress) -Encoding utf8
    Log ($obj | ConvertTo-Json -Compress)
}
function Read-Json($p) {
    if (-not (Test-Path -LiteralPath $p)) { return $null }
    try { return (Get-Content -LiteralPath $p -Raw | ConvertFrom-Json) } catch { return $null }
}
function LauncherProcs {
    Get-CimInstance Win32_Process -Filter "Name='powershell.exe' OR Name='pwsh.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -and $_.CommandLine -like '*soak_r2*launcher.ps1*' }
}
function SoakProcs {
    Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -and $_.CommandLine -like '*soak_test.py*' }
}

$now = Get-Date
$state = [ordered]@{ ts = $now.ToString("yyyy-MM-ddTHH:mm:ss"); attempt = 0; exit_code = $null;
                     run_id = ""; reason = ""; result = ""; next_run_id = ""; dry_run = [bool]$DryRun }

# 1) 人工停止优先
if (Test-Path -LiteralPath $StopFlag) {
    $state.reason = "human-stop"; $state.result = "skipped"
    Emit $state; exit 0
}

# 2) 当前 run_id：以心跳为准，其次 run.json
$hb = Read-Json $Heartbeat
$run = Read-Json $RunFile
$currentRunId = ""
if ($hb -and $hb.run_id) { $currentRunId = [string]$hb.run_id }
elseif ($run -and $run.run_id) { $currentRunId = [string]$run.run_id }
$state.run_id = $currentRunId

# 3) 心跳说已完成 → 正常收工，不重启
if ($hb -and $hb.stage -eq "finished") {
    $state.reason = "heartbeat-finished"; $state.result = "skipped"
    Emit $state; exit 0
}

# 4) 只认"当前 run_id"的 exit.json；旧段落的 exit.json 不算数
$ex = Read-Json $ExitFile
if ($ex) {
    $exRunId = [string]$ex.run_id
    $sameRun = ($currentRunId -eq "" -or $exRunId -eq $currentRunId)
    if ($sameRun) {
        $code = $null
        try { $code = [int]$ex.exit_code_mapped } catch { $code = $null }
        if ($null -ne $code) {
            $state.exit_code = $code
            if ($code -in @(0, 10, 20, 12, 13, 14, 15)) {
                # 20 = launcher 映射的「核心通过但有项无法验证」，是终态，不重启
                $state.reason = $(if ($code -in @(0, 10)) { "clean-exit" } elseif ($code -eq 20) { "unverified-exit" } else { "fatal-condition-$code" })
                $state.result = "skipped"
                Emit $state; exit 0
            }
        }
    } else {
        $state.reason = "stale-exit-json-ignored"
        Log ("忽略旧 exit.json：exit.run_id=$exRunId heartbeat.run_id=$currentRunId")
    }
}

# 5) 重启次数
$cnt = 0
$history = @()
$cntObj = Read-Json $Counter
if ($cntObj) {
    try { $cnt = [int]$cntObj.count } catch { $cnt = 0 }
    if ($cntObj.history) { $history = @($cntObj.history) }
}
if ($cnt -ge $MaxRestarts) {
    $state.attempt = $cnt; $state.reason = "max-restarts-reached"; $state.result = "giveup"
    Emit $state
    if (-not $DryRun) {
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
    }
    exit 0
}

# 6) 心跳新鲜度 + launcher 存活（pid 复用校验）
$stale = $true
$ageMin = $null
if ($hb -and $hb.epoch) {
    $ageMin = [math]::Round((([DateTimeOffset]::UtcNow.ToUnixTimeSeconds() - [double]$hb.epoch) / 60.0), 1)
    $stale = ($ageMin -gt $StaleMinutes)
}
$launcherAlive = $false
if ($hb -and $hb.pid) {
    $p = Get-Process -Id ([int]$hb.pid) -ErrorAction SilentlyContinue
    if ($p) {
        $ci = Get-CimInstance Win32_Process -Filter "ProcessId=$([int]$hb.pid)" -ErrorAction SilentlyContinue
        if ($ci -and $ci.CommandLine -and $ci.CommandLine -like '*soak_r2*launcher.ps1*') { $launcherAlive = $true }
    }
}

if (-not $stale -and $launcherAlive) {
    $state.reason = "healthy"; $state.result = "no-action"
    Emit $state; exit 0
}

# 7) launcher 死了但被测进程还活着：不重启（否则两份计数/两份数据）
$soakLeft = SoakProcs
if ($soakLeft) {
    $state.reason = "orphan-soak-alive"; $state.result = "skipped"
    Log ("soak_test.py 仍在运行：" + ($soakLeft.ProcessId -join ','))
    Emit $state; exit 0
}

# 8) 防重入：任何 powershell.exe / pwsh.exe 里的 launcher 都算
$dup = LauncherProcs
if ($dup) {
    $state.reason = "launcher-already-running"; $state.result = "refused-duplicate"
    Emit $state; exit 0
}

# 9) 任务自己正在 Running 也不动
if (-not $DryRun) {
    try {
        $tp = Split-Path -Parent $TaskName
        if (-not $tp) { $tp = "\" }
        if (-not $tp.EndsWith("\")) { $tp = $tp + "\" }
        $tn = Split-Path -Leaf $TaskName
        $ti = Get-ScheduledTaskInfo -TaskPath $tp -TaskName $tn -ErrorAction Stop
        if ($ti -and $ti.LastTaskResult -eq 267009) {
            $state.reason = "task-still-running"; $state.result = "skipped"
            Emit $state; exit 0
        }
    } catch { }
}

# 10) 重启
$state.reason = "heartbeat-stale-launcher-missing"
$state.exit_code = $null
if ($DryRun) {
    $state.result = "dry-run-restart"
    Emit $state; exit 0
}

$cnt++
$state.attempt = $cnt
$state.ts = (Get-Date -Format "yyyy-MM-ddTHH:mm:ss")
$state.next_run_id = "r2-wd$cnt-" + (Get-Date -Format "yyyyMMdd-HHmmss")
$out = schtasks /Run /TN $TaskName 2>&1
$ok = ($LASTEXITCODE -eq 0)
$state.result = $(if ($ok) { "restarted" } else { "failed" })
$history = @($history) + @([ordered]@{
    attempt = $cnt; ts = $state.ts; prev_run_id = $currentRunId; next_run_id = $state.next_run_id
    exit_code = $state.exit_code; reason = $state.reason; result = $state.result })
[ordered]@{ count = $cnt; last = $state.ts; history = $history } | ConvertTo-Json -Depth 5 |
    Set-Content -LiteralPath $Counter -Encoding utf8
Emit $state
if (-not $ok) { Log ("schtasks 失败：" + ($out -join " ")) }
exit 0