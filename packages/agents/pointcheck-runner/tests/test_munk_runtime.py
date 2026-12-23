"""Munk judge 按固定形状读我们的产物，形状错了它什么都看不见（真机实测出来的）。"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

munk_runtime = pytest.importorskip("pointcheck.munk_runtime")

from pointcheck.model import LOCAL, PASS, CheckResult, Request, RunResult, Step, StepRecord  # noqa: E402
from pointcheck.ui import Frame, Node  # noqa: E402


@pytest.fixture
def paths(tmp_path):
    root = tmp_path
    made = SimpleNamespace(root_dir=root, raw_dir=root / "screenshots" / "raw",
                           observation_frames_dir=root / "observation" / "frames",
                           decision_trace_path=root / "decision_trace.jsonl",
                           runner_history_path=root / "runner_history.json",
                           runner_issues_path=root / "runner_issues.json")
    made.decision_trace_path.parent.mkdir(parents=True, exist_ok=True)
    return made


def result():
    record = StepRecord(step=Step("s1", "tap", find="亮度"), status=PASS,
                        reason="经 text 命中“亮度”", candidate_count=1)
    check = CheckResult(subject="text_contains(亮度=亮度)", expected="亮度", actual="亮度", status=PASS,
                        verdict_source=LOCAL, reason="依据表里原文", layer="product")
    request = Request(request_id="001", title="显示页能看到亮度", expected_text="页面显示“亮度”",
                      procedure_text="进入显示", target_package="com.a")
    return RunResult(request=request, plan=None, records=[record], checks=[check],
                     status=PASS, reason="本地断言全部通过", llm_calls=1, repairs=0,
                     reused_start=False, reuse_note="")


def write(paths):
    frame = Frame(label="screen-1", activity="com.a/.A",
                  nodes=[Node(text="亮度"), Node(text=""), Node(content_desc="返回")])
    munk_runtime.write_artifacts(paths, result(), provider_name="ScriptedProvider", final_frame=frame)


def test_trace_is_one_json_object_per_line_with_matched_text(paths):
    write(paths)
    lines = [line for line in paths.decision_trace_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    payloads = [json.loads(line) for line in lines]  # 缩进 JSON 会在这里直接炸
    assert payloads[-1]["kind"] == "local_verdict", "判定要放最后：judge 只读最后 20 行"
    assert "屏上命中的文字是『亮度』" in payloads[1]["result_summary"]


def test_runner_history_is_a_plain_array(paths):
    write(paths)
    history = json.loads(paths.runner_history_path.read_text(encoding="utf-8"))
    assert isinstance(history, list)
    assert set(history[0]) >= {"step_index", "action_type", "outcome_summary"}


def test_frame_evidence_carries_node_texts(paths):
    write(paths)
    frames = sorted(paths.observation_frames_dir.glob("*.json"))
    assert len(frames) == 1
    doc = json.loads(frames[0].read_text(encoding="utf-8"))
    assert doc["tree_available"]
    assert [(item["text"], item["content_desc"]) for item in doc["tree_nodes"]] == [("亮度", ""), ("", "返回")], \
        "空文字的节点不进证据"


def test_rerun_does_not_append_previous_attempt(paths):
    write(paths)
    first = paths.decision_trace_path.read_text(encoding="utf-8")
    write(paths)
    assert paths.decision_trace_path.read_text(encoding="utf-8") == first
