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


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=16888)
    args = parser.parse_args()

    added = _bootstrap.bootstrap_repo_paths()
    print(f"sys.path entries added: {len(added)} (repo={_bootstrap.repo_root()})")
    print(register_runner_runtime())

    import uvicorn

    from munk.adapters.local_api.app import create_local_api_app

    # The recording bridge is a node sidecar we neither build nor need for Android runs;
    # without this flag the app raises RecordingBridgeError at startup.
    app = create_local_api_app(
        enable_mcp=False,
        mcp_host=args.host,
        mcp_port=args.port,
        start_recording_bridge=False,
    )
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
