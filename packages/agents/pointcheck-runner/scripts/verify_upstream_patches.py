"""Check the upstream patches without spending a single model token.

The run-parameterisation patches are verified by calling the patched function directly with a
synthetic request instead of running a case; the device-discovery patch is verified with stub
factories, so no device and no sidecar is touched. The P8-P10 seams are verified against the
config schema, the installed entry points, and the real source files — after the serve launcher
went away there is nothing of ours left to import. P6 (the trimmed menu) is verified at source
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


def check_runtime_params_reach_runtime() -> None:
    """一行点检走几步，要能从"运行参数"一路走到我们这颗 runtime（P1）。

    上游只把配置合进 CLI 与跑整张表两条路的 runtime_overrides，页面跑单行那条不带；
    而 `RunnerRuntimeContext` 原本压根没有运行参数，同仓的 local runtime 靠自己在包内
    重算一份才吃得到。两处缺一处，设置页那一格就是死的。
    """
    from dataclasses import fields
    from inspect import getsource

    from munk.app import AndroidAppIdentity, AppTarget
    from munk.config.load import ResolvedConfig
    from munk.config.schema import MunkConfig, RuntimeConfig
    from munk.execution.models import CaseExecutionRequest
    from munk.running import runtime_override_keys
    from munk.running.models import RunnerRuntimeContext
    from munk.services.models import RunPaths
    from munk.services.running.runtime_bridge import build_runner_runtime_context
    from munk.services.running.runtime_host import build_run_start_params
    from munk.testing.models import TestCase

    app_target = AppTarget(app_id="settings", platform="android",
                           android=AndroidAppIdentity(package_name="com.android.settings"))
    case = TestCase(case_id="001", title="verify", intent="verify", runner_goal="verify")

    def resolve(config: MunkConfig, overrides: dict[str, object]):
        return build_run_start_params(
            request=CaseExecutionRequest(app_id="settings", plan_id="smoke", app_target=app_target,
                                         case=case, runtime_overrides=dict(overrides)),
            resolved_config=ResolvedConfig(path=REPO / "config.yaml", source="profile", config=config),
        ).runtime

    configured = resolve(MunkConfig(runtime=RuntimeConfig(max_steps=5, settle_timeout=2.5)), {})
    check("P1 配置那一格真的进了运行参数（页面跑单行也吃到，不再只是代码默认）",
          (configured.max_steps, configured.settle_timeout) == (5, 2.5),
          f"got {(configured.max_steps, configured.settle_timeout)}")

    from munk.runtime_defaults import DEFAULT_MAX_STEPS

    check("P1 请求自带的 override 仍然压过配置",
          resolve(MunkConfig(runtime=RuntimeConfig(max_steps=5)), {"max_steps": 1}).max_steps == 1,
          "want 1")
    check("P1 没写配置那格时逐字同从前：类默认不动",
          resolve(MunkConfig(), {}).max_steps == DEFAULT_MAX_STEPS, f"got {DEFAULT_MAX_STEPS}")

    paths = RunPaths(run_dir=REPO / "probe", log_path=REPO / "probe.log",
                     raw_dir=REPO / "probe" / "raw", annotated_dir=REPO / "probe" / "annotated")
    handed = build_runner_runtime_context(operation_id=None, attempt_index=0, paths=paths,
                                          device=None, perception=None, runtime=configured)
    check("P1 运行参数交出接缝：RunnerRuntimeContext 带得上 max_steps",
          handed.runtime.get("max_steps") == 5 and set(handed.runtime) == set(runtime_override_keys()),
          f"keys={len(handed.runtime)} max_steps={handed.runtime.get('max_steps')}")
    check("P1 这个字段带默认值：不读它的 runtime 与既有构造点一样能建",
          "runtime" in {field.name for field in fields(RunnerRuntimeContext)}
          and RunnerRuntimeContext(operation_id=None, managed_paths=None, device=None,
                                   perception=None).runtime == {},
          "默认应当是空字典")

    body = getsource(build_run_start_params)
    seed_at = body.find("apply_runtime_overrides(params.runtime, config_overrides)")
    override_at = body.find("apply_runtime_overrides(params.runtime, request.runtime_overrides)")
    check("P1 顺序：配置打底排在请求 override 之前（反了配置就压过行里写的 budget）",
          seed_at != -1 and override_at != -1 and seed_at < override_at,
          f"seed_at={seed_at} override_at={override_at}")

    ours = source("packages/agents/pointcheck-runner/src/pointcheck/munk_runtime.py")
    check("P1 我们这颗读的是交出来的参数，不再自己编一个步数兜底",
          'runtime_params.get("max_steps")' in ours and 'getattr(context, "runtime"' in ours
          and "or 40)" not in ours, "读接缝 + 手写兜底要同时不在")

    # 上游的 local runtime 仍然自己算一份（我们不跑它，也不替它补配置的洞）
    check("P1 local 那份第二拷贝保持上游原样（我们只在宿主补一次底）",
          "build_runtime_overrides_from_config" not in source(
              "packages/agents/runner-agent-runtime-local/src/munk_runner_local/context.py"),
          "它若自己也开始读配置，这行写死的取舍要重估")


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
        supported_platforms = ("ios",)

        def list_device_descriptors(self) -> list[DeviceDescriptor]:
            raise RuntimeError("ios device bridge build output missing")

    class WorkingFactory:
        supported_platforms = ("android",)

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

    check("P3 discovery: a broken runtime does not blank the healthy ones",
          [item.device_ref for item in payload.items] == ["emulator-5554"],
          f"items={[item.device_ref for item in payload.items]}")
    check("P3 discovery: the broken runtime is reported, not swallowed",
          [failure.runtime for failure in payload.discovery_failures] == ["broken"],
          f"failures={[f.runtime for f in payload.discovery_failures]}")
    check("P3 discovery: explicit platform keeps the upstream single-factory path",
          [item.device_ref for item in explicit.items] == ["emulator-5554"] and not explicit.discovery_failures)

    from munk.adapters.shared.payload_models import DeviceListData

    check("P3 discovery: the failure list is part of the serialised response",
          "discovery_failures" in DeviceListData().model_dump(mode="json"))


def check_device_platform_filter() -> None:
    """P18：设备页那排平台栏按"装了哪几颗设备 runtime"渲染，只剩一个平台时整栏不出现。

    平台集合只有一个来源——entry point 组 `munk.device.runtimes` 注册了什么，所以这里既问后端怎么算，
    也问前端有没有又把 `android / ios / web` 抄成第二份常量。
    """
    import munk.adapters.shared.device_queries as device_queries
    from munk.adapters.shared.payload_models import DeviceListData

    class AndroidOnlyFactory:
        supported_platforms = ("android",)

        def list_device_descriptors(self) -> list[object]:
            return []

    original = device_queries.list_device_runtime_factories
    device_queries.list_device_runtime_factories = lambda: {"android": AndroidOnlyFactory()}
    try:
        payload = device_queries.list_devices_payload(None)
        explicit = device_queries.list_devices_payload("android")
    finally:
        device_queries.list_device_runtime_factories = original

    check("P18: 平台集合来自设备 runtime 的注册表，不带 platform 参数时也在",
          payload.platforms == ["android"], f"platforms={payload.platforms}")
    check("P18: 显式带 platform 的那条路径同样带出集合（前端切栏时打的就是它）",
          explicit.platforms == ["android"], f"platforms={explicit.platforms}")
    check("P18: 它是响应模型上的字段，`/v1/devices` 的 response_model 自动带出",
          "platforms" in DeviceListData().model_dump(mode="json")
          and "SuccessResponse[DeviceListData]" in source("src/munk/adapters/local_api/device_routes.py"))
    installed_src = module_source(device_queries, "installed_platforms")
    check("P18: 后端不自带一份平台常量——值只从 factory 的 supported_platforms 来",
          "list_device_runtime_factories()" in installed_src and "supported_platforms" in installed_src
          and not any(literal in installed_src for literal in ('"android"', '"ios"', '"web"')))
    page = source("apps/web-ui/src/features/devices/pages/DevicesPage.vue")
    check("P18: 前端那排 tab 由 payload 渲染，写死的 ios / web 两项没了",
          "devicesQuery.data.value?.platforms ?? []" in page
          and "{ value: 'ios', label:" not in page and "{ value: 'web', label:" not in page)
    check("P18: 平台数 ≤ 1 时整栏不渲染，selectedPlatform 留在 all 就是全列",
          "if (installed.length <= 1)" in page and 'v-if="platformOptions.length > 0"' in page)
    api = source("apps/web-ui/src/shared/api/recording.ts")
    check("P18: 前端读字段本身，缺省成空列表而不是自己补一份平台表",
          "platforms: string[]" in api and "platforms: data.platforms ?? []" in api)
    for relpath in ("apps/web-ui/openapi/local-api.json",
                    "apps/web-ui/src/shared/contracts/generated/local-api.ts"):
        check(f"P18: 契约快照刷进了 platforms——{relpath}", "platforms" in source(relpath))


def check_runner_runtime_selection() -> None:
    """P8：用哪个 runner runtime 写死在上游的调用点——这个分支只交付点检，不留配置开关。

    上游的解析函数本来就支持按名字取（`resolve_runner_runtime_factory(name)`），缺的只是调用侧不传，
    我们传的是个常量。两颗 runtime 继续并存装着，所以不传名字时上游照旧抛冲突——那正是写死要绕开的形状。
    """
    from munk.running.errors import RunnerRuntimeConflictError, RunnerRuntimeUnavailableError
    from munk.running.runtime import (
        ENTRY_POINT_GROUP,
        create_runner_runtime,
        list_runner_runtime_factories,
        resolve_runner_runtime_factory,
    )

    factories = list_runner_runtime_factories()
    check("P8 entry point: our runner is discovered from installed package metadata",
          "pointcheck" in factories, f"group={ENTRY_POINT_GROUP} found={sorted(factories)}")
    check("P8 both runtimes stay installed, which is exactly why the name is written in source",
          "local" in factories, f"found={sorted(factories)}")

    try:
        resolve_runner_runtime_factory()
        conflicted = False
    except RunnerRuntimeConflictError:
        conflicted = True
    check("P8 with no name upstream still refuses to guess (so a constant is required)",
          conflicted, "不抛了说明上游自己加了默认，那时这行写死该撤")

    check("P8 a name that is not installed is reported by upstream, not silently swapped",
          _raises(lambda: resolve_runner_runtime_factory("no-such-runtime"), RunnerRuntimeUnavailableError))
    check("P8 resolve_runner_runtime_factory(pointcheck) returns our factory",
          resolve_runner_runtime_factory("pointcheck").runtime_id == factories["pointcheck"].runtime_id == "pointcheck")

    sites = ast_call_sites("src/munk/services/running/service.py", "create_runner_runtime")
    supplied = [call_kwarg(node, "runtime_name") for node in sites]
    check("P8 seam: the running service names the runtime as a plain constant on every call",
          bool(sites) and all(isinstance(node, ast.Constant) and node.value == "pointcheck" for node in supplied),
          f"{len(sites)} call site(s), values={[getattr(node, 'value', type(node).__name__) for node in supplied]}")

    # 写死了就不该再留配置那条腿：留着的话"这台机器到底听谁的"没人说得清
    config_source = source("src/munk/config/schema.py") + source("src/munk/config/resolve.py")
    check("P8 no config seam survives for the runner name",
          "runner_runtime" not in config_source, "残留的键看起来能选执行器，实际没人读它")

    params = inspect.signature(create_runner_runtime).parameters
    check("P8 upstream API: create_runner_runtime still takes an optional runtime_name",
          "runtime_name" in params and params["runtime_name"].default is None, str(params))

    info("P8 runner selection is in source, not on this machine",
         f"installed={sorted(factories)} selected='pointcheck'")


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
    """P2：两个 post-run 子操作现在是上游的 `config.post_run` 开关。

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
            check(f"P2 gate: {label}", calls == expected, f"calls={calls} want={expected}")

        check("P2 defaults: an absent post_run section means the upstream behaviour",
              (resolve_post_run_child_config(None).optimize_case,
               resolve_post_run_child_config(None).knowledge_post_action) == (True, True))
        check("P2 defaults: a MunkConfig without the section is the same",
              (resolve_post_run_child_config(MunkConfig()).optimize_case,
               resolve_post_run_child_config(MunkConfig()).knowledge_post_action) == (True, True))

        sites = ast_call_sites("src/munk/services/running/operation_service.py", "run_case_completion_hooks")
        check("P2 seam: every call site hands the resolved config to the gate",
              bool(sites) and all("resolved_config" in call_kwargs(node) for node in sites),
              f"{len(sites)} call site(s)")

        context = _profile_config_context()
        if context is not None:
            switches = resolve_post_run_child_config(context.config)
            info("P2 this machine's config",
                 f"optimize_case={switches.optimize_case} knowledge_post_action={switches.knowledge_post_action}")
    finally:
        hooks._run_optimize_child_if_needed = optimize_original
        hooks._run_knowledge_post_action_if_needed = knowledge_original


def check_child_operation_home() -> None:
    """官方入口的 MUNK_HOME：根目录对齐不是我们的补丁，而是 `munk serve` 本来就做的事。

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
        check("serve home: the entry point puts MUNK_HOME where a child process can inherit it",
              os.environ.get(ENV_MUNK_HOME) == str(default_profile_home().resolve())
              and resolution.home == default_profile_home().resolve(),
              os.environ.get(ENV_MUNK_HOME, "<unset>"))
        check("serve home: the API's own path root is the same tree the child will use",
              munkai_home() == Path(os.environ[ENV_MUNK_HOME]).resolve(), str(munkai_home()))

        sentinel = "/tmp/munk-home-sentinel"
        os.environ[ENV_MUNK_HOME] = sentinel
        override = apply_default_home(StorageMode.PROFILE)
        check("serve home: an externally set MUNK_HOME is still honoured, not overwritten",
              override.source is HomeSource.ENV_OVERRIDE and override.home == Path(sentinel).resolve(),
              f"{override.source} -> {override.home}")

        serve_src = source("src/munk/adapters/cli/serve_command.py")
        check("serve seam: `munk serve` fixes the profile home before the API starts",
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
    """P13：开发布局起桥只认链路自己下的那颗 node/pnpm，宿主 PATH 只在这颗不在时才看。

    P13 之后 Node 侧只剩 pnpm，但 `_build_command` 还是上游那句"从起 serve 那个进程的 PATH 找
    node 和 pnpm"。本机实测宿主有 node（v22.23.5）却没有 pnpm，这条直接抛错——那正是自启开关
    当初被加上的原因。现在链路自己在 `dist/runtime-dev/sidecars/node` 放了钉住的 v24 和
    npm 装进去的 pnpm，起桥就认这颗；argv 仍是上游那句，一字未改。这里用 stub 验命令形状，
    真起桥那一次记在 LOCAL_PATCHES.md 的 P13。
    """
    import tempfile
    import types

    from munk.runtime_distribution import resolve_recording_runtime_asset_paths
    from munk.services.recording import bridge_manager as bridge_hooks
    from munk.services.recording.bridge_manager import RecordingBridgeManager

    upstream_which = bridge_hooks.shutil_which
    upstream_layout = bridge_hooks.resolve_runtime_layout
    project_dir = REPO / "sidecars/recording-bridge-local"
    try:
        bridge_hooks.resolve_runtime_layout = lambda: types.SimpleNamespace(
            layout_mode="development", sidecars_root=None)

        def stub(*, pnpm=None, node=None, provisioned_root=None) -> RecordingBridgeManager:
            """真对象，只把"探测到哪颗"换掉：`_development_pnpm_bin` 与 argv 拼接都走真代码。"""
            bridge_hooks.shutil_which = lambda name: {"pnpm": pnpm, "node": node}.get(name)
            manager = RecordingBridgeManager(project_root=REPO)
            paths = (None if provisioned_root is None else
                     resolve_recording_runtime_asset_paths(runtime_root=provisioned_root))
            manager.provisioned_node_paths = lambda: paths
            return manager

        with tempfile.TemporaryDirectory() as tmp:
            bin_dir = Path(tmp) / "sidecars" / "node" / "bin"
            bin_dir.mkdir(parents=True)
            (bin_dir / "node").write_text("")
            bundled_pnpm = bin_dir / "pnpm"
            bundled_pnpm.write_text("")

            # 1) 链路下过 node → 用它，宿主 PATH 上那颗 pnpm 不参与
            bundled_cmd = RecordingBridgeManager._build_command(
                stub(pnpm="/stub/host/bin/pnpm", node="/stub/host/bin/node",
                     provisioned_root=Path(tmp)), port=17899)
            check("P13 dev 起桥先认链路自己下的那颗 pnpm（宿主 PATH 让位）",
                  bundled_cmd[0] == str(bundled_pnpm), " ".join(bundled_cmd))
            check("P13 换了那颗，argv 仍是上游那句 pnpm --dir … exec fastify",
                  bundled_cmd[1:5] == ["--dir", str(project_dir), "exec", "fastify"],
                  " ".join(bundled_cmd))
            check("P13 fastify 的参数尾部逐字是上游那句",
                  bundled_cmd[5:] == ["start", "-l", "warn", "-a", "127.0.0.1", "-p", "17899", "dist/app.js"],
                  " ".join(bundled_cmd))

        # 2) 没跑过装环境链的开发机 → 退回上游那条，从 PATH 找
        host_cmd = RecordingBridgeManager._build_command(
            stub(pnpm="/stub/host/bin/pnpm", node="/stub/host/bin/node"), port=17899)
        check("P13 bundled 那颗不在时才看宿主 PATH（上游行为没被我们抢走）",
              host_cmd[0] == "/stub/host/bin/pnpm", " ".join(host_cmd))

        # 3) 两处都没有 → 上游那句报错，不自己拼一条能跑的命令
        check("P13 bundled 与宿主都没有就是上游那句报错",
              _raises(lambda: RecordingBridgeManager._build_command(stub(), port=17899),
                      bridge_hooks.RecordingBridgeError))

        # 4) 子进程环境：只把 bundled 的 bin 顶到 PATH 前面，其余交回上游
        start_src = inspect.getsource(RecordingBridgeManager._start_process)
        check("P13 起进程时把 bundled 的 bin 顶进子进程 PATH——shim 头行是 `#!/usr/bin/env node`",
              'env["PATH"]' in start_src and "node_bin_dir" in start_src,
              start_src.splitlines()[1:6])
        check("P13 装完 pnpm 起桥不再需要任何包管理器自己的环境变量",
              "COREPACK" not in start_src and "NPM_CONFIG" not in start_src,
              start_src.splitlines()[1:9])

        # 5) distribution（打包发布）那条路一个字没动
        bridge_hooks.resolve_runtime_layout = lambda: types.SimpleNamespace(
            layout_mode="distribution", sidecars_root=None)
        dist_manager = types.SimpleNamespace(  # 只喂那段代码真读的那两个属性
            bundled_node_path=project_dir / "no-such-node",
            standalone_bootstrap_path=project_dir / "no-such-bootstrap.js",
        )
        check("P13 distribution 分支仍全归上游（bundled node + standalone bootstrap）",
              _raises(lambda: RecordingBridgeManager._build_command(dist_manager, port=17899),
                      bridge_hooks.RecordingBridgeError)
              and "bundled node and standalone bootstrap" in source("src/munk/services/recording/bridge_manager.py"))
    finally:
        bridge_hooks.shutil_which = upstream_which
        bridge_hooks.resolve_runtime_layout = upstream_layout

    built = (project_dir / "node_modules/fastify-cli/cli.js").exists()
    info("P13 this machine's sidecar deps", "pnpm 装好了" if built else "未构建（真录时才报缺产物）")


def check_recording_bridge_autostart_is_gone() -> None:
    """P13 撤掉那个录屏自启开关，这里钉"它别再被悄悄加回来"。

    加它的唯一理由是"dev 布局起不了桥，别在 lifespan 里把 serve 打死"（那个症状的根因在设备发现，见 P3）。
    现在起桥认链路自己下的那颗，实测起得来也关得干净（LOCAL_PATCHES.md 的 P13），这个理由没了；
    留着它反而给交付形状多一个可关的口径，让 profile 里那行变成谁也看不出来的死值。
    """
    from munk.adapters.local_api.app import create_local_api_app
    from munk.adapters.local_api.server import serve_local_api
    from munk.config import MunkConfig

    check("P13 serve_local_api 不再接管自启（回到上游签名）",
          "start_recording_bridge" not in inspect.signature(serve_local_api).parameters,
          sorted(inspect.signature(serve_local_api).parameters))
    check("P13 上游 app 工厂自己那个参数还在——想关的调用方自己传，不由我们的配置接管",
          "start_recording_bridge" in inspect.signature(create_local_api_app).parameters)
    check("P13 `munk serve` 没有 --disable-recording-bridge",
          "--disable-recording-bridge" not in source("src/munk/cli.py"))
    check("P13 配置层没有 recording_bridge 这段，serve 那条路上也不提它",
          "RecordingBridgeConfig" not in source("src/munk/config/schema.py")
          and "resolve_recording_bridge_autostart" not in source("src/munk/config/resolve.py")
          and "recording_bridge" not in source("src/munk/adapters/cli/serve_command.py"))

    # 换机器最容易踩的是 profile 里那行残留：它现在既不报错也不生效，只能这样说明
    residual = MunkConfig.model_validate({"recording_bridge": {"autostart": False}})
    check("P13 profile 里残留那行 recording_bridge 是被忽略的死值（不炸 serve，也不参与任何判定）",
          not hasattr(residual, "recording_bridge"))

def check_plugin_router_mounting() -> None:
    """P10：额外路由靠 entry point 挂，而且必须赶在 UI catch-all 之前。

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
    check("P10 entry point: the table route is declared by the installed package",
          "pointcheck_table" in declared, f"group={LOCAL_API_ROUTER_ENTRY_POINT_GROUP} found={declared}")

    app = FastAPI()
    mounted = include_plugin_routers(app)
    paths = {getattr(route, "path", "") for route in app.routes}
    check("P10 mount: the declared router comes back as mounted",
          "pointcheck_table" in mounted, f"mounted={mounted}")
    check("P10 mount: both table routes are on the app",
          {"/v1/pointcheck/plans:import-table", "/v1/pointcheck/plans:from-words"} <= paths,
          sorted(path for path in paths if "pointcheck" in path))
    check("P10 entry point: the readiness route is declared by the installed package and mounted too",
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
        check("P10 fault isolation: a plugin that raises costs it its own route, not the Local API",
              include_plugin_routers(sick_app) == [] and len(sick_app.routes) == baseline,
              f"routes {baseline} -> {len(sick_app.routes)}")
    finally:
        metadata.entry_points = real_entry_points

    app_src = source("src/munk/adapters/local_api/app.py")
    check("P10 ordering: plugin routers are included before the UI catch-all is built",
          "include_plugin_routers(app)" in app_src
          and app_src.index("include_plugin_routers(app)") < app_src.index("build_ui_router("))
    check("P10 ordering: the catch-all really is the last router upstream mounts",
          "app.include_router(\n        build_ui_router(" in app_src
          and "UI catch-all" in app_src)
    check("P10 the catch-all is a path wildcard, which is why the order matters",
          '@router.get("/{path:path}"' in source("src/munk/adapters/local_api/ui_routes.py"))

    served = create_local_api_app(enable_mcp=False, start_recording_bridge=False)
    served_paths = [getattr(route, "path", "") for route in served.routes]
    check("P10 on the real app both table routes are reachable and the catch-all stays last",
          {"/v1/pointcheck/plans:import-table", "/v1/pointcheck/plans:from-words"} <= set(served_paths)
          and served_paths[-1] == "/{path:path}",
          f"{len(served_paths)} routes, last={served_paths[-1] if served_paths else '<none>'}")


def check_plan_run_progress() -> None:
    """P5 的上游成因：run_plan 的进度 payload 必须带 phase，否则整表入口 95 ms 就挂。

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
    """配置生效自检只有一条路：服务端那个 readiness 路由，判据长在进程里。

    换机器最容易漏的就是那几个 profile key（P8 选执行器、P2 两条子操作、judge 预算），
    而"文件里写了"不等于"这个进程读到了"——那个只在起服务时读一次的录屏自启项已随 P13 撤掉。
    所以判据走上游运行期用的同一批 resolver，脚本里再写一份 YAML 解析就是第二份真相。
    我们那对 `check_env` 脚本已删——一个只读客户端去 grep 这份文本，等于把服务端已经有的判据
    抄成第二份，换机器时它自己就是最容易坏的那件。
    """
    from munk.config import MunkConfig
    from pointcheck.readiness_api import TEXT_HEADER, ReadinessData, readiness_items, render_text

    src = source("packages/agents/pointcheck-runner/src/pointcheck/readiness_api.py")
    check("self-check: 判据复用了运行期那几个 resolver，没有自己解析配置文件",
          all(name in src for name in ("resolve_post_run_child_config", "_resolve_judge_tool_budget"))
          and "import yaml" not in src)

    probes = {"runtimes": ["local", "pointcheck"]}
    green = readiness_items(MunkConfig(
        post_run={"knowledge_post_action": False, "optimize_case": False},
        agents={"judge": {"tool_budget": 0}},
    ), **probes)
    check("self-check: 点检这套配置全绿",
          all(item.ok for item in green), [(i.key, i.value) for i in green if not i.ok])

    red = readiness_items(MunkConfig(), **probes)   # 一个字都不写 = 上游默认
    check("self-check: 上游默认那几项各自报红，而不是被平均成一个结论",
          [item.key for item in red if not item.ok] == [
              "post_run.knowledge_post_action", "post_run.optimize_case", "agents.judge.tool_budget"],
          [(i.key, i.value) for i in red])

    # 只读不到配置这一种情况：与其列四条全红，不如说清"没解析到文件"
    check("self-check: 读不到配置文件时只报一条原因",
          [i.key for i in readiness_items(None, **probes)] == ["config.yaml"])

    green_text = render_text(ReadinessData(items=green, all_ok=True))
    red_text = render_text(ReadinessData(items=red, all_ok=False))
    check("self-check: 文本渲染出的标记就是读它的人要数的那两个",
          green_text.count("[PASS] ") == len(green) and "[FAIL]" not in green_text
          and red_text.count("[FAIL] ") == sum(1 for item in red if not item.ok))

    # 这份抬头是给读它的人当守卫的：路由没挂上时 /v1/... 会被 UI 的 catch-all 兜成 200 HTML，
    # 只数 FAIL 行会把"没挂上"读成"全部生效"。
    check("self-check: 文本渲染以守卫抬头开头",
          green_text.startswith(TEXT_HEADER) and red_text.startswith(TEXT_HEADER), TEXT_HEADER)


UI_HIDDEN_ENTRIES = ("schedules", "recording", "cloud", "ai-plan-creation", "ios-bridge")
UI_SHOWN_ENTRIES = ("apps",)
UI_PROFILE_SOURCE = "apps/web-ui/src/shared/lib/uiProfile.ts"
# P6 跟着改口径的上游用例：值 False = 这一行现在断言的是"入口不在"，True = 仍在
UI_SPEC_POLARITY = {
    "apps/web-ui/src/app/__tests__/AppShell.spec.ts": [
        ("Recording", False), ("Schedules", False), ("New", False), ("Import", True)],
    "apps/web-ui/src/features/home/__tests__/HomePage.spec.ts": [
        ("Start Recording", False), ("Open Schedules", False)],
    "apps/web-ui/src/features/settings/__tests__/SettingsPage.spec.ts": [("iOS Bridge", False)],
}
UI_ENTRY_CALL_SITES = (
    "apps/web-ui/src/app/shell/navigation.ts",
    "apps/web-ui/src/features/home/pages/HomePage.vue",
    "apps/web-ui/src/features/devices/pages/DevicesPage.vue",
    "apps/web-ui/src/features/tests/components/TestsShellActions.vue",
    "apps/web-ui/src/features/settings/pages/SettingsPage.vue",
)


def check_ui_entry_profile_is_hardcoded() -> None:
    """P6：菜单收敛的真相只有源码里那一个集合，构建变量必须彻底消失。

    上一版靠 `VITE_MUNK_UI_ENTRIES=pointcheck npm run build` 开关，而 `dist` 和 `node_modules` 都不进仓——
    换台机器不带这个变量重跑 build 就默默回到全量菜单，2026-12-18 在 Windows 上正是这样被读成"改动没提交"。
    所以这里钉四件事：集合硬编码在 uiProfile.ts、整个 web-ui 工程里没有那个变量、五个调用点还连着它、
    `apps` 这一项不在集合里。
    产物（`dist`）只报 INFO：没有它页面本来就 503，而"打包后搜不搜得到某个串"在 Vite 的 define 折叠下恒真，
    钉不住任何东西。
    """
    profile = source(UI_PROFILE_SOURCE)
    check("P6: 隐藏集写死在 uiProfile.ts 里",
          all(f"'{name}'" in profile for name in UI_HIDDEN_ENTRIES)
          and "export function isEntryPointShown" in profile,
          [name for name in UI_HIDDEN_ENTRIES if f"'{name}'" not in profile])
    check("P6: uiProfile.ts 不再读任何构建变量",
          "import.meta.env" not in profile and "VITE_MUNK_UI_ENTRIES" not in profile)
    # App 登记是点检导入表格那条链的前置（table_import_api 要非空 app_id，ImportPlanDialog 在零 App 时禁用），
    # 所以这一项不能被顺手塞回隐藏集。
    check("P6: apps 不在隐藏集里（点检需要 App 入口）",
          all(f"'{name}'" not in profile for name in UI_SHOWN_ENTRIES),
          [name for name in UI_SHOWN_ENTRIES if f"'{name}'" in profile])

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
    check("P6: web-ui 工程里没有残留的开关引用（配置、脚本、源码）", not strays, f"strays={strays}")

    for site in UI_ENTRY_CALL_SITES:
        body = source(site)
        check(f"P6: {Path(site).name} 仍然走 uiProfile 这个开关",
              "from '@/shared/lib/uiProfile'" in body and "isEntryPointShown(" in body)

    # 设置页那一栏是页面里的一段，不是一个路由：藏起来的同时必填校验必须跟着停，否则保存按钮被一个看不见的框钉死。
    settings_page = source("apps/web-ui/src/features/settings/pages/SettingsPage.vue")
    required_fields_gate = settings_page.split(
        "function activeSectionMissingRequiredFields", 1)[-1].split("\n}", 1)[0]
    check("P6: 设置页的 iOS 桥栏与必填校验共用同一个开关",
          "const showIosBridgeSection = isEntryPointShown('ios-bridge')" in settings_page
          and 'v-if="showIosBridgeSection"' in settings_page
          and "showIosBridgeSection" in required_fields_gate
          and "form.ios_bridge.sudo_enabled" in required_fields_gate,
          f"gate lines={len(required_fields_gate.splitlines())}")

    for spec, expectations in UI_SPEC_POLARITY.items():
        for name, should_show in expectations:
            call = f"toContain('{name}')"
            lines = [line.strip() for line in source(spec).splitlines() if call in line]
            check(f"P6: {Path(spec).name} 里「{name}」的用例口径是"
                  f"{'仍在' if should_show else '不在'}",
                  len(lines) == 1 and (("not." in lines[0]) is not should_show), lines)

    dist = web_ui / "dist" / "index.html"
    if not dist.exists():
        info("P6: web-ui 产物", "未构建（http://127.0.0.1:16888/ 会返回 503 的 JSON）")
        return
    stale = [str(Path("apps/web-ui") / path.relative_to(web_ui))
             for path in web_ui.rglob("*")
             if path.is_file() and path.suffix in {".ts", ".vue"} and "node_modules" not in path.parts
             and path.stat().st_mtime > dist.stat().st_mtime]
    info("P6: 产物比源码旧的文件数", len(stale))
    if stale:
        info("P6: 页面还是改动前的菜单，重建一次",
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
    """P11：plan 的「判定结论」和「执行状态」必须是两串数，不能共用一次计数。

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
    check("P11: 聚合模型带四个判定桶，默认 0（老数据不填也不炸）",
          all(name in fields and fields[name].default == 0 for name in VERDICT_AGGREGATE_FIELDS),
          [name for name in VERDICT_AGGREGATE_FIELDS if name not in fields])

    records = [types.SimpleNamespace(verification_verdict=verdict) for verdict in
               ("passed", "passed", "failed", "inconclusive", None, "queued")]
    counts = OperationQueryService._verdict_counts(records)
    check("P11: 计数按判官结论分桶，没判定的和未知值落到 absent",
          [counts[name] for name in VERDICT_AGGREGATE_FIELDS] == [2, 1, 1, 2], counts)
    check("P11: 四个桶加起来等于子记录数（不多数也不漏数）",
          sum(counts.values()) == len(records), f"{sum(counts.values())} vs {len(records)}")

    query_src = source("src/munk/services/operations/query_service.py")
    check("P11: 自己拼聚合的那条路把桶并进去了",
          "**OperationQueryService._verdict_counts(children)" in query_src)
    check("P11: 用父记录快照的那条路按现查的子记录重算桶",
          "aggregate.model_copy(update=self._verdict_counts(children))" in query_src)

    panel = source(VERDICT_PANEL_SOURCE)
    check("P11: 页面渲染独立的判定面板，不与执行状态共用那一排",
          'data-testid="verdict-panel"' in panel and 'data-testid="verdict-conclusion"' in panel
          and "verdict-tile-" in panel)
    check("P11: 总结论取父记录的 verification_verdict，不在前端重算",
          "props.detail.verification_verdict" in panel)
    check("P11: 执行进度收成一行，和判定面板分开的两个 testid",
          'data-testid="execution-line"' in panel and 'data-testid="verdict-panel"' in panel)
    for label, src_path, guard in (("父 run 头部", VERDICT_DETAIL_SOURCE, "!detail.verification_verdict"),
                                   ("运行记录列表", VERDICT_LIST_SOURCE, "!item.verification_verdict"),
                                   ("子 case 行", VERDICT_PANEL_SOURCE, "!item.verification_verdict")):
        body = source(src_path)
        check(f"P11: {label}有判官结论时只挂判定胶囊，不再并排挂一颗执行状态",
              f'v-if="{guard}"' in body and "runs.axes.verdict" in body, Path(src_path).name)

    api_src = source(VERDICT_API_SOURCE)
    check("P11: 前端类型有这四个桶（沿用 P3：不为可选新字段重生成 openapi 快照）",
          all(name in api_src for name in VERDICT_AGGREGATE_FIELDS)
          and "GeneratedBatchRunAggregateData &" in api_src,
          [name for name in VERDICT_AGGREGATE_FIELDS if name not in api_src])
    for locale in VERDICT_LOCALES:
        body = source(locale)
        check(f"P11: {Path(locale).name} 有判定面板那三条文案",
              "verdictPanel" in body and "conclusion" in body and "unjudged" in body)
        check(f"P11: {Path(locale).name} 有轴名前和那一行执行进度的文案，旧的那排计数键已删干净",
              "axes:" in body and "execution:" in body
              and not any(key in body for key in
                          ("completedChildren", "queuedChildren", "runningChildren", "failedChildren")))
    spec = source(VERDICT_SPEC_SOURCE)
    check("P11: 单测钉住「执行状态 0 失败、判定非 0 失败」这个分歧",
          "verdict_failed_children" in spec and "verdict-tile-failed" in spec)
    check("P11: 单测钉住「有结论时不再出现执行状态胶囊」",
          "not.toContain('Succeeded')" in spec and "Verdict · Failed" in spec)

    detail = BatchRunAggregateData(**{name: 1 for name in VERDICT_AGGREGATE_FIELDS})
    info("P11: 聚合体序列化出来的判定键", sorted(k for k in detail.model_dump() if k.startswith("verdict_")))


PINNED_REQUIREMENTS_RELATIVE = "config/build/locked-requirements.txt"
# Python 侧不再有探针：入口脚本先 ensure_uv_available()，再把 uv_bin 传下去。
ENTRY_SOURCES = (
    "scripts/bootstrap_standalone_dev.py",
    "scripts/assemble_standalone_runtime.py",
    "scripts/runtime_release/assembly.py",
)
DEPENDENCY_SYNC_SOURCES = (
    "scripts/bootstrap_standalone_dev.py",
    "scripts/runtime_release/assembly.py",
)
# 我们那套平行入口（setup 与取件脚本）、pip 兜底那层（钉 + 导出脚本）、只读自检那对脚本（check_env），
# 还有"拿假屏幕把整张表跑完"那条方案（`cli.py` + `report.py` + 它的回归文件）——都删干净才算"新机器只有一条链、跑表只有真机一条路"。
# token 用不带后缀的 `check_env`：文档里提一句"以前有个 check_env"也算指着一条不存在的路。
RETIRED_ENTRY_POINTS = ("setup.sh", "setup.ps1", "fetch_runtime_assets.py", "android-platform-tools-cn.json",
                        "locked-requirements.txt", "regenerate_locked_requirements.py", "check_env",
                        "cli.py", "report.py", "test_offline.py", "pointcheck.cli", "FakeBackend")
RETIRED_ENTRY_PATHS = (
    "packages/agents/pointcheck-runner/scripts/setup.sh",
    "packages/agents/pointcheck-runner/scripts/setup.ps1",
    "packages/agents/pointcheck-runner/scripts/fetch_runtime_assets.py",
    "packages/agents/pointcheck-runner/scripts/check_env.sh",
    "packages/agents/pointcheck-runner/scripts/check_env.ps1",
    "packages/agents/pointcheck-runner/src/pointcheck/cli.py",
    "packages/agents/pointcheck-runner/src/pointcheck/report.py",
    "packages/agents/pointcheck-runner/tests/test_offline.py",
    "packages/agents/pointcheck-runner/config/android-platform-tools-cn.json",
    "packages/agents/pointcheck-runner/env/munk-uv-lock.constraints.txt",
    "packages/agents/pointcheck-runner/env/munk-align-drifted.txt",
    PINNED_REQUIREMENTS_RELATIVE,
    "scripts/regenerate_locked_requirements.py",
)


def probe_definitions() -> dict[str, list[str]]:
    """全仓 `src/` 里每个探针名的定义处。写在第二个模块里就是第二个真相。"""
    found: dict[str, list[str]] = {"probe_uv": [], "probe_pnpm": [], "ensure_npm_available": []}
    skip_dirs = {".venv", "node_modules", "__pycache__", "dist", "build", ".munk"}
    for path in (REPO / "src").rglob("*.py"):
        if skip_dirs & set(path.relative_to(REPO / "src").parts):
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for name in found:
            if f"def {name}(" in text:
                found[name].append(str(path.relative_to(REPO)))
    return found


def module_source(module: object, name: str) -> str:
    """取模块里那个函数的源码；函数被删了返回空串，让自检 FAIL 而不是把自检崩掉。"""
    target = getattr(module, name, None)
    return inspect.getsource(target) if target is not None else ""


def src_mentions(token: str) -> list[str]:
    """`src/` 里还写着这个 token 的文件。删掉一层兜底，就要它一个字都不剩。"""
    skip_dirs = {".venv", "node_modules", "__pycache__", "dist", "build", ".munk"}
    return sorted(
        str(path.relative_to(REPO))
        for path in (REPO / "src").rglob("*.py")
        if not skip_dirs & set(path.relative_to(REPO / "src").parts)
        and token in path.read_text(encoding="utf-8", errors="ignore")
    )


def function_holding(body: str, token: str) -> str:
    """token 落在哪个顶层 `def` 里——入口的先后钉在文件结构上，不钉在行号上。"""
    at = body.find(token)
    holder = ""
    for line in body[:at].splitlines() if at >= 0 else []:
        if line.startswith("def "):
            holder = line[4:].split("(")[0]
    return holder


def check_uv_is_the_only_resolver() -> None:
    """P12 + P13：装环境这条链只认上游的两个解析器——Python 侧 uv，Node 侧 pnpm。

    上一版给 uv 配了个 pip 兜底分支（`probe_uv()` + 自己维护的 `locked-requirements.txt`），给 Node
    配了个 npm 兜底分支（`probe_pnpm()` + `--legacy-peer-deps`）。两层都删了，钉的是"没被悄悄加回来"：
    ① `def probe_uv` / `def probe_pnpm` / `def ensure_npm_available` 全仓零命中，`use_pnpm` 这个开关
       和 `--legacy-peer-deps` 这条参数也不该在任何文件里留着；
    ② 上游那套命令逐字在：`uv lock --check` / `uv export --locked --no-emit-local` /
       `uv pip install --python … --no-deps -e` / `uv run --no-project --with build>=1.2.2` /
       `uv pip check --python`，Node 侧是 `pnpm install --frozen-lockfile` / `pnpm -r build`；
    ③ 链路上没有任何 `runtime python -m pip` 兜底 argv，也没有第二份钉；
    ④ pnpm 不要求操作者装：它由 bundled node 自带的 npm 装进那颗 node 的 bin 里，
       所以三个入口脚本在用 pnpm 之前都得先把 node 装上。
    """
    from munk.runtime_distribution import (
        assembly_common,
        build_env,
        build_env_android,
        build_env_assets,
        build_env_ios_bridge,
        install_strategies,
        registry,
    )

    definitions = probe_definitions()
    check("P12: 链路里没有 probe_uv——uv 不是可选项，判据只有上游的 ensure_uv_available",
          definitions["probe_uv"] == [], definitions["probe_uv"])
    check("P12: ensure_uv_available 的判据只有 PATH（shutil.which），不读开关也不写死版本",
          'shutil.which("uv")' in module_source(build_env, "ensure_uv_available")
          and "getenv" not in module_source(build_env, "ensure_uv_available")
          and "--version" not in module_source(build_env, "ensure_uv_available"))
    check("P13: Node 侧没有探针——probe_pnpm 和 ensure_npm_available 全仓都没有定义处",
          definitions["probe_pnpm"] == [] and definitions["ensure_npm_available"] == [],
          {"probe_pnpm": definitions["probe_pnpm"], "ensure_npm_available": definitions["ensure_npm_available"]})
    for token in ("use_pnpm", "--legacy-peer-deps", "ensure_npm_available", "probe_pnpm"):
        check(f"P13: npm 那条腿的 token 在 src/ 里一个都不剩：{token}", src_mentions(token) == [], src_mentions(token))
    pnpm_src = module_source(build_env_assets, "ensure_pnpm_available")
    check("P13: ensure_pnpm_available 逐字是上游那句——PATH 里找 pnpm，缺了硬抛，不给自己留第二条路",
          'shutil.which("pnpm")' in pnpm_src and "missing 'pnpm' executable" in pnpm_src
          and "getenv" not in pnpm_src and "environ" not in pnpm_src)
    activate_src = module_source(build_env_assets, "activate_bundled_pnpm")
    check("P13: pnpm 由 bundled node 自带的那颗 npm 装——npm-cli.js 取自 node 目录，不是 PATH 上的 npm",
          '"install"' in activate_src and '"--global"' in activate_src
          and 'npm_root / "npm" / "bin" / "npm-cli.js"' in activate_src
          and 'node_dir / "node.exe" if windows else node_dir / "bin" / "node"' in activate_src)
    check("P13: 装完认的就是那颗 node 自己的 bin，缺了不算成功；PATH 交回本进程",
          'pnpm_bin = node_bin.parent / ("pnpm.cmd" if windows else "pnpm")' in activate_src
          and "if not pnpm_bin.exists()" in activate_src and "os.environ.update(env)" in activate_src)
    check("P13: prefix 与 cache 都指进 node_dir 而不靠 npm 默认（默认是 ~/.npm），registry 镜像先、官方兜",
          'f"--prefix={node_dir}"' in activate_src
          and 'f"--cache={node_dir / \'npm-cache\'}"' in activate_src
          and "(NPM_REGISTRY_MIRROR_URL, NPM_REGISTRY_OFFICIAL_URL)" in activate_src
          and 'f"--registry={registry}"' in activate_src)
    check("P13: 装完把 npm 的下载缓存删掉——它不进产物树，漏了就是静默多 9M",
          'shutil.rmtree(node_dir / "npm-cache", ignore_errors=True)' in activate_src)
    check("P13: 链路里不再有 corepack——装 pnpm 这件事 src/ 全程不提它",
          src_mentions("corepack") == [] and src_mentions("COREPACK") == [],
          src_mentions("corepack") + src_mentions("COREPACK"))
    check("P13: 版本写死在源码常量里，不读环境变量也不留开关",
          'f"pnpm@{PNPM_RUNTIME_VERSION}"' in activate_src
          and 'PNPM_RUNTIME_VERSION = "10.18.3"' in source("src/munk/runtime_distribution/build_env_assets.py")
          and "getenv" not in activate_src and "environ.get" not in activate_src)
    check("P13: 装 bundled node 的末尾就激活 pnpm（装 node 这一步顺带把包管理器备好）",
          "activate_bundled_pnpm(node_dir=" in module_source(build_env_assets, "install_bundled_node_runtime"))

    for site in DEPENDENCY_SYNC_SOURCES:
        body = source(site)
        check(f"P12: {Path(site).name} 在链路开头就要 uv，并把 uv_bin 传给装依赖与契约那几步",
              "ensure_uv_available()" in body and "uv_bin=uv_bin" in body
              and "sync_project_dependencies(" in body and "run_uv_pip_check(" in body)
    for site in ENTRY_SOURCES:
        check(f"P12: {Path(site).name} 不把 Node 的探针外溢到入口（没有 pnpm_bin，也不读环境变量选路）",
              "pnpm_bin" not in source(site) and "getenv" not in source(site))
    bootstrap_src = source("scripts/bootstrap_standalone_dev.py")
    check("P13: dev 入口在录屏与 ios 两条腿之前先把 bundled node 装上，pnpm 才有得 which",
          0 <= bootstrap_src.find("install_bundled_node_runtime(")
          < bootstrap_src.find("prepare_recording_runtime_assets("))
    release_src = source("scripts/runtime_release/assembly.py")
    check("P13: 发布链的 node 装在 _build_release_assembly_context 里（录屏和 ios 两条腿都吃这份 context）",
          function_holding(release_src, "install_bundled_node_runtime(") == "_build_release_assembly_context",
          function_holding(release_src, "install_bundled_node_runtime("))

    python_cases = (
        ("check_uv_lock", build_env, ('"lock"', '"--check"', "uv.lock")),
        ("sync_project_dependencies", build_env,
         ('"export"', '"--locked"', '"--no-header"', '"--no-annotate"', '"--no-emit-project"', '"--no-emit-local"',
          '"pip"', '"install"', '"--python"', "check_uv_lock(")),
        ("install_editable_project", build_env, ('"pip"', '"install"', '"--python"', '"--no-deps"', '"-e"')),
        ("install_wheel_files", build_env, ('"pip"', '"install"', '"--python"', '"--no-deps"')),
        ("run_uv_pip_check", build_env, ('"check"', '"--python"')),
    )
    for name, module, tokens in python_cases:
        body = module_source(module, name)
        check(f"P12: {module.__name__.split('.')[-1]}.{name} 是上游那一条 uv 命令",
              body.startswith("def ") and all(token in body for token in tokens),
              [token for token in tokens if token not in body])
    for removed in ("probe_uv", "sync_dependencies", "sync_pinned_dependencies", "run_pip_check"):
        check(f"P12: pip 兜底那一层已删——build_env 里没有 {removed}", not hasattr(build_env, removed))
    for name in ("install_editable_project", "install_wheel_files", "run_uv_pip_check", "sync_project_dependencies"):
        check(f"P12: {name} 里没有 runtime python 自己跑 pip 那条兜底 argv",
              '"-m"' not in module_source(build_env, name))
    wheels_src = module_source(install_strategies, "build_project_wheels")
    check("P12: 打 wheel 只有上游的 uv run --no-project --with build 那一句",
          '"--no-project"' in wheels_src and "build>=1.2.2" in wheels_src and "ensure_uv_available()" in wheels_src
          and '"wheel"' not in wheels_src and "probe_uv" not in wheels_src)
    check("P12: 装本地包由调用点把 uv_bin 传进来（install_workspace_editables 签名里有 uv_bin）",
          "uv_bin" in inspect.signature(install_strategies.install_workspace_editables).parameters)
    dep_fingerprint = module_source(assembly_common, "dependency_fingerprint")
    check("P12: 依赖指纹只看各包的 pyproject.toml + uv.lock，不再看任何钉文件",
          '"uv.lock"' in dep_fingerprint and "probe" not in dep_fingerprint and "LOCKED" not in dep_fingerprint)

    node_cases = (
        ("prepare_recording_source_assets", build_env_assets,
         ('install_locked_node_dependencies(', '"--dir"', "_build_ui_dist(", "ensure_pnpm_available()")),
        ("_build_ui_dist", build_env_assets,
         ('"run", "generate:local-api-types"', '"run", "build"', "recording_web_dist")),
        ("prepare_ios_bridge_source_assets", build_env_ios_bridge,
         ('"install", "--frozen-lockfile"', '"-r", "build"', "ensure_pnpm_available()")),
        ("ensure_scrcpy_server_binary", build_env_assets,
         ('"exec", "fetch-scrcpy-server"', "pnpm_bin: str")),
        ("copy_recording_runtime_assets", build_env_assets,
         ("workspace_pnpm_store", "rewrite_runtime_bridge_node_module_symlinks(", "install_bundled_node_runtime(")),
        ("copy_ios_bridge_runtime_assets", build_env_ios_bridge,
         ("workspace_pnpm_store", "rewrite_runtime_bridge_node_module_symlinks(", "install_bundled_node_runtime(")),
        ("recording_source_assets_ready", build_env_assets, ("workspace_pnpm_store", "workspace_lockfile")),
        ("recording_dependency_fingerprint", build_env_assets, ("workspace_lockfile", "workspace_manifest")),
        ("recording_runtime_assets_present", build_env_assets, ("sidecars_pnpm_store", "node_version_marker")),
        ("ios_bridge_source_assets_ready", build_env_ios_bridge, ("workspace_pnpm_store", "ios_bridge_dist")),
        ("ios_bridge_asset_fingerprint", build_env_ios_bridge, ("workspace_lockfile", "ios_bridge_package_json")),
    )
    for name, module, tokens in node_cases:
        body = module_source(module, name)
        check(f"P13: {module.__name__.split('.')[-1]}.{name} 只剩上游那一条 pnpm 路",
              all(token in body for token in tokens), [token for token in tokens if token not in body])
    rewriter = module_source(build_env_assets, "rewrite_runtime_bridge_node_module_symlinks")
    check("P12: pnpm store 的软链重写回来了，把指向源仓 store 的链改指 runtime 里的 store",
          all(token in rewriter for token in ("source_pnpm_store", "runtime_pnpm_store", "relative_to", "symlink_to")))
    ui_build_src = module_source(build_env_assets, "_build_ui_dist")
    build_at = ui_build_src.find('"run", "build"')
    check("P12: TS 类型翻在 web build 之前（build 里含 type-check，顺序反了就红）",
          0 < ui_build_src.find("generate:local-api-types") < build_at,
          f"types@{ui_build_src.find('generate:local-api-types')} build@{build_at}")
    check("P13: 上游那两个 wrapper 原样转发，我们不替 pnpm 加参数",
          "pnpm_bin=pnpm_bin" in module_source(build_env, "ensure_scrcpy_server_binary")
          and "use_pnpm" not in module_source(build_env, "ensure_scrcpy_server_binary"))
    check("P12: 缺 uv 就是上游那句硬抛，不自己下也不兜底",
          "missing 'uv' executable" in module_source(build_env, "ensure_uv_available"))
    check("P12: 要 uv 的地方在链路模块自己身上（打 wheel 与取 icon 模型各抛一次）",
          all("ensure_uv_available()" in source(f"src/munk/runtime_distribution/{name}.py")
              for name in ("assembly_common", "install_strategies")))

    mirror_cases = (
        ("python-build-standalone", build_env, "resolve_pbs_archive", build_env.PBS_MIRROR_BASE_URL),
        ("bundled node", build_env_assets, "resolve_node_distribution_archive", build_env_assets.NODE_MIRROR_BASE_URL),
        ("platform-tools", build_env_android, "install_android_platform_tools", build_env_android.PLATFORM_TOOLS_MIRROR_BASE_URL),
    )
    for label, module, name, base_url in mirror_cases:
        body = module_source(module, name)
        mirror_at = body.find("download_first_available")
        check(f"P12: {label} 的源顺序写死成镜像先、官方兜底（与探测无关）",
              base_url.startswith("https://") and "download_first_available" in body
              and body.find("mirror_url") < mirror_at and "--mirror" not in body and "getenv" not in body,
              base_url)

    features = {feature.name: feature for feature in registry.FEATURE_SPECS}
    pointcheck = features.get("pointcheck")
    check("P12: 点检包进了上游的 feature 注册表（默认开），两条链才会装它",
          pointcheck is not None and pointcheck.enabled_by_default
          and pointcheck.package_specs[0].name == "munk-pointcheck-runner"
          and pointcheck.package_specs[0].default_relpath == "packages/agents/pointcheck-runner",
          pointcheck.install_mode if pointcheck else "无 pointcheck")
    check("P12: 契约不进链路的自动腿（刷新归上游 generate:contracts），且本包在根 pyproject 的 dev 组里——根环境看不见它那条命令就会静默少 3 条路由",
          "generate_local_api_openapi" not in source("scripts/bootstrap_standalone_dev.py")
          and "generate_local_api_openapi" not in source("scripts/runtime_release/assembly.py")
          and 'dev = ["munk-pointcheck-runner"]' in source("pyproject.toml")
          and 'munk-pointcheck-runner = { path = "packages/agents/pointcheck-runner"' in source("pyproject.toml")
          and "ensure_pnpm_available()" in module_source(build_env_assets, "prepare_recording_source_assets"))

    leftovers = [relative for relative in RETIRED_ENTRY_PATHS if (REPO / relative).exists()]
    check("P12/P14: 平行入口（setup / 取件 / check_env）、pip 兜底那份钉、假屏幕那条方案（cli/report/回归文件）都已从仓库删除",
          not leftovers, f"仍在={leftovers}")
    info("P12: env/ 目录", "已随两份 constraints 一起删掉" if not (REPO / "packages/agents/pointcheck-runner/env").exists()
         else f"仍在：{sorted(p.name for p in (REPO / 'packages/agents/pointcheck-runner/env').iterdir())}")
    scanned = REPO / "packages/agents/pointcheck-runner"
    vendored = {".venv", "node_modules", "__pycache__", "dist", "build"}
    strays = sorted({f"{path.relative_to(REPO)}: {name}"
                     for path in scanned.rglob("*")
                     if path.is_file() and path.suffix in {".py", ".md", ".sh", ".ps1", ".toml", ".json"}
                     and not vendored & set(path.relative_to(scanned).parts)
                     and path.name != Path(__file__).name
                     for name in RETIRED_ENTRY_POINTS if name in path.read_text(encoding="utf-8", errors="ignore")})
    check("P12/P14: 点检包里没有任何源码或文档还指着被删的入口（新机器只有一条路）", not strays, f"strays={strays[:6]}")


RETIRED_CHANNEL_TOKENS = ("adb shell uiautomator dump", "uiautomator dump --windows", "_free_ui_automation",
                          "UI_AUTOMATION_SERVER_PATTERNS", "UI_AUTOMATION_RELEASE_WAIT", "DUMP_VARIANTS",
                          "TEXT_SAFE", "parse_windows", "DUMP_PATH", "open_backend", "AdbBackend",
                          "launch_entry", "adb_path", "--activity-clear-task")


def check_device_channel_is_the_upstream_handle() -> None:
    """设备层：观测与打字全部复用 Munk 那颗 uiautomator2 句柄，包内不长第二条通道。

    正向钉的是"只有一条通道"（九种设备动作都从 `context.device` 那颗句柄走），反向钉的是
    `RETIRED_CHANNEL_TOKENS` 那批名字在包内**一处字都不留**——留着就是第二份真相：读代码的人会以为还有一条兜底路，
    而它已经不被任何调用点执行。这一段不进 `LOCAL_PATCHES.md`：改的全是我们自己的包，上游一个文件没动。
    """
    backend = source("packages/agents/pointcheck-runner/src/pointcheck/backend.py")
    runtime = source("packages/agents/pointcheck-runner/src/pointcheck/munk_runtime.py")
    ui = source("packages/agents/pointcheck-runner/src/pointcheck/ui.py")
    checker = source("packages/agents/pointcheck-runner/src/pointcheck/check.py")
    check("设备层 抓取走设备句柄，且抓不到 XML 必须报错（空树会被断言读成「文字不在」）",
          "self.device.capture_observation_tree" in backend
          and 'if "<node" not in payload' in backend and "raise DeviceError" in backend)
    check("设备层 打字走设备句柄（中文要换自动化输入法，那套形状在上游）",
          "self.device.input_text" in backend and "input text" not in backend)
    check("设备层 句柄就是 Munk 传进来的那颗，包内不自己按 serial 连设备",
          "DeviceBackend(" in runtime and "context.device" in runtime
          and "AndroidDevice.connect" not in runtime and "serial" not in backend)
    check("设备层 截图抄上游自己的写法（句柄给 BGR ndarray，cv2.imwrite 落进产物目录）",
          "screenshot_bgr" in backend and "cv2.imwrite" in backend)
    check("设备层 「这一屏归谁」问设备（Frame.activity 的包名段），不按节点面积猜",
          "def foreground_package" in ui and "foreground_package(frame.activity)" in checker
          and "outermost_package_areas" not in ui and "OVERLAY_RATIO" not in backend
          and "foreign_packages" not in ui and "foreign_packages" not in backend)
    check("设备层 起停只到 App 一级：复位归上游 start_state，这里只在跨 App 起跳时 app_start 那个包",
          "self.device.app_start" in backend and "self.device.app_stop" in backend
          and "entry != target_package" in runtime)
    scanned = REPO / "packages/agents/pointcheck-runner"
    vendored = {".venv", "node_modules", "__pycache__", "dist", "build"}
    strays = sorted({f"{path.relative_to(REPO)}: {token}"
                     for path in scanned.rglob("*")
                     if path.is_file() and path.suffix in {".py", ".md", ".sh", ".ps1", ".toml", ".json"}
                     and not vendored & set(path.relative_to(scanned).parts)
                     and path.name != Path(__file__).name
                     for token in RETIRED_CHANNEL_TOKENS
                     if token in path.read_text(encoding="utf-8", errors="ignore")})
    check("设备层 旧通道（adb dump / 杀 server 自愈 / 窗口解析 / 白名单 / serial 起 backend）在包内一处不留",
          not strays, f"strays={strays[:6]}")
    spawning = sorted({str(path.relative_to(REPO))
                       for path in (scanned / "src" / "pointcheck").rglob("*.py")
                       if "subprocess" in path.read_text(encoding="utf-8")})
    check("设备层 起不了子进程（src/pointcheck 里谁都不 import subprocess）",
          not spawning, f"spawning={spawning}")


class _Probe:
    """patch_and_record 的两个哨兵：_RECORD 表示"把 run_command 换成记账版"，_MISSING 表示"原来没有这个属性"。"""

    RECORD = object()
    MISSING = object()


def patch_and_record(modules: object, patches: dict[str, object], calls: list[list[str]], thunk) -> None:
    """临时替换这些模块里的探针与 run_command，跑完原样还回去——只记 argv，一条子进程都不起。"""
    targets = modules if isinstance(modules, tuple) else (modules,)
    saved = [(module, name, getattr(module, name, _Probe.MISSING)) for module in targets for name in patches]

    def record(argv, **_kwargs) -> None:
        calls.append([str(part) for part in argv])

    for module, name, _previous in saved:
        setattr(module, name, record if patches[name] is _Probe.RECORD else patches[name])
    try:
        thunk()
    finally:
        for module, name, previous in saved:
            if previous is _Probe.MISSING:
                delattr(module, name)
            else:
                setattr(module, name, previous)


def check_release_delivery_switches() -> None:
    """P17：交付形态三个开关——录制关掉、iOS/Web 关掉、界面还在，编译用的 node 不进产物。

    上游把这几件事绑在一根绳上：`build.yaml` 里那个 `recording:` 节既决定装不装录制 runtime，也决定
    编不编前端、下不下 node；两颗设备 runtime 直接写在 core 清单里，本来没有开关。
    判据一律问解析器（registry 的表、`resolve_workspace_sections`），不自已 parse 那份 YAML。
    """
    from munk.runtime_distribution import build_env_assets, registry
    from munk.runtime_distribution.build_config import (
        flatten_workspace_projects,
        resolve_workspace_sections,
    )

    core_names = {package.name for package in registry.CORE_PACKAGE_SPECS}
    check(
        "P17: munk-recording-agent-api 在 core 清单——关录制后主包那 12 处模块级 import 才起得来",
        "munk-recording-agent-api" in core_names,
    )
    check(
        "P17: 录制 feature 只剩 runtime-local 那颗（功能关得掉，代码留着）",
        {package.name for package in registry.FEATURE_SPECS_BY_NAME["recording"].package_specs}
        == {"munk-recording-agent-runtime-local"},
    )
    check(
        "P17: 两颗设备 runtime 离开 core 清单，改成默认关的 ios / web feature",
        not {"munk-device-ios-runtime", "munk-device-web-runtime"} & core_names
        and all(
            registry.FEATURE_SPECS_BY_NAME[name].enabled_by_default is False for name in ("ios", "web")
        ),
    )
    sections = resolve_workspace_sections(build_config=REPO / "config" / "build" / "build.yaml", project_root=REPO)
    section_names = {str(section["name"]) for section in sections}
    selected = {project.name for project in flatten_workspace_projects(sections)}
    check(
        "P17: build.yaml 选出来的形状——没有 recording / ios / web 节，被选包里有录制 api 而没有 runtime",
        not {"recording", "ios", "web"} & section_names
        and "munk-recording-agent-api" in selected
        and not {"munk-device-ios-runtime", "munk-device-web-runtime", "munk-recording-agent-runtime-local"} & selected,
        sorted(selected),
    )
    for config_relpath in ("config/build/build.yaml", "config/build/build.no-review.yaml"):
        check(f"P17: {config_relpath} 里没有 recording: 这一节", "recording:" not in source(config_relpath))
    root_pyproject = source("pyproject.toml")
    check(
        "P17: 根 pyproject 既不依赖也不 source 那两颗设备 runtime",
        "munk-device-ios-runtime" not in root_pyproject and "munk-device-web-runtime" not in root_pyproject,
    )
    check('P17: 根 uv.lock 里没有 playwright——摘掉 Web runtime 的直接后果', 'name = "playwright"' not in source("uv.lock"))
    assembly_relpath = "scripts/runtime_release/assembly.py"
    bootstrap_relpath = "scripts/bootstrap_standalone_dev.py"
    for entry in (assembly_relpath, bootstrap_relpath):
        check(f"P17: {entry} 接了界面这一腿（录制关掉后没人编译前端，首页会静默 503）",
              bool(ast_call_sites(entry, "prepare_ui_runtime_assets")))
    assembly_sites = ast_call_sites(assembly_relpath, "prepare_ui_runtime_assets")
    node_root_arg = call_kwarg(assembly_sites[0], "node_build_root") if assembly_sites else None
    check("P17: 发布链把编译用的 node 指到构建槽，不指发布树",
          isinstance(node_root_arg, ast.Name) and node_root_arg.id == "DEFAULT_UI_NODE_BUILD_ROOT"
          and 'DEFAULT_UI_NODE_BUILD_ROOT = ROOT_DIR / "dist" / "runtime-dev"' in source(assembly_relpath)
          and 'DEFAULT_RUNTIME_ROOT = ROOT_DIR / "dist" / "runtime-release"' in source(assembly_relpath))
    check("P17: 界面目录仍进 manifest 的 core 归属，靠的是录制或界面两者之一给出的 relpath",
          '(recording_assets if recording_assets is not None else ui_assets)[' in source(assembly_relpath))
    check("P17: 起服务不再在启动期建 recording service——上游那个默认 True 在没有 recording runtime 的产物里会让 serve 直接退出",
          "start_recording_bridge: bool = False," in source("src/munk/adapters/local_api/app.py"))
    check("P17: 前端只有一处实现——录制的编译与拷贝都走 UI 那两个函数，不留第二份 copytree",
          "copy_ui_runtime_assets(" in module_source(build_env_assets, "copy_recording_runtime_assets")
          and "_build_ui_dist(" in module_source(build_env_assets, "prepare_recording_source_assets")
          and module_source(build_env_assets, "copy_recording_runtime_assets").count("recording_web_dist") == 0)
    ensure_src = module_source(build_env_assets, "ensure_bundled_pnpm")
    check("P17: 构建槽里已经是钉住的那颗就不再重解 202M，只把它的 bin 顶进 PATH",
          "NODE_RUNTIME_VERSION" in ensure_src and "install_bundled_node_runtime" in ensure_src
          and 'env["PATH"] = os.pathsep.join' in ensure_src)
    release_root = REPO / "dist" / "runtime-release"
    if (release_root / "manifest.lock").exists():
        sidecars = release_root / "sidecars"
        info("P17 发布产物里的编译用 node",
             "不在" if not (sidecars / "node").exists() else f"还在：{sorted(p.name for p in sidecars.iterdir())}")
        info("P17 发布产物里的界面",
             "在" if (release_root / "resources" / "core" / "recording-ui" / "index.html").exists() else "缺失")
        info("P17 发布产物里的 pnpm store",
             "不在" if not (sidecars / "node_modules" / ".pnpm").exists() else "还在")


SEED_APP_ID = "android-settings"
SEED_PACKAGE = "com.android.settings"
SEED_PLAN_ID = "plan_pointcheck_demo"
SEED_CASE_IDS = ("004", "005", "006")
SEED_DIR = "packages/agents/pointcheck-runner/seed"
SEED_TABLE = "packages/agents/pointcheck-runner/tables/settings.csv"
DEV_BOOTSTRAP = "scripts/bootstrap_standalone_dev.py"


def check_demo_seed_data_is_valid() -> None:
    """P20 那半：seed 的三份数据在上游自己的模型里合法。

    数据坏了不在 setup 当期响，而是等 serve 读到才炸（App 详情 500、plan 列表少一行），所以这里逐字走
    上游那三个校验器：`AppProfile`、`RequirementPlan`、`validate_case_for_runner`，再对一次表本身防滑移。
    """
    import json

    import yaml

    from munk.app_assets.models import AppProfile
    from munk.app_assets.storage import AppRegistry
    from munk.planning.models import RequirementPlan
    from munk.running import validate_case_for_runner
    from pointcheck.table import requests_from_bytes
    from pointcheck.table_plan import raw_plan_from

    app_path = REPO / SEED_DIR / "apps" / SEED_APP_ID / "app.yaml"
    intro_path = REPO / SEED_DIR / "apps" / SEED_APP_ID / "introduction.md"
    plan_path = REPO / SEED_DIR / "plans" / SEED_APP_ID / f"{SEED_PLAN_ID}.json"
    missing = [str(p.relative_to(REPO)) for p in (app_path, intro_path, plan_path) if not p.is_file()]
    check("P20: seed 的三份文件在位", not missing, f"missing={missing}")
    if missing:
        return

    profile = AppProfile(**yaml.safe_load(app_path.read_text(encoding="utf-8")))
    check("P20: seed 的 App 过上游校验——android / com.android.settings，app_id 归一化后不改写",
          profile.platform == "android" and profile.android is not None
          and profile.android.package_name == SEED_PACKAGE
          and AppRegistry.normalize_app_id(profile.app_id) == SEED_APP_ID,
          profile.model_dump(mode="json"))
    check("P20: introduction.md 非空——App 详情页读它，缺了 `build_app_detail` 直接抛",
          bool(intro_path.read_text(encoding="utf-8").strip()))

    plan = RequirementPlan(**json.loads(plan_path.read_text(encoding="utf-8")))
    check("P20: seed 的 plan 过上游校验——plan_id 写死、三行、app_id 与那颗 App 对得上",
          plan.plan_id == SEED_PLAN_ID and plan.app_id == SEED_APP_ID
          and tuple(case.case_id for case in plan.cases) == SEED_CASE_IDS,
          [plan.plan_id, plan.app_id, [case.case_id for case in plan.cases]])
    rejected: list[str] = []
    for case in plan.cases:
        try:
            validate_case_for_runner(case)
        except Exception as exc:  # noqa: BLE001
            rejected.append(f"{case.case_id}: {exc}")
    check("P20: 三行全过 runner 侧的用例校验（`validate_case_for_runner`，和 importer 同一道）",
          not rejected, rejected)

    requests, _ = requests_from_bytes((REPO / SEED_TABLE).read_bytes(), target_package=SEED_PACKAGE)
    from_table = {
        case["case_id"]: case
        for case in raw_plan_from([item for item in requests if item.request_id in SEED_CASE_IDS], plan_id=SEED_PLAN_ID)["cases"]
    }
    drift = [
        case.case_id for case in plan.cases
        if case.case_id not in from_table
        or case.title != from_table[case.case_id]["title"]
        or case.procedure != from_table[case.case_id]["procedure"]
        or case.expected != from_table[case.case_id]["expected"]
    ]
    check("P20: seed 的三行与 tables/settings.csv 同源未漂移（标题/步骤/预期逐字一致）",
          not drift and len(from_table) == len(SEED_CASE_IDS), f"drift={drift}")


def check_demo_seed_is_wired_into_bootstrap() -> None:
    """P20 那半：只有 dev 那条链会拷这三份文件，发布链一条都不带。

    接线坏了是静默的——setup 一路绿，起服务后界面里空的，操作者只会理解成"这改动没生效"。
    `seed/` 在包根 `src` 外面，setuptools 打不进 wheel，所以发布产物天然不带，这一条也钉住。
    """
    body = source(DEV_BOOTSTRAP)
    tree = ast.parse(body)
    seed_fn = next(
        (node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == "_seed_pointcheck_demo"),
        None,
    )
    main_fn = next((node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == "main"), None)
    wired = seed_fn is not None and main_fn is not None and any(
        isinstance(node, ast.Call) and getattr(node.func, "id", "") == "_seed_pointcheck_demo" for node in ast.walk(main_fn)
    )
    check("P20: bootstrap 的 main 调了那一步（不调就等于没有，setup 完界面里仍是空的）", wired)
    seed_body = ast.get_source_segment(body, seed_fn) if seed_fn else ""
    check("P20: 落点问上游那颗解析器（`munk.paths.assets_root`），不自推 profile 路径",
          "from munk.paths import assets_root" in body and "assets_root()" in seed_body,
          seed_body.splitlines()[:1])
    check("P20: 已存在就跳过（幂等），且这一步没有开关",
          "destination.exists()" in seed_body
          and "--seed" not in body and "--skip-seed" not in body and "MUNK_SEED" not in body)
    check("P20: 只拷文件，不发请求（那条建 App 的接口必定跑一次知识嵌入，模型不在就 422）",
          "urllib" not in seed_body and "httpx" not in seed_body and "subprocess" not in seed_body)
    for entry in ("scripts/assemble_standalone_runtime.py", "scripts/runtime_release/assembly.py"):
        check(f"P20: 发布链的 {Path(entry).name} 不带这一步",
              "_seed_pointcheck_demo" not in source(entry) and "pointcheck-runner/seed" not in source(entry))
    package_pyproject = source("packages/agents/pointcheck-runner/pyproject.toml")
    check("P20: `seed/` 在包根 `src` 外面，wheel 打不进去——发布产物因此天然不带这份数据",
          'package-dir = {"" = "src"}' in package_pyproject and 'where = ["src"]' in package_pyproject)


def check_package_index_mirror_order() -> None:
    """P19：装依赖与取件的"镜像先、官方兜"必须是能真兜的——次序写死，且失败要能被 catching 到。

    只钉源码里的形状：真下不动的那发要在别的机器上才看得见，本机量不了延迟。
    """
    downloads = source("src/munk/runtime_distribution/build_env_downloads.py")
    check("P19: curl 带连接与低速上限，镜像慢而不断才会落进兜底而不是干等",
          '"--connect-timeout"' in downloads and '"--speed-limit"' in downloads and '"--speed-time"' in downloads)
    check("P19: urllib 那两条腿也带 timeout（没有 curl 的机器走的就是它们）",
          downloads.count("timeout=URLOPEN_TIMEOUT_SECONDS") == 2)
    check("P19: 包索引镜像排在官方前面，且这条次序写死在源码里没有开关",
          downloads.index("PYPI_MIRROR_INDEX_URL = ") < downloads.index("PYPI_OFFICIAL_INDEX_URL = ")
          and "for index_url in (PYPI_MIRROR_INDEX_URL, PYPI_OFFICIAL_INDEX_URL)" in downloads
          and "PYPI_MIRROR_INDEX_URL = \"https://pypi.tuna.tsinghua.edu.cn/simple\"" in downloads)
    check("P19: 装依赖的四条 uv 腿走 run_package_command；build_env 里剩下的 run_command 只有 export、装本地 wheel、pip check 这三条不碰索引",
          source("src/munk/runtime_distribution/build_env.py").count("run_package_command(") == 2
          and source("src/munk/runtime_distribution/build_env.py").count("run_command(") == 3
          and source("src/munk/runtime_distribution/install_strategies.py").count("run_package_command(") == 1
          and source("scripts/bootstrap_standalone_dev.py").count("run_package_command(") == 1)
    assets = source("src/munk/runtime_distribution/build_env_assets.py")
    check("P19: pnpm 装依赖带镜像 registry 先、官方兜，且不留裸 --frozen-lockfile 的调用点",
          "for registry in (NPM_REGISTRY_MIRROR_URL, NPM_REGISTRY_OFFICIAL_URL)" in assets
          and assets.count('run_command([pnpm_bin, "install", "--frozen-lockfile"') == 0)
    check("P19: 兜底的 except 覆盖 CalledProcessError——run_command 抛的是它，只捕 RuntimeError 等于没有兜底",
          assets.count("except (RuntimeError, subprocess.CalledProcessError, OSError)") >= 2)


def check_probe_dispatch() -> None:
    """命令不是纸面上的：Python 侧钉"每条装依赖的 argv 都由 uv 发起"，Node 侧钉 pnpm/npm 两条分支真的各拼各的。

    上面那组钉是源码里的字，这里钉的是 argv——只在本机内存里换 `run_command` 和 `probe_pnpm`，
    既不碰网络也不起子进程，所以"这台机器装没装 uv/pnpm"不影响结论。
    """
    from munk.runtime_distribution import build_env, build_env_assets, build_env_downloads, build_env_ios_bridge

    runtime_python = Path("/runtime/bin/python")
    pointcheck_dir = REPO / "packages/agents/pointcheck-runner"
    fake_uv = "/fake/bin/uv"

    def python_leg() -> None:
        build_env.sync_project_dependencies(
            uv_bin=fake_uv, project_dir=REPO, runtime_python=runtime_python, cwd=REPO
        )
        build_env.install_editable_project(
            uv_bin=fake_uv, runtime_python=runtime_python, project_dir=pointcheck_dir, cwd=REPO
        )
        build_env.install_wheel_files(
            uv_bin=fake_uv, runtime_python=runtime_python, wheel_paths=[Path("/w/munk-wheel-py3-none-any.whl")], cwd=REPO
        )
        build_env.run_uv_pip_check(uv_bin=fake_uv, runtime_python=runtime_python, cwd=REPO)

    uv_calls: list[list[str]] = []
    patch_and_record(
        (build_env, build_env_downloads),
        {"run_command": _Probe.RECORD, "check_uv_lock": lambda **_kw: None},
        uv_calls,
        python_leg,
    )
    check("P12: 装依赖这几条命令全由 uv 发起，没有一条落在 runtime python 自己的 pip 上",
          len(uv_calls) == 5 and all(argv[0] == fake_uv for argv in uv_calls),
          [argv[1:3] for argv in uv_calls])
    check("P12: 依赖来自 uv export --locked 的临时钉，装与查都带 --python 指向 runtime 那个解释器",
          any(argv[1:4] == ["export", "--project", str(REPO)] and "--locked" in argv for argv in uv_calls)
          and any(argv[1:4] == ["pip", "install", "--python"] and str(runtime_python) in argv for argv in uv_calls)
          and any(argv[1:3] == ["pip", "check"] for argv in uv_calls)
          and any("-e" in argv and argv[argv.index("-e") + 1] == str(pointcheck_dir) for argv in uv_calls))

    def fail_download(**_kwargs) -> None:
        raise RuntimeError("simulated download failure")

    def node_leg() -> None:
        build_env_assets.prepare_recording_source_assets(project_root=REPO, force=True)

    pnpm_calls: list[list[str]] = []
    patch_and_record(
        build_env_assets,
        {"ensure_pnpm_available": lambda: "/fake/bin/pnpm", "run_command": _Probe.RECORD,
         "download_file_with_detected_proxy": fail_download},
        pnpm_calls,
        node_leg,
    )

    def index_of(argvs: list[list[str]], *tokens: str) -> int:
        return next((i for i, argv in enumerate(argvs) if all(token in argv for token in tokens)), -1)

    check("P13: 录屏那条腿每条命令都由 pnpm 发起——workspace 一次 frozen-lockfile 安装、--dir 逐个建",
          pnpm_calls and all(argv[0] == "/fake/bin/pnpm" for argv in pnpm_calls)
          and pnpm_calls[0] == ["/fake/bin/pnpm", "install", "--frozen-lockfile", "--registry=https://registry.npmmirror.com"]
          and index_of(pnpm_calls, "--dir", "generate:local-api-types") >= 0
          and "--legacy-peer-deps" not in " ".join(" ".join(argv) for argv in pnpm_calls),
          [argv[1:2] + argv[-2:] for argv in pnpm_calls])
    check("P13: TS 类型仍排在 web build 之前（web build 含 type-check）",
          0 <= index_of(pnpm_calls, "generate:local-api-types") < index_of(pnpm_calls, "--dir", "build"))
    check("P13: scrcpy-server 走 pnpm --dir … exec fetch-scrcpy-server 3.3.3",
          any(argv[-2:] == ["fetch-scrcpy-server", "3.3.3"] and "--" not in argv for argv in pnpm_calls),
          pnpm_calls[-1:])

    def ios_leg() -> None:
        build_env_ios_bridge.prepare_ios_bridge_source_assets(project_root=REPO, force=True)

    ios_pnpm: list[list[str]] = []
    patch_and_record(
        build_env_ios_bridge,
        {"ensure_pnpm_available": lambda: "/fake/bin/pnpm", "run_command": _Probe.RECORD},
        ios_pnpm,
        ios_leg,
    )
    check("P13: ios bridge 只有上游那一套 install --frozen-lockfile + pnpm -r build",
          ios_pnpm == [["/fake/bin/pnpm", "install", "--frozen-lockfile"], ["/fake/bin/pnpm", "-r", "build"]],
          ios_pnpm)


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
    check_runtime_params_reach_runtime()
    check_judge_tool_budget()
    check_plan_run_progress()
    check_device_discovery_isolation()
    check_device_platform_filter()
    check_runner_runtime_selection()
    check_post_run_child_switches()
    check_child_operation_home()
    check_recording_bridge_command()
    check_recording_bridge_autostart_is_gone()
    check_plugin_router_mounting()
    check_config_readiness_selfcheck()
    check_ui_entry_profile_is_hardcoded()
    check_plan_verdict_buckets()
    check_uv_is_the_only_resolver()
    check_package_index_mirror_order()
    check_release_delivery_switches()
    check_demo_seed_data_is_valid()
    check_demo_seed_is_wired_into_bootstrap()
    check_probe_dispatch()
    check_device_channel_is_the_upstream_handle()
    check_no_launcher_left()
    print(f"\n{len(FAILURES)} failure(s)")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    raise SystemExit(main())
