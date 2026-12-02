<#
.SYNOPSIS
  P5-05 干净环境安装验收：在没有任何开发依赖的机器/账户上装一次、启一次、卸一次。

.DESCRIPTION
  不依赖 Windows Sandbox。可在下面三种环境之一运行，效果从弱到强：
    1) 本机新建的本地 Windows 账户（无 Python/Node/dev 环境变量）—— 覆盖 PATH 依赖、用户级缓存、权限、卸载残留
    2) 另一台电脑 / 朋友的机器 —— 最接近真实用户
    3) GitHub Actions windows-latest（真·全新 VM）

  只做检查和记录，不主动改动系统；卸载步骤可用 -KeepInstalled 跳过。

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\verify_clean_install.ps1 `
      -Installer .tmp\release\DevSwarmDesktop-Setup-0.1.0.exe
#>
param(
  [Parameter(Mandatory = $true)][string]$Installer,
  [string]$InstallDir = (Join-Path $env:LOCALAPPDATA 'Programs\DevSwarmDesktop'),
  [string]$ReportPath = (Join-Path (Split-Path -Parent $PSScriptRoot) '.tmp\clean-install-report.json'),
  [int]$LaunchTimeoutSec = 120,
  [switch]$KeepInstalled,
  [switch]$NoUninstall
)

$ErrorActionPreference = 'Stop'
$checks = [System.Collections.Generic.List[object]]::new()

function Add-Check([string]$name, [bool]$ok, [string]$detail) {
  $checks.Add([pscustomobject]@{ name = $name; ok = $ok; detail = $detail })
  $mark = if ($ok) { 'PASS' } else { 'FAIL' }
  Write-Host ("[{0}] {1} — {2}" -f $mark, $name, $detail)
}

function Get-TempFileCount([string]$path) {
  if (-not (Test-Path $path)) { return 0 }
  return (Get-ChildItem $path -Force -ErrorAction SilentlyContinue | Measure-Object).Count
}

function Find-OnPath([string]$name) {
  $cmd = Get-Command $name -ErrorAction SilentlyContinue
  if ($null -eq $cmd) { return '' }
  return $cmd.Source
}

Write-Host '=== 0. 环境指纹（证明这不是开发机）===' -ForegroundColor Cyan
$fingerprint = [ordered]@{
  user           = "$env:USERNAME@$env:COMPUTERNAME"
  os             = (Get-CimInstance Win32_OperatingSystem).Caption
  osBuild        = (Get-CimInstance Win32_OperatingSystem).BuildNumber
  python         = Find-OnPath 'python'
  python3        = Find-OnPath 'python3'
  node           = Find-OnPath 'node'
  npm            = Find-OnPath 'npm'
  git            = Find-OnPath 'git'
  devSwarmHome   = $env:DEV_SWARM_HOME
  tempBefore     = Get-TempFileCount $env:TEMP
  localAppData   = $env:LOCALAPPDATA
}
$fingerprint.GetEnumerator() | ForEach-Object { Write-Host ("  {0,-14} {1}" -f $_.Key, $_.Value) }
Add-Check 'python 不存在或来自系统商店' ([string]::IsNullOrWhiteSpace($fingerprint.python)) "python=$($fingerprint.python)"
Add-Check 'node 不存在' ([string]::IsNullOrWhiteSpace($fingerprint.node)) "node=$($fingerprint.node)"
Add-Check '未设置 DEV_SWARM_HOME' ([string]::IsNullOrWhiteSpace($fingerprint.devSwarmHome)) "DEV_SWARM_HOME=$($fingerprint.devSwarmHome)"

Write-Host '=== 1. 静默安装 ===' -ForegroundColor Cyan
if (-not (Test-Path $Installer)) { throw "安装包不存在：$Installer" }
$installerSize = (Get-Item $Installer).Length
$sw = [System.Diagnostics.Stopwatch]::StartNew()
$proc = Start-Process -FilePath $Installer -ArgumentList '/S', "/D=$InstallDir" -Wait -PassThru
$sw.Stop()
Add-Check '安装进程退出码为 0' ($proc.ExitCode -eq 0) ("exit={0}, {1:N1}s, 包 {2:N1} MB" -f $proc.ExitCode, $sw.Elapsed.TotalSeconds, ($installerSize / 1MB))

Write-Host '=== 2. 安装产物检查 ===' -ForegroundColor Cyan
$sidecar = Join-Path $InstallDir 'resources\sidecar\sidecar.exe'
$rg = Join-Path $InstallDir 'resources\sidecar\bin\rg.exe'
$exe = Get-ChildItem $InstallDir -Filter '*.exe' -ErrorAction SilentlyContinue |
  Where-Object { $_.Name -notmatch 'sidecar|Uninstall' } | Select-Object -First 1
Add-Check '安装目录存在' (Test-Path $InstallDir) $InstallDir
Add-Check '内置 sidecar.exe 存在' (Test-Path $sidecar) $sidecar
Add-Check '内置 rg.exe 存在' (Test-Path $rg) $rg
Add-Check '主程序 exe 存在' ($null -ne $exe) ($(if ($exe) { $exe.FullName } else { '未找到' }))
if ($null -ne $exe) {
  $ver = $exe.VersionInfo.FileVersion
  Add-Check '主程序带版本号' (-not [string]::IsNullOrWhiteSpace($ver)) "FileVersion=$ver"
}

Write-Host '=== 3. 首次启动 ===' -ForegroundColor Cyan
$dataHome = Join-Path $env:LOCALAPPDATA 'DevSwarmDesktop'
if (Test-Path $dataHome) { Add-Check '启动前数据目录不应存在' $false $dataHome } else { Add-Check '启动前数据目录干净' $true $dataHome }

$app = Start-Process -FilePath $exe.FullName -PassThru
$deadline = (Get-Date).AddSeconds($LaunchTimeoutSec)
$ready = $false
$logPath = Join-Path $dataHome 'logs\backend.log'
while ((Get-Date) -lt $deadline) {
  Start-Sleep -Milliseconds 700
  if ($app.HasExited) { break }
  if (Test-Path $logPath) {
    $tail = Get-Content $logPath -Tail 60 -ErrorAction SilentlyContinue
    if ($tail -match 'uvicorn running|Application startup complete|sidecar ready|listening on') { $ready = $true; break }
  }
}
Add-Check '应用进程存活' (-not $app.HasExited) ("pid={0}" -f $app.Id)
Add-Check 'sidecar 启动完成（日志关键字）' $ready $logPath
Add-Check '数据目录已创建' (Test-Path $dataHome) $dataHome
Add-Check 'SQLite 主库已创建' (Test-Path (Join-Path $dataHome 'db\swarm.db')) (Join-Path $dataHome 'db\swarm.db')

Write-Host '=== 4. 关闭应用 ===' -ForegroundColor Cyan
try { & taskkill /PID $app.Id /T /F | Out-Null } catch {}
Start-Sleep -Seconds 2
$left = Get-Process -Name 'sidecar' -ErrorAction SilentlyContinue
Add-Check '关闭后无 sidecar 残留进程' ($null -eq $left) ("残留 {0} 个" -f @($left).Count)

Write-Host '=== 5. 卸载 ===' -ForegroundColor Cyan
if ($NoUninstall -or $KeepInstalled) {
  Write-Host '  （按参数跳过卸载）' -ForegroundColor Yellow
} else {
  $uninstaller = Join-Path $InstallDir 'Uninstall*.exe'
  $u = Get-ChildItem $InstallDir -Filter 'Uninstall*.exe' -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($null -eq $u) {
    Add-Check '找到卸载程序' $false $uninstaller
  } else {
    $up = Start-Process -FilePath $u.FullName -ArgumentList '/S' -Wait -PassThru
    Start-Sleep -Seconds 3
    Add-Check '卸载程序退出码为 0' ($up.ExitCode -eq 0) ("exit={0}" -f $up.ExitCode)
    Add-Check '安装目录已清空' (-not (Test-Path (Join-Path $InstallDir 'resources'))) $InstallDir
    $residual = Get-ChildItem $InstallDir -Force -ErrorAction SilentlyContinue
    Add-Check '无安装残留文件' ($null -eq $residual -or @($residual).Count -eq 0) ("残留 {0} 项" -f @($residual).Count)
  }
}

Write-Host '=== 6. 临时目录污染检查 ===' -ForegroundColor Cyan
$tempAfter = Get-TempFileCount $env:TEMP
$delta = $tempAfter - $fingerprint.tempBefore
Add-Check 'Temp 文件数未显著增长' ($delta -lt 50) ("{0} → {1}（Δ{2}）" -f $fingerprint.tempBefore, $tempAfter, $delta)

Write-Host '=== 7. 报告 ===' -ForegroundColor Cyan
$failed = @($checks | Where-Object { -not $_.ok })
$report = [pscustomobject]@{
  generatedAt = (Get-Date).ToString('o')
  fingerprint = $fingerprint
  installer   = @{ path = (Resolve-Path $Installer).Path; bytes = $installerSize }
  installDir  = $InstallDir
  checks      = $checks
  passed      = (@($checks).Count - $failed.Count)
  failed      = $failed.Count
  verdict     = $(if ($failed.Count -eq 0) { 'PASS' } else { 'FAIL' })
}
New-Item -ItemType Directory -Force -Path (Split-Path -Parent $ReportPath) | Out-Null
$report | ConvertTo-Json -Depth 6 | Set-Content -Path $ReportPath -Encoding UTF8
Write-Host ("报告：{0}" -f $ReportPath)
Write-Host ("结论：{0}（{1} 项通过 / {2} 项失败）" -f $report.verdict, $report.passed, $report.failed) -ForegroundColor $(if ($report.verdict -eq 'PASS') { 'Green' } else { 'Red' })

if ($report.verdict -ne 'PASS') { exit 1 }
