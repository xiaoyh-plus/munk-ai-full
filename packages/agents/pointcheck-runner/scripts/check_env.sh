#!/usr/bin/env bash
# 点检环境前置条件自检（Linux/macOS）。只读，不安装、不下载。
# 用法： bash packages/agents/pointcheck-runner/scripts/check_env.sh
# 退出码：0 = 必需项全部满足；1 = 有必需项缺失。

failed=0
show() { # $1=级别 $2=名称 $3=是否通过 $4=详情 [$5=提示]
    if [ "$3" = "0" ]; then
        mark=PASS
    elif [ "$1" = "必需" ]; then
        mark=FAIL; failed=1
    else
        mark=WARN
    fi
    printf '[%-4s] %-16s %s\n' "$mark" "$2" "$4"
    [ "$mark" != "PASS" ] && [ -n "$5" ] && printf '       -> %s\n' "$5"
    return 0
}

echo "# 环境自检  $(uname -srm)"

# 1. Python 解释器（必需）
py=""
for candidate in "${MUNK_PYTHON:-}" python3 python; do
    [ -n "$candidate" ] && command -v "$candidate" >/dev/null 2>&1 || continue
    "$candidate" -c "import sys" >/dev/null 2>&1 || continue   # 跳过 Windows 商店占位 stub
    py="$candidate"; break
done
if [ -z "$py" ]; then
    show 必需 python 1 "没有可执行的 python3（PATH 中存在但拒绝运行的占位程序也会被跳过）" \
        "安装 Python 3.10-3.12：macOS 用 brew install python@3.12，Debian/Ubuntu 用 apt install python3 python3-venv"
else
    raw="$("$py" --version 2>&1)"
    major="$(echo "$raw" | sed -n 's/Python \([0-9]*\).*/\1/p')"
    minor="$(echo "$raw" | sed -n 's/Python [0-9]*\.\([0-9]*\).*/\1/p')"
    if [ -z "$major" ] || [ "$major" -lt 3 ] || { [ "$major" -eq 3 ] && [ "${minor:-0}" -lt 10 ]; }; then
        show 必需 python 1 "$py -> $raw（低于 3.10）" "安装 Python 3.10 及以上"
    elif [ "$major" -gt 3 ] || [ "${minor:-0}" -ge 13 ]; then
        show 必需 python 0 "$py -> $raw"
        echo "       -> 上游以 3.10.20 构建发布，>=3.13 属未测范围"
    else
        show 必需 python 0 "$py -> $raw"
    fi
    "$py" -m venv --help >/dev/null 2>&1 && show 必需 venv 0 "python -m venv 可用" || \
        show 必需 venv 1 "python -m venv 不可用" "Debian/Ubuntu: apt install python3-venv"
    pip_raw="$("$py" -m pip --version 2>&1)"
    echo "$pip_raw" | grep -q '^pip ' && show 必需 pip 0 "$pip_raw" || \
        show 必需 pip 1 "pip 不可用：$pip_raw" "$py -m ensurepip --upgrade"
fi

# 2. munk 源码基线（必需）：PyPI 上没有 munk-*，只能从源码装
repo=""
if [ -n "${MUNK_REPO:-}" ]; then
    # 显式指定的位置不会被回退覆盖
    [ -f "$MUNK_REPO/src/munk/cli.py" ] && repo="$MUNK_REPO"
else
    for candidate in "$(cd "$(dirname "$0")/../../../.." && pwd)" ./munk-ai-full; do
        [ -f "$candidate/src/munk/cli.py" ] && { repo="$candidate"; break; }
    done
fi
if [ -z "$repo" ]; then
    show 必需 "munk 源码" 1 "未找到源码根目录$( [ -n "${MUNK_REPO:-}" ] && echo "（MUNK_REPO=$MUNK_REPO 无效）" )" \
        "clone v0.34.1 基线后设置 MUNK_REPO"
else
    count=$(find "$repo" -name pyproject.toml -not -path '*/node_modules/*' -exec grep -l '^name = "munk' {} \; 2>/dev/null | wc -l | tr -d ' ')
    show 必需 "munk 源码" 0 "$repo（$count 个 munk 项目）"
fi

# 3. adb 与运行期模型
# PATH 上这份只喂我们的执行链；Munk 自己的设备列表走仓库内 android-adb/<os>/platform-tools/adb，
# 那条查找不回退 PATH（src/munk/runtime_distribution/resolver.py:163-167）。
if command -v adb >/dev/null 2>&1; then
    ver="$(adb version | sed -n 's/.*Version //p')"
    devices="$(adb devices | awk 'NR>1 && $2=="device"' | wc -l | tr -d ' ')"
    show 可选 adb 0 "adb $ver，已授权设备 $devices 台"
else
    show 可选 adb 1 "找不到 adb" "只跑离线雏形评测可忽略；跑真机前装 Android platform-tools"
fi

# 缺哪份件、版本对不对、有没有被 MUNK_ADB_PATH 盖过去——判据全在 fetch_runtime_assets.py 里，
# 这个脚本只去问它，不在 shell 里再算一遍 sha 和 Pkg.Revision（那会变成第二份真相）。
fetch_script="$(cd "$(dirname "$0")" && pwd)/fetch_runtime_assets.py"
assets=""
[ -f "$fetch_script" ] && assets="$("${py:-python3}" "$fetch_script" --check 2>&1)"
if [ -z "$assets" ]; then
    show 可选 "运行期产物" 1 "问不到 $fetch_script 的结论" \
        "确认脚本在（$fetch_script），或直接把它的 --check 输出贴回来"
else
    missing="$(printf '%s\n' "$assets" | grep -c '^\[FAIL\]')"
    total="$(printf '%s\n' "$assets" | grep -c '^\[')"
    if [ "$missing" = "0" ]; then
        show 可选 "运行期产物" 0 "$total 项都在位（detect.onnx + 上游钉版 platform-tools，且没被 MUNK_ADB_PATH 盖过）"
    else
        show 可选 "运行期产物" 1 "$missing/$total 项没到位（setup.sh 装完包会自动取一次）" "照下面每项自带的命令修：缺件重取（adb 默认先走国内镜像），变量指错了就 unset"
        printf '%s\n' "$assets" | grep '^\[' | sed 's/^/       /'
    fi
fi

# 4. node（web-ui 报告页要它构建，录屏 sidecar 要它起 API）
# 只查"这个 shell 找不找得到 node"是不够的：起桥的是常驻的 `munk serve` 进程，它只认自己那份 PATH，
# 而 `.zshrc` 里的 PATH 只对交互式 shell 生效。所以这里分三层量：当前 shell / 非交互 shell / 真在跑的 serve。
find_in_path() { # $1=PATH 值 $2=可执行名；打印第一个命中的绝对路径，找不到返回 1
    old_ifs=$IFS; IFS=:
    for dir in $1; do
        [ -x "$dir/$2" ] && { printf '%s\n' "$dir/$2"; IFS=$old_ifs; return 0; }
    done
    IFS=$old_ifs
    return 1
}

serve_pid="$(pgrep -f 'munk serve' 2>/dev/null | head -n 1)"
serve_path=""
[ -n "$serve_pid" ] && serve_path="$(ps eww -p "$serve_pid" 2>/dev/null | tr ' ' '\n' | sed -n 's/^PATH=//p' | head -n 1)"
node_here="$(command -v node 2>/dev/null)"
# 干净环境跑一次非交互 shell：这样只会读到 `.zshenv` 那类每次启动都生效的文件，读不到 `.zshrc`。
# 直接 `zsh -c` 不行——子进程继承本终端已导出的 PATH，永远"找得到"，量出来是假绿。
node_cold="$(env -i HOME="$HOME" USER="${USER:-}" "${SHELL:-/bin/zsh}" -c 'command -v node' 2>/dev/null)"

if [ -n "$serve_pid" ]; then
    if [ -n "$serve_path" ]; then
        serve_node="$(find_in_path "$serve_path" node 2>/dev/null)"
        if [ -n "$serve_node" ]; then
            show 可选 node 0 "serve pid $serve_pid 的 PATH 里有 node（$serve_node），录屏起桥认的就是这份"
        else
            show 可选 node 1 "serve pid $serve_pid 在跑，但它的 PATH 里没有 node——点录屏会 503" \
                "把 node 目录写进 ~/.zshenv 再重启 serve（PATH 是进程起时定死的，本终端补上不影响它）"
        fi
    else
        show 可选 node 1 "serve pid $serve_pid 在跑，但读不到它的环境，无法断定它看没看见 node" \
            "手动核一下：ps eww -p $serve_pid | tr ' ' '\n' | grep ^PATH="
    fi
elif [ -z "$node_cold" ] && [ -z "$node_here" ]; then
    show 可选 node 1 "未安装 node（本终端与干净环境的非交互 shell 都找不到）" \
        "需要 web-ui 报告页或录屏时再装 Node 20+"
elif [ -z "$node_cold" ]; then
    show 可选 node 1 "本终端找得到 node（$node_here），但干净环境的非交互 shell 找不到" \
        "PATH 多半只写在 ~/.zshrc（只有交互式 shell 读得到）。serve 若不是从交互式终端起的，点录屏就 503——把 node 目录写进 ~/.zshenv"
else
    major="$("$node_cold" --version 2>/dev/null | sed 's/v\([0-9]*\).*/\1/')"
    if [ "${major:-0}" -lt 20 ]; then
        show 可选 node 1 "node $("$node_cold" --version 2>&1) 低于 20" "apps/web-ui 需要 Node 20+"
    else
        show 可选 node 0 "node $("$node_cold" --version 2>&1)（$node_cold），非交互 shell 也找得到"
    fi
fi

# 5. 点检要的那几个 profile 配置：只问在跑的那个服务，脚本自己不再解析 config.yaml。
# 那几个 key 里三个是每次运行现读、`recording_bridge.autostart` 是起服务时读一次，
# 所以"文件里写了"和"这个进程里有"是两件事——这条答后者，判据在服务端（pointcheck/readiness_api.py）。
api_base="${MUNK_API_BASE:-http://127.0.0.1:16888}"
if command -v curl >/dev/null 2>&1; then
    readiness="$(curl -fsS --max-time 3 "$api_base/v1/pointcheck/readiness?fmt=text" 2>/dev/null)"
    if [ -z "$readiness" ]; then
        show 可选 "配置生效" 1 "问不到 $api_base 上的服务（没起，或端口不是这个）" \
            "起服务后再跑一次本脚本：.venv/bin/munk serve --port 16888（换端口就设 MUNK_API_BASE）"
    elif ! printf '%s\n' "$readiness" | grep -q '^# 点检配置自检'; then
        # 路由没挂上时 /v1/... 会被 UI 的 catch-all 兜成 200 HTML，光看"有没有 FAIL 行"会假绿
        show 可选 "配置生效" 1 "$api_base 回的不是自检内容（路由没挂上就会被前端兜底吞成 HTML）" \
            "重装本包再重启 serve：pip install -e packages/agents/pointcheck-runner --no-deps"
    else
        total="$(printf '%s\n' "$readiness" | grep -c '^\[')"
        bad="$(printf '%s\n' "$readiness" | grep -c '^\[FAIL\]')"
        if [ "$bad" = "0" ]; then
            show 可选 "配置生效" 0 "$api_base 报的 $total 项全部生效"
        else
            show 可选 "配置生效" 1 "$api_base 有 $bad 项没生效（下面原样贴服务的回答）" \
                "改完 profile 的 config.yaml：只有 recording_bridge.autostart 要重启 serve，其余每次运行现读"
            printf '%s\n' "$readiness" | grep -v '^结论' | sed 's/^/       /'
        fi
    fi
else
    show 可选 "配置生效" 1 "本机没有 curl，问不到服务" "装 curl，或自己在浏览器里开 $api_base/v1/pointcheck/readiness?fmt=text"
fi

echo
if [ "$failed" = "1" ]; then
    echo "结论：必需项未满足，先补齐再运行 scripts/setup.sh"
    exit 1
fi
echo "结论：必需项满足。下一步运行 scripts/setup.sh 建立虚拟环境并安装本地包。"
