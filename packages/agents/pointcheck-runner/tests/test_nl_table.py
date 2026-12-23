"""一两句话 → 表的数据行：本模块只判形状，语义一律留给 `table.parse_rows`。"""
from __future__ import annotations

import pytest

from pointcheck import nl_table as nl_table_mod
from pointcheck import table as table_mod
from pointcheck.provider import MockProvider

EXAMPLE_ENTRY = "com.fake.reader/.MainActivity"


def csv_row(case_id, *, module="", page="", entry="", title="能打开", procedure="入口直达",
            expected="页面显示“首页”", assert_type="", target="", expected_value="", hint=""):
    """按我们的列顺序拼一行表，给生成侧的用例当"模型该吐出来的东西"。"""
    values = {"case_id": case_id, "module": module, "page": page, "entry": entry, "title": title,
              "procedure": procedure, "expected": expected, "assert_type": assert_type,
              "target": target, "expected_value": expected_value, "hint": hint}
    return ",".join(values[name] for name in table_mod.CANONICAL_FIELDS)


def test_canonical_header_and_fields_agree():
    assert tuple(table_mod.FIELD_LABELS[name] for name in table_mod.CANONICAL_FIELDS) == \
        table_mod.CANONICAL_HEADER, "生成时按字段名取值，字段名和表头错一位就整表错位"


def test_reference_tables_anchor_on_the_canonical_shape():
    examples = nl_table_mod.reference_tables()
    assert "settings.csv" in [name for name, _ in examples], "仓里在用的表必须成为锚点"
    for name, rows in examples:
        assert rows[0] == list(table_mod.CANONICAL_HEADER), name
        assert all(len(row) == len(rows[0]) for row in rows), name
        assert len(rows) - 1 <= nl_table_mod.ROWS_PER_EXAMPLE, name


def test_aliased_table_is_remapped_before_the_model_sees_it():
    rows = nl_table_mod._canonical_example(  # noqa: SLF001
        [["用例编号", "检查项", "预期"], ["A1", "能连上WLAN", "页面显示“WLAN”"]])
    assert rows[0] == list(table_mod.CANONICAL_HEADER)
    assert rows[1] == ["A1", "", "", "", "能连上WLAN", "", "页面显示“WLAN”", "", "", "", ""]


def test_prompt_carries_the_rules_and_the_reference_tables():
    examples = [("demo.csv", [list(table_mod.CANONICAL_HEADER), csv_row("001")])]
    system, user = nl_table_mod.build_prompt("给 WLAN 设置写几行", examples=examples)
    assert f"每行 {len(table_mod.CANONICAL_HEADER)} 格" in system
    assert "绝不编造一个入口" in system, "入口只能照需求里给过的写法，不能靠模型想象"
    assert "表 demo.csv" in user
    assert "给 WLAN 设置写几行" in user


def test_reply_is_stripped_of_fence_echoed_header_and_bad_shapes():
    reply = "```csv\n" + ",".join(table_mod.CANONICAL_HEADER) + "\n" + csv_row("001", entry=EXAMPLE_ENTRY) + "\n"
    reply += "少一格\n```"
    rows, warnings = nl_table_mod.rows_from_reply(reply)
    assert [row[0] for row in rows] == ["001", "少一格"]
    assert all(len(row) == len(table_mod.CANONICAL_HEADER) for row in rows), warnings
    assert any("表头" in item for item in warnings), warnings
    assert any("有 1 格" in item for item in warnings), warnings


def test_generated_rows_round_trip_through_the_table_reader():
    rows, _warnings = nl_table_mod.rows_from_reply(
        csv_row("001", entry=EXAMPLE_ENTRY) + "\n" + csv_row("002", title="能看到安装包"))
    requests, parse_warnings = table_mod.parse_rows([list(table_mod.CANONICAL_HEADER), *rows])
    assert [item.request_id for item in requests] == ["001", "002"]
    assert parse_warnings == []
    assert requests[0].entry == EXAMPLE_ENTRY


def test_to_csv_is_the_table_the_page_downloads():
    rows, _ = nl_table_mod.rows_from_reply(csv_row("001", entry=EXAMPLE_ENTRY))
    text = nl_table_mod.to_csv(rows)
    assert text.splitlines()[0] == ",".join(table_mod.CANONICAL_HEADER)
    assert table_mod.csv_rows(text)[1][3] == EXAMPLE_ENTRY


def test_long_generation_states_its_price():
    reply = "\n".join(csv_row(f"{index:03d}") for index in range(1, nl_table_mod.COST_HINT_ROWS + 2))
    rows, warnings = nl_table_mod.generate_rows(MockProvider([reply]), "把所有设置页都列一遍", examples=[])
    assert len(rows) == nl_table_mod.COST_HINT_ROWS + 1
    assert any("token" in item for item in warnings), warnings


def test_words_and_rows_are_both_required():
    with pytest.raises(ValueError):
        nl_table_mod.generate_rows(MockProvider([csv_row("001")]), "   ")
    with pytest.raises(ValueError):
        nl_table_mod.generate_rows(MockProvider([""]), "看看首页", examples=[])
