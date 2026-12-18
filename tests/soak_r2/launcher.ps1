# -*- coding: utf-8 -*-
<# 第二轮长跑启动器（由 Windows 任务计划程序托管，不依附任何终端）。

v2 修订（针对独立审查）：
 - 默认 DataRoot 改成仓库旁边的持久目录，不再落在 %TEMP%，与"禁止 Temp"预检规则一致
 - 新一段启动前把上一段证据归档到 OutRoot\history\<run_id>，不再互相覆盖
 - 退出码双通道核对：内核 GetExitCodeProcess + observer 的 EXIT 事件（按 run_id 匹配）
 - 心跳带磁盘余量，低于 1GB 时写警告

参数：
  -RunIdBase r2-real            必填，实际 run_id 再拼启动时刻
  -Minutes 1440                 跑多久（分钟）
  -Kps 5                        注入速率
  -OutRoot                      证据目录，默认 <repo>\docs\soak-r2
  -DataRoot                     数据根，默认 <repo 上一级>\soak-data（持久目录，非 Temp）
  -ArchiveOnly                  只归档上一段证据后退出（测试用）
  -SelfCheckOnly                只做预检，不起进程
  -AllowLowDisk                 仅机制验证用：磁盘不足时允许启动，但预检记 waived

退出码：0 跑满；10 未跑满；11 进程异常退出；12 单实例冲突；13 磁盘不足；
        14 数据目录不可写/不合规；15 预检失败
#>
param(
    [Parameter(Mandatory = $true)][string]$RunIdBase,
    [double]$Minutes = 1440,
    [double]$Kps = 5,
    [string]$OutRoot = "",
    [string]$DataRoot = "",
    [string]$CampaignId = "",
    [switch]$SkipObserver,
    [switch]$SelfCheckOnly,
    [switch]$ArchiveOnly,
    [switch]$AllowLowDisk,
    [string]$HeartbeatIntervalSeconds = "20",
    [double]$ObserverIntervalSeconds = 300
)

$ErrorActionPreference = "Continue"
$Repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
# 解释器探测（可移植）：不写死某台机器的用户目录，否则换机器/换账号就靠兜底。
# 顺序：显式环境变量 -> 当前用户安装的 Python 3.13 -> 全机安装 -> PATH 上的 python.exe
# 注意：WindowsApps 下的 0 字节 App 别名不能当解释器，必须排除。
function Resolve-TcPython {
    $cands = @()
    if ($env:TYPECOUNT_PYTHON) { $cands += $env:TYPECOUNT_PYTHON }
    if ($env:LOCALAPPDATA) { $cands += (Join-Path $env:LOCALAPPDATA "Programs\Python\Python313\python.exe") }
    $cands += "C:\Program Files\Python313\python.exe"
    foreach ($c in $cands) {
        if ($c -and (Test-Path -LiteralPath $c)) {
            $fi = Get-Item -LiteralPath $c -ErrorAction SilentlyContinue
            if ($fi -and $fi.Length -gt 0) { return $fi.FullName }
        }
    }
    $cmd = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($cmd) {
        foreach ($s in @($cmd.Source)) {
            if ($s -and (Test-Path -LiteralPath $s)) {
                $fi = Get-Item -LiteralPath $s -ErrorAction SilentlyContinue
                if ($fi -and $fi.Length -gt 0) { return $fi.FullName }
            }
        }
    }
    return $null
}
$Py = Resolve-TcPython
if (-not $Py) { Write-Error "找不到可用的 python.exe（可用环境变量 TYPECOUNT_PYTHON 指定）"; exit 15 }
if (-not $OutRoot) { $OutRoot = Join-Path $Repo "docs\soak-r2" }
# 默认数据根：与仓库同级（仓库在 D:\TypeCountSoak\repo 时就是 D:\TypeCountSoak\soak-data）
# 不放 %TEMP%：系统存储感知会在低磁盘时清理临时目录，长跑数据会被清掉。
if (-not $DataRoot) { $DataRoot = Join-Path (Split-Path -Parent $Repo) "soak-data" }
# 测试批次标识：同一批次的所有分段（含 watchdog 拉起的重启段）共用，供 verify 分组
if (-not $CampaignId) { $CampaignId = $RunIdBase }

New-Item -ItemType Directory -Force -Path $OutRoot | Out-Null
$LogPath = Join-Path $OutRoot "launcher.log"
$Heartbeat = Join-Path $OutRoot "launcher.heartbeat"

function Log($msg) {
    $line = (Get-Date -Format "yyyy-MM-dd HH:mm:ss") + " " + $msg
    Add-Content -Path $LogPath -Value $line -Encoding utf8
    Write-Output $line
}

function Write-Heartbeat($stage, $pid_, $runId, $freeGB) {
    $obj = [ordered]@{
        ts = (Get-Date -Format "yyyy-MM-ddTHH:mm:ss")
        epoch = [int][DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
        pid = $PID; stage = $stage; target_pid = $pid_; run_id = $runId
        campaign_id = $CampaignId
        data_root = $DataRoot; disk_free_gb = $freeGB
    }
    $tmp = "$Heartbeat.tmp"
    ($obj | ConvertTo-Json -Compress) | Set-Content -Path $tmp -Encoding utf8
    Move-Item -Force -LiteralPath $tmp -Destination $Heartbeat
}

# 数据目录策略：绝对路径、不能含 Temp/tmp 段、不能是老的 tc_soak 目录、不能落在仓库里
function Get-DataRootProblem($root) {
    if (-not $root) { return "empty" }
    if (-not [System.IO.Path]::IsPathRooted($root)) { return "relative" }
    if ($root -match '[\\/](Temp|tmp)([\\/]|$)') { return "temp-dir" }
    if ($root -match '[\\/](tc_soak|tc_soak24)([\\/]|$)') { return "legacy-soak-dir" }
    $repoNorm = $Repo.TrimEnd('\')
    if ($root.TrimEnd('\') -ieq $repoNorm) { return "equals-repo" }
    if ($root.StartsWith($repoNorm + '\', [StringComparison]::OrdinalIgnoreCase)) { return "inside-repo" }
    return ""
}

function Get-FreeGB($path) {
    $q = Split-Path -Qualifier $path
    if (-not $q) { return [double]-1 }
    try { return [math]::Round((Get-PSDrive ($q.TrimEnd(':'))).Free / 1GB, 2) } catch { return [double]-1 }
}

# 把上一段证据整体挪到 history\<run_id>，避免新一段覆盖旧一段的 exit.json 等
function Archive-PreviousSegment {
    $runFile = Join-Path $OutRoot "run.json"
    if (-not (Test-Path -LiteralPath $runFile)) { return $null }
    $prev = $null
    try { $prev = Get-Content -LiteralPath $runFile -Raw | ConvertFrom-Json } catch { $prev = $null }
    $prevId = $null
    if ($prev) { $prevId = [string]$prev.run_id }
    if (-not $prevId) { $prevId = "unknown-" + (Get-Date -Format "yyyyMMdd-HHmmss") }
    $dest = Join-Path (Join-Path $OutRoot "history") $prevId
    New-Item -ItemType Directory -Force -Path $dest | Out-Null
    $names = @("run.json", "exit.json", "progress.json", "final.json", "run.csv",
               "events.jsonl", "precheck.json", "isolation-before.json",
               "launcher.heartbeat", "observer.heartbeat",
               "run.stdout.log", "run.stderr.log",
               "observer.stdout.log", "observer.stderr.log")
    foreach ($n in $names) {
        $p = Join-Path $OutRoot $n
        if (Test-Path -LiteralPath $p) {
            Move-Item -LiteralPath $p -Destination (Join-Path $dest $n) -Force
        }
    }
    Log "previous segment archived -> $dest"
    return $dest
}

$RunId = $RunIdBase + "-" + (Get-Date -Format "yyyyMMdd-HHmmss")
$DataDir = Join-Path $DataRoot ("run-" + (Get-Date -Format "yyyyMMdd-HHmmss"))
$Csv = Join-Path $OutRoot "run.csv"
$Events = Join-Path $OutRoot "events.jsonl"

Log "===== launcher start run_id=$RunId ====="
Log "repo=$Repo python=$Py minutes=$Minutes kps=$Kps data_root=$DataRoot out_root=$OutRoot"

if ($ArchiveOnly) {
    $d = Archive-PreviousSegment
    if ($d) { exit 0 } else { Log "没有上一段可归档"; exit 0 }
}

# ---------- 预检 ----------
$pre = [ordered]@{ run_id = $RunId; campaign_id = $CampaignId; ts = (Get-Date -Format "yyyy-MM-ddTHH:mm:ss"); checks = @() }
$fail = @()

$drProblem = Get-DataRootProblem $DataRoot
$drOk = ($drProblem -eq "")
$pre.checks += [ordered]@{ name = "dataroot_policy"; value = $DataRoot; problem = $drProblem; pass = $drOk }
if (-not $drOk) { $fail += "dataroot-invalid($drProblem)" }

$freeGB = Get-FreeGB $DataRoot
$diskPass = ($freeGB -ge 2)
$pre.checks += [ordered]@{ name = "disk_free_gb"; value = $freeGB; drive = (Split-Path -Qualifier $DataRoot); pass = $diskPass; waived = ($AllowLowDisk -and -not $diskPass) }
if (-not $diskPass -and -not $AllowLowDisk) { $fail += "disk_free_gb=$freeGB < 2" }
if (-not $diskPass -and $AllowLowDisk) { Log "WARNING: 数据盘 ${freeGB}GB < 2GB，按 -AllowLowDisk 豁免（仅限机制验证，不可用于 24h 准入）" }

$prefixOk = $DataDir.StartsWith($DataRoot.TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase)
$pre.checks += [ordered]@{ name = "datadir_under_root"; value = $DataDir; root = $DataRoot; pass = $prefixOk }
if (-not $prefixOk) { $fail += "datadir-not-under-dataroot" }

$forbidden = @("tc_soak", "tc_soak24")
foreach ($f in $forbidden) {
    $hit = $DataDir -match "[\\/]$f([\\/]|$)"
    $pre.checks += [ordered]@{ name = "not_touching_$f"; value = $DataDir; pass = (-not $hit) }
    if ($hit) { $fail += "touching-$f" }
}

$existed = Test-Path -LiteralPath $DataDir
$pre.checks += [ordered]@{ name = "datadir_new"; value = $DataDir; pass = (-not $existed) }
if ($existed) { $fail += "datadir-exists" }

# 旧数据隔离快照（只读；旧目录可能已被系统清理，缺失也照实记录）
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
    Write-Heartbeat "precheck-failed" 0 $RunId $freeGB
    if ($SelfCheckOnly) { exit 15 }
    $code = 15
    if ($fail -match "disk_free") { $code = 13 }
    if ($fail -match "dataroot-invalid") { $code = 14 }
    exit $code
}
Log "precheck ok (disk=${freeGB}GB on $(Split-Path -Qualifier $DataRoot))"

if ($SelfCheckOnly) {
    Log "self-check only, not starting anything"
    exit 0
}

# 新一段开跑前，先把上一段证据归档（避免 exit.json / run.csv 被覆盖）
Archive-PreviousSegment | Out-Null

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

# 进程句柄必须当场抓住：进程退出之后再读 $proc.Handle 会变成 null，
# 那样内核退出码通道就永久失效，只剩 observer 单通道（实测踩过）。
$procHandle = $null
try { $procHandle = $proc.Handle } catch { Log ("抓取进程句柄失败：" + $_.Exception.Message) }

$runJson = [ordered]@{
    run_id = $RunId; campaign_id = $CampaignId; target_pid = $proc.Id; launcher_pid = $PID
    start = $t0.ToString("yyyy-MM-ddTHH:mm:ss"); minutes = $Minutes; kps = $Kps
    data_dir = $DataDir; data_root = $DataRoot
    cmdline = "$Py $($argList -join ' ')"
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

# ---------- 等它结束，同时心跳（带磁盘余量） ----------
$lastHb = Get-Date
$warnedLow = $false
while (-not $proc.HasExited) {
    if (((Get-Date) - $lastHb).TotalSeconds -ge [double]$HeartbeatIntervalSeconds) {
        $free = Get-FreeGB $DataRoot
        Write-Heartbeat "running" $proc.Id $RunId $free
        if ($free -ge 0 -and $free -lt 1 -and -not $warnedLow) {
            Log "WARNING: 数据盘可用 ${free}GB < 1GB，继续跑但请尽快处理"
            $warnedLow = $true
        }
        $lastHb = Get-Date
    }
    Start-Sleep -Milliseconds 700
}
$proc.WaitForExit()

# 退出码双通道：内核 GetExitCodeProcess 优先，observer 的 EXIT 事件做交叉核对
$probe = @'
using System;
using System.Runtime.InteropServices;
public static class TCExitProbe {
    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool GetExitCodeProcess(IntPtr hProcess, out uint lpExitCode);
    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern IntPtr OpenProcess(uint dwDesiredAccess, bool bInheritHandle, int dwProcessId);
    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool CloseHandle(IntPtr hObject);
}
'@
# 退出码原始值是 DWORD（0..4294967295）。被强杀（TerminateProcess）或异常崩溃时常见
# 0xFFFFFFFF，直接 [int] 会抛「值对 Int32 太大」，两个通道会一起被打掉，最后退化成
# fallback=1 / consistent=false（实测踩过：3 分钟分段被 kill 后 kernel/observer 都空）。
# 统一按有符号 32 位解释，两个通道用同一口径，才能真的交叉核对。
function ConvertTo-TcSignedCode($raw) {
    $u = [int64]$raw
    if ($u -gt 2147483647) { return [int]($u - 4294967296) }
    return [int]$u
}

$kernelCode = $null
$hUse = $procHandle
$hOpened = $false
try {
    if (-not ("TCExitProbe" -as [type])) { Add-Type -TypeDefinition $probe -ErrorAction Stop }
    if (-not $hUse -or $hUse -eq [IntPtr]::Zero) {
        # 句柄当场没抓到时的兜底：按 PID 重新开一个（PROCESS_QUERY_LIMITED_INFORMATION=0x1000）
        $hUse = [TCExitProbe]::OpenProcess(0x1000, $false, [int]$proc.Id)
        $hOpened = $true
    }
    if ($hUse -and $hUse -ne [IntPtr]::Zero) {
        $codeBox = [uint32]0
        if ([TCExitProbe]::GetExitCodeProcess($hUse, [ref]$codeBox)) { $kernelCode = ConvertTo-TcSignedCode $codeBox }
        else { Log ("GetExitCodeProcess 返回失败，LastError=" + [Runtime.InteropServices.Marshal]::GetLastWin32Error()) }
    } else {
        Log "拿不到进程句柄（Process.Handle 为空且 OpenProcess 失败），内核退出码通道不可用"
    }
} catch { Log ("GetExitCodeProcess 失败：" + $_.Exception.Message) }
finally {
    if ($hOpened -and $hUse -and $hUse -ne [IntPtr]::Zero) {
        try { [void][TCExitProbe]::CloseHandle($hUse) } catch { }
    }
}

$obsCode = $null
$ev = Join-Path $OutRoot "events.jsonl"
if (Test-Path -LiteralPath $ev) {
    for ($i = 0; $i -lt 90; $i++) {
        $hits = Get-Content -LiteralPath $ev -ErrorAction SilentlyContinue |
            Where-Object { $_ -like '*"event": "EXIT"*' -and $_ -like "*$RunId*" }
        if ($hits) {
            $last = $hits | Select-Object -Last 1
            # observer 写的是原始 DWORD（强杀时是 4294967295），必须和内核通道同一口径
            try { $obsCode = ConvertTo-TcSignedCode ([int64](($last | ConvertFrom-Json).exit_code)) } catch { }
            if ($null -ne $obsCode) { break }
        }
        Start-Sleep -Seconds 1
    }
}

# 双通道核对：只有两个通道都有值、且相等，才算"一致"。
# 单通道（例如内核句柄拿不到）不能自证一致——那只是没办法交叉核对，必须显式记成 false。
$channels = 0
if ($null -ne $kernelCode) { $channels++ }
if ($null -ne $obsCode) { $channels++ }
$consistent = $true
if ($channels -lt 2) {
    $consistent = $false
    Log "退出码只有 $channels 个通道有值（kernel=$kernelCode observer=$obsCode），单通道无法交叉核对"
}
if ($null -ne $kernelCode -and $null -ne $obsCode -and $kernelCode -ne $obsCode) {
    $consistent = $false
    Log "退出码不一致：kernel=$kernelCode observer=$obsCode（按 kernel 记，标记 inconsistent）"
}
$code = $kernelCode
$source = "kernel"
if ($null -eq $code) { $code = $obsCode; $source = "observer" }
if ($null -eq $code) { $code = 1; $source = "fallback"; $consistent = $false; Log "拿不到退出码，按 1 处理（不可信，需人工看 observer 日志）" }

$t1 = Get-Date
$dur = ($t1 - $t0).TotalSeconds
$target = $Minutes * 60
$full = ($Minutes -ge 0.01) -and ($dur -ge ($target - 30))

$mapped = 0
if (-not $full) { $mapped = 10 }
if ($code -ne 0 -and $code -ne 10) { $mapped = 11 }
# R4.2：soak_test 现在有第三种结论。核心累计对得上、但每日分布或日志扫描核不了时，
# 它用退出码 2 + "RESULT: UNVERIFIED" 退出。这既不是通过，也不是崩溃，
# 所以单独映射成 20，避免被 watchdog 当成异常去重启。
if ($code -eq 2) { $mapped = 20 }

# 时钟分叉检测：虚拟机被挂起或拍快照时 guest 会被 stun，进程的单调时钟停住、
# 墙上时间照走，两边就会分叉（实测一次 240s 的跑变成 354s）。这种分段不能当成
# 正常时长，必须留痕，否则报告里的"跑满 24 小时"是假的。
$gap = $null
$finalPath = Join-Path $OutRoot "final.json"
if (Test-Path -LiteralPath $finalPath) {
    try {
        $fj = [IO.File]::ReadAllText($finalPath) | ConvertFrom-Json
        if ($null -ne $fj.elapsed_s) { $gap = [math]::Round($dur - [double]$fj.elapsed_s, 1) }
    } catch { Log ("读 final.json 算时钟差失败：" + $_.Exception.Message) }
}
# 阈值 30 秒：launcher 自己的收尾开销（等 observer 收尸、写证据）实测就有 10~16 秒，
# 这不是 stun；真正的挂起/快照停顿是分钟级，30 秒能把两者分开。
if ($null -ne $gap -and [math]::Abs($gap) -gt 30) {
    Log ("WARNING: 墙上时长比进程单调时钟多 ${gap}s —— 虚拟机可能被挂起/快照 stun，这段时长与采样不可信")
}

$exit = [ordered]@{
    run_id = $RunId; campaign_id = $CampaignId; target_pid = $proc.Id
    exit_code_raw = $code; exit_code_kernel = $kernelCode; exit_code_observer = $obsCode
    exit_code_source = $source; exit_code_consistent = $consistent
    exit_code_channels = $channels
    exit_code_mapped = $mapped
    data_root = $DataRoot; data_dir = $DataDir
    start = $t0.ToString("yyyy-MM-ddTHH:mm:ss"); end = $t1.ToString("yyyy-MM-ddTHH:mm:ss")
    duration_s = [math]::Round($dur, 1); planned_s = [math]::Round($target, 1)
    reached_full_hours = $full; reached_24h = ($dur -ge 86400 - 60)
    clock_gap_s = $gap
}
($exit | ConvertTo-Json -Depth 4) | Set-Content -Path (Join-Path $OutRoot "exit.json") -Encoding utf8
Log ("soak exited raw=$code source=$source consistent=$consistent mapped=$mapped duration=$([math]::Round($dur,1))s full=$full")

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

Write-Heartbeat "finished" $proc.Id $RunId (Get-FreeGB $DataRoot)
Log "===== launcher end ====="
exit $mapped