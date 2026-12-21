"""点检表读取：CSV / xlsx 进，Request 出。

一行 = 一个点检项。列名走别名表，人手写的表叫法不统一也能读；
表头不在第一行（上面压着一行大标题）也能找到——找不到就直接拒，
不导出一串"第 2 行 / 第 3 行"的空壳 plan。
"目标页"只用来决定执行顺序和能不能复用上一次的屏，不参与判定。
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
from pathlib import Path

from pointcheck.check import Assertion
from pointcheck.model import Request
from pointcheck.xlsx import looks_like_xlsx, sheet_rows

COLUMN_ALIASES = {
    "case_id": ("编号", "用例编号", "case_id", "id"),
    "module": ("模块", "所属模块", "module"),
    "title": ("点检项", "检查项", "用例标题", "title"),
    "procedure": ("操作步骤", "步骤", "操作", "procedure", "steps"),
    "expected": ("预期结果", "预期", "expected"),
    "assert_type": ("断言类型", "判定方式", "assert_type"),
    "target": ("断言目标", "定位", "target"),
    "expected_value": ("期望值", "期望", "expected_value"),
    "hint": ("提示", "位置提示", "备注", "hint", "note"),
    "page": ("目标页", "所在页", "页面", "page"),
    "entry": ("入口", "入口意图", "entry", "entry_intent"),
}

CANONICAL_HEADER = ("编号", "模块", "目标页", "入口", "点检项", "操作步骤", "预期结果", "断言类型", "断言目标", "期望值", "提示")
# CANONICAL_HEADER 的字段名写法（离线套件钉住两者一一对应）
CANONICAL_FIELDS = ("case_id", "module", "page", "entry", "title", "procedure", "expected",
                    "assert_type", "target", "expected_value", "hint")

# 入口只许是动作名（android.settings.DISPLAY_SETTINGS）或组件名（包名/.Activity），不进 shell
ENTRY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.]{1,119}(?:/\.?[A-Za-z][A-Za-z0-9_.$]{0,119})?$")


def fingerprint(row: dict[str, str]) -> str:
    raw = json_dumpable(row)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]


def json_dumpable(row: dict[str, str]) -> str:
    import json
    return json.dumps({key: (row.get(key) or "").strip() for key in ("case_id", "title", "expected")},
                      ensure_ascii=False, sort_keys=True)


# 中文 Windows 上 Excel「另存为 CSV」交出来的是 ANSI(GBK)、不带 BOM：只按 UTF-8 读不会抛错，
# 只会把整表读成乱码然后按"没有预期结果列"糊弄过去，所以先试 UTF-8、再退 GBK。
TABLE_ENCODINGS = ("utf-8-sig", "gbk")

# 只在表的头几行里找表头：再多就说明这不像一张点检表
HEADER_SCAN_ROWS = 10
# 整表行数到这个量级就提醒一次单价，不是拦人——跑不跑由人定
COST_WARNING_ROWS = 50

FIELD_LABELS = {field_name: aliases[0] for field_name, aliases in COLUMN_ALIASES.items()}


class TableFormatError(ValueError):
    """表头认不出来。这种情况导进去的一定是个空壳 plan，所以直接拒。"""


def decode_table(raw: bytes) -> str:
    for encoding in TABLE_ENCODINGS:
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise UnicodeDecodeError(TABLE_ENCODINGS[-1], raw, 0, len(raw), "既不是 UTF-8 也不是 GBK")


def csv_rows(text: str) -> list[list[str]]:
    # 空行原样留着：行号要和表里对得上，否则警告里说的"第 7 行"人找不到
    return list(csv.reader(io.StringIO(text, newline="")))


def load_requests(path: Path, *, target_package: str = "") -> tuple[list[Request], list[str]]:
    return requests_from_bytes(Path(path).read_bytes(), target_package=target_package)


def requests_from_bytes(raw: bytes, *, target_package: str = "") -> tuple[list[Request], list[str]]:
    """字节进（页面上传只有字节，没有路径），Request 出。.xlsx 靠 zip 头认，不看扩展名。"""
    if looks_like_xlsx(raw):
        rows = sheet_rows(raw)
    else:
        rows = csv_rows(decode_table(raw))
    return parse_rows(rows, target_package=target_package)


def parse_requests(text: str, *, target_package: str = "") -> tuple[list[Request], list[str]]:
    return parse_rows(csv_rows(text), target_package=target_package)


def header_index(row: list[str]) -> dict[str, int]:
    names = [name.strip().lower() for name in row]
    index: dict[str, int] = {}
    for field_name, aliases in COLUMN_ALIASES.items():
        for alias in aliases:
            if alias.lower() in names:
                index[field_name] = names.index(alias.lower())
                break
    return index


def locate_header(rows: list[list[str]]) -> tuple[int, dict[str, int]]:
    """表头不一定在第一行：Excel 表常在头上压一行合并单元格的大标题。"""
    for offset, row in enumerate(rows[:HEADER_SCAN_ROWS]):
        index = header_index(row)
        if "title" in index or "expected" in index:
            return offset, index
    readable = "、".join(alias for aliases in COLUMN_ALIASES.values() for alias in aliases[:1])
    raise TableFormatError(
        f"前 {HEADER_SCAN_ROWS} 行里没找到表头：至少要有「点检项」或「预期结果」这一列。认得的列名：{readable}")


def parse_rows(rows: list[list[str]], *, target_package: str = "") -> tuple[list[Request], list[str]]:
    if not any(any(cell.strip() for cell in row) for row in rows):
        return [], ["表是空的"]

    header_at, index = locate_header(rows)
    warnings: list[str] = []
    if header_at:
        warnings.append(f"表头在第 {header_at + 1} 行，之前 {header_at} 行按标题跳过")
    if "expected" not in index:
        warnings.append("表里没有“预期结果”列：这些行只能靠模型判或留人工，报告不会出现本地判定的绿")
    if "title" not in index:
        warnings.append("表里没有“点检项”列：用行号当标题")

    def cell(row: list[str], name: str) -> str:
        position = index.get(name)
        if position is None or position >= len(row):
            return ""
        return row[position].strip()

    requests: list[Request] = []
    seen_ids: dict[str, int] = {}
    for offset, row in enumerate(rows[header_at + 1:], start=header_at + 2):
        values = {name: cell(row, name) for name in COLUMN_ALIASES}
        if not any(values.values()):
            continue  # 表里删过内容但没删干净的残留行
        if not values["title"] and not values["expected"]:
            filled = "、".join(FIELD_LABELS[name] for name, value in values.items() if value)
            warnings.append(f"第 {offset} 行既无点检项也无预期结果，没有可判定的东西，未导入（该行只有{filled}）")
            continue
        if "title" in index and not values["title"]:
            warnings.append(f"第 {offset} 行点检项是空的：报告里这一条只能叫「第 {offset} 行」，判官看到的也是它")

        kind = values["assert_type"].lower()
        sidecar = None
        entry = values["entry"]
        if entry and not ENTRY_RE.match(entry):
            warnings.append(f"第 {offset} 行入口写法不合法（只认动作名或 包名/组件名），该行改回按包名启动：{entry[:40]}")
            entry = ""
        if kind:
            from pointcheck.check import ASSERTION_KINDS
            if kind not in ASSERTION_KINDS:
                warnings.append(f"第 {offset} 行断言类型不认识：{kind}（该行改为提取或模型判）")
            else:
                sidecar = Assertion(kind=kind, target=values["target"], expected=values["expected_value"])
        elif values["expected_value"]:
            # 期望值只有配上断言类型才有人读；孤零零一格最常见的来历是这行少打一个逗号，右边的列整体左移
            warnings.append(
                f"第 {offset} 行填了「{FIELD_LABELS['expected_value']}」却没有「{FIELD_LABELS['assert_type']}」："
                "这一格不会参与判定，检查该行是不是比表头少一列（内容整体左移了一格）")
        case_id = values["case_id"] or f"R{offset:03d}"
        if duplicate := seen_ids.get(case_id):
            warnings.append(
                f"第 {offset} 行编号与第 {duplicate} 行重复（{case_id}）：上游会把后者改名成 case-<uuid>，报告里就对不上表了")
        else:
            seen_ids[case_id] = offset
        requests.append(Request(
            request_id=case_id,
            title=values["title"] or f"第 {offset} 行",
            expected_text=values["expected"],
            procedure_text=values["procedure"],
            target_package=target_package,
            hints=[value for value in (values["module"], values["hint"]) if value],
            row_no=offset,
            origin_fingerprint=fingerprint(values),
            # 分组键：优先用显式的"目标页"，没写就退回"模块"。猜错的代价只是多跑一次复位，不影响判定。
            page=values["page"] or values["module"],
            entry=entry,
        ))
        requests[-1].sidecar = sidecar  # type: ignore[attr-defined]

    if len(requests) >= COST_WARNING_ROWS:
        warnings.append(f"这张表 {len(requests)} 行：按 12-18 实测，judge 单行约 4k token / 23s（tool_budget=0），整表按行数乘")
    return requests, warnings


def write_template(path: Path) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    rows = [
        ["001", "首页", "首页", "", "首页能看到“扫一扫”入口", "启动App;进入首页", "首页显示“扫一扫”", "", "", "", "示例行，可删"],
        ["002", "设置", "设置", "", "推送开关默认打开", "我的 > 设置", "推送开关处于打开状态", "", "", "", ""],
        ["003", "设置", "设置", "", "列表项数量", "我的 > 设置", "设置页至少 5 条", "", "", "", ""],
        ["004", "首页", "首页", "", "图标显示正常", "启动App", "图标清晰无错位，显示正常", "", "", "", "主观行：预期只能模型判"],
        ["005", "显示", "显示", "android.settings.DISPLAY_SETTINGS", "显示页能调亮度", "（入口直达，不用从首页导航）",
         "页面显示“亮度”", "exists", "亮度", "", "入口列示例：ROM 从首页进不去这一屏时才写"],
    ]
    with Path(path).open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(CANONICAL_HEADER)
        writer.writerows(rows)
