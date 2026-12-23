"""页面上那两条路由：选表导入、一句话生成——共用同一个 importer，读不出来就拒绝落库。"""
from __future__ import annotations

import base64
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("fastapi.testclient")
pytest.importorskip("munk")

from pointcheck import table as table_mod  # noqa: E402
from pointcheck import table_plan as table_plan_mod  # noqa: E402
from pointcheck.provider import MockProvider  # noqa: E402
from pointcheck.table_import_api import build_table_import_router  # noqa: E402

FIXTURES = Path(__file__).resolve().parents[1] / "src" / "pointcheck" / "fixtures"

EXAMPLE_ENTRY = "com.fake.reader/.MainActivity"


def csv_row(case_id, *, module="", page="", entry="", title="能打开", procedure="入口直达",
            expected="页面显示“首页”", assert_type="", target="", expected_value="", hint=""):
    values = {"case_id": case_id, "module": module, "page": page, "entry": entry, "title": title,
              "procedure": procedure, "expected": expected, "assert_type": assert_type,
              "target": target, "expected_value": expected_value, "hint": hint}
    return ",".join(values[name] for name in table_mod.CANONICAL_FIELDS)


WLAN_REPLY = "\n".join((csv_row("001", module="网络", page="WLAN", entry=EXAMPLE_ENTRY,
                                title="WLAN 页能打开", expected="页面显示“WLAN”"),
                        csv_row("002", module="网络", page="WLAN", title="能看到已保存的网络",
                                expected="页面显示“已保存的网络”")))


class Recorder:
    """替上游 `PlanImportService` 记账并回一个够用形状的 plan：两条路由共用。"""

    def __init__(self):
        self.calls = []

    def import_plan(self, **kwargs):
        self.calls.append(kwargs)
        plan = SimpleNamespace(app_id=kwargs["app_id"], plan_id="plan_fake", name=kwargs["name"],
                               source="plan_import", version="1",
                               cases=[{} for _ in kwargs["raw_plan"]["cases"]])
        return SimpleNamespace(plan=plan, plan_path="/tmp/plan_fake.json")

    def missing_app(self, **kwargs):
        raise FileNotFoundError("app 'android-settings' not found")


class Channel:
    """`provider_factory` 的替身：用例先改 responses / error 再发请求。"""

    def __init__(self, responses):
        self.responses = list(responses)
        self.error = None

    def build(self):
        if self.error:
            raise self.error
        return MockProvider(self.responses), ["通道=脚本"]


def mount(recorder, **router_kwargs):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    client = TestClient(FastAPI())
    # 调用时才取 import_plan：用例在发请求前把它换成 missing_app 才生效
    client.app.include_router(build_table_import_router(
        import_service=SimpleNamespace(import_plan=lambda **kwargs: recorder.import_plan(**kwargs)),
        **router_kwargs))
    return client


@pytest.fixture
def table_route():
    recorder = Recorder()
    return SimpleNamespace(client=mount(recorder), recorder=recorder)


@pytest.fixture
def words_route():
    recorder = Recorder()
    channel = Channel([WLAN_REPLY])
    client = mount(recorder, provider_factory=channel.build)
    return SimpleNamespace(client=client, recorder=recorder, channel=channel)


def post_table(table, **kwargs):
    raw = table if isinstance(table, bytes) else table.encode("utf-8")
    body = {"app_id": "android-settings", "table_b64": base64.b64encode(raw).decode()}
    body.update(kwargs)
    return body


def test_table_lands_on_the_importer_and_reports_warnings(table_route):
    text = "编号,点检项,入口\n001,亮度,android.settings.DISPLAY_SETTINGS\n"
    # 浏览器里 FileReader.readAsDataURL 交出来的就是带前缀的这一串，路由得认
    response = table_route.client.post("/v1/pointcheck/plans:import-table",
                                       json=post_table(text, name="settings 点检", file_name="settings.csv",
                                                       table_b64="data:text/csv;base64,"
                                                                  + base64.b64encode(text.encode("utf-8")).decode()))
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["plan_id"] == "plan_fake"
    assert data["case_count"] == 1
    assert any("预期结果" in item for item in data["warnings"]), "表里警告要回给页面"
    sent = table_route.recorder.calls[0]
    assert sent["file_name"] == "settings.csv"
    assert sent["raw_plan"]["source"] == table_plan_mod.PLAN_SOURCE
    assert sent["raw_plan"]["cases"][0]["case_id"] == "001"


def test_undecodable_table_is_a_readable_422(table_route):
    response = table_route.client.post("/v1/pointcheck/plans:import-table",
                                       json=post_table("编号,点检项\n001,亮度\n".encode("utf-16")))
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "table_encoding_unsupported"
    assert table_route.recorder.calls == []


def test_xlsx_from_the_page_imports_like_the_same_csv(table_route):
    """页面传上来的是 openpyxl 那种真 xlsx 字节，不是本包 writer 产的。"""
    raw = (FIXTURES / "pointcheck_real.xlsx").read_bytes()
    response = table_route.client.post("/v1/pointcheck/plans:import-table",
                                       json=post_table(raw, file_name="settings.xlsx"))
    assert response.status_code == 200, response.text
    assert response.json()["data"]["case_count"] == 10
    assert table_route.recorder.calls[0]["file_name"] == "settings.xlsx"
    assert table_route.recorder.calls[0]["raw_plan"]["cases"][0]["case_id"] == "1"


def test_headerless_table_is_a_readable_422(table_route):
    """认不出表头就导出一串"第 N 行"，所以这条路必须是拒绝而不是警告。"""
    response = table_route.client.post("/v1/pointcheck/plans:import-table",
                                       json=post_table("用例,检查内容,结果\n001,能看到WLAN,有WLAN\n"))
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "table_header_not_found"
    assert "点检项" in response.json()["error"]["message"]
    assert table_route.recorder.calls == []


def test_empty_table_is_a_readable_422(table_route):
    response = table_route.client.post("/v1/pointcheck/plans:import-table", json=post_table(""))
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "table_not_readable"


def test_missing_app_stays_a_404_like_json_import(table_route):
    table_route.recorder.import_plan = table_route.recorder.missing_app
    response = table_route.client.post("/v1/pointcheck/plans:import-table",
                                       json=post_table("编号,点检项,预期结果\n001,亮度,显示“亮度”\n"))
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "app_not_found"


def test_generated_cases_pass_upstream_normalisation(table_route):
    """过一遍 importer 自己的白名单归一化：能过就说明表导进来和 JSON 导进来是同一形状。"""
    from munk.planning.import_service import PlanImportService

    table_route.client.post("/v1/pointcheck/plans:import-table",
                            json=post_table("编号,模块,目标页,点检项,操作步骤,预期结果\n"
                                            "001,显示,显示,能调亮度,入口直达,页面显示“亮度”\n"))
    normalized = PlanImportService()._normalize_cases(table_route.recorder.calls[0]["raw_plan"]["cases"])  # noqa: SLF001
    assert normalized[0].case_id == "001"
    assert normalized[0].start_state.mode == "reset"
    assert normalized[0].source_metadata["page"] == "显示"


def post_words(**kwargs):
    body = {"app_id": "android-settings", "words": "把 WLAN 相关的检查列一下"}
    body.update(kwargs)
    return body


def test_generated_table_lands_on_the_same_importer(words_route):
    response = words_route.client.post("/v1/pointcheck/plans:from-words", json=post_words(name="WLAN 点检"))
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["plan_id"] == "plan_fake"
    assert data["case_count"] == 2
    assert data["warnings"][0] == "通道=脚本", "通道说明要回给页面"
    assert data["model_usage"] == {"requests": 1}
    assert data["table_csv"].splitlines()[0] == ",".join(table_mod.CANONICAL_HEADER)
    sent = words_route.recorder.calls[0]
    assert sent["name"] == "WLAN 点检"
    assert sent["raw_plan"]["source"] == table_plan_mod.PLAN_SOURCE
    assert sent["raw_plan"]["cases"][0]["case_id"] == "001"
    assert sent["raw_plan"]["cases"][0]["source_metadata"]["entry"] == EXAMPLE_ENTRY


def test_default_plan_name_counts_the_rows(words_route):
    response = words_route.client.post("/v1/pointcheck/plans:from-words", json=post_words())
    assert words_route.recorder.calls[0]["name"] == "一句话点检（2 行）"
    assert response.status_code == 200, response.text


def test_channel_not_configured_is_a_readable_422(words_route):
    words_route.channel.error = RuntimeError("配置里没有 base_url")
    response = words_route.client.post("/v1/pointcheck/plans:from-words", json=post_words())
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "model_channel_unavailable"
    assert "base_url" in response.json()["error"]["message"]
    assert words_route.recorder.calls == []


def test_model_call_failure_is_a_502(words_route):
    words_route.channel.responses = []
    response = words_route.client.post("/v1/pointcheck/plans:from-words", json=post_words())
    assert response.status_code == 502, response.text
    assert response.json()["error"]["code"] == "model_call_failed"
    assert words_route.recorder.calls == []


def test_model_that_returns_nothing_is_a_readable_422(words_route):
    words_route.channel.responses = [""]
    response = words_route.client.post("/v1/pointcheck/plans:from-words", json=post_words())
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "table_not_generated"
    assert words_route.recorder.calls == []


def test_rows_without_anything_to_judge_are_refused(words_route):
    """生成了行却没有点检项和预期结果：落库只会是一串空壳 case，所以拒绝。"""
    words_route.channel.responses = [csv_row("001", module="安装", title="", expected="")]
    response = words_route.client.post("/v1/pointcheck/plans:from-words", json=post_words())
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "table_empty"
    assert words_route.recorder.calls == []


def test_missing_app_stays_a_404(words_route):
    words_route.recorder.import_plan = words_route.recorder.missing_app
    response = words_route.client.post("/v1/pointcheck/plans:from-words", json=post_words())
    assert response.status_code == 404, response.text
    assert response.json()["error"]["code"] == "app_not_found"


def test_empty_words_never_reaches_the_model(words_route):
    response = words_route.client.post("/v1/pointcheck/plans:from-words", json=post_words(words="   "))
    assert response.status_code == 422
    assert words_route.recorder.calls == []
