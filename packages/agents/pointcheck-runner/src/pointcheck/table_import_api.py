"""点检表 → plan 的 Local API 路由：页面里那个「导入」现在也吃 .csv / .xlsx，后端就是这条。

新写的只有"把表读成 raw_plan"这一步（`pointcheck.table_plan`，和命令行
`scripts/import_table_to_plan.py` 共用同一份）；落库直接调上游
`PlanImportService.import_plan`，所以 case 校验、plan_id 生成、写存储都和页面里
"导入 JSON"走同一条路径。路由由 `pyproject.toml` 里登记的 `munk.local_api.routers` entry point
交给 `create_local_api_app()` 挂载，所以官方 `munk serve` 起来就带着它；挂载机制见 LOCAL_PATCHES.md 的 P21。
"""
from __future__ import annotations

import base64
import binascii
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from munk.adapters.local_api.plan_route_helpers import PLAN_ERROR_RESPONSES, plan_error_response, success_payload
from munk.adapters.local_api.response_models import PlanImportData, SuccessResponse
from munk.planning.import_service import PlanImportService

# 点检表是几十行的表格，4 MB 已经离题；卡在这里是为了让"误选了别的文件"报一句话而不是吃掉内存
MAX_TABLE_BYTES = 4 * 1024 * 1024

COMMAND = "pointcheck_plans_import_table"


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


def build_table_import_router(*, import_service: Any = None) -> APIRouter:
    """`import_service` 是给离线回归留的注入口：线上不传，走上游默认的 `PlanImportService()`。"""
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
        try:
            result = (import_service or PlanImportService()).import_plan(
                app_id=body.app_id,
                name=body.name or f"{plan_id} 点检",
                raw_plan=raw_plan_from(requests, plan_id=plan_id),
                file_name=body.file_name or None,
            )
        except FileNotFoundError as exc:
            return plan_error_response(404, COMMAND, "app_not_found", str(exc))
        except ValueError as exc:
            return plan_error_response(422, COMMAND, "plan_import_validation_failed", str(exc))
        except Exception as exc:  # noqa: BLE001
            return plan_error_response(500, COMMAND, "pointcheck_plans_import_table_failed", str(exc))

        return success_payload(
            response,
            command=COMMAND,
            data=TableImportData(
                app_id=result.plan.app_id,
                plan_id=result.plan.plan_id,
                plan_name=result.plan.name,
                source=result.plan.source,
                version=result.plan.version,
                case_count=len(result.plan.cases),
                plan_path=result.plan_path,
                warnings=warnings,
            ).model_dump(mode="json"),
        )

    return router
