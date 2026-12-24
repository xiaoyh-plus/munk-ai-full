"""读点检表：列名走别名，行号、入口、旁路断言都只从这一行的原文来。"""
from __future__ import annotations

from pathlib import Path

import pytest

from pointcheck import table as table_mod

PKG = Path(__file__).resolve().parents[1]


def write(tmp_path, text, name="test_table.csv"):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def test_missing_expected_column_warns(tmp_path):
    path = write(tmp_path, "编号,点检项\n001,首页扫一扫\n")
    requests, warnings = table_mod.load_requests(path)
    assert any("预期结果" in item for item in warnings)
    assert requests[0].expected_text == ""


def test_column_aliases(tmp_path):
    path = write(tmp_path, "用例编号,检查项,预期,步骤,断言类型,断言目标,期望值\n"
                           "C1,推送,默认打开,我的>设置,state_checked,推送通知,true\n")
    requests, warnings = table_mod.load_requests(path, target_package="com.x")
    assert warnings == []
    assert requests[0].request_id == "C1"
    assert requests[0].sidecar.kind == "state_checked"
    assert requests[0].sidecar.target == "推送通知"


def test_page_key_prefers_explicit_column_then_module(tmp_path):
    path = write(tmp_path, "编号,模块,目标页,点检项,预期结果\n"
                           "001,首页,设置页,推送开关,“推送通知”处于打开状态\n"
                           "002,首页,,图标,显示“书架”\n")
    requests, warnings = table_mod.load_requests(path)
    assert warnings == []
    assert [item.page for item in requests] == ["设置页", "首页"]


def test_entry_column_is_read_and_sanitised(tmp_path):
    path = write(tmp_path, "编号,点检项,预期结果,入口\n"
                           "001,微信,页面显示“分享成功”,com.tencent.mm\n"
                           "002,支付宝,页面显示“付款码”,com.eg.android.AlipayGphone\n"
                           "003,亮度,页面显示“亮度”,android.settings.DISPLAY_SETTINGS\n"
                           "004,组件,页面显示“书架”,com.fake.reader/.Bookshelf\n"
                           "005,危险,页面显示“书架”,am start -a foo; rm -rf /\n")
    requests, warnings = table_mod.load_requests(path)
    assert requests[0].entry == "com.tencent.mm"
    assert requests[1].entry == "com.eg.android.AlipayGphone"
    assert [item.entry for item in requests[2:]] == ["", "", ""]
    assert sum("入口不是包名" in item for item in warnings) == 3


def test_unknown_assert_type_warns_and_falls_back(tmp_path):
    path = write(tmp_path, "编号,点检项,预期结果,断言类型\n001,扫一扫,显示“扫一扫”,magic\n")
    requests, warnings = table_mod.load_requests(path)
    assert any("断言类型不认识" in item for item in warnings)
    assert requests[0].sidecar is None


def test_fingerprint_changes_when_text_edited(tmp_path):
    path = write(tmp_path, "编号,点检项,预期结果\n001,推送,“推送通知”开关打开\n")
    before = table_mod.load_requests(path)[0][0].origin_fingerprint
    path.write_text("编号,点检项,预期结果\n001,推送,“推送通知”开关关闭\n", encoding="utf-8")
    after = table_mod.load_requests(path)[0][0].origin_fingerprint
    assert before != after


def test_header_below_a_title_row():
    requests, warnings = table_mod.parse_requests(
        "XX 产品点检表,,,,\n,,,,\n编号,模块,点检项,预期结果\n001,WLAN,能看到WLAN,页面显示“WLAN”\n")
    assert [item.request_id for item in requests] == ["001"]
    assert requests[0].title == "能看到WLAN"
    assert any("表头在第 3 行" in item for item in warnings), warnings


def test_unrecognisable_header_raises():
    with pytest.raises(table_mod.TableFormatError):
        table_mod.parse_requests("用例,检查内容,结果\n001,能看到WLAN,有WLAN\n")


def test_footer_note_row_is_dropped_with_warning():
    requests, warnings = table_mod.parse_requests(
        "编号,模块,点检项,预期结果\n001,WLAN,能看到WLAN,页面显示“WLAN”\n\n备注,备注：本表由测试组提供,,\n")
    assert [item.request_id for item in requests] == ["001"]
    assert any("第 4 行" in item and "未导入" in item for item in warnings), warnings


def test_blank_rows_are_dropped_without_shifting_row_numbers():
    requests, warnings = table_mod.parse_requests(
        "编号,点检项,预期结果\n001,亮度,页面显示“亮度”\n002,音量,页面显示“声音”\n")
    assert [item.row_no for item in requests] == [2, 3]
    assert warnings == []
    spaced, warn_spaced = table_mod.parse_rows([[], ["编号", "点检项", "预期结果"], [], [],
                                                ["001", "亮度", "页面显示“亮度”"], []])
    assert [item.row_no for item in spaced] == [5]
    assert [item for item in warn_spaced if "未导入" in item] == [], "空行不该被当成一行废数据报出来"
    assert any("表头在第 2 行" in item for item in warn_spaced), warn_spaced


def test_duplicate_case_id_warns_before_upstream_renames_it():
    _, warnings = table_mod.parse_requests(
        "编号,点检项,预期结果\n001,亮度,页面显示“亮度”\n001,音量,页面显示“声音”\n")
    assert any("重复" in item and "case-" in item for item in warnings), warnings


def test_long_table_prices_itself_out():
    text = "编号,点检项,预期结果\n" + "".join(
        f"{index:03d},点检项{index},显示{index}\n" for index in range(1, 52))
    requests, warnings = table_mod.parse_requests(text)
    assert len(requests) == 51
    assert any("51 行" in item for item in warnings), warnings


def test_orphan_expected_value_says_which_column_shifted():
    # 少一个逗号时右边整体左移：提示落进"期望值"，而期望值没配断言类型就没人读——静默，所以必须报出来
    header = ["编号", "模块", "目标页", "入口", "点检项", "操作步骤", "预期结果", "断言类型", "断言目标", "期望值", "提示"]
    row = ["010", "显示", "显示和触控", "com.fake.reader", "排版不错位", "首页点「显示和触控」", "条目对齐", "", "", "", "只给人看的说明"]
    assert table_mod.parse_rows([header, row])[1] == []
    shifted = row[:9] + [row[10]]  # 少掉一格，说明挪到期望值
    _, warnings = table_mod.parse_rows([header, shifted])
    assert any("期望值" in item and "断言类型" in item and "少一列" in item for item in warnings), warnings


def test_shipped_pointcheck_table_imports_without_warnings():
    csv_path = PKG / "tables" / "settings.csv"
    if not csv_path.exists():
        pytest.skip("仓内点检表不在这台机器上")
    requests, warnings = table_mod.parse_requests(csv_path.read_text(encoding="utf-8-sig"))
    assert warnings == [], "点检表自己有列对不上的行时，报告里的期望值就是错位的"
    assert [item.request_id for item in requests] == ["001", "002", "003", "004", "005",
                                                      "006", "007", "008", "009", "010"]
    hinted = {item.request_id: item.hints for item in requests}
    assert any("主观行" in text for text in hinted["010"]), "010 的提示要落在提示列，不是期望值"
