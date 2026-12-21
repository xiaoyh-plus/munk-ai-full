#!/usr/bin/env bash
# 一键安装点检运行环境（Linux/macOS）：建虚拟环境 + 可编辑方式安装 munk 源码包。
# munk-* 不在 PyPI 上，必须从源码装；第三方依赖由 pip 自动解析下载。
# 用法： bash packages/agents/pointcheck-runner/scripts/setup.sh [--dry-run]
#       国内网络 export PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO="${MUNK_REPO:-}"
VENV="${VENV:-}"
PY="${MUNK_PYTHON:-}"
dry_run=0
[ "${1:-}" = "--dry-run" ] && dry_run=1

if [ -z "$PY" ]; then
    for candidate in python3 python; do
        command -v "$candidate" >/dev/null 2>&1 || continue
        "$candidate" -c "import sys" >/dev/null 2>&1 || continue   # 跳过 Windows 商店占位 stub
        PY="$candidate"; break
    done
fi
[ -n "$PY" ] || { echo "找不到 Python，先运行 packages/agents/pointcheck-runner/scripts/check_env.sh" >&2; exit 1; }

# 显式指定的源码位置不会被回退覆盖，避免测错目录
if [ -n "$REPO" ]; then
    [ -f "$REPO/src/munk/cli.py" ] || { echo "MUNK_REPO 指向的目录不是 munk 源码根：$REPO" >&2; exit 1; }
else
    for candidate in "$(cd "$SCRIPT_DIR/../../../.." && pwd)" ./munk-ai-full; do
        [ -f "$candidate/src/munk/cli.py" ] && { REPO="$candidate"; break; }
    done
fi
[ -n "$REPO" ] || { echo "找不到 munk 源码根目录，设置 MUNK_REPO" >&2; exit 1; }
[ -z "$VENV" ] && VENV="$REPO/.venv"

echo "源码： $REPO"
echo "解释器： $PY"
echo "虚拟环境： $VENV"
[ -n "${PIP_INDEX_URL:-}" ] && echo "索引： $PIP_INDEX_URL"

# macOS 自带 bash 3.2，没有 mapfile
projects=()
while IFS= read -r project_dir; do
    [ -n "$project_dir" ] && projects+=("$project_dir")
done < <(find "$REPO" -name pyproject.toml -not -path '*/node_modules/*' -not -path '*/dist/*' \
    -not -path '*/.venv/*' -exec grep -l '^name = "munk' {} \; | xargs -n1 dirname | sort)
[ "${#projects[@]}" -ge 2 ] || { echo "未发现本地 munk 包，源码不完整" >&2; exit 1; }

echo "待装本地包： ${#projects[@]} 个"
for project in "${projects[@]}"; do echo "  - $(basename "$project")"; done

if [ "$dry_run" = "1" ]; then
    echo
    echo "DryRun：以上为将要执行的内容，未创建虚拟环境、未联网。"
    echo "装完包还要取两份运行期产物（要联网）：$VENV/bin/python $SCRIPT_DIR/fetch_runtime_assets.py"
    echo "  detect.onnx（缺了 run 在 context prepare 报 NO_SUCHFILE）+ 上游钉版 platform-tools（设备列表只认 android-adb/<os>/platform-tools/adb）"
    exit 0
fi

if [ ! -x "$VENV/bin/python" ]; then
    echo "创建虚拟环境 $VENV"
    "$PY" -m venv "$VENV"
fi

index_args=()
[ -n "${PIP_INDEX_URL:-}" ] && index_args=(--index-url "$PIP_INDEX_URL")
editable=()
for project in "${projects[@]}"; do editable+=(-e "$project"); done

echo "安装 ${#projects[@]} 个本地包（可编辑）……"
"$VENV/bin/python" -m pip install --disable-pip-version-check "${index_args[@]+"${index_args[@]}"}" "${editable[@]}"

# pip install -e 不带模型也不带 adb，上游也只在打离线包时才取它们；缺件要等到 run 的 context prepare 才露出来，
# 那时规划那一发可能已经烧过 token，所以取件放在这里做完。
echo "取运行期产物（detect.onnx + 上游钉版 platform-tools）……"
if ! "$VENV/bin/python" "$SCRIPT_DIR/fetch_runtime_assets.py"; then
    echo
    echo "包装好了，但运行期产物没取齐：缺模型 run 会报 NO_SUCHFILE，缺 adb 设备列表里就没有 android。"
    echo "  照上面 FAIL 行的命令重取（adb 默认先走国内镜像，官方源只做兜底；镜像只换 URL，版本与 sha256 和上游钉的完全一致）"
    exit 1
fi

echo
echo "完成。"
echo "  激活     source $VENV/bin/activate"
echo "  启动服务 $VENV/bin/munk serve --port 16888"
echo "  都在位   $VENV/bin/python $SCRIPT_DIR/fetch_runtime_assets.py --check"
echo "           （别设 MUNK_ADB_PATH：运行期会先读它，取到位的钉版就轮不到，见 README）"
echo "  填配置   profile 根 config.yaml 要点检用的四段：runner_runtime / post_run / recording_bridge / agents.judge.tool_budget"
echo "           起服务后再跑一次 check_env，它的「配置生效」会去问 /v1/pointcheck/readiness 报实际生效值（setup 不碰这个文件，里面有通道 key）"
