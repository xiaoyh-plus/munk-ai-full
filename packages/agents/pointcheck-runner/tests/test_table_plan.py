"""表 → raw_plan：页面导入和命令行推表必须产同一个结构。"""
from __future__ import annotations

from pathlib import Path

import pytest

from pointcheck import table as table_mod
from pointcheck import table_plan as table_plan_mod

FIXTURES = Path(__file__).resolve().parents[1] / "src" / "pointcheck" / "fixtures"


def test_text_parsing_matches_file_loading():
    path = FIXTURES / "device_settings_table.csv"
    by_text, warn_text = table_mod.parse_requests(path.read_text(encoding="utf-8-sig"))
    by_file, warn_file = table_mod.load_requests(path)
    assert [item.request_id for item in by_text] == [item.request_id for item in by_file]
    assert warn_text == warn_file


def test_quoted_newline_survives_text_parsing():
    """按文本读表是页面导入的入口，带换行的引号单元格不能被拆成两行。"""
    requests, warnings = table_mod.parse_requests('编号,点检项,预期结果\n001,"扫码\n入口",显示“扫一扫”\n')
    assert warnings == []
    assert len(requests) == 1
    assert requests[0].title == "扫码\n入口"


def test_gbk_table_decodes():
    raw = "编号,点检项,预期结果\n001,亮度,页面显示“亮度”\n".encode("gbk")
    requests, warnings = table_mod.requests_from_bytes(raw)
    assert warnings == []
    assert requests[0].title == "亮度"


def test_other_encoding_raises_instead_of_reading_mojibake():
    with pytest.raises(UnicodeDecodeError):
        table_mod.decode_table("编号,点检项\n001,亮度\n".encode("utf-16"))


def test_sidecar_and_entry_reach_source_metadata():
    requests, warnings = table_mod.parse_requests(
        "编号,模块,目标页,入口,点检项,操作步骤,预期结果,断言类型,断言目标,期望值,提示\n"
        "010,分享,分享回跳,com.tencent.mm,能跳出去,,首页显示“分享成功”,exists,分享成功,,跨 App 起跳\n")
    assert warnings == []
    case = table_plan_mod.to_case(requests[0])
    assert case["source_metadata"]["entry"] == "com.tencent.mm"
    assert case["source_metadata"]["assert_type"] == "exists"
    assert case["source_metadata"]["assert_target"] == "分享成功"
    assert case["preconditions"] == ["分享", "跨 App 起跳"]
    assert case["expected"] == ["首页显示“分享成功”"]


def test_action_and_component_entries_are_rejected():
    """入口列只剩"打开哪个 App"：动作名和组件那种直达子页要靠自己的 adb，不再收。"""
    for entry in ("android.settings.DISPLAY_SETTINGS", "com.android.settings/.SubSettings"):
        requests, warnings = table_mod.parse_requests(
            f"编号,入口,点检项,预期结果\n010,{entry},能调亮度,页面显示“亮度”\n")
        assert requests[0].entry == ""
        assert any("入口不是包名" in item for item in warnings), entry


def test_raw_plan_carries_what_the_importer_requires():
    requests, _ = table_mod.load_requests(FIXTURES / "device_settings_table.csv")
    plan = table_plan_mod.raw_plan_from(requests, plan_id="settings")
    assert plan["source"] == table_plan_mod.PLAN_SOURCE
    assert len(plan["cases"]) == len(requests)
    for case in plan["cases"]:
        for field in ("case_id", "title", "intent", "runner_goal"):
            assert str(case.get(field, "")).strip(), f"{field} 为空会被 importer 打回"
        assert case["start_state"] == {"mode": "reset"}
        assert all(isinstance(value, str) for value in case["source_metadata"].values()), \
            "上游 source_metadata 是 dict[str, str]，塞 int 会在 importer 里炸"
