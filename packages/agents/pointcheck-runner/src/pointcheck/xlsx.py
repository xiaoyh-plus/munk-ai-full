"""xlsx 读取：只用标准库把 .xlsx 拆成行列表。

选这条而不是 openpyxl，是因为点检表只有文本：要走的是 zip 容器 +
sharedStrings / inlineStr / 公式缓存值 / 布尔，一共四类取值，百来行就够；
换来的是本包继续保持零三方依赖（换机器 `setup.sh` 不用多装东西）。

明确不做的事：
- 日期/数字样式不还原。Excel 把"001"存成数字就只剩"1"，日期只剩序列号——
  点检表没有日期列，编号只剩"1"也不影响当 case_id 用。
- 不支持 .xls（97-2003 二进制），那是另一个格式。Excel/WPS 另存为 .xlsx 即可。
"""
from __future__ import annotations

import io
import re
import zipfile
from xml.etree import ElementTree as ET

MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"

XLSX_MAGIC = b"PK\x03\x04"
# 点检表是几十行文本，正常 part 只有几十 KB；这两个上限只为兜住"误传了个别的压缩包"
MAX_PARTS = 512
MAX_PART_BYTES = 16 * 1024 * 1024


class XlsxError(ValueError):
    """不是能读的 xlsx（不是 zip、缺关键 part、或者带 DTD）。"""


def looks_like_xlsx(raw: bytes) -> bool:
    return raw[:4] == XLSX_MAGIC


def _tag(name: str) -> str:
    return f"{{{MAIN_NS}}}{name}"


def _text_runs(element: ET.Element) -> str:
    """<si> 里可能是 <t>，也可能被富文本拆成若干 <r><t>——拼起来才是单元格的值。"""
    return "".join(node.text or "" for node in element.iter(_tag("t")))


def _read_part(archive: zipfile.ZipFile, name: str) -> bytes:
    if name not in archive.namelist():
        raise XlsxError(f"xlsx 里缺少 {name}")
    if len(archive.namelist()) > MAX_PARTS:
        raise XlsxError(f"xlsx 里文件数超过 {MAX_PARTS}，不像点检表")
    if archive.getinfo(name).file_size > MAX_PART_BYTES:
        raise XlsxError(f"{name} 解压后超过 {MAX_PART_BYTES // 1024 // 1024} MB，不像点检表")
    # 头里写的 size 可以撒谎，所以真读的时候再按上限截一次
    with archive.open(name) as handle:
        raw = handle.read(MAX_PART_BYTES + 1)
    if len(raw) > MAX_PART_BYTES:
        raise XlsxError(f"{name} 解压后超过 {MAX_PART_BYTES // 1024 // 1024} MB，不像点检表")
    # ElementTree 会展开内部实体，标准库没有关掉它的开关；OOXML 里本来就不该出现 DTD/实体声明，
    # 所以看到就当 zip 炸弹拒掉，而不是指望解析器兜住
    lowered = raw.lower()
    if b"<!doctype" in lowered or b"<!entity" in lowered:
        raise XlsxError(f"{name} 里带 DTD/实体声明，拒绝解析")
    return raw


def _parse_part(archive: zipfile.ZipFile, name: str) -> ET.Element:
    try:
        return ET.fromstring(_read_part(archive, name))
    except ET.ParseError as exc:
        raise XlsxError(f"{name} 不是合法 XML：{exc}") from exc


def _column_index(ref: str) -> int:
    letters = re.match(r"[A-Za-z]+", ref or "")
    if not letters:
        return -1
    index = 0
    for char in letters.group(0).upper():
        index = index * 26 + (ord(char) - 64)
    return index - 1


def _shared_strings(archive: zipfile.ZipFile) -> list[str]:
    if "xl/sharedStrings.xml" not in archive.namelist():
        return []
    root = _parse_part(archive, "xl/sharedStrings.xml")
    return [_text_runs(item) for item in root.findall(_tag("si"))]


def _first_sheet_target(archive: zipfile.ZipFile, root: ET.Element) -> tuple[str, str, list[str]]:
    sheets = root.iter(_tag("sheet"))
    first = next(sheets, None)
    if first is None:
        raise XlsxError("xlsx 里没有任何工作表")
    names = [first.get("name") or "Sheet1"]
    names.extend(sheet.get("name") or "Sheet" for sheet in sheets)
    rels = _parse_part(archive, "xl/_rels/workbook.xml.rels")
    targets = {rel.get("Id"): rel.get("Target") for rel in rels}
    rid = first.get(f"{{{REL_NS}}}id")
    target = targets.get(rid)
    if not target:
        raise XlsxError(f"工作表「{names[0]}」找不到对应的数据文件")
    path = target.lstrip("/") if target.startswith("/") else f"xl/{target.lstrip('./')}"
    return path, names[0] or "Sheet1", names


def _number_to_text(value: str) -> str:
    return re.sub(r"\.0+$", "", value)


def _cell_text(cell: ET.Element, shared: list[str]) -> str:
    kind = cell.get("t") or "n"
    if kind == "inlineStr":
        return _text_runs(cell)
    value = cell.find(_tag("v"))
    raw = (value.text or "") if value is not None else ""
    if kind == "s":
        try:
            return shared[int(raw)]
        except (ValueError, IndexError):
            return ""
    if kind == "b":
        return "TRUE" if raw == "1" else "FALSE"
    if kind == "n":
        return _number_to_text(raw)
    return raw


def sheet_rows(raw: bytes) -> list[list[str]]:
    """第一个工作表 → 行列表（空行保留，位置就是表里的位置）。"""
    try:
        archive = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile as exc:
        raise XlsxError("这个 .xlsx 不是合法的 zip 容器，重新另存一次") from exc

    with archive:
        shared = _shared_strings(archive)
        workbook = _parse_part(archive, "xl/workbook.xml")
        sheet_path, _, _ = _first_sheet_target(archive, workbook)
        root = _parse_part(archive, sheet_path)
        data = root.find(_tag("sheetData"))
        rows: list[list[str]] = []
        if data is None:
            return []
        for row in data.findall(_tag("row")):
            cells: dict[int, str] = {}
            position = -1
            for cell in row.findall(_tag("c")):
                position = _column_index(cell.get("r", "")) if cell.get("r") else position + 1
                if position < 0:
                    continue
                cells[position] = _cell_text(cell, shared)
            width = max(cells, default=-1) + 1
            rows.append([cells.get(index, "") for index in range(width)])
    return rows
