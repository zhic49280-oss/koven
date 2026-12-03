<#
.SYNOPSIS
  Koven 干净环境安装验收（zip 形态）：在临时 home 里跑
  `koven desktop install --from <zip>`，断言解包产物与 desktop.json，最后清理。

.DESCRIPTION
  当前分发形态是「wheel + koven desktop install 拉 zip」：没有 NSIS 安装器，
  也没有 resources\sidecar\sidecar.exe。本脚本按真实流程验证：

    1) 临时 home（或用 -HomeDir 指定的空目录）里执行
       koven desktop install --from <zip> --no-shortcut
    2) <home>\desktop\app\Koven.exe 存在
    3) <home>\desktop\app\koven-version.json 可读，version 非空且与 desktop.json 一致
    4) <home>\desktop\desktop.json 字段齐全
       （version / source / source_kind / download_method / installed_at / install_dir / exe）
    5) 可选 -Launch：启动 Koven.exe，5 秒后关闭，断言进程确实起来过（不验 UI）
    6) 清理临时 home（-HomeDir 显式指定时保留现场，不删用户目录）

  只证明「zip 能装、装出来的目录结构对、主程序能起」，不验 UI、不验引擎健康。

  前置：PATH 上有 koven CLI（wheel 安装）。缺了会直接 FAIL 并说明原因，不伪造通过。

  退出码：0 = 全部通过；1 = 有检查失败；2 = 参数/环境不满足（zip 不存在、缺 koven 等）。

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\verify_clean_install.ps1 `
      -ZipPath .tmp\release\koven-desktop-0.1.0-win-x64-unpacked.zip -Launch

.EXAMPLE
  # 保留现场排查：指定一个空目录作为 home，脚本不会删除它
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\verify_clean_install.ps1 `
      -ZipPath D:\dist\koven-desktop-0.1.0-win-x64-unpacked.zip -HomeDir D:\tmp\koven-clean
#>
param(
  [Parameter(Mandatory = $true)][string]$ZipPath,
  [string]$HomeDir = '',
  [switch]$Launch
)

$ErrorActionPreference = 'Stop'
# 中文输出在 CI / 重定向日志里按 UTF-8 走，避免 PS 5.1 默认 OEM 代码页造成乱码。
try {
  [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
  $OutputEncoding = [System.Text.UTF8Encoding]::new($false)
} catch {
  # 控制台不支持改编码时继续，检查逻辑不依赖它。
}
$checks = [System.Collections.Generic.List[object]]::new()

function Add-Check([string]$name, [bool]$ok, [string]$detail) {
  $checks.Add([pscustomobject]@{ name = $name; ok = $ok; detail = $detail })
  $mark = if ($ok) { 'PASS' } else { 'FAIL' }
  $color = if ($ok) { 'Green' } else { 'Red' }
  Write-Host ("[{0}] {1} — {2}" -f $mark, $name, $detail) -ForegroundColor $color
}

function Add-Skip([string]$name, [string]$detail) {
  Write-Host ("[SKIP] {0} — {1}" -f $name, $detail) -ForegroundColor Yellow
}

function Test-SamePath([string]$left, [string]$right) {
  if ([string]::IsNullOrWhiteSpace($left) -or [string]::IsNullOrWhiteSpace($right)) { return $false }
  try {
    $a = [System.IO.Path]::GetFullPath($left).TrimEnd([char[]]('\', '/'))
    $b = [System.IO.Path]::GetFullPath($right).TrimEnd([char[]]('\', '/'))
    return ($a -ieq $b)
  } catch {
    return $false
  }
}

function Read-JsonFile([string]$path) {
  if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { return $null }
  try {
    return (Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json)
  } catch {
    return $null
  }
}

function Invoke-Koven([string[]]$arguments) {
  # PS 5.1 在重定向原生 stderr 时会把 stderr 变成 ErrorRecord，临时放宽 EAP。
  $previous = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  try {
    $output = & $script:kovenPath @arguments 2>&1 | Out-String
    $code = $LASTEXITCODE
  } finally {
    $ErrorActionPreference = $previous
  }
  return [pscustomobject]@{ output = $output; exit_code = $code }
}

function Remove-DirectorySafely([string]$path) {
  for ($attempt = 0; $attempt -lt 3; $attempt++) {
    if (-not (Test-Path -LiteralPath $path)) { return $true }
    try {
      Remove-Item -LiteralPath $path -Recurse -Force -ErrorAction Stop
    } catch {
      Start-Sleep -Milliseconds 700
    }
  }
  return (-not (Test-Path -LiteralPath $path))
}

Write-Host '=== 0. 参数与环境 ===' -ForegroundColor Cyan
if (-not (Test-Path -LiteralPath $ZipPath -PathType Leaf)) {
  Write-Host ("[FAIL] zip 不存在 — {0}" -f $ZipPath) -ForegroundColor Red
  exit 2
}
$zipFull = (Resolve-Path -LiteralPath $ZipPath).Path
if ([System.IO.Path]::GetExtension($zipFull) -ine '.zip') {
  Write-Host ("[FAIL] 不是 .zip — {0}" -f $zipFull) -ForegroundColor Red
  exit 2
}
Add-Check 'zip 存在且非空' ((Get-Item -LiteralPath $zipFull).Length -gt 0) `
  ("{0}（{1:N1} MB）" -f $zipFull, ((Get-Item -LiteralPath $zipFull).Length / 1MB))

$kovenCmd = Get-Command 'koven' -ErrorAction SilentlyContinue
if ($null -eq $kovenCmd) {
  Write-Host '[FAIL] koven CLI 不在 PATH 上 — 先安装 wheel（pipx / uv tool / pip），或把 koven 的 bin 目录加入 PATH' -ForegroundColor Red
  exit 2
}
$script:kovenPath = if ($kovenCmd.Path) { $kovenCmd.Path } else { $kovenCmd.Source }
if ([string]::IsNullOrWhiteSpace([string]$script:kovenPath)) {
  Write-Host '[FAIL] 找到 koven 但没有可执行路径 — 请检查 PATH 上的 koven 入口' -ForegroundColor Red
  exit 2
}
Add-Check 'koven CLI 在 PATH 上' $true $script:kovenPath

$ownsHome = [string]::IsNullOrWhiteSpace($HomeDir)
if ($ownsHome) {
  $testHome = Join-Path ([System.IO.Path]::GetTempPath()) ('koven-clean-install-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
  New-Item -ItemType Directory -Path $testHome -Force | Out-Null
} else {
  $testHome = [System.IO.Path]::GetFullPath($HomeDir)
  if (Test-Path -LiteralPath $testHome) {
    if (-not (Test-Path -LiteralPath $testHome -PathType Container)) {
      Write-Host ("[FAIL] -HomeDir 不是目录 — {0}" -f $testHome) -ForegroundColor Red
      exit 2
    }
    if (@(Get-ChildItem -LiteralPath $testHome -Force -ErrorAction SilentlyContinue).Count -gt 0) {
      Write-Host ("[FAIL] -HomeDir 必须是空目录（避免覆盖已有安装）— {0}" -f $testHome) -ForegroundColor Red
      exit 2
    }
  } else {
    New-Item -ItemType Directory -Path $testHome -Force | Out-Null
  }
}
Add-Check '验收 home 就绪' (Test-Path -LiteralPath $testHome) $testHome

$appDir = Join-Path $testHome 'desktop\app'
$manifestPath = Join-Path $testHome 'desktop\desktop.json'
$exePath = Join-Path $appDir 'Koven.exe'
$versionPath = Join-Path $appDir 'koven-version.json'

$verifyExit = 1
try {
  Write-Host '=== 1. koven desktop install --from <zip> ===' -ForegroundColor Cyan
  $sw = [System.Diagnostics.Stopwatch]::StartNew()
  $install = Invoke-Koven @(
    'desktop', 'install',
    '--from', $zipFull,
    '--no-shortcut',
    '--home', $testHome,
    '--json'
  )
  $sw.Stop()
  $installOk = ($install.exit_code -eq 0)
  Add-Check '安装命令退出码为 0' $installOk `
    ("exit={0}, {1:N1}s" -f $install.exit_code, $sw.Elapsed.TotalSeconds)
  if (-not $installOk) {
    Write-Host '--- 安装输出 ---' -ForegroundColor Yellow
    Write-Host $install.output
    Write-Host '----------------' -ForegroundColor Yellow
  }

  Write-Host '=== 2. 安装产物 ===' -ForegroundColor Cyan
  Add-Check 'desktop\app 目录存在' (Test-Path -LiteralPath $appDir -PathType Container) $appDir
  Add-Check 'app\Koven.exe 存在' (Test-Path -LiteralPath $exePath -PathType Leaf) $exePath
  Add-Check 'desktop\desktop.json 存在' (Test-Path -LiteralPath $manifestPath -PathType Leaf) $manifestPath

  $versionData = Read-JsonFile $versionPath
  $artifactVersion = ''
  if ($null -ne $versionData) { $artifactVersion = [string]$versionData.version }
  $versionReadable = (-not [string]::IsNullOrWhiteSpace($artifactVersion))
  Add-Check 'koven-version.json 存在' `
    (Test-Path -LiteralPath $versionPath -PathType Leaf) $versionPath
  Add-Check 'koven-version.json 版本可读' $versionReadable `
    $(if ($versionReadable) { "version=$artifactVersion" } else { '文件缺失、不是合法 JSON 或没有 version' })

  $manifest = Read-JsonFile $manifestPath
  $manifestOk = ($null -ne $manifest)
  Add-Check 'desktop.json 是合法 JSON 对象' $manifestOk `
    $(if ($manifestOk) { $manifestPath } else { '无法解析或不是对象' })

  $requiredFields = @('version', 'source', 'source_kind', 'download_method', 'installed_at', 'install_dir', 'exe')
  foreach ($field in $requiredFields) {
    $value = if ($manifestOk) { [string]$manifest.$field } else { '' }
    $ok = (-not [string]::IsNullOrWhiteSpace($value))
    Add-Check ("desktop.json 字段 {0} 非空" -f $field) $ok `
      $(if ($ok) { $value } else { '缺失或为空' })
  }

  if ($manifestOk) {
    $recordedVersion = [string]$manifest.version
    Add-Check 'desktop.json 与 koven-version.json 版本一致' `
      ($versionReadable -and -not [string]::IsNullOrWhiteSpace($recordedVersion) -and ($recordedVersion.Trim() -ieq $artifactVersion.Trim())) `
      ("desktop.json={0} / koven-version.json={1}" -f $recordedVersion, $artifactVersion)

    Add-Check 'source_kind 为 zip' ([string]$manifest.source_kind -ieq 'zip') ("source_kind={0}" -f $manifest.source_kind)
    Add-Check 'download_method 为 local' ([string]$manifest.download_method -ieq 'local') ("download_method={0}" -f $manifest.download_method)
    Add-Check 'desktop.json 的 install_dir 指向 app 目录' (Test-SamePath ([string]$manifest.install_dir) $appDir) `
      ("install_dir={0}" -f $manifest.install_dir)
    $manifestExe = [string]$manifest.exe
    Add-Check 'desktop.json 的 exe 指向 app\Koven.exe 且存在' `
      ((Test-SamePath $manifestExe $exePath) -and (Test-Path -LiteralPath $manifestExe -PathType Leaf)) `
      ("exe={0}" -f $manifestExe)
  }

  $desktopEntries = @()
  if (Test-Path -LiteralPath (Join-Path $testHome 'desktop') -PathType Container) {
    $desktopEntries = @(Get-ChildItem -LiteralPath (Join-Path $testHome 'desktop') -Force | Select-Object -ExpandProperty Name)
  }
  $expectedLayout = (($desktopEntries -contains 'app') -and ($desktopEntries -contains 'desktop.json') -and ($desktopEntries.Count -eq 2))
  Add-Check 'desktop 目录只剩 app 与 desktop.json（无 staging/旧版残留）' $expectedLayout `
    ("实际：{0}" -f ($(if ($desktopEntries.Count) { $desktopEntries -join ', ' } else { '（空）' })))

  Write-Host '=== 3. 首次启动（可选）===' -ForegroundColor Cyan
  if ($Launch) {
    if (-not (Test-Path -LiteralPath $exePath -PathType Leaf)) {
      Add-Check '主程序已启动' $false "跳过启动：$exePath 不存在"
    } else {
      # 子进程用同一个临时 home，别碰真实用户数据；ELECTRON_RUN_AS_NODE 会让 Electron 当 Node 跑。
      $app = $null
      try {
        $savedHome = $env:DEV_SWARM_HOME
        $savedRunAsNode = $env:ELECTRON_RUN_AS_NODE
        $env:DEV_SWARM_HOME = $testHome
        Remove-Item Env:ELECTRON_RUN_AS_NODE -ErrorAction SilentlyContinue
        try {
          $app = Start-Process -FilePath $exePath -WorkingDirectory $appDir -PassThru
        } finally {
          if ($null -eq $savedHome) { Remove-Item Env:DEV_SWARM_HOME -ErrorAction SilentlyContinue } else { $env:DEV_SWARM_HOME = $savedHome }
          if ($null -eq $savedRunAsNode) { Remove-Item Env:ELECTRON_RUN_AS_NODE -ErrorAction SilentlyContinue } else { $env:ELECTRON_RUN_AS_NODE = $savedRunAsNode }
        }
        Add-Check '主程序进程已启动' ($null -ne $app -and $app.Id -gt 0) ("pid={0}" -f $(if ($app) { $app.Id } else { '无' }))

        Start-Sleep -Seconds 5
        if ($null -ne $app) { $app.Refresh() }
        $alive = ($null -ne $app -and -not $app.HasExited)
        $liveDetail = if ($alive) {
          "pid={0}，5 秒后仍在运行" -f $app.Id
        } elseif ($null -ne $app) {
          "pid={0}，已退出（exit={1}）；若本机已有 Koven 实例，单实例锁会让新进程秒退" -f $app.Id, $app.ExitCode
        } else {
          '进程未创建'
        }
        Add-Check '主程序 5 秒内未退出' $alive $liveDetail
      } finally {
        # 无论检查成功与否都收掉进程树，别把 Electron/引擎留在真机上。
        if ($null -ne $app) {
          if (-not $app.HasExited) {
            & taskkill /PID $app.Id /T /F | Out-Null
            Start-Sleep -Seconds 2
            $app.Refresh()
          }
          Add-Check '启动后已关闭' $app.HasExited ("pid={0}" -f $app.Id)
        }
      }
    }
  } else {
    Add-Skip '首次启动' '未传 -Launch（只验安装产物，不启进程）'
  }
} catch {
  Add-Check '脚本执行未抛异常' $false $_.Exception.Message
} finally {
  Write-Host '=== 4. 清理 ===' -ForegroundColor Cyan
  if ($ownsHome) {
    $removed = Remove-DirectorySafely $testHome
    # 清理结果放在检查列表里：残留临时目录也算 FAIL。
    Add-Check '临时 home 已清理' $removed $testHome
  } else {
    Add-Skip '临时 home 已清理' ("使用 -HomeDir，保留现场：{0}" -f $testHome)
  }

  Write-Host '=== 5. 结论 ===' -ForegroundColor Cyan
  $failed = @($checks | Where-Object { -not $_.ok })
  $passedCount = @($checks).Count - $failed.Count
  $verdict = if ($failed.Count -eq 0) { 'PASS' } else { 'FAIL' }
  $color = if ($verdict -eq 'PASS') { 'Green' } else { 'Red' }
  Write-Host ("结论：{0}（{1} 项通过 / {2} 项失败）" -f $verdict, $passedCount, $failed.Count) -ForegroundColor $color
  if ($failed.Count -gt 0) {
    foreach ($item in $failed) { Write-Host ("  FAIL: {0} — {1}" -f $item.name, $item.detail) -ForegroundColor Red }
  }
  $verifyExit = if ($failed.Count -eq 0) { 0 } else { 1 }
}

exit $verifyExit
