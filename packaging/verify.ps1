# TypeCount 安装包验证脚本（候选版）
# 全程不注入键盘、不碰 8 小时长跑（pid 47108）的数据目录，只用 TYPECOUNT_DIR 隔离。
# 用法：pwsh -NoProfile -ExecutionPolicy Bypass -File packaging\verify.ps1

$ErrorActionPreference = "Stop"
$PSNativeCommandUseErrorActionPreference = $false   # icacls 非零退出不该中断整个验证
$root = Split-Path -Parent $PSScriptRoot
$setup = Join-Path $root "dist-installer\TypeCount_Setup.exe"
$work = $null      # 真正的值在下面按「本次运行唯一」生成（旧版固定 build_test 并整个删掉）
$script:runDir = $null
$script:outsideDir = $null
# v1.4.7 发行准备：报告名跟真实版本走，不再写死 v1.4.1（避免版本记录混乱）
$src = Get-Content (Join-Path $root "typecount.py") -Raw -Encoding utf8
if ($src -match '(?m)^VERSION = "([^"]+)"') { $ver = $Matches[1] } else { throw "读不到 VERSION（typecount.py）" }
$report = Join-Path $root ("docs\安装测试-v" + $ver + "-" + (Get-Date -Format "yyyyMMdd-HHmmss") + ".txt")

$script:results = @()
function Say($msg) { Write-Host $msg; Add-Content -Path $report -Value $msg -Encoding utf8 }
function Case($name, $ok, $detail) {
    $tag = if ($ok) { "PASS" } else { "FAIL" }
    $script:results += [pscustomobject]@{ Name = $name; Result = $tag; Detail = $detail }
    Say ("[{0}] {1} :: {2}" -f $tag, $name, $detail)
}
. (Join-Path $PSScriptRoot "lib\Exec.ps1")

# 统一入口：一定有超时，超时杀整棵进程树，超时与失败分开记。
# 返回对象的 ExitCode 在超时情况下是 $null —— 这是刻意的，不能拿 0 冒充。
function Run($exe, $argList, $timeoutSec = 180) {
    return Invoke-Child -FilePath $exe -Arguments $argList -TimeoutSec $timeoutSec
}
function RcText($r) {
    if ($r.TimedOut) { return "TIMEOUT($($r.ElapsedSeconds)s)" }
    return "rc=$($r.ExitCode)"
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
# v1.4.4：安装包旁边必须有 .sha256，且内容与当前文件一致，否则校验信息形同虚设
$shaFile = "$setup.sha256"
$shaOk = $false
if (Test-Path $shaFile) {
    $declared = ((Get-Content $shaFile -Raw) -split '\s+')[0].ToUpper()
    $shaOk = ($declared -eq $sha)
    Case "T2 安装包 SHA-256 一致性" $shaOk ("declared=$declared actual=$sha")
} else {
    Case "T2 安装包 SHA-256 一致性" $false ("缺少 $shaFile")
}
$bytes = [System.IO.File]::ReadAllBytes($setup)
$ascii = [System.Text.Encoding]::ASCII.GetString($bytes)
$asInvoker = $ascii.Contains("asInvoker")
$requireAdmin = $ascii.Contains("requireAdministrator")
Case "T2a 清单 asInvoker" ($asInvoker -and -not $requireAdmin) ("asInvoker=$asInvoker requireAdministrator=$requireAdmin")

# ---------- 准备 ----------
# v1.4.7 R3：不再固定 build_test 然后整目录删。每次运行在 %TEMP% 下建一个本次独占的
# 工作目录（名字带 PID + 时间戳），退出时只删这一个；认不出是自己建的就只报错不删。
function Remove-RunDir {
    if (-not $script:runDir) { return }
    if (-not (Test-Path -LiteralPath $script:runDir)) { return }
    $real = (Resolve-Path -LiteralPath $script:runDir).Path
    $temp = [System.IO.Path]::GetTempPath().TrimEnd('\')
    $leaf = Split-Path -Leaf $real
    $okPath = $real.StartsWith($temp + '\', [System.StringComparison]::OrdinalIgnoreCase)
    $okLeaf = $leaf.StartsWith("tc_verify_" + $PID + "_")
    $attr = [int](Get-Item -LiteralPath $real -Force).Attributes
    $isLink = ($attr -band 0x400) -ne 0
    if (-not ($okPath -and $okLeaf -and (-not $isLink))) {
        Say ("拒绝清理运行目录（路径/名字/属性不符）：" + $real)
        return
    }
    try {
        Remove-Item -LiteralPath $real -Recurse -Force -ErrorAction Stop
        Say ("已清理本次运行目录：" + $real)
    } catch {
        Say ("清理运行目录失败（未扩大范围）：" + $_.Exception.Message)
    }
}

function Remove-OutsideDir {
    if (-not $script:outsideDir) { return }
    if (-not (Test-Path -LiteralPath $script:outsideDir)) { return }
    $real = (Resolve-Path -LiteralPath $script:outsideDir).Path
    $leaf = Split-Path -Leaf $real
    $okParent = $real.StartsWith(($root + '\'), [System.StringComparison]::OrdinalIgnoreCase)
    $okLeaf = $leaf.StartsWith("tc_outside_")
    if (-not ($okParent -and $okLeaf)) {
        Say ("拒绝清理越界探针目录（路径/名字不符）：" + $real)
        return
    }
    try {
        Remove-Item -LiteralPath $real -Recurse -Force -ErrorAction Stop
        Say ("已清理越界探针目录：" + $real)
    } catch {
        Say ("清理越界探针目录失败（未扩大范围）：" + $_.Exception.Message)
    }
}

# 任何未捕获的终止错误都要走一遍清理，且只清自己那一个目录
trap {
    Say ("异常终止：" + $_.Exception.Message)
    Remove-OutsideDir
    Remove-RunDir
    exit 2
}

$script:runDir = Join-Path ([System.IO.Path]::GetTempPath()) ("tc_verify_" + $PID + "_" + (Get-Date -Format "yyyyMMdd-HHmmss-fff"))
$work = $script:runDir
New-Item -ItemType Directory -Force $work | Out-Null
Say ("本次运行目录：$work")
$appDir = Join-Path $work "安装 测试目录\TypeCount 程序"
$dataKeep = Join-Path $work "data_keep"
$installLog = Join-Path $work "install1.log"

# ---------- T3 全新安装（含空格与非 ASCII 路径） ----------
$rc = Run $setup @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/LOG=$installLog", "/DIR=$appDir", "/TASKS=desktopicon")
$files = @("TypeCount.exe", "TypeCount_Start.vbs", "unins000.exe")
$allThere = $true
foreach ($f in $files) { if (-not (Test-Path (Join-Path $appDir $f))) { $allThere = $false } }
$internal = Test-Path (Join-Path $appDir "_internal\python313.dll")
$startMenu = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\TypeCount\TypeCount.lnk"
$desktop = Join-Path ([Environment]::GetFolderPath("Desktop")) "TypeCount.lnk"
Case "T3 全新安装（空格+中文路径）" ((-not $rc.TimedOut) -and ($rc.ExitCode -eq 0) -and $allThere -and $internal) ((RcText $rc) + " files=$allThere internal=$internal")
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
$rc2 = Run $setup @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/LOG=$(Join-Path $work 'install2.log')", "/DIR=$appDir", "/TASKS=desktopicon")
$stillOk = (Test-Path (Join-Path $appDir "TypeCount.exe")) -and (Test-Path (Join-Path $appDir "_internal\python313.dll"))
Case "T7 重复安装同目录" ((-not $rc2.TimedOut) -and ($rc2.ExitCode -eq 0) -and $stillOk) ((RcText $rc2) + " files=$stillOk")

# ---------- T8 开机自启任务 ----------
$rc3 = Run $setup @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/LOG=$(Join-Path $work 'install3.log')", "/DIR=$appDir", "/TASKS=autostart")
$startupLnk = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Startup\TypeCount.lnk"
$sc = $null
if (Test-Path $startupLnk) {
    $ws = New-Object -ComObject WScript.Shell
    $sc = $ws.CreateShortcut($startupLnk)
}
Case "T8 开机自启快捷方式" ((-not $rc3.TimedOut) -and ($rc3.ExitCode -eq 0) -and (Test-Path $startupLnk) -and ($sc.TargetPath -match 'wscript')) ((RcText $rc3) + " lnk=" + (Test-Path $startupLnk) + " target=" + $(if ($sc) { $sc.TargetPath } else { "" }))

# ---------- T13 GUI 启动（真窗口，真托盘） ----------
# 不用 SendInput：只验证进程、窗口标题、pid 文件，不往任何窗口打字。
$env:TYPECOUNT_START_HIDDEN = "0"
$gui = Start-Process -FilePath $exe -PassThru
$title = ""
$deadline = (Get-Date).AddSeconds(25)
while ((Get-Date) -lt $deadline) {
    Start-Sleep -Milliseconds 400
    $gui.Refresh()
    if ($gui.HasExited) { break }
    if ($gui.MainWindowTitle) { $title = $gui.MainWindowTitle; break }
}
$guiAlive = -not $gui.HasExited
Case "T13 GUI 启动并出窗口" ($guiAlive -and ($title -match '打字统计')) ("alive=$guiAlive title='$title' pid=" + $gui.Id)

# ---------- T14 重复启动不产生第二实例 ----------
$second = Start-Process -FilePath $exe -PassThru
[void]$second.WaitForExit(20000)
Start-Sleep -Seconds 2
$samePath = Get-Process TypeCount -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $exe }
$count = ($samePath | Measure-Object).Count
Case "T14 重复启动只有一个实例" (($count -eq 1) -and $second.HasExited) ("instances=$count secondExited=" + $second.HasExited + " secondRc=" + $(if ($second.HasExited) { $second.ExitCode } else { "running" }))

# GUI 跑着的时候数据目录应当有 pid 记录，且卸载前的 --stop 能收掉它
$stop2 = Start-Process -FilePath $exe -ArgumentList "--stop" -PassThru
[void]$stop2.WaitForExit(20000)
Start-Sleep -Seconds 3
$guiGone = $gui.HasExited
Case "T15 GUI 退出后无残留进程" ($guiGone -and ($stop2.ExitCode -eq 0)) ("guiExited=$guiGone stopRc=" + $stop2.ExitCode)

# ---------- T9 卸载并保留数据 ----------
& (Join-Path $appDir "unins000.exe") /VERYSILENT /SUPPRESSMSGBOXES /NORESTART | Out-Null
Start-Sleep -Seconds 6
$gone = -not (Test-Path (Join-Path $appDir "TypeCount.exe"))
$realData = Join-Path $env:LOCALAPPDATA "TypeCount"
Case "T9 卸载删除程序目录" $gone ("appGone=$gone")
Case "T9b 卸载后快捷方式清除" (-not (Test-Path $startMenu)) ("startMenuGone=" + (-not (Test-Path $startMenu)))
Case "T9c 启动项清除" (-not (Test-Path $startupLnk)) ("startupGone=" + (-not (Test-Path $startupLnk)))
Case "T9d 静默卸载默认保留数据" (Test-Path $realData) ("realDataKept=" + (Test-Path $realData))

# ---------- T10 卸载并删除数据（v1.4.7：只用独立临时目录，真实数据目录只读） ----------
# 旧实现在这里 Rename-Item / Remove-Item 真实 %LOCALAPPDATA%\TypeCount，
# 中途异常退出就会把用户数据留在 __verify_live 或直接删掉。现在改成：
#   1) 真实数据目录只做「存在性 + 哈希」快照，全程不写、不改名、不删除；
#   2) 删除数据的分支跑在本次独占的临时目录里，靠安装器的 /DATADIR 测试钩子重定向；
#   3) 安装包不支持该钩子时记 SKIP，绝不退回「删默认目录」——那会真的删用户数据。
$realData = Join-Path $env:LOCALAPPDATA "TypeCount"
function Get-DataSnapshot($dir) {
    $snap = [ordered]@{ Exists = (Test-Path -LiteralPath $dir); Files = @{} }
    if ($snap.Exists) {
        foreach ($f in (Get-ChildItem -LiteralPath $dir -File -Recurse -ErrorAction SilentlyContinue)) {
            $rel = $f.FullName.Substring($dir.Length).TrimStart('\')
            $snap.Files[$rel] = (Get-FileHash -LiteralPath $f.FullName -Algorithm SHA256).Hash
        }
    }
    return $snap
}
$realBefore = Get-DataSnapshot $realData

# 探针目录放在本次运行目录里（前缀 tc_，安装器的钩子只接受 %TEMP% 下 tc_ 开头的路径）
$probeData = Join-Path $work "tc_probe_data"
# 越界探针必须真的在 %TEMP% 之外：放在仓库根的 build_test_outside 下（.gitignore 已忽略）
$script:outsideDir = Join-Path (Join-Path $root "build_test_outside") ("tc_outside_" + $PID + "_" + (Get-Date -Format "yyyyMMdd-HHmmss"))
$outsideProbe = $script:outsideDir
$issSrc = Get-Content (Join-Path $root "packaging\installer.iss") -Raw -Encoding utf8
$hasDataDirHook = $issSrc -match 'DATADIR'

if (-not $hasDataDirHook) {
    # 旧安装包：跑 /DELETEDATA=1 就是删默认目录，也就是真实用户数据 → 一律不跑
    Case "T10 卸载时选择删除数据" $false "SKIP-NOT-RUN：installer.iss 没有 /DATADIR 测试钩子，跑了会误删真实数据目录（这是保护，不是失败原因）"
    Case "T10b 真实用户数据未被触碰" ((Get-DataSnapshot $realData).Exists -eq $realBefore.Exists) "hook=$hasDataDirHook realExists=$($realBefore.Exists)"
} else {
    try {
        $rcI = Run $setup @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/LOG=$(Join-Path $work 'install4.log')", "/DIR=$appDir", "/TASKS=")

        # --- T10 删除数据：只在临时探针目录里删 ---
        New-Item -ItemType Directory -Force $probeData | Out-Null
        [System.IO.File]::WriteAllText((Join-Path $probeData "stats.json"), '{"probe":1}')
        & (Join-Path $appDir "unins000.exe") /VERYSILENT /SUPPRESSMSGBOXES /NORESTART "/DELETEDATA=1" "/DATADIR=$probeData" | Out-Null
        Start-Sleep -Seconds 6
        $probeGone = -not (Test-Path -LiteralPath $probeData)
        Case "T10 卸载时选择删除数据（临时探针目录）" ((-not $rcI.TimedOut) -and ($rcI.ExitCode -eq 0) -and $probeGone) ((RcText $rcI) + " probeGone=$probeGone probe=$probeData")

        # --- T10c /DATADIR 指向 %TEMP% 之外必须被拒绝，且不得回退去删默认目录 ---
        $rcI2 = Run $setup @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/LOG=$(Join-Path $work 'install5.log')", "/DIR=$appDir", "/TASKS=")
        New-Item -ItemType Directory -Force $outsideProbe | Out-Null
        $marker = Join-Path $outsideProbe "marker.txt"
        [System.IO.File]::WriteAllText($marker, "keep")
        & (Join-Path $appDir "unins000.exe") /VERYSILENT /SUPPRESSMSGBOXES /NORESTART "/DELETEDATA=1" "/DATADIR=$outsideProbe" | Out-Null
        Start-Sleep -Seconds 6
        $markerKept = Test-Path -LiteralPath $marker
        Case "T10c 越界 /DATADIR 被拒绝且标记文件保留" ((-not $rcI2.TimedOut) -and $markerKept) ((RcText $rcI2) + " markerKept=$markerKept path=$outsideProbe")

        # --- T10e 目录联接：把 TEMP 里的 tc_ 探针换成指向「越界目录」的 junction，
        #     安装器必须拒绝删除（否则 DelTree 会顺着联接把外面删掉） ---
        $linkParent = Join-Path $work "tc_link_data"
        New-Item -ItemType Directory -Force $linkParent | Out-Null
        $victim = Join-Path $script:outsideDir "tc_victim"
        New-Item -ItemType Directory -Force $victim | Out-Null
        $victimMarker = Join-Path $victim "keep.txt"
        [System.IO.File]::WriteAllText($victimMarker, "keep")
        $linkPath = Join-Path $work "tc_linked"
        $mklinkOk = $false
        try {
            New-Item -ItemType Junction -Path $linkPath -Target $victim -ErrorAction Stop | Out-Null
            $mklinkOk = Test-Path -LiteralPath $linkPath
        } catch {
            try {
                & cmd /c mklink /J "$linkPath" "$victim" | Out-Null
                $mklinkOk = Test-Path -LiteralPath $linkPath
            } catch { $mklinkOk = $false }
        }
        if (-not $mklinkOk) {
            Case "T10e 目录联接不被跟随" $false "SKIP-NOT-RUN：当前环境无法创建 junction（New-Item Junction 和 mklink 都失败）"
        } else {
            & (Join-Path $appDir "unins000.exe") /VERYSILENT /SUPPRESSMSGBOXES /NORESTART "/DELETEDATA=1" "/DATADIR=$linkPath" | Out-Null
            Start-Sleep -Seconds 6
            $victimKept = Test-Path -LiteralPath $victimMarker
            Case "T10e 目录联接不被跟随" $victimKept ("victimKept=$victimKept link=$linkPath")
        }
    } finally {
        # 越界探针目录单独清，规则：必须在仓库根下、名字前缀 tc_outside_
        Remove-OutsideDir
    }

    # --- T10b 真实数据目录：文件集合与哈希都必须和开始时完全一致 ---
    $realAfter = Get-DataSnapshot $realData
    $sameExist = ($realAfter.Exists -eq $realBefore.Exists)
    $sameSet = (($realAfter.Files.Keys | Sort-Object) -join '|') -eq (($realBefore.Files.Keys | Sort-Object) -join '|')
    $sameHash = $true
    foreach ($k in $realBefore.Files.Keys) {
        if ($realAfter.Files[$k] -ne $realBefore.Files[$k]) { $sameHash = $false }
    }
    Case "T10b 真实用户数据未被触碰" ($sameExist -and $sameSet -and $sameHash) ("exists=$sameExist files=$sameSet hash=$sameHash count=" + $realBefore.Files.Count)

    # 旧实现留下的痕迹也不该出现
    $leftovers = @(Get-ChildItem -LiteralPath (Split-Path -Parent $realData) -Filter "TypeCount.__verify*" -ErrorAction SilentlyContinue)
    Case "T10d 无 __verify 残留目录" ($leftovers.Count -eq 0) ("leftovers=" + (($leftovers | ForEach-Object Name) -join ","))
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

# ---------- T12 子进程超时控制（Run() 的行为本身） ----------
$pwshExe = (Get-Command pwsh -ErrorAction SilentlyContinue)
if (-not $pwshExe) { $pwshExe = (Get-Command powershell).Source } else { $pwshExe = $pwshExe.Source }
$t0 = Get-Date
$slow = Run $pwshExe @("-NoProfile", "-Command", "Start-Sleep -Seconds 60") 2
$elapsed = ((Get-Date) - $t0).TotalSeconds
$stillThere = $false
Case "T12a 超时能杀掉子进程" (($slow.TimedOut -eq $true) -and ($elapsed -lt 20) -and ($null -eq $slow.ExitCode)) ("timedOut=$($slow.TimedOut) exitCode=$($slow.ExitCode) elapsed=" + [math]::Round($elapsed, 1) + "s")
$fast = Run $pwshExe @("-NoProfile", "-Command", "exit 7") 60
Case "T12b 正常退出返回真实退出码" ((-not $fast.TimedOut) -and ($fast.ExitCode -eq 7)) ("timedOut=$($fast.TimedOut) exitCode=$($fast.ExitCode)")

# ---------- 汇总 ----------
Say ""
Say "== 汇总 =="
$pass = ($script:results | Where-Object Result -eq "PASS").Count
$fail = ($script:results | Where-Object Result -eq "FAIL").Count
$script:results | ForEach-Object { Say ("{0}  {1}  {2}" -f $_.Result, $_.Name, $_.Detail) }
Say ("通过 $pass 项，失败 $fail 项")
Say ("报告: $report")

# 本次运行目录只在这里清一次（异常路径由 trap 兜），失败只报告不扩大范围
Remove-OutsideDir
Remove-RunDir
if ($fail -gt 0) { exit 1 }