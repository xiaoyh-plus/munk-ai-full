"""Run one pointcheck case through Munk's CLI and report verdict + token cost.

Per-row budget comes from the table itself (LOCAL_PATCHES P1); the child's Chinese
output needs UTF-8 on a GBK console.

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


def adb(serial: str | None, *args: str) -> str:
    cmd = ["adb"] + (["-s", serial] if serial else []) + ["shell"] + list(args)
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace").stdout


def reset_device(serial: str | None, package: str | None, activity: str | None) -> str:
    """Munk's own reset is force-stop + app_start(package), and AppTarget.activity_name is
    never read on the launch path, so an OEM Settings page restore cannot be pinned there."""
    adb(serial, "input", "keyevent", "KEYCODE_HOME")
    if not package:
        return ""
    adb(serial, "am", "force-stop", package)
    if activity:
        # Quoted because the device-side shell would otherwise expand a "$" in the
        # activity name (Settings uses nested classes like .Settings$DisplaySettingsActivity).
        component = f"'{package}/{activity}'"
        adb(serial, "am", "start", "-n", component, "--activity-clear-task")
    else:
        adb(serial, "monkey", "-p", package, "-c", "android.intent.category.LAUNCHER", "1")
    time.sleep(2.0)
    windows = adb(serial, "dumpsys", "window")
    return next((line.strip() for line in windows.splitlines() if "mCurrentFocus" in line), "no focus")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--app-id", required=True)
    parser.add_argument("--plan-id", required=True)
    parser.add_argument("--case-id", required=True)
    parser.add_argument("--platform", default="android")
    parser.add_argument("--serial", default=os.environ.get("POINTCHECK_SERIAL"))
    parser.add_argument("--package", default=None)
    parser.add_argument("--entry-activity", default=os.environ.get("POINTCHECK_ENTRY_ACTIVITY"))
    parser.add_argument("--no-reset", action="store_true")
    parser.add_argument("--assets-root", type=Path, default=REPO / ".munk" / "assets")
    parser.add_argument("--max-steps", type=int, default=None)
    parser.add_argument("--max-seconds", type=float, default=None)
    args = parser.parse_args()

    table_budget = read_case_budget(args.assets_root, args.app_id, args.plan_id, args.case_id)
    if table_budget:
        # P1 makes the row's own budget authoritative, so the flags below only serve
        # rows that declare nothing.
        if args.max_steps is not None or args.max_seconds is not None:
            print("note: --max-steps/--max-seconds ignored, this row declares budget in the table")
        args.max_steps = args.max_seconds = None
        budget_source = f"table {table_budget}"
    else:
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
    if not args.no_reset:
        print(f"focus after reset: {reset_device(args.serial, args.package, args.entry_activity)}")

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
