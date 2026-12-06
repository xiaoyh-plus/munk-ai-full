"""Re-judge an existing run without re-running the device or the runner.

Munk persists `judge_request.json`, and `build_evidence_pack()` only needs that object,
so the judge prompt is reproducible offline. Use this to price or compare judge model
channels: one row costs ~13K tokens for the runner plus ~13K for the judge, and only the
judge part is re-billed here.

    # free: rebuild the prompt and diff it against the recorded one
    python packages/agents/pointcheck-runner/scripts/replay_judge.py munk-ai-full/.munk/runs/run_xxx

    # costs tokens: actually call the configured judge channel
    python packages/agents/pointcheck-runner/scripts/replay_judge.py <run_dir> --verdict

The judge channel comes from the normal config resolution, so switching it is a config
edit (`agents.judge.openai_compatible`), not a change here.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import _bootstrap

REPO = _bootstrap.repo_root()


bootstrap_repo_paths = _bootstrap.bootstrap_repo_paths

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--verdict", action="store_true", help="call the model (costs tokens)")
    args = parser.parse_args()

    bootstrap_repo_paths()
    from munk.config.runtime import require_config_context
    from munk.judging.models import JudgeRequest
    from munk_judge_local.agent import PydanticAiJudgeAgent
    from munk_judge_local.evidence_builder import build_evidence_pack
    from munk_judge_local.service import JudgeRuntimeService, _resolve_judge_tool_budget

    request = JudgeRequest.model_validate(
        json.loads((args.run_dir / "judge_request.json").read_text(encoding="utf-8"))
    )
    pack = build_evidence_pack(request=request)
    prompt = PydanticAiJudgeAgent._build_prompt(pack)
    recorded = args.run_dir / "judge_prompt.txt"
    if recorded.exists():
        same = prompt.strip() == recorded.read_text(encoding="utf-8").strip()
        print(f"prompt: rebuilt {len(prompt)} chars, recorded {len(recorded.read_text(encoding='utf-8'))} chars, identical={same}")
    else:
        print(f"prompt: rebuilt {len(prompt)} chars (no recorded prompt to compare)")

    screenshot = PydanticAiJudgeAgent._select_final_raw_screenshot(pack)
    print(
        f"evidence: {len(pack.evidence)} total / primary {len(pack.primary_evidence)} / supporting {len(pack.supporting_evidence)}"
    )
    if screenshot is None:
        print("screenshot: none attached -> a text-only judge run will be inconclusive on visual expectations")
    else:
        print(f"screenshot: step {screenshot.step_index} {screenshot.kind} exists={Path(screenshot.path).is_file()}")

    resolved = require_config_context(cli_path=None, workspace_root=REPO.resolve(), command_name="replay_judge")
    print(f"judge tool_budget in effect: {_resolve_judge_tool_budget(resolved.config)}")
    if not args.verdict:
        print("\ndry run: no model call. add --verdict to spend tokens.")
        return 0

    service = JudgeRuntimeService(resolved_config=resolved)
    output = service._judge_agent.judge(pack)
    print(f"\nverdict={output.verdict} confidence={output.confidence}")
    print(f"summary={output.summary}")
    print(f"reason={output.reason}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
