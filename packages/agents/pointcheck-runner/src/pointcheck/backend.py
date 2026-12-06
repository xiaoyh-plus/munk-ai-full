"""设备层：真机 adb 与假设备共用同一个接口。

假设备不是凑数——它是"没有手机也能验执行链"的唯一办法（见 PLAN.md 的验证边界）。
AdbBackend 这段在没有真机的机器上写完即未验证，报告里会标出来。
"""
from __future__ import annotations

import json
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from pointcheck.ui import Frame, Node, parse_windows

CAPABILITIES = ("observe", "screenshot", "tap", "type", "back", "scroll", "launch")

DUMP_PATH = "/data/local/tmp/pointcheck_window_dump.xml"
# 设备端 server 被杀到 UiAutomation 真正释放之间有一小段窗口
UI_AUTOMATION_RELEASE_WAIT = 0.6
# 各家 uiautomator2 分支在设备上起的 java server 的进程签名（按 cmdline 匹配，不用包名服务名）
UI_AUTOMATION_SERVER_PATTERNS = ("com.wetest.uia2.Main", "u2.jar", "com.github.uiautomator")
# 滤掉的非目标窗口只有大到可能盖住操作面时才值得报出去（状态栏/导航条不算）
OVERLAY_RATIO = 0.25


# Android 12 以下 mCurrentFocus 在 window 里，13+ 之后各厂商挪位置不一样，逐条试探，取第一条命中的
ACTIVITY_QUERIES = (
    (("shell", "dumpsys window windows | grep -m1 mCurrentFocus"),
     r"mCurrentFocus[^\n]*?\b([\w.]+/[\w.$]+)"),
    (("shell", "dumpsys activity activities | grep -m1 topResumedActivity"),
     r"topResumedActivity[^\n]*?\b([\w.]+/[\w.$]+)"),
    (("shell", "dumpsys activity activities | grep -m1 mResumedActivity"),
     r"mResumedActivity[^\n]*?\b([\w.]+/[\w.$]+)"),
)

TEXT_SAFE = re.compile(r"[^A-Za-z0-9_.@:\-\u4e00-\u9fff]")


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
    def launch_entry(self, entry: str) -> None: ...
    def reset(self) -> None: ...


def _adb_prefix(adb_path: str, serial: str) -> list[str]:
    cmd = [adb_path]
    if serial:
        cmd += ["-s", serial]
    return cmd


class AdbBackend:
    def __init__(self, *, package: str, serial: str = "", adb_path: str = "adb",
                 artifact_dir: Path | None = None, timeout: float = 20.0) -> None:
        self.package = package
        self.serial = serial
        self.adb_path = adb_path
        self.artifact_dir = artifact_dir or Path(".")
        self.timeout = timeout
        self.artifact_dir.mkdir(parents=True, exist_ok=True)
        self._shot_index = 0
        self._screen_size: tuple[int, int] | None = None

    def capabilities(self) -> tuple[str, ...]:
        return CAPABILITIES

    def _run(self, args: list[str], *, binary: bool = False) -> str | bytes:
        cmd = _adb_prefix(self.adb_path, self.serial) + args
        try:
            done = subprocess.run(cmd, capture_output=True, timeout=self.timeout, check=False)
        except FileNotFoundError as exc:
            raise DeviceError(f"找不到 adb：{self.adb_path}（先装 platform-tools 或写全路径）") from exc
        except subprocess.TimeoutExpired as exc:
            raise DeviceError(f"adb 超时：{' '.join(args)}") from exc
        if done.returncode != 0:
            detail = (done.stderr or b"").decode("utf-8", "replace").strip()
            raise DeviceError(f"adb 失败({done.returncode}) {detail[:200]}")
        return done.stdout if binary else done.stdout.decode("utf-8", "replace")

    def screen_size(self) -> tuple[int, int]:
        if self._screen_size:
            return self._screen_size
        out = str(self._run(["shell", "wm", "size"]))
        match = re.search(r"(\d+)x(\d+)", out)
        if not match:
            raise DeviceError(f"读不到屏幕尺寸：{out[:120]}")
        self._screen_size = (int(match.group(1)), int(match.group(2)))
        return self._screen_size

    def current_activity(self) -> str:
        for args, pattern in ACTIVITY_QUERIES:
            try:
                out = str(self._run(list(args)))
            except DeviceError:
                continue
            match = re.search(pattern, out)
            if match:
                return match.group(1)
        return ""

    DUMP_VARIANTS = (["uiautomator", "dump", "--windows", DUMP_PATH], ["uiautomator", "dump", DUMP_PATH])

    def _dump_xml(self) -> str:
        """优先全窗口 dump：分栏 App 的另一栏是独立窗口，活动窗口 dump 里根本没有它。

        --windows 不支持（老 ROM）或失败时退回单窗口 dump，观测面小一点但不崩。
        两轮都拿不到 XML 时先释放 UiAutomation 槽位再试——宿主框架（uiautomator2 一类）
        在设备上起的 java server 会独占这个全局唯一的槽位，把 dump 直接 SIGKILL 掉。
        """
        for attempt in range(2):
            for args in self.DUMP_VARIANTS:
                text = self._try_dump(args)
                if text is not None:
                    return text
            if attempt == 0:
                self._free_ui_automation()
        raise DeviceError("uiautomator dump 没有返回 XML（界面还在动画中、该 App 禁止抓取，或 UiAutomation 被占用）")

    def _try_dump(self, args: list[str]) -> str | None:
        try:
            self._run(["shell", "rm", "-f", DUMP_PATH])
            self._run(["shell"] + args)
            raw = self._run(["exec-out", "cat", DUMP_PATH], binary=True)
            assert isinstance(raw, bytes)
            text = raw.decode("utf-8", "replace")
            return text if "<node" in text else None
        except (DeviceError, AssertionError, UnicodeDecodeError):
            return None

    def _free_ui_automation(self) -> None:
        """放掉占住 UiAutomation 的设备端 server，并把"释放成功"交给下一轮 dump 去验。

        签名按各家 uiautomator2 分支的进程命令行列出来：本机实测是
        `app_process / com.wetest.uia2.Main`，里面没有 "u2.jar" 字样，所以只匹配 jar
        那条永远杀不到（pkill 返回 0 也可能只是杀到了它自己所在的 shell，不能当证据）。
        """
        for pattern in UI_AUTOMATION_SERVER_PATTERNS:
            try:
                self._run(["shell", "pkill", "-f", pattern])
            except DeviceError:  # noqa: PERF203 - 没有该进程时非 0 属正常
                pass
        time.sleep(UI_AUTOMATION_RELEASE_WAIT)

    def _nodes(self, xml_text: str) -> tuple[list[Node], list[str]]:
        """只取目标 App 自己的窗口：别的包的文字不能进屏面，否则断言会拿系统通知当证据。

        被滤掉的窗口里，占屏够大的那些记进 foreign_packages——"这一屏没找到"和
        "这一屏被系统弹窗盖住了"是两回事，后者得让报告和模型看见。
        """
        width, height = self.screen_size()
        screen = max(1, width * height)
        nodes: list[Node] = []
        foreign: list[str] = []
        for window in parse_windows(xml_text):
            if self.package and window.package and window.package != self.package:
                if window.area / screen >= OVERLAY_RATIO:
                    foreign.append(window.package)
                continue
            nodes.extend(window.nodes)
        return nodes, sorted(set(foreign))

    def frame(self) -> Frame:
        xml_text = self._dump_xml()
        nodes, foreign = self._nodes(xml_text)
        return Frame(
            label=f"screen-{int(time.time()*1000)%100000}",
            activity=self.current_activity(),
            nodes=nodes,
            screenshot=self.screenshot(xml_len=len(xml_text)),
            foreign_packages=foreign,
        )

    def screenshot(self, *, xml_len: int = 0) -> str:
        self._shot_index += 1
        name = f"shot-{self._shot_index:03d}.png"
        path = self.artifact_dir / name
        data = self._run(["exec-out", "screencap", "-p"], binary=True)
        assert isinstance(data, bytes)
        if not data.startswith(b"\x89PNG"):
            raise DeviceError("screencap 返回的不是 PNG")
        path.write_bytes(data)
        return name

    def tap(self, x: int, y: int) -> None:
        self._run(["shell", "input", "tap", str(int(x)), str(int(y))])

    def type_text(self, text: str) -> None:
        safe = TEXT_SAFE.sub("", text or "")
        if safe != text:
            raise DeviceError(f"输入内容含 adb 无法安全表达的字符，已拒绝：{text[:40]!r}")
        self._run(["shell", "input", "text", safe.replace(" ", "%s") or ""])

    def back(self) -> None:
        self._run(["shell", "input", "keyevent", "4"])

    def scroll(self, direction: str) -> None:
        width, height = self.screen_size()
        cx, cy = width // 2, height // 2
        dy = -height // 3 if direction == "down" else height // 3
        self._run(["shell", "input", "swipe", str(cx), str(cy), str(cx), str(max(1, cy + dy)), "400"])

    def launch(self, package: str) -> None:
        self._run(["shell", "monkey", "-p", package, "-c", "android.intent.category.LAUNCHER", "1"])

    def launch_entry(self, entry: str) -> None:
        flag = "-n" if "/" in entry else "-a"
        self._run(["shell", "am", "start", flag, entry])

    def reset(self) -> None:
        self._run(["shell", "am", "force-stop", self.package])


def _node_from_fixture(raw: dict) -> Node:
    # JSON 里没有元组，bounds 必须转回 Node 声明的类型，否则当作可哈希键时就炸
    fields = {k: v for k, v in raw.items() if k in Node.__dataclass_fields__}
    if "bounds" in fields:
        fields["bounds"] = tuple(int(v) for v in fields["bounds"])
    return Node(**fields)


@dataclass
class FakeScreen:
    name: str
    activity: str
    nodes: list[Node]
    edges: dict[str, str] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.edges is None:
            self.edges = {}


class FakeBackend:
    """从 fixture JSON 构造的假 App：点某个文字就跳到指定屏幕。"""

    def __init__(self, *, package: str, fixture: Path | dict, artifact_dir: Path | None = None) -> None:
        payload = fixture if isinstance(fixture, dict) else json.loads(Path(fixture).read_text(encoding="utf-8"))
        self.package = package or str(payload.get("package", "com.fake.app"))
        self.artifact_dir = artifact_dir or Path(".")
        self.start = str(payload["start"])
        self.current = self.start
        self.history: list[str] = []
        self.actions: list[str] = []
        self.screens: dict[str, FakeScreen] = {}
        for name, item in payload["screens"].items():
            nodes = [_node_from_fixture(node) for node in item.get("nodes", [])]
            self.screens[name] = FakeScreen(name=name, activity=str(item.get("activity", "")),
                                            nodes=nodes, edges=dict(item.get("edges", {})))
        if self.start not in self.screens:
            raise DeviceError(f"fixture 的 start={self.start} 不在 screens 里")
        self._index = 0

    def capabilities(self) -> tuple[str, ...]:
        return CAPABILITIES

    def screen(self) -> FakeScreen:
        return self.screens[self.current]

    def frame(self) -> Frame:
        item = self.screen()
        self._index += 1
        return Frame(label=self.current, activity=item.activity, nodes=list(item.nodes),
                     screenshot=f"fake-{self._index:03d}.png")

    def tap(self, x: int, y: int) -> None:
        self.actions.append(f"tap:{x},{y}")
        target = self._screen_of_point((x, y))
        if target:
            self.history.append(self.current)
            self.current = target

    def _screen_of_point(self, point: tuple[int, int]) -> str:
        item = self.screen()
        for node in item.nodes:
            if not node.clickable:
                continue
            left, top, right, bottom = node.bounds
            if left <= point[0] <= right and top <= point[1] <= bottom:
                return item.edges.get(node.text or node.content_desc, "")
        return ""

    def type_text(self, text: str) -> None:
        self.actions.append(f"type:{text}")

    def back(self) -> None:
        self.actions.append("back")
        if self.history:
            self.current = self.history.pop()

    def scroll(self, direction: str) -> None:
        self.actions.append(f"scroll:{direction}")

    def launch(self, package: str) -> None:
        self.actions.append(f"launch:{package}")
        self.history = []
        self.current = self.start

    def launch_entry(self, entry: str) -> None:
        self.actions.append(f"entry:{entry}")
        self.history = []
        self.current = self.start

    def reset(self) -> None:
        self.actions.append("reset")
        self.history = []
        self.current = self.start
