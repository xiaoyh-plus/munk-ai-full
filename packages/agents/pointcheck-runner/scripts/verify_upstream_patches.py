"""Check the two upstream patches without spending a single model token.

Both patches change how a run is parameterised, so each one is verified by calling the
patched function directly with a synthetic request instead of running a case.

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


def main() -> int:
    bootstrap_repo_paths()
    check_case_budget()
    check_judge_tool_budget()
    print(f"\n{len(FAILURES)} failure(s)")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    raise SystemExit(main())
