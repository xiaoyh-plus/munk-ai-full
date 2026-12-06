"""把点检表 CSV 推成 Munk 的 plan，页面里就能像官方用例一样选中它跑。

不新写页面、也不新加接口：走 Munk 现成的 POST /v1/apps（没有就建）+ POST /v1/plans:import。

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
from pointcheck.table import load_requests


def to_case(request) -> dict:
    sidecar = getattr(request, "sidecar", None)
    metadata = {
        "page": request.page,
        "entry": request.entry,
        "row_no": str(request.row_no),
        "fingerprint": request.origin_fingerprint,
    }
    if sidecar is not None:
        metadata.update({"assert_type": sidecar.kind, "assert_target": sidecar.target,
                         "assert_expected": sidecar.expected})
    return {
        "case_id": request.request_id,
        "title": request.title,
        # Munk 要求 intent / runner_goal 非空；点检项标题本身就是这条 case 要做什么
        "intent": request.title,
        "runner_goal": request.procedure_text or request.title,
        "preconditions": [item for item in request.hints if item],
        "expected": [request.expected_text] if request.expected_text else [request.title],
        "procedure": [request.procedure_text] if request.procedure_text else [],
        "start_state": {"mode": "reset"},
        "source_metadata": {key: value for key, value in metadata.items() if value},
    }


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
    parser.add_argument("--csv", required=True)
    parser.add_argument("--app-id", required=True)
    parser.add_argument("--package", required=True, help="被测 App 的包名，复位时用它启动")
    parser.add_argument("--name", default="", help="plan 名字，默认取 CSV 文件名")
    parser.add_argument("--create-app", action="store_true")
    args = parser.parse_args()

    csv_path = Path(args.csv)
    requests, warnings = load_requests(csv_path, target_package=args.package)
    for warning in warnings:
        print(f"表里警告：{warning}")
    if not requests:
        raise SystemExit("CSV 里没有可用行，没东西可推")
    if args.create_app:
        ensure_app(args.app_id, args.package, args.name or args.app_id)

    plan = {"plan_id": csv_path.stem, "source": "pointcheck-csv", "version": "1",
            "cases": [to_case(item) for item in requests]}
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
