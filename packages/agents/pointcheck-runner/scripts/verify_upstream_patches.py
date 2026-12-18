"""Check the upstream patches without spending a single model token.

The run-parameterisation patches are verified by calling the patched function directly with a
synthetic request instead of running a case; the device-discovery patch is verified with stub
factories, so no device and no sidecar is touched.

    python packages/agents/pointcheck-runner/scripts/verify_upstream_patches.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import _bootstrap

REPO = _bootstrap.repo_root()
FAILURES: list[str] = []


bootstrap_repo_paths = _bootstrap.bootstrap_repo_paths

def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail else ""))
    if not ok:
        FAILURES.append(name)


def build_case(budget: dict[str, object] | None):
    from munk.testing.models import CaseBudget, TestCase

    return TestCase(
        case_id="001",
        title="verify",
        intent="verify",
        runner_goal="verify",
        budget=None if budget is None else CaseBudget(**budget),
    )


def build_app_target():
    from munk.app import AndroidAppIdentity, AppTarget

    return AppTarget(app_id="settings", platform="android", android=AndroidAppIdentity(package_name="com.android.settings"))


def check_case_budget() -> None:
    from munk.execution.models import CaseExecutionRequest
    from munk.running.models import RunnerRequest
    from munk.services.running.runtime_host import build_run_start_params as host_build
    from munk_runner_local.context import build_run_start_params as runner_build

    app_target = build_app_target()
    builders = {
        "host": lambda **kw: host_build(
            request=CaseExecutionRequest(app_id="settings", plan_id="smoke", app_target=app_target, **kw),
            resolved_config=None,
        ),
        "runner": lambda **kw: runner_build(
            request=RunnerRequest(
                app_id="settings", plan_id="smoke", case_id="001", app_target=app_target, **kw
            ),
            resolved_config=None,
        ),
    }
    cli_like = {"max_steps": 30, "max_seconds": 600.0}
    scenarios = (
        ("row budget caps the run", {"max_steps": 2, "max_seconds": 90.0}, (2, 90.0)),
        ("no declared budget keeps config/CLI", None, (30, 600.0)),
        ("partial budget keeps the other key", {"max_seconds": 45.0}, (30, 45.0)),
    )
    for label, case in builders.items():
        for name, budget, expected in scenarios:
            params = case(case=build_case(budget), runtime_overrides=dict(cli_like))
            got = (params.runtime.max_steps, params.runtime.max_seconds)
            check(f"{label} build_run_start_params: {name}", got == expected, f"got {got} want {expected}")


def check_judge_tool_budget() -> None:
    from munk.agent_base.pydantic_model_factory import build_pydantic_ai_openai_model
    from munk.config.schema import MunkConfig, OpenAICompatibleSection
    from munk_judge_local.agent import PydanticAiJudgeAgent
    from munk_judge_local.service import _resolve_judge_tool_budget
    from munk_judge_local.tool_models import DEFAULT_JUDGE_TOOL_BUDGET

    check("config without agents.judge.tool_budget keeps upstream default",
          _resolve_judge_tool_budget(MunkConfig()) == DEFAULT_JUDGE_TOOL_BUDGET,
          f"default={DEFAULT_JUDGE_TOOL_BUDGET}")
    single_shot = MunkConfig.model_validate({"agents": {"judge": {"tool_budget": 0}}})
    check("config agents.judge.tool_budget=0 is read",
          _resolve_judge_tool_budget(single_shot) == 0)

    # A local model object keeps the constructor offline; nothing here talks to a channel.
    model = build_pydantic_ai_openai_model(
        OpenAICompatibleSection(base_url="http://127.0.0.1:9/v1", api_key="none", model="stub-vl"),
        config=MunkConfig(),
    )
    registered: dict[int, list[str]] = {}
    for budget in (0, DEFAULT_JUDGE_TOOL_BUDGET):
        agent = PydanticAiJudgeAgent(model=model, tool_budget=budget)._agent
        tools = agent._function_toolset.tools
        registered[budget] = sorted(getattr(tools[k], "name", k) for k in tools)
    check("tool_budget=0 registers no judge tools (single request, no re-billed prompt)",
          registered[0] == [], f"tools={registered[0]}")
    check("default tool_budget still registers the read tools",
          len(registered[DEFAULT_JUDGE_TOOL_BUDGET]) == 6,
          f"tools={registered[DEFAULT_JUDGE_TOOL_BUDGET]}")


def check_device_discovery_isolation() -> None:
    import munk.adapters.shared.device_queries as device_queries
    from munk.device import DeviceDescriptor

    class BrokenFactory:
        def list_device_descriptors(self) -> list[DeviceDescriptor]:
            raise RuntimeError("ios device bridge build output missing")

    class WorkingFactory:
        def list_device_descriptors(self) -> list[DeviceDescriptor]:
            return [DeviceDescriptor(platform="android", device_ref="emulator-5554",
                                     display_name="Pixel", kind="emulator")]

    original = device_queries.list_device_runtime_factories
    original_resolve = device_queries.resolve_device_runtime_factory
    device_queries.list_device_runtime_factories = lambda: {"broken": BrokenFactory(), "working": WorkingFactory()}
    device_queries.resolve_device_runtime_factory = lambda **kwargs: WorkingFactory()
    try:
        payload = device_queries.list_devices_payload(None)
        explicit = device_queries.list_devices_payload("android")
    finally:
        device_queries.list_device_runtime_factories = original
        device_queries.resolve_device_runtime_factory = original_resolve

    check("P9 discovery: a broken runtime does not blank the healthy ones",
          [item.device_ref for item in payload.items] == ["emulator-5554"],
          f"items={[item.device_ref for item in payload.items]}")
    check("P9 discovery: the broken runtime is reported, not swallowed",
          [failure.runtime for failure in payload.discovery_failures] == ["broken"],
          f"failures={[f.runtime for f in payload.discovery_failures]}")
    check("P9 discovery: explicit platform keeps the upstream single-factory path",
          [item.device_ref for item in explicit.items] == ["emulator-5554"] and not explicit.discovery_failures)

    from munk.adapters.shared.payload_models import DeviceListData

    check("P9 discovery: the failure list is part of the serialised response",
          "discovery_failures" in DeviceListData().model_dump(mode="json"))


def check_post_run_child_switches() -> None:
    """P11/P12 是挂在我们 serve launcher 里的开关，这里验的是"挂对了地方"，不是行为。

    行为级验证走的是真实 result.json（见 LOCAL_PATCHES.md 的 P11/P12），这里不重复发请求。
    """
    import os
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import munk.services.running.post_run_child_operations as hooks
    import serve_munk_api

    optimize_original = hooks._run_optimize_child_if_needed
    knowledge_original = hooks.should_trigger_knowledge_post_action
    home_original = os.environ.get("MUNK_HOME")
    switches = ("MUNK_KNOWLEDGE_POST_ACTION", "MUNK_OPTIMIZE_POST_ACTION")
    saved = {name: os.environ.get(name) for name in switches}
    try:
        for name in switches:
            os.environ[name] = "1"
        check("P11 switch: MUNK_KNOWLEDGE_POST_ACTION=1 leaves the upstream trigger alone",
              "保留" in serve_munk_api.suppress_knowledge_post_action()
              and hooks.should_trigger_knowledge_post_action is knowledge_original)
        check("P12 switch: MUNK_OPTIMIZE_POST_ACTION=1 leaves the upstream optimize child alone",
              "保留" in serve_munk_api.suppress_optimize_post_action()
              and hooks._run_optimize_child_if_needed is optimize_original)

        for name in switches:
            os.environ.pop(name, None)
        serve_munk_api.suppress_knowledge_post_action()
        serve_munk_api.suppress_optimize_post_action()
        check("P11 default off: the hooks module global is the one we replaced",
              hooks.should_trigger_knowledge_post_action is not knowledge_original,
              f"now={hooks.should_trigger_knowledge_post_action.__qualname__}")
        check("P12 default off: run_case_completion_hooks' own call site is neutralised",
              hooks._run_optimize_child_if_needed is not optimize_original,
              f"now={hooks._run_optimize_child_if_needed.__qualname__}")

        os.environ["MUNK_HOME"] = "/tmp/munk-p12-sentinel"
        check("P12 home: an explicit MUNK_HOME is never overwritten",
              "外部" in serve_munk_api.align_child_operation_home())
        del os.environ["MUNK_HOME"]
        serve_munk_api.align_child_operation_home()
        from munk.storage_mode import default_profile_home
        from munk.user_data import munkai_home

        check("P12 home: the child's root becomes the same tree the API already uses",
              munkai_home() == default_profile_home().resolve(), str(munkai_home()))
    finally:
        hooks._run_optimize_child_if_needed = optimize_original
        hooks.should_trigger_knowledge_post_action = knowledge_original
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        if home_original is None:
            os.environ.pop("MUNK_HOME", None)
        else:
            os.environ["MUNK_HOME"] = home_original


def check_recording_bridge_launcher() -> None:
    """P14 换的是 dev 分支里"谁来 exec"，这里用 stub 验命令形状，不去真起 sidecar。

    真起桥那一次（`/healthz` 通 + `POST /sessions/:id/start` 拿到 H264 的 hello）记在 LOCAL_PATCHES.md
    的 P14，这里不重复碰 node 进程和设备：node 装在哪、sidecar 建没建，都不该影响"封点挂对没挂对"。
    """
    import os
    import types
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import serve_munk_api
    from munk.services.recording import bridge_manager as bridge_hooks
    from munk.services.recording.bridge_manager import RecordingBridgeManager

    upstream_build = RecordingBridgeManager._build_command
    upstream_which = bridge_hooks.shutil_which
    upstream_layout = bridge_hooks.resolve_runtime_layout
    switch_saved = os.environ.get("MUNK_RECORDING_BRIDGE")
    node_saved = os.environ.get("MUNK_NODE_BIN")
    try:
        os.environ.pop("MUNK_NODE_BIN", None)
        bridge_hooks.resolve_runtime_layout = lambda: types.SimpleNamespace(layout_mode="dev")

        def stub(*, resolves: dict[str, str]):
            bridge_hooks.shutil_which = lambda name: resolves.get(name)
            return types.SimpleNamespace(
                fastify_cli_path=REPO / "sidecars/recording-bridge-local/package.json",
                _host="127.0.0.1",
            )

        os.environ["MUNK_RECORDING_BRIDGE"] = "upstream"
        check("P14 switch: MUNK_RECORDING_BRIDGE=upstream keeps the upstream exec path",
              "上游的 pnpm 起法" in serve_munk_api.use_npm_recording_bridge()
              and RecordingBridgeManager._build_command is upstream_build)
        os.environ.pop("MUNK_RECORDING_BRIDGE", None)

        serve_munk_api.use_npm_recording_bridge()
        manager = stub(resolves={"node": "/stub/bin/node"})
        cmd = RecordingBridgeManager._build_command(manager, port=17899)
        check("P14 default on: the dev-bridge command runs node on the manager's own fastify-cli",
              "pnpm" not in cmd and cmd[0] == "/stub/bin/node"
              and cmd[1] == str(manager.fastify_cli_path),
              " ".join(cmd))
        check("P14 keeps upstream's fastify argument shape",
              cmd[2:5] == ["start", "-l", "warn"] and "17899" in cmd
              and cmd[-1] == "dist/app.js",
              " ".join(cmd))

        os.environ["MUNK_NODE_BIN"] = "/stub/from/env/node"
        cmd = RecordingBridgeManager._build_command(stub(resolves={"/stub/from/env/node": "/stub/from/env/node"}),
                                                    port=17899)
        check("P14 honours MUNK_NODE_BIN so a manually installed Node off PATH still works",
              cmd[0] == "/stub/from/env/node", " ".join(cmd))
        os.environ.pop("MUNK_NODE_BIN", None)

        try:
            RecordingBridgeManager._build_command(stub(resolves={}), port=17899)
            fell_back = False
        except bridge_hooks.RecordingBridgeError:
            fell_back = True
        check("P14 leaves the missing-executable failure to upstream instead of half-building a command",
              RecordingBridgeManager._build_command is not upstream_build and fell_back)
    finally:
        RecordingBridgeManager._build_command = upstream_build
        bridge_hooks.shutil_which = upstream_which
        bridge_hooks.resolve_runtime_layout = upstream_layout
        if switch_saved is None:
            os.environ.pop("MUNK_RECORDING_BRIDGE", None)
        else:
            os.environ["MUNK_RECORDING_BRIDGE"] = switch_saved
        if node_saved is None:
            os.environ.pop("MUNK_NODE_BIN", None)
        else:
            os.environ["MUNK_NODE_BIN"] = node_saved


def check_plan_run_progress() -> None:
    """U6：run_plan 的进度 payload 必须带 phase，否则整表入口 95 ms 就挂。

    行为级而不是 grep 级：真的调一次上游的 normalizer，并用 AST 找出源码里所有
    `_update_operation_progress(...)` 的 kwargs，逐条喂进去。
    """
    import ast

    from munk.services.errors import OperationPayloadValidationError
    from munk.services.operations.payload_normalization import normalize_operation_progress_payload

    service_path = REPO / "src/munk/services/plan_execution_service.py"
    tree = ast.parse(service_path.read_text(encoding="utf-8"))
    kwargs_sets: list[dict[str, None]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Attribute) and func.attr == "_update_operation_progress":
            kwargs_sets.append({keyword.arg: None for keyword in node.keywords if keyword.arg})
    check("plan_execution_service reports progress from every expected place",
          len(kwargs_sets) == 3, f"found {len(kwargs_sets)} call sites")

    without_phase = {"total_cases": 5, "completed_cases": 0, "current_case_id": "004", "last_case_id": "003"}
    try:
        normalize_operation_progress_payload("run_plan", without_phase)
        reproduced = False
    except OperationPayloadValidationError:
        reproduced = True
    check("the upstream failure (phase missing) still reproduces against the model",
          reproduced, "RunPlanProgressPayload.phase is still required upstream")

    for index, kwargs in enumerate(kwargs_sets, start=1):
        sample = {"phase": "running", "total_cases": 5, "completed_cases": 2,
                  "current_case_id": "004", "last_case_id": "003"}
        payload = {name: sample[name] for name in kwargs}
        try:
            stored = normalize_operation_progress_payload("run_plan", payload)
        except OperationPayloadValidationError as exc:
            check(f"call site {index} progress payload validates", False, str(exc)[:160])
            continue
        check(f"call site {index} passes phase, the only field the model requires",
              stored.get("phase") == "running" and "phase" in kwargs, f"kwargs={sorted(kwargs)}")
        check(f"call site {index} keeps the case counts the web-ui reads",
              all(key in stored for key in kwargs if key != "phase"), sorted(stored))


def main() -> int:
    bootstrap_repo_paths()
    check_case_budget()
    check_judge_tool_budget()
    check_plan_run_progress()
    check_device_discovery_isolation()
    check_post_run_child_switches()
    check_recording_bridge_launcher()
    print(f"\n{len(FAILURES)} failure(s)")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    raise SystemExit(main())
