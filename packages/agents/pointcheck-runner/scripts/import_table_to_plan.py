"""把点检表（.csv 或 .xlsx）推成 Munk 的 plan，页面里就能像官方用例一样选中它跑。

命令行这条和页面里那条「导入」（`POST /v1/pointcheck/plans:import-table`）共用
`pointcheck.table_plan`，产同一个 raw_plan，落库都走上游 `PlanImportService`。

start_state.page_id 故意留空：Munk 见到 page_id 会去试它自己的页面导航器（我们没有注册），
而"怎么走到那一屏"本来就是我们执行链要做的判断，复位+入口由 runner 侧负责。
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

import _bootstrap

bootstrap_repo_paths = _bootstrap.bootstrap_repo_paths
from pointcheck.table import TableFormatError, requests_from_bytes
from pointcheck.table_plan import raw_plan_from


def call(base: str, path: str, payload: dict) -> dict:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(f"{base.rstrip('/')}{path}", data=body,
                                     headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:400]
        raise SystemExit(f"{path} 返回 HTTP {exc.code}：{detail}") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise SystemExit(f"连不上 {base}（服务起了吗？python packages/agents/pointcheck-runner/scripts/serve_munk_api.py）：{exc}") from exc


def ensure_app(app_id: str, package: str, app_name: str) -> None:
    """直接在磁盘登记 App，不走 POST /v1/apps。

    那条接口建 App 时必定跑一次知识嵌入（app_assets/service.py:111），而 embedding 模型
    没随 clone 下载 → 422；从页面新建 App 也会撞同一个，不是我们绕的。
    """
    bootstrap_repo_paths()
    from munk.app_assets.models import AppProfile
    from munk.app_assets.storage import AppRegistry

    registry = AppRegistry()
    normalized = AppRegistry.normalize_app_id(app_id)
    if registry.exists(normalized):
        current = registry.load(normalized).android.package_name if registry.load(normalized).android else "?"
        print(f"App 已存在：{normalized}（沿用，包名 {current}）")
        return
    registry.save(AppProfile(app_id=normalized, app_name=app_name, platform="android",
                             android={"package_name": package}))
    registry.save_introduction(normalized, f"点检表导入用 App（包名 {package}）。")
    print(f"已登记 App：{normalized}（{package}）→ {registry.apps_dir}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:16888")
    parser.add_argument("--csv", required=True, help="点检表路径，.csv 或 .xlsx 都吃")
    parser.add_argument("--app-id", required=True)
    parser.add_argument("--package", required=True, help="被测 App 的包名，复位时用它启动")
    parser.add_argument("--name", default="", help="plan 名字，默认取 CSV 文件名")
    parser.add_argument("--create-app", action="store_true")
    args = parser.parse_args()

    csv_path = Path(args.csv)
    try:
        requests, warnings = requests_from_bytes(csv_path.read_bytes(), target_package=args.package)
    except TableFormatError as exc:
        raise SystemExit(f"{csv_path.name}：{exc}") from exc
    for warning in warnings:
        print(f"表里警告：{warning}")
    if not requests:
        raise SystemExit("表里没有可用行，没东西可推")
    if args.create_app:
        ensure_app(args.app_id, args.package, args.name or args.app_id)

    plan = raw_plan_from(requests, plan_id=csv_path.stem)
    result = call(args.base, "/v1/plans:import", {
        "app_id": args.app_id,
        "name": args.name or f"{csv_path.stem} 点检",
        "file_name": csv_path.name,
        "raw_plan": plan,
    })
    data = result.get("data") or {}
    print(f"已导入 {len(requests)} 条 case → plan_id={data.get('plan_id') or data.get('plan', {}).get('plan_id')}")
    print("打开 http://127.0.0.1:16888 选中这个 plan 就能跑")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
