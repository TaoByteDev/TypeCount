@echo off
setlocal
rem 只关 %LOCALAPPDATA%\TypeCount\daemon.pid 里记的那个进程。
rem 三重核对：pid 存在、进程名是 python/pythonw/typecount、命令行含 typecount；
rem pid 文件第二行有创建时间时再比一次创建时间，防止 pid 被系统复用后误杀别人。
powershell -NoProfile -ExecutionPolicy Bypass -Command "$pf=Join-Path $env:LOCALAPPDATA 'TypeCount\daemon.pid'; if(-not(Test-Path $pf)){Write-Host '没有在跑：找不到 pid 文件';exit 0}; $lines=@(Get-Content $pf | Where-Object { $_.Trim() -ne '' }); $id=0; if($lines.Count -lt 1 -or -not [int]::TryParse($lines[0].Trim(),[ref]$id) -or $id -le 0){Write-Host 'pid 文件内容无效，没有动任何进程';exit 0}; $p=Get-CimInstance Win32_Process -Filter ('ProcessId=' + $id) -ErrorAction SilentlyContinue; if(-not $p){Write-Host ('pid ' + $id + ' 已经退出');exit 0}; if($p.Name -notmatch '^(python|pythonw|typecount)\.exe$'){Write-Host ('pid ' + $id + ' 现在是 ' + $p.Name + '，不是统计进程，没有动');exit 0}; if($p.CommandLine -and $p.CommandLine -notlike '*typecount*'){Write-Host '命令行对不上，没有动';exit 0}; if($lines.Count -ge 2){$want=0L; if([long]::TryParse($lines[1].Trim(),[ref]$want) -and $want -gt 0){$got=[long]((([datetime]$p.CreationDate).ToUniversalTime() - [datetime]::new(1970,1,1,0,0,0,[System.DateTimeKind]::Utc)).TotalSeconds); if([math]::Abs($got-$want) -gt 2){Write-Host '创建时间对不上，pid 已被复用，没有动';exit 0}}}; Stop-Process -Id $id -Force; Remove-Item $pf -Force -ErrorAction SilentlyContinue; Write-Host ('已停止统计：pid ' + $id)"
ping -n 4 127.0.0.1 >nul
