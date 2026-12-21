#Requires -Version 5.1
<#
  一键安装点检运行环境（Windows）：建虚拟环境 + 以可编辑方式安装 munk 源码包。
  munk-* 不在 PyPI 上，必须从源码装；第三方依赖由 pip 自动解析下载。
  用法： powershell -ExecutionPolicy Bypass -File packages\agents\pointcheck-runner\scripts\setup.ps1
        国内网络加 -IndexUrl https://pypi.tuna.tsinghua.edu.cn/simple
#>
[CmdletBinding()]
param(
    [string]$Repo = $env:MUNK_REPO,
    [string]$Venv,
    [string]$Python,
    [string]$IndexUrl = $env:PIP_INDEX_URL,
    [switch]$DryRun
)

try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch { }
$ErrorActionPreference = "Stop"

if (-not $Python) {
    foreach ($candidate in @("python", "python3", "py-3.12", "py-3.11", "py-3.10")) {
        $cmd = Get-Command $candidate -ErrorAction SilentlyContinue
        if ($cmd) { $Python = $cmd.Source; break }
    }
}
if (-not $Python) { throw "找不到 Python，先运行 packages\agents\pointcheck-runner\scripts\check_env.ps1" }

# 显式指定的源码位置不会被回退覆盖，避免测错目录
if ($Repo) {
    if (-not (Test-Path (Join-Path $Repo "src\munk\cli.py"))) { throw "-Repo 指向的目录不是 munk 源码根：$Repo" }
    $repo = (Resolve-Path $Repo).Path
} else {
    $found = @("$PSScriptRoot\..\..\..\..", ".\munk-ai-full") |
        Where-Object { Test-Path (Join-Path $_ "src\munk\cli.py") } | Select-Object -First 1
    if (-not $found) { throw "找不到 munk 源码根目录，用 -Repo 指定或设置 MUNK_REPO" }
    $repo = (Resolve-Path $found).Path
}
if (-not $Venv) { $Venv = Join-Path $repo ".venv" }

Write-Host "源码： $repo"
Write-Host "解释器： $Python"
Write-Host "虚拟环境： $Venv"
if ($IndexUrl) { Write-Host "索引： $IndexUrl" }

# 根包 + packages/ 下所有 munk-* 项目一次性装入，让 pip 自行解析交叉依赖
$projects = @(Get-ChildItem -Path $repo -Recurse -Filter pyproject.toml -ErrorAction SilentlyContinue |
    Where-Object { $_.FullName -notmatch '\\(node_modules|dist|\.venv|\.git)\\' -and
                   (Select-String -Path $_.FullName -Pattern '^name = "munk' -Quiet) } |
    ForEach-Object { $_.DirectoryName })
if ($projects.Count -lt 2) { throw "未发现本地 munk 包，源码不完整" }
Write-Host "待装本地包： $($projects.Count) 个"
$projects | ForEach-Object { Write-Host "  - $(Split-Path $_ -Leaf)" }

if ($DryRun) {
    Write-Host ""
    Write-Host "DryRun：以上为将要执行的内容，未创建虚拟环境、未联网。"
    $fetch = Join-Path $PSScriptRoot "fetch_runtime_assets.py"
    Write-Host "装完包还要取两份运行期产物（要联网）：& (Join-Path $Venv 'Scripts\python.exe') $fetch"
    Write-Host "  detect.onnx（缺了 run 在 context prepare 报 NO_SUCHFILE）+ 上游钉版 platform-tools（设备列表只认 android-adb\windows\platform-tools\adb.exe）"
    exit 0
}

if (-not (Test-Path (Join-Path $Venv "Scripts\python.exe"))) {
    Write-Host "创建虚拟环境 $Venv"
    & $Python -m venv $Venv
    if ($LASTEXITCODE -ne 0) { throw "venv 创建失败" }
}
$venvPy = Join-Path $Venv "Scripts\python.exe"

$pipArgs = @("-m", "pip", "install", "--disable-pip-version-check")
if ($IndexUrl) { $pipArgs += @("--index-url", $IndexUrl) }
foreach ($project in $projects) { $pipArgs += @("-e", $project) }

Write-Host "安装 $($projects.Count) 个本地包（可编辑）……"
& $venvPy @pipArgs
if ($LASTEXITCODE -ne 0) { throw "pip install 失败" }

# pip install -e 不带模型也不带 adb，上游也只在打离线包时才取它们；缺件要等到 run 的 context prepare 才露出来，
# 那时规划那一发可能已经烧过 token，所以取件放在这里做完。
$fetchScript = Join-Path $PSScriptRoot "fetch_runtime_assets.py"
Write-Host "取运行期产物（detect.onnx + 上游钉版 platform-tools）……"
& $venvPy $fetchScript
if ($LASTEXITCODE -ne 0) {
    Write-Host ""
    Write-Host "包装好了，但运行期产物没取齐：缺模型 run 会报 NO_SUCHFILE，缺 adb 设备列表里就没有 android。"
    Write-Host "  照上面 FAIL 行的命令重取（adb 默认先走国内镜像，官方源只做兜底；镜像只换 URL，版本与 sha256 和上游钉的完全一致）"
    exit 1
}

Write-Host ""
Write-Host "完成。"
Write-Host "  激活     . $(Join-Path $Venv 'Scripts\Activate.ps1')"
Write-Host "  启动服务 $(Join-Path $Venv 'Scripts\munk.exe') serve --port 16888"
Write-Host "  都在位   & $venvPy $fetchScript --check"
Write-Host "           （别设 MUNK_ADB_PATH：运行期会先读它，取到位的钉版就轮不到，见 README）"
Write-Host "  填配置   profile 根 config.yaml 要点检用的四段：runner_runtime / post_run / recording_bridge / agents.judge.tool_budget"
Write-Host "           起服务后再跑一次 check_env，它的「配置生效」会去问 /v1/pointcheck/readiness 报实际生效值（setup 不碰这个文件，里面有通道 key）"
