from __future__ import annotations

from collections.abc import Callable
from typing import ParamSpec, TypeVar

from langsmith import get_current_run_tree, traceable

from schemas.thinking import ThinkingStep

P = ParamSpec("P")
R = TypeVar("R")

TRACE_ANALYZE_LOGISTICS = "分析物流参数"
TRACE_PROCESS_LOGIC = "处理逻辑"
TRACE_AI_THINKING = "AI思考过程"


def record_thinking_steps(steps: list[ThinkingStep]) -> None:
    """Attach UI thinking-step summaries to the current LangSmith run."""
    run = get_current_run_tree()
    if run is None:
        return

    run.add_metadata(
        {
            "thinking_steps": [
                {
                    "step": step.step,
                    "title": step.title,
                    "summary": step.summary,
                    "status": step.status.value,
                    "duration_ms": step.duration_ms,
                }
                for step in steps
            ]
        }
    )


def traceable_step(
    *,
    name: str,
    run_type: str = "chain",
) -> Callable[[Callable[P, R]], Callable[P, R]]:
    """Apply LangSmith @traceable; no-ops upstream when tracing is disabled."""

    def decorator(fn: Callable[P, R]) -> Callable[P, R]:
        return traceable(name=name, run_type=run_type)(fn)  # type: ignore[misc]

    return decorator
