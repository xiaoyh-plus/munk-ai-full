"""让常驻的 `munk serve` 自己说出「点检要的那几个 profile 配置，我实际读到了什么」。

为什么不在自检脚本里再解析一遍 config.yaml：那会变成第二份真相，而且看不到这个进程读到的值。
这里的每一项都调用上游运行期用的同一个 resolver，所以"自检说通过"和"跑起来真生效"是同一件事。
挂载方式同 `table_import_api`：pyproject 登记 `munk.local_api.routers`（LOCAL_PATCHES.md 的 P11）。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from fastapi import APIRouter, Response
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from munk.adapters.local_api.plan_route_helpers import success_payload
from munk.adapters.local_api.response_models import SuccessResponse

COMMAND = "pointcheck_readiness"

# 点检这条链要的值只有这里定义一份，README / ENVIRONMENT 都指回这里
RUNTIME_NAME = "pointcheck"
JUDGE_TOOL_BUDGET = 0

PER_RUN = "每次运行现读"

# 这份抬头是读它的人的守卫：路由没挂上时 /v1/... 会被 UI 的 catch-all 兜成 200 HTML，
# 只数 FAIL 行会把"没挂上"读成"全部生效"，所以先认这一行再认结论。
TEXT_HEADER = "# 点检配置自检（由服务进程现读，不是调用方自己解析文件）"


class ReadinessItem(BaseModel):
    key: str
    value: Any
    expected: Any
    ok: bool
    read_at: str
    why: str


class ReadinessData(BaseModel):
    config_path: str | None = None
    config_source: str | None = None
    items: list[ReadinessItem] = Field(default_factory=list)
    all_ok: bool = False


def _item(key: str, value: Any, expected: Any, read_at: str, why: str) -> ReadinessItem:
    return ReadinessItem(key=key, value=value, expected=expected, ok=value == expected, read_at=read_at, why=why)


def _judge_tool_budget(config: Any) -> Any:
    """取判官实际生效的预算；判官包不在就报 None（没装判官包时跑一行本来就会失败）。"""
    try:
        from munk_judge_local.service import _resolve_judge_tool_budget
    except Exception:  # noqa: BLE001
        return None
    return _resolve_judge_tool_budget(config)


def _registered_runtimes() -> list[str]:
    from importlib.metadata import entry_points

    return sorted(ep.name for ep in entry_points(group="munk.runner.runtimes"))


def readiness_items(
    config: Any,
    *,
    runtimes: list[str] | None = None,
) -> list[ReadinessItem]:
    """`runtimes` 是给单测留的注入口：线上不传，探这个进程自己登记了哪些 runner。"""
    from munk.config import resolve_post_run_child_config, resolve_runner_runtime_name

    if config is None:
        return [
            ReadinessItem(key="config.yaml", value=None, expected="能读到 profile 层的配置",
                          ok=False, read_at=PER_RUN,
                          why="这个进程没解析到配置文件，下面几项都无从判断；先按 ENVIRONMENT 填 profile 根的 config.yaml")
        ]

    if runtimes is None:
        runtimes = _registered_runtimes()
    post_run = resolve_post_run_child_config(config)
    return [
        _item("runner_runtime.runtime_name", resolve_runner_runtime_name(config), RUNTIME_NAME, PER_RUN,
              f"两个 runner runtime 并存时靠这条选执行器；不写或写错就是「没选」，上游会报 runtime 冲突/未找到。本进程已登记：{runtimes}"),
        _item("post_run.knowledge_post_action", post_run.knowledge_post_action, False, PER_RUN,
              "开着会在每行跑完后再发一次模型调用回写知识，点检只要报告，所以关掉省钱"),
        _item("post_run.optimize_case", post_run.optimize_case, False, PER_RUN,
              "同上，优化用例是另一次模型调用；关掉不影响判定和产物"),
        _item("agents.judge.tool_budget", _judge_tool_budget(config), JUDGE_TOOL_BUDGET, PER_RUN,
              "判官读证据的轮数，0 = 只出一次模型请求；不设就是上游默认 2，每行多花一次工具往返"),
        ReadinessItem(key="entry_point.munk.runner.runtimes", value=RUNTIME_NAME in runtimes, expected=True,
                      ok=RUNTIME_NAME in runtimes, read_at="本进程已加载",
                      why=f"配置选了 {RUNTIME_NAME}，但这个进程扫不到它的 entry point = 包没装（换机器要重装），跑一行只会拿到上游那句未找到"),
    ]


def load_resolved() -> Any:
    from munk.config import load_config_context

    return load_config_context(None, workspace_root=Path.cwd())


def render_text(data: ReadinessData) -> str:
    lines = [
        TEXT_HEADER,
        f"配置文件：{data.config_path or '（没解析到）'}"
        + (f"（{data.config_source}）" if data.config_source else ""),
    ]
    lines += [
        f"[{'PASS' if item.ok else 'FAIL'}] {item.key} = {item.value!r}（期望 {item.expected!r}，{item.read_at}）"
        for item in data.items
    ]
    lines += [f"       -> {item.why}" for item in data.items if not item.ok]
    lines.append(f"结论：{'全部生效' if data.all_ok else '有项不对，按上面的提示改完再跑一次自检'}")
    return "\n".join(lines)


def build_readiness_router(*, config_loader: Callable[[], Any] | None = None) -> APIRouter:
    """`config_loader` 是给单测留的注入口：线上不传，按 `Path.cwd()` 走上游的配置解析。"""
    router = APIRouter()

    @router.get(
        "/v1/pointcheck/readiness",
        response_model=SuccessResponse[ReadinessData],
        description="点检要的那几个 profile 配置，本进程读到的生效值；`?fmt=text` 直接给人/脚本看",
    )
    def get_readiness(response: Response, fmt: str = "json") -> Any:
        resolved = (config_loader or load_resolved)()
        data = ReadinessData(
            config_path=None if resolved is None else str(resolved.path),
            config_source=None if resolved is None else resolved.source,
            items=readiness_items(None if resolved is None else resolved.config),
        )
        data.all_ok = all(item.ok for item in data.items)
        if fmt == "text":
            return PlainTextResponse(render_text(data), media_type="text/plain; charset=utf-8")
        return success_payload(response, command=COMMAND, data=data.model_dump(mode="json"))

    return router
