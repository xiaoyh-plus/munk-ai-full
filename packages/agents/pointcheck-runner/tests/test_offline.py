"""离线回归：不需要手机、不需要模型 key。

这些用例证明的是"机制"，不是"模型好不好"——模型响应全部来自脚本。
涉及 Munk 产物形状的那几个类需要 Munk 在 sys.path 上（没挂上就自动 skip），其余全离线。

跑法（在本包根目录）：python -m unittest discover -s tests -t .
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

PKG = Path(__file__).resolve().parents[1]
SRC = PKG / "src"
FIXTURES = SRC / "pointcheck" / "fixtures"
# 测试产物不落进版本库：写系统临时目录
OUT = Path(tempfile.gettempdir()) / "pointcheck-tests"
sys.path.insert(0, str(SRC))

from pointcheck import check as check_mod  # noqa: E402
from pointcheck import nl_table as nl_table_mod  # noqa: E402
from pointcheck import plan as plan_mod  # noqa: E402
from pointcheck import runner as runner_mod  # noqa: E402
from pointcheck import table as table_mod  # noqa: E402
from pointcheck import table_plan as table_plan_mod  # noqa: E402
from pointcheck import xlsx as xlsx_mod  # noqa: E402
from pointcheck.backend import DeviceError, FakeBackend  # noqa: E402
from pointcheck.munk_backend import open_backend  # noqa: E402
from pointcheck.model import (BLOCKED_ENVIRONMENT, ERROR_AUTOMATION, FAIL_PRODUCT, HUMAN, LOCAL, MODEL, PASS,  # noqa: E402
                   UNCERTAIN, CheckResult, Request, RunResult, Step, StepRecord)
from pointcheck.provider import LlmError, MockProvider, ScriptedProvider  # noqa: E402
from pointcheck.report import build_report, summarize, write_html, write_json  # noqa: E402
from pointcheck.ui import Frame, Node, ground, parse_uiautomator, parse_windows, pick  # noqa: E402

NO_SLEEP = lambda _seconds: None  # noqa: E731


def opts(**kwargs) -> runner_mod.Options:
    base = dict(settle_timeout=1.0, settle_interval=0.1, sleeper=NO_SLEEP)
    base.update(kwargs)
    return runner_mod.Options(**base)


def node(text="", *, desc="", rid="", clickable=True, enabled=True, checked=False, checkable=False,
         bounds=(0, 0, 200, 100)) -> Node:
    return Node(text=text, content_desc=desc, resource_id=rid, clickable=clickable, checkable=checkable,
                enabled=enabled, checked=checked, bounds=bounds)


def frame(nodes, label="f", activity="") -> Frame:
    return Frame(label=label, activity=activity, nodes=list(nodes), screenshot=f"{label}.png")


def request(expected="", *, title="测试项", package="com.fake.reader", sidecar=None, rid="T1",
            page="", hints=None, entry="") -> Request:
    item = Request(request_id=rid, title=title, expected_text=expected, target_package=package,
                   hints=list(hints or []), row_no=1, page=page, entry=entry)
    item.sidecar = sidecar  # type: ignore[attr-defined]
    return item


def plan_json(steps, signature=()) -> str:
    return json.dumps({"steps": steps, "page_signature": list(signature)}, ensure_ascii=False)


FIXTURE = {
    "package": "com.fake.reader",
    "start": "home",
    "screens": {
        "home": {
            "activity": "com.fake.reader/.MainActivity",
            "nodes": [{"text": "书架", "clickable": True, "bounds": [0, 0, 300, 100]},
                      {"text": "推送通知", "checkable": True, "checked": True, "clickable": True,
                       "bounds": [0, 200, 300, 300]}],
            "edges": {},
        }
    },
}


def backend(fixture=None) -> FakeBackend:
    return FakeBackend(package="com.fake.reader", fixture=fixture or FIXTURE)


class GroundingTests(unittest.TestCase):
    def test_two_candidates_are_not_clicked(self):
        hits = ground(frame([node("编辑", bounds=(0, 0, 200, 100)), node("编辑", bounds=(0, 400, 200, 500))]), "编辑")
        self.assertEqual(len(hits), 2)
        self.assertIsNone(pick(hits), "多候选必须返回 None，让上层报出去而不是点第一个")

    def test_disabled_duplicate_still_ambiguous(self):
        hits = ground(frame([node("编辑"), node("编辑", enabled=False)]), "编辑")
        self.assertIsNotNone(pick(hits), "只有一个可用时允许定位")

    def test_only_clickable_matched_for_tap(self):
        self.assertEqual(ground(frame([node("设置", clickable=False)]), "设置"), [])

    def test_text_on_child_resolves_to_smallest_clickable_row(self):
        # 真机常见形态：行是 FrameLayout（可点），文字在它里面的 TextView（不可点）
        rows = [node(rid="com.x:id/row_a", clickable=True, bounds=(0, 200, 1080, 360)),
                node("通知", clickable=False, bounds=(40, 240, 400, 320)),
                node(rid="com.x:id/row_b", clickable=True, bounds=(0, 360, 1080, 520)),
                node("通知", clickable=False, bounds=(40, 400, 400, 480))]
        hits = ground(frame(rows), "通知")
        self.assertEqual(len(hits), 2, "同名文字出现在两个行上仍然是歧义，不能点第一个")
        self.assertEqual([item.node.resource_id for item in hits],
                         ["com.x:id/row_a", "com.x:id/row_b"], "候选要落在能点的那个容器上")

    def test_same_text_twice_in_one_row_counts_once(self):
        rows = [node(rid="com.x:id/row", clickable=True, bounds=(0, 200, 1080, 360)),
                node("通知", clickable=False, bounds=(40, 240, 300, 300)),
                node("通知 未读", clickable=False, bounds=(40, 300, 300, 350))]
        self.assertEqual(len(ground(frame(rows), "通知")), 1)

    def test_nested_clickables_pick_the_inner(self):
        rows = [node(rid="com.x:id/card", clickable=True, bounds=(0, 0, 1080, 800)),
                node(rid="com.x:id/btn", clickable=True, bounds=(80, 300, 400, 420)),
                node("保存", clickable=False, bounds=(150, 330, 330, 390))]
        hits = ground(frame(rows), "保存")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].node.resource_id, "com.x:id/btn", "取最小的可点容器，别整卡点下去")

    def test_resource_id_and_desc_prefixes(self):
        f = frame([node(rid="com.x:id/btn_ok"), node(desc="返回上一级")])
        self.assertEqual(len(ground(f, "id/btn_ok")), 1)
        self.assertEqual(len(ground(f, "desc/返回")), 1)

    def test_real_uiautomator_xml_parses(self):
        xml = ('<hierarchy rotation="0"><node index="0" text="我的" resource-id="com.x:id/tab" '
               'class="android.widget.TextView" package="com.x" content-desc="" checkable="false" '
               'checked="false" enabled="true" focusable="false" focused="false" scrollable="false" '
               'clickable="true" long-clickable="false" password="false" selected="false" '
               'bounds="[720,2040][1080,2160]" /></hierarchy>')
        nodes = parse_uiautomator(xml)
        self.assertEqual(nodes[0].text, "我的")
        self.assertEqual(nodes[0].bounds, (720, 2040, 1080, 2160))
        self.assertTrue(nodes[0].clickable)
        self.assertEqual(nodes[0].center(), (900, 2100))


class PlanValidationTests(unittest.TestCase):
    def parse(self, payload, caps=("observe", "tap", "type", "back", "scroll", "launch")):
        return plan_mod.parse_plan(payload, request_id="T1", target_package="com.fake.reader",
                                   capabilities=caps)

    def test_coordinates_rejected(self):
        with self.assertRaises(plan_mod.PlanError):
            self.parse({"steps": [{"id": "s1", "action": "tap", "x": 120, "y": 880}]})

    def test_assertions_in_plan_rejected(self):
        with self.assertRaises(plan_mod.PlanError):
            self.parse({"steps": [{"id": "s1", "action": "tap", "find": "设置"}],
                        "assertions": [{"type": "exists", "subject": "推送"}]})

    def test_shell_command_rejected(self):
        with self.assertRaises(plan_mod.PlanError):
            self.parse({"steps": [{"id": "s1", "action": "tap", "find": "设置", "shell": "input tap 1 2"}]})

    def test_unknown_action_rejected(self):
        with self.assertRaises(plan_mod.PlanError):
            self.parse({"steps": [{"id": "s1", "action": "long_press", "find": "设置"}]})

    def test_action_not_in_capabilities_rejected(self):
        with self.assertRaises(plan_mod.PlanError):
            self.parse({"steps": [{"id": "s1", "action": "type", "text": "abc"}]},
                       caps=("observe", "tap", "back", "scroll", "launch", "wait", "screenshot"))

    def test_launch_other_package_rejected(self):
        with self.assertRaises(plan_mod.PlanError):
            self.parse({"steps": [{"id": "s1", "action": "launch", "find": "com.other.app"}]})

    def test_empty_steps_allowed_when_already_there(self):
        plan_obj = self.parse({"steps": []})
        self.assertEqual(plan_obj.steps, [])

    def test_too_many_steps_rejected(self):
        steps = [{"id": f"s{i}", "action": "back"} for i in range(1, 14)]
        with self.assertRaises(plan_mod.PlanError):
            self.parse({"steps": steps})

    def test_markdown_fenced_json_accepted(self):
        text = "```json\n" + plan_json([{"id": "s1", "action": "back"}]) + "\n```"
        self.assertEqual(plan_mod.build_plan(text, request_id="T1", target_package="",
                                             capabilities=("back",)).steps[0].action, "back")

    def test_garbage_raises(self):
        with self.assertRaises(plan_mod.PlanError):
            plan_mod.build_plan("我需要更多信息才能回答。", request_id="T1", target_package="",
                                capabilities=("back",))


class DeriveAssertionTests(unittest.TestCase):
    def test_switch_state_preferred_over_plain_text(self):
        found = check_mod.derive_assertions("“推送通知”开关处于打开状态").deterministic
        self.assertEqual([item.kind for item in found], ["state_checked"])
        self.assertEqual(found[0].target, "推送通知")

    def test_noun_strips_trailing_switch_word(self):
        found = check_mod.derive_assertions("推送开关默认打开").deterministic
        self.assertEqual(found[0].target, "推送")

    def test_quoted_literal_only(self):
        found = check_mod.derive_assertions("首页显示“扫一扫”").deterministic
        self.assertEqual((found[0].kind, found[0].target), ("text_contains", "扫一扫"))

    def test_absent_phrase(self):
        found = check_mod.derive_assertions("列表里没有“测试水印”").deterministic
        self.assertEqual(found[0].kind, "absent")

    def test_subjective_row_needs_model(self):
        result = check_mod.derive_assertions("页面显示正常")
        self.assertEqual(result.deterministic, [])
        self.assertTrue(result.wants_model)

    def test_sidecar_column_wins(self):
        sidecar = check_mod.Assertion("count_min", target="已下载", expected="5")
        result = check_mod.derive_assertions("显示“已下载”列表", sidecar=sidecar)
        self.assertEqual(result.deterministic[0].kind, "count_min")
        self.assertEqual(result.deterministic[0].origin, "table_column")

    def test_no_invented_expected_value(self):
        # 原文里没有的字面量不能变成断言
        result = check_mod.derive_assertions("价格显示正确")
        self.assertEqual(result.deterministic, [])


class EvaluateTests(unittest.TestCase):
    def setUp(self):
        self.f = frame([node("推送通知", checked=True, checkable=True), node("夜间模式", checked=False, checkable=True),
                        node("已下载 3 项", clickable=False), node("已下载 4 项", clickable=False)])

    def run_case(self, assertion):
        return check_mod.evaluate(assertion, self.f)

    def test_state_checked_pass_and_fail(self):
        self.assertEqual(self.run_case(check_mod.Assertion("state_checked", "推送通知")).status, PASS)
        self.assertEqual(self.run_case(check_mod.Assertion("state_checked", "夜间模式")).status, FAIL_PRODUCT)

    def test_missing_target_is_product_failure(self):
        self.assertEqual(self.run_case(check_mod.Assertion("state_checked", "儿童模式")).status, FAIL_PRODUCT)

    def test_absent(self):
        self.assertEqual(self.run_case(check_mod.Assertion("absent", "水印")).status, PASS)
        self.assertEqual(self.run_case(check_mod.Assertion("absent", "推送通知")).status, FAIL_PRODUCT)

    def test_count_min(self):
        self.assertEqual(self.run_case(check_mod.Assertion("count_min", "已下载", "2")).status, PASS)
        self.assertEqual(self.run_case(check_mod.Assertion("count_min", "已下载", "9")).status, FAIL_PRODUCT)

    def test_empty_tree_is_uncertain_not_fail(self):
        result = check_mod.evaluate(check_mod.Assertion("exists", "推送通知"), frame([], label="empty"))
        self.assertEqual(result.status, UNCERTAIN, "抓不到树是工具问题，不能算产品失败")

    def test_page_signature_mismatch_is_uncertain(self):
        result = check_mod.check_page_signature(["关于本页"], self.f)
        self.assertEqual((result.status, result.layer), (UNCERTAIN, "path"))


class RunnerTests(unittest.TestCase):
    def test_happy_path_single_plan_call(self):
        provider = MockProvider([plan_json([{"id": "s1", "action": "tap", "find": "书架"}], ["书架", "推送通知"])])
        result = runner_mod.run_request(request("首页显示“书架”"), backend(), provider, opts=opts())
        self.assertEqual((result.status, result.llm_calls, result.repairs), (PASS, 1, 0))
        self.assertEqual([c.verdict_source for c in result.checks], [LOCAL, LOCAL])
        self.assertEqual([c.layer for c in result.checks], ["path", "product"])

    def test_reset_is_skipped_when_host_already_reset(self):
        """宿主（Munk 的 start_state）已经复位过，我们就不能再 force-stop/启动第二次。"""
        device = backend()
        provider = MockProvider([plan_json([{"id": "s1", "action": "tap", "find": "书架"}], ["书架", "推送通知"])])
        result = runner_mod.run_request(request("首页显示“书架”"), device, provider, opts=opts(reset_first=False))
        self.assertEqual(result.status, PASS, "不复位也该走得到终点屏")
        self.assertEqual([a for a in device.actions
                          if a == "reset" or a.startswith(("launch:", "entry:"))], [])

    def test_malformed_response_then_repair(self):
        provider = MockProvider(["抱歉我不确定", plan_json([{"id": "s1", "action": "back"}], ["书架"])])
        result = runner_mod.run_request(request("首页显示“书架”"), backend(), provider, opts=opts())
        self.assertEqual((result.status, result.llm_calls), (PASS, 2))

    def test_both_plan_attempts_bad_is_automation_error(self):
        provider = MockProvider(["not json at all", "still not json"])
        result = runner_mod.run_request(request("首页显示“书架”"), backend(), provider, opts=opts())
        self.assertEqual(result.status, ERROR_AUTOMATION)
        self.assertEqual(result.checks, [], "走位都没成，不许产出任何判定")

    def test_midrun_repair_keeps_executed_steps(self):
        provider = MockProvider([
            plan_json([{"id": "s1", "action": "tap", "find": "不存在的按钮"},
                       {"id": "s2", "action": "tap", "find": "书架"}]),
            plan_json([{"id": "r1", "action": "tap", "find": "书架"}], ["推送通知"]),
        ])
        result = runner_mod.run_request(request("“推送通知”开关处于打开状态"), backend(), provider, opts=opts(max_repairs=2))
        self.assertEqual((result.status, result.repairs, result.llm_calls), (PASS, 1, 2))
        self.assertEqual([rec.step.step_id for rec in result.records], ["s1", "r1"])

    def test_repairs_are_capped(self):
        bad = plan_json([{"id": "s1", "action": "tap", "find": "书架"},
                         {"id": "s2", "action": "tap", "find": "永远不存在"}])
        provider = MockProvider([bad] * 6)
        result = runner_mod.run_request(request("“推送通知”开关处于打开状态"), backend(), provider, opts=opts(max_repairs=2))
        self.assertEqual(result.status, ERROR_AUTOMATION)
        self.assertEqual(result.repairs, 2)
        self.assertIn("修正 2 次", result.reason)

    def test_ambiguous_target_never_clicks_first(self):
        fixture = {"package": "com.fake.reader", "start": "home", "screens": {"home": {
            "activity": "com.fake.reader/.Main",
            "nodes": [{"text": "编辑", "clickable": True, "bounds": [0, 0, 200, 100]},
                      {"text": "编辑", "clickable": True, "bounds": [0, 400, 200, 500]}],
            "edges": {}}}}
        provider = MockProvider([plan_json([{"id": "s1", "action": "tap", "find": "编辑"}])] * 5)
        result = runner_mod.run_request(request("显示“编辑”"), backend(fixture), provider, opts=opts(max_repairs=1))
        self.assertEqual(result.status, ERROR_AUTOMATION)
        self.assertEqual(result.records[0].candidate_count, 2)
        self.assertEqual(len(result.checks), 0, "多候选导致没走到目标屏时，不能给出任何绿")

    def test_wrong_app_after_reset_is_environment_block(self):
        fixture = {"package": "com.fake.reader", "start": "home", "screens": {"home": {
            "activity": "com.android.settings/.Settings", "nodes": [{"text": "Wi-Fi", "clickable": True}],
            "edges": {}}}}
        provider = MockProvider([plan_json([])])
        result = runner_mod.run_request(request("首页显示“书架”"), backend(fixture), provider, opts=opts())
        self.assertEqual(result.status, BLOCKED_ENVIRONMENT)
        self.assertEqual(result.llm_calls, 0, "环境不通时不该先花模型调用")

    def test_signature_mismatch_yields_uncertain_not_fail_product(self):
        provider = MockProvider([plan_json([{"id": "s1", "action": "tap", "find": "书架"}], ["根本不在屏幕上的特征"])])
        result = runner_mod.run_request(request("“推送通知”开关处于打开状态"), backend(), provider, opts=opts())
        self.assertEqual(result.status, UNCERTAIN)
        self.assertIn("不能据此判产品失败", result.reason)

    def test_model_graded_row_is_flagged_and_not_local(self):
        provider = MockProvider([
            plan_json([{"id": "s1", "action": "tap", "find": "书架"}], ["书架"]),
            json.dumps({"status": "PASS", "reason": "图标清晰"}, ensure_ascii=False),
        ])
        result = runner_mod.run_request(request("图标清晰、排版正常"), backend(), provider, opts=opts())
        graded = [c for c in result.checks if c.layer == "product"]
        self.assertEqual([c.verdict_source for c in graded], [MODEL])
        self.assertEqual(result.status, PASS)
        self.assertTrue(any("不计入通过率" in c.reason or c.verdict_source == MODEL for c in graded))

    def test_model_uncertain_reason_does_not_claim_local_assertions_passed(self):
        provider = MockProvider([
            plan_json([{"id": "s1", "action": "tap", "find": "书架"}], ["书架"]),
            json.dumps({"status": "UNCERTAIN", "reason": "仅提供文字列表，未见实际界面排版效果"}, ensure_ascii=False),
        ])
        result = runner_mod.run_request(request("图标清晰、排版正常"), backend(), provider, opts=opts())
        graded = [c for c in result.checks if c.layer == "product"]
        self.assertEqual([c.verdict_source for c in graded], [MODEL], "这一行必须走模型计分，否则测不到本次修的那条分支")
        self.assertEqual(result.status, UNCERTAIN)
        self.assertNotIn("全部通过", result.reason)
        self.assertIn("仅提供文字列表", result.reason)

    def test_model_grade_failures_become_human(self):
        provider = MockProvider([
            plan_json([{"id": "s1", "action": "tap", "find": "书架"}], ["书架"]),
        ])
        def explode(**kwargs):
            raise LlmError("401")
        provider.chat = lambda **kwargs: explode() if provider.calls >= 1 else MockProvider.chat(provider, **kwargs)
        result = runner_mod.run_request(request("页面显示正常"), backend(), provider, opts=opts())
        graded = [c for c in result.checks if c.layer == "product"]
        self.assertEqual(graded[0].verdict_source, HUMAN, "模型通道挂了要留人工，不能报产品失败")
        self.assertEqual(result.status, UNCERTAIN)

    def test_model_grade_can_be_disabled(self):
        provider = MockProvider([plan_json([{"id": "s1", "action": "tap", "find": "书架"}], ["书架"])])
        result = runner_mod.run_request(request("页面显示正常"), backend(), provider,
                                        opts=opts(grade_with_model=False))
        self.assertEqual([c.verdict_source for c in result.checks if c.layer == "product"], [HUMAN])

    def test_llm_error_from_channel_does_not_become_fail_product(self):
        class Dead:
            calls = 0
            def chat(self, **kwargs):
                raise LlmError("连不上模型")
        result = runner_mod.run_request(request("首页显示“书架”"), backend(), Dead(), opts=opts())
        self.assertEqual(result.status, ERROR_AUTOMATION)


class SummaryTests(unittest.TestCase):
    def build(self, rid, status, sources):
        checks = [check_mod.CheckResult("c", "e", "a", status, source, "", layer="product")
                  for source in sources]
        return RunResult(request=request(rid=rid), plan=None, checks=checks, status=status)

    def test_model_graded_rows_excluded_from_denominator(self):
        rows = [self.build("A", PASS, [LOCAL]), self.build("B", FAIL_PRODUCT, [LOCAL]),
                self.build("C", PASS, [MODEL]), self.build("D", UNCERTAIN, [HUMAN]),
                self.build("E", ERROR_AUTOMATION, [])]
        totals = summarize(rows)
        self.assertEqual((totals["locally_judged"], totals["passed"], totals["failed_product"]), (2, 1, 1))
        self.assertEqual(totals["pass_rate"], 0.5)
        self.assertEqual(totals["model_graded_rows"], 1)
        self.assertEqual(totals["human_rows"], 1)
        self.assertEqual(totals["automation_rows"], 1)
        self.assertIn("分母", totals["pass_rate_note"])

    def test_empty_local_set_has_no_pass_rate(self):
        totals = summarize([self.build("C", PASS, [MODEL])])
        self.assertIsNone(totals["pass_rate"])
        self.assertEqual(totals["locally_judged"], 0)


class TableTests(unittest.TestCase):
    def write(self, text):
        path = OUT / "test_table.csv"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def test_missing_expected_column_warns(self):
        path = self.write("编号,点检项\n001,首页扫一扫\n")
        requests, warnings = table_mod.load_requests(path)
        self.assertTrue(any("预期结果" in item for item in warnings))
        self.assertEqual(requests[0].expected_text, "")

    def test_column_aliases(self):
        path = self.write("用例编号,检查项,预期,步骤,断言类型,断言目标,期望值\n"
                          "C1,推送,默认打开,我的>设置,state_checked,推送通知,true\n")
        requests, warnings = table_mod.load_requests(path, target_package="com.x")
        self.assertEqual(warnings, [])
        self.assertEqual(requests[0].request_id, "C1")
        self.assertEqual(requests[0].sidecar.kind, "state_checked")
        self.assertEqual(requests[0].sidecar.target, "推送通知")

    def test_page_key_prefers_explicit_column_then_module(self):
        path = self.write("编号,模块,目标页,点检项,预期结果\n"
                          "001,首页,设置页,推送开关,“推送通知”处于打开状态\n"
                          "002,首页,,图标,显示“书架”\n")
        requests, warnings = table_mod.load_requests(path)
        self.assertEqual(warnings, [])
        self.assertEqual([item.page for item in requests], ["设置页", "首页"])

    def test_entry_column_is_read_and_sanitised(self):
        path = self.write("编号,点检项,预期结果,入口\n"
                          "001,亮度,页面显示“亮度”,android.settings.DISPLAY_SETTINGS\n"
                          "002,组件,页面显示“书架”,com.fake.reader/.Bookshelf\n"
                          "003,危险,页面显示“书架”,am start -a foo; rm -rf /\n")
        requests, warnings = table_mod.load_requests(path)
        self.assertEqual(requests[0].entry, "android.settings.DISPLAY_SETTINGS")
        self.assertEqual(requests[1].entry, "com.fake.reader/.Bookshelf")
        self.assertEqual(requests[2].entry, "")
        self.assertTrue(any("入口写法不合法" in item for item in warnings))

    def test_unknown_assert_type_warns_and_falls_back(self):
        path = self.write("编号,点检项,预期结果,断言类型\n001,扫一扫,显示“扫一扫”,magic\n")
        requests, warnings = table_mod.load_requests(path)
        self.assertTrue(any("断言类型不认识" in item for item in warnings))
        self.assertIsNone(requests[0].sidecar)

    def test_fingerprint_changes_when_text_edited(self):
        path = self.write("编号,点检项,预期结果\n001,推送,“推送通知”开关打开\n")
        before = table_mod.load_requests(path)[0][0].origin_fingerprint
        path.write_text("编号,点检项,预期结果\n001,推送,“推送通知”开关关闭\n", encoding="utf-8")
        after = table_mod.load_requests(path)[0][0].origin_fingerprint
        self.assertNotEqual(before, after)


class TablePlanTests(unittest.TestCase):
    """表 → raw_plan：页面导入和命令行推表必须产同一个结构（`pointcheck.table_plan`）。"""

    def test_text_parsing_matches_file_loading(self):
        path = FIXTURES / "device_settings_table.csv"
        by_text, warn_text = table_mod.parse_requests(path.read_text(encoding="utf-8-sig"))
        by_file, warn_file = table_mod.load_requests(path)
        self.assertEqual([item.request_id for item in by_text], [item.request_id for item in by_file])
        self.assertEqual(warn_text, warn_file)

    def test_quoted_newline_survives_text_parsing(self):
        """按文本读表是页面导入的入口，带换行的引号单元格不能被拆成两行。"""
        requests, warnings = table_mod.parse_requests('编号,点检项,预期结果\n001,"扫码\n入口",显示“扫一扫”\n')
        self.assertEqual(warnings, [])
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0].title, "扫码\n入口")

    def test_gbk_table_decodes(self):
        raw = "编号,点检项,预期结果\n001,亮度,页面显示“亮度”\n".encode("gbk")
        requests, warnings = table_mod.requests_from_bytes(raw)
        self.assertEqual(warnings, [])
        self.assertEqual(requests[0].title, "亮度")

    def test_other_encoding_raises_instead_of_reading_mojibake(self):
        with self.assertRaises(UnicodeDecodeError):
            table_mod.decode_table("编号,点检项\n001,亮度\n".encode("utf-16"))

    def test_sidecar_and_entry_reach_source_metadata(self):
        requests, warnings = table_mod.parse_requests(
            "编号,模块,目标页,入口,点检项,操作步骤,预期结果,断言类型,断言目标,期望值,提示\n"
            "010,显示,显示,android.settings.DISPLAY_SETTINGS,能调亮度,,页面显示“亮度”,exists,亮度,,入口直达\n")
        self.assertEqual(warnings, [])
        case = table_plan_mod.to_case(requests[0])
        self.assertEqual(case["source_metadata"]["entry"], "android.settings.DISPLAY_SETTINGS")
        self.assertEqual(case["source_metadata"]["assert_type"], "exists")
        self.assertEqual(case["source_metadata"]["assert_target"], "亮度")
        self.assertEqual(case["preconditions"], ["显示", "入口直达"])
        self.assertEqual(case["expected"], ["页面显示“亮度”"])

    def test_raw_plan_carries_what_the_importer_requires(self):
        requests, _ = table_mod.load_requests(FIXTURES / "device_settings_table.csv")
        plan = table_plan_mod.raw_plan_from(requests, plan_id="settings")
        self.assertEqual(plan["source"], table_plan_mod.PLAN_SOURCE)
        self.assertEqual(len(plan["cases"]), len(requests))
        for case in plan["cases"]:
            for field in ("case_id", "title", "intent", "runner_goal"):
                self.assertTrue(str(case.get(field, "")).strip(), f"{field} 为空会被 importer 打回")
            self.assertEqual(case["start_state"], {"mode": "reset"})
            self.assertTrue(all(isinstance(value, str) for value in case["source_metadata"].values()),
                            "上游 source_metadata 是 dict[str, str]，塞 int 会在 importer 里炸")


def xml_escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def column_name(index: int) -> str:
    name = ""
    index += 1
    while index:
        index, remainder = divmod(index - 1, 26)
        name = chr(65 + remainder) + name
    return name


def xlsx_package(sheet_inner: str, shared_inner: str = "") -> bytes:
    """手写一个合法的最小 xlsx：只带一个工作表，够测读取路径，也不引第三方依赖。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            '</Types>')
        archive.writestr(
            "_rels/.rels",
            '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            '</Relationships>')
        archive.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<sheets><sheet name="点检表" sheetId="1" r:id="rId1"/></sheets></workbook>')
        archive.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            '</Relationships>')
        archive.writestr(
            "xl/worksheets/sheet1.xml",
            '<?xml version="1.0"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            f'<sheetData>{sheet_inner}</sheetData></worksheet>')
        if shared_inner:
            archive.writestr(
                "xl/sharedStrings.xml",
                '<?xml version="1.0"?><sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                f'count="1" uniqueCount="1">{shared_inner}</sst>')
    return buf.getvalue()


def xlsx_bytes(rows: list[list[str]]) -> bytes:
    """文本表 → xlsx 字节，走 sharedStrings（Excel 存中文表就是这样）。"""
    shared: list[str] = []
    body: list[str] = []
    for row_no, row in enumerate(rows, start=1):
        cells = []
        for column, value in enumerate(row):
            if not value:
                continue
            if value not in shared:
                shared.append(value)
            cells.append(f'<c r="{column_name(column)}{row_no}" t="s"><v>{shared.index(value)}</v></c>')
        body.append(f'<row r="{row_no}">{"".join(cells)}</row>')
    shared_inner = "".join(f'<si><t xml:space="preserve">{xml_escape(value)}</t></si>' for value in shared)
    return xlsx_package("".join(body), shared_inner)


class XlsxTests(unittest.TestCase):
    """零依赖 xlsx 读取：要覆盖的是 Excel 真会交出来的那几种单元格。"""

    def test_shared_strings_round_trip(self):
        raw = xlsx_bytes([["编号", "点检项"], ["001", "能看到WLAN"]])
        self.assertTrue(xlsx_mod.looks_like_xlsx(raw))
        self.assertEqual(xlsx_mod.sheet_rows(raw), [["编号", "点检项"], ["001", "能看到WLAN"]])

    def test_rich_text_runs_are_concatenated(self):
        """单元格里有半截加粗 → <si> 被拆成多个 <r><t>，只取第一个会把文案读断。"""
        sheet = '<row r="1"><c r="A1" t="s"><v>0</v></c></row>'
        shared = '<si><r><rPr><b/></rPr><t>页面</t></r><r><t>显示“WLAN”</t></r></si>'
        self.assertEqual(xlsx_mod.sheet_rows(xlsx_package(sheet, shared)), [["页面显示“WLAN”"]])

    def test_inline_and_plain_cells(self):
        sheet = ('<row r="1"><c r="A1" t="inlineStr"><is><t>直接写的</t></is></c>'
                 '<c r="B1"><v>1.0</v></c>'
                 '<c r="C1" t="b"><v>1</v></c>'
                 '<c r="D1" t="str"><v>=A1 的结果</v></c></row>')
        self.assertEqual(xlsx_mod.sheet_rows(xlsx_package(sheet)),
                         [["直接写的", "1", "TRUE", "=A1 的结果"]])

    def test_sparse_columns_keep_their_positions(self):
        """Excel 只存有内容的格子：C 列必须还落在下标 2，不然整表列映射会错位。"""
        sheet = '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="D1" t="s"><v>0</v></c></row>'
        self.assertEqual(xlsx_mod.sheet_rows(xlsx_package(sheet, '<si><t>值</t></si>')), [["值", "", "", "值"]])

    def test_not_a_zip_is_readable_error(self):
        with self.assertRaises(xlsx_mod.XlsxError):
            xlsx_mod.sheet_rows(b"PK\x03\x04 followed by nothing zip-like")

    def test_dtd_is_refused(self):
        """标准库解析器会展开内部实体，所以带 DTD 的 part 直接拒，不指望解析器兜。"""
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            archive.writestr("xl/workbook.xml",
                             '<?xml version="1.0"?><!DOCTYPE w [<!ENTITY x "y">]>'
                             '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"/>')
        with self.assertRaises(xlsx_mod.XlsxError):
            xlsx_mod.sheet_rows(buf.getvalue())

    def test_table_reads_xlsx_bytes_like_the_same_csv(self):
        rows = [["编号", "模块", "点检项", "预期结果", "断言类型", "断言目标"],
                ["001", "WLAN", "能看到WLAN", "页面显示“WLAN”", "exists", "WLAN"]]
        text = "\n".join(",".join(row) for row in rows) + "\n"
        from_csv, warn_csv = table_mod.requests_from_bytes(text.encode("utf-8"))
        from_xlsx, warn_xlsx = table_mod.requests_from_bytes(xlsx_bytes(rows))
        self.assertEqual(warn_xlsx, warn_csv)
        self.assertEqual([(item.request_id, item.title, item.expected_text, item.sidecar.target)
                          for item in from_xlsx],
                         [(item.request_id, item.title, item.expected_text, item.sidecar.target)
                          for item in from_csv])

    def test_renamed_xls_is_not_mistaken_for_a_table(self):
        """.xls 是另一套二进制，读不了就得说清楚，不能糊成一表空行。"""
        with self.assertRaises((UnicodeDecodeError, xlsx_mod.XlsxError)):
            table_mod.requests_from_bytes(b"\xd0\xcf\x11\xe0\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00")

    def test_a_third_party_produced_xlsx_reads_like_the_same_table(self):
        """`fixtures/pointcheck_real.xlsx` 是 openpyxl 产的，不是本包的 writer：
        合并大标题压在第一行、表头在第 2 行、单元格内有换行、后面还挂一个不该读的 sheet。"""
        requests, warnings = table_mod.requests_from_bytes((FIXTURES / "pointcheck_real.xlsx").read_bytes())
        self.assertEqual(len(requests), 10)
        self.assertTrue(any("表头在第 2 行" in item for item in warnings), warnings)
        self.assertIn("\n", requests[1].expected_text, "单元格内换行不能被读成两行")
        self.assertIsNone(requests[-1].sidecar)
        self.assertTrue(all("垃圾行" not in item.title for item in requests), "第二个 sheet 不能混进来")

    def test_leading_zero_case_id_becomes_a_number(self):
        """Excel 把"001"存成数字 1 时只能拿回"1"——零依赖读法的边界，钉住而不是假装没有。"""
        requests, _ = table_mod.requests_from_bytes((FIXTURES / "pointcheck_real.xlsx").read_bytes())
        self.assertEqual(requests[0].request_id, "1")
        self.assertEqual(requests[0].row_no, 3)  # 大标题占了第 1 行，表头在第 2 行


class TableGuardsTests(unittest.TestCase):
    """格式不对的表要拒在门口：静默导出一串"第 N 行"比报错难查得多。"""

    def test_header_below_a_title_row(self):
        requests, warnings = table_mod.parse_requests(
            "XX 产品点检表,,,,\n,,,,\n编号,模块,点检项,预期结果\n001,WLAN,能看到WLAN,页面显示“WLAN”\n")
        self.assertEqual([item.request_id for item in requests], ["001"])
        self.assertEqual(requests[0].title, "能看到WLAN")
        self.assertTrue(any("表头在第 3 行" in item for item in warnings), warnings)

    def test_unrecognisable_header_raises(self):
        with self.assertRaises(table_mod.TableFormatError):
            table_mod.parse_requests("用例,检查内容,结果\n001,能看到WLAN,有WLAN\n")

    def test_footer_note_row_is_dropped_with_warning(self):
        requests, warnings = table_mod.parse_requests(
            "编号,模块,点检项,预期结果\n001,WLAN,能看到WLAN,页面显示“WLAN”\n\n备注,备注：本表由测试组提供,,\n")
        self.assertEqual([item.request_id for item in requests], ["001"])
        self.assertTrue(any("第 4 行" in item and "未导入" in item for item in warnings), warnings)

    def test_blank_rows_are_dropped_without_shifting_row_numbers(self):
        requests, warnings = table_mod.parse_requests(
            "编号,点检项,预期结果\n001,亮度,页面显示“亮度”\n002,音量,页面显示“声音”\n")
        self.assertEqual([item.row_no for item in requests], [2, 3])
        self.assertEqual(warnings, [])
        spaced, warn_spaced = table_mod.parse_rows([[], ["编号", "点检项", "预期结果"], [], [],
                                                    ["001", "亮度", "页面显示“亮度”"], []])
        self.assertEqual([item.row_no for item in spaced], [5])
        self.assertEqual([item for item in warn_spaced if "未导入" in item], [], "空行不该被当成一行废数据报出来")
        self.assertTrue(any("表头在第 2 行" in item for item in warn_spaced), warn_spaced)

    def test_duplicate_case_id_warns_before_upstream_renames_it(self):
        _, warnings = table_mod.parse_requests(
            "编号,点检项,预期结果\n001,亮度,页面显示“亮度”\n001,音量,页面显示“声音”\n")
        self.assertTrue(any("重复" in item and "case-" in item for item in warnings), warnings)

    def test_long_table_prices_itself_out(self):
        text = "编号,点检项,预期结果\n" + "".join(
            f"{index:03d},点检项{index},显示{index}\n" for index in range(1, 52))
        requests, warnings = table_mod.parse_requests(text)
        self.assertEqual(len(requests), 51)
        self.assertTrue(any("51 行" in item for item in warnings), warnings)

    def test_orphan_expected_value_says_which_column_shifted(self):
        # 少一个逗号时右边整体左移：提示落进"期望值"，而期望值没配断言类型就没人读——静默，所以必须报出来
        header = ["编号", "模块", "目标页", "入口", "点检项", "操作步骤", "预期结果", "断言类型", "断言目标", "期望值", "提示"]
        row = ["010", "显示", "显示", "android.settings.DISPLAY_SETTINGS", "排版不错位", "入口直达", "条目对齐", "", "", "", "只给人看的说明"]
        self.assertEqual(table_mod.parse_rows([header, row])[1], [])
        shifted = row[:9] + [row[10]]  # 少掉一格，说明挪到期望值
        _, warnings = table_mod.parse_rows([header, shifted])
        self.assertTrue(any("期望值" in item and "断言类型" in item and "少一列" in item for item in warnings), warnings)

    def test_shipped_pointcheck_table_imports_without_warnings(self):
        csv_path = PKG / "tables" / "settings.csv"
        if not csv_path.exists():
            self.skipTest("仓内点检表不在这台机器上")
        requests, warnings = table_mod.parse_requests(csv_path.read_text(encoding="utf-8-sig"))
        self.assertEqual(warnings, [], "点检表自己有列对不上的行时，报告里的期望值就是错位的")
        self.assertEqual([item.request_id for item in requests],
                         ["001", "002", "003", "004", "005", "006", "007", "008", "009", "010"])
        hinted = {item.request_id: item.hints for item in requests}
        self.assertTrue(any("主观行" in text for text in hinted["010"]), "010 的提示要落在提示列，不是期望值")


def fake_import_plan(calls, kwargs):
    """替上游 `PlanImportService` 记账并回一个够用形状的 plan：导入、生成两条路由共用。"""
    calls.append(kwargs)
    plan = SimpleNamespace(app_id=kwargs["app_id"], plan_id="plan_fake", name=kwargs["name"],
                           source="plan_import", version="1",
                           cases=[{} for _ in kwargs["raw_plan"]["cases"]])
    return SimpleNamespace(plan=plan, plan_path="/tmp/plan_fake.json")


def mount_pointcheck_router(import_plan, **router_kwargs):
    """把点检路由挂到一个临时 client 上；导入和生成两条用例共用同一个装配。

    `import_plan` 收的是 kwargs 字典且调用时才取，用例里换掉 `self._import_plan` 才生效。
    """
    sys.path.insert(0, str(PKG / "scripts"))
    try:
        import _bootstrap
        _bootstrap.bootstrap_repo_paths()
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from pointcheck.table_import_api import build_table_import_router
    except Exception:  # noqa: BLE001 - 没挂上 Munk 的 sys.path 就跳过，不拖累离线套件
        return None
    service = SimpleNamespace(import_plan=lambda **kwargs: import_plan(kwargs))
    client = TestClient(FastAPI())
    client.app.include_router(build_table_import_router(import_service=service, **router_kwargs))
    return client


class TableImportApiTests(unittest.TestCase):
    """页面「导入」吃 CSV 的那条路由：读得出来交给上游 importer，读不出来要说人话。"""

    def setUp(self):
        self.calls = []
        self.client = mount_pointcheck_router(lambda kwargs: self._import_plan(kwargs))
        if self.client is None:
            self.skipTest("这条路由需要 Munk 仓库在 sys.path 上（含 fastapi）")

    def _import_plan(self, kwargs):
        return fake_import_plan(self.calls, kwargs)

    def _post(self, table, **kwargs):
        raw = table if isinstance(table, bytes) else table.encode("utf-8")
        body = {"app_id": "android-settings", "table_b64": base64.b64encode(raw).decode()}
        body.update(kwargs)
        return self.client.post("/v1/pointcheck/plans:import-table", json=body)

    def _raise_missing_app(self, kwargs):
        raise FileNotFoundError("app 'android-settings' not found")

    def test_table_lands_on_the_importer_and_reports_warnings(self):
        text = "编号,点检项,入口\n001,亮度,android.settings.DISPLAY_SETTINGS\n"
        # 浏览器里 FileReader.readAsDataURL 交出来的就是带前缀的这一串，路由得认
        response = self._post(text, name="settings 点检", file_name="settings.csv",
                              table_b64="data:text/csv;base64,"
                                        + base64.b64encode(text.encode("utf-8")).decode())
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()["data"]
        self.assertEqual(data["plan_id"], "plan_fake")
        self.assertEqual(data["case_count"], 1)
        self.assertTrue(any("预期结果" in item for item in data["warnings"]), "表里警告要回给页面")
        sent = self.calls[0]
        self.assertEqual(sent["file_name"], "settings.csv")
        self.assertEqual(sent["raw_plan"]["source"], table_plan_mod.PLAN_SOURCE)
        self.assertEqual(sent["raw_plan"]["cases"][0]["case_id"], "001")

    def test_undecodable_table_is_a_readable_422(self):
        response = self._post("编号,点检项\n001,亮度\n".encode("utf-16"))
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["error"]["code"], "table_encoding_unsupported")
        self.assertEqual(self.calls, [])

    def test_xlsx_from_the_page_imports_like_the_same_csv(self):
        raw = xlsx_bytes([["编号", "点检项", "预期结果"], ["001", "亮度", "页面显示“亮度”"]])
        response = self._post(raw, file_name="settings.xlsx")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["data"]["case_count"], 1)
        self.assertEqual(self.calls[0]["file_name"], "settings.xlsx")
        self.assertEqual(self.calls[0]["raw_plan"]["cases"][0]["title"], "亮度")

    def test_headerless_table_is_a_readable_422(self):
        """认不出表头就导出一串"第 N 行"，所以这条路必须是拒绝而不是警告。"""
        response = self._post("用例,检查内容,结果\n001,能看到WLAN,有WLAN\n")
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["error"]["code"], "table_header_not_found")
        self.assertIn("点检项", response.json()["error"]["message"])
        self.assertEqual(self.calls, [])

    def test_empty_table_is_a_readable_422(self):
        response = self._post("")
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["error"]["code"], "table_not_readable")

    def test_missing_app_stays_a_404_like_json_import(self):
        self._import_plan = self._raise_missing_app
        response = self._post("编号,点检项,预期结果\n001,亮度,显示“亮度”\n")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["error"]["code"], "app_not_found")

    def test_generated_cases_pass_upstream_normalisation(self):
        """过一遍 importer 自己的白名单归一化：能过就说明表导进来和 JSON 导进来是同一形状。"""
        from munk.planning.import_service import PlanImportService

        self._post("编号,模块,目标页,点检项,操作步骤,预期结果\n"
                   "001,显示,显示,能调亮度,入口直达,页面显示“亮度”\n")
        normalized = PlanImportService()._normalize_cases(self.calls[0]["raw_plan"]["cases"])  # noqa: SLF001
        self.assertEqual(normalized[0].case_id, "001")
        self.assertEqual(normalized[0].start_state.mode, "reset")
        self.assertEqual(normalized[0].source_metadata["page"], "显示")


EXAMPLE_ENTRY = "com.fake.reader/.MainActivity"


def csv_row(case_id, *, module="", page="", entry="", title="能打开", procedure="入口直达",
            expected="页面显示“首页”", assert_type="", target="", expected_value="", hint=""):
    """按我们的列顺序拼一行表，给生成侧的用例当"模型该吐出来的东西"。"""
    values = {"case_id": case_id, "module": module, "page": page, "entry": entry, "title": title,
              "procedure": procedure, "expected": expected, "assert_type": assert_type,
              "target": target, "expected_value": expected_value, "hint": hint}
    return ",".join(values[name] for name in table_mod.CANONICAL_FIELDS)


class NlTableTests(unittest.TestCase):
    """一两句话 → 表：锚点按 canonical 形状喂，本模块只判形状，语义一律留给 `parse_rows`。"""

    def test_canonical_header_and_fields_agree(self):
        self.assertEqual(tuple(table_mod.FIELD_LABELS[name] for name in table_mod.CANONICAL_FIELDS),
                         table_mod.CANONICAL_HEADER, "生成时按字段名取值，字段名和表头错一位就整表错位")

    def test_reference_tables_anchor_on_the_canonical_shape(self):
        examples = nl_table_mod.reference_tables()
        self.assertIn("settings.csv", [name for name, _ in examples], "仓里在用的表必须成为锚点")
        for name, rows in examples:
            self.assertEqual(rows[0], list(table_mod.CANONICAL_HEADER), name)
            self.assertTrue(all(len(row) == len(rows[0]) for row in rows), name)
            self.assertLessEqual(len(rows) - 1, nl_table_mod.ROWS_PER_EXAMPLE, name)

    def test_aliased_table_is_remapped_before_the_model_sees_it(self):
        rows = nl_table_mod._canonical_example(  # noqa: SLF001
            [["用例编号", "检查项", "预期"], ["A1", "能连上WLAN", "页面显示“WLAN”"]])
        self.assertEqual(rows[0], list(table_mod.CANONICAL_HEADER))
        self.assertEqual(rows[1], ["A1", "", "", "", "能连上WLAN", "", "页面显示“WLAN”", "", "", "", ""])

    def test_prompt_carries_the_rules_and_the_reference_tables(self):
        examples = [("demo.csv", [list(table_mod.CANONICAL_HEADER), csv_row("001")])]
        system, user = nl_table_mod.build_prompt("给 WLAN 设置写几行", examples=examples)
        self.assertIn(f"每行 {len(table_mod.CANONICAL_HEADER)} 格", system)
        self.assertIn("绝不编造一个入口", system, "入口只能照需求里给过的写法，不能靠模型想象")
        self.assertIn("表 demo.csv", user)
        self.assertIn("给 WLAN 设置写几行", user)

    def test_reply_is_stripped_of_fence_echoed_header_and_bad_shapes(self):
        reply = "```csv\n" + ",".join(table_mod.CANONICAL_HEADER) + "\n" + csv_row("001", entry=EXAMPLE_ENTRY) + "\n"
        reply += "少一格\n```"
        rows, warnings = nl_table_mod.rows_from_reply(reply)
        self.assertEqual([row[0] for row in rows], ["001", "少一格"])
        self.assertTrue(all(len(row) == len(table_mod.CANONICAL_HEADER) for row in rows), warnings)
        self.assertTrue(any("表头" in item for item in warnings), warnings)
        self.assertTrue(any("有 1 格" in item for item in warnings), warnings)

    def test_generated_rows_round_trip_through_the_table_reader(self):
        rows, _warnings = nl_table_mod.rows_from_reply(
            csv_row("001", entry=EXAMPLE_ENTRY) + "\n" + csv_row("002", title="能看到安装包"))
        requests, parse_warnings = table_mod.parse_rows([list(table_mod.CANONICAL_HEADER), *rows])
        self.assertEqual([item.request_id for item in requests], ["001", "002"])
        self.assertEqual(parse_warnings, [])
        self.assertEqual(requests[0].entry, EXAMPLE_ENTRY)

    def test_to_csv_is_the_table_the_page_downloads(self):
        rows, _ = nl_table_mod.rows_from_reply(csv_row("001", entry=EXAMPLE_ENTRY))
        text = nl_table_mod.to_csv(rows)
        self.assertEqual(text.splitlines()[0], ",".join(table_mod.CANONICAL_HEADER))
        self.assertEqual(table_mod.csv_rows(text)[1][3], EXAMPLE_ENTRY)

    def test_long_generation_states_its_price(self):
        reply = "\n".join(csv_row(f"{index:03d}") for index in range(1, nl_table_mod.COST_HINT_ROWS + 2))
        rows, warnings = nl_table_mod.generate_rows(MockProvider([reply]), "把所有设置页都列一遍", examples=[])
        self.assertEqual(len(rows), nl_table_mod.COST_HINT_ROWS + 1)
        self.assertTrue(any("token" in item for item in warnings), warnings)

    def test_words_and_rows_are_both_required(self):
        with self.assertRaises(ValueError):
            nl_table_mod.generate_rows(MockProvider([csv_row("001")]), "   ")
        with self.assertRaises(ValueError):
            nl_table_mod.generate_rows(MockProvider([""]), "看看首页", examples=[])


class FromWordsApiTests(unittest.TestCase):
    """`POST /v1/pointcheck/plans:from-words`：生成完仍走导入那条路，读不出一行就拒绝落库。"""

    reply = "\n".join((csv_row("001", module="网络", page="WLAN", entry=EXAMPLE_ENTRY,
                               title="WLAN 页能打开", expected="页面显示“WLAN”"),
                       csv_row("002", module="网络", page="WLAN", title="能看到已保存的网络",
                               expected="页面显示“已保存的网络”")))

    def setUp(self):
        self.calls = []
        self.provider_responses = [self.reply]
        self.channel_error = None
        self.client = mount_pointcheck_router(lambda kwargs: self._import_plan(kwargs),
                                              provider_factory=self._provider)
        if self.client is None:
            self.skipTest("这条路由需要 Munk 仓库在 sys.path 上（含 fastapi）")

    def _provider(self):
        if self.channel_error:
            raise self.channel_error
        return MockProvider(self.provider_responses), ["通道=脚本"]

    def _import_plan(self, kwargs):
        return fake_import_plan(self.calls, kwargs)

    def _raise_missing_app(self, kwargs):
        raise FileNotFoundError("app 'android-settings' not found")

    def _post(self, **kwargs):
        body = {"app_id": "android-settings", "words": "把 WLAN 相关的检查列一下"}
        body.update(kwargs)
        return self.client.post("/v1/pointcheck/plans:from-words", json=body)

    def test_generated_table_lands_on_the_same_importer(self):
        response = self._post(name="WLAN 点检")
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()["data"]
        self.assertEqual(data["plan_id"], "plan_fake")
        self.assertEqual(data["case_count"], 2)
        self.assertEqual(data["warnings"][0], "通道=脚本", "通道说明要回给页面")
        self.assertEqual(data["model_usage"], {"requests": 1})
        self.assertEqual(data["table_csv"].splitlines()[0], ",".join(table_mod.CANONICAL_HEADER))
        sent = self.calls[0]
        self.assertEqual(sent["name"], "WLAN 点检")
        self.assertEqual(sent["raw_plan"]["source"], table_plan_mod.PLAN_SOURCE)
        self.assertEqual(sent["raw_plan"]["cases"][0]["case_id"], "001")
        self.assertEqual(sent["raw_plan"]["cases"][0]["source_metadata"]["entry"], EXAMPLE_ENTRY)

    def test_default_plan_name_counts_the_rows(self):
        response = self._post()
        self.assertEqual(self.calls[0]["name"], "一句话点检（2 行）")
        self.assertEqual(response.status_code, 200, response.text)

    def test_channel_not_configured_is_a_readable_422(self):
        self.channel_error = RuntimeError("配置里没有 base_url")
        response = self._post()
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(response.json()["error"]["code"], "model_channel_unavailable")
        self.assertIn("base_url", response.json()["error"]["message"])
        self.assertEqual(self.calls, [])

    def test_model_call_failure_is_a_502(self):
        self.provider_responses = []
        response = self._post()
        self.assertEqual(response.status_code, 502, response.text)
        self.assertEqual(response.json()["error"]["code"], "model_call_failed")
        self.assertEqual(self.calls, [])

    def test_model_that_returns_nothing_is_a_readable_422(self):
        self.provider_responses = [""]
        response = self._post()
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(response.json()["error"]["code"], "table_not_generated")
        self.assertEqual(self.calls, [])

    def test_rows_without_anything_to_judge_are_refused(self):
        """生成了行却没有点检项和预期结果：落库只会是一串空壳 case，所以拒绝。"""
        self.provider_responses = [csv_row("001", module="安装", title="", expected="")]
        response = self._post()
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(response.json()["error"]["code"], "table_empty")
        self.assertEqual(self.calls, [])

    def test_missing_app_stays_a_404(self):
        self._import_plan = self._raise_missing_app
        response = self._post()
        self.assertEqual(response.status_code, 404, response.text)
        self.assertEqual(response.json()["error"]["code"], "app_not_found")

    def test_empty_words_never_reaches_the_model(self):
        response = self._post(words="   ")
        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.calls, [])


class FetchRuntimeAssetsTests(unittest.TestCase):
    """取件脚本的判据：缺件、版本不符、被 MUNK_ADB_PATH 盖过——每种都得红，且各自带一条能粘的命令。

    全部离线：把 REPO 和落点换成临时目录，不联网、不碰真那份 detect.onnx。
    """

    def setUp(self):
        sys.path.insert(0, str(PKG / "scripts"))
        try:
            import fetch_runtime_assets as fetch
        except Exception:  # noqa: BLE001 - 脚本要 _bootstrap，仓不在 sys.path 上就跳过
            self.skipTest("取件脚本需要仓内在 sys.path 上")
        self.fetch = fetch
        self.tmp = Path(tempfile.mkdtemp(prefix="pointcheck-assets-"))
        self.adb = self.tmp / "android-adb" / "macos" / "platform-tools" / "adb"
        self.archive = "platform-tools_r37.0.0-macos.zip"
        for name, value in (("REPO", self.tmp),
                            ("VERSION_CONFIG", self.tmp / "config" / "build" / "runtime-version.json"),
                            ("layout_adb", lambda target: self.adb),
                            ("_pinned_adb", lambda target: ("37.0.0", self.archive)),
                            ("ADB_ROOT", self.tmp / "android-adb"),
                            ("DOWNLOAD_DIR", self.tmp / "downloads"),
                            ("_fetch_hint", lambda *extra: " ".join(("python", "fetch_runtime_assets.py", *extra)))):
            original = getattr(fetch, name)
            setattr(fetch, name, value)
            self.addCleanup(setattr, fetch, name, original)
        (self.tmp / "downloads").mkdir(parents=True, exist_ok=True)

    def stub(self, name, value):
        original = getattr(self.fetch, name)
        setattr(self.fetch, name, value)
        self.addCleanup(setattr, self.fetch, name, original)

    def write_adb(self, revision):
        self.adb.parent.mkdir(parents=True, exist_ok=True)
        self.adb.write_text("")
        (self.adb.parent / "source.properties").write_text(f"Pkg.Revision={revision}\n", encoding="utf-8")

    def test_missing_layout_names_the_archive_and_a_pasteable_fetch(self):
        ok, detail = self.fetch.check_adb("macos")
        self.assertFalse(ok)
        self.assertIn("缺 android-adb/macos/platform-tools/adb", detail)
        self.assertIn(self.archive, detail)
        self.assertIn("--only adb", detail)
        self.assertIn("取件会先走国内镜像", detail, "缓存里没有归档时要说清第一源是镜像")

    def test_no_suggestion_asks_the_operator_to_remember_a_flag(self):
        """换一台机器没人记得参数，所以推荐命令里不许出现 --mirror：镜像优先写在源码里。"""
        for cached in (False, True):
            with self.subTest(cached=cached):
                archive = self.tmp / "downloads" / self.archive
                if cached:
                    archive.write_bytes(b"zip")
                else:
                    archive.unlink(missing_ok=True)
                self.assertNotIn("--mirror", self.fetch.check_adb("macos")[1])

    def test_a_cached_archive_drops_the_source_note(self):
        (self.tmp / "downloads" / self.archive).write_bytes(b"zip")
        ok, detail = self.fetch.check_adb("macos")
        self.assertFalse(ok)
        self.assertIn("--only adb", detail)
        self.assertNotIn("本地还没有", detail, "归档已在缓存里，别再提源的事")

    def test_wrong_revision_fails_even_when_the_file_is_there(self):
        self.write_adb("36.0.2")
        ok, detail = self.fetch.check_adb("macos")
        self.assertFalse(ok)
        self.assertIn("Pkg.Revision 是 36.0.2", detail)
        self.assertIn("--force", detail)

    def test_env_override_of_the_pinned_adb_is_a_failure(self):
        """这台机器取到位不等于用得上：resolver 先读 MUNK_ADB_PATH，指回本机 SDK 就绕开了钉版。"""
        self.write_adb("37.0.0")
        with mock.patch.dict(os.environ, {"MUNK_ADB_PATH": str(self.tmp / "sdk" / "adb")}):
            ok, detail = self.fetch.check_adb("macos")
        self.assertFalse(ok)
        self.assertIn("unset", detail)

    def test_pinned_layout_without_override_passes(self):
        self.write_adb("37.0.0")
        with mock.patch.dict(os.environ, {"MUNK_ADB_PATH": ""}):
            ok, detail = self.fetch.check_adb("macos")
        self.assertTrue(ok, detail)

    def stub_fetch(self, install):
        self.stub("_build_env", lambda: SimpleNamespace(install_android_platform_tools=install))
        self.stub("_adb_pin", lambda config_path, target: SimpleNamespace(
            version="37.0.0", url=str(config_path), sha256="a"))
        self.stub("assert_mirror_matches_upstream", lambda target: ("37.0.0", "https://x"))

    def test_a_successful_fetch_still_reports_the_override(self):
        installed_path = self.adb
        self.stub_fetch(lambda **kwargs: installed_path)
        with mock.patch.dict(os.environ, {"MUNK_ADB_PATH": str(self.tmp / "sdk" / "adb")}):
            ok, detail = self.fetch.fetch_adb(target="macos", force=False, mirror_only=False)
        self.assertTrue(ok, detail)
        self.assertIn("源 国内镜像", detail, "默认第一源是镜像")
        self.assertIn("会让运行期用别的 adb", detail)

    def test_the_default_order_is_mirror_then_official(self):
        """镜像不通才兜官方：顺序写死在源码里，操作者不需要传任何参数。"""
        tried = []

        def install(**kwargs):
            tried.append(Path(kwargs["pin"].url).name)
            if len(tried) == 1:
                raise RuntimeError("镜像下载失败")
            return self.adb

        self.stub_fetch(install)
        ok, detail = self.fetch.fetch_adb(target="macos", force=False, mirror_only=False)
        self.assertTrue(ok, detail)
        self.assertEqual(tried, ["android-platform-tools-cn.json", "runtime-version.json"])
        self.assertIn("国内镜像没取成", detail, "兜底成功也要说清第一源失败了")

    def test_mirror_only_never_touches_the_official_source(self):
        tried = []

        def install(**kwargs):
            tried.append(Path(kwargs["pin"].url).name)
            raise RuntimeError("镜像下载失败")

        self.stub_fetch(install)
        with self.assertRaises(self.fetch.AssetError) as refused:
            self.fetch.fetch_adb(target="macos", force=False, mirror_only=True)
        self.assertEqual(tried, ["android-platform-tools-cn.json"], "官方源慢到不能等时才用这条")
        self.assertIn("只用国内镜像", str(refused.exception))

    def test_icon_model_check_is_sha_strict(self):
        model = self.tmp / "detect.onnx"
        self.stub("icon_model_path", lambda: model)
        self.stub("_pinned_icon_model", lambda: {"sha256": hashlib.sha256(b"real").hexdigest(), "version": "2026-06-01"})
        ok, detail = self.fetch.check_icon_model()
        self.assertFalse(ok)
        self.assertIn("NO_SUCHFILE", detail, "缺件的后果要说给操作者：run 会在 context prepare 报这个")
        model.write_bytes(b"half a download")
        self.assertFalse(self.fetch.check_icon_model()[0], "文件在但 sha 不符，不能当成已到位")
        model.write_bytes(b"real")
        ok, detail = self.fetch.check_icon_model()
        self.assertTrue(ok, detail)
        self.assertIn("2026-06-01", detail)

    def test_mirror_refuses_a_pin_that_drifted_from_upstream(self):
        try:
            from munk.runtime_distribution import build_env  # noqa: F401 - 比对要用上游的读法
        except Exception:  # noqa: BLE001
            self.skipTest("这条需要 munk 依赖在 sys.path 上")

        def pin(version, sha):
            path = self.tmp / f"pin-{version}.json"
            path.write_text(json.dumps({"android_platform_tools": {
                "version": version, "platforms": {"macos": {"url": f"https://x/{self.archive}", "sha256": sha}}}}),
                encoding="utf-8")
            return path

        self.stub("VERSION_CONFIG", pin("37.0.0", "a" * 64))
        self.stub("MIRROR_CONFIG", pin("36.0.0", "b" * 64))
        with self.assertRaises(self.fetch.AssetError) as refused:
            self.fetch.assert_mirror_matches_upstream("macos")
        self.assertIn("默认第一源", str(refused.exception))
        self.stub("MIRROR_CONFIG", pin("37.0.0", "a" * 64))
        self.assertEqual(self.fetch.assert_mirror_matches_upstream("macos")[0], "37.0.0")

    def test_shipped_mirror_substitutes_only_the_url(self):
        """镜像这份的全部作用是换下载站：版本和 sha256 必须继续和上游钉的一样，否则装出来的是旧 adb。"""
        root = PKG.parents[2]
        upstream = json.loads((root / "config" / "build" / "runtime-version.json").read_text(encoding="utf-8"))
        mirror = json.loads((PKG / "config" / "android-platform-tools-cn.json").read_text(encoding="utf-8"))
        up, cn = upstream["android_platform_tools"], mirror["android_platform_tools"]
        self.assertEqual(cn["version"], up["version"])
        self.assertEqual(set(cn["platforms"]), set(up["platforms"]))
        for target, entry in up["platforms"].items():
            self.assertEqual(cn["platforms"][target]["sha256"], entry["sha256"], target)
            self.assertNotEqual(cn["platforms"][target]["url"], entry["url"], target)
            self.assertNotIn("dl.google.com", cn["platforms"][target]["url"], target)


class DemoRegressionTests(unittest.TestCase):
    """把整表六行的预期结果钉成回归：机制退化要立刻看得见。"""

    def run_demo(self):
        requests, warnings = table_mod.load_requests(FIXTURES / "demo_table.csv",
                                                     target_package="com.fake.reader")
        provider = ScriptedProvider(json.loads((FIXTURES / "demo_script.json").read_text(encoding="utf-8")))
        device = FakeBackend(package="com.fake.reader", fixture=FIXTURES / "demo_app.json")
        results = [runner_mod.run_request(item, device, provider, opts=opts()) for item in requests]
        return results, warnings, provider

    def test_six_rows_expected_statuses(self):
        results, warnings, provider = self.run_demo()
        self.assertEqual([item.status for item in results],
                         [PASS, PASS, FAIL_PRODUCT, PASS, ERROR_AUTOMATION, PASS])
        self.assertEqual([item.request.request_id for item in results],
                         ["001", "002", "003", "004", "005", "006"])
        self.assertEqual(warnings, [])

    def test_demo_summary_split(self):
        results, _warnings, _provider = self.run_demo()
        totals = summarize(results)
        self.assertEqual((totals["total_rows"], totals["locally_judged"]), (6, 4))
        self.assertEqual((totals["passed"], totals["failed_product"]), (3, 1))
        self.assertEqual(totals["model_graded_rows"], 1)
        self.assertEqual(totals["automation_rows"], 1)
        self.assertGreater(totals["llm_calls"], 0)

    def test_report_files_written(self):
        results, warnings, provider = self.run_demo()
        report = build_report(results, table_path="demo", device="fake", package="com.fake.reader",
                              provider_name="script", warnings=warnings, verified=["执行链"], paper=["真机"])
        out = OUT / "test_report"
        write_json(report, out / "report.json")
        write_html(report, out / "report.html")
        payload = json.loads((out / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(payload["totals"]["total_rows"], 6)
        text = (out / "report.html").read_text(encoding="utf-8")
        self.assertIn("不计入通过率", text)
        self.assertIn("写完未验证", text)
        self.assertIn("已在本机验证", text)
        self.assertIn("无法唯一定位", text, "多候选那行的原因要能在报告里读到")


class ReuseTests(unittest.TestCase):
    """按目标页分组 + 接上一屏：省的是设备侧时间，判定内容一个字不改。"""

    def demo_backend(self) -> FakeBackend:
        return FakeBackend(package="com.fake.reader", fixture=FIXTURES / "demo_app.json")

    def to_settings(self):
        return plan_json([{"id": "s1", "action": "tap", "find": "我的"},
                          {"id": "s2", "action": "tap", "find": "以后再说"},
                          {"id": "s3", "action": "tap", "find": "设置"}], ["推送通知"])

    def test_order_groups_by_page_keeps_table_order_inside(self):
        rows = [request(rid="A", page="首页"), request(rid="B", page="设置"),
                request(rid="C", page="首页"), request(rid="D")]
        ordered, notes = runner_mod.order_for_reuse(rows)
        self.assertEqual([item.request_id for item in ordered], ["A", "C", "B", "D"])
        self.assertEqual(len(notes), 1, "只有本来不挨着的分组才需要说明")
        self.assertIn("首页", notes[0])

    def test_order_is_unchanged_when_already_adjacent(self):
        rows = [request(rid="A", page="设置"), request(rid="B", page="设置")]
        ordered, notes = runner_mod.order_for_reuse(rows)
        self.assertEqual([item.request_id for item in ordered], ["A", "B"])
        self.assertEqual(notes, [], "本来就挨着就不算重排，不该在报告里喊一声")

    def test_entry_intent_replaces_package_launch_on_reset(self):
        device = self.demo_backend()
        provider = MockProvider([plan_json([], ["书架"])])
        result = runner_mod.run_request(request("首页显示“书架”", entry="com.fake.reader/.Bookshelf"),
                                        device, provider, opts=opts())
        self.assertEqual(result.status, PASS)
        self.assertIn("entry:com.fake.reader/.Bookshelf", device.actions)
        self.assertNotIn("launch:com.fake.reader", device.actions)

    def test_second_row_on_same_page_skips_reset(self):
        device = self.demo_backend()
        provider = MockProvider([self.to_settings(), plan_json([], ["推送通知"])])
        rows = [request("“推送通知”", rid="A", page="设置"), request("“夜间模式”", rid="B", page="设置")]
        results, _notes = runner_mod.run_rows(rows, device, provider, opts=opts())
        self.assertEqual([item.status for item in results], [PASS, PASS])
        self.assertFalse(results[0].reused_start)
        self.assertTrue(results[1].reused_start)
        self.assertEqual(device.actions.count("reset"), 1, "同页两行只复位一次")
        self.assertEqual(provider.calls, 2, "每行仍然只有一次规划调用")

    def test_reuse_that_cannot_get_there_is_rerun_from_scratch(self):
        device = self.demo_backend()
        bad = plan_json([], ["这一屏根本没有的特征"])
        provider = MockProvider([self.to_settings(), bad, bad])
        rows = [request("“推送通知”", rid="A", page="设置"), request("“推送通知”", rid="B", page="设置")]
        results, _notes = runner_mod.run_rows(rows, device, provider, opts=opts())
        first, second = results
        self.assertEqual(first.status, PASS)
        self.assertEqual(second.status, UNCERTAIN)
        self.assertFalse(second.reused_start, "接屏失败后重来一次，结论要落在复位重跑那次上")
        self.assertIn("复位重跑", second.reuse_note)
        self.assertIn("白花", second.reuse_note)
        self.assertEqual(second.llm_calls, 2, "白花的调用要计进这一行")

    def test_ambiguous_reuse_is_not_rerun_from_scratch(self):
        device = self.demo_backend()
        ambiguous = plan_json([{"id": "s1", "action": "tap", "find": "编辑"}], ["已下载"])
        provider = MockProvider([self.to_settings(), ambiguous, ambiguous])
        rows = [request("“推送通知”", rid="A", page="设置"), request("显示“已下载”", rid="B", page="设置")]
        results, _notes = runner_mod.run_rows(rows, device, provider, opts=opts(max_repairs=1))
        second = results[1]
        self.assertEqual(second.status, ERROR_AUTOMATION)
        self.assertIn("歧义", second.reuse_note, "页面本身多候选，重跑一样，不该再烧一次")
        self.assertEqual(provider.calls, 3, "接屏那次规划 + 一次修正，没有第二次复位")

    def test_carry_is_dropped_after_a_row_that_couldnt_navigate(self):
        device = self.demo_backend()
        lost = plan_json([{"id": "s1", "action": "tap", "find": "不存在的按钮"}], ["推送通知"])
        provider = MockProvider([lost, lost, plan_json([], ["书架"])])
        rows = [request("“书架”", rid="A", page="首页"), request("“书架”", rid="B", page="首页"),
                request("“书架”", rid="C", page="首页")]
        results, _notes = runner_mod.run_rows(rows, device, provider, opts=opts(max_repairs=0))
        self.assertEqual(results[0].status, ERROR_AUTOMATION)
        self.assertFalse(results[1].reused_start, "上一项没走到目标屏，它停的屏不能当接续依据")

    def test_no_carry_from_a_row_that_never_reached_its_page(self):
        device = self.demo_backend()
        off_page = plan_json([{"id": "s1", "action": "tap", "find": "我的"},
                              {"id": "s2", "action": "tap", "find": "以后再说"}], ["这一页没有的特征"])
        provider = MockProvider([off_page, self.to_settings()])
        rows = [request("“推送通知”", rid="A", page="设置"), request("“推送通知”", rid="B", page="设置")]
        results, _notes = runner_mod.run_rows(rows, device, provider, opts=opts())
        self.assertEqual(results[0].status, UNCERTAIN)
        self.assertFalse(results[1].reused_start, "上一行自己就没走到目标页，不能拿它停的屏当这一页的入口")
        self.assertEqual(results[1].status, PASS)
        self.assertEqual(device.actions.count("reset"), 2)

    def test_demo_table_reuses_and_keeps_same_verdicts(self):
        requests, warnings = table_mod.load_requests(FIXTURES / "demo_table.csv",
                                                     target_package="com.fake.reader")
        rules = json.loads((FIXTURES / "demo_script.json").read_text(encoding="utf-8"))
        device = self.demo_backend()
        results, notes = runner_mod.run_rows(requests, device, ScriptedProvider(rules), opts=opts())
        totals = summarize(results)
        self.assertEqual(sorted(item.request.request_id for item in results),
                         ["001", "002", "003", "004", "005", "006"])
        self.assertEqual((totals["passed"], totals["failed_product"], totals["automation_rows"]), (3, 1, 1))
        self.assertEqual(warnings, [])
        self.assertEqual(len(notes), 2, "首页一组、设置一组各重排一次")
        self.assertGreaterEqual(totals["reused_rows"], 2)
        self.assertEqual(totals["reset_rows"], 3)
        self.assertEqual(device.actions.count("reset"), totals["reset_rows"])


class ObservationTests(unittest.TestCase):
    def test_dump_groups_nodes_by_window(self):
        xml = ('<displays><display><window bounds="[0,0][500,1000]"><hierarchy>'
               '<node text="栏" package="com.a" bounds="[0,0][10,10]"/>'
               '</hierarchy></window><window bounds="[500,0][1000,1000]"><hierarchy>'
               '<node text="内容" package="com.b" bounds="[500,0][520,20]"/>'
               '</hierarchy></window></display></displays>')
        groups = parse_windows(xml)
        self.assertEqual([g.package for g in groups], ["com.a", "com.b"])
        self.assertEqual([[n.text for n in g.nodes] for g in groups], [["栏"], ["内容"]])

    def test_single_window_dump_is_one_window(self):
        groups = parse_windows('<hierarchy><node text="x" package="com.a"/></hierarchy>')
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0].nodes[0].text, "x")


class ProcedurePromptTests(unittest.TestCase):
    def test_procedure_reaches_plan_prompt_but_not_the_verdict(self):
        screen = frame([node("显示和亮度"), node("亮度")])
        prompt = plan_mod.plan_prompt("显示页能看到亮度", "页面显示“亮度”", screen,
                                      target_package="com.a", hints=[], procedure="从首页进入显示和亮度")
        self.assertIn("从首页进入显示和亮度", prompt)
        self.assertIn("不能当判定", prompt)
        found = check_mod.derive_assertions("页面显示“亮度”").deterministic
        self.assertEqual([item.target for item in found], ["亮度"], "断言仍然只从预期结果里来")


def _load_munk_runtime():
    """Munk 的命名空间要靠 scripts/_bootstrap.py 挂上，挂了还失败就当没装 Munk。"""
    from pointcheck import munk_runtime
    return munk_runtime


class MunkArtifactShapeTests(unittest.TestCase):
    """Munk judge 按固定形状读我们的产物，形状错了它什么都看不见（真机实测出来的）。"""

    def setUp(self):
        sys.path.insert(0, str(PKG / "scripts"))
        try:
            import _bootstrap
            _bootstrap.bootstrap_repo_paths()
            self.munk_runtime = _load_munk_runtime()
        except Exception:  # noqa: BLE001 - 没挂上 Munk 的 sys.path 就跳过，不拖累离线套件
            self.skipTest("munk_runtime 需要 Munk 仓库在 sys.path 上才能 import")
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.paths = SimpleNamespace(
            root_dir=root, raw_dir=root / "screenshots" / "raw",
            observation_frames_dir=root / "observation" / "frames",
            decision_trace_path=root / "decision_trace.jsonl",
            runner_history_path=root / "runner_history.json",
            runner_issues_path=root / "runner_issues.json",
        )
        self.paths.decision_trace_path.parent.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        self.tmp.cleanup()

    def _result(self):
        record = StepRecord(step=Step("s1", "tap", find="亮度"), status=PASS,
                            reason="经 text 命中“亮度”", candidate_count=1)
        check = CheckResult(subject="text_contains(亮度=亮度)", expected="亮度", actual="亮度", status=PASS,
                            verdict_source=LOCAL, reason="依据表里原文", layer="product")
        request = Request(request_id="001", title="显示页能看到亮度", expected_text="页面显示“亮度”",
                          procedure_text="进入显示", target_package="com.a")
        return RunResult(request=request, plan=None, records=[record], checks=[check],
                         status=PASS, reason="本地断言全部通过", llm_calls=1, repairs=0,
                         reused_start=False, reuse_note="")

    def _write(self):
        frame = Frame(label="screen-1", activity="com.a/.A",
                      nodes=[Node(text="亮度"), Node(text=""), Node(content_desc="返回")])
        self.munk_runtime.write_artifacts(self.paths, self._result(), provider_name="ScriptedProvider",
                                          final_frame=frame)

    def test_trace_is_one_json_object_per_line_with_matched_text(self):
        self._write()
        lines = [line for line in self.paths.decision_trace_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        payloads = [json.loads(line) for line in lines]  # 缩进 JSON 会在这里直接炸
        self.assertEqual(payloads[-1]["kind"], "local_verdict", "判定要放最后：judge 只读最后 20 行")
        self.assertIn("屏上命中的文字是『亮度』", payloads[1]["result_summary"])

    def test_runner_history_is_a_plain_array(self):
        self._write()
        history = json.loads(self.paths.runner_history_path.read_text(encoding="utf-8"))
        self.assertIsInstance(history, list)
        self.assertEqual(set(history[0]) >= {"step_index", "action_type", "outcome_summary"}, True)

    def test_frame_evidence_carries_node_texts(self):
        self._write()
        frames = sorted((self.paths.observation_frames_dir).glob("*.json"))
        self.assertEqual(len(frames), 1)
        doc = json.loads(frames[0].read_text(encoding="utf-8"))
        self.assertTrue(doc["tree_available"])
        self.assertEqual([(item["text"], item["content_desc"]) for item in doc["tree_nodes"]], [("亮度", ""), ("", "返回")], "空文字的节点不进证据")

    def test_rerun_does_not_append_previous_attempt(self):
        self._write()
        first = self.paths.decision_trace_path.read_text(encoding="utf-8")
        self._write()
        self.assertEqual(self.paths.decision_trace_path.read_text(encoding="utf-8"), first)


class DeviceSerialTests(unittest.TestCase):
    """接第二台设备（模拟器）之后才暴露的洞：serial 取不到时绝不能回退到默认设备。"""

    def test_serial_is_taken_from_the_selected_device_handle(self):
        device = SimpleNamespace(info=lambda: SimpleNamespace(device_ref="emulator-5554"))
        opened = open_backend(device, package="com.x", artifact_dir=OUT / "serial",
                              adb_path=str(OUT / "no-such-adb"))
        self.assertEqual(opened.serial, "emulator-5554")

    def test_missing_serial_refuses_to_run_on_an_arbitrary_device(self):
        device = SimpleNamespace(info=lambda: SimpleNamespace(device_ref=None))
        with self.assertRaises(DeviceError):
            open_backend(device, package="com.x", artifact_dir=OUT / "serial",
                         adb_path=str(OUT / "no-such-adb"))


class ReadinessApiTests(unittest.TestCase):
    """配置生效自检的判据：由服务进程现读，check_env 只念不问。

    这几个 key 的"生效"分两种——三个每次运行现读、`recording_bridge.autostart` 只在起服务时读一次，
    所以光看配置文件会假绿；这里钉的是"每种不对都必须被说出来"。
    """

    def setUp(self):
        sys.path.insert(0, str(PKG / "scripts"))
        try:
            import _bootstrap
            _bootstrap.bootstrap_repo_paths()
            from fastapi import FastAPI
            from fastapi.testclient import TestClient
            from munk.config import MunkConfig
            from munk_judge_local.service import _resolve_judge_tool_budget  # noqa: F401
            from pointcheck.readiness_api import build_readiness_router, readiness_items, render_text
        except Exception as exc:  # noqa: BLE001 - 没挂上 Munk 的 sys.path 就跳过，不拖累离线套件
            self.skipTest(f"这条自检路由需要 Munk 仓库在 sys.path 上（含 fastapi 与判官包）：{exc}")
        self.MunkConfig = MunkConfig
        self.readiness_items = readiness_items
        self.render_text = render_text
        self.client = TestClient(FastAPI())
        self.client.app.include_router(build_readiness_router(config_loader=lambda: self.resolved))

    def _config(self, **overrides):
        payload = {
            "runner_runtime": {"runtime_name": "pointcheck"},
            "post_run": {"knowledge_post_action": False, "optimize_case": False},
            "recording_bridge": {"autostart": False},
            "agents": {"judge": {"tool_budget": 0}},
        }
        for key, value in overrides.items():
            if value is None:
                payload.pop(key)
            else:
                payload[key] = value
        return self.MunkConfig(**payload)

    def _items(self, config, **kwargs):
        probes = {"sidecar_listening": False, "runtimes": ["local", "pointcheck"]}
        probes.update(kwargs)
        return self.readiness_items(config, **probes)

    def _by_key(self, items):
        return {item.key: item for item in items}

    def test_the_pointcheck_shape_reports_every_item_green(self):
        items = self._items(self._config())
        self.assertEqual([item.key for item in items], [
            "runner_runtime.runtime_name",
            "post_run.knowledge_post_action",
            "post_run.optimize_case",
            "agents.judge.tool_budget",
            "recording_bridge.autostart",
            "recording_bridge.sidecar_listening",
            "entry_point.munk.runner.runtimes",
        ], "check_env 的 grep 契约靠这份 key 名单")
        self.assertTrue(all(item.ok for item in items), [(i.key, i.value) for i in items if not i.ok])

    def test_upstream_defaults_fail_their_own_items(self):
        """不写这几段 = 上游原行为（两条子操作都开、判官两轮、录屏自启），每一项都得单独报红。"""
        items = self._by_key(self._items(self.MunkConfig()))
        self.assertFalse(items["runner_runtime.runtime_name"].ok)
        self.assertTrue(items["post_run.knowledge_post_action"].value)
        self.assertTrue(items["post_run.optimize_case"].value)
        self.assertEqual(items["agents.judge.tool_budget"].value, 2)
        self.assertTrue(items["recording_bridge.autostart"].value)
        self.assertTrue(items["recording_bridge.autostart"].read_at.startswith("起服务"))

    def test_a_sidecar_left_on_the_port_is_called_out(self):
        """自启关着却有人在 16900 上监听 = 改了没重启或有残留进程，这条是观察值而不是配置项。"""
        items = self._by_key(self._items(self._config(), sidecar_listening=True))
        self.assertFalse(items["recording_bridge.sidecar_listening"].ok)
        self.assertTrue(items["recording_bridge.autostart"].ok, "配置项本身不受观察值影响")

    def test_no_config_file_says_so_instead_of_seven_lies(self):
        items = self._items(None)
        self.assertEqual([item.key for item in items], ["config.yaml"])
        self.assertFalse(items[0].ok)

    def test_text_rendering_is_the_contract_the_self_check_greps(self):
        good = self.render_text(self._data(self._config()))
        self.assertNotIn("[FAIL]", good)
        self.assertTrue(any(line.startswith("[PASS] runner_runtime.runtime_name") for line in good.splitlines()))

        items = self._items(self.MunkConfig())
        bad = self.render_text(self._data(self.MunkConfig()))
        self.assertEqual([line for line in bad.splitlines() if line.startswith("[FAIL]")].__len__(),
                         sum(1 for item in items if not item.ok), "红项的行数和判据一一对应，脚本数出来的才算数")
        self.assertEqual(sorted(line.split("] ")[1].split(" =")[0] for line in bad.splitlines()
                                if line.startswith("[FAIL]")),
                         ["agents.judge.tool_budget", "post_run.knowledge_post_action",
                          "post_run.optimize_case", "recording_bridge.autostart", "runner_runtime.runtime_name"])
        self.assertTrue(any(line.startswith("       -> ") for line in bad.splitlines()), "红项要带得出手")

    def _data(self, config):
        from pointcheck.readiness_api import ReadinessData

        items = self._items(config)
        return ReadinessData(config_path="/tmp/config.yaml", config_source="profile",
                             items=items, all_ok=all(item.ok for item in items))

    def test_route_answers_json_and_text(self):
        from types import SimpleNamespace

        self.resolved = SimpleNamespace(path="/tmp/config.yaml", source="profile", config=self._config())
        response = self.client.get("/v1/pointcheck/readiness")
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["command"], "pointcheck_readiness")
        self.assertEqual([item["key"] for item in body["data"]["items"]][0], "runner_runtime.runtime_name")
        self.assertEqual(body["data"]["config_source"], "profile")

        text = self.client.get("/v1/pointcheck/readiness?fmt=text")
        self.assertEqual(text.status_code, 200)
        self.assertTrue(text.headers["content-type"].startswith("text/plain"))
        from pointcheck.readiness_api import TEXT_HEADER
        self.assertTrue(text.text.startswith(TEXT_HEADER),
                        "check_env 先认这行才认结论，换了它脚本会把兜底 HTML 读成绿")

    def test_missing_config_still_answers_200(self):
        """自检是来回答问题的，服务没道理因为读不到配置就回 500。"""
        self.resolved = None
        response = self.client.get("/v1/pointcheck/readiness")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertFalse(response.json()["data"]["all_ok"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
