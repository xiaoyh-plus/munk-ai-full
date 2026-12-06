"""Probe whether the configured Munk model channel actually reads images.

Run with munk-ai-full/.venv python:
    python packages/agents/pointcheck-runner/scripts/probe_vision.py [--model qwen-vl-max]
"""

from __future__ import annotations

import argparse
import random
import sys
import time
from pathlib import Path

import _bootstrap

REPO = _bootstrap.repo_root()


_bootstrap_repo_paths = _bootstrap.bootstrap_repo_paths

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def build_probe_image(text: str) -> bytes:
    import cv2
    import numpy as np

    width, height = 640, 200
    img = np.full((height, width, 3), 255, dtype=np.uint8)
    scale, thickness = 3.2, 7
    (tw, th), baseline = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, scale, thickness)
    origin = ((width - tw) // 2, (height - th) // 2 + th)
    cv2.putText(img, text, origin, cv2.FONT_HERSHEY_SIMPLEX, scale, (0, 0, 0), thickness, cv2.LINE_AA)
    ok, buf = cv2.imencode(".png", img)
    if not ok:
        raise RuntimeError("failed to encode probe image")
    return buf.tobytes()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", help="override the model id in Munk's config for this probe only")
    parser.add_argument("--role", default="runner", choices=["plan", "runner", "judge"])
    args = parser.parse_args()

    _bootstrap_repo_paths()

    from pydantic_ai import Agent
    from pydantic_ai.messages import BinaryImage, TextContent

    from munk.agent_base.pydantic_model_factory import build_pydantic_ai_model, check_vision_support
    from munk.config.load import load_resolved_config
    from munk.config.resolve import resolve_role_model_config

    config = load_resolved_config(None)
    if config is None:
        print("NO CONFIG FILE — fill it in the web-ui settings page first")
        return 2
    resolved = resolve_role_model_config(config, role=args.role)
    if resolved is None:
        print("NO openai_compatible section resolved")
        return 2
    if args.model:
        import dataclasses

        section = resolved.config_section.model_copy(update={"model": args.model})
        resolved = dataclasses.replace(resolved, model=args.model, config_section=section)

    section = resolved.config_section
    print(f"provider={resolved.provider} model={resolved.model}")
    print(f"base_url={section.base_url}")

    expected = "".join(random.choice(ALPHABET) for _ in range(6))
    png = build_probe_image(expected)
    model = build_pydantic_ai_model(resolved, config=config)
    agent = Agent(model=cast_any(model), output_type=str, name="vision_probe")

    started = time.monotonic()
    try:
        result = agent.run_sync(
            [
                TextContent(content="Read the characters in the image. Reply with only those characters."),
                BinaryImage(png, media_type="image/png", identifier="probe"),
            ]
        )
        elapsed = time.monotonic() - started
        answer = (result.output or "").strip()
        usage = getattr(result, "usage", None)
        print(f"GROUNDING expected={expected} answer={answer!r} elapsed={elapsed:.1f}s")
        print(f"USAGE {usage}")
        grounding_ok = expected.lower() in answer.lower()
    except Exception as exc:  # noqa: BLE001
        print(f"GROUNDING FAILED {type(exc).__name__}: {exc}")
        grounding_ok = False
    print(f"grounding_ok={grounding_ok}")

    print("--- Munk's own vision preflight (the gate the real chain hits) ---")
    try:
        check_vision_support(resolved, config=config)
        print("PREFLIGHT ok=True")
    except Exception as exc:  # noqa: BLE001
        print(f"PREFLIGHT ok=False {type(exc).__name__}: {exc}")
        cause = exc.__cause__ or exc.__context__
        depth = 0
        while cause is not None and depth < 6:
            print(f"  caused by [{depth}] {type(cause).__name__}: {cause}")
            depth += 1
            cause = cause.__cause__ or cause.__context__

    print("--- structured output (what runner/judge need, output_strategy=auto) ---")
    try:
        from pydantic import BaseModel

        class Guess(BaseModel):
            characters: str
            confidence: int

        expected2 = "".join(random.choice(ALPHABET) for _ in range(6))
        agent2 = Agent(model=cast_any(build_pydantic_ai_model(resolved, config=config)), output_type=Guess, name="structured_probe")
        result2 = agent2.run_sync(
            [
                TextContent(content="Read the characters in the image."),
                BinaryImage(build_probe_image(expected2), media_type="image/png", identifier="probe2"),
            ]
        )
        print(f"STRUCTURED ok=True expected={expected2} got={result2.output!r}")
    except Exception as exc:  # noqa: BLE001
        print(f"STRUCTURED ok=False {type(exc).__name__}: {exc}")

    return 0 if grounding_ok else 1


def cast_any(value: object) -> object:
    from typing import Any, cast

    return cast(Any, value)


if __name__ == "__main__":
    raise SystemExit(main())
