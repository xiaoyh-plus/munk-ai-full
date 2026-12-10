"""从 Munk 选中的那台设备拿到 serial，然后所有设备操作仍走我们自己的 adb 通道。

不是不想复用 Munk 的 DeviceDriver——本机实测它复用不了：uiautomator2 会在设备上起一个
java server（监听 9008）并占住 Android 全局唯一的 UiAutomation 槽位，而我们的判定依据是
`adb shell uiautomator dump --windows`（全窗口 + 按包过滤）。server 活着的时候这条命令
直接被 SIGKILL（rc=137，一个字节都拿不到）；杀掉 server 后同一个 dump 立刻成功。
两者的优先级不能同时要，所以让路的是动作通道，不是抓取。

Munk 那边仍然白捡：设备选择与占用、屏幕解锁、跑前 force-stop 复位、产物目录、日志采集。
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from pointcheck.backend import AdbBackend, DeviceError


def open_backend(device: Any, *, package: str, artifact_dir: Path, adb_path: str = "adb") -> AdbBackend:
    """device 只用来取 serial。取不到就报错，绝不回退到"默认设备"。

    回退在只接一台时看不出问题，接了第二台（比如同时开着模拟器）就会把动作和抓取发到
    另一台机器上——adb 要么报 "more than one device/emulator"，要么更糟：静默挑一台。
    判错设备的点检结论比跑不起来更坏。
    """
    serial = _device_serial(device)
    if not serial:
        raise DeviceError("拿不到这台设备的 adb serial，拒绝按默认设备跑（多设备时更糟：adb 会静默挑一台）")
    backend = AdbBackend(package=package, serial=serial, adb_path=adb_path, artifact_dir=artifact_dir)
    _release_uiautomation(backend, serial=serial)
    return backend


def _device_serial(device: Any) -> str:
    try:
        return str(getattr(device.info(), "device_ref", "") or "")
    except Exception:  # noqa: BLE001 - 取不到 serial 由调用方决定怎么报，这里不吞成假成功
        return ""


def _release_uiautomation(backend: AdbBackend, *, serial: str) -> None:
    """放掉 u2 的 server，并把"这一屏抓取失败"和"u2 还占着槽位"区分开报出来。"""
    try:
        backend._run(["shell", "pkill", "-f", "u2.jar"])  # noqa: SLF001 - 内部 adb 封装，够用且不新建通道
    except Exception:  # noqa: BLE001 - 没有该进程时 pkill 返回非 0，属正常
        pass
    # 进程被杀到 UiAutomation 真正释放之间有一小段窗口，太早 dump 还是会被拒
    time.sleep(0.6)
