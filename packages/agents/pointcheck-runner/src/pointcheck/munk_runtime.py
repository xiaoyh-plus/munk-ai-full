"""把我们的执行链挂到 Munk 的 runner 插槽上，让它自带的 web-ui 能直接跑点检。

分工是定过的：最终判定由 Munk 的 LLM judge 出，我们的本地判定只作为**旁路**写进
decision_trace.json 供下次迭代对比。所以这里只回答"这条 case 执行得怎么样"，
不回答"这个产品有没有问题"——返回值里的 status 是执行状态，不是点检结论。
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from munk.running.health import RunnerRuntimeHealth
from munk.running.models import RunnerRuntimeOutput, build_runner_runtime_result_data
from munk.token_usage import TokenUsage

from pointcheck.backend import DeviceBackend
from pointcheck.model import BLOCKED_ENVIRONMENT, ERROR_AUTOMATION, PASS, Request, to_dict

RUNTIME_ID = "pointcheck"
DEFAULT_SCRIPT = str(Path(__file__).resolve().parent / "fixtures" / "device_settings_script.json")
LOCAL_NOTE = "本文件是本地旁路判定，最终判定由 judge 给出；两者不一致时以此复盘、迭代点检表"
# 交给 judge 的屏面文字节点上限：够覆盖一屏可见条目，又不至于把 prompt 撑爆
FRAME_TEXT_NODE_CAP = 80


class CancelledDuringRun(RuntimeError):
    pass


def case_to_request(case: Any, *, target_package: str, warnings: list[str]) -> Request:
    """Munk 的 TestCase 摊回我们的一行点检表；入口列仍要过同一套合法性校验。"""
    meta = dict(getattr(case, "source_metadata", None) or {})
    start_state = getattr(case, "start_state", None)
    guidance = getattr(case, "ai_guidance", None)
    entry = (meta.get("entry") or "").strip()
    if entry and not _entry_ok(entry):
        warnings.append(f"入口列只认包名（要打开哪个 App），本条按被测包启动：{entry[:40]}")
        entry = ""
    request = Request(
        request_id=str(case.case_id),
        title=str(case.title),
        expected_text="\n".join(getattr(case, "expected", None) or []),
        procedure_text="\n".join(getattr(case, "procedure", None) or []),
        target_package=target_package,
        hints=[*list(getattr(case, "preconditions", None) or []),
               *(list(getattr(guidance, "interaction_hints", None) or []) if guidance else [])],
        row_no=int(meta.get("row_no") or 0),
        origin_fingerprint=meta.get("fingerprint") or "",
        page=meta.get("page") or (getattr(start_state, "page_id", "") or ""),
        entry=entry,
    )
    kind = (meta.get("assert_type") or "").strip().lower()
    if kind:
        from pointcheck.check import ASSERTION_KINDS, Assertion
        if kind in ASSERTION_KINDS:
            request.sidecar = Assertion(kind=kind, target=meta.get("assert_target", ""),
                                        expected=meta.get("assert_expected", ""))
        else:
            warnings.append(f"断言类型不认识：{kind}（本条改为提取或模型判）")
    return request


def _entry_ok(entry: str) -> bool:
    from pointcheck.table import ENTRY_RE
    return bool(ENTRY_RE.match(entry))


def _target_package(request: Any) -> str:
    android = getattr(request.app_target, "android", None)
    return str(getattr(android, "package_name", "") or getattr(request.app_target, "entry_identity", "") or "")


def _runner_section(resolved_config: Any) -> tuple[Any | None, str]:
    """runner 段的显式配置优先，没配就退回全局 openai_compatible——和 Munk 自己的取法一致。"""
    config = getattr(resolved_config, "config", None)
    agents = getattr(config, "agents", None) if config is not None else None
    runner = getattr(agents, "runner", None) if agents is not None else None
    section = getattr(runner, "openai_compatible", None) if runner is not None else None
    if section is None or not getattr(section, "base_url", None):
        section = getattr(config, "openai_compatible", None) if config is not None else None
    return section, ("runner 段沿用全局模型通道" if getattr(runner, "openai_compatible", None) is None else "runner 段独立配置")


def build_provider(resolved_config: Any) -> tuple[Any, list[str]]:
    from pointcheck.provider import ModelConfig, OpenAiCompatProvider, ScriptedProvider

    if (os.environ.get("MUNK_POINTCHECK_PROVIDER") or "").strip().lower() == "script":
        script = Path(os.environ.get("MUNK_POINTCHECK_SCRIPT") or DEFAULT_SCRIPT)
        payload = json.loads(script.read_text(encoding="utf-8"))
        rules = payload if isinstance(payload, list) else payload.get("rules", [])
        return ScriptedProvider(list(rules)), [f"模型通道=脚本回放（{script.name}），本次不产生真实调用"]

    section, origin = _runner_section(resolved_config)
    if section is None or not getattr(section, "base_url", None) or not getattr(section, "model", None):
        raise RuntimeError("Munk 配置里没有 openai_compatible 的 base_url/model，无法规划步骤")
    credential = getattr(section, "api_key", None) or os.environ.get("POINTCHECK_API_KEY", "")
    provider = OpenAiCompatProvider(ModelConfig(
        endpoint=str(section.base_url), model=str(section.model),
        auth_value=str(credential), timeout_sec=float(getattr(section, "timeout_sec", 120.0) or 120.0),
        extra_headers={str(k): str(v) for k, v in (getattr(section, "extra_headers", None) or {}).items()},
    ))
    warnings = [f"模型通道={origin}（{section.base_url} / {section.model}）"]
    if not credential:
        warnings.append("模型通道没有凭据：规划步骤会失败，请在 Munk 设置里填 api_key 或设 POINTCHECK_API_KEY")
    return provider, warnings


def _safe_frame(backend: Any) -> Any:
    """判定那一屏的原始节点要交给 judge，让它自己按 case 原文比对；抓不到就少一份证据，不影响执行。"""
    try:
        return backend.frame()
    except Exception:  # noqa: BLE001
        return None


def _frames_dir(paths: Any) -> Path:
    """截图写 screenshots/raw：UI 的图集只认这个目录。

    observation/frames 是喂 judge 的屏面证据（.json），children 接口不认 PNG，
    放那边的截图页面上一条都看不到——本机实测过一次。
    """
    return Path(getattr(paths, "raw_dir", None) or paths.observation_frames_dir or (paths.root_dir / "screens"))


def _execution_status(local_status: str) -> str:
    # 执行状态 ≠ 判定结论：走到该判的地方就算 completed，哪怕本地判出来是 FAIL_PRODUCT
    if local_status == BLOCKED_ENVIRONMENT:
        return "failed"
    if local_status == ERROR_AUTOMATION:
        return "incomplete"
    return "completed"


def _token_usage(provider: Any) -> TokenUsage | None:
    calls = int(getattr(provider, "calls", 0) or 0)
    usage = getattr(provider, "usage", None)
    if usage is None:
        return TokenUsage(request_count=calls, provider="script", model="script") if calls else None
    return TokenUsage(request_count=calls, provider="openai_compatible",
                      model=str(getattr(provider.config, "model", "") or "") or None,
                      **{key: int(value) for key, value in usage.items()})


def _issues(result: Any) -> list[dict[str, Any]]:
    """工具自己的问题：走位失败、候选歧义、接续存疑。和产品缺陷分开列，免得旁路被当成 bug。"""
    issues: list[dict[str, Any]] = []
    for record in result.records:
        if record.status == PASS or record.candidate_count == 1:
            continue
        issues.append({"case_id": result.request.request_id, "kind": "ambiguous_or_missing",
                       "step": record.step.label(), "detail": record.reason,
                       "candidates": record.candidates[:5]})
    if result.status == ERROR_AUTOMATION:
        issues.append({"case_id": result.request.request_id, "kind": "automation_error",
                       "detail": result.reason, "repairs": result.repairs})
    if result.reuse_note:
        issues.append({"case_id": result.request.request_id, "kind": "screen_reuse", "detail": result.reuse_note})
    return issues


def write_artifacts(paths: Any, result: Any, *, provider_name: str, final_frame: Any = None) -> None:
    """把本地执行链翻成 Munk judge 读得到的证据。

    三份文件的形状都是本机实测出来的，不是照文档猜的：
      - decision_trace.jsonl 是**按行**切证据、只取最后 20 行，每行还得是完整 JSON，
        所以断言要一条一行、把最关键的放在最后（缩进 JSON 会被切成 `{"` 这种碎片）；
      - runner_history.json 要的是数组，字段名是 action_type / outcome_summary；
      - observation/frames 下只有 .json 会被当成屏面证据，PNG 只进图集、不进判定。
    """
    _reset_trace(paths)
    for index, record in enumerate(result.records, start=1):
        _append_trace(paths, {
            "kind": "step", "step": index, "action": record.step.label(),
            "result_summary": f"步骤{index} {record.step.label()} → {record.status}：{record.reason}",
        })
    for check in result.checks:
        _append_trace(paths, {
            "kind": "check", "decision": check.status,
            "result_summary": (
                f"本地断言[{check.layer}] {check.subject}：表里要求『{check.expected}』，"
                f"屏上命中的文字是『{check.actual}』→ {check.status}（{check.reason}）"
            ),
        })
    _append_trace(paths, {
        "kind": "local_verdict", "decision": result.status,
        "result_summary": (
            f"本地旁路判定={result.status}（{result.reason}）；最终判定以 judge 为准，"
            f"两者不一致时以此复盘、迭代点检表"
        ),
    })
    history = [
        {"step_index": index, "action_type": item.step.label(),
         "outcome_summary": item.reason, "summary": f"{item.status}：{item.reason}"}
        for index, item in enumerate(result.records, start=1)
    ]
    _write_json(paths.runner_history_path, history)

    frame_doc = _frame_evidence_doc(final_frame, package=result.request.target_package)
    if frame_doc is not None:
        _write_json(_frame_json_path(paths, result), frame_doc)

    _write_json(_local_report_path(paths), {
        "runtime": RUNTIME_ID, "provider": provider_name,
        "note": LOCAL_NOTE,
        "case_id": result.request.request_id, "title": result.request.title,
        "local_status": result.status, "local_reason": result.reason,
        "expected_text": result.request.expected_text, "procedure_text": result.request.procedure_text,
        "llm_calls": result.llm_calls, "repairs": result.repairs,
        "reused_start": result.reused_start, "reuse_note": result.reuse_note,
        "plan": to_dict(result.plan) if result.plan else None,
        "steps": [to_dict(item) for item in result.records],
        "checks": [to_dict(item) for item in result.checks],
        "evidence": [to_dict(item) for item in result.evidence],
    })

    issues = _issues(result)
    if issues:
        _write_json(paths.runner_issues_path, {"issues": issues})


def _reset_trace(paths: Any) -> None:
    """重试会重跑同一条 case，证据必须从头写，否则上一次的断言还留在最后 20 行里。"""
    path = getattr(paths, "decision_trace_path", None)
    if path is None:
        return
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("", encoding="utf-8")


def _append_trace(paths: Any, record: dict[str, Any]) -> None:
    path = getattr(paths, "decision_trace_path", None)
    if path is None:
        return
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def _frame_json_path(paths: Any, result: Any) -> Path:
    directory = Path(getattr(paths, "observation_frames_dir", None) or _frames_dir(paths))
    directory.mkdir(parents=True, exist_ok=True)
    return directory / f"step_{len(result.records):04d}.json"


def _local_report_path(paths: Any) -> Path:
    root = Path(getattr(paths, "root_dir", None) or getattr(paths, "run_dir", None) or Path.cwd())
    return root / "pointcheck_local_report.json"


def _frame_evidence_doc(frame: Any, *, package: str) -> dict[str, Any] | None:
    """把判定那一屏的节点文字交给 judge，让它自己按 case 原文匹配，而不是只信我们的结论。"""
    if frame is None:
        return None
    nodes = getattr(frame, "nodes", None) or []
    items: list[dict[str, Any]] = []
    for index, node in enumerate(nodes):
        text = str(getattr(node, "text", "") or "")
        desc = str(getattr(node, "content_desc", "") or "")
        if not (text.strip() or desc.strip()):
            continue
        items.append({
            "node_id": f"n{index}", "text": text, "content_desc": desc,
            "resource_id": str(getattr(node, "resource_id", "") or ""),
            "class_name": str(getattr(node, "clazz", "") or ""),
        })
        if len(items) >= FRAME_TEXT_NODE_CAP:
            break
    if not items:
        return None
    return {
        "package": package,
        "tree_available": True,
        "tree_summary": f"判定屏 {getattr(frame, 'activity', '')}：{len(nodes)} 个节点，"
                        f"其中带文字的 {len(items)} 个已列出（截断上限 {FRAME_TEXT_NODE_CAP}）",
        "tree_nodes": items,
    }


def _write_json(path: Any, payload: Any) -> None:
    if path is None:
        return
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


class PointcheckRunnerRuntime:
    def __init__(self, resolved_config: Any, *, event_sink: Any | None = None) -> None:
        self.resolved_config = resolved_config
        self.event_sink = event_sink

    def run(self, request: Any, *, context: Any, cancel_controller: Any | None = None) -> RunnerRuntimeOutput:
        started = time.time()
        warnings: list[str] = []
        if getattr(request.app_target, "platform", "") != "android":
            return self._fail(request, context, started, "pointcheck runtime 只支持 Android", warnings)

        target_package = _target_package(request)
        our_request = case_to_request(request.case, target_package=target_package, warnings=warnings)
        backend = DeviceBackend(package=target_package, device=context.device,
                                artifact_dir=_frames_dir(context.managed_paths))
        warnings.append("设备动作全走 Munk 选中的那颗 uiautomator2 句柄（抓屏/打字/点按/截图/起停 App）")
        try:
            provider, channel_notes = build_provider(self.resolved_config)
        except Exception as exc:  # noqa: BLE001 - 通道没配好是执行失败，要让页面看见原因而不是 500
            return self._fail(request, context, started, f"模型通道不可用：{exc}", warnings)
        warnings.extend(channel_notes)
        if cancel_controller is not None and cancel_controller.is_cancel_requested():
            return self._fail(request, context, started, "开始前已收到停止请求", warnings)

        from pointcheck.runner import Options, run_rows
        # 复位与被测 App 的冷启动都是 Munk 的 start_state 在做（unlock + app_stop + app_start），
        # 这里只补它覆盖不到的一件：入口列写的是另一个 App，要先跳到那个 App 再走位。
        if our_request.entry and our_request.entry != target_package:
            backend.launch(our_request.entry)
            warnings.append(f"从 {our_request.entry} 起跳（被测 App 的复位与冷启动由 Munk 做）")
        # 步数与等待形状：行里写的 budget 最优先，其次读宿主交出来的那份 runtime 参数
        # （配置或接口 override），两者都没写才用 Options 自己的默认。
        runtime_params = getattr(context, "runtime", None) or {}
        row_steps = getattr(getattr(request.case, "budget", None), "max_steps", None)
        opts = Options(reset_first=False, grade_with_model=True, reuse_screen=False, group_by_page=False,
                       step_limit=row_steps or runtime_params.get("max_steps") or Options.step_limit,
                       settle_timeout=runtime_params.get("settle_timeout") or Options.settle_timeout,
                       settle_interval=runtime_params.get("interval") or Options.settle_interval,
                       sleeper=_cancellable_sleeper(cancel_controller))
        try:
            results, notes = run_rows([our_request], backend, provider, opts=opts)
        except CancelledDuringRun:
            return self._fail(request, context, started, "执行中收到停止请求，本条未完成", warnings)
        result = results[0]
        write_artifacts(context.managed_paths, result, provider_name=type(provider).__name__,
                        final_frame=_safe_frame(backend))
        status = _execution_status(result.status)
        if status != "completed":
            warnings.append(f"本地状态 {result.status}：{result.reason}")
        return RunnerRuntimeOutput(
            result_data=build_runner_runtime_result_data(
                status=status,  # type: ignore[arg-type]
                stop_reason=result.reason or None,
                steps_completed=len(result.records),
                last_action_summary=result.records[-1].reason if result.records else None,
                last_target_identity=target_package or None,
            ),
            started_at=time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(started)),
            duration_ms=int((time.time() - started) * 1000),
            warning_summary=warnings,
            token_usage=_token_usage(provider),
        )

    def _fail(self, request: Any, context: Any, started: float, reason: str,
              warnings: list[str]) -> RunnerRuntimeOutput:
        return RunnerRuntimeOutput(
            result_data=build_runner_runtime_result_data(
                status="failed", stop_reason=reason, steps_completed=0),
            started_at=time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(started)),
            duration_ms=int((time.time() - started) * 1000),
            warning_summary=[*warnings, reason],
        )


def _cancellable_sleeper(cancel_controller: Any | None):
    def sleep(seconds: float) -> None:
        time.sleep(seconds)
        if cancel_controller is not None and cancel_controller.is_cancel_requested():
            raise CancelledDuringRun("执行中收到停止请求")
    return sleep


class PointcheckRunnerFactory:
    runtime_id = RUNTIME_ID

    def create_runtime(self, *, resolved_config: Any, event_sink: Any | None = None) -> PointcheckRunnerRuntime:
        return PointcheckRunnerRuntime(resolved_config, event_sink=event_sink)

    def diagnose(self) -> RunnerRuntimeHealth:
        details = {"provider_mode": (os.environ.get("MUNK_POINTCHECK_PROVIDER") or "config").strip().lower(),
                   "artifact_dir": str(Path(__file__).resolve().parent)}
        try:
            from pointcheck import check  # noqa: F401
            from pointcheck import runner  # noqa: F401
            from pointcheck import table  # noqa: F401
        except Exception as exc:  # noqa: BLE001
            return RunnerRuntimeHealth(runtime_id=RUNTIME_ID, status="error",
                                       message=f"pointcheck 执行链导入失败：{exc}", details=details)
        return RunnerRuntimeHealth(runtime_id=RUNTIME_ID, status="ok",
                                   message="本地执行链可用：规划一次 + 本地走位 + 本地旁路判定", details=details)


def build_runner_runtime_factory() -> PointcheckRunnerFactory:
    return PointcheckRunnerFactory()
