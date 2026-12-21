#Requires -Version 5.1
<#
  点检环境前置条件自检（Windows）。只读，不安装、不下载、不改动任何文件。
  用法： powershell -ExecutionPolicy Bypass -File packages\agents\pointcheck-runner\scripts\check_env.ps1
  退出码：0 = 必需项全部满足；1 = 有必需项缺失。
#>
[CmdletBinding()]
param(
    [string]$Repo = $env:MUNK_REPO,
    [string]$Python
)

try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch { }

$script:failed = $false

function Show-Check {
    param([string]$Level, [string]$Name, [bool]$Ok, [string]$Detail, [string]$Hint = "")
    $mark = if ($Ok) { "PASS" } else { if ($Level -eq "必需") { $script:failed = $true; "FAIL" } else { "WARN" } }
    Write-Host ("[{0,-4}] {1,-16} {2}" -f $mark, $Name, $Detail)
    if (-not $Ok -and $Hint) { Write-Host ("       -> {0}" -f $Hint) }
}

function Get-Python {
    if ($Python) { return $Python }
    foreach ($candidate in @("python", "python3")) {
        $cmd = Get-Command $candidate -ErrorAction SilentlyContinue
        if ($cmd) { return $cmd.Source }
    }
    foreach ($ver in @("3.12", "3.11", "3.10")) {
        $cmd = Get-Command "py-$ver" -ErrorAction SilentlyContinue
        if ($cmd) { return $cmd.Source }
    }
    return $null
}

Write-Host "# 环境自检  $([System.Runtime.InteropServices.RuntimeInformation]::OSDescription)"

# 1. Python 解释器（必需）
$py = Get-Python
if (-not $py) {
    Show-Check "必需" "python" $False "PATH 中找不到 python" "安装 Python 3.10-3.12 并勾选 Add to PATH"
} else {
    $raw = (& $py --version 2>&1) -join ""
    $ver = if ($raw -match "(\d+)\.(\d+)\.(\d+)") { [version]"$($Matches[1]).$($Matches[2]).$($Matches[3])" } else { $null }
    if (-not $ver) {
        Show-Check "必需" "python" $False "$py 无法解析版本" "确认是 CPython 而非商店占位程序"
    } elseif ($ver -lt [version]"3.10") {
        Show-Check "必需" "python" $False "$py -> $raw（低于 3.10）" "安装 Python 3.10 及以上"
    } elseif ($ver -ge [version]"3.13") {
        Show-Check "必需" "python" $True "$py -> $raw"
        Write-Host "       -> 上游以 3.10.20 构建发布，3.13 属未测范围；依赖编译失败时降级到 3.10-3.12"
    } else {
        Show-Check "必需" "python" $True "$py -> $($ver.ToString())"
    }

    # 2. venv / pip（必需）：虚拟环境和装包能力
    $venvOk = ((& $py -m venv --help 2>&1) -join "").Length -gt 0 -and $LASTEXITCODE -eq 0
    Show-Check "必需" "venv" $venvOk $(if ($venvOk) { "python -m venv 可用" } else { "python -m venv 不可用" }) `
        $(if (-not $venvOk) { "换用完整 Python 发行版（Windows 安装器默认带 ensurepip）" } else { "" })
    $pipRaw = (& $py -m pip --version 2>&1) -join ""
    Show-Check "必需" "pip" ($pipRaw -match "pip \d") $pipRaw $(if ($pipRaw -notmatch "pip \d") { "python -m ensurepip --upgrade" } else { "" })
}

# 3. munk 源码基线（必需）：PyPI 上没有 munk-*，只能从源码装
if ($Repo) {
    if (-not (Test-Path (Join-Path $Repo "src\munk\cli.py"))) {
        Show-Check "必需" "munk 源码" $False "-Repo 指向的目录不是 munk 源码根：$Repo" "确认 clone 完整"
    } else {
        $found = $Repo
    }
} else {
    $found = @("$PSScriptRoot\..\..\..\..", "$PSScriptRoot\..\..\..\..") |
        Where-Object { Test-Path (Join-Path $_ "src\munk\cli.py") } | Select-Object -First 1
    if (-not $found) {
        Show-Check "必需" "munk 源码" $False "未找到源码根目录" "clone v0.34.1 基线后用 -Repo 指定，或设置 MUNK_REPO"
    }
}
if ($found) {
    $count = @(Get-ChildItem -Path $found -Recurse -Filter pyproject.toml -ErrorAction SilentlyContinue |
        Where-Object { Select-String -Path $_.FullName -Pattern '^name = "munk' -Quiet }).Count
    Show-Check "必需" "munk 源码" $True "$((Resolve-Path $found).Path)（$count 个 munk 项目）"
}

# 4. adb（跑真机需要，离线评测不需要）
$adb = Get-Command adb -ErrorAction SilentlyContinue
if (-not $adb) {
    Show-Check "可选" "adb" $False "PATH 中找不到 adb" "只跑离线雏形评测可忽略；跑真机前装 Android platform-tools"
} else {
    $adbVer = ((& adb version 2>&1) | Select-String "Version").Line -replace ".*Version\s+", ""
    $devices = @((& adb devices 2>&1) | Where-Object { $_ -match "\tdevice$" }).Count
    Show-Check "可选" "adb" $True "adb $adbVer，已授权设备 $devices 台"
}

# 4b. 缺哪份件、版本对不对、有没有被 MUNK_ADB_PATH 盖过去——判据全在 fetch_runtime_assets.py 里，
# 这个脚本只去问它，不在 PowerShell 里再算一遍 sha 和 Pkg.Revision（那会变成第二份真相）。
# Munk 自己的设备列表读的是仓库内 android-adb\windows\platform-tools\adb.exe，那条查找不回退 PATH
# （src/munk/runtime_distribution/resolver.py:163-167），所以 PATH 上有 adb 不等于页面能列出设备。
$fetchScript = Join-Path $PSScriptRoot "fetch_runtime_assets.py"
$assets = if ($py -and (Test-Path $fetchScript)) {
    @((& $py $fetchScript --check 2>&1) -split "\r?\n" | Where-Object { $_ })
} else { @() }
if ($assets.Count -eq 0) {
    Show-Check "可选" "运行期产物" $False "问不到 $fetchScript 的结论" "确认脚本在，或直接把它的 --check 输出贴回来"
} else {
    $assetBad = @($assets | Where-Object { $_ -match '^\[FAIL\]' }).Count
    $assetTotal = @($assets | Where-Object { $_ -match '^\[' }).Count
    if ($assetBad -eq 0) {
        Show-Check "可选" "运行期产物" $True "$assetTotal 项都在位（detect.onnx + 上游钉版 platform-tools，且没被 MUNK_ADB_PATH 盖过）"
    } else {
        Show-Check "可选" "运行期产物" $False "$assetBad/$assetTotal 项没到位（setup.ps1 装完包会自动取一次）" `
            "照下面每项自带的命令修：缺件重取（adb 默认先走国内镜像），变量指错了就 unset `$env:MUNK_ADB_PATH"
        $assets | Where-Object { $_ -match '^\[' } | ForEach-Object { Write-Host ("       {0}" -f $_) }
    }
}

# 5. node（web-ui 报告页要它构建，录屏 sidecar 要它起 API）
# 和 .sh 那份同一个坑：量的是**这个终端**的 PATH，而真正需要 node 的是常驻的 `munk serve` 进程，
# 它只认自己启动那一刻的 PATH。Windows 改环境变量同样只影响之后新建的进程，所以在跑 serve 时补一句。
$node = Get-Command node -ErrorAction SilentlyContinue
$serving = @(Get-CimInstance Win32_Process -Filter "Name LIKE '%python%'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -match 'munk\s+serve' })
if (-not $node) {
    Show-Check "可选" "node" $False "本终端找不到 node" "需要 web-ui 报告页或录屏时再装 Node 20+；装完要重启在跑的 serve"
} else {
    $nodeRaw = (& $node.Source --version) -join ""
    $major = [int]($nodeRaw -replace "v(\d+).*", '$1')
    if ($major -lt 20) {
        Show-Check "可选" "node" $False "node $nodeRaw 低于 20" "apps/web-ui 需要 Node 20 及以上"
    } elseif ($serving.Count -gt 0) {
        Show-Check "可选" "node" $True "node $nodeRaw（$($node.Source)）；serve pid $(@($serving[0].ProcessId) -join ',') 在跑" `
            "录屏起桥认的是 serve 那个进程自己的 PATH：改过 node 位置就要重启 serve，本终端补 PATH 不影响它"
    } else {
        Show-Check "可选" "node" $True "node $nodeRaw（$($node.Source)）"
    }
}

# 6. 点检要的那几个 profile 配置：只问在跑的那个服务，脚本自己不再解析 config.yaml。
# 那几个 key 里三个是每次运行现读、recording_bridge.autostart 是起服务时读一次，
# 所以"文件里写了"和"这个进程里有"是两件事——这条答后者，判据在服务端（pointcheck/readiness_api.py）。
$apiBase = if ($env:MUNK_API_BASE) { $env:MUNK_API_BASE.TrimEnd('/') } else { "http://127.0.0.1:16888" }
try {
    $readiness = (Invoke-WebRequest -Uri "$apiBase/v1/pointcheck/readiness?fmt=text" -UseBasicParsing -TimeoutSec 3).Content
} catch { $readiness = "" }
if (-not $readiness) {
    Show-Check "可选" "配置生效" $False "问不到 $apiBase 上的服务（没起，或端口不是这个）" `
        "起服务后再跑一次本脚本：.venv\Scripts\munk.exe serve --port 16888（换端口就设 `$env:MUNK_API_BASE）"
} elseif ($readiness -notmatch '# 点检配置自检') {
    # 路由没挂上时 /v1/... 会被 UI 的 catch-all 兜成 200 HTML，光数 FAIL 行会假绿
    Show-Check "可选" "配置生效" $False "$apiBase 回的不是自检内容（路由没挂上就会被前端兜底吞成 HTML）" `
        "重装本包再重启 serve：pip install -e packages\agents\pointcheck-runner --no-deps"
} else {
    $lines = @($readiness -split "\r?\n" | Where-Object { $_ })
    $bad = @($lines | Where-Object { $_ -match '^\[FAIL\]' }).Count
    $total = @($lines | Where-Object { $_ -match '^\[' }).Count
    if ($bad -eq 0) {
        Show-Check "可选" "配置生效" $True "$apiBase 报的 $total 项全部生效"
    } else {
        Show-Check "可选" "配置生效" $False "$apiBase 有 $bad 项没生效（下面原样贴服务的回答）" `
            "改完 profile 的 config.yaml：只有 recording_bridge.autostart 要重启 serve，其余每次运行现读"
        $lines | Where-Object { $_ -notmatch '^结论' } | ForEach-Object { Write-Host ("       {0}" -f $_) }
    }
}

Write-Host ""
if ($script:failed) {
    Write-Host "结论：必需项未满足，先补齐再运行 scripts\setup.ps1"
    exit 1
}
Write-Host "结论：必需项满足。下一步运行 scripts\setup.ps1 建立虚拟环境并安装本地包。"
exit 0
