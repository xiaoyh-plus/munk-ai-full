"""本地判定：断言只从表里那行原文来，判不了的东西不许编。"""
from __future__ import annotations

import pytest

from pointcheck import check as check_mod
from pointcheck.model import FAIL_PRODUCT, PASS, UNCERTAIN
from pointcheck.ui import Frame, Node


def node(text="", *, desc="", rid="", clickable=True, enabled=True, checked=False, checkable=False,
         bounds=(0, 0, 200, 100)) -> Node:
    return Node(text=text, content_desc=desc, resource_id=rid, clickable=clickable, checkable=checkable,
                enabled=enabled, checked=checked, bounds=bounds)


def frame(nodes, label="f", activity="") -> Frame:
    return Frame(label=label, activity=activity, nodes=list(nodes), screenshot=f"{label}.png")


@pytest.fixture
def screen():
    return frame([node("推送通知", checked=True, checkable=True), node("夜间模式", checked=False, checkable=True),
                  node("已下载 3 项", clickable=False), node("已下载 4 项", clickable=False)])


def test_switch_state_preferred_over_plain_text():
    found = check_mod.derive_assertions("“推送通知”开关处于打开状态").deterministic
    assert [item.kind for item in found] == ["state_checked"]
    assert found[0].target == "推送通知"


def test_noun_strips_trailing_switch_word():
    assert check_mod.derive_assertions("推送开关默认打开").deterministic[0].target == "推送"


def test_quoted_literal_only():
    found = check_mod.derive_assertions("首页显示“扫一扫”").deterministic
    assert (found[0].kind, found[0].target) == ("text_contains", "扫一扫")


def test_absent_phrase():
    assert check_mod.derive_assertions("列表里没有“测试水印”").deterministic[0].kind == "absent"


def test_subjective_row_needs_model():
    result = check_mod.derive_assertions("页面显示正常")
    assert result.deterministic == []
    assert result.wants_model


def test_sidecar_column_wins():
    sidecar = check_mod.Assertion("count_min", target="已下载", expected="5")
    result = check_mod.derive_assertions("显示“已下载”列表", sidecar=sidecar)
    assert result.deterministic[0].kind == "count_min"
    assert result.deterministic[0].origin == "table_column"


def test_no_invented_expected_value():
    # 原文里没有的字面量不能变成断言
    assert check_mod.derive_assertions("价格显示正确").deterministic == []


def test_state_checked_pass_and_fail(screen):
    assert check_mod.evaluate(check_mod.Assertion("state_checked", "推送通知"), screen).status == PASS
    assert check_mod.evaluate(check_mod.Assertion("state_checked", "夜间模式"), screen).status == FAIL_PRODUCT


def test_missing_target_is_product_failure(screen):
    assert check_mod.evaluate(check_mod.Assertion("state_checked", "儿童模式"), screen).status == FAIL_PRODUCT


def test_absent(screen):
    assert check_mod.evaluate(check_mod.Assertion("absent", "水印"), screen).status == PASS
    assert check_mod.evaluate(check_mod.Assertion("absent", "推送通知"), screen).status == FAIL_PRODUCT


def test_count_min(screen):
    assert check_mod.evaluate(check_mod.Assertion("count_min", "已下载", "2"), screen).status == PASS
    assert check_mod.evaluate(check_mod.Assertion("count_min", "已下载", "9"), screen).status == FAIL_PRODUCT


def test_empty_tree_is_uncertain_not_fail():
    result = check_mod.evaluate(check_mod.Assertion("exists", "推送通知"), frame([], label="empty"))
    assert result.status == UNCERTAIN, "抓不到树是工具问题，不能算产品失败"


def test_page_signature_mismatch_is_uncertain(screen):
    result = check_mod.check_page_signature(["关于本页"], screen)
    assert (result.status, result.layer) == (UNCERTAIN, "path")


def test_a_screen_owned_by_another_package_is_never_a_product_fail():
    """整屏属于别的 App 时，"这行字不在"不成立——屏面里本来就轮不到我们。"""
    result = check_mod.off_target("com.fake.reader",
                                  frame([node("搜索")], activity="com.google.android.settings.intelligence/.Search"))
    assert (result.status, result.layer) == (UNCERTAIN, "path")


def test_off_target_stays_quiet_when_the_screen_is_ours_or_unknown():
    assert check_mod.off_target("com.a", frame([node("亮度")], activity="com.a/.Settings")) is None
    # 前台读不出来时不套这条判据，那是另一回事（起点/终点校验管它）
    assert check_mod.off_target("com.a", frame([node("亮度")])) is None


def test_off_target_does_not_trust_a_package_prefix():
    # com.a 和 com.a.intelligence 是两个 App，按前缀比会把自己认出来
    assert check_mod.off_target("com.a", frame([], activity="com.a.intelligence/.Search")) is not None
