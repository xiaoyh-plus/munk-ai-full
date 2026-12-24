"""一两句话 → 一张点检表（CSV）。模型通道用 profile 里那份，参考表现读 `tables/`。

生成的是**表**不是 plan：表是这份工具的一等产物，落盘后按平时的路子导（页面「导入」或
`scripts/import_table_to_plan.py --csv <这张表>`），要改就改表再导——判定严格按表里原文，
所以别跳过这一步。

    python packages/agents/pointcheck-runner/scripts/gen_table_from_words.py "要点检 EMM 的 WLAN 与显示两页" --out tables/emm.csv
    MUNK_POINTCHECK_PROVIDER=script python .../gen_table_from_words.py "……"   # 0 token 先看 prompt 与形状
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import _bootstrap

_bootstrap.bootstrap_repo_paths()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="用一两句话生成一张点检表")
    parser.add_argument("words", help="一两句需求：要点检哪个 App 的哪些地方")
    parser.add_argument("--out", type=Path, default=None, help="把表写到这个路径（不写就只打印）")
    parser.add_argument("--show-prompt", action="store_true", help="只打 prompt，不发模型请求")
    args = parser.parse_args(argv)

    from pointcheck.nl_table import build_prompt, generate_rows, to_csv
    from pointcheck.table import CANONICAL_HEADER, parse_rows

    if args.show_prompt:
        system, user = build_prompt(args.words)
        print(f"--- system ---\n{system}\n--- user ---\n{user}")
        return 0

    from pointcheck.munk_runtime import build_provider
    from pointcheck.readiness_api import load_resolved

    try:
        provider, channel_notes = build_provider(load_resolved())
    except Exception as exc:  # noqa: BLE001
        raise SystemExit(f"模型通道不可用：{exc}\n（按 ENVIRONMENT 填 profile 的 config.yaml，"
                         "或先 MUNK_POINTCHECK_PROVIDER=script 试形状）") from exc
    for note in channel_notes:
        print(f"通道：{note}")

    try:
        rows, warnings = generate_rows(provider, args.words)
    except Exception as exc:  # noqa: BLE001
        raise SystemExit(f"生成失败：{exc}") from exc

    requests, parse_warnings = parse_rows([list(CANONICAL_HEADER), *rows])
    for warning in [*warnings, *parse_warnings]:
        print(f"警告：{warning}")
    print(f"\n生成 {len(rows)} 行，能判定 {len(requests)} 行：")
    for request in requests:
        sidecar = getattr(request, "sidecar", None)
        print(f"  {request.request_id}  {request.title}｜跨 App {request.entry or '（无，从首页导航）'}｜"
              f"预期 {request.expected_text}｜判法 {sidecar.kind if sidecar else '引号提取/模型'}")
    usage = getattr(provider, "usage", None) or {}
    print(f"\n本次生成：请求 {getattr(provider, 'calls', 0)} 次"
          + (f"，token in={usage.get('input_tokens', 0)} out={usage.get('output_tokens', 0)}" if usage else ""))

    csv_text = to_csv(rows)
    if args.out:
        path = Path(args.out)
        if path.exists():
            raise SystemExit(f"{path} 已存在，不覆盖（换名或自己删）")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(csv_text, encoding="utf-8-sig", newline="")
        print(f"表已写到：{path}")
        print(f"下一步：python packages/agents/pointcheck-runner/scripts/import_table_to_plan.py "
              f"--csv {path} --app-id <app_id> --package <包名>")
    else:
        print("\n（没给 --out，表只打印不落盘。列顺序：{0}）".format(",".join(CANONICAL_HEADER)))
    return 0 if requests else 1


if __name__ == "__main__":
    sys.exit(main())
