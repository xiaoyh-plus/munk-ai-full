"""Run one pointcheck case through Munk's CLI and report verdict + token cost.

Cap precedence: the row's own `budget` > `--max-steps` (it reaches us through Munk's
runtime params) > profile config > the runner default. `--max-seconds` has no consumer on
our side. The child's Chinese output needs UTF-8 on a GBK console.

    python packages/agents/pointcheck-runner/scripts/run_case.py --app-id android-settings --plan-id smoke --case-id 001
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import _bootstrap

REPO = _bootstrap.repo_root()
LOG_DIR = _bootstrap.work_dir() / "logs"

USAGE_FIELDS = ("input_tokens", "output_tokens", "cached_input_tokens")


def repo_pythonpath() -> str:
    paths = [str(REPO / "src")]
    paths += [str(Path(p)) for p in glob.glob(str(REPO / "packages" / "*" / "*" / "src"))]
    return ";".join(p for p in paths if Path(p).is_dir())


def read_case_budget(assets_root: Path, app_id: str, plan_id: str, case_id: str) -> dict[str, float]:
    plan_path = assets_root / "plans" / app_id / f"{plan_id}.json"
    if not plan_path.exists():
        return {}
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    for case in plan.get("cases", []):
        if str(case.get("case_id")) != case_id:
            continue
        budget = case.get("budget") or {}
        return {k: v for k, v in budget.items() if k in ("max_steps", "max_seconds") and v}
    return {}


def collect_usage(run_dir: Path) -> dict[str, dict[str, float]]:
    def sum_usage(node: object, bucket: dict[str, float]) -> None:
        if isinstance(node, dict):
            if "input_tokens" in node:
                bucket["requests"] += 1
                for field in USAGE_FIELDS:
                    bucket[field] += node.get(field, 0) or 0
            for value in node.values():
                sum_usage(value, bucket)
        elif isinstance(node, list):
            for value in node:
                sum_usage(value, bucket)

    totals: dict[str, dict[str, float]] = {}
    for transcript, label in (("llm_transcript.jsonl", "runner"), ("judge_llm_transcript.jsonl", "judge")):
        path = run_dir / transcript
        if not path.exists():
            continue
        bucket = {field: 0.0 for field in USAGE_FIELDS}
        bucket["requests"] = 0.0
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue
            sum_usage(payload, bucket)
        totals[label] = bucket
    return totals


RUN_DIR_RE = re.compile(r"^run_dir=(.+)$", re.MULTILINE)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--app-id", required=True)
    parser.add_argument("--plan-id", required=True)
    parser.add_argument("--case-id", required=True)
    parser.add_argument("--platform", default="android")
    parser.add_argument("--serial", default=os.environ.get("POINTCHECK_SERIAL"))
    parser.add_argument("--package", default=None)
    parser.add_argument("--assets-root", type=Path, default=REPO / ".munk" / "assets")
    parser.add_argument("--max-steps", type=int, default=None)
    parser.add_argument("--max-seconds", type=float, default=None)
    args = parser.parse_args()

    table_budget = read_case_budget(args.assets_root, args.app_id, args.plan_id, args.case_id)
    # 行里写了 budget 就以它为准：pointcheck runtime 先读 case.budget，读不到才看宿主交出来的 runtime 参数。
    if table_budget:
        args.max_steps = args.max_seconds = None
        budget_source = f"table {table_budget}"
    else:
        # 没写的行，这两个 flag 走 request.runtime_overrides 进 runtime 参数（P1），
        # 但只有 max_steps 有消费者，秒数落不回任何东西。
        budget_source = f"flags max_steps={args.max_steps} max_seconds={args.max_seconds} (else config)"

    env = {**os.environ, "PYTHONPATH": repo_pythonpath(), "PYTHONIOENCODING": "utf-8"}
    cmd = [
        sys.executable,
        "-m",
        "munk.cli",
        "run",
        "case",
        "--app-id",
        args.app_id,
        "--plan-id",
        args.plan_id,
        "--case-id",
        args.case_id,
        "--platform",
        args.platform,
        "--assets-root",
        str(args.assets_root),
    ]
    if args.serial:
        cmd += ["--serial", args.serial]
    if args.package:
        cmd += ["--package", args.package]
    if args.max_steps is not None:
        cmd += ["--max-steps", str(int(args.max_steps))]
    if args.max_seconds is not None:
        cmd += ["--max-seconds", str(float(args.max_seconds))]

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    log_path = LOG_DIR / f"{args.app_id}_{args.plan_id}_{args.case_id}_{stamp}.log"
    print(f"budget: {budget_source}")
    print(f"log: {log_path}")

    started = time.time()
    with log_path.open("w", encoding="utf-8") as log_file:
        proc = subprocess.run(cmd, cwd=REPO, env=env, text=True, encoding="utf-8", errors="replace",
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        log_file.write(proc.stdout)
    sys.stdout.write(re.sub(r"\nstep=\d+ (started|elements=\d+)", "", proc.stdout))

    run_dir_match = RUN_DIR_RE.search(proc.stdout)
    fields = {}
    for line in proc.stdout.splitlines():
        if "=" in line and re.match(r"^(operation_id|operation_status|verdict|execution_status|stop_reason|run_dir)=", line.strip()):
            key, _, value = line.strip().partition("=")
            fields[key] = value

    print(f"\n--- case {args.case_id} ---")
    print(f"verdict         = {fields.get('verdict')}")
    print(f"execution       = {fields.get('execution_status')} / {fields.get('stop_reason')}")
    print(f"wall_sec        = {time.time() - started:.1f}")
    if run_dir_match:
        run_dir = Path(run_dir_match.group(1).strip())
        usage = collect_usage(run_dir)
        for label, stats in usage.items():
            print(f"{label:14s} = requests={stats['requests']:.0f} in={stats['input_tokens']:.0f} "
                  f"out={stats['output_tokens']:.0f} cached_in={stats['cached_input_tokens']:.0f}")
        print(f"run_dir         = {run_dir}")
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
