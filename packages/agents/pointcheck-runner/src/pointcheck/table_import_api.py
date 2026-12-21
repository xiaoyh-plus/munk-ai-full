"""点检表 → plan 的 Local API 路由：页面里那个「导入」现在也吃 .csv / .xlsx，后端就是这条。

新写的只有"把表读成 raw_plan"这一步（`pointcheck.table_plan`，和命令行
`scripts/import_table_to_plan.py` 共用同一份）；落库直接调上游
`PlanImportService.import_plan`，所以 case 校验、plan_id 生成、写存储都和页面里
"导入 JSON"走同一条路径。路由由 `pyproject.toml` 里登记的 `munk.local_api.routers` entry point
交给 `create_local_api_app()` 挂载，所以官方 `munk serve` 起来就带着它；挂载机制见 LOCAL_PATCHES.md 的 P21。

同一个 router 里还有第二条：一两句话让模型现写一张表（`pointcheck.nl_table`）再走**完全相同**的
读表 → 落库路径，顺带把生成的表以 CSV 交回页面，让人下载回去改。
"""
from __future__ import annotations

import base64
import binascii
from pathlib import Path
from typing import Any, Callable

from fastapi import APIRouter, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from munk.adapters.local_api.plan_route_helpers import PLAN_ERROR_RESPONSES, plan_error_response, success_payload
from munk.adapters.local_api.response_models import PlanImportData, SuccessResponse
from munk.planning.import_service import PlanImportService

# 点检表是几十行的表格，4 MB 已经离题；卡在这里是为了让"误选了别的文件"报一句话而不是吃掉内存
MAX_TABLE_BYTES = 4 * 1024 * 1024

COMMAND = "pointcheck_plans_import_table"
WORDS_COMMAND = "pointcheck_plans_from_words"


def plan_fields(result: Any, warnings: list[str]) -> dict[str, Any]:
    """两条路由回给页面的公共字段（生成那条再往上加 table_csv / model_usage）。"""
    plan = result.plan
    return {
        "app_id": plan.app_id,
        "plan_id": plan.plan_id,
        "plan_name": plan.name,
        "source": plan.source,
        "version": plan.version,
        "case_count": len(plan.cases),
        "plan_path": result.plan_path,
        "warnings": warnings,
    }


class TableImportBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    app_id: str
    name: str = ""
    file_name: str = ""
    table_b64: str

    @field_validator("app_id")
    @classmethod
    def _clean_app_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("app_id must not be empty")
        return cleaned


class TableImportData(PlanImportData):
    warnings: list[str] = Field(default_factory=list)


def table_bytes(table_b64: str) -> bytes:
    """`FileReader.readAsDataURL` 交出来的是 `data:text/csv;base64,xxx`，也收纯 base64。"""
    payload = table_b64.rsplit("base64,", 1)[-1].replace("\n", "").strip()
    if not payload:
        raise ValueError("没收到表内容")
    try:
        raw = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("table_b64 不是合法的 base64") from exc
    if len(raw) > MAX_TABLE_BYTES:
        raise ValueError(f"表超过 {MAX_TABLE_BYTES // 1024 // 1024} MB，先确认选的是点检表")
    return raw


class FromWordsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    app_id: str
    words: str
    name: str = ""

    @field_validator("app_id", "words")
    @classmethod
    def _clean(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("app_id / words 不能为空")
        return cleaned


class FromWordsData(TableImportData):
    # 生成出来的表原样交回去：页面能下载，人改完再走导入那条路
    table_csv: str = ""
    model_usage: dict[str, int] = Field(default_factory=dict)


def _import_or_error(import_service: Any, command: str, *, app_id: str, name: str,
                     raw_plan: dict[str, Any], file_name: str | None) -> tuple[Any, Any]:
    """两条路由共用同一段落库与同一套错误说法，别写出两份。"""
    try:
        return None, (import_service or PlanImportService()).import_plan(
            app_id=app_id, name=name, raw_plan=raw_plan, file_name=file_name)
    except FileNotFoundError as exc:
        return plan_error_response(404, command, "app_not_found", str(exc)), None
    except ValueError as exc:
        return plan_error_response(422, command, "plan_import_validation_failed", str(exc)), None
    except Exception as exc:  # noqa: BLE001
        return plan_error_response(500, command, f"{command}_failed", str(exc)), None


def profile_provider() -> tuple[Any, list[str]]:
    """按这个进程读到的 profile 配置建模型通道——和跑一行用的是同一个取法（`munk_runtime.build_provider`）。

    `MUNK_POINTCHECK_PROVIDER=script` 在这条上同样有效，所以离线回归与"先看一眼生成质量"都不用发真请求。
    """
    from pointcheck.munk_runtime import build_provider
    from pointcheck.readiness_api import load_resolved

    return build_provider(load_resolved())


def model_usage(provider: Any) -> dict[str, int]:
    usage = {key: int(value) for key, value in (getattr(provider, "usage", None) or {}).items()
             if isinstance(value, int)}
    usage["requests"] = int(getattr(provider, "calls", 0) or 0)
    return usage


def build_table_import_router(*, import_service: Any = None,
                              provider_factory: Callable[[], tuple[Any, list[str]]] | None = None) -> APIRouter:
    """`import_service` / `provider_factory` 是给离线回归留的注入口：线上不传，走上游默认实现。"""
    router = APIRouter()

    @router.post(
        "/v1/pointcheck/plans:import-table",
        response_model=SuccessResponse[TableImportData],
        responses=PLAN_ERROR_RESPONSES,
    )
    def import_table(body: TableImportBody, response: Response) -> Any:
        from pointcheck.table import TableFormatError, requests_from_bytes
        from pointcheck.table_plan import raw_plan_from

        try:
            requests, warnings = requests_from_bytes(table_bytes(body.table_b64))
        except UnicodeDecodeError:
            return plan_error_response(
                422, COMMAND, "table_encoding_unsupported",
                "表既不是 UTF-8 也不是 GBK：直接选 .xlsx，或在 Excel 里另存为「CSV UTF-8」再导一次")
        except TableFormatError as exc:
            # 表头都认不出来，导进去只会是一串"第 N 行"的空壳 case，所以拦在这里
            return plan_error_response(422, COMMAND, "table_header_not_found", str(exc))
        except ValueError as exc:
            return plan_error_response(422, COMMAND, "table_not_readable", str(exc))
        if not requests:
            detail = "；".join(item for item in warnings if item != "表是空的")
            return plan_error_response(422, COMMAND, "table_empty",
                                       f"表里没有可导入的行：{detail}" if detail else "表里没有可用行")

        plan_id = Path(body.file_name).stem or "pointcheck"
        failure, result = _import_or_error(
            import_service, COMMAND, app_id=body.app_id, name=body.name or f"{plan_id} 点检",
            raw_plan=raw_plan_from(requests, plan_id=plan_id), file_name=body.file_name or None)
        if failure is not None:
            return failure

        return success_payload(
            response,
            command=COMMAND,
            data=TableImportData(**plan_fields(result, warnings)).model_dump(mode="json"),
        )

    @router.post(
        "/v1/pointcheck/plans:from-words",
        response_model=SuccessResponse[FromWordsData],
        responses=PLAN_ERROR_RESPONSES,
        description="一两句话让模型照仓里现有的点检表现写一张表，再走与文件导入完全相同的路径落库",
    )
    def import_from_words(body: FromWordsBody, response: Response) -> Any:
        from pointcheck.nl_table import generate_rows, to_csv
        from pointcheck.table import CANONICAL_HEADER, parse_rows
        from pointcheck.table_plan import raw_plan_from

        try:
            provider, channel_notes = (provider_factory or profile_provider)()
        except Exception as exc:  # noqa: BLE001
            # 通道没配好是"这台机器还差一步"，不是服务坏了：说清缺什么，让人去填 profile 的 config.yaml
            return plan_error_response(422, WORDS_COMMAND, "model_channel_unavailable",
                                       f"模型通道不可用：{exc}")
        try:
            rows, warnings = generate_rows(provider, body.words)
        except ValueError as exc:
            return plan_error_response(422, WORDS_COMMAND, "table_not_generated", str(exc))
        except Exception as exc:  # noqa: BLE001
            return plan_error_response(502, WORDS_COMMAND, "model_call_failed", f"生成点检表失败：{exc}")

        # 表头由我们自己补成 canonical 那一行，模型只负责数据行——校验仍是 parse_rows 那一份
        requests, parse_warnings = parse_rows([list(CANONICAL_HEADER), *rows])
        if not requests:
            detail = "；".join([*warnings, *parse_warnings])
            return plan_error_response(422, WORDS_COMMAND, "table_empty",
                                       f"生成的 {len(rows)} 行没有一行能判定：{detail}" if detail else "生成的行都读不出内容")

        failure, result = _import_or_error(
            import_service, WORDS_COMMAND, app_id=body.app_id,
            name=body.name or f"一句话点检（{len(requests)} 行）",
            raw_plan=raw_plan_from(requests, plan_id="from-words"), file_name=None)
        if failure is not None:
            return failure

        return success_payload(
            response,
            command=WORDS_COMMAND,
            data=FromWordsData(**plan_fields(result, [*channel_notes, *warnings, *parse_warnings]),
                               table_csv=to_csv(rows), model_usage=model_usage(provider)).model_dump(mode="json"),
        )

    return router
