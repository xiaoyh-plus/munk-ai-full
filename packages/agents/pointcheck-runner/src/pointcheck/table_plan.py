"""点检表 → Munk 的 raw_plan：表里一行变成一个可导入的 case 结构。

放在包里而不是脚本里，是因为页面（`POST /v1/pointcheck/plans:import-table`）和命令行
（`scripts/import_table_to_plan.py`）必须产同一个结构——两份 `to_case` 迟早漂移。
这里只管"表的一行 → case 的字段"；校验、落库、plan_id 生成都交给上游 `PlanImportService`。
"""
from __future__ import annotations

from typing import Any

from pointcheck.model import Request

# 值里带 csv 是因为先支持的是 CSV；加了 xlsx 之后不改，免得已导入 plan 的 original_source 对不上
PLAN_SOURCE = "pointcheck-csv"


def to_case(request: Request) -> dict[str, Any]:
    sidecar = getattr(request, "sidecar", None)
    metadata = {
        "page": request.page,
        "entry": request.entry,
        "row_no": str(request.row_no),
        "fingerprint": request.origin_fingerprint,
    }
    if sidecar is not None:
        metadata.update({"assert_type": sidecar.kind, "assert_target": sidecar.target,
                         "assert_expected": sidecar.expected})
    return {
        "case_id": request.request_id,
        "title": request.title,
        # Munk 要求 intent / runner_goal 非空；点检项标题本身就是这条 case 要做什么
        "intent": request.title,
        "runner_goal": request.procedure_text or request.title,
        "expected": [request.expected_text] if request.expected_text else [request.title],
        "preconditions": [item for item in request.hints if item],
        "procedure": [request.procedure_text] if request.procedure_text else [],
        "start_state": {"mode": "reset"},
        "source_metadata": {key: value for key, value in metadata.items() if value},
    }


def raw_plan_from(requests: list[Request], *, plan_id: str) -> dict[str, Any]:
    """`plan_id` 只为日志可读：上游 importer 一律重新生成，导入后的 plan 不认它。"""
    return {
        "plan_id": plan_id,
        "source": PLAN_SOURCE,
        "version": "1",
        "cases": [to_case(request) for request in requests],
    }
