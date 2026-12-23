"""接第二台设备（模拟器）之后才暴露的洞：serial 取不到时绝不能回退到默认设备。"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from pointcheck.backend import DeviceError
from pointcheck.munk_backend import open_backend


def test_serial_is_taken_from_the_selected_device_handle(tmp_path):
    device = SimpleNamespace(info=lambda: SimpleNamespace(device_ref="emulator-5554"))
    opened = open_backend(device, package="com.x", artifact_dir=tmp_path, adb_path=str(tmp_path / "no-such-adb"))
    assert opened.serial == "emulator-5554"


def test_missing_serial_refuses_to_run_on_an_arbitrary_device(tmp_path):
    device = SimpleNamespace(info=lambda: SimpleNamespace(device_ref=None))
    with pytest.raises(DeviceError):
        open_backend(device, package="com.x", artifact_dir=tmp_path, adb_path=str(tmp_path / "no-such-adb"))
