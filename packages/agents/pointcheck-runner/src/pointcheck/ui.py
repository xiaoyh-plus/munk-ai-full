"""界面树：解析、定位、候选计数。

定位只认语义（可见文字 / content-desc / resource-id），不接受坐标——
模型不许输出坐标，坐标永远由这一屏的实际 bounds 现算。
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

BOUNDS_RE = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")


def _flag(value: str | None) -> bool:
    return (value or "").strip().lower() == "true"


def parse_bounds(raw: str | None) -> tuple[int, int, int, int]:
    match = BOUNDS_RE.search(raw or "")
    if not match:
        return (0, 0, 0, 0)
    return int(match.group(1)), int(match.group(2)), int(match.group(3)), int(match.group(4))


@dataclass(frozen=True)
class Node:
    text: str = ""
    content_desc: str = ""
    resource_id: str = ""
    clazz: str = ""
    package: str = ""
    bounds: tuple[int, int, int, int] = (0, 0, 0, 0)
    clickable: bool = False
    checkable: bool = False
    checked: bool = False
    enabled: bool = True
    scrollable: bool = False

    @property
    def short_id(self) -> str:
        return self.resource_id.rsplit("/", 1)[-1] if self.resource_id else ""

    @property
    def area(self) -> int:
        return max(0, self.bounds[2] - self.bounds[0]) * max(0, self.bounds[3] - self.bounds[1])

    @property
    def on_screen(self) -> bool:
        return self.bounds[2] > 0 and self.bounds[3] > 0 and self.area > 0

    def center(self) -> tuple[int, int]:
        return (self.bounds[0] + self.bounds[2]) // 2, (self.bounds[1] + self.bounds[3]) // 2

    def describe(self) -> str:
        parts = [self.clazz.rsplit(".", 1)[-1] or "node"]
        if self.text:
            parts.append(f'text="{self.text}"')
        if self.content_desc:
            parts.append(f'desc="{self.content_desc}"')
        if self.short_id:
            parts.append(f"id={self.short_id}")
        parts.append(f"clickable={str(self.clickable).lower()}")
        parts.append(f"enabled={str(self.enabled).lower()}")
        return " ".join(parts)


@dataclass
class Frame:
    """一屏观测。visible_texts 是给模型看的压缩视图。

    foreign_packages：被过滤掉的"非目标 App 窗口"属于谁的包。系统弹窗挡住去路时，
    报错要能说清"这一屏没找到"和"这一屏被别的东西盖住了"的区别。
    """
    label: str
    activity: str = ""
    nodes: list[Node] = field(default_factory=list)
    screenshot: str = ""
    foreign_packages: list[str] = field(default_factory=list)

    def visible_texts(self) -> list[str]:
        out: list[str] = []
        for node in self.nodes:
            for value in (node.text, node.content_desc):
                value = value.strip()
                if value and value not in out:
                    out.append(value)
        return out

    def signature(self) -> str:
        return "|".join(self.visible_texts())

    def clickable_summary(self, limit: int = 40) -> list[str]:
        rows = [node.describe() for node in self.nodes if node.clickable and node.on_screen]
        return rows[:limit]


def node_from(element: ET.Element) -> Node:
    return Node(
        text=element.get("text", ""),
        content_desc=element.get("content-desc", ""),
        resource_id=element.get("resource-id", ""),
        clazz=element.get("class", ""),
        package=element.get("package", ""),
        bounds=parse_bounds(element.get("bounds")),
        clickable=_flag(element.get("clickable")),
        checkable=_flag(element.get("checkable")),
        checked=_flag(element.get("checked")),
        enabled=_flag(element.get("enabled")),
        scrollable=_flag(element.get("scrollable")),
    )


def parse_uiautomator(xml_text: str) -> list[Node]:
    root = ET.fromstring(xml_text)
    return [node_from(element) for element in root.iter("node")]


@dataclass(frozen=True)
class Window:
    """dump 里的一个窗口。分栏 App 的每一栏、状态栏、系统弹窗各自是一个窗口。"""
    package: str
    bounds: tuple[int, int, int, int]
    nodes: tuple[Node, ...] = ()

    @property
    def area(self) -> int:
        return max(0, self.bounds[2] - self.bounds[0]) * max(0, self.bounds[3] - self.bounds[1])


def parse_windows(xml_text: str) -> list[Window]:
    """按窗口分组。单窗口 dump（根节点是 hierarchy）就是一个窗口，形状统一。"""
    root = ET.fromstring(xml_text)
    windows = [root] if root.tag == "hierarchy" else list(root.iter("window"))
    groups: list[Window] = []
    for window in windows:
        nodes = tuple(node_from(element) for element in window.iter("node"))
        packages = {node.package for node in nodes if node.package}
        groups.append(Window(packages.pop() if len(packages) == 1 else "",
                             parse_bounds(window.get("bounds")), nodes))
    return groups


@dataclass
class Candidate:
    index: int
    node: Node
    matched_by: str
    label: str = ""


def _contains(outer: tuple[int, int, int, int], inner: tuple[int, int, int, int]) -> bool:
    return (outer[0] <= inner[0] and outer[1] <= inner[1]
            and outer[2] >= inner[2] and outer[3] >= inner[3])


def clickable_host(frame: Frame, node: Node) -> Node | None:
    """界面文字常挂在不可点的 TextView 上，真正能点的是包住它的容器——取最小的那个。"""
    if node.clickable:
        return node
    if not node.on_screen:
        return None
    hosts = [item for item in frame.nodes
             if item.clickable and item.on_screen and _contains(item.bounds, node.bounds)]
    return min(hosts, key=lambda item: item.area) if hosts else None


def checkables_in(frame: Frame, node: Node) -> list[Node]:
    """开关和它的文字往往是兄弟节点：找出这个容器里真正带勾选状态的控件。"""
    if node.checkable:
        return [node]
    return [item for item in frame.nodes if item.checkable and _contains(node.bounds, item.bounds)]


def _match_kind(node: Node, needle: str, lowered: str) -> str:
    if lowered.startswith("id/"):
        return "resource-id" if lowered[3:] and lowered[3:] in node.resource_id.lower() else ""
    if lowered.startswith("desc/"):
        return "content-desc" if lowered[5:] and lowered[5:] in node.content_desc.lower() else ""
    if needle in node.text:
        return "text"
    if needle in node.content_desc:
        return "content-desc"
    return ""


def ground(frame: Frame, target: str, only_clickable: bool = True) -> list[Candidate]:
    """按语义找控件，返回全部候选（数量就是稳定性事实，多候选不能随便点第一个）。

    only_clickable=True 时候选是"能点的那个东西"：文字若挂在不可点子节点上，
    解析到包住它的最小可点容器；同一个容器里出现多次同名文字只算一个候选。
    """
    needle = (target or "").strip()
    if not needle:
        return []
    lowered = needle.lower()
    hits: list[Candidate] = []
    seen: set[tuple] = set()
    for position, node in enumerate(frame.nodes):
        matched_by = _match_kind(node, needle, lowered)
        if not matched_by:
            continue
        host = node
        if only_clickable:
            resolved = clickable_host(frame, node)
            if resolved is None or not resolved.on_screen:
                continue
            host = resolved
        key = (host.clazz, host.bounds)
        if key in seen:
            continue
        seen.add(key)
        hits.append(Candidate(position, host, matched_by, (node.text or node.content_desc).strip()))
    return hits


def any_node(frame: Frame, target: str) -> list[Candidate]:
    return ground(frame, target, only_clickable=False)


def pick(hits: list[Candidate]) -> Candidate | None:
    """候选不唯一时不猜：交给上层报 ERROR_AUTOMATION 让模型带屏幕信息重规划。"""
    if len(hits) == 1:
        return hits[0]
    if not hits:
        return None
    visible_enabled = [item for item in hits if item.node.enabled]
    if len(visible_enabled) == 1:
        return visible_enabled[0]
    return None
