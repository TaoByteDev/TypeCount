@echo off
setlocal
rem 不用"按进程名全杀"或"按命令行模糊匹配"这种粗暴手段。
rem 只认 %LOCALAPPDATA%\TypeCount\daemon.pid 里记的那个 pid，
rem 并且必须同时满足两条：进程名是 python/pythonw，命令行里有 typecount.py。
powershell -NoProfile -ExecutionPolicy Bypass -Command "$pf = Join-Path $env:LOCALAPPDATA 'TypeCount\daemon.pid'; if (-not (Test-Path $pf)) { Write-Host '没在运行，找不到 pid 文件'; exit 0 }; $id = 0; [void][int]::TryParse((Get-Content $pf -Raw).Trim(), [ref]$id); if ($id -le 0) { Write-Host 'pid 文件内容无效，没动任何进程'; exit 0 }; $p = Get-CimInstance Win32_Process -Filter ('ProcessId=' + $id) -ErrorAction SilentlyContinue; if (-not $p) { Write-Host ('pid ' + $id + ' 已经不在了'); exit 0 }; if ($p.Name -notmatch '^pythonw?\.exe$') { Write-Host ('pid ' + $id + ' 现在是 ' + $p.Name + '，不是统计进程，没动'); exit 0 }; if ($p.CommandLine -notlike '*typecount.py*') { Write-Host '命令行对不上，没动'; exit 0 }; Stop-Process -Id $id -Force; Remove-Item $pf -Force -ErrorAction SilentlyContinue; Write-Host ('已停止统计，pid ' + $id)"
ping -n 4 127.0.0.1 >nul