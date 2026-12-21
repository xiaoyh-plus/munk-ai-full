"""一两句话 → 点检表的行：模型照着仓里现有的表写，读表的口径仍是 `pointcheck.table` 那一份。

为什么不做一条"自然语言 → plan"的直路：plan 的形状由表决定（`table_plan.to_case` 往 `source_metadata` 里写
entry / assert_type / assert_target，我们的执行器只认这一套），再来一条生成路径就是再来一份真相。这里只把话
变成**表**，剩下的一律走 P17 那条已经跑通的路（同一份 `parse_rows` 校验、同一个 `PlanImportService` 落库）。

参考表是运行时现读 `tables/*.csv` 的：用户自己加进 `tables/` 的表自动成为锚点，不把某张表抄死进代码。
"""
from __future__ import annotations

import csv
import io
import re
from pathlib import Path
from typing import Any

from pointcheck.check import ASSERTION_KINDS
from pointcheck.table import (
    CANONICAL_FIELDS,
    CANONICAL_HEADER,
    TableFormatError,
    csv_rows,
    locate_header,
)

# 每张参考表只取前几行：够模型学口径，又不至于每次生成都把整张表喂进去
EXAMPLE_TABLES = ("settings.csv", "点检表模板.csv")
ROWS_PER_EXAMPLE = 5
# 一次生成超过这个行数就报单价——跑一行约 4k token / 45 s，整表按行数乘
COST_HINT_ROWS = 12

FENCE = re.compile(r"^```[a-zA-Z]*\s*$")


def package_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _canonical_example(rows: list[list[str]]) -> list[list[str]]:
    """参考表按我们的列顺序重排再给模型看。

    各家表的列名是别名、顺序也不同（模板那份连「入口」列都没有），直接贴原文会教歪——
    锚点必须长成"要求模型输出的那个样子"。
    """
    try:
        header_at, index = locate_header(rows)
    except TableFormatError:
        return []

    def cell(row: list[str], name: str) -> str:
        position = index.get(name)
        return row[position].strip() if position is not None and position < len(row) else ""

    example = [list(CANONICAL_HEADER)]
    for row in rows[header_at + 1:]:
        values = {name: cell(row, name) for name in CANONICAL_FIELDS}
        if not any(values.values()):
            continue
        example.append([values[name] for name in CANONICAL_FIELDS])
    return example


def reference_tables(root: Path | None = None) -> list[tuple[str, list[list[str]]]]:
    """现读 `tables/` 里的表，取前几行做写法锚点；文件不在或读不出表头就少一份参考，不报错。"""
    tables_dir = Path(root) if root is not None else package_root() / "tables"
    examples: list[tuple[str, list[list[str]]]] = []
    for name in EXAMPLE_TABLES:
        path = tables_dir / name
        if not path.is_file():
            continue
        rows = _canonical_example(csv_rows(path.read_text(encoding="utf-8-sig")))
        if len(rows) > 1:
            examples.append((name, rows[:ROWS_PER_EXAMPLE + 1]))
    return examples


def rules_text() -> str:
    return "\n".join((
        f"每行 {len(CANONICAL_HEADER)} 格，顺序固定：{','.join(CANONICAL_HEADER)}",
        "只输出数据行：不要表头、不要解释、不要 markdown 代码围栏。",
        "逗号是列分隔符，格子里不许出现英文逗号；句子内部停顿用中文「，」或「；」。"
        "末尾空格子也要把逗号写满，少打一个逗号会让整行右移一格。",
        "编号用 001、002… 递增且不重复；一行只点检一件事。",
        "「入口」只在需求里明确给了 Android 动作名（android.settings.WIFI_SETTINGS）或 包名/.Activity 时才填；"
        "没给就留空，让执行器自己从首页导航过去。绝不编造一个入口，绝不写 shell 命令。",
        f"「预期结果」里把界面上会出现的原话用引号括起来（例如 页面显示“WLAN”），程序按引号里的字面去找；"
        "引号外不要写你的推测。",
        f"「断言类型」只在需要特定判法时填，取值限 {'/'.join(ASSERTION_KINDS)}；"
        "填了断言类型就必须填「断言目标」（页面上原样出现的那串字）。"
        "普通的「页面上有某个词」「不该出现某个词」可以留空，程序会自己从引号里提。",
        "排版、清晰、流畅这类主观项不要配任何断言：断言三格留空，在「提示」里写「主观行：落到模型判」。",
        "每行独立跑（跑之前会复位到起点），跨行的前后依赖不可靠；需要停在某一屏就在该行写清入口或步骤。",
        "不知道界面上到底是什么字就在「提示」里写「待人工确认」，不要编造界面文字。",
        "不确定需求要几屏时，按常见设置页给 6~12 行，宁少而准。",
    ))


def build_prompt(words: str, *, examples: list[tuple[str, list[list[str]]]] | None = None) -> tuple[str, str]:
    """(system, user)：规则只有一份，参考表现读。"""
    system = "\n".join((
        "你在为 Android App 写一张点检表。一张表 = 若干行，一行 = 一个点检项，之后由程序在真机/模拟器上逐行执行并判定。",
        rules_text(),
    ))
    blocks = []
    for name, rows in reference_tables() if examples is None else examples:
        blocks.append(f"表 {name}（前 {len(rows) - 1} 行数据，列顺序就是要求你输出的顺序）：\n{render_rows(rows)}")
    user = "\n\n".join(filter(None, (
        "【参考：本项目已在用的点检表，照这个口径写】" if blocks else "",
        "\n\n".join(blocks),
        "【这次的需求】",
        words.strip(),
    )))
    return system, user


def strip_fence(reply: str) -> str:
    lines = [line for line in (reply or "").splitlines() if not FENCE.match(line.strip())]
    return "\n".join(lines)


def rows_from_reply(reply: str) -> tuple[list[list[str]], list[str]]:
    """模型交回来的文本 → 数据行（不含表头）+ 生成层自己的警告。

    这里只判"像不像一行表"，列的语义（入口合不合法、断言类型认不认、编号重不重）交给 `parse_rows`，
    免得多出第二套校验。
    """
    warnings: list[str] = []
    rows: list[list[str]] = []
    for offset, row in enumerate(csv_rows(strip_fence(reply)), start=1):
        if not any(cell.strip() for cell in row):
            continue
        cells = [cell.strip() for cell in row]
        if not rows and cells[0] in CANONICAL_HEADER:
            warnings.append(f"模型输出的第 {offset} 行是表头，已丢弃（表头由我们自己补）")
            continue
        if len(cells) != len(CANONICAL_HEADER):
            warnings.append(f"模型输出的第 {offset} 行有 {len(cells)} 格，表头是 {len(CANONICAL_HEADER)} 格："
                            "多出的丢弃，缺的按空处理（导入时若整体左移会再点名一次）")
            cells = cells[:len(CANONICAL_HEADER)] + [""] * max(0, len(CANONICAL_HEADER) - len(cells))
        rows.append(cells)
    return rows, warnings


def render_rows(rows: list[list[str]]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerows(rows)
    return buffer.getvalue()


def to_csv(rows: list[list[str]]) -> str:
    """生成结果还原成一张表，页面可以原样下载回去手改。"""
    return render_rows([list(CANONICAL_HEADER), *rows])


def generate_rows(provider: Any, words: str, *, examples: list[tuple[str, list[list[str]]]] | None = None,
                  ) -> tuple[list[list[str]], list[str]]:
    """一次模型调用换一张表；调用本身的 token 由 provider 记账，路由负责说给人听。"""
    if not (words or "").strip():
        raise ValueError("没有收到需求：请给一两句要检查什么")
    system, user = build_prompt(words, examples=examples)
    reply = provider.chat(system=system, user_text=user)
    rows, warnings = rows_from_reply(reply)
    if not rows:
        raise ValueError(f"模型没吐出可用的行，响应开头：{(reply or '').strip()[:120]!r}")
    if len(rows) > COST_HINT_ROWS:
        warnings.append(f"生成了 {len(rows)} 行：按本机实测一行约 4k token / 45 s，整表按行数乘，"
                        "不想要的行删掉再导入")
    return rows, warnings
