<#
.SYNOPSIS
  Koven 一键安装：uv 自带 Python 3.12 → uv tool 装 CLI → 跑 koven setup。

.DESCRIPTION
  与 Hermes 安装器同一套语义：**不让用户先装系统 Python，也不用 pipx**。
  机器上只有 Python 3.14 也能装，因为解释器由 uv 自己下载、自己保管。

  只做五步，任何一步失败都打印「可复制的手动命令」并以 1 退出：

    1) 就绪 uv：PATH 上的 uv 能跑就直接用；没有就装官方 uv
       （Windows：先 `winget install -e --id astral-sh.uv`，失败再
       `irm https://astral.sh/uv/install.ps1 | iex`）。
    2) 拿托管解释器：`uv python install 3.12`（uv 下载 CPython，落在 uv 自己的
       目录，不碰系统 Python），再 `uv python find 3.12` 取真实解释器路径。
    3) 装 CLI（发行版名 dev-swarm-backend，console script 叫 koven）：
         uv tool install --python <解释器> --from <wheel 或 git 地址> dev-swarm-backend
       优先 GitHub Release 的 dev_swarm_backend-*.whl（本机 gh → GITHUB_TOKEN → 匿名），
       拿不到时（或 -Source git）退回 git+ssh 子目录源码。
       幂等：已装同版本跳过；旧版加 --force 原地换新；-Force 强制重装。
    4) 初始化：`koven setup`（建家目录 / 迁密钥 / 装浏览器 / 装桌面壳）；
       -Home 透传成 --home，-NoDesktop 透传成 --no-desktop。
    5) 验收：`koven --version`。

  仓库是私有的：Release 资源需要本机 `gh auth login` 或 GITHUB_TOKEN（有仓库读权限），
  否则第 3 步回退 git+ssh（要求 SSH key 可用）。两条路都不通才判失败。

  -DryRun 只读：做环境探测与来源规划，打印将要执行的命令，不装任何东西、不建目录。

  退出码：0 = 成功（或 DryRun 规划完成）；1 = 某一步失败；2 = 参数/用法错误。

.PARAMETER Home
  数据根，透传给 `koven setup --home`。空 = 用 CLI 默认（DEV_SWARM_HOME / %LOCALAPPDATA%\Koven）。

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

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\install.ps1

.EXAMPLE
  # 指定数据目录，不装桌面壳
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\install.ps1 -Home D:\koven-data -NoDesktop

.EXAMPLE
  # 离线：用本地真实 wheel
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\install.ps1 `
      -WheelPath .tmp\release\wheel\dev_swarm_backend-0.2.4-py3-none-any.whl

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
  [switch]$NoDesktop,
  [switch]$Force,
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
$DistName = 'dev-swarm-backend'
$WheelPattern = 'dev_swarm_backend-*.whl'
#: 默认下载地址就是 GitHub Release 资产 URL（私有仓库带 GITHUB_TOKEN / 本机 gh 认证）：
#: https://github.com/<owner>/<repo>/releases/download/<tag>/dev_swarm_backend-<版本>-py3-none-any.whl
$ReleaseDownloadBase = "https://github.com/$RepoSlug/releases/download"

function Write-Step([int]$Number, [string]$Text) {
  Write-Host ''
  Write-Host ("=== {0}. {1} ===" -f $Number, $Text) -ForegroundColor Cyan
}

function Write-Ok([string]$Text) { Write-Host ("[OK] {0}" -f $Text) -ForegroundColor Green }
function Write-Warn([string]$Text) { Write-Host ("[警告] {0}" -f $Text) -ForegroundColor Yellow }
function Write-Err([string]$Text) { Write-Host ("[失败] {0}" -f $Text) -ForegroundColor Red }
function Write-Plan([string]$Text) { Write-Host ("  [DryRun] {0}" -f $Text) -ForegroundColor DarkCyan }
function Write-Cmd([string]$Text) { Write-Host ("    $ " + $Text) -ForegroundColor Gray }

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

#: 某一步失败：打印原因 + 可复制命令，统一 exit 1。
function Fail-Step([string]$Step, [string]$Reason, [string[]]$ManualCommands) {
  Write-Err ("{0}失败：{1}" -f $Step, $Reason)
  if ($ManualCommands.Count -gt 0) {
    Write-Host '  可以手动执行（复制即用）：' -ForegroundColor Yellow
    foreach ($line in $ManualCommands) {
      Write-Host ('    ' + $line) -ForegroundColor Yellow
    }
  }
  Write-Host '  修好后重跑同一条安装命令即可（已完成的步骤会跳过）。' -ForegroundColor Yellow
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

#: 找 uv：PATH 优先，其次官方安装器的落点（刚装完当前进程 PATH 还是旧的）。
function Get-UvExe {
  $onPath = Get-Command 'uv' -ErrorAction SilentlyContinue
  if ($null -ne $onPath) {
    if ($onPath.Source) { return $onPath.Source }
    if ($onPath.Path) { return $onPath.Path }
    return 'uv'
  }
  $candidates = @()
  if ($env:USERPROFILE) { $candidates += (Join-Path $env:USERPROFILE '.local\bin\uv.exe') }
  if ($env:LOCALAPPDATA) { $candidates += (Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Links\uv.exe') }
  if ($env:CARGO_HOME) { $candidates += (Join-Path $env:CARGO_HOME 'bin\uv.exe') }
  foreach ($candidate in $candidates) {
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

#: 装官方 uv：winget 优先，失败再走 astral 的安装脚本。返回是否装成。
function Install-Uv {
  $winget = Get-Command 'winget' -ErrorAction SilentlyContinue
  if ($null -ne $winget) {
    $wingetArgv = @(
      'winget', 'install', '-e', '--id', 'astral-sh.uv',
      '--accept-source-agreements', '--accept-package-agreements', '--disable-interactivity'
    )
    Write-Host ('==> ' + (Format-Command $wingetArgv)) -ForegroundColor Gray
    $code = Invoke-NativeStream $wingetArgv
    if ($code -eq 0) {
      if ($env:LOCALAPPDATA) {
        $links = Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Links'
        if (Test-Path -LiteralPath $links) { $env:PATH = $env:PATH + ';' + $links }
      }
      $installed = Get-UvExe
      if (Test-UvUsable $installed) { return $true }
      Write-Warn 'winget 报告成功，但当前进程仍调不到 uv（可能 PATH 未刷新），改用官方脚本'
    } else {
      Write-Warn ("winget 装 uv 失败（退出码 {0}），改用官方安装脚本" -f $code)
    }
  }

  #: 官方安装脚本：装到 %USERPROFILE%\.local\bin，并改写当前进程 PATH。
  Write-Host '==> irm https://astral.sh/uv/install.ps1 | iex' -ForegroundColor Gray
  try {
    $installer = Invoke-RestMethod -Uri 'https://astral.sh/uv/install.ps1' -TimeoutSec 120
    Invoke-Expression $installer
  } catch {
    Write-Warn ("官方安装脚本执行失败：{0}" -f $_.Exception.Message)
    return $false
  }
  if ($env:USERPROFILE) {
    $localBin = Join-Path $env:USERPROFILE '.local\bin'
    if (Test-Path -LiteralPath $localBin) { $env:PATH = $env:PATH + ';' + $localBin }
  }
  return (Test-UvUsable (Get-UvExe))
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

#: 取 uv 托管解释器路径：先 `uv python find --managed-python`，再退回普通 `uv python find`。
function Resolve-ManagedPython([string]$UvExe, [string]$Spec) {
  $first = Invoke-NativeCapture @($UvExe, 'python', 'find', '--no-project', '--managed-python', $Spec)
  $second = $null
  if ($first.Code -ne 0) {
    $second = Invoke-NativeCapture @($UvExe, 'python', 'find', '--no-project', $Spec)
  }
  $chosen = $first
  if ($first.Code -ne 0) { $chosen = $second }
  if ($null -eq $chosen) { return '' }
  if ($chosen.Code -ne 0) { return '' }
  foreach ($line in ($chosen.Output -split "`r?`n")) {
    $text = $line.Trim()
    if ($text -match '^[A-Za-z]:[\\/].*\.exe$' -or $text -match '^/.*python[0-9.]*$') { return $text }
  }
  return ''
}

#: 从 `uv tool list` 读已装版本（首行形如 `dev-swarm-backend v0.2.4`）。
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

#: wheel 文件名 -> 版本（dev_swarm_backend-0.2.4-py3-none-any.whl -> 0.2.4）；读不到返回空。
function Get-WheelVersion([string]$Path) {
  $name = [System.IO.Path]::GetFileName($Path)
  if ($name -match '^dev_swarm_backend-([0-9][^-]*)-.*\.whl$') { return $Matches[1] }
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
    Write-Host ('==> GitHub Release（gh）：' + (Format-Command $argv)) -ForegroundColor Gray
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

#: 装完后的 koven：PATH 优先，其次 `uv tool dir --bin`（新装的 bin 目录常常还没进 PATH）。
function Resolve-KovenExe([string]$UvExe) {
  $onPath = Get-Command 'koven' -ErrorAction SilentlyContinue
  if ($null -ne $onPath) {
    if ($onPath.Path) { return $onPath.Path }
    if ($onPath.Source) { return $onPath.Source }
  }
  $binDirs = @()
  if ($UvExe) {
    $dirResult = Invoke-NativeCapture @($UvExe, 'tool', 'dir', '--bin')
    if ($dirResult.Code -eq 0) {
      $bin = ($dirResult.Output -split "`r?`n" | Where-Object { $_.Trim() } | Select-Object -First 1)
      if ($bin) { $binDirs += $bin.Trim() }
    }
  }
  if ($env:USERPROFILE) { $binDirs += (Join-Path $env:USERPROFILE '.local\bin') }
  foreach ($dir in $binDirs) {
    foreach ($name in @('koven.exe', 'koven.cmd', 'koven.bat')) {
      $candidate = Join-Path $dir $name
      if (Test-Path -LiteralPath $candidate -PathType Leaf) { return $candidate }
    }
  }
  return ''
}

#: uv 装出来的 koven 所在目录（新终端找不到 koven 时提示加 PATH）。
function Get-UvBinHint([string]$UvExe) {
  if ($env:UV_TOOL_BIN_DIR) { return $env:UV_TOOL_BIN_DIR }
  if ($UvExe) {
    $dirResult = Invoke-NativeCapture @($UvExe, 'tool', 'dir', '--bin')
    if ($dirResult.Code -eq 0) {
      $bin = ($dirResult.Output -split "`r?`n" | Where-Object { $_.Trim() } | Select-Object -First 1)
      if ($bin) { return $bin.Trim() }
    }
  }
  if ($env:USERPROFILE) { return (Join-Path $env:USERPROFILE '.local\bin') }
  return '%USERPROFILE%\.local\bin'
}

# ---------------------------------------------------------------------------
# 参数校验放在最前面：参数错是 exit 2，不是「安装失败」。
if (-not (@('auto', 'release', 'git') -contains $Source)) {
  Write-Err ("-Source 只接受 auto / release / git，收到：{0}" -f $Source)
  exit 2
}

$wheelFull = ''
$targetVersion = ''
if ($WheelPath) {
  $wheelFull = $WheelPath
  try { $wheelFull = [System.IO.Path]::GetFullPath($WheelPath) } catch { }
  if (-not (Test-Path -LiteralPath $wheelFull -PathType Leaf)) {
    Write-Err ("-WheelPath 不存在：{0}" -f $wheelFull)
    exit 2
  }
  if ([System.IO.Path]::GetExtension($wheelFull) -ine '.whl') {
    Write-Err ("-WheelPath 不是 .whl：{0}" -f $wheelFull)
    exit 2
  }
  $targetVersion = Get-WheelVersion $wheelFull
}

#: -Python 有两种写法：版本号（交给 uv 下载）或解释器全路径（跳过下载）。
$pythonSpec = ''
$pythonExe = ''
if ($Python) {
  if ($Python -match '[\\/]' -or $Python -like '*.exe') {
    $pythonExe = $Python
    try { $pythonExe = [System.IO.Path]::GetFullPath($Python) } catch { }
    if (-not (Test-Path -LiteralPath $pythonExe -PathType Leaf)) {
      Write-Err ("-Python 路径不存在：{0}" -f $pythonExe)
      exit 2
    }
  } elseif ($Python -match '^\d+\.\d+(\.\d+)?$') {
    if (-not (Test-PythonSupported $Python)) {
      Write-Err ("-Python {0} 不在 3.11–3.13 内（backend/pyproject.toml 的 requires-python = '>=3.11,<3.14'）" -f $Python)
      exit 2
    }
    $pythonSpec = $Python
  } else {
    Write-Err ("-Python 只接受版本号（如 3.12）或 python.exe 全路径，收到：{0}" -f $Python)
    exit 2
  }
}

Write-Host 'Koven 一键安装（uv 自带 Python 3.12 + uv tool install + koven setup）' -ForegroundColor White
if ($DryRun) { Write-Host '模式：DryRun（只探测与打印计划，不修改系统）' -ForegroundColor Yellow }
if ($Version) { Write-Host ("目标版本：{0}" -f (Get-ReleaseTag $Version)) }

# === 1. uv ===
Write-Step 1 '就绪 uv（官方安装器，只有 winget / irm 两条路）'
$uvExe = Get-UvExe
$uvUsable = Test-UvUsable $uvExe
if ($uvUsable) {
  $uvVersionProbe = Invoke-NativeCapture @($uvExe, '--version')
  Write-Ok ("uv：{0}（{1}）" -f ([string]$uvVersionProbe.Output).Trim(), $uvExe)
} else {
  if ($uvExe) {
    Write-Warn ("找到了 {0}，但跑不起来；按未安装处理" -f $uvExe)
  }
  $manualUv = @(
    'winget install -e --id astral-sh.uv',
    'irm https://astral.sh/uv/install.ps1 | iex',
    '# 装完重开 PowerShell（或把 %USERPROFILE%\.local\bin 加进 PATH）后重跑本脚本'
  )
  if ($DryRun) {
    Write-Host '==> uv 未安装：实跑时先装 uv' -ForegroundColor Gray
    Write-Plan 'winget install -e --id astral-sh.uv'
    Write-Plan '（winget 不可用 / 失败时）irm https://astral.sh/uv/install.ps1 | iex'
    $uvExe = 'uv'
  } else {
    Write-Host '==> uv 未安装，开始安装' -ForegroundColor Gray
    $ok = Install-Uv
    if (-not $ok) {
      Fail-Step 'uv 安装' 'winget 与官方安装脚本都没能装出可用的 uv' $manualUv
    }
    $uvExe = Get-UvExe
    if (-not (Test-UvUsable $uvExe)) {
      Fail-Step 'uv 安装' '装完仍然调不到 uv（PATH 未刷新）' $manualUv
    }
    $uvUsable = $true
    Write-Ok ("uv 已就绪：{0}" -f $uvExe)
  }
}

# === 2. uv 托管的 Python ===
Write-Step 2 '拿 uv 托管的 Python（不依赖系统 Python）'
# 解释器也放进 Koven 自己的家目录（与 Node/浏览器一致）：不跟本机其它 uv 工具
# 共用一份，卸载时删家目录即可干净。显式设了环境变量则尊重用户选择。
if (-not $env:UV_PYTHON_INSTALL_DIR) {
  $runtimeRoot = if ($HomeDir) { $HomeDir } else { Join-Path $env:LOCALAPPDATA 'Koven' }
  $env:UV_PYTHON_INSTALL_DIR = Join-Path $runtimeRoot 'runtime\python'
  Write-Ok ("Python 安装目录：{0}" -f $env:UV_PYTHON_INSTALL_DIR)
}
if ($pythonExe) {
  $probe = Get-PythonProbe $pythonExe
  if ($null -eq $probe) {
    Fail-Step 'Python 检查' ("-Python 指定的解释器跑不起来：{0}" -f $pythonExe) @(
      (Format-Command @($pythonExe, '--version')),
      'uv python install 3.12'
    )
  }
  if (-not (Test-PythonSupported $probe.Version)) {
    Fail-Step 'Python 检查' ("-Python 是 {0}，需要 3.11–3.13" -f $probe.Version) @(
      'uv python install 3.12'
    )
  }
  Write-Ok ("Python：{0}（{1}，显式指定）" -f $probe.Version, $pythonExe)
} else {
  $managed = ''
  if ($uvUsable -or (-not $DryRun)) {
    # 已经装过就直接用（uv python install 幂等，这里只是省一次网络探测）。
    $managed = Resolve-ManagedPython $uvExe $pythonSpec
  }
  if ($managed) {
    Write-Ok ("Python：uv 托管 {0}（{1}）" -f $pythonSpec, $managed)
  } else {
    if ($DryRun) {
      Write-Host ("==> DryRun：未安装 Python {0}，实跑时由 uv 下载" -f $pythonSpec) -ForegroundColor Gray
      Write-Plan (Format-Command @($uvExe, 'python', 'install', '--no-bin', $pythonSpec))
      $managed = Resolve-ManagedPython $uvExe $pythonSpec
    } else {
      Write-Host ("==> uv python install --no-bin {0}（uv 自己下载 CPython，不碰系统 Python）" -f $pythonSpec) -ForegroundColor Gray
      $code = Invoke-NativeStream @($uvExe, 'python', 'install', '--no-bin', $pythonSpec)
      if ($code -ne 0) {
        Fail-Step 'Python 安装' ("uv python install 退出码 {0}" -f $code) @(
          (Format-Command @($uvExe, 'python', 'install', '--no-bin', $pythonSpec)),
          (Format-Command @($uvExe, 'python', 'find', $pythonSpec)),
          '# 网络受限时检查代理 / 镜像（UV_PYTHON_INSTALL_MIRROR）'
        )
      }
      $managed = Resolve-ManagedPython $uvExe $pythonSpec
    }
    if (-not $managed) {
      if ($DryRun) {
        $managed = "<uv 托管的 $pythonSpec 解释器>"
      } else {
        Fail-Step 'Python 安装' ("装完仍找不到 Python {0} 的解释器路径" -f $pythonSpec) @(
          (Format-Command @($uvExe, 'python', 'install', '--no-bin', $pythonSpec)),
          (Format-Command @($uvExe, 'python', 'find', $pythonSpec))
        )
      }
    } elseif (-not $DryRun) {
      Write-Ok ("Python：uv 托管 {0}（{1}）" -f $pythonSpec, $managed)
    }
  }
  $pythonExe = $managed
}

#: 后面拼计划/命令统一用 $uvExe / $pythonExe（DryRun 时 uv 可能就是字面量 'uv'）。

# === 3. 安装 CLI ===
Write-Step 3 '安装 CLI（uv tool install：dev-swarm-backend → koven）'
$wheelSource = ''
$sourcePending = $false
#: 从 Release 下载到临时目录的 wheel：装完就删，别在 %TEMP% 留副本。
$releaseTempDir = ''
if ($wheelFull) {
  $wheelSource = $wheelFull
  Write-Ok ("来源：本地 wheel {0}（版本 {1}）" -f $wheelFull, $(if ($targetVersion) { $targetVersion } else { '未知' }))
} elseif ($Source -eq 'git') {
  $wheelSource = $GitSource
  Write-Ok ("来源：git 源码 {0}" -f $GitSource)
} else {
  $releaseDir = Join-Path ([System.IO.Path]::GetTempPath()) ('koven-install-wheel-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
  if ($DryRun) {
    # DryRun 不联网：只打印实跑时的尝试顺序，来源留到实跑再定。
    Write-Host '==> 计划：从 GitHub Release 取 wheel（DryRun 未下载）' -ForegroundColor Gray
    Write-Plan ('1) gh release download --repo {0} --pattern "{1}" -D <临时目录>' -f $RepoSlug, $WheelPattern)
    Write-Plan ('   下载地址就是 Release 资产 URL：{0}/<tag>/dev_swarm_backend-<版本>-py3-none-any.whl' -f $ReleaseDownloadBase)
    Write-Plan '   （私有仓库需要 GITHUB_TOKEN；有本机 gh 登录时走上面第 1 条）'
    Write-Plan '2) GITHUB_TOKEN + GitHub API 选资产（tag / 文件名和版本不一致时用这条）'
    Write-Plan '3) 匿名 GitHub API（仓库公开后）'
    if ($Source -eq 'auto') {
      Write-Plan ('以上都拿不到 → 回退 git 源码：' + $GitSource)
    } else {
      Write-Plan '以上都拿不到 → 直接失败（-Source release 不回退 git）'
    }
    $sourcePending = $true
  } else {
    New-Item -ItemType Directory -Path $releaseDir -Force | Out-Null
    $releaseTempDir = $releaseDir
    Write-Host '==> 尝试从 GitHub Release 取 wheel' -ForegroundColor Gray
    $wheelSource = Resolve-ReleaseWheel $releaseDir
    if ($wheelSource) {
      $targetVersion = Get-WheelVersion $wheelSource
      Write-Ok ("来源：GitHub Release wheel {0}（版本 {1}）" -f $wheelSource, $(if ($targetVersion) { $targetVersion } else { '未知' }))
    } else {
      if ($script:ReleaseNote) { Write-Warn ("Release wheel 不可用：{0}" -f $script:ReleaseNote) }
      if ($Source -eq 'release') {
        $failTag = Get-ReleaseTag $Version
        if (-not $failTag) { $failTag = '<tag>（如 v0.2.4）' }
        Fail-Step 'CLI 安装' '按 -Source release 只允许 Release wheel，但没拿到' @(
          'gh release download --repo zhic49280-oss/koven --pattern "dev_swarm_backend-*.whl" -D .',
          ('直接下载（私有仓库带 token）：Invoke-WebRequest -Uri "{0}/{1}/dev_swarm_backend-<版本>-py3-none-any.whl" -Headers @{{Authorization="Bearer $env:GITHUB_TOKEN"}} -OutFile .' -f $ReleaseDownloadBase, $failTag),
          ('uv tool install --python "{0}" --from .\dev_swarm_backend-<版本>-py3-none-any.whl {1}' -f $pythonExe, $DistName),
          ('uv tool install --python "{0}" --from "{1}" {2}' -f $pythonExe, $GitSource, $DistName)
        )
      }
      $wheelSource = $GitSource
      Write-Ok ("回退来源：git 源码 {0}" -f $GitSource)
    }
  }
}

$installedVersion = ''
if (-not $DryRun) {
  $installedVersion = Get-ToolVersion $uvExe
}
if ($installedVersion) {
  Write-Ok ("已安装：{0} {1}" -f $DistName, $installedVersion)
} else {
  Write-Host '已安装：无（首次安装）' -ForegroundColor Gray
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
  # DryRun 且来源未定：把两条真实命令都写出来，用户知道会执行哪一个。
  $common = @($uvExe, 'tool', 'install', '--python', $pythonExe)
  if ($installAction -ne 'install') { $common += '--force' }
  Write-Plan ('Release 可得时：' + (Format-Command (@($common) + @('--from', '<下载到的 dev_swarm_backend-*.whl>', $DistName))))
  if ($Source -eq 'auto') {
    Write-Plan ('回退 git 时：' + (Format-Command (@($common) + @('--from', $GitSource, $DistName))))
  }
} elseif ($wheelSource) {
  $installArgv = @($uvExe, 'tool', 'install', '--python', $pythonExe)
  if ($installAction -ne 'install') { $installArgv += '--force' }
  $installArgv += @('--from', $wheelSource, $DistName)

  if ($installAction -eq 'skip') {
    Write-Ok ("已经是 {0}，跳过安装（幂等；要强制重装加 -Force）" -f $installedVersion)
  } elseif ($DryRun) {
    Write-Plan ('将执行：' + (Format-Command $installArgv))
  } else {
    Write-Host ('==> ' + (Format-Command $installArgv)) -ForegroundColor Gray
    $code = Invoke-NativeStream $installArgv
    if ($code -ne 0) {
      $manual = @(
        (Format-Command $installArgv),
        ('uv python install {0}' -f $pythonSpec),
        ('uv tool install --python "{0}" --from "{1}" {2}' -f $pythonExe, $GitSource, $DistName),
        'uv tool dir --bin',
        '# 仍失败时看 uv 输出的真实错误（网络 / PyPI / 仓库权限）'
      )
      Fail-Step 'CLI 安装' ("uv tool install 退出码 {0}" -f $code) $manual
    }
    Write-Ok 'CLI 安装完成'
  }
} else {
  Write-Plan '未选择来源：本次不执行（用 -WheelPath / -Source 指定）'
}

# 临时 wheel 目录只服务于本次安装（uv 已把 wheel 内容复制进自己的工具环境），失败时保留便于排查。
if ($releaseTempDir -and -not $DryRun) {
  if (Test-Path -LiteralPath $releaseTempDir) {
    Remove-Item -LiteralPath $releaseTempDir -Recurse -Force -ErrorAction SilentlyContinue
  }
}

# === 4. koven setup ===
Write-Step 4 '初始化（koven setup）'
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
      'uv tool install --python "<uv 托管的 3.12 解释器>" --from "git+ssh://git@github.com/zhic49280-oss/koven.git@main#subdirectory=backend" dev-swarm-backend',
      'koven --version',
      ('# 把 ' + (Get-UvBinHint $uvExe) + ' 加进用户 PATH，重开终端再试')
    )
    Fail-Step '查找 koven' 'uv tool install 装完了但找不到 koven.exe（bin 目录不在 PATH 上）' $manual
  }
}

if ($SkipSetup) {
  Write-Warn '已指定 -SkipSetup：跳过 koven setup'
} else {
  $setupArgv = @($kovenExe, 'setup')
  if ($HomeDir) { $setupArgv += @('--home', $HomeDir) }
  if ($NoDesktop) { $setupArgv += '--no-desktop' }
  $manualSetup = @()
  $manualSetup += (Format-Command $setupArgv)
  $manualSetup += (Format-Command (@($kovenExe, 'setup-browser')))
  $manualSetup += (Format-Command (@($kovenExe, 'doctor')))
  if ($DryRun) {
    Write-Plan ('将执行：' + (Format-Command $setupArgv))
  } else {
    Write-Host ('==> ' + (Format-Command $setupArgv)) -ForegroundColor Gray
    $code = Invoke-NativeStream $setupArgv
    if ($code -ne 0) {
      Fail-Step 'koven setup' ("退出码 {0}（家目录 / 浏览器 / 桌面壳任一步失败）" -f $code) $manualSetup
    }
  }
}

# === 5. 验收 ===
Write-Step 5 '验收'
if ($DryRun) {
  Write-Plan '将执行：koven --version'
  Write-Host ''
  Write-Host 'DryRun 完成：未安装、未改动任何文件。去掉 -DryRun 即按上面的计划执行。' -ForegroundColor Yellow
  exit 0
}

$versionCheck = Invoke-NativeCapture @($kovenExe, '--version')
if ($versionCheck.Code -ne 0) {
  Fail-Step '验收' ("koven --version 退出码 {0}" -f $versionCheck.Code) @(
    (Format-Command @($kovenExe, '--version')),
    ('# 把 ' + (Get-UvBinHint $uvExe) + ' 加进用户 PATH 后重开终端再试')
  )
}
$versionText = ([string]$versionCheck.Output).Trim()
Write-Ok ("koven --version：{0}" -f $versionText)

Write-Host ''
Write-Host '安装完成。下一步：' -ForegroundColor Green
Write-Host '  koven doctor                  # 逐项自检（看 [FAIL] 行，不看退出码）' -ForegroundColor Gray
Write-Host '  koven serve                   # 起本机引擎' -ForegroundColor Gray
if (Get-Command 'koven' -ErrorAction SilentlyContinue) {
  Write-Host ''
  Write-Host '提示：CLI 由 uv 托管（uv tool），升级用重跑本脚本。' -ForegroundColor Yellow
} else {
  Write-Host ''
  Write-Host ('提示：当前终端 PATH 还没有 koven。把 ' + (Get-UvBinHint $uvExe) + ' 加进用户 PATH，重开终端即可。') -ForegroundColor Yellow
}
exit 0
