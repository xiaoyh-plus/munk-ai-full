"""设备层：每一句都走 Munk 那台设备的句柄，抓取失败绝不能被读成"这一屏没这行字"。"""
from __future__ import annotations

import inspect
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from pointcheck import backend as backend_mod
from pointcheck.backend import DeviceBackend, DeviceError

# 目标 App 一整屏，外加一根状态栏和一个整屏弹窗
SCREEN_XML = (
    '<hierarchy>'
    '<node package="com.x" bounds="[0,0][1080,2400]">'
    '<node package="com.x" text="亮度" bounds="[0,300][1080,420]"/>'
    '</node>'
    '<node package="com.bar" text="12:00" bounds="[0,0][1080,63]"/>'
    '<node package="com.dlg" bounds="[0,900][1080,1500]">'
    '<node package="com.dlg" text="要允许通知吗" bounds="[60,960][1020,1080]"/>'
    '</node>'
    '</hierarchy>'
)


def _backend(tmp_path, device, *, package="com.x") -> DeviceBackend:
    return DeviceBackend(package=package, device=device, artifact_dir=tmp_path)


def _device(payload=SCREEN_XML, *, error: Exception | None = None):
    def capture_observation_tree():
        if error is not None:
            raise error
        return None if payload is None else SimpleNamespace(payload=payload)

    calls: list[tuple[str, tuple]] = []
    return SimpleNamespace(
        capture_observation_tree=capture_observation_tree,
        input_text=lambda text: calls.append(("input_text", (text,))),
        click=lambda x, y: calls.append(("click", (x, y))),
        press=lambda key: calls.append(("press", (key,))),
        scroll=lambda start, end, duration: calls.append(("scroll", (start, end, duration))),
        window_size=lambda: (1080, 2400),
        app_start=lambda pkg: calls.append(("app_start", (pkg,))),
        app_stop=lambda pkg: calls.append(("app_stop", (pkg,))),
        screenshot_bgr=lambda: np.zeros((2400, 1080, 3), dtype=np.uint8),
        app_current=lambda: SimpleNamespace(surface_identity="com.x/.MainActivity"),
        calls=calls,
    )


def _names(device) -> list[str]:
    return [name for name, _ in device.calls]


def test_other_packages_words_never_reach_the_screen(tmp_path):
    """别的包的文字不能进屏面，否则断言会拿系统通知当证据。

    "这一屏到底归谁"不在这里算——由 `frame.activity` 说给 `check.off_target` 判（见 test_check）。
    """
    nodes = _backend(tmp_path, _device())._nodes(SCREEN_XML)
    assert {node.package for node in nodes} == {"com.x"}
    assert [node.text for node in nodes if node.text] == ["亮度"]


def test_capture_returning_nothing_is_a_failure_not_an_empty_screen(tmp_path):
    with pytest.raises(DeviceError):
        _backend(tmp_path, _device(payload=None))._hierarchy()
    with pytest.raises(DeviceError):
        _backend(tmp_path, _device(payload=""))._hierarchy()


def test_capture_exception_becomes_a_device_error(tmp_path):
    device = _device(error=RuntimeError("UiAutomation is busy"))
    with pytest.raises(DeviceError):
        _backend(tmp_path, device)._hierarchy()


def test_frame_carries_activity_from_the_handle(tmp_path):
    frame = _backend(tmp_path, _device()).frame()
    assert frame.activity == "com.x/.MainActivity"
    assert frame.screenshot == "shot-001.png"
    assert (tmp_path / "shot-001.png").read_bytes()[:8].startswith(b"\x89PNG")


def test_typing_is_handed_to_the_device_handle(tmp_path):
    """中文要先换成自动化输入法再换回来，那套形状归上游，我们不在这里自己拼 adb。"""
    device = _device()
    _backend(tmp_path, device).type_text("中文点检 探针")
    assert device.calls == [("input_text", ("中文点检 探针",))]


def test_taps_back_and_scroll_use_the_handle(tmp_path):
    backend = _backend(tmp_path, _device())
    backend.tap(120.7, 340.2)
    backend.back()
    backend.scroll("down")
    assert _names(backend.device) == ["click", "press", "scroll"]
    assert backend.device.calls[0] == ("click", (120, 340))
    assert backend.device.calls[1] == ("press", ("back",))
    # 滚动是从屏幅中心往下推三分之一，起点终点都是坐标对
    (start, end, duration) = backend.device.calls[2][1]
    assert start == (540, 1200) and end[0] == 540 and end[1] < 1200 and duration == 0.4


def test_launch_and_reset_name_the_package(tmp_path):
    """起停只到 App 一级：复位归 Munk 的 start_state，这里只在跨 App 起跳时打开那个包。"""
    backend = _backend(tmp_path, _device())
    backend.launch("com.tencent.mm")
    backend.reset()
    assert backend.device.calls == [("app_start", ("com.tencent.mm",)), ("app_stop", ("com.x",))]


def test_handle_failure_never_leaks_its_own_exception(tmp_path):
    class Boom:
        def click(self, *_args):
            raise ValueError("ua2 内部炸了")

    with pytest.raises(DeviceError, match="点按失败"):
        DeviceBackend(package="com.x", device=Boom(), artifact_dir=tmp_path).tap(1, 1)


def test_no_process_spawning_left_in_the_device_layer():
    """包里不再自己发 adb：整层只剩句柄调用，起不了子进程。"""
    assert "subprocess" not in inspect.getsource(backend_mod)
