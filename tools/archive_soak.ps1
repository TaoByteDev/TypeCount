# -*- coding: utf-8 -*-
<# 长跑证据归档器（离线、可重复运行、不碰真实用户数据）。

用途：一次长跑结束后，把 OutRoot 下的证据目录整体复制到归档根，并为每个文件生成
SHA256 清单，复制后重新哈希校验，确保"报告能核对原始数据"。
不移动、不删除源目录（原件留在原处，归档是第二份）。

参数：
  -EvidenceDir   要归档的证据目录（必填）
  -ArchiveRoot   归档根，默认 C:\TypeCountTest\archive
  -Note          附加说明，写进 manifest
  -SkipVerify    跳过复制后的哈希复核（不建议，仅大目录应急）
  -KeepDays      归档保留天数，0 = 不清理（默认 0，本脚本不做任何删除）

退出码：0 成功；1 参数/路径不合规；2 复制后哈希不一致；3 归档目标已存在
#>
param(
    [Parameter(Mandatory = $true)][string]$EvidenceDir,
    [string]$ArchiveRoot = "C:\TypeCountTest\archive",
    [string]$Note = "",
    [switch]$SkipVerify,
    [int]$KeepDays = 0
)

$ErrorActionPreference = "Stop"

function Fail($code, $msg) {
    Write-Host ("FAIL " + $msg)
    exit $code
}

if (-not (Test-Path -LiteralPath $EvidenceDir)) { Fail 1 "证据目录不存在: $EvidenceDir" }
$src = (Resolve-Path -LiteralPath $EvidenceDir).Path
if (-not (Test-Path -LiteralPath $src -PathType Container)) { Fail 1 "不是目录: $src" }

# 安全护栏：拒绝把真实用户数据目录当证据归档，避免误把个人数据搬走
$forbidden = @()
if ($env:LOCALAPPDATA) { $forbidden += (Join-Path $env:LOCALAPPDATA "TypeCount") }
if ($env:APPDATA) { $forbidden += (Join-Path $env:APPDATA "TypeCount") }
foreach ($f in $forbidden) {
    if ($f -and ($src.TrimEnd('\') -ieq $f.TrimEnd('\'))) { Fail 1 "拒绝归档真实用户数据目录: $src" }
}

$runId = Split-Path -Leaf $src
$runJson = Join-Path $src "run.json"
if (Test-Path -LiteralPath $runJson) {
    try {
        $rj = Get-Content -LiteralPath $runJson -Raw | ConvertFrom-Json
        if ($rj.run_id) { $runId = [string]$rj.run_id }
    } catch {
        Fail 1 "run.json 无法解析（不猜测 run_id）: $($_.Exception.Message)"
    }
}

$stamp = (Get-Date).ToString("yyyyMMdd-HHmmss")
$destName = "$runId-$stamp"
$dest = Join-Path $ArchiveRoot $destName
if (Test-Path -LiteralPath $dest) { Fail 3 "归档目标已存在，拒绝覆盖: $dest" }
New-Item -ItemType Directory -Force -Path $dest | Out-Null

$files = Get-ChildItem -LiteralPath $src -Recurse -File | Sort-Object FullName
$manifest = @()
$totalBytes = 0
foreach ($f in $files) {
    $rel = $f.FullName.Substring($src.Length).TrimStart('\')
    $h = (Get-FileHash -LiteralPath $f.FullName -Algorithm SHA256).Hash
    $target = Join-Path $dest $rel
    $tdir = Split-Path -Parent $target
    if (-not (Test-Path -LiteralPath $tdir)) { New-Item -ItemType Directory -Force -Path $tdir | Out-Null }
    Copy-Item -LiteralPath $f.FullName -Destination $target -Force
    $entry = [ordered]@{
        path   = $rel
        bytes  = $f.Length
        sha256 = $h
    }
    if (-not $SkipVerify) {
        $h2 = (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash
        $entry["verify"] = $(if ($h2 -eq $h) { "OK" } else { "MISMATCH" })
        if ($h2 -ne $h) { Fail 2 ("复制后哈希不一致: " + $rel) }
    }
    $manifest += [pscustomobject]$entry
    $totalBytes += $f.Length
}

$meta = [ordered]@{
    run_id       = $runId
    archived_at  = (Get-Date).ToString("yyyy-MM-ddTHH:mm:ssK")
    source_dir   = $src
    archive_dir  = $dest
    file_count   = $manifest.Count
    total_bytes  = $totalBytes
    verify       = $(if ($SkipVerify) { "SKIPPED" } else { "OK" })
    note         = $Note
}
$meta | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $dest "archive-manifest.json") -Encoding UTF8
$manifest | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $dest "archive-files.json") -Encoding UTF8

Write-Host ("OK archived run_id=" + $runId + " files=" + $manifest.Count + " bytes=" + $totalBytes + " -> " + $dest)
exit 0