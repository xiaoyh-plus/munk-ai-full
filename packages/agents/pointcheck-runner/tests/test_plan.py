"""规划那一步的校验：模型吐出来的步骤能不能直接落到设备上。"""
from __future__ import annotations

import json

import pytest

from pointcheck import check as check_mod
from pointcheck import plan as plan_mod
from pointcheck.ui import Frame, Node


def node(text="", *, desc="", rid="", clickable=True, enabled=True, checked=False, checkable=False,
         bounds=(0, 0, 200, 100)) -> Node:
    return Node(text=text, content_desc=desc, resource_id=rid, clickable=clickable, checkable=checkable,
                enabled=enabled, checked=checked, bounds=bounds)


def frame(nodes, label="f", activity="") -> Frame:
    return Frame(label=label, activity=activity, nodes=list(nodes), screenshot=f"{label}.png")


def plan_json(steps, signature=()) -> str:
    return json.dumps({"steps": steps, "page_signature": list(signature)}, ensure_ascii=False)


def parse(payload, caps=("observe", "tap", "type", "back", "scroll", "launch")):
    return plan_mod.parse_plan(payload, request_id="T1", target_package="com.fake.reader", capabilities=caps)


def test_coordinates_rejected():
    with pytest.raises(plan_mod.PlanError):
        parse({"steps": [{"id": "s1", "action": "tap", "x": 120, "y": 880}]})


def test_assertions_in_plan_rejected():
    with pytest.raises(plan_mod.PlanError):
        parse({"steps": [{"id": "s1", "action": "tap", "find": "设置"}],
               "assertions": [{"type": "exists", "subject": "推送"}]})


def test_shell_command_rejected():
    with pytest.raises(plan_mod.PlanError):
        parse({"steps": [{"id": "s1", "action": "tap", "find": "设置", "shell": "input tap 1 2"}]})


def test_unknown_action_rejected():
    with pytest.raises(plan_mod.PlanError):
        parse({"steps": [{"id": "s1", "action": "long_press", "find": "设置"}]})


def test_action_not_in_capabilities_rejected():
    with pytest.raises(plan_mod.PlanError):
        parse({"steps": [{"id": "s1", "action": "type", "text": "abc"}]},
              caps=("observe", "tap", "back", "scroll", "launch", "wait", "screenshot"))


def test_launch_other_package_rejected():
    with pytest.raises(plan_mod.PlanError):
        parse({"steps": [{"id": "s1", "action": "launch", "find": "com.other.app"}]})


def test_empty_steps_allowed_when_already_there():
    assert parse({"steps": []}).steps == []


def test_too_many_steps_rejected():
    steps = [{"id": f"s{i}", "action": "back"} for i in range(1, 14)]
    with pytest.raises(plan_mod.PlanError):
        parse({"steps": steps})


def test_markdown_fenced_json_accepted():
    text = "```json\n" + plan_json([{"id": "s1", "action": "back"}]) + "\n```"
    assert plan_mod.build_plan(text, request_id="T1", target_package="",
                               capabilities=("back",)).steps[0].action == "back"


def test_garbage_raises():
    with pytest.raises(plan_mod.PlanError):
        plan_mod.build_plan("我需要更多信息才能回答。", request_id="T1", target_package="",
                            capabilities=("back",))


def test_procedure_reaches_plan_prompt_but_not_the_verdict():
    screen = frame([node("显示和亮度"), node("亮度")])
    prompt = plan_mod.plan_prompt("显示页能看到亮度", "页面显示“亮度”", screen,
                                 target_package="com.a", hints=[], procedure="从首页进入显示和亮度")
    assert "从首页进入显示和亮度" in prompt
    assert "不能当判定" in prompt
    found = check_mod.derive_assertions("页面显示“亮度”").deterministic
    assert [item.target for item in found] == ["亮度"], "断言仍然只从预期结果里来"
