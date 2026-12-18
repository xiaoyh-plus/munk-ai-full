"""从 munk-ai-full 这份 clone 起 Munk 的 Local API（连带它的 web-ui），并把我们的执行链挂上去。

    python packages/agents/pointcheck-runner/scripts/serve_munk_api.py [--port 16888]

不装包：见 `_bootstrap.py`。挂载靠换掉 `munk.running.runtime` 里的模块全局函数
`list_runner_runtime_factories()`，上游 0 行改动；不给我们的包注册 entry point，
是因为两个 runner runtime 并存且调用侧不传 `runtime_name` 时它会抛
RunnerRuntimeConflictError（`packages/agents/runner-agent-api/src/munk/running/runtime.py`）。
"""

from __future__ import annotations

import argparse
import os

import _bootstrap


def register_runner_runtime() -> str:
    """把我们的执行链挂到 Munk 的 runner 插槽上。

    Munk 靠"安装包时登记的 entry point"找执行器，我们这份没装包，它看不见；而它查执行器
    是在模块里按名字调 list_runner_runtime_factories()，所以换掉这个函数就够了，上游一行不改。
    MUNK_RUNNER=local 可以整份退回官方执行器，方便同一份代码做对照。
    """
    selected = (os.environ.get("MUNK_RUNNER") or "pointcheck").strip().lower()
    if selected != "pointcheck":
        return f"MUNK_RUNNER={selected}：用 Munk 自带执行器，不挂载 pointcheck"
    _bootstrap.bootstrap_repo_paths()
    import munk.running.runtime as runtime_api
    from pointcheck import munk_runtime

    def list_runner_runtime_factories() -> dict:
        return {munk_runtime.RUNTIME_ID: munk_runtime.build_runner_runtime_factory()}

    runtime_api.list_runner_runtime_factories = list_runner_runtime_factories
    return f"MUNK_RUNNER=pointcheck：执行器={munk_runtime.RUNTIME_ID}（官方 local 本次不暴露）"


def suppress_knowledge_post_action() -> str:
    """暂时关掉"行不 passed 就自动追 knowledge_post_action 子操作"（上游缺陷 U8）。

    上游没有配置开关：`post_run_child_operations.py:132` 直接在模块里按名字调
    `should_trigger_knowledge_post_action`，所以换掉这个模块全局就够了，上游 0 行改动。
    它是**成本开关，不是能力开关**：判定、产物、judge 结论都在它之前写完，砍掉只影响
    "失败行自动长出知识卡片"这一条；要恢复设 MUNK_KNOWLEDGE_POST_ACTION=1 重启即可
    （恢复前得先补 nomic-embed-text-v1.5，否则卡片写不出来）。
    """
    if (os.environ.get("MUNK_KNOWLEDGE_POST_ACTION") or "").strip().lower() in {"1", "true", "yes"}:
        return "MUNK_KNOWLEDGE_POST_ACTION=1：保留 knowledge_post_action 自动追加"
    _bootstrap.bootstrap_repo_paths()
    import munk.services.running.post_run_child_operations as hooks
    from munk.execution.models import CaseExecutionResult

    def should_trigger_knowledge_post_action(result: CaseExecutionResult) -> bool:
        return False

    hooks.should_trigger_knowledge_post_action = should_trigger_knowledge_post_action
    return "已关闭：非 passed 行不再自动追加 knowledge_post_action 子操作"


def align_child_operation_home() -> str:
    """把 MUNK_HOME 钉成 profile 根，让 API 派生的子进程和父进程看同一棵数据树（U9 的根因）。

    父进程算路径走 `munk.user_data.munkai_home()`：没设 MUNK_HOME 时就是 profile 根，所以这条
    对父进程是恒等操作。子进程走 CLI 入口 `cli.py:53` 的 `apply_default_home(WORKSPACE, cwd)`
    → `<repo>/.munk`，而 `services/operations/launcher.py:41` 只透传 operation id/db、不透传
    home，于是它按 `<repo>/.munk/assets/plans/...` 去找 plan 并报 not found（plan 其实在 profile
    根下面）。设了 MUNK_HOME 之后子进程落进 `storage_mode.py:60` 的 ENV_OVERRIDE 分支，两棵树合一。
    """
    _bootstrap.bootstrap_repo_paths()
    from munk.storage_mode import ENV_MUNK_HOME, default_profile_home
    from munk.user_data import munkai_home

    before = munkai_home()
    if os.environ.get(ENV_MUNK_HOME):
        return f"MUNK_HOME 已由外部设为 {os.environ[ENV_MUNK_HOME]}（父进程路径根={before}）"
    os.environ[ENV_MUNK_HOME] = str(default_profile_home().resolve())
    return f"子操作根目录已对齐：MUNK_HOME={os.environ[ENV_MUNK_HOME]}（父进程本来就用这一根）"


def suppress_optimize_post_action() -> str:
    """暂时关掉"judge 说该优化就自动追 optimize_case 子操作"（U9 的成本半边）。

    上游没有开关：`OptimizeCasePolicy.should_trigger`（`services/optimization/policy.py:14-29`）
    只看 judge 写的 `needs_optimization` 和几个 signal，judge 一置真就追。封点在
    `post_run_child_operations.py:28` 按名字调的那个模块全局，和 P11 同一手法，上游 0 行改动。
    开回来设 `MUNK_OPTIMIZE_POST_ACTION=1` 重启——上面那条根目录对齐已经把"子进程找不到 plan"
    修掉了，所以开回来它是**真能跑通**的，也就是真会开始按每条失败行烧一发模型请求。
    """
    if (os.environ.get("MUNK_OPTIMIZE_POST_ACTION") or "").strip().lower() in {"1", "true", "yes"}:
        return "MUNK_OPTIMIZE_POST_ACTION=1：保留 optimize_case 自动追加"
    _bootstrap.bootstrap_repo_paths()
    import munk.services.running.post_run_child_operations as hooks
    from munk.execution.models import CaseExecutionResult, PlanExecutionRequest
    from munk.services.operations.service import OperationTracker

    def _run_optimize_child_if_needed(
        *,
        parent_tracker: OperationTracker,
        request: PlanExecutionRequest,
        result: CaseExecutionResult,
    ) -> None:
        return None

    hooks._run_optimize_child_if_needed = _run_optimize_child_if_needed
    return "已关闭：judge 建议优化也不再自动追加 optimize_case 子操作"


def use_npm_recording_bridge() -> str:
    """让录屏 sidecar 用 npm 装出来的依赖起，不去要求 pnpm（P14）。

    上游 `RecordingBridgeManager._build_command` 的 dev 分支（`services/recording/bridge_manager.py:340-358`）
    硬要求 `pnpm` 在 PATH 上，再 `pnpm --dir … exec fastify start …`。这份 sidecar 的依赖是 npm 装的
    （`node_modules/fastify-cli/cli.js` 在位），pnpm 没有也装不上（这台机器的 Node 是手工放的独立副本），
    所以换成 `node <cwd>/node_modules/fastify-cli/cli.js start …`：参数形状、cwd、端口协商全不动，
    只把"谁来 exec"换掉。node 仍旧走上游同一个 `shutil_which`（:340/:426），前提是"node 在 PATH 上"，
    这条上游本来就有；本机的 Node 是手工放的独立副本、不在 PATH，所以额外读 `MUNK_NODE_BIN` 指绝对路径
    （和 `MUNK_ADB_PATH` 同一个套路），不给它写死任何机器相关的路径。
    distribution 分支（打包发布用的 bundled node + standalone_bootstrap）原样交给上游，不碰。
    """
    if (os.environ.get("MUNK_RECORDING_BRIDGE") or "").strip().lower() in {"pnpm", "upstream"}:
        return "MUNK_RECORDING_BRIDGE=upstream：用上游的 pnpm 起法"
    _bootstrap.bootstrap_repo_paths()
    from munk.services.recording import bridge_manager as bridge_hooks
    from munk.services.recording.bridge_manager import RecordingBridgeManager

    original = RecordingBridgeManager._build_command

    def _build_command(self, *, port: int) -> list[str]:
        if bridge_hooks.resolve_runtime_layout().layout_mode == "distribution":
            return original(self, port=port)
        node_bin = bridge_hooks.shutil_which(os.environ.get("MUNK_NODE_BIN") or "node")
        fastify_cli = self.fastify_cli_path
        if node_bin is None or not fastify_cli.exists():
            return original(self, port=port)
        return [
            node_bin,
            str(fastify_cli),
            "start",
            "-l",
            "warn",
            "-a",
            self._host,
            "-p",
            str(port),
            "dist/app.js",
        ]

    RecordingBridgeManager._build_command = _build_command
    return "录屏 sidecar 起法：node + node_modules/fastify-cli/cli.js（npm 装的依赖，不需要 pnpm）"


def mount_table_import(app) -> str:
    """把"点检表 → plan"这条路由挂到 Local API 上（页面里导入 CSV 的后端半边）。

    上游 0 行改动：`create_local_api_app()` 返回的就是普通 FastAPI app，`include_router` 加一条路径即可。
    要退回没有这条路由的状态设 `MUNK_POINTCHECK_TABLE_API=0` 重启——页面上的 CSV 分支会报 404，JSON 导入照旧。
    """
    if (os.environ.get("MUNK_POINTCHECK_TABLE_API") or "").strip().lower() in {"0", "false", "no"}:
        return "MUNK_POINTCHECK_TABLE_API=0：不挂点检表导入路由"
    _bootstrap.bootstrap_repo_paths()
    from pointcheck.table_import_api import build_table_import_router

    app.include_router(build_table_import_router())
    return "已挂载：POST /v1/pointcheck/plans:import-table（点检表 CSV 直接导入成 plan）"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=16888)
    args = parser.parse_args()

    added = _bootstrap.bootstrap_repo_paths()
    print(f"sys.path entries added: {len(added)} (repo={_bootstrap.repo_root()})")
    print(register_runner_runtime())
    print(suppress_knowledge_post_action())
    print(align_child_operation_home())
    print(suppress_optimize_post_action())
    print(use_npm_recording_bridge())

    import uvicorn

    from munk.adapters.local_api.app import create_local_api_app

    # 录屏 sidecar 是**懒启动**的：真正点录屏时 `RecordingBridgeManager.ensure_running()` 才 spawn，
    # 所以这里跳过开机自启只是为了不让 serve 被"可选 sidecar 没就绪"整片打死（U11），不是禁用录屏。
    # 前提是 `dist/app.js` 和 `scrcpy server.bin` 都在，缺了录屏会在第一次点击时报缺产物（见 README）。
    app = create_local_api_app(
        enable_mcp=False,
        mcp_host=args.host,
        mcp_port=args.port,
        start_recording_bridge=False,
    )
    print(mount_table_import(app))
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
