"""配置生效自检的判据：由服务进程现读，读它的人只念不问。

这几个 key 全是每次运行现读——"起服务时读一次"那条跟着录屏自启开关一起撤了（P16），
所以判据只剩"这个进程实际读到的生效值"。这里钉的是"每种不对都必须被说出来"。
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("fastapi.testclient")
pytest.importorskip("munk.config")
pytest.importorskip("munk_judge_local.service")

from munk.config import MunkConfig  # noqa: E402
from pointcheck.readiness_api import (TEXT_HEADER, ReadinessData,  # noqa: E402
                                      build_readiness_router, readiness_items, render_text)


def config(**overrides):
    payload = {
        "runner_runtime": {"runtime_name": "pointcheck"},
        "post_run": {"knowledge_post_action": False, "optimize_case": False},
        "agents": {"judge": {"tool_budget": 0}},
    }
    for key, value in overrides.items():
        if value is None:
            payload.pop(key)
        else:
            payload[key] = value
    return MunkConfig(**payload)


def items(cfg, **kwargs):
    probes = {"runtimes": ["local", "pointcheck"]}
    probes.update(kwargs)
    return readiness_items(cfg, **probes)


def by_key(entries):
    return {item.key: item for item in entries}


def readiness_data(cfg):
    entries = items(cfg)
    return ReadinessData(config_path="/tmp/config.yaml", config_source="profile",
                         items=entries, all_ok=all(item.ok for item in entries))


@pytest.fixture
def route():
    """`config_loader` 的槽位在 stub 上：用例改它，路由就在下一次请求里读到。"""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    stub = SimpleNamespace(resolved=None)
    client = TestClient(FastAPI())
    client.app.include_router(build_readiness_router(config_loader=lambda: stub.resolved))
    return SimpleNamespace(client=client, stub=stub)


def test_the_pointcheck_shape_reports_every_item_green():
    entries = items(config())
    assert [item.key for item in entries] == [
        "runner_runtime.runtime_name",
        "post_run.knowledge_post_action",
        "post_run.optimize_case",
        "agents.judge.tool_budget",
        "entry_point.munk.runner.runtimes",
    ], "读自检输出的契约靠这份 key 名单（顺序也是它给的）"
    assert all(item.ok for item in entries), [(i.key, i.value) for i in entries if not i.ok]


def test_upstream_defaults_fail_their_own_items():
    """不写这几段 = 上游原行为（两条子操作都开、判官两轮），每一项都得单独报红。"""
    upstream = by_key(items(MunkConfig()))
    assert not upstream["runner_runtime.runtime_name"].ok
    assert upstream["post_run.knowledge_post_action"].value
    assert upstream["post_run.optimize_case"].value
    assert upstream["agents.judge.tool_budget"].value == 2


def test_no_config_file_says_so_instead_of_five_lies():
    entries = items(None)
    assert [item.key for item in entries] == ["config.yaml"]
    assert not entries[0].ok


def test_text_rendering_is_the_contract_the_self_check_greps():
    good = render_text(readiness_data(config()))
    assert "[FAIL]" not in good
    assert any(line.startswith("[PASS] runner_runtime.runtime_name") for line in good.splitlines())

    entries = items(MunkConfig())
    bad = render_text(readiness_data(MunkConfig()))
    assert len([line for line in bad.splitlines() if line.startswith("[FAIL]")]) == \
        sum(1 for item in entries if not item.ok), "红项的行数和判据一一对应，脚本数出来的才算数"
    assert sorted(line.split("] ")[1].split(" =")[0] for line in bad.splitlines()
                  if line.startswith("[FAIL]")) == \
        ["agents.judge.tool_budget", "post_run.knowledge_post_action",
         "post_run.optimize_case", "runner_runtime.runtime_name"]
    assert any(line.startswith("       -> ") for line in bad.splitlines()), "红项要带得出手"


def test_route_answers_json_and_text(route):
    route.stub.resolved = SimpleNamespace(path="/tmp/config.yaml", source="profile", config=config())
    response = route.client.get("/v1/pointcheck/readiness")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["command"] == "pointcheck_readiness"
    assert [item["key"] for item in body["data"]["items"]][0] == "runner_runtime.runtime_name"
    assert body["data"]["config_source"] == "profile"

    text = route.client.get("/v1/pointcheck/readiness?fmt=text")
    assert text.status_code == 200
    assert text.headers["content-type"].startswith("text/plain")
    # 这里必须用那个常量本身：抄字面串的话，改了常量这条用例照样绿，而读输出的人正是要认这一行。
    assert text.text.startswith(TEXT_HEADER), \
        "先认这行才认结论，否则会把 UI catch-all 兜底的 200 HTML 读成全部生效"


def test_missing_config_still_answers_200(route):
    """自检是来回答问题的，服务没道理因为读不到配置就回 500。"""
    response = route.client.get("/v1/pointcheck/readiness")
    assert response.status_code == 200, response.text
    assert not response.json()["data"]["all_ok"]
