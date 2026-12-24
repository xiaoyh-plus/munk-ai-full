"""设备层：每一句都走 Munk 选中的那颗设备句柄，包里不再自己发 adb。

句柄就是上游的 `AndroidDevice`（底下是 uiautomator2）：抓屏 `capture_observation_tree()`、
打字 `input_text()`、点按 `click()`、返回 `press("back")`、滚动 `scroll()`、屏幅 `window_size()`、
前台页 `app_current()`、起停 App `app_start()` / `app_stop()`、截图 `screenshot_bgr()`。
截图落盘抄上游自己的写法（`cv2.imwrite` 那颗 BGR ndarray，见
`packages/agents/runner-agent-runtime-local/src/munk_runner_local/loop_step_planning.py:95`）。

Munk 那边另外白捡：设备选择与占用、屏幕解锁、跑前 `app_stop` + `app_start` 复位、产物目录、日志采集。
执行链挂在 Munk 的 runner 插槽上，跑的时候必须有设备；没有手机的验证只剩单测
（见 README 的验证边界）。
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Callable, Protocol

import cv2

from pointcheck.ui import Frame, Node, parse_uiautomator

CAPABILITIES = ("observe", "screenshot", "tap", "type", "back", "scroll", "launch")


class DeviceError(RuntimeError):
    pass


class Backend(Protocol):
    package: str

    def capabilities(self) -> tuple[str, ...]: ...
    def frame(self) -> Frame: ...
    def tap(self, x: int, y: int) -> None: ...
    def type_text(self, text: str) -> None: ...
    def back(self) -> None: ...
    def scroll(self, direction: str) -> None: ...
    def launch(self, package: str) -> None: ...
    def reset(self) -> None: ...


class DeviceBackend:
    def __init__(self, *, package: str, device: Any, artifact_dir: Path | None = None) -> None:
        self.package = package
        self.device = device
        self.artifact_dir = artifact_dir or Path(".")
        self.artifact_dir.mkdir(parents=True, exist_ok=True)
        self._shot_index = 0

    def capabilities(self) -> tuple[str, ...]:
        return CAPABILITIES

    def _call(self, what: str, action: Callable[..., Any], *args: Any) -> Any:
        """句柄那边抛什么是它的自由，对 runner 只有一种形状：设备失败。"""
        try:
            return action(*args)
        except Exception as exc:  # noqa: BLE001
            raise DeviceError(f"{what}失败：{exc}") from exc

    def current_activity(self) -> str:
        """这一屏归谁问设备拿（`app_current` 给的 `包/Activity`）；问不到就当不知道，不把整屏抓取判失败。"""
        try:
            state = self.device.app_current()
        except Exception:  # noqa: BLE001 - 前台读不到不影响这一屏本身抓得到
            return ""
        return str(getattr(state, "surface_identity", "") or "")

    def _hierarchy(self) -> str:
        """抓这一屏的 XML。抓不到必须报错——空树会被断言读成"页面上没这行字"，那是判错设备一样坏。

        上游那句在拿不到时返回 None 而不是抛，所以"没抓到"和"抓到了空屏"得在这里分开。
        """
        tree = self._call("抓屏", self.device.capture_observation_tree)
        payload = str(getattr(tree, "payload", "") or "")
        if "<node" not in payload:
            raise DeviceError("设备句柄没有返回 XML（界面还在动画中、该 App 禁止抓取，或 UiAutomation 不可用）")
        return payload

    def _nodes(self, xml_text: str) -> list[Node]:
        """只取目标 App 自己的节点：别的包的文字不能进屏面，否则断言会拿系统通知当证据。

        这一屏到底归谁不靠这里算——`frame.activity` 从设备的 `app_current()` 问得到，
        离开了被测 App 由 `check.off_target` 判"不确定"，而不是把别的包的页面读成"这行字不在"。
        """
        nodes = parse_uiautomator(xml_text)
        if self.package:
            nodes = [node for node in nodes if not node.package or node.package == self.package]
        return nodes

    def frame(self) -> Frame:
        nodes = self._nodes(self._hierarchy())
        return Frame(
            label=f"screen-{int(time.time()*1000)%100000}",
            activity=self.current_activity(),
            nodes=nodes,
            screenshot=self.screenshot(),
        )

    def screenshot(self) -> str:
        self._shot_index += 1
        name = f"shot-{self._shot_index:03d}.png"
        image = self._call("截图", self.device.screenshot_bgr)
        if not cv2.imwrite(str(self.artifact_dir / name), image):
            raise DeviceError(f"截图写不到 {name}")
        return name

    def tap(self, x: int, y: int) -> None:
        self._call("点按", self.device.click, int(x), int(y))

    def type_text(self, text: str) -> None:
        """打字交给句柄：中文要先换成自动化输入法再换回来，那套它已经实现了，ASCII 才回落 adb shell。"""
        self._call("打字", self.device.input_text, text)

    def back(self) -> None:
        self._call("返回", self.device.press, "back")

    def scroll(self, direction: str) -> None:
        width, height = self._call("读屏幅", self.device.window_size)
        cx, cy = int(width) // 2, int(height) // 2
        dy = -int(height) // 3 if direction == "down" else int(height) // 3
        self._call("滚动", self.device.scroll, (cx, cy), (cx, max(1, cy + dy)), 0.4)

    def launch(self, package: str) -> None:
        self._call("启动", self.device.app_start, package)

    def reset(self) -> None:
        self._call("停掉被测 App", self.device.app_stop, self.package)
