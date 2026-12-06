"""复位自检：不接模型，只验"每行开始前焦点是否落在被测应用的入口"。

包名是变量（--package 或 munk 的 app.yaml），入口 activity 从包里问出来，不写在表里。

    python packages/agents/pointcheck-runner/scripts/check_reset.py --package com.android.settings --serial HA2B8YAL --repeat 5
"""
from __future__ import annotations

import argparse
import re
import sys
import time

import _bootstrap
from pointcheck.backend import AdbBackend, DeviceError


def resolve_launcher(backend: AdbBackend, package: str) -> str:
    out = str(backend._run(["shell", "cmd", "package", "resolve-activity", "--brief",
                            "-c", "android.intent.category.LAUNCHER", package]))
    match = re.search(rf"{re.escape(package)}/[\w.$]+", out)
    return match.group(0) if match else ""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--package", required=True)
    parser.add_argument("--serial", default="")
    parser.add_argument("--adb-path", dest="adb_path", default="adb")
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--settle", type=float, default=2.0)
    parser.add_argument("--no-force-stop", dest="force_stop", action="store_false", default=True)
    args = parser.parse_args()

    backend = AdbBackend(package=args.package, serial=args.serial, adb_path=args.adb_path,
                         artifact_dir=_bootstrap.work_dir() / "out" / "reset_check")
    entry = resolve_launcher(backend, args.package)
    print(f"package          = {args.package}")
    print(f"launcher (derived) = {entry or '（问不出来）'}")
    try:
        print(f"activity before  = {backend.current_activity() or '（读不到）'}")
    except DeviceError as exc:
        print(f"activity before  = 读取失败：{exc}")
        return 2

    landed = []
    for index in range(1, args.repeat + 1):
        if args.force_stop:
            backend.reset()
        backend.launch(args.package)
        time.sleep(args.settle)
        activity = backend.current_activity()
        texts = backend.frame().visible_texts()
        landed.append(activity)
        print(f"run {index}: focus={activity or '（读不到）'} 节点={len(texts)} 可见文字前8项={texts[:8]}")

    ok = bool(entry) and all(item == entry for item in landed)
    print(f"\n结论：{'每次都落在入口 activity' if ok else f'没落到入口，实测为 {sorted(set(landed)) or "空"}'}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
