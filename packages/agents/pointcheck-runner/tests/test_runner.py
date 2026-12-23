"""执行层里不需要手机、也不需要模型的两段纯逻辑：结论折叠与按页分组。

`_fold` 钉的是那条铁律的落点——`result.reason` 的措辞必须和 `result.status` 一致，
因为 judge 会把 `result_summary` 原样切进 prompt（见 README 顶部）。
"""
from __future__ import annotations

import pytest

from pointcheck import runner as runner_mod
from pointcheck.model import (ERROR_AUTOMATION, FAIL_PRODUCT, HUMAN, LOCAL, MODEL, PASS, UNCERTAIN,
                              CheckResult, Request, RunResult)


def check(subject, actual, status, source, *, layer="product") -> CheckResult:
    return CheckResult(subject=subject, expected=subject, actual=actual, status=status,
                       verdict_source=source, reason="", layer=layer)


def result(*checks, status=UNCERTAIN, reason="") -> RunResult:
    request = Request(request_id="T1", title="测试项", expected_text="页面显示“书架”", target_package="com.a")
    return RunResult(request=request, plan=None, checks=list(checks), status=status, reason=reason)


def test_model_uncertain_never_claims_local_assertions_passed():
    folded = result(check("页面显示正常", "仅提供文字列表，未见实际界面排版效果", UNCERTAIN, MODEL))
    runner_mod._fold(folded)  # noqa: SLF001
    assert folded.status == UNCERTAIN
    assert "全部通过" not in folded.reason, "绿话配黄结论等于让 judge 读到假话"
    assert "仅提供文字列表" in folded.reason


def test_all_local_green_is_the_only_local_pass_claim():
    folded = result(check("书架", "书架", PASS, LOCAL))
    runner_mod._fold(folded)  # noqa: SLF001
    assert (folded.status, folded.reason) == (PASS, "本地断言全部通过")


def test_model_pass_says_so_without_claiming_local():
    folded = result(check("排版", "正常", PASS, MODEL))
    runner_mod._fold(folded)  # noqa: SLF001
    assert (folded.status, folded.reason) == (PASS, "判定全部通过")


def test_nothing_gradable_is_uncertain_and_a_failure_reason_stands():
    folded = result(check("人工点检", "机器不判", UNCERTAIN, HUMAN))
    runner_mod._fold(folded)  # noqa: SLF001
    assert (folded.status, folded.reason) == (UNCERTAIN, "没有任何可计分的判定")
    # 走位失败在折叠前就定死了，判定层不许把它翻成产品结论
    broken = result(check("书架", "书架", PASS, LOCAL), status=ERROR_AUTOMATION, reason="找不到入口")
    runner_mod._fold(broken)  # noqa: SLF001
    assert (broken.status, broken.reason) == (ERROR_AUTOMATION, "找不到入口")


def test_a_product_failure_carries_the_matched_text():
    folded = result(check("“已下载”数量", "3 项", FAIL_PRODUCT, LOCAL))
    runner_mod._fold(folded)  # noqa: SLF001
    assert folded.status == FAIL_PRODUCT
    assert "实际 3 项" in folded.reason, "报告要把判依据摊出来，不然只能回设备上看"


def rows(*specs) -> list[Request]:
    return [Request(request_id=rid, title=rid, page=page) for rid, page in specs]


def test_group_by_page_keeps_table_order_inside_a_page():
    ordered, notes = runner_mod.order_for_reuse(rows(("A", "首页"), ("B", "设置"), ("C", "首页"), ("D", "")))
    assert [item.request_id for item in ordered] == ["A", "C", "B", "D"]
    assert len(notes) == 1, "只有本来不挨着的分组才需要说明"
    assert "首页" in notes[0]


def test_group_is_silent_when_the_rows_are_already_adjacent():
    ordered, notes = runner_mod.order_for_reuse(rows(("A", "设置"), ("B", "设置")))
    assert [item.request_id for item in ordered] == ["A", "B"]
    assert notes == [], "本来就挨着就不算重排，不该在报告里喊一声"


def test_rows_without_a_page_stay_where_they_are():
    ordered, notes = runner_mod.order_for_reuse(rows(("A", ""), ("B", "")))
    assert [item.request_id for item in ordered] == ["A", "B"]
    assert notes == []
