"""复位自检：不接模型，只验"每行开始前都回到同一屏"。

跑法是 Munk 的那套（app_stop + app_start），落点由设备句柄的 `app_current()` 说。
包名是变量，不写在表里。

    python packages/agents/pointcheck-runner/scripts/check_reset.py --package com.android.settings --serial emulator-5554 --repeat 5
"""
from __future__ import annotations

import argparse
import sys
import time

import _bootstrap

_bootstrap.bootstrap_repo_paths()

from munk_device_android.device import AndroidDevice  # noqa: E402
from pointcheck.backend import DeviceBackend, DeviceError  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--package", required=True)
    parser.add_argument("--serial", default="")
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--settle", type=float, default=2.0)
    args = parser.parse_args()

    backend = DeviceBackend(package=args.package, device=AndroidDevice.connect(args.serial or None),
                            artifact_dir=_bootstrap.work_dir() / "out" / "reset_check")
    print(f"package = {args.package}")
    try:
        print(f"activity before = {backend.current_activity() or '（读不到）'}")
    except DeviceError as exc:
        print(f"activity before = 读取失败：{exc}")
        return 2

    landed = []
    for index in range(1, args.repeat + 1):
        backend.reset()
        backend.launch(args.package)
        time.sleep(args.settle)
        activity = backend.current_activity()
        texts = backend.frame().visible_texts()
        landed.append(activity)
        print(f"run {index}: focus={activity or '（读不到）'} 节点={len(texts)} 可见文字前8项={texts[:8]}")

    unique = sorted({item for item in landed if item})
    ok = len(unique) == 1
    print(f"\n结论：{'每次都回到同一屏 ' + unique[0] if ok else '落点不稳，实测为 ' + (', '.join(unique) or '（空）')}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
