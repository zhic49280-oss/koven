<#
.SYNOPSIS
  Koven 一键安装：装 CLI（Release wheel 优先 / git 源码兜底）→ 跑 koven setup。

.DESCRIPTION
  只做三件事，每一步失败都给「可复制的手动命令」并以非 0 退出：

    1) 环境检查：找 Python 3.11–3.13（与 backend/pyproject.toml 的
       requires-python 一致，3.10 与 3.14 都不收）；找 pipx，缺了就用
       `python -m pip install --user pipx` 装（venv 里不能用 --user，改直接装进该 venv）。
    2) 装 CLI（发行版名 dev-swarm-backend，console script 叫 koven）：
       优先 GitHub Release 的 dev_swarm_backend-*.whl；
       下载顺序：本机 gh（已登录，私有仓库最省事）→ GITHUB_TOKEN → 匿名（公开后）；
       拿不到 wheel 时（或 -Source git）退回
       `git+ssh://git@github.com/zhic49280-oss/koven.git@main#subdirectory=backend`。
       幂等：已装同版本直接跳过；已装旧版用 `pipx install --force` 原地换新。
    3) 初始化：`koven setup`（建家目录 / 迁密钥 / 装浏览器 / 装桌面壳）；
       -Home 透传成 `--home`，-NoDesktop 透传成 `--no-desktop`。

  仓库是私有的：Release 资源要能通过本机 `gh auth login` 或 GITHUB_TOKEN 认证，
  否则第 2 步会退回 git+ssh（要求 SSH key 可用）。两条路都不通才判失败。

  -DryRun 只读：做环境探测与来源规划，打印将要执行的命令，不装任何东西。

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
  指定解释器（python.exe 路径，或 `py -3.12` 这种带参数的写法）。默认自动探测。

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
      -WheelPath .tmp\release\wheel\dev_swarm_backend-0.1.0-py3-none-any.whl

.EXAMPLE
  # 只看会做什么
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\install.ps1 -DryRun
#>
param(
  [Alias('Home')][string]$HomeDir = '',
  [string]$Version = '',
  [string]$WheelPath = '',
  [ValidateSet('auto', 'release', 'git')][string]$Source = 'auto',
  [Alias('Python')][string]$PythonPath = '',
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

#: 跑原生命令并把输出实时转给用户；返回真实退出码。
function Invoke-NativeStream([string[]]$Argv) {
  $exe = $Argv[0]
  $rest = @()
  if ($Argv.Count -gt 1) { $rest = $Argv[1..($Argv.Count - 1)] }
  $previous = $ErrorActionPreference
  # PS 5.1 在重定向原生 stderr 时会把 stderr 变成 ErrorRecord，临时放宽 EAP。
  $ErrorActionPreference = 'Continue'
  try {
    & $exe @rest | Out-Host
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

#: 探测解释器：返回 { Argv, ExePath, Version } 或 $null（跑不起来 / 版本行读不到）。
function Get-PythonProbe([string]$Exe, [string[]]$PreArgs) {
  # 注意：PS 5.1 传给原生程序的参数会把双引号吃掉，所以 Python 代码里只用单引号。
  $probe = "import sys; print('%d.%d.%d' % sys.version_info[:3]); print(sys.executable)"
  $argv = @($Exe) + $PreArgs + @('-c', $probe)
  $result = Invoke-NativeCapture $argv
  if ($result.Code -ne 0) { return $null }
  $version = ''
  $exePath = ''
  foreach ($line in ($result.Output -split "`r?`n")) {
    $text = $line.Trim()
    if ($text -match '^\d+\.\d+\.\d+$') {
      if (-not $version) { $version = $text }
    } elseif ($text -match '^[A-Za-z]:[\\/].*python[^\\/]*\.exe$' -or $text -match '^/.*python[0-9.]*$') {
      if (-not $exePath) { $exePath = $text }
    }
  }
  if (-not $version) { return $null }
  if (-not $exePath) { $exePath = $Exe }
  return [pscustomobject]@{
    Argv = @(@($Exe) + $PreArgs)
    ExePath = $exePath
    Version = $version
  }
}

#: requires-python = ">=3.11,<3.14"：别的版本装 wheel 会被 pip 直接拒绝，提前说清。
function Test-PythonSupported([string]$PythonVersion) {
  $parts = $PythonVersion.Split('.')
  if ($parts.Count -lt 2) { return $false }
  $major = [int]$parts[0]
  $minor = [int]$parts[1]
  return (($major -eq 3) -and ($minor -ge 11) -and ($minor -le 13))
}

#: 解析 pipx 的调用方式（PATH 上的 pipx 优先；否则用当前解释器的 python -m pipx）。
function Get-PipxArgv([string[]]$PythonArgv) {
  $onPath = Invoke-NativeCapture @('pipx', '--version')
  if ($onPath.Code -eq 0) { return @('pipx') }
  $asModule = Invoke-NativeCapture (@($PythonArgv) + @('-m', 'pipx', '--version'))
  if ($asModule.Code -eq 0) { return @(@($PythonArgv) + @('-m', 'pipx')) }
  return $null
}

#: 从 pipx list --json 里读已装版本（pipx 版本间 schema 不同，按存在性取）。
function Get-InstalledCliVersion([string[]]$PipxArgv) {
  $result = Invoke-NativeCapture (@($PipxArgv) + @('list', '--json'))
  if ($result.Code -ne 0) { return '' }
  $text = [string]$result.Output
  # 合并 stderr 后可能夹杂提示行，只截取最外层 JSON 对象。
  $start = $text.IndexOf('{')
  $end = $text.LastIndexOf('}')
  if (($start -lt 0) -or ($end -le $start)) { return '' }
  $json = $text.Substring($start, $end - $start + 1)
  try {
    $data = $json | ConvertFrom-Json
  } catch {
    return ''
  }
  $table = $null
  if ($data.PSObject.Properties.Name -contains 'venvs') {
    $table = $data.venvs
  } elseif ($data.PSObject.Properties.Name -contains 'apps') {
    $table = $data.apps
  }
  if ($null -eq $table) { return '' }
  $entry = $table.PSObject.Properties[$DistName]
  if ($null -eq $entry) { return '' }
  $candidates = @(
    $entry.Value.main_package.package_version,
    $entry.Value.metadata.main_package.package_version,
    $entry.Value.metadata.package_version
  )
  foreach ($candidate in $candidates) {
    if (-not [string]::IsNullOrWhiteSpace([string]$candidate)) { return ([string]$candidate).Trim() }
  }
  return ''
}

#: wheel 文件名 -> 版本（dev_swarm_backend-0.1.0-py3-none-any.whl -> 0.1.0）；读不到返回空。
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
    if ($DryRun) {
      $script:ReleaseNote = 'gh release download（计划）'
      Write-Plan (Format-Command $argv)
      return $null
    }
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
    if ($DryRun) {
      Write-Plan ("GITHUB_TOKEN 调 {0} 下载 {1}" -f $api, $WheelPattern)
      return $null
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
  if ($DryRun) {
    Write-Plan ("匿名 GitHub API：{0}" -f $anonApi)
    return $null
  }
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

#: 装完后的 koven.exe：PATH 优先，其次 pipx 的 bin 目录（新建的 pipx 常常还没进当前 PATH）。
function Resolve-KovenExe([string[]]$PipxArgv) {
  $onPath = Get-Command 'koven' -ErrorAction SilentlyContinue
  if ($null -ne $onPath) {
    if ($onPath.Path) { return $onPath.Path }
    if ($onPath.Source) { return $onPath.Source }
  }
  $binDirs = @()
  $envResult = Invoke-NativeCapture (@($PipxArgv) + @('environment', '--value', 'PIPX_BIN_DIR'))
  if ($envResult.Code -eq 0) {
    $bin = [string]$envResult.Output
    $bin = ($bin -split "`r?`n" | Where-Object { $_.Trim() } | Select-Object -First 1)
    if ($bin) { $binDirs += $bin.Trim() }
  }
  $binDirs += (Join-Path ([string]$env:LOCALAPPDATA) 'pipx\bin')
  foreach ($dir in $binDirs) {
    foreach ($name in @('koven.exe', 'koven.cmd', 'koven.bat')) {
      $candidate = Join-Path $dir $name
      if (Test-Path -LiteralPath $candidate -PathType Leaf) { return $candidate }
    }
  }
  return ''
}

# ---------------------------------------------------------------------------
Write-Host 'Koven 一键安装（CLI + koven setup）' -ForegroundColor White
if ($DryRun) { Write-Host '模式：DryRun（只探测与打印计划，不修改系统）' -ForegroundColor Yellow }
if ($Version) { Write-Host ("目标版本：{0}" -f (Get-ReleaseTag $Version)) }

# === 1. Python 与 pipx ===
Write-Step 1 '环境检查（Python 3.11–3.13 / pipx）'
$python = $null
if ($PythonPath) {
  # 允许 `py -3.12` 这种带参数的写法：先按路径判断，不是文件再按空白拆。
  $pythonArgv = @($PythonPath)
  if (-not (Test-Path -LiteralPath $PythonPath -PathType Leaf)) {
    $pythonArgv = @($PythonPath -split '\s+' | Where-Object { $_ })
    if ($pythonArgv.Count -eq 0) { $pythonArgv = @($PythonPath) }
  }
  $probe = Get-PythonProbe $pythonArgv[0] @($pythonArgv | Select-Object -Skip 1)
  if ($null -eq $probe) {
    Fail-Step 'Python 检查' ("-Python 指定的解释器跑不起来：{0}" -f $PythonPath) @(
      (Format-Command @($PythonPath, '-c', 'import sys; print(sys.version)')),
      'winget install -e --id Python.Python.3.12'
    )
  }
  if (-not (Test-PythonSupported $probe.Version)) {
    Fail-Step 'Python 检查' ("-Python 是 {0}，需要 3.11–3.13" -f $probe.Version) @(
      'winget install -e --id Python.Python.3.12',
      (Format-Command @('py', '-3.12', '-m', 'pip', 'install', '--user', 'pipx'))
    )
  }
  $python = $probe
} else {
  $candidates = @(
    @{ Exe = 'py'; Args = @('-3.13') },
    @{ Exe = 'py'; Args = @('-3.12') },
    @{ Exe = 'py'; Args = @('-3.11') },
    @{ Exe = 'python'; Args = @() },
    @{ Exe = 'python3'; Args = @() }
  )
  $found = @()
  foreach ($candidate in $candidates) {
    $probe = Get-PythonProbe $candidate.Exe $candidate.Args
    if ($null -eq $probe) { continue }
    $found += $probe.Version
    if (Test-PythonSupported $probe.Version) {
      $python = $probe
      break
    }
  }
  if ($null -eq $python) {
    $seen = '（一个都没找到）'
    if ($found.Count -gt 0) { $seen = (@($found | Select-Object -Unique) -join '、') }
    Fail-Step 'Python 检查' ("没有可用的 Python 3.11–3.13；探到的版本：{0}" -f $seen) @(
      'winget install -e --id Python.Python.3.12',
      'python -m pip install --user pipx',
      'python -m pipx ensurepath'
    )
  }
}
Write-Ok ("Python：{0}（{1}）" -f $python.Version, $python.ExePath)

$pipxArgv = Get-PipxArgv $python.Argv
if ($null -eq $pipxArgv) {
  Write-Warn 'pipx 未安装，准备安装'
  $venvProbe = Invoke-NativeCapture (@($python.Argv) + @('-c', 'import sys; print(int(sys.prefix != sys.base_prefix))'))
  $inVenv = ($venvProbe.Code -eq 0) -and ([string]$venvProbe.Output).Trim().StartsWith('1')
  $pipArgs = @($python.Argv) + @('-m', 'pip', 'install')
  if (-not $inVenv) { $pipArgs += '--user' }
  $pipArgs += 'pipx'
  $manualPipx = @(
    (Format-Command $pipArgs),
    (Format-Command (@($python.Argv) + @('-m', 'pipx', 'ensurepath'))),
    '# 装完重开终端，或直接重跑本脚本'
  )
  if ($DryRun) {
    Write-Plan ('安装 pipx：' + (Format-Command $pipArgs))
    Write-Plan '随后重跑本脚本（或手动执行上面的命令）'
  } else {
    Write-Host ('==> 安装 pipx：' + (Format-Command $pipArgs)) -ForegroundColor Gray
    $code = Invoke-NativeStream $pipArgs
    if ($code -ne 0) {
      Fail-Step 'pipx 安装' ("退出码 {0}" -f $code) $manualPipx
    }
    $ensure = Invoke-NativeStream (@($python.Argv) + @('-m', 'pipx', 'ensurepath'))
    if ($ensure -ne 0) {
      Write-Warn 'pipx ensurepath 未成功；bin 目录可能还不在 PATH 上，本脚本会按绝对路径调用 koven'
    }
    $pipxArgv = Get-PipxArgv $python.Argv
    if ($null -eq $pipxArgv) {
      Fail-Step 'pipx 安装' '装完仍然调不到 pipx（可能没写进 PATH）' $manualPipx
    }
  }
}
if ($null -ne $pipxArgv) {
  Write-Ok ('pipx：' + (Format-Command $pipxArgv))
}

# === 2. 安装 CLI ===
Write-Step 2 '安装 CLI（dev-swarm-backend → koven）'
$wheelSource = ''
$targetVersion = ''
$sourcePending = $false
#: 从 Release 下载到临时目录的 wheel：装完就删，别在 %TEMP% 留副本。
$releaseTempDir = ''
if ($WheelPath) {
  $fullWheel = $WheelPath
  try { $fullWheel = [System.IO.Path]::GetFullPath($WheelPath) } catch { }
  if (-not (Test-Path -LiteralPath $fullWheel -PathType Leaf)) {
    Write-Err ("-WheelPath 不存在：{0}" -f $fullWheel)
    exit 2
  }
  if ([System.IO.Path]::GetExtension($fullWheel) -ine '.whl') {
    Write-Err ("-WheelPath 不是 .whl：{0}" -f $fullWheel)
    exit 2
  }
  $wheelSource = $fullWheel
  $targetVersion = Get-WheelVersion $fullWheel
  Write-Ok ("来源：本地 wheel {0}（版本 {1}）" -f $fullWheel, $(if ($targetVersion) { $targetVersion } else { '未知' }))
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
        if (-not $failTag) { $failTag = '<tag>（如 v0.1.0）' }
        Fail-Step 'CLI 安装' '按 -Source release 只允许 Release wheel，但没拿到' @(
          'gh release download --repo zhic49280-oss/koven --pattern "dev_swarm_backend-*.whl" -D .',
          ('直接下载（私有仓库带 token）：Invoke-WebRequest -Uri "{0}/{1}/dev_swarm_backend-<版本>-py3-none-any.whl" -Headers @{{Authorization="Bearer $env:GITHUB_TOKEN"}} -OutFile .' -f $ReleaseDownloadBase, $failTag),
          ('pipx install --python "{0}" .\dev_swarm_backend-<版本>-py3-none-any.whl' -f $python.ExePath),
          ('pipx install --python "{0}" "{1}"' -f $python.ExePath, $GitSource)
        )
      }
      $wheelSource = $GitSource
      Write-Ok ("回退来源：git 源码 {0}" -f $GitSource)
    }
  }
}

$installedVersion = ''
if ($null -ne $pipxArgv) {
  $installedVersion = Get-InstalledCliVersion $pipxArgv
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
  $planPrefix = @('pipx', 'install')
  if ($installAction -ne 'install') { $planPrefix += '--force' }
  Write-Plan ('Release 可得时：' + (Format-Command (@($planPrefix) + @('--python', $python.ExePath, '<下载到的 dev_swarm_backend-*.whl>'))))
  if ($Source -eq 'auto') {
    Write-Plan ('回退 git 时：' + (Format-Command (@($planPrefix) + @('--python', $python.ExePath, $GitSource))))
  }
} elseif ($wheelSource) {
  $installArgv = @()
  if ($null -eq $pipxArgv) {
    # DryRun 且 pipx 未装：只打印规划，不执行（上面已给装 pipx 的计划）。
    $pipxForPlan = @('pipx')
    $installArgv = @($pipxForPlan) + @('install', '--python', $python.ExePath, $wheelSource)
    if ($installAction -ne 'install') { $installArgv = @($pipxForPlan) + @('install', '--force', '--python', $python.ExePath, $wheelSource) }
  } else {
    $installArgv = @($pipxArgv) + @('install', '--python', $python.ExePath, $wheelSource)
    if ($installAction -ne 'install') {
      $installArgv = @($pipxArgv) + @('install', '--force', '--python', $python.ExePath, $wheelSource)
    }
  }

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
        ('pipx install --python "{0}" "{1}"' -f $python.ExePath, $GitSource),
        'pipx ensurepath',
        '# 仍失败时看 pipx 输出的真实错误（网络 / PyPI / 仓库权限）'
      )
      Fail-Step 'CLI 安装' ("pipx 退出码 {0}" -f $code) $manual
    }
    Write-Ok 'CLI 安装完成'
  }
} else {
  Write-Plan '未选择来源：本次不执行（用 -WheelPath / -Source 指定）'
}

# 临时 wheel 目录只服务于本次安装（pipx 已把 wheel 复制进自己的 venv），失败时保留便于排查。
if ($releaseTempDir -and -not $DryRun) {
  if (Test-Path -LiteralPath $releaseTempDir) {
    Remove-Item -LiteralPath $releaseTempDir -Recurse -Force -ErrorAction SilentlyContinue
  }
}

# === 3. koven setup ===
Write-Step 3 '初始化（koven setup）'
$kovenExe = ''
if ($null -ne $pipxArgv) {
  $kovenExe = Resolve-KovenExe $pipxArgv
}
if (-not $kovenExe) {
  if ($DryRun) {
    $kovenExe = 'koven'
  } else {
    $manual = @(
      'pipx ensurepath',
      'koven --version',
      '# 装完 CLI 后重开终端让 PATH 生效，再重跑本脚本'
    )
    Fail-Step '查找 koven' 'pipx 装完了但找不到 koven.exe（bin 目录不在 PATH 上）' $manual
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

# === 4. 验收 ===
Write-Step 4 '验收'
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
    'pipx ensurepath',
    '# 重开终端后再次执行 koven --version'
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
  Write-Host '提示：若新终端里找不到 koven，执行 pipx ensurepath 后重开终端。' -ForegroundColor Yellow
} else {
  Write-Host ''
  Write-Host '提示：当前终端 PATH 还没有 koven；新终端若仍找不到，执行 pipx ensurepath 后重开。' -ForegroundColor Yellow
}
exit 0
