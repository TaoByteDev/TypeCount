# TypeCount 打包工具公共库：带超时的子进程执行
# 被 build.ps1 与 verify.ps1 dot-source。单独成文件是为了能被测试直接调用。
#
# 设计要点：
#   1) 一定有超时；超时就杀**整棵进程树**，不留子进程（Inno 安装器会派生进程）。
#   2) 超时和普通失败必须能分开：TimedOut 单独一个字段；超时情况下
#      ExitCode 为 $null（不是 0，也不是猜出来的码）。
#   3) 退出码原样返回，不吞、不改写。
#   4) 输出走临时文件而不是异步事件回调——事件回调在无 Runspace 的线程池
#      线程里会抛 "no Runspace available"，早期版本踩过这个坑。

function Quote-Arg {
    param([string]$Value)
    if ($null -eq $Value) { return '""' }
    if ($Value -eq "") { return '""' }
    if ($Value -notmatch '[\s"]') { return $Value }
    $v = $Value
    if ($v.EndsWith('\')) { $v = $v + '\' }
    $v = $v.Replace('"', '\"')
    return '"' + $v + '"'
}
function Stop-ProcessTree {
    param([int]$ProcessId, [int]$WaitMs = 10000)
    try {
        $tk = Start-Process -FilePath "$env:SystemRoot\System32\taskkill.exe" `
            -ArgumentList @("/T", "/F", "/PID", "$ProcessId") `
            -PassThru -WindowStyle Hidden
        [void]$tk.WaitForExit(5000)
    } catch { }
    try {
        $proc = Get-Process -Id $ProcessId -ErrorAction SilentlyContinue
        if ($proc) { $proc.Kill(); [void]$proc.WaitForExit($WaitMs) }
    } catch { }
    $deadline = [DateTime]::UtcNow.AddMilliseconds($WaitMs)
    while ([DateTime]::UtcNow -lt $deadline) {
        if (-not (Get-Process -Id $ProcessId -ErrorAction SilentlyContinue)) { return $true }
        Start-Sleep -Milliseconds 100
    }
    return -not [bool](Get-Process -Id $ProcessId -ErrorAction SilentlyContinue)
}

function Invoke-Child {
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [string[]]$Arguments = @(),
        [int]$TimeoutSec = 180
    )
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $outFile = [System.IO.Path]::GetTempFileName()
    $errFile = [System.IO.Path]::GetTempFileName()
    $p = $null
    try {
        $argStr = (@($Arguments | ForEach-Object { Quote-Arg $_ }) -join " ")
        $p = Start-Process -FilePath $FilePath -ArgumentList $argStr -PassThru `
            -WindowStyle Hidden -RedirectStandardOutput $outFile -RedirectStandardError $errFile
        $ms = [Math]::Max(1, $TimeoutSec) * 1000
        $finished = $p.WaitForExit($ms)
        $timedOut = -not $finished
        $exitCode = $null
        $reaped = $true
        if ($timedOut) {
            $reaped = Stop-ProcessTree -ProcessId $p.Id
            try { [void]$p.WaitForExit(5000) } catch { }
            try { if (-not $p.HasExited) { $p.Kill() } } catch { }
        } else {
            $exitCode = $p.ExitCode
        }
        $sw.Stop()
        $out = ""
        $err = ""
        try { $out = [System.IO.File]::ReadAllText($outFile) } catch { }
        try { $err = [System.IO.File]::ReadAllText($errFile) } catch { }
        return [pscustomobject]@{
            ExitCode       = $exitCode
            TimedOut       = $timedOut
            Reaped         = $reaped
            ElapsedSeconds = [Math]::Round($sw.Elapsed.TotalSeconds, 2)
            Output         = $out
            Error          = $err
        }
    } finally {
        try { if ($p -and -not $p.HasExited) { $p.Kill() } } catch { }
        try { Remove-Item -LiteralPath $outFile, $errFile -Force -ErrorAction SilentlyContinue } catch { }
    }
}