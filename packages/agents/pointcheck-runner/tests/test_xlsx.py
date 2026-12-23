"""零依赖 xlsx 读取：要覆盖的是 Excel 真会交出来的那几种单元格。"""
from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest

from pointcheck import table as table_mod
from pointcheck import xlsx as xlsx_mod

FIXTURES = Path(__file__).resolve().parents[1] / "src" / "pointcheck" / "fixtures"


def xml_escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def column_name(index: int) -> str:
    name = ""
    index += 1
    while index:
        index, remainder = divmod(index - 1, 26)
        name = chr(65 + remainder) + name
    return name


def xlsx_package(sheet_inner: str, shared_inner: str = "") -> bytes:
    """手写一个合法的最小 xlsx：只带一个工作表，够测读取路径，也不引第三方依赖。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            '</Types>')
        archive.writestr(
            "_rels/.rels",
            '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            '</Relationships>')
        archive.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<sheets><sheet name="点检表" sheetId="1" r:id="rId1"/></sheets></workbook>')
        archive.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            '</Relationships>')
        archive.writestr(
            "xl/worksheets/sheet1.xml",
            '<?xml version="1.0"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            f'<sheetData>{sheet_inner}</sheetData></worksheet>')
        if shared_inner:
            archive.writestr(
                "xl/sharedStrings.xml",
                '<?xml version="1.0"?><sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                f'count="1" uniqueCount="1">{shared_inner}</sst>')
    return buf.getvalue()


def xlsx_bytes(rows: list[list[str]]) -> bytes:
    """文本表 → xlsx 字节，走 sharedStrings（Excel 存中文表就是这样）。"""
    shared: list[str] = []
    body: list[str] = []
    for row_no, row in enumerate(rows, start=1):
        cells = []
        for column, value in enumerate(row):
            if not value:
                continue
            if value not in shared:
                shared.append(value)
            cells.append(f'<c r="{column_name(column)}{row_no}" t="s"><v>{shared.index(value)}</v></c>')
        body.append(f'<row r="{row_no}">{"".join(cells)}</row>')
    shared_inner = "".join(f'<si><t xml:space="preserve">{xml_escape(value)}</t></si>' for value in shared)
    return xlsx_package("".join(body), shared_inner)


def test_shared_strings_round_trip():
    raw = xlsx_bytes([["编号", "点检项"], ["001", "能看到WLAN"]])
    assert xlsx_mod.looks_like_xlsx(raw)
    assert xlsx_mod.sheet_rows(raw) == [["编号", "点检项"], ["001", "能看到WLAN"]]


def test_rich_text_runs_are_concatenated():
    """单元格里有半截加粗 → <si> 被拆成多个 <r><t>，只取第一个会把文案读断。"""
    sheet = '<row r="1"><c r="A1" t="s"><v>0</v></c></row>'
    shared = '<si><r><rPr><b/></rPr><t>页面</t></r><r><t>显示“WLAN”</t></r></si>'
    assert xlsx_mod.sheet_rows(xlsx_package(sheet, shared)) == [["页面显示“WLAN”"]]


def test_inline_and_plain_cells():
    sheet = ('<row r="1"><c r="A1" t="inlineStr"><is><t>直接写的</t></is></c>'
             '<c r="B1"><v>1.0</v></c>'
             '<c r="C1" t="b"><v>1</v></c>'
             '<c r="D1" t="str"><v>=A1 的结果</v></c></row>')
    assert xlsx_mod.sheet_rows(xlsx_package(sheet)) == [["直接写的", "1", "TRUE", "=A1 的结果"]]


def test_sparse_columns_keep_their_positions():
    """Excel 只存有内容的格子：C 列必须还落在下标 2，不然整表列映射会错位。"""
    sheet = '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="D1" t="s"><v>0</v></c></row>'
    assert xlsx_mod.sheet_rows(xlsx_package(sheet, '<si><t>值</t></si>')) == [["值", "", "", "值"]]


def test_not_a_zip_is_readable_error():
    with pytest.raises(xlsx_mod.XlsxError):
        xlsx_mod.sheet_rows(b"PK\x03\x04 followed by nothing zip-like")


def test_dtd_is_refused():
    """标准库解析器会展开内部实体，所以带 DTD 的 part 直接拒，不指望解析器兜。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("xl/workbook.xml",
                         '<?xml version="1.0"?><!DOCTYPE w [<!ENTITY x "y">]>'
                         '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"/>')
    with pytest.raises(xlsx_mod.XlsxError):
        xlsx_mod.sheet_rows(buf.getvalue())


def test_table_reads_xlsx_bytes_like_the_same_csv():
    rows = [["编号", "模块", "点检项", "预期结果", "断言类型", "断言目标"],
            ["001", "WLAN", "能看到WLAN", "页面显示“WLAN”", "exists", "WLAN"]]
    text = "\n".join(",".join(row) for row in rows) + "\n"
    from_csv, warn_csv = table_mod.requests_from_bytes(text.encode("utf-8"))
    from_xlsx, warn_xlsx = table_mod.requests_from_bytes(xlsx_bytes(rows))
    assert warn_xlsx == warn_csv
    assert [(item.request_id, item.title, item.expected_text, item.sidecar.target) for item in from_xlsx] == \
        [(item.request_id, item.title, item.expected_text, item.sidecar.target) for item in from_csv]


def test_renamed_xls_is_not_mistaken_for_a_table():
    """.xls 是另一套二进制，读不了就得说清楚，不能糊成一表空行。"""
    with pytest.raises((UnicodeDecodeError, xlsx_mod.XlsxError)):
        table_mod.requests_from_bytes(b"\xd0\xcf\x11\xe0\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00")


def test_a_third_party_produced_xlsx_reads_like_the_same_table():
    """`fixtures/pointcheck_real.xlsx` 是 openpyxl 产的，不是本包的 writer：
    合并大标题压在第一行、表头在第 2 行、单元格内有换行、后面还挂一个不该读的 sheet。"""
    requests, warnings = table_mod.requests_from_bytes((FIXTURES / "pointcheck_real.xlsx").read_bytes())
    assert len(requests) == 10
    assert any("表头在第 2 行" in item for item in warnings), warnings
    assert "\n" in requests[1].expected_text, "单元格内换行不能被读成两行"
    assert requests[-1].sidecar is None
    assert all("垃圾行" not in item.title for item in requests), "第二个 sheet 不能混进来"


def test_leading_zero_case_id_becomes_a_number():
    """Excel 把"001"存成数字 1 时只能拿回"1"——零依赖读法的边界，钉住而不是假装没有。"""
    requests, _ = table_mod.requests_from_bytes((FIXTURES / "pointcheck_real.xlsx").read_bytes())
    assert requests[0].request_id == "1"
    assert requests[0].row_no == 3  # 大标题占了第 1 行，表头在第 2 行
