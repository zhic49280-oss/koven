<#
.SYNOPSIS
  Koven 一键安装：uv 自带 Python 3.12 → uv tool 装 CLI → 跑 koven setup。

.DESCRIPTION
  与 Hermes 安装器同一套语义：**不让用户先装系统 Python，也不用 pipx**。
  机器上只有 Python 3.14 也能装，因为解释器由 uv 自己下载、自己保管。

  只做五步，任何一步失败都打印「可复制的手动命令」并以 1 退出：

    1) 就绪 uv：只认 <home>\runtime\uv\uv.exe；不存在就下载官方独立版 zip
       （uv-x86_64-pc-windows-msvc.zip）解到该目录。**不调 winget、不跑 astral
       安装脚本、不写 %USERPROFILE%\.local\bin**（那些都算借用用户环境）。
    2) 拿托管解释器：`uv python install --no-bin 3.12`（uv 下载 CPython，落在
       <home>\runtime\python），再 `uv python find` 取真实解释器路径。
    3) 装 CLI（发行版名 koven-agent，console script 叫 koven）：
         uv tool install --python <解释器> --from <wheel 或 git 地址> koven-agent
       所有 uv 命令都带全套变量：UV_PYTHON_INSTALL_DIR / UV_TOOL_DIR /
       UV_TOOL_BIN_DIR / UV_CACHE_DIR 全部指向 <home>。
       优先 GitHub Release 的 koven_agent-*.whl（本机 gh → GITHUB_TOKEN → 匿名），
       拿不到时（或 -Source git）退回 git+ssh 子目录源码。
       幂等：已装同版本跳过；旧版加 --force 原地换新；-Force 强制重装。
       装完把 <home>\bin 写进 **HKCU 用户 PATH**（幂等，不改系统 PATH）。
    4) 初始化：`koven setup`（建家目录 / 迁密钥 / 装浏览器 / 装桌面壳）；
       -Home 透传成 --home，-NoDesktop 透传成 --no-desktop。
    5) 验收：`koven --version`。

  仓库是私有的：Release 资源需要本机 `gh auth login` 或 GITHUB_TOKEN（有仓库读权限），
  否则第 3 步回退 git+ssh（要求 SSH key 可用）。两条路都不通才判失败。

  -DryRun 只读：做环境探测与来源规划，打印将要执行的命令，不装任何东西、不建目录。

  退出码：0 = 成功（或 DryRun 规划完成）；1 = 某一步失败；2 = 参数/用法错误。

.PARAMETER Home
  数据根，透传给 `koven setup --home`。空 = 用 CLI 默认（KOVEN_HOME / %LOCALAPPDATA%\Koven）。

.PARAMETER Version
  指定 Release 版本，例如 0.1.0 或 v0.1.0（默认最新 Release）。

.PARAMETER WheelPath
  本地 wheel 全路径：跳过 Release 下载（离线/内网/内测用）。

.PARAMETER Source
  auto（默认，Release 失败后回退 git）/ release（只用 Release，失败即退出）/ git（只用 git）。

.PARAMETER Python
  uv 托管的解释器版本（默认 3.12；只接受 3.11–3.13，与 backend/pyproject.toml 的
  requires-python 一致）。也可以传解释器全路径（python.exe）跳过 uv 下载那一步。

.PARAMETER SkipSetup
  只装 CLI，不跑 `koven setup`（后面可手动补）。

.PARAMETER NoDesktop
  `koven setup` 加 `--no-desktop`：只建家目录 / 装浏览器，暂不装桌面壳。

.PARAMETER Force
  已装同版本也重装（默认同版本跳过）。

.PARAMETER DryRun
  只打印计划，不动系统。

.PARAMETER Verbose
  额外打印工具链落点（uv / Python / tool venv / koven 命令路径）。

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\install.ps1

.EXAMPLE
  # 指定数据目录，不装桌面壳
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\install.ps1 -Home D:\koven-data -NoDesktop

.EXAMPLE
  # 离线：用本地真实 wheel
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\install.ps1 `
      -WheelPath .tmp\release\wheel\koven_agent-0.2.4-py3-none-any.whl

.EXAMPLE
  # 只看会做什么
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\install.ps1 -DryRun
#>
param(
  [Alias('Home')][string]$HomeDir = '',
  [string]$Version = '',
  [string]$WheelPath = '',
  [string]$Source = 'auto',
  [string]$Python = '3.12',
  [switch]$SkipSetup,
  [switch]$Desktop,
  [switch]$Prebuilt,
  [switch]$NoShortcut,
  [switch]$Force,
  [switch]$Verbose,
  [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
# 中文输出在 CI / 重定向日志里按 UTF-8 走，避免 PS 5.1 默认 OEM 代码页造成乱码。
try {
  [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
  $OutputEncoding = [System.Text.UTF8Encoding]::new($false)
} catch {
  # 控制台不支持改编码时继续，安装逻辑不依赖它。
}
$ProgressPreference = 'SilentlyContinue'

#: 发布仓库与两处安装来源：与 docs/INSTALL.md、docs/packaging.md 保持一致。
$RepoSlug = 'zhic49280-oss/koven'
$GitSource = 'git+ssh://git@github.com/zhic49280-oss/koven.git@main#subdirectory=backend'
$DistName = 'koven-agent'
$WheelPattern = 'koven_agent-*.whl'
#: uv 官方独立版（单个 exe 的 zip）：我们**自己下载到 <home>\runtime\uv**，
#: 不走 winget、也不跑 astral 安装脚本（那两个都会写用户级目录）。
$UvStandaloneUrl = 'https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip'
#: 默认下载地址就是 GitHub Release 资产 URL（私有仓库带 GITHUB_TOKEN / 本机 gh 认证）：
#: https://github.com/<owner>/<repo>/releases/download/<tag>/koven_agent-<版本>-py3-none-any.whl
$ReleaseDownloadBase = "https://github.com/$RepoSlug/releases/download"

#: 工具链落点：与 backend `storage.toolchain.managed_uv_paths` 一一对应，
#: 全部在数据根内（卸载时删家目录即可干净）。
$script:RuntimeRoot = ''
$script:UvDir = ''
$script:PythonDir = ''
$script:ToolDir = ''
$script:BinDir = ''
$script:UvCacheDir = ''


$script:StepTotal = 6

function Format-Elapsed([System.Diagnostics.Stopwatch]$Sw) {
  $sec = $Sw.Elapsed.TotalSeconds
  if ($sec -lt 10) { return ("{0:0.0}s" -f $sec) }
  return ("{0:0}s" -f [Math]::Round($sec))
}

function Write-Step([int]$Number, [string]$Scope, [string]$Detail = '') {
  $label = ("[{0}/{1}] {2}" -f $Number, $script:StepTotal, $Scope).PadRight(22)
  if ($Detail) {
    Write-Host ("{0} {1}" -f $label, $Detail) -ForegroundColor Cyan
  } else {
    Write-Host $label -ForegroundColor Cyan
  }
}

function Write-StepDone([int]$Number, [string]$Scope, [string]$Summary, [System.Diagnostics.Stopwatch]$Sw) {
  $label = ("[{0}/{1}] {2}" -f $Number, $script:StepTotal, $Scope).PadRight(22)
  $padSummary = $Summary.PadRight(36)
  Write-Host ("{0} {1} done ({2})" -f $label, $padSummary, (Format-Elapsed $Sw)) -ForegroundColor Green
}

function Write-Ok([string]$Text) { Write-Host ("  ✓ {0}" -f $Text) -ForegroundColor Green }
function Write-Warn([string]$Text) { Write-Host ("  ! {0}" -f $Text) -ForegroundColor Yellow }
function Write-Err([string]$Text) { Write-Host ("  ✗ {0}" -f $Text) -ForegroundColor Red }
function Write-Plan([string]$Text) { Write-Host ("  [dry-run] {0}" -f $Text) -ForegroundColor DarkCyan }
function Write-Cmd([string]$Text) { Write-Host ("    $ " + $Text) -ForegroundColor Gray }

#: 只返回退出码：成功时把子进程输出吞掉（uv 的 54 个包、pip 的构建日志没人看），
#: 失败时原样回放，便于定位。对齐 `hermes update` 的一句话阶段输出。
function Invoke-NativeQuiet([string[]]$Argv, [switch]$PassThruOnFailure) {
  $result = Invoke-NativeCapture $Argv
  if ($result.Code -ne 0 -and $PassThruOnFailure) {
    $text = ([string]$result.Output).Trim()
    if ($text) { Write-Host $text -ForegroundColor DarkGray }
  }
  return $result
}

#: 把 argv 拼成**可直接复制**的命令（含空格/元字符的参数加引号）。
function Format-Command([string[]]$Argv) {
  $parts = @()
  foreach ($part in $Argv) {
    $text = [string]$part
    if ($text -match '[\s"&|<>^;]') {
      $parts += '"' + $text + '"'
    } else {
      $parts += $text
    }
  }
  return ($parts -join ' ')
}

#: Print actionable failure diagnostics and exit 1.
function Fail-Step([string]$Step, [string]$Reason, [string[]]$ManualCommands) {
  Write-Err ("{0} failed: {1}" -f $Step, $Reason)
  if ($ManualCommands.Count -gt 0) {
    Write-Host '  Run manually to retry:' -ForegroundColor Yellow
    foreach ($line in $ManualCommands) {
      Write-Host ('    ' + $line) -ForegroundColor Yellow
    }
  }
  Write-Host '  Fix the error above and re-run the installer (completed steps will be skipped).' -ForegroundColor Yellow
  exit 1
}

#: 跑原生命令并把输出实时转给用户（stdout/stderr 都转）；返回真实退出码。
function Invoke-NativeStream([string[]]$Argv) {
  $exe = $Argv[0]
  $rest = @()
  if ($Argv.Count -gt 1) { $rest = $Argv[1..($Argv.Count - 1)] }
  $previous = $ErrorActionPreference
  # PS 5.1 把原生 stderr 重定向成 ErrorRecord 后会额外打印 NativeCommandError 噪音，
  # 这里统一转成字符串再输出，保留真实内容、去掉包装。
  $ErrorActionPreference = 'Continue'
  try {
    & $exe @rest 2>&1 | ForEach-Object { Write-Host ([string]$_) }
    $code = $LASTEXITCODE
  } catch {
    Write-Host $_.Exception.Message
    $code = 1
  } finally {
    $ErrorActionPreference = $previous
  }
  return $code
}

#: 跑原生命令并收回输出（探测用）；返回 { Output, Code }，命令不存在时 Code=-1。
function Invoke-NativeCapture([string[]]$Argv) {
  $exe = $Argv[0]
  $rest = @()
  if ($Argv.Count -gt 1) { $rest = $Argv[1..($Argv.Count - 1)] }
  $previous = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  try {
    $output = & $exe @rest 2>&1 | Out-String
    $code = $LASTEXITCODE
  } catch {
    return [pscustomobject]@{ Output = $_.Exception.Message; Code = -1 }
  } finally {
    $ErrorActionPreference = $previous
  }
  return [pscustomobject]@{ Output = $output; Code = $code }
}

#: 自管 uv：只看 <home>\runtime\uv，**不读 PATH / winget / 用户级 .local\bin**。
#: 也认 uv.cmd / uv.bat（自定义 shim 场景），但绝不会跑到用户环境里找 uv。
function Get-HomeUvExe {
  if (-not $script:UvDir) { return '' }
  foreach ($name in @('uv.exe', 'uv.cmd', 'uv.bat')) {
    $candidate = Join-Path $script:UvDir $name
    if (Test-Path -LiteralPath $candidate -PathType Leaf) { return $candidate }
  }
  return ''
}

#: uv 是否真的能跑（只看退出码，不看版本号格式）。
function Test-UvUsable([string]$UvExe) {
  if (-not $UvExe) { return $false }
  $probe = Invoke-NativeCapture @($UvExe, '--version')
  return ($probe.Code -eq 0)
}

#: 把 uv 官方独立版下载到 <home>\runtime\uv。返回 uv 路径；失败返回空串。
function Install-ManagedUv {
  $targetDir = $script:UvDir
  $cacheDir = Join-Path $script:RuntimeRoot 'cache'
  try {
    New-Item -ItemType Directory -Path $targetDir -Force | Out-Null
    New-Item -ItemType Directory -Path $cacheDir -Force | Out-Null
  } catch {
    Write-Warn ("创建目录失败：{0}" -f $_.Exception.Message)
    return ''
  }
  $archive = Join-Path $cacheDir 'uv.zip'
  $staging = Join-Path $cacheDir ('.uv-staging-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
  try {
    Invoke-WebRequest -Uri $UvStandaloneUrl -OutFile $archive -UseBasicParsing -TimeoutSec 600
    Expand-Archive -LiteralPath $archive -DestinationPath $staging -Force
  } catch {
    Write-Warn ("下载/解压 uv 失败：{0}" -f $_.Exception.Message)
    return ''
  } finally {
    Remove-Item -LiteralPath $archive -Force -ErrorAction SilentlyContinue
  }
  $binary = Get-ChildItem -LiteralPath $staging -Recurse -Filter 'uv.exe' -File -ErrorAction SilentlyContinue |
    Select-Object -First 1
  if (-not $binary) {
    Write-Warn ("解压后找不到 uv.exe（目录 {0}）" -f $staging)
    Remove-Item -LiteralPath $staging -Recurse -Force -ErrorAction SilentlyContinue
    return ''
  }
  $target = Join-Path $targetDir 'uv.exe'
  try {
    Copy-Item -LiteralPath $binary.FullName -Destination $target -Force
  } catch {
    Write-Warn ("写入 {0} 失败：{1}" -f $target, $_.Exception.Message)
    return ''
  } finally {
    Remove-Item -LiteralPath $staging -Recurse -Force -ErrorAction SilentlyContinue
  }
  return $target
}

#: 幂等把 koven 命令目录写进 **HKCU 用户 PATH**（系统 PATH 一个字都不动）。
function Ensure-UserPath([string]$Directory) {
  if (-not $Directory) { return }
  #: CI / 单测用：不允许改真实用户 PATH（正常安装不设这个变量）。
  if ($env:KOVEN_SKIP_USER_PATH -eq '1') {
    Write-Warn ("已跳过写用户 PATH（KOVEN_SKIP_USER_PATH=1）：{0}" -f $Directory)
    return
  }
  $current = ''
  try { $current = [string][Environment]::GetEnvironmentVariable('Path', 'User') } catch { $current = '' }
  $entries = @()
  if ($current) { $entries = @($current -split ';' | Where-Object { $_.Trim() }) }
  $normalized = $Directory.TrimEnd('\', '/')
  foreach ($entry in $entries) {
    if ($entry.TrimEnd('\', '/') -ieq $normalized) {
      Write-Ok ("用户 PATH 已包含 {0}（幂等，不重复写）" -f $Directory)
      if (-not (($env:PATH -split ';') -contains $Directory)) {
        $env:PATH = $Directory + ';' + $env:PATH
      }
      return
    }
  }
  $updated = (@($entries) + $Directory) -join ';'
  try {
    [Environment]::SetEnvironmentVariable('Path', $updated, 'User')
  } catch {
    Write-Warn ("写 HKCU 用户 PATH 失败：{0}；可手动把 {1} 加进用户 PATH" -f $_.Exception.Message, $Directory)
    return
  }
  $env:PATH = $Directory + ';' + $env:PATH
  Write-Ok ("已把 {0} 加进用户 PATH（新终端生效）" -f $Directory)
}

#: 探测显式解释器：返回 { ExePath, Version } 或 $null。
function Get-PythonProbe([string]$Exe) {
  # 注意：PS 5.1 传给原生程序的参数会把双引号吃掉，所以 Python 代码里只用单引号。
  $probe = "import sys; print('%d.%d.%d' % sys.version_info[:3])"
  $result = Invoke-NativeCapture @($Exe, '-c', $probe)
  if ($result.Code -ne 0) { return $null }
  foreach ($line in ($result.Output -split "`r?`n")) {
    $text = $line.Trim()
    if ($text -match '^\d+\.\d+\.\d+$') {
      return [pscustomobject]@{ ExePath = $Exe; Version = $text }
    }
  }
  return $null
}

#: requires-python = ">=3.11,<3.14"：别的版本装 wheel 会被 uv 直接拒绝，提前说清。
function Test-PythonSupported([string]$PythonVersion) {
  $parts = $PythonVersion.Split('.')
  if ($parts.Count -lt 2) { return $false }
  $major = 0
  $minor = 0
  if (-not [int]::TryParse($parts[0], [ref]$major)) { return $false }
  if (-not [int]::TryParse($parts[1], [ref]$minor)) { return $false }
  return (($major -eq 3) -and ($minor -ge 11) -and ($minor -le 13))
}

#: 在 <home>\runtime\python 里找 uv 托管的解释器。
#: **不用 `uv python find`**：它会搜到用户级 %APPDATA%\uv\python 里的旧解释器，
#: 结果就是「以为装在家目录、实际仍在用用户环境」。
function Get-ManagedPythonExe {
  if (-not $script:PythonDir -or -not (Test-Path -LiteralPath $script:PythonDir)) { return '' }
  # 排除 Lib\venv 里的模板 stub 与 Scripts 下的包装器：它们不是可用的解释器（uv 会拒收）。
  $candidates = @(Get-ChildItem -LiteralPath $script:PythonDir -Recurse -Filter 'python.exe' -File -ErrorAction SilentlyContinue |
    Where-Object { $_.FullName -notmatch '\\Lib\\venv\\' -and $_.FullName -notmatch '\\Scripts\\' } |
    Sort-Object { ($_.FullName -split '\\').Count }, FullName)
  foreach ($candidate in $candidates) {
    if ($candidate.FullName -match '\\cpython-|\\pypy-') { return $candidate.FullName }
  }
  if ($candidates.Count -gt 0) { return $candidates[0].FullName }
  return ''
}

#: 从 `uv tool list` 读已装版本（首行形如 `koven-agent v0.2.4`）。
function Get-ToolVersion([string]$UvExe) {
  if (-not $UvExe) { return '' }
  $result = Invoke-NativeCapture @($UvExe, 'tool', 'list')
  if ($result.Code -ne 0) { return '' }
  $text = [string]$result.Output
  $pattern = '^\s*' + [regex]::Escape($DistName) + '\s+v?([0-9][^\s]*)\s*$'
  foreach ($line in ($text -split "`r?`n")) {
    if ($line -match $pattern) { return $Matches[1] }
  }
  return ''
}

#: wheel 文件名 -> 版本（koven_agent-0.2.4-py3-none-any.whl -> 0.2.4）；读不到返回空。
function Get-WheelVersion([string]$Path) {
  $name = [System.IO.Path]::GetFileName($Path)
  if ($name -match '^koven_agent-([0-9][^-]*)-.*\.whl$') { return $Matches[1] }
  return ''
}

#: Release tag 归一化：0.1.0 -> v0.1.0；已经是 v 开头或用 other tag 则原样。
function Get-ReleaseTag([string]$Value) {
  $text = $Value.Trim()
  if (-not $text) { return '' }
  if ($text -match '^\d') { return ('v' + $text) }
  return $text
}

#: 从 Release 拿 wheel：gh -> GITHUB_TOKEN -> 匿名；失败返回 $null 并留下 $script:ReleaseNote。
function Resolve-ReleaseWheel([string]$DestDir) {
  $script:ReleaseNote = ''
  $tag = Get-ReleaseTag $Version
  $tagArgs = @()
  if ($tag) { $tagArgs = @($tag) }

  # 1) 本机 gh（私有仓库只要 gh auth login 过就能下，不需要额外 token）
  if (Get-Command 'gh' -ErrorAction SilentlyContinue) {
    $argv = @('gh', 'release', 'download') + $tagArgs + @(
      '--repo', $RepoSlug, '--pattern', $WheelPattern, '--dir', $DestDir, '--clobber'
    )
    $code = Invoke-NativeStream $argv
    if ($code -eq 0) {
      $file = Get-ChildItem -LiteralPath $DestDir -Filter $WheelPattern -File -ErrorAction SilentlyContinue |
        Sort-Object Name -Descending | Select-Object -First 1
      if ($file) { return $file.FullName }
      $script:ReleaseNote = 'gh release download 成功但没有产出 wheel'
    } else {
      $script:ReleaseNote = ("gh release download 退出码 {0}（tag 不存在 / 未登录 / 无仓库读权限）" -f $code)
    }
  } else {
    $script:ReleaseNote = 'PATH 上没有 gh'
  }

  # 2) GITHUB_TOKEN + GitHub API
  $token = [string]$env:GITHUB_TOKEN
  if ($token) {
    $api = "https://api.github.com/repos/$RepoSlug/releases/latest"
    if ($tag) { $api = "https://api.github.com/repos/$RepoSlug/releases/tags/$tag" }
    $headers = @{
      'Accept' = 'application/vnd.github+json'
      'Authorization' = "Bearer $token"
      'User-Agent' = 'koven-install-ps1'
    }
    try {
      $release = Invoke-RestMethod -Uri $api -Headers $headers -TimeoutSec 60
      $asset = @($release.assets | Where-Object { $_.name -like $WheelPattern }) | Select-Object -First 1
      if ($null -eq $asset) {
        $script:ReleaseNote = ("Release {0} 里没有 {1}" -f $release.tag_name, $WheelPattern)
      } else {
        $target = Join-Path $DestDir $asset.name
        Write-Host ("==> GitHub Release（GITHUB_TOKEN）：{0}" -f $asset.name) -ForegroundColor Gray
        $downloadHeaders = @{
          'Accept' = 'application/octet-stream'
          'Authorization' = "Bearer $token"
          'User-Agent' = 'koven-install-ps1'
        }
        Invoke-WebRequest -Uri $asset.url -Headers $downloadHeaders -OutFile $target -TimeoutSec 900
        if ((Test-Path -LiteralPath $target) -and ((Get-Item -LiteralPath $target).Length -gt 0)) {
          return $target
        }
        $script:ReleaseNote = 'GITHUB_TOKEN 下载得到的文件为空'
      }
    } catch {
      $script:ReleaseNote = ("GITHUB_TOKEN 下载失败：{0}" -f $_.Exception.Message)
    }
  } elseif (-not $script:ReleaseNote) {
    $script:ReleaseNote = '没有 gh、也没有 GITHUB_TOKEN'
  }

  # 3) 匿名（仓库公开后可用；私有仓库这里必然 404）
  $anonApi = "https://api.github.com/repos/$RepoSlug/releases/latest"
  if ($tag) { $anonApi = "https://api.github.com/repos/$RepoSlug/releases/tags/$tag" }
  try {
    $release = Invoke-RestMethod -Uri $anonApi -Headers @{ 'User-Agent' = 'koven-install-ps1' } -TimeoutSec 30
    $asset = @($release.assets | Where-Object { $_.name -like $WheelPattern }) | Select-Object -First 1
    if ($null -ne $asset) {
      $target = Join-Path $DestDir $asset.name
      Write-Host ("==> GitHub Release（匿名）：{0}" -f $asset.name) -ForegroundColor Gray
      Invoke-WebRequest -Uri $asset.browser_download_url -OutFile $target -TimeoutSec 900
      if ((Test-Path -LiteralPath $target) -and ((Get-Item -LiteralPath $target).Length -gt 0)) {
        return $target
      }
    }
    if (-not $script:ReleaseNote) { $script:ReleaseNote = '匿名下载拿不到 wheel' }
  } catch {
    if (-not $script:ReleaseNote) {
      $script:ReleaseNote = ("匿名下载失败（私有仓库属正常）：{0}" -f $_.Exception.Message)
    }
  }
  return $null
}

#: 装完后的 koven：先看 <home>\bin（UV_TOOL_BIN_DIR），再 PATH，最后 `uv tool dir --bin`。
function Resolve-KovenExe([string]$UvExe) {
  $binDirs = @()
  if ($script:BinDir) { $binDirs += $script:BinDir }
  $onPath = Get-Command 'koven' -ErrorAction SilentlyContinue
  if ($null -ne $onPath) {
    if ($onPath.Path) { $binDirs += (Split-Path -Parent $onPath.Path) }
    elseif ($onPath.Source) { $binDirs += (Split-Path -Parent $onPath.Source) }
  }
  if ($UvExe) {
    $dirResult = Invoke-NativeCapture @($UvExe, 'tool', 'dir', '--bin')
    if ($dirResult.Code -eq 0) {
      $bin = ($dirResult.Output -split "`r?`n" | Where-Object { $_.Trim() } | Select-Object -First 1)
      if ($bin) { $binDirs += $bin.Trim() }
    }
  }
  foreach ($dir in $binDirs) {
    foreach ($name in @('koven.exe', 'koven.cmd', 'koven.bat')) {
      $candidate = Join-Path $dir $name
      if (Test-Path -LiteralPath $candidate -PathType Leaf) { return $candidate }
    }
  }
  return ''
}

#: koven 命令所在目录（新终端找不到 koven 时提示加 PATH）。
function Get-UvBinHint([string]$UvExe) {
  if ($script:BinDir) { return $script:BinDir }
  if ($env:UV_TOOL_BIN_DIR) { return $env:UV_TOOL_BIN_DIR }
  if ($UvExe) {
    $dirResult = Invoke-NativeCapture @($UvExe, 'tool', 'dir', '--bin')
    if ($dirResult.Code -eq 0) {
      $bin = ($dirResult.Output -split "`r?`n" | Where-Object { $_.Trim() } | Select-Object -First 1)
      if ($bin) { return $bin.Trim() }
    }
  }
  return (Join-Path $script:RuntimeRoot 'bin')
}

# ---------------------------------------------------------------------------
# 参数校验放在最前面：参数错是 exit 2，不是「安装失败」。
if (-not (@('auto', 'release', 'git') -contains $Source)) {
  Write-Err ("-Source must be auto / release / git, got: {0}" -f $Source)
  exit 2
}

$wheelFull = ''
$targetVersion = ''
if ($WheelPath) {
  $wheelFull = $WheelPath
  try { $wheelFull = [System.IO.Path]::GetFullPath($WheelPath) } catch { }
  if (-not (Test-Path -LiteralPath $wheelFull -PathType Leaf)) {
    Write-Err ("-WheelPath not found: {0}" -f $wheelFull)
    exit 2
  }
  if ([System.IO.Path]::GetExtension($wheelFull) -ine '.whl') {
    Write-Err ("-WheelPath must be .whl: {0}" -f $wheelFull)
    exit 2
  }
  $targetVersion = Get-WheelVersion $wheelFull
}

#: -Python accepts either a version string (managed by uv) or a full interpreter path.
$pythonSpec = ''
$pythonExe = ''
if ($Python) {
  if ($Python -match '[\\/]' -or $Python -like '*.exe') {
    $pythonExe = $Python
    try { $pythonExe = [System.IO.Path]::GetFullPath($Python) } catch { }
    if (-not (Test-Path -LiteralPath $pythonExe -PathType Leaf)) {
      Write-Err ("-Python path not found: {0}" -f $pythonExe)
      exit 2
    }
  } elseif ($Python -match '^\d+\.\d+(\.\d+)?$') {
    if (-not (Test-PythonSupported $Python)) {
      Write-Err ("-Python {0} is outside 3.11–3.13 (backend/pyproject.toml requires-python = '>=3.11,<3.14')" -f $Python)
      exit 2
    }
    $pythonSpec = $Python
  } else {
    Write-Err ("-Python accepts a version (e.g. 3.12) or full python.exe path, got: {0}" -f $Python)
    exit 2
  }
}

Write-Host 'koven-agent installer (self-managed uv + Python 3.12 + koven setup)' -ForegroundColor White
$modeText = 'CLI only (-Desktop to include desktop shell)'
if ($Desktop) { $modeText = 'CLI + desktop shell (local build via managed Node)' }
elseif ($Prebuilt) { $modeText = 'CLI + desktop shell (prebuilt zip)' }
Write-Host ("  mode: {0}" -f $modeText) -ForegroundColor DarkGray
$homeLabel = if ($HomeDir) { $HomeDir } elseif ($env:KOVEN_HOME) { $env:KOVEN_HOME } else { Join-Path $env:LOCALAPPDATA Koven }
Write-Host ("  home: {0}" -f $homeLabel) -ForegroundColor DarkGray
if ($DryRun) { Write-Host '  dry-run: inspection & plan only (no files modified)' -ForegroundColor Yellow }
if ($Version) { Write-Host ("  target:  {0}" -f (Get-ReleaseTag $Version)) -ForegroundColor DarkGray }

#: 数据根：-Home 优先，其次 KOVEN_HOME，最后 %LOCALAPPDATA%\Koven。
#: 工具链四个落点都从它派生（与 backend `storage.toolchain.managed_uv_paths` 一致）。
$script:RuntimeRoot = if ($HomeDir) { $HomeDir } elseif ($env:KOVEN_HOME) { $env:KOVEN_HOME } else { Join-Path $env:LOCALAPPDATA 'Koven' }
$script:UvDir = Join-Path $script:RuntimeRoot 'runtime\uv'
$script:PythonDir = Join-Path $script:RuntimeRoot 'runtime\python'
$script:ToolDir = Join-Path $script:RuntimeRoot 'runtime\uv-tools'
$script:BinDir = Join-Path $script:RuntimeRoot 'bin'
$script:UvCacheDir = Join-Path $script:RuntimeRoot 'cache\uv'

#: uv 全套环境变量：**每条 uv 命令都必须带着**。少一个（尤其 UV_TOOL_DIR /
#: UV_PYTHON_INSTALL_DIR）uv 就会写回 %APPDATA%\uv 或用户级 .local，等于又借了用户环境。
$env:UV_PYTHON_INSTALL_DIR = $script:PythonDir
$env:UV_TOOL_DIR = $script:ToolDir
$env:UV_TOOL_BIN_DIR = $script:BinDir
$env:UV_CACHE_DIR = $script:UvCacheDir

if ($Verbose) {
  Write-Host '  toolchain paths:' -ForegroundColor Gray
  Write-Host ("    uv:         {0}" -f $script:UvDir) -ForegroundColor Gray
  Write-Host ("    Python:     {0}" -f $script:PythonDir) -ForegroundColor Gray
  Write-Host ("    tool venv:  {0}" -f $script:ToolDir) -ForegroundColor Gray
  Write-Host ("    koven bin:  {0}" -f $script:BinDir) -ForegroundColor Gray
}

# === 1. uv ===
$sw = [System.Diagnostics.Stopwatch]::StartNew()
Write-Step 1 'runtime/uv' 'checking managed uv'
$uvExe = Get-HomeUvExe
$uvUsable = Test-UvUsable $uvExe
if ($uvUsable) {
  $uvVersionProbe = Invoke-NativeCapture @($uvExe, '--version')
  Write-StepDone 1 'runtime/uv' ("{0} (cached)" -f ([string]$uvVersionProbe.Output).Trim()) $sw
} else {
  if ($uvExe) {
    Write-Warn ("{0} failed to execute; reinstalling standalone uv" -f $uvExe)
  }
  $manualUv = @(
    ('Invoke-WebRequest -Uri "{0}" -OutFile uv.zip -UseBasicParsing' -f $UvStandaloneUrl),
    ('Expand-Archive uv.zip -DestinationPath "{0}" -Force' -f $script:UvDir),
    ('# Re-run this installer after placing uv.exe in {0}' -f $script:UvDir)
  )
  if ($DryRun) {
    Write-Host '==> uv not installed: would download standalone archive' -ForegroundColor Gray
    Write-Plan ('download ' + $UvStandaloneUrl)
    Write-Plan ('extract uv.exe -> ' + $script:UvDir)
    $uvExe = Join-Path $script:UvDir 'uv.exe'
  } else {
    $uvExe = Install-ManagedUv
    if (-not $uvExe -or -not (Test-UvUsable $uvExe)) {
      Fail-Step '[1/6] runtime/uv' ('failed to download or run {0}' -f $UvStandaloneUrl) $manualUv
    }
    $uvUsable = $true
    Write-StepDone 1 'runtime/uv' ("installed -> {0}" -f $uvExe) $sw
  }
}

# === 2. uv managed Python ===
$sw = [System.Diagnostics.Stopwatch]::StartNew()
Write-Step 2 'runtime/python' ("checking Python {0}" -f $(if ($pythonExe) { $pythonExe } else { $pythonSpec }))
if ($pythonExe) {
  $probe = Get-PythonProbe $pythonExe
  if ($null -eq $probe) {
    Fail-Step '[2/6] runtime/python' ("-Python executable failed to run: {0}" -f $pythonExe) @(
      (Format-Command @($pythonExe, '--version')),
      'uv python install 3.12'
    )
  }
  if (-not (Test-PythonSupported $probe.Version)) {
    Fail-Step '[2/6] runtime/python' ("-Python is {0}, requires 3.11–3.13" -f $probe.Version) @(
      'uv python install 3.12'
    )
  }
  Write-StepDone 2 'runtime/python' ("Python {0} (explicit)" -f $probe.Version) $sw
} else {
  $managed = Get-ManagedPythonExe
  if ($managed) {
    Write-StepDone 2 'runtime/python' ("Python {0} (cached)" -f $pythonSpec) $sw
  } else {
    if ($DryRun) {
      Write-Host ("==> dry-run: Python {0} missing, would install into {1}" -f $pythonSpec, $script:PythonDir) -ForegroundColor Gray
      Write-Plan (Format-Command @($uvExe, 'python', 'install', '--no-bin', $pythonSpec))
      $managed = Join-Path $script:PythonDir ("cpython-{0}-windows-x86_64-none\python.exe" -f $pythonSpec)
    } else {
      $pyResult = Invoke-NativeQuiet @($uvExe, 'python', 'install', '--no-bin', $pythonSpec) -PassThruOnFailure
      $code = $pyResult.Code
      if ($code -ne 0) {
        Fail-Step '[2/6] runtime/python' ("uv python install exited {0}" -f $code) @(
          (Format-Command @($uvExe, 'python', 'install', '--no-bin', $pythonSpec)),
          ('# check target dir: {0}' -f $script:PythonDir),
          '# if behind a proxy/mirror, set UV_PYTHON_INSTALL_MIRROR'
        )
      }
      $managed = Get-ManagedPythonExe
      if (-not $managed) {
        Fail-Step '[2/6] runtime/python' ("python.exe missing under {0} after install" -f $script:PythonDir) @(
          (Format-Command @($uvExe, 'python', 'install', '--no-bin', $pythonSpec)),
          ('Get-ChildItem -Recurse "{0}" -Filter python.exe' -f $script:PythonDir)
        )
      }
      Write-StepDone 2 'runtime/python' ("installed Python {0}" -f $pythonSpec) $sw
    }
  }
  $pythonExe = $managed
}

# === 3. koven-agent CLI ===
$sw = [System.Diagnostics.Stopwatch]::StartNew()
Write-Step 3 'koven-agent' 'resolving package source'
$wheelSource = ''
$sourcePending = $false
$releaseTempDir = ''
if ($wheelFull) {
  $wheelSource = $wheelFull
  Write-Ok ("source: local wheel {0} (version {1})" -f $wheelFull, $(if ($targetVersion) { $targetVersion } else { 'unknown' }))
} elseif ($Source -eq 'git') {
  $wheelSource = $GitSource
  Write-Ok ("source: git {0}" -f $GitSource)
} else {
  $releaseDir = Join-Path ([System.IO.Path]::GetTempPath()) ('koven-install-wheel-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
  if ($DryRun) {
    Write-Host '==> plan: fetch release wheel from GitHub Releases (not downloaded in dry-run)' -ForegroundColor Gray
    Write-Plan ('1) gh release download --repo {0} --pattern "{1}" -D <temp-dir>' -f $RepoSlug, $WheelPattern)
    Write-Plan ('   asset URL: {0}/<tag>/koven_agent-<version>-py3-none-any.whl' -f $ReleaseDownloadBase)
    Write-Plan '2) GITHUB_TOKEN + GitHub API release asset lookup'
    Write-Plan '3) unauthenticated GitHub API (public repository)'
    if ($Source -eq 'auto') {
      Write-Plan ('fallback -> git source: ' + $GitSource)
    } else {
      Write-Plan 'if unavailable -> fail (-Source release disables git fallback)'
    }
    $sourcePending = $true
  } else {
    New-Item -ItemType Directory -Path $releaseDir -Force | Out-Null
    $releaseTempDir = $releaseDir
    $wheelSource = Resolve-ReleaseWheel $releaseDir
    if ($wheelSource) {
      $targetVersion = Get-WheelVersion $wheelSource
      Write-Ok ("source: GitHub Release wheel {0} (version {1})" -f $wheelSource, $(if ($targetVersion) { $targetVersion } else { 'unknown' }))
    } else {
      if ($script:ReleaseNote) { Write-Warn ("release wheel unavailable: {0}" -f $script:ReleaseNote) }
      if ($Source -eq 'release') {
        $failTag = Get-ReleaseTag $Version
        if (-not $failTag) { $failTag = '<tag> (e.g. v0.2.4)' }
        Fail-Step '[3/6] koven-agent' '-Source release requires a GitHub Release wheel' @(
          'gh release download --repo zhic49280-oss/koven --pattern "koven_agent-*.whl" -D .',
          ('Invoke-WebRequest -Uri "{0}/{1}/koven_agent-<version>-py3-none-any.whl" -Headers @{{Authorization="Bearer $env:GITHUB_TOKEN"}} -OutFile .' -f $ReleaseDownloadBase, $failTag),
          ('uv tool install --python "{0}" --from .\koven_agent-<version>-py3-none-any.whl {1}' -f $pythonExe, $DistName),
          ('uv tool install --python "{0}" --from "{1}" {2}' -f $pythonExe, $GitSource, $DistName)
        )
      }
      $wheelSource = $GitSource
      Write-Ok ("fallback source: git {0}" -f $GitSource)
    }
  }
}

$installedVersion = ''
if (-not $DryRun) {
  $installedVersion = Get-ToolVersion $uvExe
}
if ($installedVersion) {
  Write-Ok ("installed: {0} {1}" -f $DistName, $installedVersion)
}

$installAction = 'install'
if ($installedVersion) {
  if ($Force) {
    $installAction = 'reinstall'
  } elseif ($targetVersion -and ($installedVersion -eq $targetVersion)) {
    $installAction = 'skip'
  } else {
    $installAction = 'upgrade'
  }
}

if ($sourcePending) {
  $common = @($uvExe, 'tool', 'install', '--python', $pythonExe)
  if ($installAction -ne 'install') { $common += '--force' }
  Write-Plan ('on release wheel: ' + (Format-Command (@($common) + @('--from', '<downloaded koven_agent-*.whl>', $DistName))))
  if ($Source -eq 'auto') {
    Write-Plan ('on git fallback:   ' + (Format-Command (@($common) + @('--from', $GitSource, $DistName))))
  }
} elseif ($wheelSource) {
  $installArgv = @($uvExe, 'tool', 'install', '--python', $pythonExe, '--force')
  $installArgv += @('--from', $wheelSource, $DistName)

  if ($installAction -eq 'skip') {
    Write-StepDone 3 'koven-agent' ("{0} already installed, skipped (-Force to reinstall)" -f $installedVersion) $sw
  } elseif ($DryRun) {
    Write-Plan ('will run: ' + (Format-Command $installArgv))
  } else {
    $result = Invoke-NativeQuiet $installArgv -PassThruOnFailure
    $code = $result.Code
    if ($code -ne 0) {
      $manual = @(
        (Format-Command $installArgv),
        ('uv python install {0}' -f $pythonSpec),
        ('uv tool install --python "{0}" --from "{1}" {2}' -f $pythonExe, $GitSource, $DistName),
        'uv tool dir --bin',
        '# Inspect uv stderr above (network / PyPI / repo access)'
      )
      Fail-Step '[3/6] koven-agent' ("uv tool install exited {0}" -f $code) $manual
    }
    Write-StepDone 3 'koven-agent' ("installed {0}" -f $(if ($targetVersion) { $targetVersion } else { $DistName })) $sw
    Ensure-UserPath $script:BinDir
  }
} else {
  Write-Plan 'no package source selected (pass -WheelPath or -Source)'
}

if ($releaseTempDir -and -not $DryRun) {
  if (Test-Path -LiteralPath $releaseTempDir) {
    Remove-Item -LiteralPath $releaseTempDir -Recurse -Force -ErrorAction SilentlyContinue
  }
}

# === 4. koven setup ===
$sw = [System.Diagnostics.Stopwatch]::StartNew()
Write-Step 4 'setup' 'initializing home & runtimes'
$kovenExe = ''
if ($uvUsable -or (-not $DryRun)) {
  $kovenExe = Resolve-KovenExe $uvExe
}
if (-not $kovenExe) {
  if ($DryRun) {
    $kovenExe = 'koven'
  } else {
    $manual = @(
      'uv tool dir --bin',
      'uv tool install --python "<uv-managed Python 3.12>" --from "git+ssh://git@github.com/zhic49280-oss/koven.git@main#subdirectory=backend" koven-agent',
      'koven --version',
      ('# add ' + (Get-UvBinHint $uvExe) + ' to user PATH and open a new terminal')
    )
    Fail-Step '[4/6] setup' 'uv tool install completed but koven.exe was not found' $manual
  }
}

if ($SkipSetup) {
  Write-StepDone 4 'setup' 'skipped (-SkipSetup)' $sw
} else {
  $setupArgv = @($kovenExe, 'setup', '--no-desktop')
  if ($HomeDir) { $setupArgv += @('--home', $HomeDir) }
  $manualSetup = @()
  $manualSetup += (Format-Command $setupArgv)
  $manualSetup += (Format-Command (@($kovenExe, 'setup-browser')))
  $manualSetup += (Format-Command (@($kovenExe, 'doctor')))
  if ($DryRun) {
    Write-Plan ('will run: ' + (Format-Command $setupArgv))
  } else {
    if ($Verbose) { Write-Cmd (Format-Command $setupArgv) }
    $setupResult = Invoke-NativeQuiet $setupArgv -PassThruOnFailure
    $code = $setupResult.Code
    if ($code -ne 0) {
      Fail-Step '[4/6] setup' ("exit {0}" -f $code) $manualSetup
    }
    Write-StepDone 4 'setup' 'home / secrets / runtimes' $sw
  }
}

# === 5. desktop shell (optional) ===
$sw = [System.Diagnostics.Stopwatch]::StartNew()
Write-Step 5 'desktop' 'checking desktop option'
if (-not $Desktop -and -not $Prebuilt) {
  Write-StepDone 5 'desktop' 'skipped (-Desktop to install)' $sw
} elseif ($DryRun) {
  if ($Prebuilt) {
    Write-Plan 'download koven-desktop-*-win-x64-unpacked.zip, then run koven desktop install --from <zip>'
  } else {
    Write-Plan 'download source tarball, build with managed Node, then run koven desktop install --build'
  }
} else {
  $desktopArgv = @($kovenExe, 'desktop', 'install', '--force')
  if ($HomeDir) { $desktopArgv += @('--home', $HomeDir) }
  if ($NoShortcut) { $desktopArgv += '--no-shortcut' }
  if (-not $Prebuilt) { $desktopArgv += '--build' }
  if ($Verbose) {
    Write-Cmd (Format-Command $desktopArgv)
    $code = Invoke-NativeStream $desktopArgv
  } else {
    $desktopResult = Invoke-NativeQuiet $desktopArgv -PassThruOnFailure
    $code = $desktopResult.Code
  }
  if ($code -ne 0) {
    Fail-Step '[5/6] desktop' ("exit {0}" -f $code) @(
      (Format-Command $desktopArgv),
      (Format-Command @($kovenExe, 'desktop', 'install', '--from', '<zip>', '--no-shortcut'))
    )
  }
  Write-StepDone 5 'desktop' 'installed' $sw
}

# === 6. verify ===
$sw = [System.Diagnostics.Stopwatch]::StartNew()
Write-Step 6 'verify' 'checking koven CLI'
if ($DryRun) {
  Write-Plan 'will run: koven --version'
  Write-Host ''
  Write-Host 'Dry-run complete: no files were modified. Re-run without -DryRun to apply.' -ForegroundColor Yellow
  exit 0
}

$versionCheck = Invoke-NativeCapture @($kovenExe, '--version')
if ($versionCheck.Code -ne 0) {
  Fail-Step '[6/6] verify' ("koven --version exited {0}" -f $versionCheck.Code) @(
    (Format-Command @($kovenExe, '--version')),
    ('# add ' + (Get-UvBinHint $uvExe) + ' to user PATH and open a new terminal')
  )
}
$versionText = ([string]$versionCheck.Output).Trim()
Write-StepDone 6 'verify' ("koven --version: {0}" -f $versionText) $sw

Write-Host ''
$newVersion = ($versionText -replace '^koven\s+', '')
if ($installedVersion -and ($installedVersion -ne $newVersion)) {
  Write-Host ("✓ Koven ready ({0} -> {1})" -f $installedVersion, $newVersion) -ForegroundColor Green
} else {
  Write-Host ("✓ Koven {0} ready" -f $newVersion) -ForegroundColor Green
}
Write-Host '  koven doctor   # diagnostics' -ForegroundColor Gray
Write-Host '  koven serve    # start server + Web UI' -ForegroundColor Gray
if ($Verbose) {
  Write-Host ''
  Write-Host ("Toolchain ({0}):" -f $script:RuntimeRoot) -ForegroundColor Gray
  Write-Host ("  uv:         {0}" -f (Join-Path $script:UvDir 'uv.exe')) -ForegroundColor Gray
  Write-Host ("  Python:     {0}" -f $script:PythonDir) -ForegroundColor Gray
  Write-Host ("  tool venv:  {0}" -f $script:ToolDir) -ForegroundColor Gray
  Write-Host ("  koven bin:  {0}" -f $script:BinDir) -ForegroundColor Gray
}
Write-Host ''
Write-Host '  koven update   # upgrade CLI' -ForegroundColor Gray
if (-not (Get-Command 'koven' -ErrorAction SilentlyContinue)) {
  Write-Host ("Note: koven is not yet on current shell PATH; open a new terminal ({0} added to user PATH)." -f $script:BinDir) -ForegroundColor Yellow
}
exit 0

