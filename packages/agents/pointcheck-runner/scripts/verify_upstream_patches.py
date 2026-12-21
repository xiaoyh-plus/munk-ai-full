"""Check the upstream patches without spending a single model token.

The run-parameterisation patches are verified by calling the patched function directly with a
synthetic request instead of running a case; the device-discovery patch is verified with stub
factories, so no device and no sidecar is touched. The P18-P21 seams are verified against the
config schema, the installed entry points, and the real source files — after the serve launcher
went away there is nothing of ours left to import. P16 (the trimmed menu) is verified at source
level only: the built `dist` is gitignored, so a check on the bundle would describe this machine
rather than the repo.

Lines marked `INFO` describe this machine (the profile config, the built sidecar). They are printed
for context and never fail the run, so a fresh clone without a config file still passes.

    python packages/agents/pointcheck-runner/scripts/verify_upstream_patches.py
"""

from __future__ import annotations

import ast
import inspect
import os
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


def info(name: str, value: object) -> None:
    print(f"INFO  {name}: {value}")


def source(relative_path: str) -> str:
    return (REPO / relative_path).read_text(encoding="utf-8")


def ast_call_sites(relative_path: str, callee: str) -> list[ast.Call]:
    """源码里所有 `callee(...)` 的调用点，只解析不执行——用来钉住"上游的调用侧确实把参数传了"。"""
    tree = ast.parse(source(relative_path))
    found: list[ast.Call] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else None
        if name == callee:
            found.append(node)
    return found


def call_kwargs(node: ast.Call) -> set[str]:
    return {keyword.arg for keyword in node.keywords if keyword.arg}


def call_kwarg(node: ast.Call, name: str) -> ast.expr | None:
    for keyword in node.keywords:
        if keyword.arg == name:
            return keyword.value
    return None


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


def check_runner_runtime_selection() -> None:
    """P18：runner 由"包登记的 entry point + 配置里选的名字"决定，不再靠 launcher 换模块全局。

    起法回到上游：`munk.runner.runtimes` 里两个 runtime 并存时上游自己抛冲突错误，所以
    `runner_runtime.runtime_name` 是必须的；我们不替它做默认值。
    """
    from munk.config import MunkConfig, resolve_runner_runtime_name
    from munk.running.errors import RunnerRuntimeConflictError, RunnerRuntimeUnavailableError
    from munk.running.runtime import (
        ENTRY_POINT_GROUP,
        create_runner_runtime,
        list_runner_runtime_factories,
        resolve_runner_runtime_factory,
    )

    factories = list_runner_runtime_factories()
    check("P18 entry point: our runner is discovered from installed package metadata",
          "pointcheck" in factories, f"group={ENTRY_POINT_GROUP} found={sorted(factories)}")
    check("P18 entry point: the official runner stays registered so a run can be A/B-ed",
          "local" in factories, f"found={sorted(factories)}")

    try:
        resolve_runner_runtime_factory()
        conflicted = False
    except RunnerRuntimeConflictError:
        conflicted = True
    check("P18 with no name configured the upstream conflict error is what the user sees",
          conflicted, "not raising means our config seam is the only thing keeping the choice honest")

    check("P18 a name the config invented is reported by upstream, not silently defaulted",
          _raises(lambda: resolve_runner_runtime_factory("no-such-runtime"), RunnerRuntimeUnavailableError))
    # 每次 list 都会 entry_point.load()() 重新造一个 factory，所以只能按 id 认，不能按对象身份认。
    check("P18 resolve_runner_runtime_factory(name) returns that runtime's factory",
          resolve_runner_runtime_factory("pointcheck").runtime_id == factories["pointcheck"].runtime_id == "pointcheck")

    check("P18 config: runner_runtime.runtime_name is read",
          resolve_runner_runtime_name(MunkConfig.model_validate({"runner_runtime": {"runtime_name": "pointcheck"}})) == "pointcheck")
    check("P18 config: a blank runtime_name means 'no preference', not 'local'",
          resolve_runner_runtime_name(MunkConfig.model_validate({"runner_runtime": {"runtime_name": "   "}})) is None)
    check("P18 config: no runner_runtime section keeps the upstream resolution rule",
          resolve_runner_runtime_name(MunkConfig()) is None)

    sites = ast_call_sites("src/munk/services/running/service.py", "create_runner_runtime")
    check("P18 seam: the running service forwards a runtime name on every call",
          bool(sites) and all("runtime_name" in call_kwargs(node) for node in sites),
          f"{len(sites)} call site(s)")
    forwarded = [
        getattr(call_kwarg(node, "runtime_name").func, "id", "")
        for node in sites
        if isinstance(call_kwarg(node, "runtime_name"), ast.Call)
    ]
    check("P18 seam: the name it forwards comes from the config resolver",
          "resolve_runner_runtime_name" in forwarded, f"call values={forwarded}")
    params = inspect.signature(create_runner_runtime).parameters
    check("P18 upstream API: create_runner_runtime still takes an optional runtime_name",
          "runtime_name" in params and params["runtime_name"].default is None, str(params))

    context = _profile_config_context()
    if context is None:
        info("P18 this machine's config", "no readable config file — the runtime name must come from config")
    else:
        info("P18 this machine's config selects runner runtime",
             resolve_runner_runtime_name(context.config) or "<unset>")


def _profile_config_context():
    """读当前环境的配置文件（profile + workspace 合并后）；没有配置文件就返回 None。"""
    from munk.config import load_config_context

    try:
        return load_config_context(None, workspace_root=REPO)
    except Exception:  # noqa: BLE001 - 环境差异不该让离线回归变红
        return None


def _raises(fn, error: type[BaseException]) -> bool:
    try:
        fn()
    except error:
        return True
    except Exception:  # noqa: BLE001 - 报错了但不是这个类型，同样算不通过
        return False
    return False


def check_post_run_child_switches() -> None:
    """P11/P12：两个 post-run 子操作现在是上游的 `config.post_run` 开关。

    顶掉的是网关下游那两个 `_run_*_if_needed`，所以这里只回答"关了对应函数还会不会被调"，
    不起子进程、不发请求。行为级验证走真实 result.json，记在 LOCAL_PATCHES.md。
    """
    import types

    import munk.services.running.post_run_child_operations as hooks
    from munk.config import MunkConfig, resolve_post_run_child_config

    optimize_original = hooks._run_optimize_child_if_needed
    knowledge_original = hooks._run_knowledge_post_action_if_needed
    calls: list[str] = []

    def recorder(name: str):
        def _record(**_kwargs):
            calls.append(name)

        return _record

    try:
        hooks._run_optimize_child_if_needed = recorder("optimize")
        hooks._run_knowledge_post_action_if_needed = recorder("knowledge")
        scenarios = (
            ("no config file at all keeps both upstream children", None, ["optimize", "knowledge"]),
            ("both switches off追不了任何子操作", {"post_run": {"knowledge_post_action": False, "optimize_case": False}}, []),
            ("closing only optimize leaves the knowledge child's own trigger in charge",
             {"post_run": {"optimize_case": False}}, ["knowledge"]),
            ("a post_run section that changes nothing changes nothing", {"post_run": {}}, ["optimize", "knowledge"]),
        )
        for label, payload, expected in scenarios:
            config = None if payload is None else MunkConfig.model_validate(payload)
            calls.clear()
            hooks.run_case_completion_hooks(
                parent_tracker=object(),
                request=types.SimpleNamespace(app_id="settings", plan_id="smoke"),
                result=types.SimpleNamespace(case_id="001"),
                resolved_config=None if config is None else types.SimpleNamespace(config=config),
            )
            check(f"P11/P12 gate: {label}", calls == expected, f"calls={calls} want={expected}")

        check("P11/P12 defaults: an absent post_run section means the upstream behaviour",
              (resolve_post_run_child_config(None).optimize_case,
               resolve_post_run_child_config(None).knowledge_post_action) == (True, True))
        check("P11/P12 defaults: a MunkConfig without the section is the same",
              (resolve_post_run_child_config(MunkConfig()).optimize_case,
               resolve_post_run_child_config(MunkConfig()).knowledge_post_action) == (True, True))

        sites = ast_call_sites("src/munk/services/running/operation_service.py", "run_case_completion_hooks")
        check("P11/P12 seam: every call site hands the resolved config to the gate",
              bool(sites) and all("resolved_config" in call_kwargs(node) for node in sites),
              f"{len(sites)} call site(s)")

        context = _profile_config_context()
        if context is not None:
            switches = resolve_post_run_child_config(context.config)
            info("P11/P12 this machine's config",
                 f"optimize_case={switches.optimize_case} knowledge_post_action={switches.knowledge_post_action}")
    finally:
        hooks._run_optimize_child_if_needed = optimize_original
        hooks._run_knowledge_post_action_if_needed = knowledge_original


def check_child_operation_home() -> None:
    """U9：根目录对齐不再是我们的补丁，而是官方 `munk serve` 入口本来就做的事。

    这条验的是"入口把 MUNK_HOME 写进了环境"——子进程只继承环境（`services/operations/launcher.py`
    不透传 home），所以环境里有它，父子才看同一棵数据树。
    """
    from munk.storage_mode import (
        ENV_HOME_SOURCE,
        ENV_MUNK_HOME,
        ENV_STORAGE_MODE,
        HomeSource,
        StorageMode,
        apply_default_home,
        default_profile_home,
    )
    from munk.user_data import munkai_home

    names = (ENV_MUNK_HOME, ENV_STORAGE_MODE, ENV_HOME_SOURCE)
    saved = {name: os.environ.get(name) for name in names}
    try:
        for name in names:
            os.environ.pop(name, None)
        resolution = apply_default_home(StorageMode.PROFILE)
        check("U9 home: the serve entry point puts MUNK_HOME where a child process can inherit it",
              os.environ.get(ENV_MUNK_HOME) == str(default_profile_home().resolve())
              and resolution.home == default_profile_home().resolve(),
              os.environ.get(ENV_MUNK_HOME, "<unset>"))
        check("U9 home: the API's own path root is the same tree the child will use",
              munkai_home() == Path(os.environ[ENV_MUNK_HOME]).resolve(), str(munkai_home()))

        sentinel = "/tmp/munk-home-sentinel"
        os.environ[ENV_MUNK_HOME] = sentinel
        override = apply_default_home(StorageMode.PROFILE)
        check("U9 home: an externally set MUNK_HOME is still honoured, not overwritten",
              override.source is HomeSource.ENV_OVERRIDE and override.home == Path(sentinel).resolve(),
              f"{override.source} -> {override.home}")

        serve_src = source("src/munk/adapters/cli/serve_command.py")
        check("U9 seam: `munk serve` fixes the profile home before the API starts",
              "apply_default_home(StorageMode.PROFILE)" in serve_src
              and serve_src.index("apply_default_home(StorageMode.PROFILE)") < serve_src.index("serve_local_api("),
              "the call moved after serve_local_api( or disappeared")
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def check_recording_bridge_command() -> None:
    """P14/P20 换的是 dev 分支里"没有 pnpm 时谁来 exec"，这里用 stub 验命令形状，不去真起 sidecar。

    真起桥那一次（`/healthz` 通 + `POST /sessions/:id/start` 拿到 H264 的 hello）记在 LOCAL_PATCHES.md
    的 P14，这里不重复碰 node 进程和设备：node 装在哪、sidecar 建没建，都不该影响"封点挂对没挂对"。
    node/pnpm 一律按上游的 `shutil_which` 从进程 PATH 找，我们不替它加任何查找口径——装在外面的人
    自己把目录挂上起 serve 那个进程的 PATH，前端那条 503 会说清这一点。
    """
    import types

    from munk.services.recording import bridge_manager as bridge_hooks
    from munk.services.recording.bridge_manager import RecordingBridgeManager

    upstream_which = bridge_hooks.shutil_which
    upstream_layout = bridge_hooks.resolve_runtime_layout
    project_dir = REPO / "sidecars/recording-bridge-local"
    try:
        bridge_hooks.resolve_runtime_layout = lambda: types.SimpleNamespace(layout_mode="dev")

        def stub(*, cli_exists: bool = True, **resolves: str):
            """只交出 `_build_command` 会读的那几个属性；node_modules 在不在用真文件还是假路径说了算。"""
            bridge_hooks.shutil_which = lambda name: resolves.get(name)
            return types.SimpleNamespace(
                bridge_project_dir=project_dir,
                bridge_runtime_dir=project_dir,
                fastify_cli_path=project_dir / ("node_modules/fastify-cli/cli.js" if cli_exists else "no-such-cli.js"),
                _host="127.0.0.1",
            )

        # 1) 上游的 pnpm 起法原样保留——我们只是补了"没有 pnpm 怎么办"，没换掉它。
        pnpm_cmd = RecordingBridgeManager._build_command(
            stub(pnpm="/stub/bin/pnpm", node="/stub/bin/node"), port=17899)
        check("P14 keeps pnpm as the first choice when it is installed",
              pnpm_cmd[:5] == ["/stub/bin/pnpm", "--dir", str(project_dir), "exec", "fastify"],
              " ".join(pnpm_cmd))
        check("P14 keeps upstream's fastify argument shape",
              pnpm_cmd[5:] == ["start", "-l", "warn", "-a", "127.0.0.1", "-p", "17899", "dist/app.js"],
              " ".join(pnpm_cmd))

        # 2) 没有 pnpm（这台机器就这样，npm 装的依赖）→ 直接跑 node_modules 里的 fastify-cli。
        npm_cmd = RecordingBridgeManager._build_command(stub(node="/stub/bin/node"), port=17899)
        check("P20 without pnpm the dev bridge runs node on its own fastify-cli",
              npm_cmd[0] == "/stub/bin/node"
              and npm_cmd[1] == str(project_dir / "node_modules/fastify-cli/cli.js"),
              " ".join(npm_cmd))
        check("P20 the npm fallback changes who execs and nothing else",
              npm_cmd[2:] == pnpm_cmd[5:], f"{npm_cmd[2:]} vs {pnpm_cmd[5:]}")

        # 3) 该失败就失败，不半条命令糊上去；话术要指到能动手的地方（进程 PATH），不发明新配置键。
        check("P14 no node and no pnpm still fails upstream's way",
              _raises(lambda: RecordingBridgeManager._build_command(stub(), port=17899),
                      bridge_hooks.RecordingBridgeError))
        check("P20 an unbuilt sidecar fails too instead of spawning a command that cannot load",
              _raises(lambda: RecordingBridgeManager._build_command(
                  stub(cli_exists=False, node="/stub/bin/node"), port=17899),
                  bridge_hooks.RecordingBridgeError))
        failure_text = ""
        try:
            RecordingBridgeManager._build_command(stub(), port=17899)
        except bridge_hooks.RecordingBridgeError as exc:
            failure_text = str(exc)
        check("P14 the failure text says the executable is found on the process PATH",
              "PATH" in failure_text, failure_text)

        # 4) distribution（打包发布）那条路一个字没动。
        bridge_hooks.resolve_runtime_layout = lambda: types.SimpleNamespace(layout_mode="distribution")
        dist_manager = types.SimpleNamespace(
            bundled_node_path=project_dir / "no-such-node",
            standalone_bootstrap_path=project_dir / "no-such-bootstrap.js",
        )
        check("P20 the distribution branch is left entirely to upstream",
              _raises(lambda: RecordingBridgeManager._build_command(dist_manager, port=17899),
                      bridge_hooks.RecordingBridgeError)
              and "bundled node and standalone bootstrap" in source("src/munk/services/recording/bridge_manager.py"))
    finally:
        bridge_hooks.shutil_which = upstream_which
        bridge_hooks.resolve_runtime_layout = upstream_layout
    built = (project_dir / "node_modules/fastify-cli/cli.js").exists()
    info("P20 this machine's sidecar deps", "npm 装好了" if built else "未构建（录屏第一次点击时才会报缺产物）")
    info("P14 where this process would find node",
         f"PATH={upstream_which('node') or '未找到'} pnpm={upstream_which('pnpm') or '未找到'}")


def check_recording_bridge_autostart() -> None:
    """P20：serve 开机拉不拉 sidecar 现在是配置 + CLI 参数，不再由我们的 launcher 写死 False。

    关掉的只是"起服务时顺手拉起"，录屏本身是懒启动的（`ensure_running()`），所以这不影响能不能录。
    """
    from munk.adapters.local_api.app import create_local_api_app
    from munk.adapters.local_api.server import serve_local_api
    from munk.config import MunkConfig, resolve_recording_bridge_autostart

    check("P20 serve_local_api exposes an autostart switch",
          "start_recording_bridge" in inspect.signature(serve_local_api).parameters)
    check("P20 create_local_api_app still takes it (so any caller can pass it, not just us)",
          "start_recording_bridge" in inspect.signature(create_local_api_app).parameters)
    check("P20 default autostart stays upstream's behaviour",
          resolve_recording_bridge_autostart(None) is True
          and resolve_recording_bridge_autostart(MunkConfig()) is True)
    check("P20 recording_bridge.autostart=false is read",
          resolve_recording_bridge_autostart(
              MunkConfig.model_validate({"recording_bridge": {"autostart": False}})) is False)
    check("P20 serve_local_api forwards the flag to the app factory",
          "start_recording_bridge=start_recording_bridge" in source("src/munk/adapters/local_api/server.py"))

    serve_src = source("src/munk/adapters/cli/serve_command.py")
    check("P20 seam: `munk serve` decides the flag from config instead of hardcoding it",
          "start_recording_bridge=_recording_bridge_autostart" in serve_src,
          "the call site no longer routes through the config-aware helper")
    check("P20 CLI: --disable-recording-bridge is registered on `munk serve`",
          "--disable-recording-bridge" in source("src/munk/cli.py"))

    tree = ast.parse(serve_src)
    helper = next((node for node in ast.walk(tree)
                   if isinstance(node, ast.FunctionDef) and node.name == "_recording_bridge_autostart"), None)
    helper_src = ast.unparse(helper) if helper is not None else ""
    check("P20 the flag can only ever turn autostart off; silence means upstream's own behaviour",
          "return False" in helper_src and "resolve_recording_bridge_autostart" in helper_src
          and "return True" not in helper_src, helper_src.replace("\n", " | "))

    context = _profile_config_context()
    if context is not None:
        info("P20 this machine's config autostarts the bridge",
             resolve_recording_bridge_autostart(context.config))


def check_plugin_router_mounting() -> None:
    """P21：额外路由靠 entry point 挂，而且必须赶在 UI catch-all 之前。

    catch-all 是 `/{path:path}`，挂错顺序的话 `/v1/...` 会被前端兜底吞成 200 HTML，那条路就悄悄哑了。
    """
    import importlib.metadata as metadata

    from fastapi import FastAPI
    from munk.adapters.local_api.app import (
        LOCAL_API_ROUTER_ENTRY_POINT_GROUP,
        create_local_api_app,
        include_plugin_routers,
    )

    declared = [ep.name for ep in metadata.entry_points(group=LOCAL_API_ROUTER_ENTRY_POINT_GROUP)]
    check("P21 entry point: the table route is declared by the installed package",
          "pointcheck_table" in declared, f"group={LOCAL_API_ROUTER_ENTRY_POINT_GROUP} found={declared}")

    app = FastAPI()
    mounted = include_plugin_routers(app)
    paths = {getattr(route, "path", "") for route in app.routes}
    check("P21 mount: the declared router comes back as mounted",
          "pointcheck_table" in mounted, f"mounted={mounted}")
    check("P21 mount: both table routes are on the app",
          {"/v1/pointcheck/plans:import-table", "/v1/pointcheck/plans:from-words"} <= paths,
          sorted(path for path in paths if "pointcheck" in path))
    check("P21 entry point: the readiness route is declared by the installed package and mounted too",
          "pointcheck_readiness" in declared and "pointcheck_readiness" in mounted
          and "/v1/pointcheck/readiness" in paths,
          f"declared={declared} mounted={mounted}")

    real_entry_points = metadata.entry_points

    class _BrokenEntryPoint:
        name = "broken_plugin"

        def load(self):
            def _boom():
                raise RuntimeError("plugin module missing")

            return _boom

    try:
        metadata.entry_points = lambda **kwargs: (
            [_BrokenEntryPoint()] if kwargs.get("group") == LOCAL_API_ROUTER_ENTRY_POINT_GROUP
            else real_entry_points(**kwargs)
        )
        sick_app = FastAPI()
        baseline = len(sick_app.routes)  # FastAPI 自己那几条 docs/openapi 路由
        check("P21 fault isolation: a plugin that raises costs it its own route, not the Local API",
              include_plugin_routers(sick_app) == [] and len(sick_app.routes) == baseline,
              f"routes {baseline} -> {len(sick_app.routes)}")
    finally:
        metadata.entry_points = real_entry_points

    app_src = source("src/munk/adapters/local_api/app.py")
    check("P21 ordering: plugin routers are included before the UI catch-all is built",
          "include_plugin_routers(app)" in app_src
          and app_src.index("include_plugin_routers(app)") < app_src.index("build_ui_router("))
    check("P21 ordering: the catch-all really is the last router upstream mounts",
          "app.include_router(\n        build_ui_router(" in app_src
          and "UI catch-all" in app_src)
    check("P21 the catch-all is a path wildcard, which is why the order matters",
          '@router.get("/{path:path}"' in source("src/munk/adapters/local_api/ui_routes.py"))

    served = create_local_api_app(enable_mcp=False, start_recording_bridge=False)
    served_paths = [getattr(route, "path", "") for route in served.routes]
    check("P21 on the real app both table routes are reachable and the catch-all stays last",
          {"/v1/pointcheck/plans:import-table", "/v1/pointcheck/plans:from-words"} <= set(served_paths)
          and served_paths[-1] == "/{path:path}",
          f"{len(served_paths)} routes, last={served_paths[-1] if served_paths else '<none>'}")


def check_plan_run_progress() -> None:
    """U6：run_plan 的进度 payload 必须带 phase，否则整表入口 95 ms 就挂。

    行为级而不是 grep 级：真的调一次上游的 normalizer，并用 AST 找出源码里所有
    `_update_operation_progress(...)` 的 kwargs，逐条喂进去。
    """
    from munk.services.errors import OperationPayloadValidationError
    from munk.services.operations.payload_normalization import normalize_operation_progress_payload

    kwargs_sets = [
        call_kwargs(node)
        for node in ast_call_sites("src/munk/services/plan_execution_service.py", "_update_operation_progress")
    ]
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


def check_config_readiness_selfcheck() -> None:
    """配置生效自检的判据只能长在服务端，两个 check_env 负责念。

    换机器最容易漏的就是那四个 profile key（P18 选执行器、P19 两条子操作、P20 自启、judge 预算），
    而"文件里写了"不等于"这个进程读到了"：`recording_bridge.autostart` 只在起服务时读一次。
    所以判据走上游运行期用的同一批 resolver，脚本里再写一份 YAML 解析就是第二份真相。
    """
    from munk.config import MunkConfig
    from pointcheck.readiness_api import TEXT_HEADER, ReadinessData, readiness_items, render_text

    src = source("packages/agents/pointcheck-runner/src/pointcheck/readiness_api.py")
    check("self-check: 判据复用了运行期那几个 resolver，没有自己解析配置文件",
          all(name in src for name in ("resolve_runner_runtime_name", "resolve_post_run_child_config",
                                       "resolve_recording_bridge_autostart", "_resolve_judge_tool_budget"))
          and "import yaml" not in src)

    probes = {"sidecar_listening": False, "runtimes": ["local", "pointcheck"]}
    green = readiness_items(MunkConfig(
        runner_runtime={"runtime_name": "pointcheck"},
        post_run={"knowledge_post_action": False, "optimize_case": False},
        recording_bridge={"autostart": False},
        agents={"judge": {"tool_budget": 0}},
    ), **probes)
    check("self-check: 点检这套配置全绿",
          all(item.ok for item in green), [(i.key, i.value) for i in green if not i.ok])

    red = readiness_items(MunkConfig(), **probes)   # 一个字都不写 = 上游默认
    check("self-check: 上游默认那几项各自报红，而不是被平均成一个结论",
          [item.key for item in red if not item.ok] == [
              "runner_runtime.runtime_name", "post_run.knowledge_post_action",
              "post_run.optimize_case", "agents.judge.tool_budget", "recording_bridge.autostart"],
          [(i.key, i.value) for i in red])

    # 只读不到配置这一种情况：与其列七条全红，不如说清"没解析到文件"
    check("self-check: 读不到配置文件时只报一条原因",
          [i.key for i in readiness_items(None, **probes)] == ["config.yaml"])

    green_text = render_text(ReadinessData(items=green, all_ok=True))
    red_text = render_text(ReadinessData(items=red, all_ok=False))
    check("self-check: 文本渲染出的标记就是脚本要 grep 的那两个",
          green_text.count("[PASS] ") == len(green) and "[FAIL]" not in green_text
          and red_text.count("[FAIL] ") == sum(1 for item in red if not item.ok))

    # 脚本只 grep 抬头的头一段（改动这里会连带让它们报红，这正是想要的耦合）
    marker = TEXT_HEADER.split("（")[0]
    for script in ("packages/agents/pointcheck-runner/scripts/check_env.sh",
                   "packages/agents/pointcheck-runner/scripts/check_env.ps1"):
        body = source(script)
        check(f"self-check: {Path(script).name} 只问服务，不自己判定，且不认兜底 HTML",
              "/v1/pointcheck/readiness" in body and "yaml.safe_load" not in body and marker in body,
              f"守卫串={marker}")


UI_HIDDEN_ENTRIES = ("schedules", "recording", "apps", "cloud", "ai-plan-creation")
UI_PROFILE_SOURCE = "apps/web-ui/src/shared/lib/uiProfile.ts"
# P16 跟着改口径的上游用例：值 False = 这一行现在断言的是"入口不在"，True = 仍在
UI_SPEC_POLARITY = {
    "apps/web-ui/src/app/__tests__/AppShell.spec.ts": [
        ("Recording", False), ("Schedules", False), ("New", False), ("Import", True)],
    "apps/web-ui/src/features/home/__tests__/HomePage.spec.ts": [
        ("Start Recording", False), ("Open Schedules", False)],
}
UI_ENTRY_CALL_SITES = (
    "apps/web-ui/src/app/shell/navigation.ts",
    "apps/web-ui/src/features/home/pages/HomePage.vue",
    "apps/web-ui/src/features/devices/pages/DevicesPage.vue",
    "apps/web-ui/src/features/tests/components/TestsShellActions.vue",
)


def check_ui_entry_profile_is_hardcoded() -> None:
    """P16：菜单收敛的真相只有源码里那一个集合，构建变量必须彻底消失。

    上一版靠 `VITE_MUNK_UI_ENTRIES=pointcheck npm run build` 开关，而 `dist` 和 `node_modules` 都不进仓——
    换台机器不带这个变量重跑 build 就默默回到全量菜单，2026-12-18 在 Windows 上正是这样被读成"改动没提交"。
    所以这里钉三件事：集合硬编码在 uiProfile.ts、整个 web-ui 工程里没有那个变量、四个调用点还连着它。
    产物（`dist`）只报 INFO：没有它页面本来就 503，而"打包后搜不搜得到某个串"在 Vite 的 define 折叠下恒真，
    钉不住任何东西。
    """
    profile = source(UI_PROFILE_SOURCE)
    check("P16: 隐藏集写死在 uiProfile.ts 里",
          all(f"'{name}'" in profile for name in UI_HIDDEN_ENTRIES)
          and "export function isEntryPointShown" in profile,
          [name for name in UI_HIDDEN_ENTRIES if f"'{name}'" not in profile])
    check("P16: uiProfile.ts 不再读任何构建变量",
          "import.meta.env" not in profile and "VITE_MUNK_UI_ENTRIES" not in profile)

    web_ui = REPO / "apps" / "web-ui"
    strays: list[str] = []
    for path in web_ui.rglob("*"):
        relative = path.relative_to(web_ui)
        if not path.is_file() or {"node_modules", "dist", ".git"} & set(relative.parts):
            continue
        if path.suffix not in {".ts", ".tsx", ".vue", ".js", ".mjs", ".cjs", ".json"} and not path.name.startswith(".env"):
            continue
        if "VITE_MUNK_UI_ENTRIES" in path.read_text(encoding="utf-8", errors="ignore"):
            strays.append(str(Path("apps/web-ui") / relative))
    check("P16: web-ui 工程里没有残留的开关引用（配置、脚本、源码）", not strays, f"strays={strays}")

    for site in UI_ENTRY_CALL_SITES:
        body = source(site)
        check(f"P16: {Path(site).name} 仍然走 uiProfile 这个开关",
              "from '@/shared/lib/uiProfile'" in body and "isEntryPointShown(" in body)

    for spec, expectations in UI_SPEC_POLARITY.items():
        for name, should_show in expectations:
            call = f"toContain('{name}')"
            lines = [line.strip() for line in source(spec).splitlines() if call in line]
            check(f"P16: {Path(spec).name} 里「{name}」的用例口径是"
                  f"{'仍在' if should_show else '不在'}",
                  len(lines) == 1 and (("not." in lines[0]) is not should_show), lines)

    dist = web_ui / "dist" / "index.html"
    if not dist.exists():
        info("P16: web-ui 产物", "未构建（http://127.0.0.1:16888/ 会返回 503 的 JSON）")
        return
    stale = [str(Path("apps/web-ui") / path.relative_to(web_ui))
             for path in web_ui.rglob("*")
             if path.is_file() and path.suffix in {".ts", ".vue"} and "node_modules" not in path.parts
             and path.stat().st_mtime > dist.stat().st_mtime]
    info("P16: 产物比源码旧的文件数", len(stale))
    if stale:
        info("P16: 页面还是改动前的菜单，重建一次",
             ", ".join(sorted(stale)[:3]) + (" …" if len(stale) > 3 else ""))


VERDICT_AGGREGATE_FIELDS = ("verdict_passed_children", "verdict_failed_children",
                            "verdict_inconclusive_children", "verdict_absent_children")
VERDICT_PANEL_SOURCE = "apps/web-ui/src/features/runs/components/RunParentDetailView.vue"
VERDICT_DETAIL_SOURCE = "apps/web-ui/src/features/runs/pages/RunDetailPage.vue"
VERDICT_LIST_SOURCE = "apps/web-ui/src/features/runs/pages/RunsPage.vue"
VERDICT_API_SOURCE = "apps/web-ui/src/shared/api/operations.ts"
VERDICT_SPEC_SOURCE = "apps/web-ui/src/features/runs/__tests__/RunDetailPage.spec.ts"
VERDICT_LOCALES = ("apps/web-ui/src/shared/i18n/locales/zh-CN.ts", "apps/web-ui/src/shared/i18n/locales/en-US.ts")


def check_plan_verdict_buckets() -> None:
    """P23：plan 的「判定结论」和「执行状态」必须是两串数，不能共用一次计数。

    上游原先只在父记录上写总结论，聚合体里只有执行状态（`failed_children` 数的是 `status == "failed"`）。
    于是整表跑完 8 行、判官判了 2 行失败，页面那格照样写 0——"跑完了"被读成"通过了"。
    所以这里钉四层：模型有这四个桶、计数函数真的按 verdict 分、两条读路径（自建聚合 / 父记录快照）都补了、
    页面把两块分开渲染且中英文案都在。另外胶囊那一层也钉：同一行同时亮"已成功"和"失败"会让人以为
    系统在自相矛盾，所以有判官结论时只挂判定那颗（沿用上游 `RunSummaryPanel.summaryStatus` 的取舍）。
    全部离线，不发模型请求。
    """
    import types

    from munk.adapters.shared.payload_models_operation import BatchRunAggregateData
    from munk.services.operations.query_service import OperationQueryService

    fields = BatchRunAggregateData.model_fields
    check("P23: 聚合模型带四个判定桶，默认 0（老数据不填也不炸）",
          all(name in fields and fields[name].default == 0 for name in VERDICT_AGGREGATE_FIELDS),
          [name for name in VERDICT_AGGREGATE_FIELDS if name not in fields])

    records = [types.SimpleNamespace(verification_verdict=verdict) for verdict in
               ("passed", "passed", "failed", "inconclusive", None, "queued")]
    counts = OperationQueryService._verdict_counts(records)
    check("P23: 计数按判官结论分桶，没判定的和未知值落到 absent",
          [counts[name] for name in VERDICT_AGGREGATE_FIELDS] == [2, 1, 1, 2], counts)
    check("P23: 四个桶加起来等于子记录数（不多数也不漏数）",
          sum(counts.values()) == len(records), f"{sum(counts.values())} vs {len(records)}")

    query_src = source("src/munk/services/operations/query_service.py")
    check("P23: 自己拼聚合的那条路把桶并进去了",
          "**OperationQueryService._verdict_counts(children)" in query_src)
    check("P23: 用父记录快照的那条路按现查的子记录重算桶",
          "aggregate.model_copy(update=self._verdict_counts(children))" in query_src)

    panel = source(VERDICT_PANEL_SOURCE)
    check("P23: 页面渲染独立的判定面板，不与执行状态共用那一排",
          'data-testid="verdict-panel"' in panel and 'data-testid="verdict-conclusion"' in panel
          and "verdict-tile-" in panel)
    check("P23: 总结论取父记录的 verification_verdict，不在前端重算",
          "props.detail.verification_verdict" in panel)
    check("P23: 执行进度收成一行，和判定面板分开的两个 testid",
          'data-testid="execution-line"' in panel and 'data-testid="verdict-panel"' in panel)
    for label, src_path, guard in (("父 run 头部", VERDICT_DETAIL_SOURCE, "!detail.verification_verdict"),
                                   ("运行记录列表", VERDICT_LIST_SOURCE, "!item.verification_verdict"),
                                   ("子 case 行", VERDICT_PANEL_SOURCE, "!item.verification_verdict")):
        body = source(src_path)
        check(f"P23: {label}有判官结论时只挂判定胶囊，不再并排挂一颗执行状态",
              f'v-if="{guard}"' in body and "runs.axes.verdict" in body, Path(src_path).name)

    api_src = source(VERDICT_API_SOURCE)
    check("P23: 前端类型有这四个桶（沿用 P10：不为可选新字段重生成 openapi 快照）",
          all(name in api_src for name in VERDICT_AGGREGATE_FIELDS)
          and "GeneratedBatchRunAggregateData &" in api_src,
          [name for name in VERDICT_AGGREGATE_FIELDS if name not in api_src])
    for locale in VERDICT_LOCALES:
        body = source(locale)
        check(f"P23: {Path(locale).name} 有判定面板那三条文案",
              "verdictPanel" in body and "conclusion" in body and "unjudged" in body)
        check(f"P23: {Path(locale).name} 有轴名前和那一行执行进度的文案，旧的那排计数键已删干净",
              "axes:" in body and "execution:" in body
              and not any(key in body for key in
                          ("completedChildren", "queuedChildren", "runningChildren", "failedChildren")))
    spec = source(VERDICT_SPEC_SOURCE)
    check("P23: 单测钉住「执行状态 0 失败、判定非 0 失败」这个分歧",
          "verdict_failed_children" in spec and "verdict-tile-failed" in spec)
    check("P23: 单测钉住「有结论时不再出现执行状态胶囊」",
          "not.toContain('Succeeded')" in spec and "Verdict · Failed" in spec)

    detail = BatchRunAggregateData(**{name: 1 for name in VERDICT_AGGREGATE_FIELDS})
    info("P23: 聚合体序列化出来的判定键", sorted(k for k in detail.model_dump() if k.startswith("verdict_")))


def check_no_launcher_left() -> None:
    """launcher 删干净了才算"起服务只剩官方入口"：任何还叫你去跑它的源码或文档都在这儿露出来。

    扫源码和文档，跳过构建产物与虚拟环境。本文件不扫（锚点串就是从文件名拼出来的，扫自己是死循环），
    `LOCAL_PATCHES.md` 也不在目录里——它是变更登记，"这段能力原先挂在 launcher 里"是它该保留的历史。
    """
    launcher = "serve_" + "munk_api.py"
    launcher_path = REPO / "packages/agents/pointcheck-runner/scripts" / launcher
    skip_dirs = {".git", ".venv", "node_modules", "__pycache__", "dist", ".munk", "build", ".pytest_cache"}
    mentions: list[str] = []
    for root in (REPO / "src", REPO / "packages", REPO / "docs", REPO / "sidecars"):
        if not root.is_dir():
            continue
        for path in root.rglob("*"):
            if not path.is_file() or skip_dirs & set(path.relative_to(REPO).parts):
                continue
            if path.suffix not in {".py", ".md", ".toml", ".sh", ".ps1", ".json", ".ts", ".tsx"}:
                continue
            if launcher in path.read_text(encoding="utf-8", errors="ignore"):
                mentions.append(str(path.relative_to(REPO)))
    check("the serve launcher is retired: no source or instruction doc still points at it",
          not mentions and not launcher_path.exists(), f"mentions={mentions}")
    info("launcher file on disk", "已删除" if not launcher_path.exists() else f"仍在 {launcher_path.relative_to(REPO)}")


def main() -> int:
    bootstrap_repo_paths()
    check_case_budget()
    check_judge_tool_budget()
    check_plan_run_progress()
    check_device_discovery_isolation()
    check_runner_runtime_selection()
    check_post_run_child_switches()
    check_child_operation_home()
    check_recording_bridge_command()
    check_recording_bridge_autostart()
    check_plugin_router_mounting()
    check_config_readiness_selfcheck()
    check_ui_entry_profile_is_hardcoded()
    check_plan_verdict_buckets()
    check_no_launcher_left()
    print(f"\n{len(FAILURES)} failure(s)")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    raise SystemExit(main())
